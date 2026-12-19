"""Unités m², m³ et seau ; décimales selon l'unité (prompt 50, bloc N, ADR 0150).

Une seule règle (`app/core/units.py`) : ce qui se mesure (kg, litre, mètre, m², m³) accepte
trois décimales, ce qui se compte (pièce, carton, paquet, sac, bouteille, seau) des
entiers seulement. Le serveur refuse « 2,5 seaux » à chaque saisie ; un ancien reste
décimal n'est jamais réécrit, et ce qui le solde passe.
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from tests.conftest import DemoCompany, auth_headers, write_headers
from tests.integration.test_sales_api import _add_line, _draft
from tests.integration.test_stock_locations import (
    _activate,
    _locations,
    _transfer,
    new_business_shop,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def shop(
    api_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> tuple[DemoCompany, str]:
    """Business : les devis et le dépôt font partie des saisies contrôlées."""
    return new_business_shop(api_client, platform_session_factory)


def _product(client: TestClient, token: str, unit: str, *, stock: str | None = None) -> str:
    created = client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": f"Article {uuid4().hex[:8]}", "unit_price": "1000", "unit": unit},
    )
    assert created.status_code == 201, created.text
    product_id = str(created.json()["id"])
    if stock is not None:
        moved = _movement(client, token, product_id, "initial", stock, unit_cost="600")
        assert moved.status_code == 201, moved.text
    return product_id


def _movement(
    client: TestClient, token: str, product_id: str, kind: str, qty: str, **extra: Any
) -> Any:
    body: dict[str, Any] = {"product_id": product_id, "type": kind, "qty_delta": qty, **extra}
    if kind in ("loss", "adjustment") and "reason_code" not in extra:
        body["reason_code"] = "damaged" if kind == "loss" else "count_error"
    return client.post("/api/v1/inventory/movements", headers=auth_headers(token), json=body)


def _whole_refusal(response: Any) -> dict[str, Any]:
    assert response.status_code == 422, response.text
    error: dict[str, Any] = response.json()["error"]
    assert error["code"] == "whole_quantity_required"
    return error


def _confirm(client: TestClient, token: str, sale_id: str, paid: str) -> dict[str, Any]:
    response = client.post(
        f"/api/v1/sales/{sale_id}/confirm",
        headers=write_headers(token),
        json={"paid_amount": paid, "method": "cash"},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _pdf_text(content: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


def _stock(client: TestClient, token: str, product_id: str) -> Decimal:
    response = client.get(
        "/api/v1/inventory/stock", params={"product_id": product_id}, headers=auth_headers(token)
    )
    assert response.status_code == 200, response.text
    return Decimal(response.json()["items"][0]["qty_on_hand"])


# ------------------------------------------------------------------ unités nouvelles


def test_tiles_sell_by_the_square_metre_with_decimals(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    """« Carreaux » au m² : 12,5 m² se vendent. La facture A4 écrit l'unité ; le ticket,
    aux lignes courtes de la maquette 05 (ADR 0112), la quantité seule."""
    _, token = shop
    tiles = _product(api_client, token, "m2", stock="40.5")
    sale_id = _draft(api_client, token)
    assert _add_line(api_client, token, sale_id, tiles, qty="12.5").status_code == 201
    _confirm(api_client, token, sale_id, "12500")
    assert _stock(api_client, token, tiles) == Decimal("28.000")

    def receipt(kind: str) -> str:
        pdf = api_client.get(
            f"/api/v1/sales/{sale_id}/receipt/pdf",
            params={"format": kind},
            headers=auth_headers(token),
        )
        assert pdf.status_code == 200, pdf.text
        return _pdf_text(pdf.content)

    assert "12,5 m²" in receipt("a4")
    assert "12,5 m² x 1 000" in receipt("ticket")


def test_a_cubic_metre_also_takes_decimals(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    _, token = shop
    sand = _product(api_client, token, "m3", stock="3.25")
    sale_id = _draft(api_client, token)
    assert _add_line(api_client, token, sale_id, sand, qty="0.75").status_code == 201


def test_paint_is_sold_by_the_whole_bucket(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    """« Peinture » au seau : 3 seaux oui, 2,5 seaux non, avec un message clair."""
    _, token = shop
    paint = _product(api_client, token, "seau", stock="10")
    sale_id = _draft(api_client, token)
    error = _whole_refusal(_add_line(api_client, token, sale_id, paint, qty="2.5"))
    assert error["message"] == (
        "Cet article se compte par seau : la quantité doit être un nombre entier."
    )
    assert error["details"]["product_id"] == paint

    item = _add_line(api_client, token, sale_id, paint, qty="3")
    assert item.status_code == 201, item.text
    url = f"/api/v1/sales/{sale_id}/items/{item.json()['id']}"
    _whole_refusal(api_client.patch(url, headers=auth_headers(token), json={"qty": "1.5"}))
    assert api_client.patch(url, headers=auth_headers(token), json={"qty": "1"}).status_code == 200


def test_every_counted_unit_refuses_a_decimal(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    _, token = shop
    for unit in ("piece", "carton", "paquet", "sac", "bouteille", "seau"):
        product_id = _product(api_client, token, unit, stock="5")
        sale_id = _draft(api_client, token)
        _whole_refusal(_add_line(api_client, token, sale_id, product_id, qty="0.5"))
    for unit in ("kg", "litre", "metre", "m2", "m3"):
        product_id = _product(api_client, token, unit, stock="5")
        sale_id = _draft(api_client, token)
        assert _add_line(api_client, token, sale_id, product_id, qty="0.5").status_code == 201


def test_quotes_deliveries_and_opening_stock_refuse_a_decimal_bucket(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    _, token = shop
    paint = _product(api_client, token, "seau", stock="10")

    quote = api_client.post(
        "/api/v1/quotes",
        headers=auth_headers(token),
        json={"customer_name": "Awa", "lines": [{"product_id": paint, "qty": "2.5"}]},
    )
    _whole_refusal(quote)

    supplier = api_client.post(
        "/api/v1/suppliers", headers=auth_headers(token), json={"name": "Grossiste"}
    ).json()["id"]
    delivery = api_client.post(
        "/api/v1/inventory/deliveries",
        headers=write_headers(token),
        json={
            "supplier_id": supplier,
            "payment_mode": "now",
            "lines": [{"product_id": paint, "qty": "2.5", "unit_cost": "5000"}],
        },
    )
    _whole_refusal(delivery)

    opening = api_client.post(
        "/api/v1/inventory/products",
        headers=auth_headers(token),
        json={
            "name": f"Peinture {uuid4().hex[:6]}",
            "unit": "seau",
            "unit_price": "8000",
            "cost_price": "5000",
            "opening_qty": "1.5",
        },
    )
    _whole_refusal(opening)
    _whole_refusal(_movement(api_client, token, paint, "loss", "-0.5"))
    assert _stock(api_client, token, paint) == Decimal("10.000"), "rien n'a bougé"


def test_a_return_and_a_transfer_refuse_half_a_bucket(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    _, token = shop
    paint = _product(api_client, token, "seau", stock="10")
    sale_id = _draft(api_client, token)
    item_id = _add_line(api_client, token, sale_id, paint, qty="3").json()["id"]
    _confirm(api_client, token, sale_id, "3000")
    returned = api_client.post(
        f"/api/v1/sales/{sale_id}/returns",
        headers=write_headers(token),
        json={"lines": [{"sale_item_id": item_id, "qty": "1.5"}]},
    )
    _whole_refusal(returned)

    _activate(api_client, token)
    places = _locations(api_client, token)
    _whole_refusal(_transfer(api_client, token, places["store"], places["reserve"], paint, "2.5"))
    moved = _transfer(api_client, token, places["store"], places["reserve"], paint, "2")
    assert moved.status_code == 201, moved.text


# ------------------------------------------------------ anciens restes décimaux


def _make_legacy_bucket(owner_engine: Engine, company_id: UUID, product_id: str) -> None:
    """Un article qui avait 2,5 kg passe au seau sans la garde : l'état d'avant le lot.

    La garde est retirée et remise dans la même transaction : aucune autre session ne la
    voit absente.
    """
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)}
        )
        connection.execute(text("ALTER TABLE products DISABLE TRIGGER products_guard_whole_unit"))
        connection.execute(
            text("UPDATE products SET unit = 'seau' WHERE id = :p"), {"p": product_id}
        )
        connection.execute(text("ALTER TABLE products ENABLE TRIGGER products_guard_whole_unit"))


def test_a_unit_that_counts_needs_a_whole_stock(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    """Changer kg → seau avec 2,5 en stock : 409, réglé en base (`CG073`)."""
    _, token = shop
    product_id = _product(api_client, token, "kg", stock="2.5")
    refused = api_client.patch(
        f"/api/v1/products/{product_id}", headers=auth_headers(token), json={"unit": "seau"}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "unit_needs_whole_stock"

    corrected = _movement(api_client, token, product_id, "loss", "-0.5")
    assert corrected.status_code == 201, corrected.text
    accepted = api_client.patch(
        f"/api/v1/products/{product_id}", headers=auth_headers(token), json={"unit": "seau"}
    )
    assert accepted.status_code == 200, accepted.text


def test_the_guard_holds_in_the_database(
    shop: tuple[DemoCompany, str], api_client: TestClient, owner_engine: Engine
) -> None:
    """Attaque directe : un UPDATE de l'unité est refusé par le trigger, pas par l'API."""
    company, token = shop
    product_id = _product(api_client, token, "litre", stock="1.5")
    with (
        pytest.raises(Exception, match="CG073|n'est pas un nombre entier"),
        owner_engine.begin() as connection,
    ):
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"),
            {"c": str(company.company_id)},
        )
        connection.execute(
            text("UPDATE products SET unit = 'bouteille' WHERE id = :p"), {"p": product_id}
        )


def test_an_old_decimal_stock_is_never_rewritten_but_can_be_settled(
    api_client: TestClient, shop: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    company, token = shop
    product_id = _product(api_client, token, "kg", stock="2.5")
    _make_legacy_bucket(owner_engine, company.company_id, product_id)
    assert _stock(api_client, token, product_id) == Decimal("2.500"), "jamais réécrit"

    _whole_refusal(_movement(api_client, token, product_id, "loss", "-0.3"))
    # Une perte entière garde le reste décimal : permise, elle ne crée rien de nouveau.
    assert _movement(api_client, token, product_id, "loss", "-1").status_code == 201
    # Ramener à un entier, dans un sens ou dans l'autre, solde le reste.
    settled = _movement(api_client, token, product_id, "adjustment", "0.5")
    assert settled.status_code == 201, settled.text
    assert _stock(api_client, token, product_id) == Decimal("2.000")


def test_the_last_decimal_rest_of_an_old_sale_can_be_returned(
    api_client: TestClient, shop: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    """Vente ancienne de 2,5 (unité devenue seau) : on rend 2,5 d'un coup, pas 1,5."""
    company, token = shop
    product_id = _product(api_client, token, "kg", stock="5")
    sale_id = _draft(api_client, token)
    item_id = _add_line(api_client, token, sale_id, product_id, qty="2.5").json()["id"]
    _confirm(api_client, token, sale_id, "2500")
    _make_legacy_bucket(owner_engine, company.company_id, product_id)

    def give_back(qty: str) -> Any:
        return api_client.post(
            f"/api/v1/sales/{sale_id}/returns",
            headers=write_headers(token),
            json={"lines": [{"sale_item_id": item_id, "qty": qty}]},
        )

    _whole_refusal(give_back("1.5"))
    returned = give_back("2.5")
    assert returned.status_code == 201, returned.text


def test_documents_say_category_and_write_the_new_units(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    """PDF du stock et devis : « Catégorie », jamais « rayon » ; « 3 seaux », « 2,5 m² »."""
    _, token = shop
    tiles = _product(api_client, token, "m2", stock="10")
    paint = _product(api_client, token, "seau", stock="10")

    stock = api_client.get("/api/v1/analytics/stock/pdf", headers=auth_headers(token))
    assert stock.status_code == 200, stock.text
    stock_text = _pdf_text(stock.content)
    assert "rayon" not in stock_text.casefold()
    assert "catégorie" in stock_text.casefold()

    quote = api_client.post(
        "/api/v1/quotes",
        headers=auth_headers(token),
        json={
            "customer_name": "Awa",
            "lines": [{"product_id": tiles, "qty": "2.5"}, {"product_id": paint, "qty": "3"}],
        },
    )
    assert quote.status_code == 201, quote.text
    pdf = api_client.get(f"/api/v1/quotes/{quote.json()['id']}/pdf", headers=auth_headers(token))
    assert pdf.status_code == 200, pdf.text
    quote_text = _pdf_text(pdf.content)
    assert "2,5 m²" in quote_text
    assert "3 seaux" in quote_text
