"""Devis (prompt 45, bloc D, ADR 0136).

Ce qui compte d'abord : un devis n'a **aucun** effet (stock, caisse, dettes, rapports) ;
il ne donne qu'une seule vente ; la vente ne dépasse jamais le stock ; les numéros sont
sans trou ni réemploi ; Pro n'y a pas accès. Une entreprise Business à part, une
entreprise Pro (l'essai d'une boutique neuve).
"""

from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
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
from app.modules.quotes import service as quotes_service
from app.workers.tasks.quotes import quotes_daily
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
    _make_customer,
    _make_product,
    _stock_of,
    _token_for_role,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def shop(app_bound_to_test_database: None, owner_engine: Engine) -> DemoCompany:
    """Boutique au palier « sur devis », qui a tout le catalogue de droits (Business)."""
    company = _create_demo_company(f"devis-{uuid4().hex[:6]}")
    lift_user_cap(owner_engine, company.company_id)
    return company


@pytest.fixture(scope="module")
def pro_shop(app_bound_to_test_database: None) -> DemoCompany:
    """Boutique neuve : essai Pro, sans le droit `quotes`."""
    return _create_demo_company(f"devis-pro-{uuid4().hex[:6]}")


@pytest.fixture
def token(api_client: TestClient, shop: DemoCompany) -> str:
    return login_token(api_client, shop)


# ------------------------------------------------------------------ outils


