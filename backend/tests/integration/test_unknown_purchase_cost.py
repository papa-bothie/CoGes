"""Un article enregistré sans prix d'achat ; le bénéfice se rétablit quand le gérant le
renseigne (prompt 46, bloc P ; ADR 0138).

Règle (« l'article en attente ») :

* une entrée sans prix (`cost_unknown`) ne bouge pas le coût moyen ; la quantité est
  toujours juste ; un coût de 0 F tapé reste un vrai coût ;
* tant que des unités sans prix sont en stock, chaque sortie est marquée « coût inconnu » ;
  le retour à 0 met fin à l'attente ;
* une ligne marquée sort du bénéfice (jamais comptée à 0 F) et le nombre d'articles
  concernés est rendu ;
* le gérant renseigne le prix : le journal de l'article est rejoué au coût moyen, les
  lignes marquées prennent leur coût, en une transaction, auditée, avec `cost.valued`.
"""

from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.cli import rebuild_stock
from app.core.events.inbox import Event
from app.core.events.types import EventType
from app.core.tenancy import TenantContext, tenant_transaction
from app.modules.analytics import service as analytics_service
from app.modules.analytics.repository import DailySalesFactRepository
from app.workers.tasks.analytics import rebuild_sale_day
from tests.conftest import (
    TEST_PASSWORD,
    DemoCompany,
    _create_demo_company,
    accept_legal,
    auth_headers,
    login_token,
    read_scalar_in_tenant,
    write_headers,
)

pytestmark = pytest.mark.integration


@dataclass
class Shop:
    company: DemoCompany
    manager: str
    supplier: str


def _post(client: TestClient, token: str, path: str, body: Any, status: int = 201) -> Any:
    response = client.post(path, headers=write_headers(token), json=body)
    assert response.status_code == status, f"{path} : {response.text}"
    return response.json()


def _get(client: TestClient, token: str, path: str, **params: str) -> Any:
    response = client.get(path, headers=auth_headers(token), params=params)
    assert response.status_code == 200, f"{path} : {response.text}"
    return response.json()


@pytest.fixture
def shop(api_client: TestClient) -> Shop:
    company = _create_demo_company(f"sans-prix-{uuid4().hex[:8]}")
    manager = login_token(api_client, company)
    supplier = _post(api_client, manager, "/api/v1/suppliers", {"name": "Grossiste"})["id"]
    return Shop(company, manager, str(supplier))


def _article(
    client: TestClient,
    token: str,
    name: str,
    qty: str,
    cost: str | None = None,
    price: str = "1000",
) -> str:
    body: dict[str, Any] = {
        "name": name,
        "unit_price": price,
        "default_tax_rate": "0",
        "opening_qty": qty,
    }
    if cost is not None:
        body["cost_price"] = cost
    return str(_post(client, token, "/api/v1/inventory/products", body)["product"]["id"])


def _sell(client: TestClient, token: str, product: str, qty: str, price: str = "1000") -> str:
    sale = _post(client, token, "/api/v1/sales", {})["id"]
    _post(client, token, f"/api/v1/sales/{sale}/items", {"product_id": product, "qty": qty})
    paid = str(Decimal(qty) * Decimal(price))
    _post(
        client,
        token,
        f"/api/v1/sales/{sale}/confirm",
        {"paid_amount": paid, "method": "cash"},
        status=200,
    )
    return str(sale)


def _stock_line(client: TestClient, token: str, product: str) -> dict[str, Any]:
    items = _get(client, token, "/api/v1/inventory/stock", product_id=product)["items"]
    [line] = [item for item in items if item["product_id"] == product]
    return dict(line)


def _fill(
    client: TestClient, token: str, product: str, cost: str, status: int = 200
) -> dict[str, Any]:
    return dict(
        _post(
            client,
            token,
            f"/api/v1/inventory/products/{product}/purchase-cost",
            {"cost_price": cost},
            status=status,
        )
    )


def _today(client: TestClient, token: str) -> dict[str, Any]:
    return dict(_get(client, token, "/api/v1/analytics/money", period="today"))


def _overview_today(client: TestClient, token: str) -> dict[str, Any]:
    money = _today(client, token)
    return dict(
        _get(
            client,
            token,
            "/api/v1/analytics/overview",
            **{"from": money["period_from"], "to": money["period_to"]},
        )
    )


# ------------------------------------------------------------------- l'enregistrement


