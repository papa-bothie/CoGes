"""Ce que les écrans du dépôt-réserve lisent (prompt 49, lot F2, ADR 0148).

L'événement `stock.updated` porte le Magasin et la Réserve ; le vrai consommateur en tire
l'alerte « À sortir du dépôt » (`stock_to_move`), distincte de « à commander » ; le
Stock se filtre par lieu ; l'historique des transferts dit qui et quoi.
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.events.inbox import Event
from app.core.events.types import EventType
from app.modules.inventory.events import stock_updated_payload
from app.workers.tasks.notifications import on_stock_updated
from tests.conftest import DemoCompany, auth_headers, create_user_with_role
from tests.integration.test_stock_locations import (
    _activate,
    _deliver,
    _locations,
    _product,
    _sell,
    _transfer,
    new_business_shop,
)

pytestmark = pytest.mark.usefixtures("app_bound_to_test_database")


@pytest.fixture
def business(
    api_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> tuple[DemoCompany, str]:
    """Une boutique neuve sur Business, et le jeton de sa gérante."""
    return new_business_shop(api_client, platform_session_factory)


_ids = itertools.count(950_000_000)


def _last_payload(owner_engine: Engine, company_id: UUID, product_id: str) -> dict[str, Any]:
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)}
        )
        payload: dict[str, Any] = connection.execute(
            text(
                "SELECT payload FROM business_events WHERE event_type = 'stock.updated' "
                "AND aggregate_id = :p ORDER BY id DESC LIMIT 1"
            ),
            {"p": product_id},
        ).scalar_one()
    return payload


def _replay(company_id: UUID, product_id: str, payload: dict[str, Any]) -> None:
    """Joue le corps tel que l'Inventory l'a écrit, par le vrai consommateur."""
    on_stock_updated(
        **Event(
            id=next(_ids),
            company_id=company_id,
            event_type=EventType.STOCK_UPDATED,
            aggregate_type="product",
            aggregate_id=UUID(product_id),
            payload=payload,
            occurred_at=datetime.now(UTC),
        ).as_message()
    )


def _alerts(client: TestClient, token: str, product_id: str) -> list[str]:
    response = client.get("/api/v1/notifications?page_size=100", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return sorted(
        item["type"]
        for item in response.json()["items"]
        if item["data"].get("entity_id") == product_id
    )


# ------------------------------------------------------------------ l'événement


def test_the_event_carries_both_places_only_with_a_reserve(
    api_client: TestClient,
    alpha_token: str,
    company_alpha: DemoCompany,
    business: tuple[DemoCompany, str],
    owner_engine: Engine,
) -> None:
    alone = _product(api_client, alpha_token)
    _deliver(api_client, alpha_token, alone, "3", "500", None)
    payload = _last_payload(owner_engine, company_alpha.company_id, alone)
    assert "store_qty" not in payload and "below_store_point" not in payload

    shop, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token, store_reorder_point="4")
    _deliver(api_client, token, product_id, "10", "500", places["reserve"])
    payload = _last_payload(owner_engine, shop.company_id, product_id)
    assert (payload["store_qty"], payload["reserve_qty"], payload["below_store_point"]) == (
        "0.000",
        "10.000",
        True,
    )
    _transfer(api_client, token, places["reserve"], places["store"], product_id, "6")
    payload = _last_payload(owner_engine, shop.company_id, product_id)
    assert payload["transfer"] is True
    assert (payload["store_qty"], payload["reserve_qty"], payload["below_store_point"]) == (
        "6.000",
        "4.000",
        False,
    )


# ------------------------------------------------------------------ l'alerte


def test_an_empty_store_with_reserve_alerts_once_without_a_threshold(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    owner_engine: Engine,
) -> None:
    """Sans seuil magasin : l'alerte part quand le Magasin est vide et la Réserve en a.
    Jamais « à commander » ni « épuisé » : le total n'a pas franchi son seuil."""
    shop, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token, reorder_point="2")
    _deliver(api_client, token, product_id, "10", "500", places["reserve"])
    payload = _last_payload(owner_engine, shop.company_id, product_id)
    _replay(shop.company_id, product_id, payload)
    _replay(shop.company_id, product_id, payload)
    assert _alerts(api_client, token, product_id) == ["stock_to_move"]

    feed = api_client.get("/api/v1/notifications?page_size=100", headers=auth_headers(token))
    alert = next(i for i in feed.json()["items"] if i["data"].get("entity_id") == product_id)
    assert alert["title"].endswith(": à sortir du dépôt")
    assert alert["body"] == "En boutique 0 · Au dépôt 10"


