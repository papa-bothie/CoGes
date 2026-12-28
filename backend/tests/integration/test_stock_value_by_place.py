"""Valeur du stock par lieu (prompt 53, ADR 0155).

Une seule réponse porte la boutique, le dépôt et le total : boutique + dépôt = total au
centime **et** une fois chaque chiffre arrondi au franc, comme l'écran et les PDF les
écrivent. Le total ne change pas. Les valeurs par lieu sont au gérant seul.
"""

from __future__ import annotations

import io
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy.orm import sessionmaker

from app.core import display
from app.modules.inventory.service import split_value
from tests.conftest import DemoCompany, auth_headers, create_user_with_role, write_headers
from tests.integration.test_stock_locations import (
    _activate,
    _deliver,
    _line,
    _locations,
    _product,
    _supplier,
    _transfer,
    new_business_shop,
)

pytestmark = pytest.mark.usefixtures("app_bound_to_test_database")

PLACE_FIELDS = (
    "store_value",
    "reserve_value",
    "store_incomplete_count",
    "reserve_incomplete_count",
)


@pytest.fixture
def depot(
    api_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> tuple[DemoCompany, str, dict[str, str]]:
    shop, token = new_business_shop(api_client, platform_session_factory)
    _activate(api_client, token)
    return shop, token, _locations(api_client, token)


def _summary(client: TestClient, token: str, location: str | None = None) -> dict[str, Any]:
    response = client.get(
        "/api/v1/inventory/stock/summary",
        params={"location": location} if location else {},
        headers=auth_headers(token),
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _franc(value: Decimal) -> Decimal:
    return value.quantize(Decimal(1), rounding=ROUND_HALF_UP)


def _assert_adds_up(body: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal]:
    store, reserve, total = (
        Decimal(body[key]) for key in ("store_value", "reserve_value", "stock_value")
    )
    assert store + reserve == total
    assert _franc(store) + _franc(reserve) == _franc(total), "les chiffres affichés"
    return store, reserve, total


def _stock(client: TestClient, token: str, places: dict[str, str], rows: list[Any]) -> list[str]:
    """Des articles `(boutique, dépôt, coût)`."""
    ids = []
    for store, reserve, cost in rows:
        product_id = _product(client, token)
        for kind, qty in (("store", store), ("reserve", reserve)):
            if Decimal(qty):
                response = _deliver(client, token, product_id, qty, cost, places[kind])
                assert response.status_code == 201, response.text
        ids.append(product_id)
    return ids


@pytest.mark.parametrize(
    ("total", "reserve", "expected"),
    [
        # Deux moitiés de franc : arrondies chacune, elles feraient 1 F de trop.
        ("3.00", "1.50", ("1.00", "2.00")),
        ("201.00", "100.50", ("100.00", "101.00")),
        # Un lieu vide vaut 0, l'autre garde le total au centime.
        ("100.60", "0.00", ("100.60", "0.00")),
        ("100.60", "100.60", ("0.00", "100.60")),
        # Jamais de valeur négative en boutique.
        ("100.60", "100.55", ("0.00", "100.60")),
        ("0.90", "0.40", ("0.90", "0.00")),
    ],
)
def test_the_split_always_falls_right(total: str, reserve: str, expected: tuple[str, str]) -> None:
    store, depot_value = split_value(Decimal(total), Decimal(reserve))
    assert (store, depot_value) == (Decimal(expected[0]), Decimal(expected[1]))


def test_every_split_adds_up_to_the_franc() -> None:
    for total in range(0, 420, 7):
        for reserve in range(0, total + 1):
            t = Decimal(total) / 100
            store, depot_value = split_value(t, Decimal(reserve) / 100)
            assert store >= 0 and depot_value >= 0
            assert store + depot_value == t
            assert _franc(store) + _franc(depot_value) == _franc(t)


def test_store_plus_depot_is_the_total_with_cents(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str]]
) -> None:
    _, token, places = depot
    ids = _stock(
        api_client,
        token,
        places,
        [("3", "5", "333.3333"), ("1", "1", "100.5"), ("7", "0", "12.7777"), ("0", "9", "0.0555")],
    )
    body = _summary(api_client, token)
    store, reserve, total = _assert_adds_up(body)
    # Le total reste la somme des articles, comme avant.
    lines = [_line(api_client, token, product_id) for product_id in ids]
    assert total == sum(Decimal(line["stock_value"]) for line in lines)
    for line in lines:
        _assert_adds_up(line)
    # Chaque lieu = sa quantité × le coût moyen, à un franc d'arrondi.
    assert abs(reserve - (5 * Decimal("333.3333") + Decimal("100.5") + 9 * Decimal("0.0555"))) <= 1
    # La vue d'un lieu donne le même chiffre que la réponse unique.
    assert Decimal(_summary(api_client, token, "store")["stock_value"]) == store
    assert Decimal(_summary(api_client, token, "reserve")["stock_value"]) == reserve


def test_the_figures_of_the_screen(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str]]
) -> None:
    _, token, places = depot
    (product_id,) = _stock(api_client, token, places, [("8", "30", "5000")])
    assert _assert_adds_up(_line(api_client, token, product_id)) == (40000, 150000, 190000)
    assert _assert_adds_up(_summary(api_client, token)) == (40000, 150000, 190000)