def test_an_article_is_created_with_stock_and_no_purchase_price(
    api_client: TestClient, shop: Shop
) -> None:
    created = _post(
        api_client,
        shop.manager,
        "/api/v1/inventory/products",
        {"name": "Savon", "unit_price": "500", "default_tax_rate": "0", "opening_qty": "12"},
    )
    assert created["opening_movement"]["cost_unknown"] is True
    line = _stock_line(api_client, shop.manager, created["product"]["id"])
    assert Decimal(line["qty_on_hand"]) == 12
    assert line["cost_pending"] is True
    # Valeur incomplète : jamais comptée à 0 F en silence, même pour le gérant.
    assert line["stock_value"] is None
    summary = _get(api_client, shop.manager, "/api/v1/inventory/stock/summary")
    assert summary["incomplete_count"] == 1


def test_a_deliberate_zero_cost_is_not_unknown(api_client: TestClient, shop: Shop) -> None:
    sample = _article(api_client, shop.manager, "Échantillon", "5", cost="0")
    line = _stock_line(api_client, shop.manager, sample)
    assert line["cost_pending"] is False
    assert Decimal(line["stock_value"]) == 0

    _sell(api_client, shop.manager, sample, "2")
    money = _today(api_client, shop.manager)
    # Un don ou un échantillon : coût 0 F, tout le prix est gagné.
    assert Decimal(money["sold"]) == Decimal("2000")
    assert Decimal(money["cogs"]) == 0
    assert money["unknown_cost_products"] == 0


def test_a_mixed_delivery_records_both_lines(api_client: TestClient, shop: Shop) -> None:
    rice = _article(api_client, shop.manager, "Riz", "0", cost="500")
    oil = _article(api_client, shop.manager, "Huile", "0")
    delivery = _post(
        api_client,
        shop.manager,
        "/api/v1/inventory/deliveries",
        {
            "supplier_id": shop.supplier,
            "lines": [
                {"product_id": rice, "qty": "10", "unit_cost": "500"},
                {"product_id": oil, "qty": "6"},
            ],
            "payment_mode": "later",
        },
    )
    # La dette du fournisseur porte ce qui a un prix ; le reste se saisira à la main.
    assert Decimal(delivery["total"]) == Decimal("5000")
    assert _stock_line(api_client, shop.manager, rice)["cost_pending"] is False
    oil_line = _stock_line(api_client, shop.manager, oil)
    assert Decimal(oil_line["qty_on_hand"]) == 6
    assert oil_line["cost_pending"] is True


def test_a_delivery_without_any_price_opens_no_debt(api_client: TestClient, shop: Shop) -> None:
    oil = _article(api_client, shop.manager, "Huile", "0")
    delivery = _post(
        api_client,
        shop.manager,
        "/api/v1/inventory/deliveries",
        {
            "supplier_id": shop.supplier,
            "lines": [{"product_id": oil, "qty": "6"}],
            "payment_mode": "later",
        },
    )
    assert delivery["debt_id"] is None
    assert Decimal(delivery["total"]) == 0
    assert Decimal(_stock_line(api_client, shop.manager, oil)["qty_on_hand"]) == 6


def test_a_stock_entry_without_price_is_unknown(api_client: TestClient, shop: Shop) -> None:
    oil = _article(api_client, shop.manager, "Huile", "0")
    movement = _post(
        api_client,
        shop.manager,
        "/api/v1/inventory/movements",
        {"product_id": oil, "type": "purchase_in", "qty_delta": "4"},
    )
    assert movement["cost_unknown"] is True
    assert _stock_line(api_client, shop.manager, oil)["cost_pending"] is True


# ------------------------------------------------------------------------- la vente


def test_a_sale_on_unknown_cost_is_left_out_of_the_profit(
    api_client: TestClient,
    shop: Shop,
    analytics_session_factory: sessionmaker[Any],
    workers_bound_to_test_database: None,
) -> None:
    known = _article(api_client, shop.manager, "Riz", "10", cost="600")
    unknown = _article(api_client, shop.manager, "Savon", "10")
    _sell(api_client, shop.manager, known, "1")
    sale = _sell(api_client, shop.manager, unknown, "2")

    [line] = _get(api_client, shop.manager, f"/api/v1/sales/{sale}")["items"]
    assert line["cost_unknown"] is True

    money = _today(api_client, shop.manager)
    assert Decimal(money["sold"]) == Decimal("3000")
    assert Decimal(money["cogs"]) == Decimal("600")
    # Gagné = le riz seul : 1 000 − 600. Le savon n'est jamais compté à 0 F.
    assert Decimal(money["result"]) == Decimal("400")
    assert Decimal(money["unknown_cost_sold"]) == Decimal("2000")
    assert money["unknown_cost_products"] == 1

    # L'aperçu lit les faits, que le worker réécrit après chaque vente.
    day = dt.date.fromisoformat(money["period_from"])
    ctx = TenantContext(user_id=shop.company.manager_id, company_id=shop.company.company_id)
    with tenant_transaction(ctx, session_factory=analytics_session_factory) as session:
        analytics_service.rebuild_days(session, ctx, days=[day])
    overview = _overview_today(api_client, shop.manager)
    assert Decimal(overview["gross_margin"]) == Decimal("400")
    assert Decimal(overview["unknown_cost_revenue"]) == Decimal("2000")
    assert overview["unknown_cost_products"] == 1

    dashboard = _get(api_client, shop.manager, "/api/v1/dashboard")
    assert Decimal(dashboard["estimated_margin_month"]) == Decimal("400")
    assert dashboard["unknown_cost_products"] == 1