def _quote(
    client: TestClient,
    token: str,
    lines: list[dict[str, Any]],
    *,
    status: int = 201,
    **fields: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {"customer_name": "Awa Ndiaye", "lines": lines, **fields}
    if "customer_id" in fields:
        body.pop("customer_name")
    response = client.post("/api/v1/quotes", headers=auth_headers(token), json=body)
    assert response.status_code == status, response.text
    return dict(response.json())


def _status(client: TestClient, token: str, quote_id: str, target: str) -> Any:
    return client.post(
        f"/api/v1/quotes/{quote_id}/status", headers=auth_headers(token), json={"status": target}
    )


def _convert(client: TestClient, token: str, quote_id: str) -> Any:
    return client.post(f"/api/v1/quotes/{quote_id}/convert", headers=auth_headers(token))


def _confirm(client: TestClient, token: str, sale_id: str, *, paid: str | None = None) -> Any:
    sale = client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    return client.post(
        f"/api/v1/sales/{sale_id}/confirm",
        headers=write_headers(token),
        json={"paid_amount": paid if paid is not None else sale["total"], "method": "cash"},
    )


def _counts(session_factory: sessionmaker[Any], company_id: UUID) -> dict[str, int]:
    """Ce qu'un devis ne doit jamais toucher : stock, caisse, dettes, ventes, rapports."""
    tables = (
        "inventory_movements",
        "payments",
        "debts",
        "sales",
        "sale_items",
        "daily_sales_facts",
        "business_events",
    )
    return {
        table: int(
            read_scalar_in_tenant(session_factory, company_id, f"SELECT count(*) FROM {table}")
        )
        for table in tables
    }


def _pdf_text(content: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


def _in_tenant(
    session_factory: sessionmaker[Any], company_id: UUID, sql: str, **params: Any
) -> None:
    ctx = TenantContext.bootstrap(company_id)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        session.execute(text(sql), params)


# ------------------------------------------------------------------ création


def test_a_quote_is_numbered_and_totals_its_lines(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token)
    quote = _quote(
        api_client,
        token,
        [{"product_id": product, "qty": "3", "discount": "500"}],
    )
    assert quote["quote_no"].startswith("DEV-")
    assert quote["status"] == "draft"
    assert quote["validity_days"] == 30
    assert quote["is_quick_customer"] is True
    line = quote["lines"][0]
    # Prix omis : celui du catalogue (1 500).
    assert Decimal(line["unit_price"]) == Decimal("1500")
    assert Decimal(quote["subtotal"]) == Decimal("4500")
    assert Decimal(quote["discount_total"]) == Decimal("500")
    assert Decimal(quote["total"]) == Decimal("4000")


def test_a_quote_names_one_customer_and_a_validity_within_bounds(
    api_client: TestClient, token: str
) -> None:
    customer = _make_customer(api_client, token)
    both = api_client.post(
        "/api/v1/quotes",
        headers=auth_headers(token),
        json={"customer_id": customer, "customer_name": "Autre", "lines": []},
    )
    assert both.status_code == 422
    none = api_client.post("/api/v1/quotes", headers=auth_headers(token), json={"lines": []})
    assert none.status_code == 422
    for days, expected in ((0, 422), (366, 422), (1, 201), (365, 201)):
        response = api_client.post(
            "/api/v1/quotes",
            headers=auth_headers(token),
            json={"customer_id": customer, "validity_days": days},
        )
        assert response.status_code == expected, (days, response.text)


def test_numbers_have_no_gap_and_no_reuse_under_concurrency(
    api_client: TestClient, token: str
) -> None:
    def create(_: int) -> str:
        with TestClient(app, base_url=TEST_BASE_URL) as client:
            response = client.post(
                "/api/v1/quotes",
                headers=auth_headers(token),
                json={"customer_name": "Client pressé"},
            )
            assert response.status_code == 201, response.text
            return str(response.json()["quote_no"])

    with ThreadPoolExecutor(max_workers=6) as pool:
        numbers = list(pool.map(create, range(12)))
    values = sorted(int(number.split("-")[1]) for number in numbers)
    assert len(set(values)) == 12
    assert values == list(range(values[0], values[0] + 12))


# ------------------------------------------------------------------ aucun effet


def test_a_quote_moves_neither_stock_nor_money_nor_reports(
    api_client: TestClient,
    token: str,
    shop: DemoCompany,
    session_factory: sessionmaker[Any],
    owner_engine: Engine,
) -> None:
    product = _make_product(api_client, token, stock="10")
    before = _counts(session_factory, shop.company_id)
    stock_before = _stock_of(api_client, token, product)

    quote = _quote(api_client, token, [{"product_id": product, "qty": "4"}])
    api_client.patch(
        f"/api/v1/quotes/{quote['id']}",
        headers=auth_headers(token),
        json={"lines": [{"product_id": product, "qty": "8"}], "note": "Livraison incluse"},
    )
    for target in ("sent", "negotiating", "accepted"):
        assert _status(api_client, token, quote["id"], target).status_code == 200
    assert (
        api_client.get(f"/api/v1/quotes/{quote['id']}/pdf", headers=auth_headers(token)).status_code
        == 200
    )
    copy = api_client.post(f"/api/v1/quotes/{quote['id']}/duplicate", headers=auth_headers(token))
    assert copy.status_code == 201
    assert _status(api_client, token, copy.json()["id"], "refused").status_code == 200

    assert _counts(session_factory, shop.company_id) == before
    assert _stock_of(api_client, token, product) == stock_before
    assert_consistent(owner_engine, shop.company_id)


# ------------------------------------------------------------------ statuts


def test_status_changes_follow_the_lifecycle(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    assert _status(api_client, token, quote["id"], "negotiating").status_code == 409
    sent = _status(api_client, token, quote["id"], "sent")
    assert sent.status_code == 200 and sent.json()["sent_at"] is not None
    # Le même statut ne change rien.
    assert _status(api_client, token, quote["id"], "sent").status_code == 200
    assert _status(api_client, token, quote["id"], "refused").status_code == 200
    # Refusé : figé.
    edit = api_client.patch(
        f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token), json={"note": "x"}
    )
    assert edit.status_code == 409
    assert edit.json()["error"]["code"] == "quote_not_editable"
    assert _status(api_client, token, quote["id"], "accepted").status_code == 409


def test_an_empty_quote_is_neither_sent_nor_converted(api_client: TestClient, token: str) -> None:
    quote = _quote(api_client, token, [])
    response = _status(api_client, token, quote["id"], "sent")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "quote_empty"


# ------------------------------------------------------------------ transformation


def test_conversion_opens_an_identical_draft_then_confirmation_converts(
    api_client: TestClient,
    token: str,
    shop: DemoCompany,
    session_factory: sessionmaker[Any],
    owner_engine: Engine,
) -> None:
    first = _make_product(api_client, token, stock="50")
    second = _make_product(api_client, token, stock="50")
    customer = _make_customer(api_client, token)
    quote = _quote(
        api_client,
        token,
        [
            {"product_id": first, "qty": "2", "unit_price": "1400", "discount": "100"},
            {"product_id": second, "qty": "5"},
        ],
        customer_id=customer,
    )
    # Un brouillon ne se transforme pas : il faut l'envoyer d'abord.
    assert _convert(api_client, token, quote["id"]).status_code == 409
    assert _status(api_client, token, quote["id"], "sent").status_code == 200

    converted = _convert(api_client, token, quote["id"])
    assert converted.status_code == 200, converted.text
    sale_id = converted.json()["sale_id"]
    # Second appui : le même brouillon, jamais un autre.
    assert _convert(api_client, token, quote["id"]).json()["sale_id"] == sale_id

    sale = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    assert sale["status"] == "draft" and sale["quote_id"] == quote["id"]
    assert sale["customer_id"] == customer
    assert Decimal(sale["total"]) == Decimal(quote["total"])
    lines = {item["product_id"]: item for item in sale["items"]}
    assert Decimal(lines[first]["unit_price"]) == Decimal("1400")
    assert Decimal(lines[first]["discount"]) == Decimal("100")
    assert Decimal(lines[second]["qty"]) == Decimal("5")

    # Le devis n'est « transformé » qu'à la confirmation, dans la même transaction.
    assert (
        api_client.get(f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token)).json()[
            "status"
        ]
        == "sent"
    )
    confirmed = _confirm(api_client, token, sale_id)
    assert confirmed.status_code == 200, confirmed.text
    assert Decimal(confirmed.json()["total"]) == Decimal(quote["total"])

    after = api_client.get(f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token)).json()
    assert after["status"] == "converted"
    assert after["sale"] == {"id": sale_id, "sale_no": sale["sale_no"], "status": "confirmed"}
    assert after["editable"] is False and after["convertible"] is False
    # Verrouillé : ni modification, ni seconde vente.
    assert (
        api_client.patch(
            f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token), json={"note": "x"}
        ).status_code
        == 409
    )
    assert _convert(api_client, token, quote["id"]).status_code == 409
    assert_consistent(owner_engine, shop.company_id)


