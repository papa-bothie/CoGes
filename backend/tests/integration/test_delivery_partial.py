"""Livraison en plusieurs fois, comme le bordereau papier (ADR 0139, révision 0051).

Ce qui compte d'abord, en base autant que par l'API : jamais plus livré que vendu moins
rendu, même avec deux bons simultanés ; un bon annulé rend son reste ; plus de bon quand
tout est livré ; l'état de livraison de la vente suit les bons livrés ; une entreprise ne
voit ni n'écrit les lignes de bon d'une autre.
"""

from __future__ import annotations

import io
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any
from uuid import uuid4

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
)

pytestmark = pytest.mark.integration

DELIVERED_AT = "2026-12-05T10:00:00+00:00"


@pytest.fixture(scope="module")
def shop(app_bound_to_test_database: None, owner_engine: Engine) -> DemoCompany:
    company = _create_demo_company(f"bordereau-{uuid4().hex[:6]}")
    lift_user_cap(owner_engine, company.company_id)
    return company


@pytest.fixture(scope="module")
def other(app_bound_to_test_database: None) -> DemoCompany:
    return _create_demo_company(f"bordereau-b-{uuid4().hex[:6]}")


@pytest.fixture
def token(api_client: TestClient, shop: DemoCompany) -> str:
    return login_token(api_client, shop)


