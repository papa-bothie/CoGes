"""Changer le prix d'achat prend effet tout de suite (prompt 57, ADR 0156).

Le prix nouveau devient le coût du stock en place, boutique et dépôt ; les ventes déjà
faites gardent leur coût et leur bénéfice ; le recalcul du journal retrouve les mêmes
chiffres.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from tests.conftest import (
    BACKEND_ROOT,
    TEST_PASSWORD,
    DemoCompany,
    auth_headers,
    create_user_with_role,
    write_headers,
)
from tests.integration.test_stock_locations import (
    _activate,
    _line,
    _locations,
    _supplier,
    _transfer,
    new_business_shop,
)
from tests.integration.test_unknown_purchase_cost import _article, _get, _post, _sell, _today

pytestmark = pytest.mark.usefixtures("app_bound_to_test_database")


@dataclass
class Depot:
    company: DemoCompany
    token: str
    places: dict[str, str]
    supplier: str


@pytest.fixture
def depot(api_client: TestClient, platform_session_factory: sessionmaker[Any]) -> Depot:
    company, token = new_business_shop(api_client, platform_session_factory)
    _activate(api_client, token)
    return Depot(company, token, _locations(api_client, token), _supplier(api_client, token))


def _receive(
    client: TestClient, shop: Depot, product: str, qty: str, cost: str, place: str = "store"
) -> Any:
    return _post(
        client,
        shop.token,
        "/api/v1/inventory/movements",
        {
            "product_id": product,
            "type": "purchase_in",
            "qty_delta": qty,
            "unit_cost": cost,
            "location_id": shop.places[place],
        },
    )


def _rice(client: TestClient, shop: Depot) -> str:
    """38 sacs à 500 F : 8 en boutique, 30 au dépôt."""
    product = _article(client, shop.token, f"Riz {uuid4().hex[:6]}", "38", "500")
    response = _transfer(
        client, shop.token, shop.places["store"], shop.places["reserve"], product, "30"
    )
    assert response.status_code == 201, response.text
    return product


def _change(
    client: TestClient, token: str, product: str, status: int = 201, **body: Any
) -> dict[str, Any]:
    return dict(
        _post(
            client,
            token,
            f"/api/v1/products/{product}/prices",
            {"unit_price": "1000", **body},
            status=status,
        )
    )


def _movements(client: TestClient, token: str, product: str) -> list[dict[str, Any]]:
    page = _get(
        client,
        token,
        "/api/v1/inventory/movements",
        product_id=product,
        type="cost_revaluation",
        page_size="100",
    )
    return list(page["items"])


def _assert_rebuild_agrees(owner_engine: Engine, company: UUID) -> None:
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)}
        )
        rows = connection.execute(
            text("SELECT * FROM rebuild_product_stock(:c)"), {"c": company}
        ).all()
    assert rows == []


# ------------------------------------------------------------------------ la règle


def test_the_new_price_is_the_cost_of_the_stock_at_once(
    api_client: TestClient, depot: Depot, owner_engine: Engine
) -> None:
    rice = _rice(api_client, depot)
    before = _line(api_client, depot.token, rice)
    assert Decimal(before["stock_value"]) == 19000

    price = _change(api_client, depot.token, rice, cost_price="600", cost_reason="supplier_price")
    assert Decimal(price["cost_price"]) == 600

    line = _line(api_client, depot.token, rice)
    assert Decimal(line["avg_cost"]) == 600
    assert Decimal(line["stock_value"]) == 22800
    assert (Decimal(line["store_value"]), Decimal(line["reserve_value"])) == (4800, 18000)
    assert Decimal(line["qty_on_hand"]) == 38
    summary = _get(api_client, depot.token, "/api/v1/inventory/stock/summary")
    assert Decimal(summary["stock_value"]) == 22800
    sheet = _get(api_client, depot.token, f"/api/v1/products/{rice}")
    assert Decimal(sheet["cost_price"]) == 600

    [movement] = _movements(api_client, depot.token, rice)
    assert Decimal(movement["qty_delta"]) == 0
    assert Decimal(movement["previous_unit_cost"]) == 500
    assert Decimal(movement["unit_cost"]) == 600
    assert movement["cost_reason"] == "supplier_price"
    assert movement["created_by"] is not None
    _assert_rebuild_agrees(owner_engine, depot.company.company_id)

    # Un transfert ne change pas le total.
    _transfer(api_client, depot.token, depot.places["reserve"], depot.places["store"], rice, "10")
    moved = _line(api_client, depot.token, rice)
    assert Decimal(moved["stock_value"]) == 22800
    assert (Decimal(moved["store_value"]), Decimal(moved["reserve_value"])) == (10800, 12000)
    _assert_rebuild_agrees(owner_engine, depot.company.company_id)


def test_the_next_delivery_averages_from_the_new_cost(
    api_client: TestClient, depot: Depot, owner_engine: Engine
) -> None:
    rice = _rice(api_client, depot)
    _change(api_client, depot.token, rice, cost_price="600")
    _receive(api_client, depot, rice, "10", "700")
    expected = ((38 * Decimal(600) + 10 * Decimal(700)) / 48).quantize(Decimal("0.0001"))
    assert Decimal(_line(api_client, depot.token, rice)["avg_cost"]) == expected
    _assert_rebuild_agrees(owner_engine, depot.company.company_id)


def test_past_sales_keep_their_profit_and_new_ones_use_the_new_cost(
    api_client: TestClient, depot: Depot, owner_engine: Engine
) -> None:
    rice = _rice(api_client, depot)
    # À crédit : une vente encaissée ne s'annule pas, elle se corrige par un retour.
    customer = _post(api_client, depot.token, "/api/v1/customers", {"name": "Awa"})["id"]
    first = _post(api_client, depot.token, "/api/v1/sales", {"customer_id": customer})["id"]
    _post(
        api_client,
        depot.token,
        f"/api/v1/sales/{first}/items",
        {"product_id": rice, "qty": "2"},
    )
    _post(
        api_client,
        depot.token,
        f"/api/v1/sales/{first}/confirm",
        {"paid_amount": "0"},
        status=200,
    )
    profit = Decimal(_today(api_client, depot.token)["cogs"])
    assert profit == 1000

    _change(api_client, depot.token, rice, cost_price="600")
    assert Decimal(_today(api_client, depot.token)["cogs"]) == 1000

    second = _sell(api_client, depot.token, rice, "2")
    assert Decimal(_today(api_client, depot.token)["cogs"]) == 1000 + 1200
    for sale, cost in ((first, 500), (second, 600)):
        [item] = _get(api_client, depot.token, f"/api/v1/sales/{sale}")["items"]
        assert Decimal(item["unit_cost"]) == cost

    # Annulée, la vente d'avant rend la marchandise à son coût : 1 000 F sur 34 + 2 sacs.
    _post(
        api_client, depot.token, f"/api/v1/sales/{first}/cancel", {"reason": "Erreur"}, status=200
    )
    assert Decimal(_today(api_client, depot.token)["cogs"]) == 1200
    expected = ((34 * Decimal(600) + 2 * Decimal(500)) / 36).quantize(Decimal("0.0001"))
    assert Decimal(_line(api_client, depot.token, rice)["avg_cost"]) == expected
    _assert_rebuild_agrees(owner_engine, depot.company.company_id)


def test_nothing_to_count_means_no_movement(api_client: TestClient, depot: Depot) -> None:
    token = depot.token
    # Même prix d'achat (le prix de vente seul change) : aucun mouvement.
    rice = _rice(api_client, depot)
    _change(api_client, token, rice, unit_price="1200", cost_price="500")
    # Prix d'achat effacé : le stock garde son coût.
    _change(api_client, token, rice, cost_price=None)
    assert _movements(api_client, token, rice) == []
    assert Decimal(_line(api_client, token, rice)["avg_cost"]) == 500

    # Article sans stock : le prix seul.
    empty = _article(api_client, token, "Sel", "0", "100")
    _change(api_client, token, empty, cost_price="150")
    assert _movements(api_client, token, empty) == []
    assert Decimal(_get(api_client, token, f"/api/v1/products/{empty}")["cost_price"]) == 150


def test_an_unknown_cost_keeps_its_own_path(api_client: TestClient, depot: Depot) -> None:
    soap = _article(api_client, depot.token, "Savon", "10")
    _sell(api_client, depot.token, soap, "1")
    _change(api_client, depot.token, soap, cost_price="300")
    assert _movements(api_client, depot.token, soap) == []
    assert _line(api_client, depot.token, soap)["cost_pending"] is True
    done = _post(
        api_client,
        depot.token,
        f"/api/v1/inventory/products/{soap}/purchase-cost",
        {"cost_price": "350"},
        status=200,
    )
    assert done["sale_lines_valued"] == 1
    assert Decimal(done["avg_cost"]) == 350


def test_a_valuation_replays_an_earlier_change(
    api_client: TestClient, depot: Depot, owner_engine: Engine
) -> None:
    """10 à 500 F, recomptés à 600 F, puis 10 sans prix, renseignés à 800 F : 700 F."""
    oil = _article(api_client, depot.token, "Huile", "10", "500")
    _change(api_client, depot.token, oil, cost_price="600")
    _post(
        api_client,
        depot.token,
        "/api/v1/inventory/movements",
        {"product_id": oil, "type": "purchase_in", "qty_delta": "10"},
    )
    done = _post(
        api_client,
        depot.token,
        f"/api/v1/inventory/products/{oil}/purchase-cost",
        {"cost_price": "800"},
        status=200,
    )
    assert Decimal(done["avg_cost"]) == 700
    _assert_rebuild_agrees(owner_engine, depot.company.company_id)


def test_an_older_price_can_be_applied_to_the_stock(
    api_client: TestClient, depot: Depot, owner_engine: Engine
) -> None:
    """Prix changé avant ce lot : la fiche dit 600 F, le stock est compté à 500 F."""
    rice = _rice(api_client, depot)
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"),
            {"c": str(depot.company.company_id)},
        )
        connection.execute(
            text("UPDATE product_prices SET cost_price = 600 WHERE product_id = :p"), {"p": rice}
        )
    _change(api_client, depot.token, rice, cost_price="600")
    assert _movements(api_client, depot.token, rice) == []

    history = f"/api/v1/products/{rice}/prices"
    intervals = _get(api_client, depot.token, history)["total"]
    _change(api_client, depot.token, rice, cost_price="600", revalue_stock=True)
    assert Decimal(_line(api_client, depot.token, rice)["stock_value"]) == 22800
    assert _get(api_client, depot.token, history)["total"] == intervals, "aucun intervalle répété"
    # Une seconde fois : plus rien à recompter.
    _change(api_client, depot.token, rice, cost_price="600", revalue_stock=True)
    assert len(_movements(api_client, depot.token, rice)) == 1


def test_a_late_entry_dated_before_leaves_the_new_cost(
    api_client: TestClient, depot: Depot, owner_engine: Engine
) -> None:
    rice = _rice(api_client, depot)
    dated = datetime.now(UTC)
    _change(api_client, depot.token, rice, cost_price="600")
    _post(
        api_client,
        depot.token,
        "/api/v1/inventory/movements",
        {
            "product_id": rice,
            "type": "purchase_in",
            "qty_delta": "10",
            "unit_cost": "900",
            "occurred_at": (dated - timedelta(seconds=1)).isoformat(),
        },
    )
    line = _line(api_client, depot.token, rice)
    assert (Decimal(line["qty_on_hand"]), Decimal(line["avg_cost"])) == (48, 600)
    _assert_rebuild_agrees(owner_engine, depot.company.company_id)


# ------------------------------------------------------------- rejeu et concurrence


def test_a_replay_changes_the_price_once(api_client: TestClient, depot: Depot) -> None:
    rice = _rice(api_client, depot)
    headers = {**auth_headers(depot.token), "Idempotency-Key": str(uuid4())}
    url = f"/api/v1/products/{rice}/prices"
    body = {"unit_price": "1000", "cost_price": "600"}
    first = api_client.post(url, headers=headers, json=body)
    second = api_client.post(url, headers=headers, json=body)
    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json() == second.json()
    assert second.headers["Idempotent-Replay"] == "true"
    other = api_client.post(url, headers=headers, json={**body, "cost_price": "700"})
    assert other.json()["error"]["code"] == "idempotency_key_reused"
    assert len(_movements(api_client, depot.token, rice)) == 1

    # Un écran pas encore à jour n'envoie pas de clé.
    bare = api_client.post(
        url, headers=auth_headers(depot.token), json={**body, "cost_price": "650"}
    )
    assert bare.status_code == 201
    assert Decimal(_line(api_client, depot.token, rice)["avg_cost"]) == 650


def _together(*calls: Callable[[], Any]) -> list[Any]:
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return [future.result() for future in [pool.submit(call) for call in calls]]


def test_a_double_tap_counts_the_stock_once(api_client: TestClient, depot: Depot) -> None:
    rice = _rice(api_client, depot)
    key = str(uuid4())

    def tap() -> int:
        return api_client.post(
            f"/api/v1/products/{rice}/prices",
            headers={**auth_headers(depot.token), "Idempotency-Key": key},
            json={"unit_price": "1000", "cost_price": "600"},
        ).status_code

    assert _together(tap, tap) == [201, 201]
    assert len(_movements(api_client, depot.token, rice)) == 1


@pytest.mark.parametrize("attempt", range(4))
def test_a_sale_and_a_delivery_at_the_same_time_never_mix(
    api_client: TestClient, depot: Depot, owner_engine: Engine, attempt: int
) -> None:
    rice = _rice(api_client, depot)
    sale = _post(api_client, depot.token, "/api/v1/sales", {})["id"]
    _post(
        api_client,
        depot.token,
        f"/api/v1/sales/{sale}/items",
        {"product_id": rice, "qty": "2"},
    )

    def confirm() -> Any:
        return api_client.post(
            f"/api/v1/sales/{sale}/confirm",
            headers=write_headers(depot.token),
            json={"paid_amount": "2000", "method": "cash"},
        )

    def change() -> Any:
        return api_client.post(
            f"/api/v1/products/{rice}/prices",
            headers=write_headers(depot.token),
            json={"unit_price": "1000", "cost_price": "600"},
        )

    def deliver() -> Any:
        return api_client.post(
            "/api/v1/inventory/movements",
            headers=write_headers(depot.token),
            json={
                "product_id": rice,
                "type": "purchase_in",
                "qty_delta": "10",
                "unit_cost": "700",
            },
        )

    answers = _together(confirm, change, deliver)
    assert [answer.status_code for answer in answers] == [200, 201, 201], [
        answer.text for answer in answers
    ]
    # Le coût de la vente est un coût moyen entier : avant ou après chaque écriture.
    [item] = _get(api_client, depot.token, f"/api/v1/sales/{sale}")["items"]
    blended = {
        (left * cost + 10 * Decimal(700)) / (left + 10)
        for left in (Decimal(38), Decimal(36))
        for cost in (Decimal(500), Decimal(600))
    }
    allowed = {Decimal(500), Decimal(600), *(v.quantize(Decimal("0.0001")) for v in blended)}
    assert Decimal(item["unit_cost"]) in allowed
    line = _line(api_client, depot.token, rice)
    assert Decimal(line["qty_on_hand"]) == 46
    assert Decimal(line["avg_cost"]) in allowed - {Decimal(500)}
    _assert_rebuild_agrees(owner_engine, depot.company.company_id)


# --------------------------------------------------------- droits, isolation, traces


def test_only_the_manager_changes_the_purchase_price(api_client: TestClient, depot: Depot) -> None:
    rice = _rice(api_client, depot)
    role = _post(
        api_client,
        depot.token,
        "/api/v1/roles",
        {
            "name": f"Prix {uuid4().hex[:6]}",
            "permissions": ["products:read", "inventory:read", "prices:read", "prices:create"],
        },
    )
    email = f"prix-{uuid4().hex[:8]}@example.com"
    _post(
        api_client,
        depot.token,
        "/api/v1/users",
        {
            "email": email,
            "full_name": "Prix",
            "password": TEST_PASSWORD,
            "role_ids": [role["id"]],
        },
    )
    login = api_client.post(
        "/api/v1/auth/login",
        json={
            "company_slug": depot.company.slug,
            "email": email,
            "password": TEST_PASSWORD,
        },
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    for body in ({"cost_price": "600"}, {"revalue_stock": True}):
        refused = _change(api_client, token, rice, status=403, **body)
        assert refused["error"]["code"] == "permission_denied"
    # Le prix de vente seul reste permis, sans toucher au coût.
    _change(api_client, token, rice, unit_price="1100")
    assert _movements(api_client, depot.token, rice) == []

    # Le journal ne montre pas les montants à qui ne voit pas les coûts.
    _change(api_client, depot.token, rice, cost_price="600")
    [movement] = _movements(api_client, token, rice)
    assert movement["unit_cost"] is None and movement["previous_unit_cost"] is None
    history = _get(api_client, token, f"/api/v1/analytics/products/{rice}/history")
    assert history["items"][0]["type"] == "cost_revaluation"
    assert history["items"][0]["previous_unit_cost"] is None
    assert history["items"][0]["new_unit_cost"] is None


def test_a_seller_is_refused(api_client: TestClient, depot: Depot) -> None:
    rice = _rice(api_client, depot)
    seller = create_user_with_role(
        api_client,
        depot.token,
        depot.company,
        role="vendeur",
        email=f"vendeur-{uuid4().hex[:8]}@example.com",
    )
    _change(api_client, seller, rice, status=403, cost_price="600")


def test_another_company_is_not_found(
    api_client: TestClient, depot: Depot, alpha_token: str
) -> None:
    rice = _rice(api_client, depot)
    _change(api_client, alpha_token, rice, status=404, cost_price="600")
    assert Decimal(_line(api_client, depot.token, rice)["avg_cost"]) == 500


def test_the_change_leaves_its_traces(
    api_client: TestClient, depot: Depot, owner_engine: Engine
) -> None:
    rice = _rice(api_client, depot)
    _change(api_client, depot.token, rice, cost_price="600", cost_reason="typing_error")

    [log] = [
        item
        for item in _get(api_client, depot.token, "/api/v1/audit-logs", page_size="20")["items"]
        if item["entity_table"] == "product_prices"
        and item["diff"].get("after", {}).get("avg_cost") is not None
    ]
    before, after = log["diff"]["before"], log["diff"]["after"]
    assert [Decimal(before[k]) for k in ("cost_price", "avg_cost", "stock_value")] == [
        500,
        500,
        19000,
    ]
    assert [Decimal(after[k]) for k in ("cost_price", "avg_cost", "stock_value")] == [
        600,
        600,
        22800,
    ]
    assert after["cost_reason"] == "typing_error"

    told = [
        item["sentence"]
        for item in _get(api_client, depot.token, "/api/v1/analytics/history")["items"]
    ]
    assert any("a changé le prix d’achat" in line and "→" in line for line in told), told

    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"),
            {"c": str(depot.company.company_id)},
        )
        payload = connection.execute(
            text(
                "SELECT payload FROM business_events "
                "WHERE event_type = 'cost.revalued' AND aggregate_id = :p"
            ),
            {"p": rice},
        ).scalar_one()
    assert Decimal(payload["previous_cost"]) == 500 and Decimal(payload["new_cost"]) == 600


# ------------------------------------------------------------- la base, directement


def _raw(owner_engine: Engine, company: UUID, sql: str, **values: Any) -> None:
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)}
        )
        connection.execute(text(sql), {"c": company, **values})


_INSERT = (
    "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta, unit_cost{more}) "
    "VALUES (:c, :p, '{type}', {qty}, 600{values})"
)


@pytest.mark.parametrize(
    ("kind", "qty", "stock", "cost", "code"),
    [
        ("cost_revaluation", "5", "10", "500", "23514"),
        ("adjustment", "0", "10", "500", "23514"),
        ("cost_revaluation", "0", "0", "500", "CG076"),
        ("cost_revaluation", "0", "10", None, "CG076"),
    ],
)
def test_the_database_refuses_a_wrong_revaluation(
    api_client: TestClient,
    depot: Depot,
    owner_engine: Engine,
    kind: str,
    qty: str,
    stock: str,
    cost: str | None,
    code: str,
) -> None:
    product = _article(api_client, depot.token, "Thé", stock, cost)
    sql = _INSERT.format(more="", type=kind, qty=qty, values="")
    with pytest.raises(DBAPIError) as refused:
        _raw(owner_engine, depot.company.company_id, sql, p=product)
    assert getattr(refused.value.orig, "sqlstate", None) == code


def test_a_revaluation_is_neither_reversed_nor_edited(
    api_client: TestClient, depot: Depot, owner_engine: Engine
) -> None:
    rice = _rice(api_client, depot)
    _change(api_client, depot.token, rice, cost_price="600")
    [movement] = _movements(api_client, depot.token, rice)
    refused = _post(
        api_client,
        depot.token,
        f"/api/v1/inventory/movements/{movement['id']}/reverse",
        None,
        status=409,
    )
    assert refused["error"]["code"] == "movement_not_reversible"
    company = depot.company.company_id
    for sql in (
        _INSERT.format(
            more=", reversal_of_movement_id",
            type="cost_revaluation",
            qty="0",
            values=f", '{movement['id']}'",
        ),
        f"UPDATE inventory_movements SET unit_cost = 1 WHERE id = '{movement['id']}'",
        f"DELETE FROM inventory_movements WHERE id = '{movement['id']}'",
    ):
        with pytest.raises(DBAPIError):
            _raw(owner_engine, company, sql, p=rice)
    assert Decimal(_line(api_client, depot.token, rice)["avg_cost"]) == 600


@pytest.fixture
def alembic_config(migrated_database: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    return config


def test_the_migration_goes_back_and_forth(
    api_client: TestClient, depot: Depot, owner_engine: Engine, alembic_config: Config
) -> None:
    """Descente en 0063 avec un changement au journal, puis remontée : quantités gardées,
    et le recalcul fonctionne des deux côtés."""
    rice = _rice(api_client, depot)
    _change(api_client, depot.token, rice, cost_price="600")
    company = depot.company.company_id
    try:
        command.downgrade(alembic_config, "0063")
        with owner_engine.begin() as connection:
            connection.execute(
                text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)}
            )
            rows = connection.execute(
                text("SELECT qty_ecart, avg_ecart FROM rebuild_product_stock(:c)"),
                {"c": company},
            ).all()
            # Une révision plus ancienne qui revalide la liste refuserait ce type.
            events = connection.execute(
                text("SELECT count(*) FROM business_events WHERE event_type = 'cost.revalued'")
            ).scalar_one()
        assert [tuple(row) for row in rows] == [(0, -100)], "le coût d'avant revient"
        assert events == 0
    finally:
        command.upgrade(alembic_config, "head")
    line = _line(api_client, depot.token, rice)
    assert (Decimal(line["qty_on_hand"]), Decimal(line["avg_cost"])) == (38, 500)
    _change(api_client, depot.token, rice, cost_price="650")
    assert Decimal(_line(api_client, depot.token, rice)["avg_cost"]) == 650
    _assert_rebuild_agrees(owner_engine, company)