def test_concurrent_conversions_open_a_single_sale(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, quote["id"], "accepted")

    def convert(_: int) -> str:
        with TestClient(app, base_url=TEST_BASE_URL) as client:
            response = _convert(client, token, quote["id"])
            assert response.status_code == 200, response.text
            return str(response.json()["sale_id"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        sale_ids = set(pool.map(convert, range(8)))
    assert len(sale_ids) == 1
    count = read_scalar_in_tenant(
        session_factory,
        shop.company_id,
        "SELECT count(*) FROM sales WHERE quote_id = :id",
        {"id": quote["id"]},
    )
    assert count == 1


def test_the_database_refuses_a_second_live_sale_for_a_quote(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    """La base, pas l'API : `sales_quote_live_uq` refuse un second brouillon vivant."""
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    with pytest.raises(Exception, match="sales_quote_live_uq"):
        _in_tenant(
            session_factory,
            shop.company_id,
            "INSERT INTO sales (company_id, sale_no, status, quote_id, created_by) "
            "SELECT company_id, sale_no || '-bis', 'draft', quote_id, created_by "
            "FROM sales WHERE id = :id",
            id=sale_id,
        )


def test_a_quote_refused_after_its_draft_cannot_be_confirmed(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    """Le trigger refuse la confirmation (`CG060`) : la vente reste brouillon, rien ne bouge."""
    product = _make_product(api_client, token, stock="5")
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    assert _status(api_client, token, quote["id"], "refused").status_code == 200

    response = _confirm(api_client, token, sale_id)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "quote_not_convertible"
    assert (
        api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()["status"]
        == "draft"
    )
    assert _stock_of(api_client, token, product) == Decimal("5")


def test_conversion_beyond_stock_is_prefilled_but_never_sold(
    api_client: TestClient, token: str
) -> None:
    """15 demandés, 10 en stock : le brouillon les reprend, la confirmation refuse avec
    les deux nombres, et rien ne sort du stock. Baisser à 10 permet de vendre."""
    product = _make_product(api_client, token, stock="10")
    quote = _quote(api_client, token, [{"product_id": product, "qty": "15"}])
    _status(api_client, token, quote["id"], "accepted")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]

    refused = _confirm(api_client, token, sale_id)
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == "insufficient_stock"
    assert Decimal(error["details"]["available"]) == Decimal("10")
    assert Decimal(error["details"]["requested"]) == Decimal("15")
    assert _stock_of(api_client, token, product) == Decimal("10")

    sale = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    item = sale["items"][0]
    lowered = api_client.patch(
        f"/api/v1/sales/{sale_id}/items/{item['id']}",
        headers=auth_headers(token),
        json={"qty": "10"},
    )
    assert lowered.status_code == 200, lowered.text
    assert _confirm(api_client, token, sale_id).status_code == 200
    assert _stock_of(api_client, token, product) == Decimal("0")


def test_a_quick_customer_becomes_a_customer_at_confirmation_only(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    """Transformer ne crée aucune fiche : une transformation abandonnée ne laisse personne.
    La fiche naît à la confirmation de la vente, ou se retrouve par le téléphone."""
    product = _make_product(api_client, token)
    phone = f"77 {uuid4().int % 1000:03d} {uuid4().int % 100:02d} {uuid4().int % 100:02d}"

    def customers() -> int:
        return int(
            read_scalar_in_tenant(
                session_factory, shop.company_id, "SELECT count(*) FROM customers"
            )
        )

    before = customers()
    abandoned = _quote(
        api_client,
        token,
        [{"product_id": product, "qty": "1"}],
        customer_name="Prospect abandonné",
        customer_phone="70 000 00 01",
    )
    _status(api_client, token, abandoned["id"], "sent")
    draft = _convert(api_client, token, abandoned["id"]).json()["sale_id"]
    draft_read = api_client.get(f"/api/v1/sales/{draft}", headers=auth_headers(token)).json()
    assert draft_read["customer_id"] is None
    assert draft_read["pending_customer_name"] == "Prospect abandonné"
    assert customers() == before

    quote = _quote(
        api_client,
        token,
        [{"product_id": product, "qty": "1"}],
        customer_name="Moussa Diallo",
        customer_phone=phone,
    )
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    assert customers() == before
    # À crédit : la fiche naît avant la dette, dans la même transaction.
    confirmed = _confirm(api_client, token, sale_id, paid="0")
    assert confirmed.status_code == 200, confirmed.text
    assert customers() == before + 1
    sale = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    assert sale["customer_name"] == "Moussa Diallo"
    assert sale["pending_customer_name"] is None

    # Même téléphone, écrit autrement : la même fiche, jamais un doublon.
    other = _quote(
        api_client,
        token,
        [{"product_id": product, "qty": "1"}],
        customer_name="M. Diallo",
        customer_phone="+221" + phone.replace(" ", ""),
    )
    _status(api_client, token, other["id"], "sent")
    other_sale = _convert(api_client, token, other["id"]).json()["sale_id"]
    assert _confirm(api_client, token, other_sale).status_code == 200
    other_read = api_client.get(f"/api/v1/sales/{other_sale}", headers=auth_headers(token)).json()
    assert other_read["customer_id"] == sale["customer_id"]
    assert customers() == before + 1


def test_a_customer_picked_at_the_till_replaces_the_quick_one(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    product = _make_product(api_client, token)
    chosen = _make_customer(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}], customer_name="X")
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    patched = api_client.patch(
        f"/api/v1/sales/{sale_id}", headers=auth_headers(token), json={"customer_id": chosen}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["pending_customer_name"] is None
    before = read_scalar_in_tenant(
        session_factory, shop.company_id, "SELECT count(*) FROM customers"
    )
    assert _confirm(api_client, token, sale_id).status_code == 200
    after = read_scalar_in_tenant(
        session_factory, shop.company_id, "SELECT count(*) FROM customers"
    )
    assert after == before


def test_duplicate_takes_current_catalogue_prices(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "2", "unit_price": "1000"}])
    changed = api_client.post(
        f"/api/v1/products/{product}/prices",
        headers=auth_headers(token),
        json={"unit_price": "1800.00"},
    )
    assert changed.status_code in (200, 201), changed.text
    copy = api_client.post(f"/api/v1/quotes/{quote['id']}/duplicate", headers=auth_headers(token))
    assert copy.status_code == 201
    body = copy.json()
    assert body["quote_no"] != quote["quote_no"] and body["status"] == "draft"
    assert body["customer_name"] == quote["customer_name"]
    assert Decimal(body["lines"][0]["unit_price"]) == Decimal("1800")


# ------------------------------------------------------------------ expiration et relance


def _backdate(
    session_factory: sessionmaker[Any], company_id: UUID, quote_id: str, *, valid_until: date
) -> None:
    _in_tenant(
        session_factory,
        company_id,
        "UPDATE quotes SET issued_on = :issued, valid_until = :until WHERE id = :id",
        issued=valid_until - timedelta(days=30),
        until=valid_until,
        id=quote_id,
    )


def test_an_overdue_quote_reads_expired_and_is_frozen(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, quote["id"], "sent")
    _backdate(
        session_factory, shop.company_id, quote["id"], valid_until=date.today() - timedelta(days=2)
    )

    read = api_client.get(f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token)).json()
    assert read["status"] == "expired" and read["convertible"] is False
    assert _convert(api_client, token, quote["id"]).status_code == 409
    listed = api_client.get(
        "/api/v1/quotes", params={"status": "expired"}, headers=auth_headers(token)
    ).json()
    assert quote["id"] in {item["id"] for item in listed["items"]}


def test_expiry_and_reminder_are_idempotent(
    api_client: TestClient,
    token: str,
    shop: DemoCompany,
    session_factory: sessionmaker[Any],
    workers_bound_to_test_database: None,
) -> None:
    product = _make_product(api_client, token)
    today = date.today()
    soon = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, soon["id"], "sent")
    _backdate(session_factory, shop.company_id, soon["id"], valid_until=today + timedelta(days=3))
    accepted = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, accepted["id"], "accepted")
    _backdate(
        session_factory, shop.company_id, accepted["id"], valid_until=today - timedelta(days=1)
    )
    overdue = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _backdate(
        session_factory, shop.company_id, overdue["id"], valid_until=today - timedelta(days=1)
    )

    def alerts() -> int:
        return int(
            read_scalar_in_tenant(
                session_factory,
                shop.company_id,
                "SELECT count(*) FROM notifications WHERE type = 'quote_expiring' "
                "AND data->>'quote_id' = :id",
                {"id": soon["id"]},
            )
        )

    quotes_daily(str(shop.company_id), today.isoformat())
    assert alerts() >= 1
    first = alerts()
    quotes_daily(str(shop.company_id), today.isoformat())
    quotes_daily(str(shop.company_id), (today + timedelta(days=1)).isoformat())
    assert alerts() == first

    def stored(quote_id: str) -> str:
        return str(
            read_scalar_in_tenant(
                session_factory,
                shop.company_id,
                "SELECT status FROM quotes WHERE id = :id",
                {"id": quote_id},
            )
        )

    assert stored(overdue["id"]) == "expired"
    # Accepté : il n'expire jamais.
    assert stored(accepted["id"]) == "accepted"
    assert stored(soon["id"]) == "sent"