def _sale(client: TestClient, token: str, *lines: tuple[str, str]) -> str:
    """Vente confirmée et payée : `(article, quantité)` par ligne."""
    customer = _make_customer(client, token, name=f"Chantier {uuid4().hex[:4]}")
    sale_id = _draft(client, token, customer_id=customer)
    for product, qty in lines:
        added = _add_line(client, token, sale_id, product, qty=qty)
        assert added.status_code == 201, added.text
    total = client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()["total"]
    confirmed = client.post(
        f"/api/v1/sales/{sale_id}/confirm",
        headers=write_headers(token),
        json={"paid_amount": total, "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text
    return sale_id


def _items(client: TestClient, token: str, sale_id: str) -> list[str]:
    sale = client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    return [item["id"] for item in sale["items"]]


def _create(client: TestClient, token: str, sale_id: str, **fields: Any) -> Any:
    return client.post(
        "/api/v1/delivery-notes", headers=auth_headers(token), json={"sale_id": sale_id, **fields}
    )


def _deliver(client: TestClient, token: str, note_id: str, **fields: Any) -> Any:
    return client.post(
        f"/api/v1/delivery-notes/{note_id}/status",
        headers=auth_headers(token),
        json={
            "status": "delivered",
            "delivered_at": DELIVERED_AT,
            "recipient_name": "Awa",
            **fields,
        },
    )


def _remaining(client: TestClient, token: str, sale_id: str) -> Any:
    return client.get(
        "/api/v1/delivery-notes/remaining", params={"sale_id": sale_id}, headers=auth_headers(token)
    )


def _state(client: TestClient, token: str, sale_id: str) -> str | None:
    sale = client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    state: str | None = sale["delivery_state"]
    return state


def _line(note: dict[str, Any], item: str) -> dict[str, Decimal]:
    found = next(line for line in note["lines"] if line["sale_item_id"] == item)
    return {key: Decimal(found[key]) for key in ("qty_ordered", "qty_delivered", "qty_remaining")}


def _pdf(client: TestClient, token: str, note_id: str) -> str:
    response = client.get(f"/api/v1/delivery-notes/{note_id}/pdf", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    pages = PdfReader(io.BytesIO(response.content)).pages
    return "\n".join(page.extract_text() for page in pages)


def _flat(content: str) -> str:
    return content.replace(" ", "").replace(" ", "").replace(" ", "")


# ------------------------------------------------------------------ reste à livrer


def test_100_then_60_then_the_remaining_40(
    api_client: TestClient,
    token: str,
    shop: DemoCompany,
    owner_engine: Engine,
) -> None:
    product = _make_product(api_client, token, stock="150", name=f"Ciment {uuid4().hex[:4]}")
    sale_id = _sale(api_client, token, (product, "100"))
    [item] = _items(api_client, token, sale_id)
    stock = _stock_of(api_client, token, product)
    assert _state(api_client, token, sale_id) is None

    left = _remaining(api_client, token, sale_id).json()
    assert left["has_remaining"] is True
    assert Decimal(left["lines"][0]["qty_remaining"]) == Decimal("100")

    first = _create(
        api_client,
        token,
        sale_id,
        lines=[{"sale_item_id": item, "qty_delivered": "60", "observation": "Sacs du haut"}],
    )
    assert first.status_code == 201, first.text
    assert _line(first.json(), item) == {
        "qty_ordered": Decimal("100"),
        "qty_delivered": Decimal("60"),
        "qty_remaining": Decimal("40"),
    }
    assert Decimal(_remaining(api_client, token, sale_id).json()["lines"][0]["qty_remaining"]) == 40
    # Un bon à livrer ne livre encore rien.
    assert _state(api_client, token, sale_id) == "not_delivered"
    assert _deliver(api_client, token, first.json()["id"]).status_code == 200
    assert _state(api_client, token, sale_id) == "partial"

    # « Livrer le reste » : le bon prérempli reprend les 40.
    second = _create(api_client, token, sale_id)
    assert second.status_code == 201, second.text
    assert _line(second.json(), item)["qty_delivered"] == Decimal("40")
    assert _line(second.json(), item)["qty_remaining"] == Decimal("0")
    assert _deliver(api_client, token, second.json()["id"]).status_code == 200
    assert _state(api_client, token, sale_id) == "delivered"
    assert _remaining(api_client, token, sale_id).json()["has_remaining"] is False

    # Plus de bon quand tout est livré.
    third = _create(api_client, token, sale_id)
    assert third.status_code == 409
    assert third.json()["error"]["code"] == "delivery_nothing_to_deliver"

    # Le premier bordereau garde son « reste 40 » une fois le second arrivé.
    again = api_client.get(
        f"/api/v1/delivery-notes/{first.json()['id']}", headers=auth_headers(token)
    ).json()
    assert _line(again, item)["qty_remaining"] == Decimal("40")
    # Aucun effet sur le stock : il est sorti à la vente.
    assert _stock_of(api_client, token, product) == stock
    assert_consistent(owner_engine, shop.company_id)


def test_more_than_the_remaining_is_refused_by_the_api_and_the_base(
    api_client: TestClient,
    token: str,
    shop: DemoCompany,
    session_factory: sessionmaker[Any],
) -> None:
    product = _make_product(api_client, token, stock="20")
    sale_id = _sale(api_client, token, (product, "10"))
    [item] = _items(api_client, token, sale_id)
    note = _create(api_client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "6"}])
    assert note.status_code == 201

    over = _create(api_client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "5"}])
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "delivery_qty_exceeds_remaining"
    assert over.json()["error"]["details"]["remaining"] == "4.000"
    negative = _create(
        api_client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "-1"}]
    )
    assert negative.status_code == 422
    nothing = _create(
        api_client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "0"}]
    )
    assert nothing.json()["error"]["code"] == "delivery_nothing_to_deliver"
    # En modifiant le bon : sa propre quantité reste à lui, pas plus.
    bigger = api_client.patch(
        f"/api/v1/delivery-notes/{note.json()['id']}",
        headers=auth_headers(token),
        json={"lines": [{"sale_item_id": item, "qty_delivered": "11"}]},
    )
    assert bigger.json()["error"]["code"] == "delivery_qty_exceeds_remaining"
    fine = api_client.patch(
        f"/api/v1/delivery-notes/{note.json()['id']}",
        headers=auth_headers(token),
        json={"lines": [{"sale_item_id": item, "qty_delivered": "10", "observation": "Tout"}]},
    )
    assert fine.status_code == 200, fine.text
    assert _line(fine.json(), item)["qty_delivered"] == Decimal("10")

    # La base, sans le service : une ligne au-delà du reste, et une quantité négative.
    ctx = TenantContext.bootstrap(shop.company_id)
    with (
        pytest.raises(Exception, match="exceeds what remains"),
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text("UPDATE delivery_note_lines SET qty_delivered = 11 WHERE delivery_note_id = :n"),
            {"n": note.json()["id"]},
        )
    with (
        pytest.raises(Exception, match="delivery_note_lines_qty_check"),
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text("UPDATE delivery_note_lines SET qty_delivered = -1 WHERE delivery_note_id = :n"),
            {"n": note.json()["id"]},
        )