def test_a_transfer_moves_the_value_and_keeps_the_total(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str]]
) -> None:
    _, token, places = depot
    (product_id,) = _stock(api_client, token, places, [("3", "20", "333.3333")])
    before = _assert_adds_up(_summary(api_client, token))
    moved = _transfer(api_client, token, places["reserve"], places["store"], product_id, "10")
    assert moved.status_code == 201, moved.text
    after = _assert_adds_up(_summary(api_client, token))
    assert after[2] == before[2]
    assert abs((after[0] - before[0]) - Decimal("3333.33")) <= 1
    everything = _transfer(api_client, token, places["reserve"], places["store"], product_id, "10")
    assert everything.status_code == 201, everything.text
    assert _assert_adds_up(_summary(api_client, token)) == (before[2], 0, before[2])


def test_articles_without_a_purchase_price_are_counted_by_place(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str]]
) -> None:
    _, token, places = depot
    _stock(api_client, token, places, [("2", "2", "100")])

    def deliver_unknown(kind: str, product_id: str) -> None:
        response = api_client.post(
            "/api/v1/inventory/deliveries",
            headers=write_headers(token),
            json={
                "supplier_id": _supplier(api_client, token),
                "lines": [{"product_id": product_id, "qty": "4", "unit_cost": None}],
                "payment_mode": "now",
                "location_id": places[kind],
            },
        )
        assert response.status_code == 201, response.text

    in_store, in_depot, in_both = (_product(api_client, token) for _ in range(3))
    deliver_unknown("store", in_store)
    deliver_unknown("reserve", in_depot)
    deliver_unknown("store", in_both)
    deliver_unknown("reserve", in_both)

    body = _summary(api_client, token)
    assert body["incomplete_count"] == 3
    assert body["store_incomplete_count"] == 2
    assert body["reserve_incomplete_count"] == 2
    assert _assert_adds_up(body) == (200, 200, 400), "jamais comptés à 0 F en silence"
    line = _line(api_client, token, in_depot)
    assert line["store_value"] is None and line["reserve_value"] is None


def test_place_values_are_for_the_manager_only(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str]]
) -> None:
    shop, token, places = depot
    (product_id,) = _stock(api_client, token, places, [("8", "30", "5000")])
    for role, sees_total in (("vendeur", False), ("comptable", True)):
        reader = create_user_with_role(
            api_client, token, shop, role=role, email=f"{role}-{uuid4().hex[:8]}@t.sn"
        )
        body = _summary(api_client, reader)
        assert [body[key] for key in PLACE_FIELDS] == [None] * 4, role
        # Le comptable garde le total, comme avant (ADR 0137) ; jamais un lieu seul.
        assert (body["stock_value"] is not None) is sees_total, role
        for place in ("store", "reserve"):
            alone = _summary(api_client, reader, place)
            assert alone["stock_value"] is None, role
            assert [alone[key] for key in PLACE_FIELDS] == [None] * 4, role
            assert Decimal(alone["place_qty"]) > 0, "les quantités restent visibles"
        line = _line(api_client, reader, product_id)
        assert line["store_value"] is None and line["reserve_value"] is None, role
        assert {Decimal(place["qty_on_hand"]) for place in line["locations"]} == {8, 30}


def test_a_shop_without_depot_has_no_place_value(api_client: TestClient, alpha_token: str) -> None:
    body = _summary(api_client, alpha_token)
    assert [body[key] for key in PLACE_FIELDS] == [None] * 4
    assert body["stock_value"] is not None
    items = api_client.get("/api/v1/inventory/stock", headers=auth_headers(alpha_token)).json()
    assert all(
        item["store_value"] is None and item["reserve_value"] is None for item in items["items"]
    )


def test_the_exports_of_a_place_say_what_the_screen_says(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str]]
) -> None:
    _, token, places = depot
    ids = _stock(api_client, token, places, [("3", "5", "333.3333"), ("1", "1", "100.5")])
    screen = _summary(api_client, token)
    lines = [_line(api_client, token, product_id) for product_id in ids]
    for location, key in (
        ("store", "store_value"),
        ("reserve", "reserve_value"),
        ("all", "stock_value"),
    ):
        params = {"location": location}
        sheet = api_client.get(
            "/api/v1/analytics/stock/xlsx", params=params, headers=auth_headers(token)
        )
        assert sheet.status_code == 200, sheet.text
        book = load_workbook(io.BytesIO(sheet.content), read_only=True).active
        assert book is not None
        rows = [list(row) for row in book.iter_rows(values_only=True)]
        assert Decimal(str(rows[-1][-1])) == Decimal(screen[key]), location
        by_name = {row[0]: Decimal(str(row[-1])) for row in rows[1:-1]}
        assert by_name == {line["name"]: Decimal(line[key]) for line in lines}, location

        pdf = api_client.get(
            "/api/v1/analytics/stock/pdf", params=params, headers=auth_headers(token)
        )
        assert pdf.status_code == 200, pdf.text
        text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf.content)).pages)
        plain = "".join(text.split())
        for value in (screen[key], *(line[key] for line in lines)):
            assert "".join(display.amount(Decimal(value)).split()) in plain, (location, value)


def test_another_shop_never_moves_these_values(
    api_client: TestClient,
    depot: tuple[DemoCompany, str, dict[str, str]],
    platform_session_factory: sessionmaker[Any],
) -> None:
    _, token, places = depot
    _stock(api_client, token, places, [("8", "30", "5000")])
    before = _summary(api_client, token)
    _, other = new_business_shop(api_client, platform_session_factory)
    _activate(api_client, other)
    _stock(api_client, other, _locations(api_client, other), [("1", "2", "700")])
    assert _summary(api_client, token) == before
    assert _assert_adds_up(_summary(api_client, other)) == (700, 1400, 2100)
