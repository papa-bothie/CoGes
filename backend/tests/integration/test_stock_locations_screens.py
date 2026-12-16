"""Ce que les écrans du dépôt-réserve lisent (prompt 49, lot F2, ADR 0148).

L'événement `stock.updated` porte le Magasin et la Réserve ; le vrai consommateur en tire
l'alerte « À sortir de la réserve » (`stock_to_move`), distincte de « à commander » ; le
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
    assert alert["title"].endswith(": à sortir de la réserve")
    assert alert["body"] == "Magasin 0 · Réserve 10"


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
    assert listed("store") & ours == {in_store, both}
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