def test_a_return_of_an_unknown_cost_line_is_marked_too(api_client: TestClient, shop: Shop) -> None:
    soap = _article(api_client, shop.manager, "Savon", "10")
    sale = _sell(api_client, shop.manager, soap, "3")
    [item] = _get(api_client, shop.manager, f"/api/v1/sales/{sale}")["items"]
    returned = _post(
        api_client,
        shop.manager,
        f"/api/v1/sales/{sale}/returns",
        {"lines": [{"sale_item_id": item["id"], "qty": "1"}], "reason": "Abîmé"},
    )
    [returned_line] = returned["items"]
    assert returned_line["cost_unknown"] is True

    _fill(api_client, shop.manager, soap, "300")
    detail = _get(api_client, shop.manager, f"/api/v1/sale-returns/{returned['id']}")
    [after] = detail["items"]
    assert after["cost_unknown"] is False
    assert Decimal(after["unit_cost"]) == Decimal("300")
    money = _today(api_client, shop.manager)
    # 2 savons vendus nets à 1 000 F, coût 300 F chacun.
    assert Decimal(money["result"]) == Decimal("1400")
    assert money["unknown_cost_products"] == 0


# ------------------------------------------------------------- le gérant renseigne le prix


def test_the_price_given_later_fills_everything(
    api_client: TestClient,
    shop: Shop,
    session_factory: sessionmaker[Any],
    workers_bound_to_test_database: None,
) -> None:
    soap = _article(api_client, shop.manager, "Savon", "10")
    sale = _sell(api_client, shop.manager, soap, "4")

    pending = _get(api_client, shop.manager, "/api/v1/inventory/cost-pending")
    [row] = pending["items"]
    assert row["product_id"] == soap
    assert row["unknown_sale_lines"] == 1

    done = _fill(api_client, shop.manager, soap, "350")
    assert done["movements_valued"] == 2
    assert done["sale_lines_valued"] == 1
    assert done["return_lines_valued"] == 0

    line = _stock_line(api_client, shop.manager, soap)
    assert line["cost_pending"] is False
    assert Decimal(line["avg_cost"]) == Decimal("350")
    assert Decimal(line["stock_value"]) == Decimal("2100")
    [item] = _get(api_client, shop.manager, f"/api/v1/sales/{sale}")["items"]
    assert (item["cost_unknown"], Decimal(item["unit_cost"])) == (False, Decimal("350"))
    product = _get(api_client, shop.manager, f"/api/v1/products/{soap}")
    assert Decimal(product["cost_price"]) == Decimal("350")

    money = _today(api_client, shop.manager)
    assert Decimal(money["result"]) == Decimal("2600")
    assert money["unknown_cost_products"] == 0
    assert _get(api_client, shop.manager, "/api/v1/inventory/cost-pending")["items"] == []

    # Le recalcul de nuit donne exactement la même chose.
    assert rebuild_stock(shop.company.company_id) == []

    # Trace : audit critique et événement pour les agrégats.
    company = shop.company.company_id
    audited = read_scalar_in_tenant(
        session_factory,
        company,
        "SELECT diff -> 'after' FROM audit_logs WHERE entity_table = 'products' "
        "AND entity_id = :id AND diff -> 'after' ? 'purchase_cost' "
        "ORDER BY id DESC LIMIT 1",
        {"id": soap},
    )
    assert audited["purchase_cost"] == {
        "cost_price": "350.0000",
        "movements": 2,
        "sale_lines": 1,
        "return_lines": 0,
    }
    event = _cost_event(session_factory, company, soap)
    assert event.payload["sale_days"] == [_today(api_client, shop.manager)["period_from"]]

    # Les faits du jour, réécrits par le consommateur, portent le coût retrouvé.
    assert rebuild_sale_day(**event.as_message()) == "rebuilt"
    day = dt.date.fromisoformat(event.payload["sale_days"][0])
    ctx = TenantContext(user_id=shop.company.manager_id, company_id=company)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        totals = DailySalesFactRepository(session, ctx).period_totals(
            period_from=day, period_to=day
        )
    assert totals["cogs_net"] == Decimal("1400")
    assert totals["unknown_cost_revenue"] == 0


