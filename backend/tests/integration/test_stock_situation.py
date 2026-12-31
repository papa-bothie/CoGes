"""Situation du stock à imprimer (prompt 54, bloc S, ADR 0160).

Des filtres (lieu, catégories, en stock, à surveiller), les valeurs au choix du gérant, un
total par catégorie dont la somme est le total général. Les documents sont relus (pypdf,
openpyxl) et comparés à l'écran Stock.
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy.orm import sessionmaker

from app.core import queue
from app.modules.analytics import reports, spreadsheets
from app.workers.tasks import exports as export_tasks
from tests.conftest import DemoCompany, auth_headers, create_user_with_role, write_headers
from tests.integration.test_stock_locations import (
    _activate,
    _deliver,
    _locations,
    _product,
    _transfer,
    new_business_shop,
)

pytestmark = pytest.mark.usefixtures("app_bound_to_test_database")

PDF = "/api/v1/analytics/stock/pdf"
XLSX = "/api/v1/analytics/stock/xlsx"


def _text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    text = "\n".join(page.extract_text() for page in reader.pages)
    return " ".join(text.replace("\u00a0", " ").replace("\u202f", " ").split())


def _sheets(content: bytes) -> dict[str, list[list[Any]]]:
    book = load_workbook(io.BytesIO(content))
    return {
        sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)]
        for sheet in book.worksheets
    }


def _category(client: TestClient, token: str, name: str, parent: str | None = None) -> str:
    created = client.post(
        "/api/v1/categories",
        headers=auth_headers(token),
        json={"name": name, **({"parent_id": parent} if parent else {})},
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


class World:
    """Boutique Business avec dépôt.

    Boissons : Bissap 8 + 30 à 333,3333 F ; Boissons > Eau : Kirène 3 (seuil 5) à 100,5 F.
    Riz : Riz brisé 1 + 1 à 0,75 F ; Riz épuisé à 0. Sans catégorie : « =1+1 », 4 à 10 F,
    et Savon, 6 sans prix d'achat ; Recharge, non suivie.
    """

    def __init__(self, client: TestClient, shop: DemoCompany, token: str) -> None:
        self.client, self.shop, self.token = client, shop, token
        _activate(client, token)
        self.places = _locations(client, token)
        self.drinks = _category(client, token, "Boissons")
        self.water = _category(client, token, "Eau", self.drinks)
        self.rice = _category(client, token, "Riz")
        self._stock("Bissap", self.drinks, store="8", reserve="30", cost="333.3333")
        self._stock("Kirène", self.water, store="3", cost="100.5", reorder_point="5")
        self._stock("Riz brisé", self.rice, store="1", reserve="1", cost="0.75")
        _product(client, token, name="Riz épuisé", category_id=self.rice)
        self._stock("=1+1", None, store="4", cost="10")
        soap = client.post(
            "/api/v1/inventory/products",
            headers=write_headers(token),
            json={"name": "Savon", "unit_price": "1000", "unit": "sac", "opening_qty": "6"},
        )
        assert soap.status_code == 201, soap.text
        _product(client, token, name="Recharge", is_stock_tracked=False)

    def _stock(
        self,
        name: str,
        category: str | None,
        *,
        store: str,
        cost: str,
        reserve: str = "0",
        **body: Any,
    ) -> None:
        extra = {"category_id": category} if category else {}
        product = _product(self.client, self.token, name=name, **extra, **body)
        total = str(Decimal(store) + Decimal(reserve))
        done = _deliver(self.client, self.token, product, total, cost, self.places["store"])
        assert done.status_code == 201, done.text
        if Decimal(reserve):
            moved = _transfer(
                self.client,
                self.token,
                self.places["store"],
                self.places["reserve"],
                product,
                reserve,
            )
            assert moved.status_code == 201, moved.text

    def get(self, path: str, token: str | None = None, **params: Any) -> Any:
        return self.client.get(path, params=params, headers=auth_headers(token or self.token))

    def pdf(self, token: str | None = None, **params: Any) -> str:
        response = self.get(PDF, token, **params)
        assert response.status_code == 200, response.text
        return _text(response.content)

    def book(self, token: str | None = None, **params: Any) -> dict[str, list[list[Any]]]:
        response = self.get(XLSX, token, **params)
        assert response.status_code == 200, response.text
        return _sheets(response.content)

    def names(self, **params: Any) -> set[str]:
        """Les articles du classeur, qui doivent aussi être ceux du PDF."""
        rows = next(iter(self.book(**params).values()))
        found = {str(row[0]) for row in rows[1:]} - {"Valeur totale du stock"}
        text = self.pdf(**params)
        everything = {"Bissap", "Kirène", "Riz brisé", "Riz épuisé", "=1+1", "Savon", "Recharge"}
        assert {name for name in everything if name in text} == found
        return found

    def screen(self, key: str = "stock_value") -> Decimal:
        response = self.get("/api/v1/inventory/stock/summary")
        assert response.status_code == 200, response.text
        return Decimal(response.json()[key])

    def user(self, role: str) -> str:
        email = f"{role[0]}-{uuid4().hex[:8]}@t.sn"
        return create_user_with_role(self.client, self.token, self.shop, role=role, email=email)


@pytest.fixture
def world(api_client: TestClient, platform_session_factory: sessionmaker[Any]) -> World:
    return World(api_client, *new_business_shop(api_client, platform_session_factory))


# ------------------------------------------------------------------------- filtres


def test_filters_alone_and_combined(world: World) -> None:
    every = {"Bissap", "Kirène", "Riz brisé", "Riz épuisé", "=1+1", "Savon", "Recharge"}
    assert world.names() == every
    # Une catégorie emporte ses sous-catégories, comme l'inventaire (ADR 0157).
    assert world.names(category_id=world.drinks) == {"Bissap", "Kirène"}
    assert world.names(category_id=world.water) == {"Kirène"}
    assert world.names(category_id=[world.water, world.rice]) == {
        "Kirène",
        "Riz brisé",
        "Riz épuisé",
    }
    assert world.names(in_stock=True) == {"Bissap", "Kirène", "Riz brisé", "=1+1", "Savon"}
    assert world.names(watch=True) == {"Kirène", "Riz épuisé"}
    assert world.names(watch=True, in_stock=True) == {"Kirène"}
    assert world.names(watch=True, category_id=world.rice) == {"Riz épuisé"}
    assert world.names(location="reserve") == {"Bissap", "Riz brisé"}
    assert world.names(location="reserve", category_id=world.rice) == {"Riz brisé"}
    assert world.names(location="all", in_stock=True, category_id=world.drinks) == {
        "Bissap",
        "Kirène",
    }


def test_the_document_says_its_filters(world: World) -> None:
    text = world.pdf(category_id=[world.water, world.rice], in_stock=True, values=False)
    assert "Catégories : Boissons > Eau, Riz" in text
    assert "Seulement les articles en stock" in text
    assert "Sans les valeurs" in text
    assert "Page 1/1" in text and "Édité le" in text
    assert "Seulement à surveiller" in world.pdf(watch=True)
    plain = world.pdf()
    assert "Seulement" not in plain and "Catégories :" not in plain


def test_an_empty_selection_says_so(world: World) -> None:
    text = world.pdf(category_id=world.water, location="reserve")
    assert "Aucun article ne correspond à ces choix." in text
    book = world.book(category_id=world.water, location="reserve")
    assert next(iter(book.values()))[0][0] == "Article"


# -------------------------------------------------------------------------- totaux


@pytest.mark.parametrize(
    ("location", "key"),
    [(None, "stock_value"), ("all", "stock_value"), ("store", "store_value")]
    + [("reserve", "reserve_value")],
)
def test_category_totals_add_up_to_the_screen(world: World, location: str | None, key: str) -> None:
    params = {"location": location} if location else {}
    book = world.book(**params)
    totals = book["Par catégorie"]
    assert totals[0] == ["Catégorie", "Articles", "Valeur"]
    end = next(i for i, row in enumerate(totals) if row[0] == "Total général")
    values = [Decimal(str(row[2])) for row in totals[1:end]]
    grand = Decimal(str(totals[end][2]))
    assert sum(values) == grand == world.screen(key)
    # Au franc imprimé aussi : chaque total arrondi, la somme reste le total arrondi.
    francs = [int(value.quantize(Decimal(1), "ROUND_HALF_UP")) for value in values]
    assert sum(francs) == int(grand.quantize(Decimal(1), "ROUND_HALF_UP"))
    assert sum(row[1] for row in totals[1:end]) == totals[end][1]


def test_a_depot_of_articles_absent_from_the_shop_keeps_the_screen_rounding(
    api_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> None:
    """L'écran arrondit le dépôt au franc dès qu'un autre article est en boutique, même si
    ceux du dépôt n'y ont plus rien : 100,50 F s'y lit 101 F, et ici aussi."""
    _, token = new_business_shop(api_client, platform_session_factory)
    _activate(api_client, token)
    places = _locations(api_client, token)
    for place, cost in ((places["reserve"], "100.5"), (places["store"], "10.25")):
        product = _product(api_client, token)
        assert _deliver(api_client, token, product, "1", cost, place).status_code == 201
    for location, key in (("reserve", "reserve_value"), ("store", "store_value")):
        summary = api_client.get("/api/v1/inventory/stock/summary", headers=auth_headers(token))
        response = api_client.get(XLSX, params={"location": location}, headers=auth_headers(token))
        lines, totals = _sheets(response.content).values()
        screen = Decimal(summary.json()[key])
        assert Decimal(str(lines[-1][-1])) == screen, location
        assert sum(Decimal(str(row[2])) for row in totals[1:2]) == screen, location


def test_a_filtered_total_is_the_sum_of_what_is_listed(world: World) -> None:
    book = world.book(category_id=world.drinks)
    lines = next(iter(book.values()))
    assert lines[-1][0] == "Valeur totale du stock"
    listed = sum(Decimal(str(row[-1])) for row in lines[1:-1])
    assert Decimal(str(lines[-1][-1])) == listed == Decimal("12968.17")
    assert "12 968 F" in world.pdf(category_id=world.drinks)


def test_apportion_never_loses_a_centime() -> None:
    cases = [
        ("10.00", ["3.33", "3.33", "3.34"]),
        ("3.00", ["0.60", "0.60", "0.60", "0.60", "0.60"]),
        ("9.60", ["4.00", "6.00"]),
        ("0.00", ["0.00", "0.00"]),
        ("12.35", ["12.35"]),
    ]
    for total, exact in cases:
        shares = reports.apportion(Decimal(total), [Decimal(value) for value in exact])
        assert sum(shares) == Decimal(total)
        assert all(share >= 0 for share in shares)
        printed = [int(share.quantize(Decimal(1), "ROUND_HALF_UP")) for share in shares]
        assert sum(printed) == int(Decimal(total).quantize(Decimal(1), "ROUND_HALF_UP"))
    assert reports.apportion(Decimal("0"), []) == []


def test_an_article_without_purchase_price_is_told_never_worth_zero(world: World) -> None:
    text = world.pdf()
    assert "1 article sans prix d'achat" in text
    assert "Savon 6 sacs — —" in text
    row = next(row for row in next(iter(world.book().values())) if row[0] == "Savon")
    assert row[-1] is None and row[-2] is None
    assert "sans prix d'achat" not in world.pdf(category_id=world.drinks)
    assert "sans prix d'achat" not in world.pdf(location="reserve")


# -------------------------------------------------------------------------- valeurs


def test_the_manager_can_print_without_values(world: World) -> None:
    text = world.pdf(values=False)
    assert " F " not in f"{text} " and "Valeur totale" not in text and "7 articles" in text
    book = world.book(values=False)
    lines, totals = book.values()
    assert lines[0] == ["Article", "Catégorie", "Unité", "Quantité"]
    assert len(lines) == 8, "aucune ligne de valeur"
    assert totals[0] == ["Catégorie", "Articles"]
    assert world.pdf(values=True) != text


def test_the_accountant_gets_the_grand_total_and_only_unfiltered(world: World) -> None:
    accountant = world.user("comptable")
    text = world.pdf(accountant)
    assert "Valeur totale du stock" in text
    total = f"{int(world.screen()):,}".replace(",", " ")
    assert text.count(" F ") + text.endswith(" F") == 1 and total[:3] in text
    book = world.book(accountant)
    assert book["Par catégorie"][0] == ["Catégorie", "Articles"], "aucun total par catégorie"
    for params in (
        {"category_id": world.water},
        {"in_stock": True},
        {"watch": True},
        {"values": False},
    ):
        assert "Valeur totale" not in world.pdf(accountant, **params), params
        lines = next(iter(world.book(accountant, **params).values()))
        assert lines[0][-1] == "Quantité" and lines[-1][0] != "Valeur totale du stock"
    for path in (PDF, XLSX):
        assert world.get(path, accountant, values=True).status_code == 403


def test_a_seller_allowed_to_export_never_reads_a_value(world: World) -> None:
    role = world.client.post(
        "/api/v1/roles",
        headers=auth_headers(world.token),
        json={"name": "Imprime", "permissions": ["inventory:read", "analytics:export"]},
    )
    assert role.status_code == 201, role.text
    seller = world.user("Imprime")
    assert "Valeur totale" not in world.pdf(seller) and " F " not in world.pdf(seller) + " "
    assert world.get(PDF, seller, values=True).status_code == 403
    assert world.get(PDF, world.user("vendeur")).status_code == 403, "droit d'exporter inchangé"


# --------------------------------------------------------------------- file d'exports


def _queued(world: World, monkeypatch: pytest.MonkeyPatch, token: str, **body: Any) -> str:
    calls: list[tuple[str, dict[str, Any]]] = []

    def record(task_name: str, *, countdown: int = 0, **kwargs: Any) -> bool:
        calls.append((task_name, kwargs))
        return True

    monkeypatch.setattr(queue, "enqueue", record)
    asked = world.client.post(
        "/api/v1/exports/pdf", headers=write_headers(token), json={"kind": "stock", **body}
    )
    assert asked.status_code == 202, asked.text
    [task] = [kwargs for name, kwargs in calls if name == "exports.build_sales"]
    assert export_tasks.build_sales(**task) == "ready"
    return str(asked.json()["id"])


def test_the_queue_keeps_the_filters(
    world: World, workers_bound_to_test_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reports, "MAX_IMMEDIATE_LINES", 2)
    assert world.get(PDF, category_id=world.drinks).status_code == 200, "2 articles : tout de suite"
    assert world.get(PDF).status_code == 409
    export = _queued(
        world, monkeypatch, world.token, category_ids=[world.water], watch=True, values=False
    )
    file = world.get(f"/api/v1/exports/{export}/file")
    assert file.status_code == 200, file.text
    text = _text(file.content)
    assert "Kirène" in text and "Bissap" not in text and "Sans les valeurs" in text
    assert " F " not in text


def test_the_queue_never_opens_a_value_to_the_accountant(
    world: World, workers_bound_to_test_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    accountant = world.user("comptable")
    export = _queued(world, monkeypatch, accountant, category_ids=[world.water])
    file = world.get(f"/api/v1/exports/{export}/file", accountant)
    assert file.status_code == 200 and "Valeur totale" not in _text(file.content)
    refused = world.client.post(
        "/api/v1/exports/pdf",
        headers=write_headers(accountant),
        json={"kind": "stock", "values": True},
    )
    assert refused.status_code == 403, refused.text
    priced = _queued(world, monkeypatch, world.token, category_ids=[world.water], values=True)
    assert world.get(f"/api/v1/exports/{priced}/file", accountant).status_code == 404


def test_filters_belong_to_the_stock_only(world: World) -> None:
    for extra in ({"watch": True}, {"in_stock": True}, {"values": False}, {"category_ids": []}):
        response = world.client.post(
            "/api/v1/exports/pdf",
            headers=write_headers(world.token),
            json={"kind": "debts", **extra},
        )
        assert response.status_code == 422, extra


# -------------------------------------------------------------- isolation et formules


def test_a_category_of_another_shop_is_not_found(world: World, beta_token: str) -> None:
    foreign = _category(world.client, beta_token, f"Beta {uuid4().hex[:6]}")
    for unknown in (foreign, str(UUID(int=7))):
        for path in (PDF, XLSX):
            assert world.get(path, category_id=[world.rice, unknown]).status_code == 404
        asked = world.client.post(
            "/api/v1/exports/pdf",
            headers=write_headers(world.token),
            json={"kind": "stock", "category_ids": [unknown]},
        )
        assert asked.status_code == 404, asked.text


def test_no_formula_in_either_sheet(world: World) -> None:
    _category_id = _category(world.client, world.token, "=2+2")
    _product(world.client, world.token, name="Bougie", category_id=_category_id)
    response = world.get(XLSX)
    book = load_workbook(io.BytesIO(response.content))
    assert book.sheetnames[1] == spreadsheets.TOTALS_SHEET
    cells = [cell for sheet in book.worksheets for row in sheet.iter_rows() for cell in row]
    assert all(cell.data_type != "f" for cell in cells)
    assert {"=1+1", "=2+2"} <= {cell.value for cell in cells}
