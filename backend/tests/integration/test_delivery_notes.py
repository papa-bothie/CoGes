"""Bons de livraison (prompt 45, bloc L, ADR 0136).

Ce qui compte d'abord : un bon ne bouge ni le stock ni la caisse ; jamais plus de bons que
de marchandise, même en concurrence (ADR 0139, `test_delivery_partial.py` pour le reste) ;
jamais sur un brouillon ; livré exige la date et le récepteur ;
livré ou annulé, il ne bouge plus ; les prix sont masqués par défaut dans le PDF.
"""

from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from app.core.tenancy import TenantContext, tenant_transaction
from app.main import app
from tests.conftest import (
    TEST_BASE_URL,
    DemoCompany,
    _create_demo_company,
    auth_headers,
    lift_user_cap,
    login_token,
    read_scalar_in_tenant,
    write_headers,
)
from tests.helpers.invariants import assert_consistent
from tests.integration.test_sales_api import (
    _add_line,
    _draft,
    _make_customer,
    _make_product,
    _stock_of,
    _token_for_role,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def shop(app_bound_to_test_database: None, owner_engine: Engine) -> DemoCompany:
    company = _create_demo_company(f"livraison-{uuid4().hex[:6]}")
    lift_user_cap(owner_engine, company.company_id)
    return company


@pytest.fixture(scope="module")
def pro_shop(app_bound_to_test_database: None) -> DemoCompany:
    """Essai Pro : le bon de livraison est pour toutes les offres."""
    return _create_demo_company(f"livraison-pro-{uuid4().hex[:6]}")


@pytest.fixture
def token(api_client: TestClient, shop: DemoCompany) -> str:
    return login_token(api_client, shop)


def _sale(client: TestClient, token: str, *, product: str | None = None) -> str:
    product_id = product or _make_product(client, token, name=f"Ciment {uuid4().hex[:4]}")
    customer = _make_customer(client, token, phone="77 555 44 33")
    sale_id = _draft(client, token, customer_id=customer)
    assert _add_line(client, token, sale_id, product_id, qty="3").status_code == 201
    total = client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()["total"]
    confirmed = client.post(
        f"/api/v1/sales/{sale_id}/confirm",
        headers=write_headers(token),
        json={"paid_amount": total, "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text
    return sale_id


def _create(client: TestClient, token: str, sale_id: str, **fields: Any) -> Any:
    return client.post(
        "/api/v1/delivery-notes",
        headers=auth_headers(token),
        json={"sale_id": sale_id, **fields},
    )


def _status(client: TestClient, token: str, note_id: str, **body: Any) -> Any:
    return client.post(
        f"/api/v1/delivery-notes/{note_id}/status", headers=auth_headers(token), json=body
    )


def _counts(session_factory: sessionmaker[Any], company_id: UUID) -> dict[str, int]:
    tables = ("inventory_movements", "payments", "debts", "business_events", "sale_items")
    return {
        table: int(
            read_scalar_in_tenant(session_factory, company_id, f"SELECT count(*) FROM {table}")
        )
        for table in tables
    }


def _pdf_text(content: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


# ------------------------------------------------------------------ création


def test_a_note_reads_the_sale_lines_and_moves_nothing(
    api_client: TestClient,
    token: str,
    shop: DemoCompany,
    session_factory: sessionmaker[Any],
    owner_engine: Engine,
) -> None:
    product = _make_product(api_client, token, stock="20")
    sale_id = _sale(api_client, token, product=product)
    stock = _stock_of(api_client, token, product)
    before = _counts(session_factory, shop.company_id)

    created = _create(
        api_client,
        token,
        sale_id,
        address="Rue 10 x 13",
        district="Médina",
        landmark="En face de la pharmacie",
        courier="Ibou",
    )
    assert created.status_code == 201, created.text
    note = created.json()
    assert note["delivery_no"].startswith("BL-")
    assert note["status"] == "to_deliver" and note["show_prices"] is False
    # Récepteur omis : le client de la vente.
    assert note["recipient_name"] == note["customer_name"]
    assert note["recipient_phone"] == "77 555 44 33"
    assert [
        (Decimal(line["qty_ordered"]), Decimal(line["qty_delivered"])) for line in note["lines"]
    ] == [(Decimal("3"), Decimal("3"))]
    assert note["sale"]["id"] == sale_id

    assert _status(api_client, token, note["id"], status="in_transit").status_code == 200
    delivered = _status(
        api_client,
        token,
        note["id"],
        status="delivered",
        delivered_at="2026-12-02T10:00:00+00:00",
        recipient_name="Awa",
    )
    assert delivered.status_code == 200, delivered.text
    assert _counts(session_factory, shop.company_id) == before
    assert _stock_of(api_client, token, product) == stock
    assert_consistent(owner_engine, shop.company_id)


def test_one_full_note_per_sale_even_concurrently(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    sale_id = _sale(api_client, token)

    def create(_: int) -> int:
        with TestClient(app, base_url=TEST_BASE_URL) as client:
            return int(_create(client, token, sale_id).status_code)

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = sorted(pool.map(create, range(6)))
    assert codes.count(201) == 1 and set(codes) == {201, 409}
    again = _create(api_client, token, sale_id)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "delivery_nothing_to_deliver"
    count = read_scalar_in_tenant(
        session_factory,
        shop.company_id,
        "SELECT count(*) FROM delivery_notes WHERE sale_id = :id",
        {"id": sale_id},
    )
    assert count == 1


def test_never_on_a_draft_even_straight_into_the_database(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    product = _make_product(api_client, token)
    sale_id = _draft(api_client, token)
    _add_line(api_client, token, sale_id, product)
    refused = _create(api_client, token, sale_id)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "delivery_sale_not_confirmed"

    ctx = TenantContext.bootstrap(shop.company_id)
    with (
        pytest.raises(Exception, match="confirmed sale"),
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text(
                "INSERT INTO delivery_notes (company_id, delivery_no, sale_id, created_by) "
                "SELECT company_id, 'BL-999999', id, created_by FROM sales WHERE id = :id"
            ),
            {"id": sale_id},
        )


def test_delivered_needs_who_and_when_then_freezes(api_client: TestClient, token: str) -> None:
    note = _create(api_client, token, _sale(api_client, token)).json()
    missing = _status(api_client, token, note["id"], status="delivered")
    assert missing.status_code == 422
    done = _status(
        api_client,
        token,
        note["id"],
        status="delivered",
        delivered_at="2026-12-02T09:30:00+00:00",
        recipient_name="Moussa",
    )
    assert done.status_code == 200
    assert done.json()["recipient_name"] == "Moussa" and done.json()["editable"] is False
    for response in (
        _status(api_client, token, note["id"], status="cancelled"),
        api_client.patch(
            f"/api/v1/delivery-notes/{note['id']}",
            headers=auth_headers(token),
            json={"note": "trop tard"},
        ),
    ):
        assert response.status_code == 409, response.text


def test_cancel_while_not_delivered(api_client: TestClient, token: str) -> None:
    note = _create(api_client, token, _sale(api_client, token)).json()
    assert _status(api_client, token, note["id"], status="cancelled").status_code == 200
    assert _status(api_client, token, note["id"], status="in_transit").status_code == 409


def test_a_cancelled_note_is_redone_for_the_same_sale(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    """Un bon annulé rend son reste : un nouveau bon le reprend, jamais deux bons pour la
    même marchandise (ADR 0139)."""
    sale_id = _sale(api_client, token)
    first = _create(api_client, token, sale_id).json()
    assert _status(api_client, token, first["id"], status="cancelled").status_code == 200

    second = _create(api_client, token, sale_id)
    assert second.status_code == 201, second.text
    assert second.json()["delivery_no"] != first["delivery_no"]
    third = _create(api_client, token, sale_id)
    assert third.status_code == 409
    assert third.json()["error"]["code"] == "delivery_nothing_to_deliver"

    by_sale = api_client.get(
        "/api/v1/delivery-notes", params={"sale_id": sale_id}, headers=auth_headers(token)
    ).json()["items"]
    assert [item["id"] for item in by_sale] == [second.json()["id"], first["id"]]
    # La base, pas le service : un second bon vivant peut naître, mais pas une quantité de
    # plus que le reste (`CG065`).
    ctx = TenantContext.bootstrap(shop.company_id)
    with (
        pytest.raises(Exception, match="exceeds what remains"),
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        extra = session.execute(
            text(
                "INSERT INTO delivery_notes (company_id, delivery_no, sale_id, created_by) "
                "SELECT company_id, 'BL-888888', sale_id, created_by FROM delivery_notes "
                "WHERE id = :id RETURNING id"
            ),
            {"id": second.json()["id"]},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO delivery_note_lines "
                "(company_id, delivery_note_id, sale_item_id, qty_delivered) "
                "SELECT company_id, :note, id, 1 FROM sale_items WHERE sale_id = :sale"
            ),
            {"note": extra, "sale": sale_id},
        )


def test_list_puts_to_deliver_first_and_finds_the_note_of_a_sale(
    api_client: TestClient, token: str
) -> None:
    delivered = _create(api_client, token, _sale(api_client, token)).json()
    _status(
        api_client,
        token,
        delivered["id"],
        status="delivered",
        delivered_at="2026-12-02T09:30:00+00:00",
        recipient_name="Awa",
    )
    sale_id = _sale(api_client, token)
    waiting = _create(api_client, token, sale_id).json()
    listed = api_client.get(
        "/api/v1/delivery-notes", params={"page_size": 100}, headers=auth_headers(token)
    ).json()["items"]
    order = [item["id"] for item in listed]
    assert order.index(waiting["id"]) < order.index(delivered["id"])
    by_sale = api_client.get(
        "/api/v1/delivery-notes", params={"sale_id": sale_id}, headers=auth_headers(token)
    ).json()
    assert [item["id"] for item in by_sale["items"]] == [waiting["id"]]


# ------------------------------------------------------------------ PDF


def test_the_pdf_hides_prices_by_default(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token, name="Fer à béton 12", unit_price="7777")
    note = _create(
        api_client, token, _sale(api_client, token, product=product), district="Plateau"
    ).json()
    response = api_client.get(
        f"/api/v1/delivery-notes/{note['id']}/pdf", headers=auth_headers(token)
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    content = _pdf_text(response.content)
    assert "BON DE LIVRAISON" in content
    assert "Fer à béton 12" in content and "Plateau" in content
    assert "Visa du client" in content and "Visa du fournisseur" in content
    assert "7777" not in content.replace(" ", "").replace(" ", "").replace(" ", "")

    shown = api_client.patch(
        f"/api/v1/delivery-notes/{note['id']}",
        headers=auth_headers(token),
        json={"show_prices": True},
    )
    assert shown.status_code == 200 and shown.json()["show_prices"] is True
    again = api_client.get(f"/api/v1/delivery-notes/{note['id']}/pdf", headers=auth_headers(token))
    assert "7777" in _pdf_text(again.content).replace(" ", "").replace(" ", "").replace(" ", "")


def test_the_pdf_says_point_de_repere_and_leaves_the_ticket_footer_out(
    api_client: TestClient, token: str
) -> None:
    """Le message de bas de ticket reste au ticket et à la facture (retouches du lot 45)."""
    footer = f"Merci et à bientôt {uuid4().hex[:6]}"
    patched = api_client.patch(
        "/api/v1/companies/me", headers=auth_headers(token), json={"receipt_footer": footer}
    )
    assert patched.status_code == 200, patched.text
    sale_id = _sale(api_client, token)
    note = _create(api_client, token, sale_id, landmark="En face de la mosquée").json()
    content = _pdf_text(
        api_client.get(
            f"/api/v1/delivery-notes/{note['id']}/pdf", headers=auth_headers(token)
        ).content
    )
    assert "Point de repère : En face de la mosquée" in content
    assert footer not in content
    invoice = api_client.get(
        f"/api/v1/sales/{sale_id}/receipt/pdf",
        params={"format": "a4"},
        headers=auth_headers(token),
    )
    assert invoice.status_code == 200, invoice.text
    assert footer in _pdf_text(invoice.content)


# ------------------------------------------------------------------ offres et droits


def test_pro_makes_delivery_notes_too(api_client: TestClient, pro_shop: DemoCompany) -> None:
    pro = login_token(api_client, pro_shop)
    created = _create(api_client, pro, _sale(api_client, pro))
    assert created.status_code == 201, created.text


def test_the_seller_delivers_the_accountant_reads(
    api_client: TestClient, token: str, shop: DemoCompany
) -> None:
    seller = _token_for_role(api_client, token, shop, "vendeur")
    note = _create(api_client, seller, _sale(api_client, token))
    assert note.status_code == 201
    accountant = _token_for_role(api_client, token, shop, "comptable")
    assert (
        api_client.get(
            f"/api/v1/delivery-notes/{note.json()['id']}", headers=auth_headers(accountant)
        ).status_code
        == 200
    )
    assert (
        _status(api_client, accountant, note.json()["id"], status="in_transit").status_code == 403
    )


def test_quote_to_delivered_end_to_end(api_client: TestClient, token: str) -> None:
    """Devis → envoi → transformation → vente → bon de livraison → livré."""
    product = _make_product(api_client, token, stock="12")
    quote = api_client.post(
        "/api/v1/quotes",
        headers=auth_headers(token),
        json={"customer_name": "Chantier Diop", "lines": [{"product_id": product, "qty": "4"}]},
    ).json()
    api_client.post(
        f"/api/v1/quotes/{quote['id']}/status", headers=auth_headers(token), json={"status": "sent"}
    )
    sale_id = api_client.post(
        f"/api/v1/quotes/{quote['id']}/convert", headers=auth_headers(token)
    ).json()["sale_id"]
    total = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()["total"]
    assert (
        api_client.post(
            f"/api/v1/sales/{sale_id}/confirm",
            headers=write_headers(token),
            json={"paid_amount": total, "method": "cash"},
        ).status_code
        == 200
    )
    note = _create(api_client, token, sale_id).json()
    assert note["sale"]["quote_id"] == quote["id"]
    assert note["recipient_name"] == "Chantier Diop"
    done = _status(
        api_client,
        token,
        note["id"],
        status="delivered",
        delivered_at="2026-12-02T15:00:00+00:00",
        recipient_name="Chef de chantier",
    )
    assert done.status_code == 200 and done.json()["status"] == "delivered"
    assert (
        api_client.get(f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token)).json()[
            "status"
        ]
        == "converted"
    )