def test_a_quote_converted_in_the_evening_is_confirmed_the_next_morning(
    api_client: TestClient,
    token: str,
    shop: DemoCompany,
    session_factory: sessionmaker[Any],
    workers_bound_to_test_database: None,
) -> None:
    """Transformé la veille de son échéance, le devis ne passe pas « expiré » la nuit tant
    que sa vente est un brouillon : la confirmation du lendemain est acceptée."""
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    _backdate(
        session_factory, shop.company_id, quote["id"], valid_until=date.today() - timedelta(days=1)
    )

    quotes_daily(str(shop.company_id), date.today().isoformat())
    stored = read_scalar_in_tenant(
        session_factory,
        shop.company_id,
        "SELECT status FROM quotes WHERE id = :id",
        {"id": quote["id"]},
    )
    assert stored == "sent"
    read = api_client.get(f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token)).json()
    assert read["status"] == "sent" and read["convertible"] is True
    # « Transformer » rouvre le même brouillon, même échu.
    assert _convert(api_client, token, quote["id"]).json()["sale_id"] == sale_id

    confirmed = _confirm(api_client, token, sale_id)
    assert confirmed.status_code == 200, confirmed.text
    assert (
        api_client.get(f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token)).json()[
            "status"
        ]
        == "converted"
    )