def test_a_line_of_another_sale_is_refused(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    product = _make_product(api_client, token, stock="20")
    first = _sale(api_client, token, (product, "2"))
    second = _sale(api_client, token, (product, "2"))
    [foreign] = _items(api_client, token, second)
    refused = _create(
        api_client, token, first, lines=[{"sale_item_id": foreign, "qty_delivered": "1"}]
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "delivery_line_not_in_sale"

    note = _create(api_client, token, first).json()
    ctx = TenantContext.bootstrap(shop.company_id)
    with (
        pytest.raises(Exception, match="not in the sale"),
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text(
                "INSERT INTO delivery_note_lines "
                "(company_id, delivery_note_id, sale_item_id, qty_delivered) "
                "VALUES (:c, :n, :i, 1)"
            ),
            {"c": shop.company_id, "n": note["id"], "i": foreign},
        )


def test_a_cancelled_note_gives_back_its_remaining(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token, stock="20")
    sale_id = _sale(api_client, token, (product, "8"))
    [item] = _items(api_client, token, sale_id)
    note = _create(api_client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "5"}])
    assert Decimal(_remaining(api_client, token, sale_id).json()["lines"][0]["qty_remaining"]) == 3
    cancelled = api_client.post(
        f"/api/v1/delivery-notes/{note.json()['id']}/status",
        headers=auth_headers(token),
        json={"status": "cancelled"},
    )
    assert cancelled.status_code == 200
    assert Decimal(_remaining(api_client, token, sale_id).json()["lines"][0]["qty_remaining"]) == 8
    assert _state(api_client, token, sale_id) is None
    redo = _create(api_client, token, sale_id)
    assert _line(redo.json(), item)["qty_delivered"] == Decimal("8")
    # Un bon livré ou annulé ne bouge plus, ses lignes non plus.
    frozen = api_client.patch(
        f"/api/v1/delivery-notes/{note.json()['id']}",
        headers=auth_headers(token),
        json={"lines": [{"sale_item_id": item, "qty_delivered": "1"}]},
    )
    assert frozen.json()["error"]["code"] == "delivery_note_closed"


def test_two_notes_at_once_never_deliver_more_than_sold(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    """Deux bons de 60 lancés ensemble sur 100 vendus : un seul passe."""
    product = _make_product(api_client, token, stock="150")
    sale_id = _sale(api_client, token, (product, "100"))
    [item] = _items(api_client, token, sale_id)
    start = threading.Barrier(2)

    def create(_: int) -> int:
        with TestClient(app, base_url=TEST_BASE_URL) as client:
            start.wait()
            return int(
                _create(
                    client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "60"}]
                ).status_code
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(create, range(2)))
    assert codes == [201, 409]
    total = read_scalar_in_tenant(
        session_factory,
        shop.company_id,
        "SELECT sum(l.qty_delivered) FROM delivery_note_lines l "
        "JOIN delivery_notes n ON n.id = l.delivery_note_id WHERE n.sale_id = :id",
        {"id": sale_id},
    )
    assert Decimal(total) == Decimal("60")


def test_the_base_serialises_two_notes_without_the_service(
    api_client: TestClient, token: str, shop: DemoCompany, session_factory: sessionmaker[Any]
) -> None:
    """Le trigger verrouille la vente : la seconde transaction attend la première, relit
    sa ligne, et refuse le dépassement — sans aucun verrou posé par le service."""
    product = _make_product(api_client, token, stock="150")
    sale_id = _sale(api_client, token, (product, "100"))
    [item] = _items(api_client, token, sale_id)
    notes = [
        _create(api_client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "1"}])
    ]
    notes.append(
        _create(api_client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "1"}])
    )
    ids = [note.json()["id"] for note in notes]
    ctx = TenantContext.bootstrap(shop.company_id)
    first_done = threading.Event()
    errors: list[str] = []

    def raise_to(note_id: str, wait: bool) -> None:
        try:
            with tenant_transaction(ctx, session_factory=session_factory) as session:
                session.execute(
                    text(
                        "UPDATE delivery_note_lines SET qty_delivered = 60 "
                        "WHERE delivery_note_id = :n"
                    ),
                    {"n": note_id},
                )
                if wait:
                    first_done.set()
                    threading.Event().wait(0.5)
        except Exception as exc:
            errors.append(str(exc))

    holder = threading.Thread(target=raise_to, args=(ids[0], True))
    holder.start()
    first_done.wait(5)
    raise_to(ids[1], False)
    holder.join()
    assert len(errors) == 1 and "exceeds what remains" in errors[0]