def _cost_event(session_factory: sessionmaker[Any], company: UUID, product: str) -> Event:
    ctx = TenantContext(user_id=uuid4(), company_id=company)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        row = session.execute(
            text(
                "SELECT id, aggregate_type, aggregate_id, payload, occurred_at "
                "FROM business_events WHERE event_type = 'cost.valued' "
                "AND aggregate_id = :id ORDER BY id DESC LIMIT 1"
            ),
            {"id": product},
        ).one()
    return Event(
        id=row.id,
        company_id=company,
        event_type=EventType.COST_VALUED,
        aggregate_type=row.aggregate_type,
        aggregate_id=row.aggregate_id,
        payload=row.payload,
        occurred_at=row.occurred_at,
    )


def test_mixed_stock_is_replayed_at_the_weighted_average(
    api_client: TestClient, shop: Shop
) -> None:
    """10 sacs à 500 F, puis 5 sans prix : l'article attend. Trois vendus. Prix 800 F :
    le coût moyen rejoué vaut (10 × 500 + 5 × 800) / 15 = 600 F."""
    rice = _article(api_client, shop.manager, "Riz", "10", cost="500")
    _post(
        api_client,
        shop.manager,
        "/api/v1/inventory/deliveries",
        {
            "supplier_id": shop.supplier,
            "lines": [{"product_id": rice, "qty": "5"}],
            "payment_mode": "later",
        },
    )
    line = _stock_line(api_client, shop.manager, rice)
    # En attente : le coût moyen reste celui des sacs connus, jamais tiré vers 0.
    assert (line["cost_pending"], Decimal(line["avg_cost"])) == (True, Decimal("500"))
    sale = _sell(api_client, shop.manager, rice, "3")
    [item] = _get(api_client, shop.manager, f"/api/v1/sales/{sale}")["items"]
    assert item["cost_unknown"] is True

    _fill(api_client, shop.manager, rice, "800")
    [item] = _get(api_client, shop.manager, f"/api/v1/sales/{sale}")["items"]
    assert Decimal(item["unit_cost"]) == Decimal("600")
    line = _stock_line(api_client, shop.manager, rice)
    assert (Decimal(line["qty_on_hand"]), Decimal(line["avg_cost"])) == (12, Decimal("600"))


def test_back_to_zero_ends_the_wait_and_known_lines_never_move(
    api_client: TestClient, shop: Shop
) -> None:
    soap = _article(api_client, shop.manager, "Savon", "2")
    first = _sell(api_client, shop.manager, soap, "2")
    assert _stock_line(api_client, shop.manager, soap)["cost_pending"] is False
    _post(
        api_client,
        shop.manager,
        "/api/v1/inventory/deliveries",
        {
            "supplier_id": shop.supplier,
            "lines": [{"product_id": soap, "qty": "5", "unit_cost": "400"}],
            "payment_mode": "later",
        },
    )
    second = _sell(api_client, shop.manager, soap, "1")
    [known] = _get(api_client, shop.manager, f"/api/v1/sales/{second}")["items"]
    assert (known["cost_unknown"], Decimal(known["unit_cost"])) == (False, Decimal("400"))

    # Toujours « à compléter » : la première vente attend son prix.
    assert len(_get(api_client, shop.manager, "/api/v1/inventory/cost-pending")["items"]) == 1
    _fill(api_client, shop.manager, soap, "300")
    [old] = _get(api_client, shop.manager, f"/api/v1/sales/{first}")["items"]
    assert (old["cost_unknown"], Decimal(old["unit_cost"])) == (False, Decimal("300"))
    [known] = _get(api_client, shop.manager, f"/api/v1/sales/{second}")["items"]
    assert Decimal(known["unit_cost"]) == Decimal("400")
    assert Decimal(_stock_line(api_client, shop.manager, soap)["avg_cost"]) == Decimal("400")


def test_a_price_already_known_is_refused(api_client: TestClient, shop: Shop) -> None:
    rice = _article(api_client, shop.manager, "Riz", "10", cost="500")
    refused = _fill(api_client, shop.manager, rice, "800", status=409)
    assert refused["error"]["code"] == "cost_already_known"