def test_the_service_never_reminds_twice(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, quote["id"], "sent")
    today = date.today()
    _backdate(session_factory, shop.company_id, quote["id"], valid_until=today + timedelta(days=2))
    ctx = TenantContext.bootstrap(shop.company_id)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        first = quotes_service.take_reminders(session, ctx, today)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        second = quotes_service.take_reminders(session, ctx, today)
    assert UUID(quote["id"]) in {item.quote_id for item in first}
    assert UUID(quote["id"]) not in {item.quote_id for item in second}
    days = next(item.days_left for item in first if item.quote_id == UUID(quote["id"]))
    assert days == 2


# ------------------------------------------------------------------ PDF


def test_the_quote_pdf_says_valid_until_and_not_an_invoice(
    api_client: TestClient, token: str
) -> None:
    product = _make_product(api_client, token, name="Sac de riz 25 kg")
    quote = _quote(api_client, token, [{"product_id": product, "qty": "2", "discount": "300"}])
    response = api_client.get(f"/api/v1/quotes/{quote['id']}/pdf", headers=auth_headers(token))
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    text_content = _pdf_text(response.content)
    assert "DEVIS" in text_content
    assert "Valable jusqu" in text_content
    assert "Ce document n'est pas une facture" in text_content
    assert "Sac de riz 25 kg" in text_content
    assert "Awa Ndiaye" in text_content
    # Aucun taux : « TVA » à 0 F, plus « TVA non applicable » (ADR 0151).
    assert "TVA non applicable" not in text_content
    assert "Sous-total" in text_content
    assert "-300" in text_content.replace(" ", " ").replace(" ", "")