def test_the_store_threshold_decides_and_a_full_store_says_nothing(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    owner_engine: Engine,
) -> None:
    shop, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token, store_reorder_point="5")
    _deliver(api_client, token, product_id, "8", "500", places["store"])
    _deliver(api_client, token, product_id, "20", "500", places["reserve"])
    _replay(shop.company_id, product_id, _last_payload(owner_engine, shop.company_id, product_id))
    assert _alerts(api_client, token, product_id) == []

    _sell(api_client, token, product_id, "3")  # Magasin 5 : au seuil magasin.
    _replay(shop.company_id, product_id, _last_payload(owner_engine, shop.company_id, product_id))
    assert _alerts(api_client, token, product_id) == ["stock_to_move"]


def test_an_empty_reserve_never_asks_to_move(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    owner_engine: Engine,
) -> None:
    """Magasin vide et Réserve vide : c'est « épuisé », seul, comme aujourd'hui."""
    shop, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)
    _deliver(api_client, token, product_id, "2", "500", places["store"])
    _sell(api_client, token, product_id, "2")
    _replay(shop.company_id, product_id, _last_payload(owner_engine, shop.company_id, product_id))
    assert _alerts(api_client, token, product_id) == ["stock_out"]


def test_the_move_alert_goes_to_who_can_transfer(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    owner_engine: Engine,
) -> None:
    shop, token = business
    seller = create_user_with_role(
        api_client, token, shop, role="vendeur", email=f"v-{uuid4().hex[:6]}@depot.example.com"
    )
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)
    _deliver(api_client, token, product_id, "4", "500", places["reserve"])
    _replay(shop.company_id, product_id, _last_payload(owner_engine, shop.company_id, product_id))
    assert _alerts(api_client, token, product_id) == ["stock_to_move"]
    assert _alerts(api_client, seller, product_id) == []


def test_a_transfer_event_never_alerts_to_order(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
) -> None:
    """Un transfert sous le seuil total ne refait pas « à commander » (le total n'a pas
    bougé) ; s'il vide le Magasin, il peut demander de sortir de la réserve."""
    shop, token = business
    product_id = _product(api_client, token, reorder_point="50")
    payload = stock_updated_payload(
        product_id=UUID(product_id),
        qty_on_hand=Decimal("10"),
        avg_cost=Decimal("500"),
        movement_id=uuid4(),
        below_reorder_point=True,
        transfer=True,
        places=(Decimal("0"), Decimal("10"), True),
    )
    _replay(shop.company_id, product_id, payload)
    assert _alerts(api_client, token, product_id) == ["stock_to_move"]


# ------------------------------------------------------------------ les écrans


def test_the_stock_filters_by_place(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    alpha_token: str,
) -> None:
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    in_store = _product(api_client, token)
    in_reserve = _product(api_client, token)
    both = _product(api_client, token)
    _deliver(api_client, token, in_store, "3", "500", places["store"])
    _deliver(api_client, token, in_reserve, "3", "500", places["reserve"])
    _deliver(api_client, token, both, "3", "500", places["store"])
    _deliver(api_client, token, both, "3", "500", places["reserve"])

    def listed(location: str | None, who: str = token) -> set[str]:
        params: dict[str, Any] = {"page_size": 100}
        if location:
            params["location"] = location
        response = api_client.get(
            "/api/v1/inventory/stock", params=params, headers=auth_headers(who)
        )
        assert response.status_code == 200, response.text
        return {item["product_id"] for item in response.json()["items"]}

    ours = {in_store, in_reserve, both}
    assert listed(None) & ours == ours
    # La boutique est l'écran Stock (point 7 de l'amendement du 17 décembre) : tous les
    # articles, même celui qui n'est qu'au dépôt ; le dépôt, seulement ce qu'il contient.
    assert listed("store") & ours == ours
    assert listed("store") >= listed(None)
    assert listed("reserve") & ours == {in_reserve, both}
    # Une boutique sans Réserve : le filtre « Réserve » est vide, jamais en erreur.
    assert listed("reserve", alpha_token) == set()
    refused = api_client.get(
        "/api/v1/inventory/stock", params={"location": "garage"}, headers=auth_headers(token)
    )
    assert refused.status_code == 422