def test_a_return_lowers_what_is_left_to_deliver(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token, stock="30")
    sale_id = _sale(api_client, token, (product, "10"))
    [item] = _items(api_client, token, sale_id)
    first = _create(
        api_client, token, sale_id, lines=[{"sale_item_id": item, "qty_delivered": "4"}]
    )
    assert _deliver(api_client, token, first.json()["id"]).status_code == 200
    returned = api_client.post(
        f"/api/v1/sales/{sale_id}/returns",
        headers=write_headers(token),
        json={"lines": [{"sale_item_id": item, "qty": "3"}], "reason": "Abîmé"},
    )
    assert returned.status_code == 201, returned.text
    left = _remaining(api_client, token, sale_id).json()["lines"][0]
    assert (Decimal(left["qty_ordered"]), Decimal(left["qty_remaining"])) == (7, 3)
    assert _state(api_client, token, sale_id) == "partial"
    rest = _create(api_client, token, sale_id)
    assert _line(rest.json(), item)["qty_delivered"] == Decimal("3")
    assert _deliver(api_client, token, rest.json()["id"]).status_code == 200
    assert _state(api_client, token, sale_id) == "delivered"
    # Rendu après une livraison complète : le reste reste à 0, le retour passe.
    again = api_client.post(
        f"/api/v1/sales/{sale_id}/returns",
        headers=write_headers(token),
        json={"lines": [{"sale_item_id": item, "qty": "2"}], "reason": "Trop"},
    )
    assert again.status_code == 201, again.text
    assert _state(api_client, token, sale_id) == "delivered"
    assert _remaining(api_client, token, sale_id).json()["has_remaining"] is False


def test_the_state_reads_partial_when_one_line_of_two_is_delivered(
    api_client: TestClient, token: str
) -> None:
    cement = _make_product(api_client, token, stock="20")
    iron = _make_product(api_client, token, stock="20")
    sale_id = _sale(api_client, token, (cement, "2"), (iron, "3"))
    cement_item, iron_item = _items(api_client, token, sale_id)
    note = _create(
        api_client,
        token,
        sale_id,
        lines=[{"sale_item_id": cement_item, "qty_delivered": "2"}],
    )
    assert _line(note.json(), iron_item)["qty_delivered"] == 0
    _deliver(api_client, token, note.json()["id"])
    assert _state(api_client, token, sale_id) == "partial"
    listed = api_client.get(
        "/api/v1/sales", params={"page_size": 100}, headers=auth_headers(token)
    ).json()["items"]
    assert next(sale for sale in listed if sale["id"] == sale_id)["delivery_state"] == "partial"


# ------------------------------------------------------------------ bordereau PDF


def test_the_slip_prints_columns_reservations_and_the_shop_email(
    api_client: TestClient, token: str
) -> None:
    email = f"boutique-{uuid4().hex[:4]}@exemple.sn"
    patched = api_client.patch(
        "/api/v1/companies/me", headers=auth_headers(token), json={"email": email}
    )
    assert patched.status_code == 200 and patched.json()["email"] == email
    shown = f"Fer {uuid4().hex[:4]}"
    hidden = f"Tuyau {uuid4().hex[:4]}"
    cement = _make_product(api_client, token, stock="20", name=shown)
    pipe = _make_product(api_client, token, stock="20", name=hidden)
    sale_id = _sale(api_client, token, (cement, "5"), (pipe, "2"))
    cement_item, _ = _items(api_client, token, sale_id)
    note = _create(
        api_client,
        token,
        sale_id,
        lines=[{"sale_item_id": cement_item, "qty_delivered": "3", "observation": "Sacs secs"}],
    ).json()

    content = _pdf(api_client, token, note["id"])
    for header in ("DESCRIPTION", "QTÉ COMMANDÉE", "QTÉ LIVRÉE", "RESTE À LIVRER", "OBSERVATIONS"):
        assert header in content.replace("\n", " "), header
    assert "DÉSIGNATION" not in content
    assert shown in content and "Sacs secs" in content
    # La ligne à 0 ne s'imprime pas.
    assert hidden not in content
    assert email in content
    assert "Visa du client" in content and "Visa du fournisseur" in content
    assert "Reçu le" in content and "Livré le" in content and "Réserves" in content
    # Réserves vides : des pointillés à remplir à la main.
    assert "......" in content

    done = _deliver(api_client, token, note["id"], reservations="Deux sacs déchirés")
    assert done.status_code == 200 and done.json()["reservations"] == "Deux sacs déchirés"
    delivered = _pdf(api_client, token, note["id"])
    assert "Deux sacs déchirés" in delivered and "5 décembre 2026" in delivered
    # Les réserves ne se notent qu'au passage à « livré ».
    other = _create(api_client, token, sale_id).json()
    refused = api_client.post(
        f"/api/v1/delivery-notes/{other['id']}/status",
        headers=auth_headers(token),
        json={"status": "in_transit", "reservations": "rien"},
    )
    assert refused.status_code == 422