def test_the_quote_pdf_leaves_the_ticket_footer_out(api_client: TestClient, token: str) -> None:
    footer = f"Merci de votre fidélité {uuid4().hex[:6]}"
    patched = api_client.patch(
        "/api/v1/companies/me", headers=auth_headers(token), json={"receipt_footer": footer}
    )
    assert patched.status_code == 200, patched.text
    quote = _quote(
        api_client, token, [{"product_id": _make_product(api_client, token), "qty": "1"}]
    )
    response = api_client.get(f"/api/v1/quotes/{quote['id']}/pdf", headers=auth_headers(token))
    assert footer not in _pdf_text(response.content)


# ------------------------------------------------------------------ remise globale


def _flat(content: str) -> str:
    return content.replace(" ", "").replace("\u202f", "").replace("\u00a0", "")


def test_a_global_discount_is_spread_and_the_sale_total_equals_the_quote_total(
    api_client: TestClient, token: str, shop: DemoCompany, owner_engine: Engine
) -> None:
    taxed = _make_product(api_client, token, unit_price="1333", default_tax_rate="0.18")
    plain = _make_product(api_client, token, unit_price="999", default_tax_rate="0.10")
    third = _make_product(api_client, token, unit_price="251")
    quote = _quote(
        api_client,
        token,
        [
            {"product_id": taxed, "qty": "3"},
            {"product_id": plain, "qty": "2", "discount": "17"},
            {"product_id": third, "qty": "7"},
        ],
        global_discount={"rate": "0.0725"},
    )
    assert quote["global_discount"] == {"amount": None, "rate": "0.0725"}
    base = Decimal(quote["subtotal"]) - Decimal(quote["discount_total"])
    expected = (base * Decimal("0.0725")).quantize(Decimal("1"))
    assert Decimal(quote["global_discount_total"]) == expected
    assert _status(api_client, token, quote["id"], "sent").status_code == 200

    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    sale = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    # Pas de remise globale sur la vente : des remises de ligne, au franc, même total.
    assert Decimal(sale["total"]) == Decimal(quote["total"])
    assert Decimal(sale["tax_total"]) == Decimal(quote["tax_total"])
    line_discounts = sum(Decimal(item["discount"]) for item in sale["items"])
    assert line_discounts == Decimal(quote["discount_total"]) + expected
    for item in sale["items"]:
        assert Decimal(item["discount"]) <= Decimal(item["qty"]) * Decimal(item["unit_price"])
    confirmed = _confirm(api_client, token, sale_id)
    assert confirmed.status_code == 200, confirmed.text
    assert Decimal(confirmed.json()["total"]) == Decimal(quote["total"])
    assert_consistent(owner_engine, shop.company_id)


def test_a_global_amount_on_a_single_line(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token, unit_price="2500")
    quote = _quote(
        api_client,
        token,
        [{"product_id": product, "qty": "3", "discount": "500"}],
        global_discount={"amount": "1000"},
    )
    assert Decimal(quote["total"]) == Decimal("6000")
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    sale = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    assert [Decimal(item["discount"]) for item in sale["items"]] == [Decimal("1500")]
    assert Decimal(sale["total"]) == Decimal("6000")

    pdf = _flat(
        _pdf_text(
            api_client.get(f"/api/v1/quotes/{quote['id']}/pdf", headers=auth_headers(token)).content
        )
    )
    assert "Remiseglobale" in pdf and "-1000" in pdf