def test_the_transfer_history_says_who_and_what(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
) -> None:
    shop, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token, name="Huile 5 L dépôt")
    _deliver(api_client, token, product_id, "6", "500", places["reserve"])
    _transfer(api_client, token, places["reserve"], places["store"], product_id, "2")
    history = api_client.get("/api/v1/inventory/transfers", headers=auth_headers(token)).json()
    entry = history["items"][0]
    assert entry["created_by_name"]
    assert entry["lines"][0]["product_name"] == "Huile 5 L dépôt"
    assert entry["lines"][0]["unit"] == "sac"


def test_the_seller_reads_places_without_seeing_costs(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    session_factory: sessionmaker[Any],
) -> None:
    """Les quantités par lieu sont des quantités : le vendeur les voit (ADR 0137)."""
    shop, token = business
    seller = create_user_with_role(
        api_client, token, shop, role="vendeur", email=f"v-{uuid4().hex[:6]}@depot.example.com"
    )
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)
    _deliver(api_client, token, product_id, "5", "500", places["reserve"])
    line = api_client.get(
        "/api/v1/inventory/stock", params={"product_id": product_id}, headers=auth_headers(seller)
    ).json()["items"][0]
    assert {place["kind"]: place["qty_on_hand"] for place in line["locations"]} == {
        "store": "0.000",
        "reserve": "5.000",
    }
    assert line["avg_cost"] is None


