"""Export des achats et numéro des livraisons (prompt 54, bloc A, ADR 0161).

Les documents sont relus (pypdf, openpyxl). Total = payé + reste, toujours ; les prix
d'achat ne sortent qu'avec `costs:read`.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from app.core import queue
from app.core.tenancy import TenantContext, tenant_transaction
from app.modules.analytics import reports, spreadsheets
from app.workers.tasks import exports as export_tasks
from tests.conftest import (
    DemoCompany,
    auth_headers,
    create_user_with_role,
    login_token,
    write_headers,
)
from tests.integration.test_stock_locations import (
    _activate,
    _locations,
    _product,
    alembic_config,
    new_business_shop,
)
from tests.integration.test_stock_situation import _sheets, _text

__all__ = ["alembic_config"]

pytestmark = pytest.mark.usefixtures("app_bound_to_test_database")

PDF = "/api/v1/analytics/purchases/pdf"
XLSX = "/api/v1/analytics/purchases/xlsx"


class Shop:
    def __init__(self, client: TestClient, shop: DemoCompany, token: str) -> None:
        self.client, self.shop, self.token = client, shop, token
        self.ctx = TenantContext(user_id=shop.manager_id, company_id=shop.company_id)

    def supplier(self, name: str) -> str:
        made = self.client.post(
            "/api/v1/suppliers", headers=auth_headers(self.token), json={"name": name}
        )
        assert made.status_code == 201, made.text
        return str(made.json()["id"])

    def product(self, name: str) -> str:
        return _product(self.client, self.token, name=name)

    def deliver(
        self,
        supplier: str,
        *lines: tuple[str, str, str | None],
        mode: str = "later",
        paid: str | None = None,
        location: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "supplier_id": supplier,
            "payment_mode": mode,
            "lines": [
                {"product_id": product, "qty": qty, **({"unit_cost": cost} if cost else {})}
                for product, qty, cost in lines
            ],
        }
        if paid:
            body["paid_amount"] = paid
        if location:
            body["location_id"] = location
        done = self.client.post(
            "/api/v1/inventory/deliveries", headers=write_headers(self.token), json=body
        )
        assert done.status_code == 201, done.text
        result: dict[str, Any] = done.json()
        return result

    def get(self, path: str, token: str | None = None, **params: Any) -> Any:
        today = datetime.now(UTC).date().isoformat()
        return self.client.get(
            path,
            params={"from": today, "to": today, **params},
            headers=auth_headers(token or self.token),
        )

    def pdf(self, token: str | None = None, **params: Any) -> str:
        response = self.get(PDF, token, **params)
        assert response.status_code == 200, response.text
        return _text(response.content)

    def book(self, token: str | None = None, **params: Any) -> dict[str, list[list[Any]]]:
        response = self.get(XLSX, token, **params)
        assert response.status_code == 200, response.text
        return _sheets(response.content)

    def rows(self, token: str | None = None, **params: Any) -> list[dict[str, Any]]:
        header, *rows = self.book(token, **params)["Achats"]
        return [dict(zip(header, row, strict=True)) for row in rows]

    def totals(self, token: str | None = None, **params: Any) -> dict[str, list[Any]]:
        """Feuille « Par fournisseur » : nom → livraisons, total, payé, reste, abandonné."""
        sheet = self.book(token, **params)["Par fournisseur"][1:]
        return {str(row[0]): row[1:] for row in sheet if row[0] and row[1] is not None}

    def user(self, role: str) -> str:
        email = f"{role[0]}-{uuid4().hex[:8]}@t.sn"
        return create_user_with_role(self.client, self.token, self.shop, role=role, email=email)


@pytest.fixture
def shop(api_client: TestClient, platform_session_factory: sessionmaker[Any]) -> Shop:
    return Shop(api_client, *new_business_shop(api_client, platform_session_factory))


class World:
    """Sandaga : LF-1 due (Riz 10 à 5 000, Huile 2 à 7 500) et LF-2 payée (Huile 1 à 7 000).
    Pikine : LF-3 en partie (Riz 4 à 5 000, 8 000 payés). Hors livraison : Savon 3 à 200."""

    def __init__(self, shop: Shop) -> None:
        self.shop = shop
        self.sandaga, self.pikine = shop.supplier("Sandaga"), shop.supplier("Pikine")
        self.rice, self.oil, self.soap = (shop.product(n) for n in ("Riz", "Huile", "Savon"))
        self.first = shop.deliver(
            self.sandaga, (self.rice, "10", "5000"), (self.oil, "2", "7500"), mode="later"
        )
        self.second = shop.deliver(self.sandaga, (self.oil, "1", "7000"), mode="now")
        self.third = shop.deliver(self.pikine, (self.rice, "4", "5000"), mode="part", paid="8000")
        entry = shop.client.post(
            "/api/v1/inventory/movements",
            headers=write_headers(shop.token),
            json={
                "product_id": self.soap,
                "type": "purchase_in",
                "qty_delta": "3",
                "unit_cost": "200",
            },
        )
        assert entry.status_code == 201, entry.text


@pytest.fixture
def world(shop: Shop) -> World:
    return World(shop)


# ------------------------------------------------------------------------- contenu


def test_each_delivery_says_its_lines_and_its_money(world: World) -> None:
    rows = world.shop.rows()
    by_no: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_no.setdefault(row["Livraison"], []).append(row)
    assert set(by_no) == {"LF-000001", "LF-000002", "LF-000003", "Sans livraison à payer"}
    first = by_no["LF-000001"]
    assert [
        (r["Article"], r["Quantité"], r["Prix d'achat"], r["Total de ligne"]) for r in first
    ] == [
        ("Huile", 2, 7500, 15000),
        ("Riz", 10, 5000, 50000),
    ]
    # Les montants de la livraison une seule fois : la somme de la colonne est juste.
    assert [r["Total de la livraison"] for r in first] == [65000, None]
    assert (first[0]["Payé"], first[0]["Reste"], first[0]["Statut"]) == (0, 65000, "À payer")
    third = by_no["LF-000003"][0]
    assert (third["Payé"], third["Reste"]) == (8000, 12000)
    assert third["Statut"] == "Payée en partie" and third["Fournisseur"] == "Pikine"
    loose = by_no["Sans livraison à payer"][0]
    assert (loose["Article"], loose["Total de ligne"]) == ("Savon", 600)
    assert loose["Total de la livraison"] is None and loose["Payé"] is None

    said = world.shop.pdf()
    for expected in (
        "LF-000001",
        "Total 65 000 F · Payé 0 F · Reste 65 000 F",
        "Total 20 000 F · Payé 8 000 F · Reste 12 000 F",
        "ENTRÉES SANS LIVRAISON À PAYER",
        "à la date et à l'heure d'édition",
        "Page 1/1",
    ):
        assert expected in said, expected


def test_supplier_totals_make_the_grand_total(world: World) -> None:
    totals = world.shop.totals()
    assert totals["Sandaga"] == [2, 72000, 7000, 65000, 0]
    assert totals["Pikine"] == [1, 20000, 8000, 12000, 0]
    assert totals["Total général"] == [3, 92000, 15000, 77000, 0]
    # Hors du payé et du reste, avec son propre total.
    assert totals["Entrées sans livraison à payer"][:2] == [1, 600]
    rows = world.shop.rows()
    for column, expected in (("Total de la livraison", 92000), ("Payé", 15000), ("Reste", 77000)):
        assert sum(r[column] or 0 for r in rows) == expected


# ------------------------------------------------------------------------- filtres


def _numbers(world: World, **params: Any) -> set[str]:
    found = {str(row["Livraison"])[-1] for row in world.shop.rows(**params)}
    said = world.shop.pdf(**params)
    assert {n for n in "123" if f"LF-00000{n}" in said} == found - {"r"}
    return found


def test_filters_alone_and_combined(world: World) -> None:
    assert _numbers(world) == {"1", "2", "3", "r"}
    assert _numbers(world, supplier_id=world.sandaga) == {"1", "2"}
    assert _numbers(world, supplier_id=[world.sandaga, world.pikine]) == {"1", "2", "3"}
    assert _numbers(world, status="due") == {"1"}
    assert _numbers(world, status="paid") == {"2"}
    assert _numbers(world, status="partial") == {"3"}
    assert _numbers(world, status="due", supplier_id=world.pikine) == set()
    said = world.shop.pdf(status="due", supplier_id=world.sandaga)
    assert "Fournisseur : Sandaga · Seulement les livraisons à payer" in said
    assert "Aucun achat ne correspond" in world.shop.pdf(status="due", supplier_id=world.pikine)
    assert "n'ont pas de statut" in world.shop.pdf(status="paid")


def test_the_place_of_reception(world: World) -> None:
    shop = world.shop
    # Sans dépôt : aucun lieu dit, et le dépôt refusé.
    assert "Lieu" not in shop.book()["Achats"][0]
    assert shop.get(PDF, location="reserve").status_code == 409
    _activate(shop.client, shop.token)
    reserve = _locations(shop.client, shop.token)["reserve"]
    shop.deliver(world.pikine, (world.rice, "7", "5000"), location=reserve)
    assert {row["Livraison"] for row in shop.rows(location="reserve")} == {"LF-000004"}
    assert {row["Lieu"] for row in shop.rows(location="reserve")} == {"Au dépôt"}
    assert "LF-000004" not in {row["Livraison"] for row in shop.rows(location="store")}
    assert "Reçu au dépôt" in shop.pdf(location="reserve")


def test_the_period_follows_the_shop_s_days(
    world: World, owner_engine: Engine, session_factory: sessionmaker[Any]
) -> None:
    """23 h 30 et 0 h 30 à Paris : deux jours de la boutique, un seul jour UTC."""
    shop = world.shop
    with owner_engine.begin() as owner:
        owner.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(shop.shop.company_id)}
        )
        owner.execute(
            text("UPDATE companies SET timezone = 'Europe/Paris' WHERE id = :c"),
            {"c": shop.shop.company_id},
        )
    tea = shop.product("Thé")
    with tenant_transaction(shop.ctx, session_factory=session_factory) as session:
        for moment in ("2026-01-10 22:30+00", "2026-01-10 23:30+00"):
            session.execute(
                text(
                    "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta, "
                    "unit_cost, occurred_at) VALUES (:c, :p, 'purchase_in', 1, 10, :at)"
                ),
                {"c": shop.shop.company_id, "p": tea, "at": moment},
            )
    for day, hour in (("2026-01-10", "23:30"), ("2026-01-11", "00:30")):
        rows = shop.rows(**{"from": day, "to": day})
        assert [row["Heure"] for row in rows] == [hour]


@pytest.mark.parametrize("path", [PDF, XLSX])
def test_a_wrong_request_is_refused(world: World, path: str) -> None:
    get = world.shop.get
    assert get(path, **{"from": "2026-02-02", "to": "2026-02-01"}).status_code == 422
    assert get(path, **{"from": "2025-01-01", "to": "2026-02-01"}).status_code == 422
    assert get(path, status="written_off").status_code == 422
    assert get(path, location="all").status_code == 422
    assert get(path, supplier_id=str(uuid4())).status_code == 404


# ---------------------------------------------------------------- prix, annulations


def test_a_delivery_with_a_price_to_come(shop: Shop) -> None:
    supplier = shop.supplier("Sandaga")
    rice, soap = shop.product("Riz"), shop.product("Savon")
    shop.deliver(supplier, (rice, "10", "5000"), (soap, "10", None))
    rows = {row["Article"]: row for row in shop.rows()}
    assert rows["Savon"]["Prix d'achat"] is None and rows["Savon"]["Total de ligne"] is None
    assert "1 article sans prix d'achat" in shop.pdf()

    given = shop.client.post(
        f"/api/v1/inventory/products/{soap}/purchase-cost",
        headers=write_headers(shop.token),
        json={"cost_price": "1000"},
    )
    assert given.status_code in (200, 201), given.text
    # Le total reste celui de la dette : total = payé + reste.
    assert shop.totals()["Total général"] == [1, 50000, 0, 50000, 0]
    said = shop.pdf()
    assert "dont 10 000 F de prix renseignés après, hors du total" in said
    assert "sans prix d'achat" not in said
    # L'accompagnement du prix est réservé à qui voit les prix d'achat.
    assert "renseignés après" not in shop.pdf(shop.user("comptable"))


def test_a_delivery_without_any_price_has_no_number(shop: Shop) -> None:
    done = shop.deliver(shop.supplier("Sandaga"), (shop.product("Riz"), "4", None))
    assert done["debt_id"] is None and done["delivery_no"] is None
    (row,) = shop.rows()
    assert row["Livraison"] == "Sans livraison à payer" and row["Fournisseur"] == "Sandaga"
    assert row["Total de la livraison"] is None and row["Reste"] is None
    said = shop.pdf()
    assert "—" in said and "1 article sans prix d'achat" in said


def test_cancelled_entries_leave_the_list_not_the_debt(world: World) -> None:
    shop = world.shop
    movement = world.second["lines"][0]["movement_id"]
    undone = shop.client.post(
        f"/api/v1/inventory/movements/{movement}/reverse", headers=write_headers(shop.token)
    )
    assert undone.status_code in (200, 201), undone.text
    row = next(r for r in shop.rows() if r["Livraison"] == "LF-000002")
    assert row["Article"] == "Articles annulés" and row["Total de la livraison"] == 7000
    assert "Articles annulés" in shop.pdf()


def test_an_abandoned_debt_is_neither_paid_nor_due(world: World) -> None:
    shop = world.shop
    done = shop.client.post(
        f"/api/v1/debts/{world.third['debt_id']}/write-off",
        headers=write_headers(shop.token),
        json={"reason": "Fournisseur parti"},
    )
    assert done.status_code == 200, done.text
    assert shop.totals()["Pikine"] == [1, 20000, 8000, 0, 12000]
    assert "Abandonnée" in {row["Statut"] for row in shop.rows()}
    assert "Abandonné 12 000 F" in shop.pdf()


def test_a_debt_typed_by_hand_is_not_a_purchase(world: World) -> None:
    shop = world.shop
    made = shop.client.post(
        "/api/v1/debts",
        headers=write_headers(shop.token),
        json={"party_type": "supplier", "supplier_id": world.pikine, "principal": "123456"},
    )
    assert made.status_code == 201, made.text
    assert "123 456" not in shop.pdf()
    listed = shop.get(f"/api/v1/analytics/suppliers/{world.pikine}/deliveries").json()["items"]
    assert [item["delivery_no"] for item in listed] == [None, "LF-000003"]


# -------------------------------------------------------------------------- droits


def test_without_the_right_no_purchase_price_leaves(world: World) -> None:
    shop = world.shop
    accountant = shop.user("comptable")
    header = shop.book(accountant)["Achats"][0]
    assert "Prix d'achat" not in header and "Total de ligne" not in header
    assert shop.totals(accountant)["Total général"] == [3, 92000, 15000, 77000, 0]
    cells = {
        cell for sheet in shop.book(accountant).values() for row in sheet for cell in row if cell
    }
    assert not cells & {5000, 7500, 15000 // 2, 200, 600, 50000}
    said = shop.pdf(accountant)
    assert "PRIX D'ACHAT" not in said and "7 500 F" not in said and "600 F" not in said
    assert "Total 65 000 F" in said
    seller = shop.user("vendeur")
    assert shop.get(PDF, seller).status_code == 403
    assert shop.get(XLSX, seller).status_code == 403


def test_another_shop_s_supplier_is_unknown(
    world: World, api_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> None:
    other = Shop(api_client, *new_business_shop(api_client, platform_session_factory))
    assert other.get(PDF, supplier_id=world.sandaga).status_code == 404
    assert "Sandaga" not in other.pdf()
    assert other.rows() == []
    queued = _ask(other, supplier_ids=[world.sandaga])
    assert queued.status_code == 404


def test_formulas_stay_text(shop: Shop) -> None:
    shop.deliver(shop.supplier("=1+1"), (shop.product("=2+2"), "1", "10"))
    (row,) = shop.rows()
    assert str(row["Fournisseur"]).lstrip("'") == "=1+1"


# --------------------------------------------------------- limites et file d'exports


def _ask(shop: Shop, token: str | None = None, **body: Any) -> Any:
    today = datetime.now(UTC).date().isoformat()
    return shop.client.post(
        "/api/v1/exports/pdf",
        headers=write_headers(token or shop.token),
        json={"kind": "purchases", "date_from": today, "date_to": today, **body},
    )


def _build(shop: Shop, export_id: str) -> None:
    """Le worker prépare le fichier."""
    task = {
        "company_id": str(shop.shop.company_id),
        "user_id": str(shop.shop.manager_id),
        "export_id": export_id,
    }
    assert export_tasks.build_sales(**task) == "ready"


def test_a_long_document_goes_through_the_queue(
    world: World, workers_bound_to_test_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop = world.shop
    sent: list[Any] = []
    monkeypatch.setattr(queue, "enqueue", lambda *a, **k: sent.append((a, k)))
    monkeypatch.setattr(reports, "MAX_IMMEDIATE_LINES", 2)
    refused = shop.get(PDF)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "report_too_large"

    asked = _ask(shop, supplier_ids=[world.sandaga], status="due")
    assert asked.status_code == 202, asked.text
    export_id = asked.json()["id"]
    _build(shop, export_id)
    path = f"/api/v1/exports/{export_id}/file"
    ready = shop.client.get(path, headers=auth_headers(shop.token))
    assert ready.status_code == 200, ready.text
    said = _text(ready.content)
    assert "LF-000001" in said and "LF-000002" not in said and "7 500 F" in said
    # Le document du gérant porte les prix d'achat : fermé au comptable.
    accountant = shop.user("comptable")
    assert shop.client.get(path, headers=auth_headers(accountant)).status_code == 404


def test_the_accountant_s_queued_document_has_no_price(
    world: World, workers_bound_to_test_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop = world.shop
    monkeypatch.setattr(queue, "enqueue", lambda *a, **k: None)
    accountant = shop.user("comptable")
    asked = _ask(shop, accountant)
    assert asked.status_code == 202, asked.text
    export_id = asked.json()["id"]
    _build(shop, export_id)
    ready = shop.client.get(f"/api/v1/exports/{export_id}/file", headers=auth_headers(accountant))
    assert ready.status_code == 200, ready.text
    said = _text(ready.content)
    assert "LF-000001" in said and "PRIX D'ACHAT" not in said and "7 500 F" not in said


def test_the_queue_refuses_what_does_not_belong(world: World) -> None:
    shop = world.shop
    assert _ask(shop, location="all").status_code == 422
    assert _ask(shop, kind="expenses", status="paid").status_code == 422
    assert _ask(shop, in_stock=True).status_code == 422
    assert _ask(shop, date_from=None).status_code == 422


def test_a_workbook_too_long_is_refused(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spreadsheets, "MAX_ROWS", 2)
    assert world.shop.get(XLSX).status_code == 409


# ------------------------------------------------------------------------- numéros


def test_simultaneous_deliveries_take_following_numbers(shop: Shop) -> None:
    supplier = shop.supplier("Sandaga")
    products = [shop.product(f"Article {n}") for n in range(4)]
    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(lambda p: shop.deliver(supplier, (p, "1", "100")), products))
    assert sorted(d["delivery_no"] for d in done) == [f"LF-00000{n}" for n in range(1, 5)]


def test_a_refused_delivery_leaves_no_hole(shop: Shop) -> None:
    supplier, rice = shop.supplier("Sandaga"), shop.product("Riz")
    refused = shop.client.post(
        "/api/v1/inventory/deliveries",
        headers=write_headers(shop.token),
        json={
            "supplier_id": supplier,
            "payment_mode": "later",
            "lines": [{"product_id": str(uuid4()), "qty": "1", "unit_cost": "100"}],
        },
    )
    assert refused.status_code == 404
    assert shop.deliver(supplier, (rice, "1", "100"))["delivery_no"] == "LF-000001"


def test_the_migration_numbers_the_deliveries_of_before(
    world: World, alembic_config: Any, session_factory: sessionmaker[Any]
) -> None:
    """Descente puis montée : mêmes numéros, dans l'ordre des dates, dettes inchangées."""
    from alembic import command

    shop = world.shop
    # Une dette sans article, plus ancienne que tout : elle ne prend pas de numéro.
    made = shop.client.post(
        "/api/v1/debts",
        headers=write_headers(shop.token),
        json={"party_type": "supplier", "supplier_id": world.pikine, "principal": "10"},
    )
    assert made.status_code == 201, made.text
    query = text("SELECT id, principal, balance, updated_at FROM debts ORDER BY id")
    with tenant_transaction(shop.ctx, session_factory=session_factory) as session:
        before = session.execute(query).all()
    command.downgrade(alembic_config, "0065")
    command.upgrade(alembic_config, "head")
    with tenant_transaction(shop.ctx, session_factory=session_factory) as session:
        assert session.execute(query).all() == before
        numbers = dict(session.execute(text("SELECT id, delivery_no FROM debts")).tuples().all())
    assert numbers == {
        UUID(world.first["debt_id"]): "LF-000001",
        UUID(world.second["debt_id"]): "LF-000002",
        UUID(world.third["debt_id"]): "LF-000003",
        UUID(made.json()["id"]): None,
    }
    shop.token = login_token(shop.client, shop.shop)
    following = shop.deliver(world.pikine, (world.rice, "1", "100"))
    assert following["delivery_no"] == "LF-000004"


def test_the_export_is_recorded(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(queue, "enqueue", lambda *a, **k: sent.append(k))
    world.shop.pdf(status="due")
    assert sent[-1]["diff"] == {"kind": "purchases", "format": "pdf", "status": "due"}