def test_lowering_a_quantity_on_the_sale_scales_the_spread_discount(
    api_client: TestClient, token: str
) -> None:
    """Le stock manque : baisser la quantité garde une remise sous le montant de la ligne."""
    product = _make_product(api_client, token, unit_price="100", stock="5")
    quote = _quote(
        api_client,
        token,
        [{"product_id": product, "qty": "10"}],
        global_discount={"amount": "600"},
    )
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    sale = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    (item,) = sale["items"]
    assert Decimal(item["discount"]) == Decimal("600")
    lowered = api_client.patch(
        f"/api/v1/sales/{sale_id}/items/{item['id']}",
        headers=auth_headers(token),
        json={"qty": "5"},
    )
    assert lowered.status_code == 200, lowered.text
    assert Decimal(lowered.json()["discount"]) == Decimal("300")
    confirmed = _confirm(api_client, token, sale_id)
    assert confirmed.status_code == 200, confirmed.text
    assert Decimal(confirmed.json()["total"]) == Decimal("200")


def test_rounding_francs_go_on_the_last_line(api_client: TestClient, token: str) -> None:
    products = [_make_product(api_client, token, unit_price="1000") for _ in range(3)]
    quote = _quote(
        api_client,
        token,
        [{"product_id": product, "qty": "1"} for product in products],
        global_discount={"amount": "100"},
    )
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]
    sale = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    by_product = {item["product_id"]: Decimal(item["discount"]) for item in sale["items"]}
    assert [by_product[product] for product in products] == [
        Decimal("33"),
        Decimal("33"),
        Decimal("34"),
    ]
    assert Decimal(sale["total"]) == Decimal(quote["total"]) == Decimal("2900")


def test_a_global_discount_above_the_total_is_refused(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token, unit_price="1000")
    refused = api_client.post(
        "/api/v1/quotes",
        headers=auth_headers(token),
        json={
            "customer_name": "Awa Ndiaye",
            "lines": [{"product_id": product, "qty": "1", "discount": "200"}],
            "global_discount": {"amount": "801"},
        },
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "global_discount_exceeds_total"

    quote = _quote(
        api_client,
        token,
        [{"product_id": product, "qty": "2"}],
        global_discount={"amount": "1500"},
    )
    # Une ligne retirée ensuite ne peut pas laisser la remise au-dessus du total.
    shrunk = api_client.patch(
        f"/api/v1/quotes/{quote['id']}",
        headers=auth_headers(token),
        json={"lines": [{"product_id": product, "qty": "1"}]},
    )
    assert shrunk.status_code == 409
    assert shrunk.json()["error"]["code"] == "global_discount_exceeds_total"
    # Montant et taux à la fois, ou taux au-delà de 100 % : la demande est fausse.
    for wrong in ({"amount": "10", "rate": "0.1"}, {"rate": "1.5"}, {}):
        bad = api_client.patch(
            f"/api/v1/quotes/{quote['id']}",
            headers=auth_headers(token),
            json={"global_discount": wrong},
        )
        assert bad.status_code == 422, wrong
    # `null` retire la remise globale.
    removed = api_client.patch(
        f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token), json={"global_discount": None}
    )
    assert removed.status_code == 200
    assert removed.json()["global_discount"] is None
    assert Decimal(removed.json()["total"]) == Decimal("2000")


def test_the_database_refuses_an_amount_and_a_rate_together(
    shop: DemoCompany, session_factory: sessionmaker[Any], api_client: TestClient, token: str
) -> None:
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    with pytest.raises(Exception, match="quotes_global_discount_one"):
        _in_tenant(
            session_factory,
            shop.company_id,
            "UPDATE quotes SET global_discount_amount = 10, global_discount_rate = 0.1"
            " WHERE id = :id",
            id=quote["id"],
        )


def test_duplicate_drops_the_global_discount(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token)
    quote = _quote(
        api_client, token, [{"product_id": product, "qty": "2"}], global_discount={"rate": "0.1"}
    )
    copy = api_client.post(
        f"/api/v1/quotes/{quote['id']}/duplicate", headers=auth_headers(token)
    ).json()
    assert copy["global_discount"] is None
    assert copy["global_discount_total"] == "0.00"