def test_the_view_of_a_place_reads_its_quantity_state_and_value(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
) -> None:
    """Amendement du 17 décembre, points 4 et 7 : en boutique (l'écran Stock) et au dépôt,
    le chiffre principal est la quantité du lieu ; l'état se lit au seuil boutique, sinon au
    seuil de l'article ; le résumé donne les articles, la quantité et la valeur du lieu
    (quantité × coût moyen)."""
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    rice = _product(api_client, token, reorder_point="10", store_reorder_point="5")
    oil = _product(api_client, token, reorder_point="4")
    empty_in_store = _product(api_client, token)
    _deliver(api_client, token, rice, "4", "500", places["store"])
    _deliver(api_client, token, rice, "30", "500", places["reserve"])
    _deliver(api_client, token, oil, "6", "1000", places["store"])
    _deliver(api_client, token, empty_in_store, "12", "200", places["reserve"])

    def lines(location: str | None) -> dict[str, dict[str, Any]]:
        params: dict[str, Any] = {"page_size": 100}
        if location:
            params["location"] = location
        response = api_client.get(
            "/api/v1/inventory/stock", params=params, headers=auth_headers(token)
        )
        assert response.status_code == 200, response.text
        return {item["product_id"]: item for item in response.json()["items"]}

    everywhere = lines(None)
    assert everywhere[rice]["place_qty"] is None
    assert everywhere[rice]["to_move"] is True  # 4 en boutique, seuil boutique 5.
    assert everywhere[oil]["to_move"] is False
    assert everywhere[empty_in_store]["to_move"] is True  # Vide en boutique, 12 au dépôt.

    store = lines("store")
    assert Decimal(store[rice]["place_qty"]) == Decimal("4")
    assert store[rice]["place_status"] == "low"  # Seuil boutique 5, pas le seuil 10.
    assert Decimal(store[rice]["qty_on_hand"]) == Decimal("34")  # Le total, en petit.
    assert store[rice]["status"] == "ok"  # L'état du total ne change pas.
    assert Decimal(store[oil]["place_qty"]) == Decimal("6")
    assert store[oil]["place_status"] == "ok"  # Seuil de l'article 4, sans seuil boutique.
    assert store[empty_in_store]["place_status"] == "out"
    # « À sortir du dépôt » d'abord (l'article vide en boutique, puis le riz sous son seuil
    # boutique), puis le reste.
    order = [pid for pid in store if pid in {rice, oil, empty_in_store}]
    assert order == [empty_in_store, rice, oil]
    assert [store[pid]["to_move"] for pid in order] == [True, True, False]
    low_only = api_client.get(
        "/api/v1/inventory/stock",
        params={"location": "store", "status": "low", "page_size": 100},
        headers=auth_headers(token),
    ).json()["items"]
    assert rice in {item["product_id"] for item in low_only}
    assert oil not in {item["product_id"] for item in low_only}

    reserve = lines("reserve")
    assert set(reserve) >= {rice, empty_in_store}
    assert oil not in reserve
    assert Decimal(reserve[rice]["place_qty"]) == Decimal("30")
    assert reserve[rice]["place_status"] == "ok"

    def summary(location: str | None) -> dict[str, Any]:
        params = {"location": location} if location else {}
        response = api_client.get(
            "/api/v1/inventory/stock/summary", params=params, headers=auth_headers(token)
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    at_reserve = summary("reserve")
    assert at_reserve["product_count"] == 2
    assert Decimal(at_reserve["place_qty"]) == Decimal("42")
    # 30 × 500 + 12 × 200 : la quantité du dépôt au coût moyen de chaque article.
    assert Decimal(at_reserve["stock_value"]) == Decimal("17400")
    at_store = summary("store")
    assert at_store["product_count"] == 2  # Riz et huile ; l'article vide n'y est pas compté.
    assert Decimal(at_store["place_qty"]) == Decimal("10")
    assert Decimal(at_store["stock_value"]) == Decimal("8000")
    assert at_store["out_count"] == 1
    assert at_store["low_count"] == 1
    assert summary(None)["to_move_count"] == 2
    assert summary(None)["place_qty"] is None


def test_a_shop_without_reserve_reads_no_place_fields(
    api_client: TestClient, alpha_token: str
) -> None:
    body = api_client.get(
        "/api/v1/inventory/stock/summary", headers=auth_headers(alpha_token)
    ).json()
    assert body["to_move_count"] is None
    items = api_client.get(
        "/api/v1/inventory/stock", params={"page_size": 5}, headers=auth_headers(alpha_token)
    ).json()["items"]
    assert all(item["to_move"] is None and item["place_qty"] is None for item in items)


def test_the_depot_page_sorts_by_quantity(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
) -> None:
    """Point 7 : la page Dépôt trie par quantité au dépôt, la plus grande d'abord, et ne
    liste que ce que le dépôt contient."""
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    few = _product(api_client, token)
    many = _product(api_client, token)
    store_only = _product(api_client, token)
    _deliver(api_client, token, few, "2", "500", places["reserve"])
    _deliver(api_client, token, few, "50", "500", places["store"])
    _deliver(api_client, token, many, "9", "500", places["reserve"])
    _deliver(api_client, token, store_only, "40", "500", places["store"])
    response = api_client.get(
        "/api/v1/inventory/stock",
        params={"location": "reserve", "sort": "qty", "page_size": 100},
        headers=auth_headers(token),
    )
    assert response.status_code == 200, response.text
    order = [item["product_id"] for item in response.json()["items"]]
    assert store_only not in order
    ours = [pid for pid in order if pid in {few, many}]
    # 9 au dépôt avant 2 au dépôt, même si le total du second est plus grand.
    assert ours == [many, few]
    refused = api_client.get(
        "/api/v1/inventory/stock", params={"sort": "price"}, headers=auth_headers(token)
    )
    assert refused.status_code == 422