def test_two_simultaneous_validations_let_one_through(api_client: TestClient, shop: Shop) -> None:
    soap = _article(api_client, shop.manager, "Savon", "10")
    _sell(api_client, shop.manager, soap, "1")

    def give(cost: str) -> Any:
        return api_client.post(
            f"/api/v1/inventory/products/{soap}/purchase-cost",
            headers=write_headers(shop.manager),
            json={"cost_price": cost},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(give, ["300", "450"]))
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    [refused] = [answer.json() for answer in answers if answer.status_code == 409]
    assert refused["error"]["code"] == "cost_already_known"
    winner = next(answer.json() for answer in answers if answer.status_code == 200)
    assert refused["error"]["details"]["cost_price"] == winner["cost_price"]


# ---------------------------------------------------------------------- droits, isolation


def test_a_seller_records_without_price_and_only_the_manager_completes(
    api_client: TestClient, shop: Shop
) -> None:
    """Le vendeur à qui le gérant a donné « Ajouter des articles » crée un article avec du
    stock sans prix ; il ne voit ni ne complète la liste « À compléter »."""
    seller = _seller_who_adds_articles(api_client, shop)
    oil = _article(api_client, seller, "Huile", "3")
    assert _stock_line(api_client, shop.manager, oil)["cost_pending"] is True
    refused = api_client.post(
        f"/api/v1/inventory/products/{oil}/purchase-cost",
        headers=write_headers(seller),
        json={"cost_price": "100"},
    )
    assert refused.status_code == 403
    assert (
        api_client.get("/api/v1/inventory/cost-pending", headers=auth_headers(seller)).status_code
        == 403
    )


def _seller_who_adds_articles(client: TestClient, shop: Shop) -> str:
    role = client.post(
        "/api/v1/roles",
        headers=auth_headers(shop.manager),
        json={
            "name": f"Vendeur+ {uuid4().hex[:6]}",
            "permissions": [
                "products:read",
                "products:create",
                "prices:read",
                "categories:read",
                "inventory:read",
                "inventory:create",
                "sales:read",
            ],
        },
    )
    assert role.status_code == 201, role.text
    email = f"v-{uuid4().hex[:8]}@t.sn"
    created = client.post(
        "/api/v1/users",
        headers=auth_headers(shop.manager),
        json={
            "email": email,
            "full_name": "Vendeur",
            "password": TEST_PASSWORD,
            "role_ids": [role.json()["id"]],
        },
    )
    assert created.status_code == 201, created.text
    login = client.post(
        "/api/v1/auth/login",
        json={"company_slug": shop.company.slug, "email": email, "password": TEST_PASSWORD},
    )
    assert login.status_code == 200, login.text
    return accept_legal(client, str(login.json()["access_token"]))


def test_another_company_neither_sees_nor_completes(api_client: TestClient, shop: Shop) -> None:
    soap = _article(api_client, shop.manager, "Savon", "10")
    other = _create_demo_company(f"autre-{uuid4().hex[:8]}")
    intruder = login_token(api_client, other)
    assert _get(api_client, intruder, "/api/v1/inventory/cost-pending")["items"] == []
    answer = api_client.post(
        f"/api/v1/inventory/products/{soap}/purchase-cost",
        headers=write_headers(intruder),
        json={"cost_price": "100"},
    )
    assert answer.status_code == 404
    assert _stock_line(api_client, shop.manager, soap)["cost_pending"] is True


# ------------------------------------------------------------------------- en base


def test_the_journal_only_moves_from_unknown_to_known_through_the_valuation(
    api_client: TestClient, shop: Shop, session_factory: sessionmaker[Any]
) -> None:
    """La protection est en base : `coges_app` ne réécrit ni un mouvement ni une ligne de
    vente confirmée, même marquée, hors de `value_unknown_cost`."""
    soap = _article(api_client, shop.manager, "Savon", "10")
    _sell(api_client, shop.manager, soap, "1")
    ctx = TenantContext(user_id=shop.company.manager_id, company_id=shop.company.company_id)
    for sql in (
        "UPDATE inventory_movements SET unit_cost = 1, cost_unknown = false WHERE product_id = :id",
        "UPDATE sale_items SET unit_cost = 1, cost_unknown = false WHERE product_id = :id",
    ):
        with (
            pytest.raises(DBAPIError, match="restrict_violation|append-only|figees"),
            tenant_transaction(ctx, session_factory=session_factory) as session,
        ):
            session.execute(text(sql), {"id": soap})