# ------------------------------------------------------------------ droits


QUOTE_ROUTES = (
    ("GET", "/api/v1/quotes"),
    ("POST", "/api/v1/quotes"),
    ("GET", "/api/v1/quotes/{id}"),
    ("PATCH", "/api/v1/quotes/{id}"),
    ("POST", "/api/v1/quotes/{id}/status"),
    ("POST", "/api/v1/quotes/{id}/duplicate"),
    ("POST", "/api/v1/quotes/{id}/convert"),
    ("GET", "/api/v1/quotes/{id}/pdf"),
)


@pytest.mark.parametrize(("method", "path"), QUOTE_ROUTES)
def test_pro_gets_a_403_on_every_quote_route(
    api_client: TestClient, pro_shop: DemoCompany, method: str, path: str
) -> None:
    pro_token = login_token(api_client, pro_shop)
    response = api_client.request(
        method,
        path.format(id=uuid4()),
        headers=auth_headers(pro_token),
        json={"customer_name": "x"} if method != "GET" else None,
    )
    assert response.status_code == 403, response.text
    error = response.json()["error"]
    assert error["code"] == "plan_feature_required"
    assert error["details"] == {"feature": "quotes", "required_plan": "business"}


def test_the_seller_quotes_and_converts_the_accountant_only_reads(
    api_client: TestClient, token: str, shop: DemoCompany
) -> None:
    product = _make_product(api_client, token)
    seller = _token_for_role(api_client, token, shop, "vendeur")
    quote = _quote(api_client, seller, [{"product_id": product, "qty": "1"}])
    assert _status(api_client, seller, quote["id"], "sent").status_code == 200
    assert _convert(api_client, seller, quote["id"]).status_code == 200

    accountant = _token_for_role(api_client, token, shop, "comptable")
    assert api_client.get("/api/v1/quotes", headers=auth_headers(accountant)).status_code == 200
    refused = api_client.post(
        "/api/v1/quotes", headers=auth_headers(accountant), json={"customer_name": "x"}
    )
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] != "plan_feature_required"


def test_search_finds_a_quote_by_number_and_by_customer(api_client: TestClient, token: str) -> None:
    marker = uuid4().hex[:6]
    quote = _quote(api_client, token, [], customer_name=f"Fatou {marker}")
    number = int(quote["quote_no"].split("-")[1])
    for term in (quote["quote_no"], str(number), f"Fatou {marker}"):
        found = api_client.get(
            "/api/v1/quotes", params={"search": term}, headers=auth_headers(token)
        ).json()
        assert quote["id"] in {item["id"] for item in found["items"]}, term


def test_new_sale_does_not_resume_a_quote_draft(api_client: TestClient, token: str) -> None:
    """« Nouvelle vente » reprend le brouillon du jour : jamais celui d'un devis."""
    product = _make_product(api_client, token)
    quote = _quote(api_client, token, [{"product_id": product, "qty": "1"}])
    _status(api_client, token, quote["id"], "sent")
    sale_id = _convert(api_client, token, quote["id"]).json()["sale_id"]

    def drafts(from_quote: str) -> set[str]:
        response = api_client.get(
            "/api/v1/sales",
            params={"status": "draft", "mine": "true", "from_quote": from_quote, "page_size": 100},
            headers=auth_headers(token),
        )
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["items"]}

    assert sale_id in drafts("true")
    assert sale_id not in drafts("false")


def test_the_quote_pdf_prints_the_unit_except_for_the_piece(
    api_client: TestClient, token: str
) -> None:
    """« 12,5 m² », « 3 seaux », « 2 kg » sur le devis ; la pièce : la quantité seule."""
    lines = [
        {"product_id": _make_product(api_client, token, unit=unit), "qty": qty}
        for unit, qty in (("m2", "12.5"), ("seau", "3"), ("kg", "2"), ("piece", "4"))
    ]
    quote = _quote(api_client, token, lines)
    response = api_client.get(f"/api/v1/quotes/{quote['id']}/pdf", headers=auth_headers(token))
    assert response.status_code == 200
    text_content = _pdf_text(response.content).replace(" ", " ").replace(" ", " ")
    for printed in ("12,5 m²", "3 seaux", "2 kg"):
        assert printed in text_content, (printed, text_content)
    assert "pièce" not in text_content