def test_shown_prices_follow_the_delivered_quantity(api_client: TestClient, token: str) -> None:
    product = _make_product(api_client, token, stock="20", unit_price="1000")
    sale_id = _sale(api_client, token, (product, "4"))
    [item] = _items(api_client, token, sale_id)
    note = _create(
        api_client,
        token,
        sale_id,
        show_prices=True,
        lines=[{"sale_item_id": item, "qty_delivered": "1"}],
    ).json()
    line = next(line for line in note["lines"] if line["sale_item_id"] == item)
    sale_line = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()[
        "items"
    ][0]
    assert Decimal(line["amount"]) == Decimal(sale_line["line_total"]) / 4
    assert Decimal(note["total"]) == Decimal(line["amount"])
    assert "MONTANT" in _pdf(api_client, token, note["id"])


def test_the_shop_email_is_checked_and_reaches_the_invoice_and_quote(
    api_client: TestClient, token: str
) -> None:
    bad = api_client.patch(
        "/api/v1/companies/me", headers=auth_headers(token), json={"email": "pas-un-email"}
    )
    assert bad.status_code == 422
    email = f"contact-{uuid4().hex[:4]}@exemple.sn"
    api_client.patch("/api/v1/companies/me", headers=auth_headers(token), json={"email": email})
    product = _make_product(api_client, token, stock="5")
    sale_id = _sale(api_client, token, (product, "1"))
    invoice = api_client.get(
        f"/api/v1/sales/{sale_id}/receipt/pdf", params={"format": "a4"}, headers=auth_headers(token)
    )
    text_of = "\n".join(
        page.extract_text() for page in PdfReader(io.BytesIO(invoice.content)).pages
    )
    assert email in text_of
    receipt = api_client.get(f"/api/v1/sales/{sale_id}/receipt", headers=auth_headers(token))
    assert receipt.json()["company"]["email"] == email
    cleared = api_client.patch(
        "/api/v1/companies/me", headers=auth_headers(token), json={"email": ""}
    )
    assert cleared.status_code == 200 and cleared.json()["email"] is None


# ------------------------------------------------------------------ isolation


def test_another_shop_never_sees_nor_writes_our_lines(
    api_client: TestClient,
    token: str,
    shop: DemoCompany,
    other: DemoCompany,
    session_factory: sessionmaker[Any],
) -> None:
    product = _make_product(api_client, token, stock="20")
    sale_id = _sale(api_client, token, (product, "4"))
    [item] = _items(api_client, token, sale_id)
    note = _create(api_client, token, sale_id).json()

    theirs = login_token(api_client, other)
    assert _remaining(api_client, theirs, sale_id).status_code == 404
    assert (
        api_client.get(
            f"/api/v1/delivery-notes/{note['id']}", headers=auth_headers(theirs)
        ).status_code
        == 404
    )
    assert (
        read_scalar_in_tenant(
            session_factory,
            other.company_id,
            "SELECT count(*) FROM delivery_note_lines WHERE delivery_note_id = :n",
            {"n": note["id"]},
        )
        == 0
    )
    # Écrire chez A depuis le contexte de B : le bon de A est invisible au trigger (refus
    # « fermé »), et la RLS refuserait la ligne de toute façon.
    ctx = TenantContext.bootstrap(other.company_id)
    with (
        pytest.raises(Exception, match="row-level security|violates foreign key|closed"),
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text(
                "INSERT INTO delivery_note_lines "
                "(company_id, delivery_note_id, sale_item_id, qty_delivered) "
                "VALUES (:c, :n, :i, 1)"
            ),
            {"c": shop.company_id, "n": note["id"], "i": item},
        )
    # Et sous le contexte de B avec son propre identifiant : la clé étrangère composite.
    with (
        pytest.raises(Exception, match="violates foreign key|not in the sale|closed"),
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text(
                "INSERT INTO delivery_note_lines "
                "(company_id, delivery_note_id, sale_item_id, qty_delivered) "
                "VALUES (:c, :n, :i, 1)"
            ),
            {"c": other.company_id, "n": note["id"], "i": item},
        )
