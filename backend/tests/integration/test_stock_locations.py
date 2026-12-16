"""Le dépôt-réserve : Magasin, Réserve et transferts (prompt 49, lot F1, ADR 0148).

La base d'abord (SQL brut en `coges_app`) : chaque entreprise a son Magasin, la paire d'un
transfert est exigée au COMMIT, un lieu ne descend jamais sous zéro, un transfert ne
s'annule pas, le recalcul retrouve les lieux. Puis l'API : chaque mouvement dans le bon
lieu, le transfert (total, coût moyen et valeur inchangés, refus, idempotence), la vente
refusée avec `in_reserve`, l'offre (Business, ancien Business), les droits, la concurrence.
"""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import create_app_engine
from app.core.errors import BusinessRuleError, sqlstate
from app.core.tenancy import TenantContext, tenant_transaction
from app.modules.inventory import service as inventory_service
from app.modules.inventory.schemas import TransferCreate, TransferLineCreate
from tests.conftest import (
    DemoCompany,
    _create_demo_company,
    auth_headers,
    create_user_with_role,
    login_token,
    role_id,
    write_headers,
)
from tests.helpers.invariants import violations
from tests.integration.billing_harness import set_subscription
from tests.integration.stock_harness import insert_movement, make_product, read_stock
from tests.integration.test_sales_api import _add_line, _draft, _make_customer
from tests.tenancy.harness import Tenant

pytestmark = pytest.mark.usefixtures("app_bound_to_test_database")


# ------------------------------------------------------------------ outils


def _place_violations(owner_engine: Engine, company_id: UUID) -> dict[str, list[str]]:
    """Les contrôles des lieux de `invariants.py` (les entreprises du harnais sont
    partagées : d'autres suites y écrivent des ventes à la main)."""
    return {
        name: rows for name, rows in violations(owner_engine, company_id).items() if "lieu" in name
    }


def _store_and_reserve(session: Session, company_id: UUID) -> tuple[UUID, UUID]:
    """Le Magasin, et une Réserve (créée si besoin, directement en base)."""
    store = session.execute(
        text("SELECT id FROM stock_locations WHERE kind = 'store'")
    ).scalar_one()
    reserve = session.execute(
        text("SELECT id FROM stock_locations WHERE kind = 'reserve' AND is_active")
    ).scalar_one_or_none()
    if reserve is None:
        reserve = session.execute(
            text(
                "INSERT INTO stock_locations (company_id, name, kind) "
                "VALUES (:company_id, 'Réserve', 'reserve') RETURNING id"
            ),
            {"company_id": company_id},
        ).scalar_one()
    return store, reserve


def _put(
    session: Session, tenant: Tenant, product_id: UUID, location_id: UUID, qty: str, cost: str
) -> None:
    session.execute(
        text(
            "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta, "
            "unit_cost, location_id) VALUES (:c, :p, 'purchase_in', :q, :u, :l)"
        ),
        {
            "c": tenant.company_id,
            "p": product_id,
            "q": Decimal(qty),
            "u": Decimal(cost),
            "l": location_id,
        },
    )


def _at(session: Session, product_id: UUID, location_id: UUID) -> Decimal:
    qty = session.execute(
        text(
            "SELECT qty_on_hand FROM product_location_stock "
            "WHERE product_id = :p AND location_id = :l"
        ),
        {"p": product_id, "l": location_id},
    ).scalar_one_or_none()
    return Decimal("0") if qty is None else Decimal(qty)


def _raw_transfer(
    session: Session,
    tenant: Tenant,
    product_id: UUID,
    origin: UUID,
    target: UUID,
    qty: str,
    *,
    halves: tuple[str, ...] = ("transfer_out", "transfer_in"),
) -> UUID:
    transfer_id = session.execute(
        text(
            "INSERT INTO stock_transfers (company_id, from_location_id, to_location_id) "
            "VALUES (:c, :f, :t) RETURNING id"
        ),
        {"c": tenant.company_id, "f": origin, "t": target},
    ).scalar_one()
    line_id = session.execute(
        text(
            "INSERT INTO stock_transfer_lines (company_id, transfer_id, product_id, qty) "
            "VALUES (:c, :t, :p, :q) RETURNING id"
        ),
        {"c": tenant.company_id, "t": transfer_id, "p": product_id, "q": Decimal(qty)},
    ).scalar_one()
    for half in halves:
        out = half == "transfer_out"
        session.execute(
            text(
                "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta, "
                "unit_cost, ref_type, ref_id, location_id) VALUES (:c, :p, "
                "CAST(:k AS movement_type), :q, 0, 'transfer_line', :r, :l)"
            ),
            {
                "c": tenant.company_id,
                "p": product_id,
                "k": half,
                "q": -Decimal(qty) if out else Decimal(qty),
                "r": line_id,
                "l": origin if out else target,
            },
        )
    return UUID(str(line_id))


def _business_shop(platform_session_factory: sessionmaker[Any]) -> tuple[DemoCompany, Any]:
    shop = _create_demo_company(f"depot-{uuid4().hex[:8]}")
    set_subscription(platform_session_factory, shop.company_id, plan="business")
    return shop, None


@pytest.fixture
def business(
    api_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> tuple[DemoCompany, str]:
    """Une boutique neuve sur Business, et le jeton de sa gérante."""
    return new_business_shop(api_client, platform_session_factory)


def new_business_shop(
    client: TestClient, platform_session_factory: sessionmaker[Any]
) -> tuple[DemoCompany, str]:
    shop, _ = _business_shop(platform_session_factory)
    return shop, login_token(client, shop)


def _activate(client: TestClient, token: str) -> dict[str, Any]:
    response = client.post("/api/v1/inventory/locations/reserve", headers=auth_headers(token))
    assert response.status_code in (200, 201), response.text
    body: dict[str, Any] = response.json()
    return body


def _locations(client: TestClient, token: str) -> dict[str, str]:
    response = client.get("/api/v1/inventory/locations", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return {item["kind"]: item["id"] for item in response.json()["items"]}


def _product(client: TestClient, token: str, **body: Any) -> str:
    payload = {"name": f"Riz {uuid4().hex[:8]}", "unit_price": "1000", "unit": "sac", **body}
    created = client.post("/api/v1/products", headers=auth_headers(token), json=payload)
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _supplier(client: TestClient, token: str) -> str:
    created = client.post(
        "/api/v1/suppliers",
        headers=auth_headers(token),
        json={"name": f"Grossiste {uuid4().hex[:6]}"},
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _deliver(
    client: TestClient, token: str, product_id: str, qty: str, cost: str, location: str | None
) -> Any:
    body: dict[str, Any] = {
        "supplier_id": _supplier(client, token),
        "lines": [{"product_id": product_id, "qty": qty, "unit_cost": cost}],
        "payment_mode": "now",
    }
    if location is not None:
        body["location_id"] = location
    return client.post("/api/v1/inventory/deliveries", headers=write_headers(token), json=body)


def _line(client: TestClient, token: str, product_id: str) -> dict[str, Any]:
    response = client.get(
        "/api/v1/inventory/stock", params={"product_id": product_id}, headers=auth_headers(token)
    )
    assert response.status_code == 200, response.text
    line: dict[str, Any] = next(
        item for item in response.json()["items"] if item["product_id"] == product_id
    )
    return line


def _by_kind(line: dict[str, Any]) -> dict[str, Decimal]:
    return {place["kind"]: Decimal(place["qty_on_hand"]) for place in line["locations"]}


def _transfer(
    client: TestClient,
    token: str,
    origin: str,
    target: str,
    product_id: str,
    qty: str,
    key: str | None = None,
) -> Any:
    return client.post(
        "/api/v1/inventory/transfers",
        headers=write_headers(token, key),
        json={
            "from_location_id": origin,
            "to_location_id": target,
            "lines": [{"product_id": product_id, "qty": qty}],
        },
    )


def _sell(
    client: TestClient, token: str, product_id: str, qty: str, *, on_credit: bool = False
) -> str:
    """Une vente payée comptant ; à crédit, à un client (elle reste annulable)."""
    if on_credit:
        sale_id = _draft(client, token, customer_id=_make_customer(client, token))
    else:
        sale_id = _draft(client, token)
    added = _add_line(client, token, sale_id, product_id, qty=qty)
    assert added.status_code == 201, added.text
    confirmed = client.post(
        f"/api/v1/sales/{sale_id}/confirm",
        headers=write_headers(token),
        json={} if on_credit else {"paid_amount": str(Decimal(qty) * 1000), "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text
    return sale_id


# ------------------------------------------------------------------ la base


def test_every_company_has_exactly_one_store(
    session_factory: sessionmaker[Any], tenant_a: Tenant, tenant_b: Tenant
) -> None:
    """Créé avec l'entreprise par la base, quel que soit le chemin (ici du SQL brut)."""
    for tenant in (tenant_a, tenant_b):
        with tenant_transaction(tenant.ctx, session_factory=session_factory) as session:
            stores = session.execute(
                text("SELECT name, is_active FROM stock_locations WHERE kind = 'store'")
            ).all()
        assert [(row.name, row.is_active) for row in stores] == [("Magasin", True)]


def test_a_second_store_or_active_reserve_is_refused(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    for kind in ("store", "reserve"):
        with (
            pytest.raises(DBAPIError) as refused,
            tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
        ):
            _store_and_reserve(session, tenant_a.company_id)
            session.execute(
                text(
                    "INSERT INTO stock_locations (company_id, name, kind) VALUES (:c, 'Encore', :k)"
                ),
                {"c": tenant_a.company_id, "k": kind},
            )
        assert sqlstate(refused.value) == "23505"


def test_a_movement_without_place_goes_to_the_store(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    """L'ancien code n'écrit aucun lieu : tout va au Magasin, comme avant."""
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        insert_movement(session, tenant_a, product_id, "initial", "10", unit_cost="500")
        store, _ = _store_and_reserve(session, tenant_a.company_id)
        assert _at(session, product_id, store) == Decimal("10")
        located = session.execute(
            text("SELECT location_id FROM inventory_movements WHERE product_id = :p"),
            {"p": product_id},
        ).scalar_one()
        assert located == store


def test_a_place_never_goes_below_zero(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    """Le total suffit (10), le Magasin non (2) : `CG070`, même hors transfert."""
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, store, "2", "500")
        _put(session, tenant_a, product_id, reserve, "8", "500")
    with (
        pytest.raises(DBAPIError) as refused,
        tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text(
                "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta, "
                "unit_cost, location_id, reason_code) VALUES (:c, :p, 'loss', -3, 0, :l, "
                "'damaged')"
            ),
            {"c": tenant_a.company_id, "p": product_id, "l": store},
        )
    assert sqlstate(refused.value) == "CG070"


def test_a_transfer_moves_without_touching_total_cost_or_value(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, store, "3", "500")
        _put(session, tenant_a, product_id, reserve, "7", "800")
        before = read_stock(session, product_id)
        _raw_transfer(session, tenant_a, product_id, reserve, store, "5")
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        after = read_stock(session, product_id)
        assert (after.qty_on_hand, after.avg_cost, after.stock_value) == (
            before.qty_on_hand,
            before.avg_cost,
            before.stock_value,
        )
        assert (_at(session, product_id, store), _at(session, product_id, reserve)) == (
            Decimal("8"),
            Decimal("2"),
        )
        stamped = session.execute(
            text(
                "SELECT DISTINCT unit_cost FROM inventory_movements "
                "WHERE product_id = :p AND type::text LIKE 'transfer_%'"
            ),
            {"p": product_id},
        ).scalar_one()
        assert stamped == before.avg_cost, "timbré au coût moyen du moment"


def test_an_incomplete_transfer_is_refused_at_commit(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, reserve, "5", "500")
    with (
        pytest.raises(DBAPIError) as refused,
        tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
    ):
        _raw_transfer(session, tenant_a, product_id, reserve, store, "2", halves=("transfer_out",))
    assert sqlstate(refused.value) == "CG072"
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        assert _at(session, product_id, reserve) == Decimal("5"), "rien n'est resté"


def test_a_half_that_differs_from_its_line_is_refused(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    """Une moitié qui part d'ailleurs, ou d'une autre quantité, que sa ligne."""
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, store, "5", "500")
        _put(session, tenant_a, product_id, reserve, "5", "500")
    with (
        pytest.raises(DBAPIError) as refused,
        tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
    ):
        # La ligne dit Réserve → Magasin ; les moitiés écrites partent du Magasin.
        _raw_transfer(session, tenant_a, product_id, store, reserve, "2", halves=())
        line_id = session.execute(
            text("SELECT id FROM stock_transfer_lines WHERE product_id = :p"),
            {"p": product_id},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta, "
                "unit_cost, ref_type, ref_id, location_id) VALUES (:c, :p, 'transfer_out', "
                "-3, 0, 'transfer_line', :r, :l)"
            ),
            {"c": tenant_a.company_id, "p": product_id, "r": line_id, "l": store},
        )
    assert sqlstate(refused.value) == "CG072"


def test_a_transfer_is_never_reversed_and_never_edited(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, reserve, "5", "500")
        _raw_transfer(session, tenant_a, product_id, reserve, store, "2")
        out_id = session.execute(
            text(
                "SELECT id FROM inventory_movements WHERE product_id = :p AND type = 'transfer_out'"
            ),
            {"p": product_id},
        ).scalar_one()
    with (
        pytest.raises(DBAPIError) as reversed_,
        tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text(
                "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta, "
                "unit_cost, reversal_of_movement_id) VALUES (:c, :p, 'adjustment', 2, 0, :o)"
            ),
            {"c": tenant_a.company_id, "p": product_id, "o": out_id},
        )
    assert sqlstate(reversed_.value) == "CG072"
    with (
        pytest.raises(DBAPIError) as edited,
        tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text("UPDATE stock_transfer_lines SET qty = 1 WHERE product_id = :p"),
            {"p": product_id},
        )
    assert sqlstate(edited.value) == "23001"


def test_a_place_holding_stock_does_not_close(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        _, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, reserve, "1", "500")
    with (
        pytest.raises(DBAPIError) as refused,
        tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text("UPDATE stock_locations SET is_active = false WHERE id = :id"), {"id": reserve}
        )
    assert sqlstate(refused.value) == "CG071"


def test_rebuild_finds_the_same_places_and_realigns_a_drift(
    session_factory: sessionmaker[Any], tenant_a: Tenant, owner_engine: Engine
) -> None:
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, reserve, "9", "500")
        _raw_transfer(session, tenant_a, product_id, reserve, store, "4")
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        gaps = session.execute(
            text("SELECT * FROM rebuild_product_stock(:c) WHERE product_id = :p"),
            {"c": tenant_a.company_id, "p": product_id},
        ).all()
        assert gaps == [], "le recalcul retrouve exactement les mêmes chiffres"
    assert _place_violations(owner_engine, tenant_a.company_id) == {}

    # Une écriture hors trigger (que rien d'applicatif ne fait) : le recalcul la voit.
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        session.execute(
            text(
                "UPDATE product_location_stock SET qty_on_hand = 1 "
                "WHERE product_id = :p AND location_id = :l"
            ),
            {"p": product_id, "l": store},
        )
    assert _place_violations(owner_engine, tenant_a.company_id)
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        gap = session.execute(
            text("SELECT * FROM rebuild_product_stock(:c) WHERE product_id = :p"),
            {"c": tenant_a.company_id, "p": product_id},
        ).one()
        assert (gap.qty_ecart, gap.location_ecart) == (Decimal("0"), Decimal("3"))
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        assert _at(session, product_id, store) == Decimal("4")
    assert _place_violations(owner_engine, tenant_a.company_id) == {}


def test_a_company_never_sees_the_places_of_another(
    session_factory: sessionmaker[Any], tenant_a: Tenant, tenant_b: Tenant
) -> None:
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        own = {row[0] for row in session.execute(text("SELECT company_id FROM stock_locations"))}
        seen = {
            row[0] for row in session.execute(text("SELECT company_id FROM product_location_stock"))
        }
    assert own == {tenant_a.company_id}
    assert seen <= {tenant_a.company_id}
    with tenant_transaction(tenant_b.ctx, session_factory=session_factory) as session:
        b_store = session.execute(
            text("SELECT id FROM stock_locations WHERE kind = 'store'")
        ).scalar_one()
    with (
        pytest.raises(DBAPIError),
        tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
    ):
        product_id = make_product(session, tenant_a)
        _put(session, tenant_a, product_id, b_store, "1", "500")


# ------------------------------------------------------------------ l'API


def test_a_shop_without_reserve_is_unchanged(api_client: TestClient, alpha_token: str) -> None:
    """Le Magasin seul : la vente refuse comme avant, sans `in_reserve`."""
    product_id = _product(api_client, alpha_token)
    _deliver(api_client, alpha_token, product_id, "3", "600", None)
    line = _line(api_client, alpha_token, product_id)
    assert [place["kind"] for place in line["locations"]] == ["store"]
    sale_id = _draft(api_client, alpha_token)
    refused = _add_line(api_client, alpha_token, sale_id, product_id, qty="5")
    assert refused.status_code == 409
    error = refused.json()["error"]
    assert error["message"] == "Il n'en reste que 3 sacs."
    assert "in_reserve" not in error["details"]


def test_activating_the_reserve_is_idempotent(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    first = api_client.post("/api/v1/inventory/locations/reserve", headers=auth_headers(token))
    assert first.status_code == 201, first.text
    again = api_client.post("/api/v1/inventory/locations/reserve", headers=auth_headers(token))
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert list(_locations(api_client, token)) == ["store", "reserve"]


def test_a_pro_shop_cannot_activate_the_reserve(api_client: TestClient) -> None:
    shop = _create_demo_company(f"pro-{uuid4().hex[:8]}")
    token = login_token(api_client, shop)
    refused = api_client.post("/api/v1/inventory/locations/reserve", headers=auth_headers(token))
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "plan_feature_required"
    assert list(_locations(api_client, token)) == ["store"]


def test_every_movement_lands_in_the_right_place(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    """Livraison en réserve, ouverture au magasin, transfert, vente, retour, annulation,
    correction, perte en réserve : chacun au bon endroit, la somme vaut toujours le total."""
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)

    received = _deliver(api_client, token, product_id, "30", "600", places["reserve"])
    assert received.status_code == 201, received.text
    assert received.json()["location_id"] == places["reserve"]
    assert _by_kind(_line(api_client, token, product_id)) == {"store": 0, "reserve": 30}

    moved = _transfer(api_client, token, places["reserve"], places["store"], product_id, "8")
    assert moved.status_code == 201, moved.text
    assert moved.json()["lines"][0]["from_qty_after"] == "22.000"
    assert moved.json()["lines"][0]["to_qty_after"] == "8.000"

    sale_id = _sell(api_client, token, product_id, "3", on_credit=True)
    assert _by_kind(_line(api_client, token, product_id)) == {"store": 5, "reserve": 22}

    cancelled = api_client.post(
        f"/api/v1/sales/{sale_id}/cancel", headers=write_headers(token), json={"reason": "Erreur"}
    )
    assert cancelled.status_code == 200, cancelled.text
    assert _by_kind(_line(api_client, token, product_id)) == {"store": 8, "reserve": 22}

    corrected_sale = _sell(api_client, token, product_id, "2")
    corrected = api_client.post(
        f"/api/v1/sales/{corrected_sale}/correct", headers=write_headers(token), json={}
    )
    assert corrected.status_code in (200, 201), corrected.text
    assert _by_kind(_line(api_client, token, product_id)) == {"store": 8, "reserve": 22}

    returned_sale = _sell(api_client, token, product_id, "2")
    item_id = api_client.get(f"/api/v1/sales/{returned_sale}", headers=auth_headers(token)).json()[
        "items"
    ][0]["id"]
    returned = api_client.post(
        f"/api/v1/sales/{returned_sale}/returns",
        headers=write_headers(token),
        json={"lines": [{"sale_item_id": item_id, "qty": "1"}]},
    )
    assert returned.status_code == 201, returned.text
    assert _by_kind(_line(api_client, token, product_id)) == {"store": 7, "reserve": 22}

    lost = api_client.post(
        "/api/v1/inventory/movements",
        headers=auth_headers(token),
        json={
            "product_id": product_id,
            "qty_delta": "-2",
            "reason_code": "damaged",
            "location_id": places["reserve"],
        },
    )
    assert lost.status_code == 201, lost.text
    assert lost.json()["location_id"] == places["reserve"]
    line = _line(api_client, token, product_id)
    assert _by_kind(line) == {"store": 7, "reserve": 20}
    assert Decimal(line["qty_on_hand"]) == Decimal("27")

    opened = api_client.post(
        "/api/v1/inventory/products",
        headers=auth_headers(token),
        json={
            "name": f"Huile {uuid4().hex[:6]}",
            "unit_price": "1500",
            "cost_price": "1000",
            "opening_qty": "12",
            "location_id": places["reserve"],
        },
    )
    assert opened.status_code == 201, opened.text
    new_id = opened.json()["product"]["id"]
    assert _by_kind(_line(api_client, token, new_id)) == {"store": 0, "reserve": 12}


def test_a_transfer_keeps_total_cost_and_value(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)
    _deliver(api_client, token, product_id, "4", "500", places["store"])
    _deliver(api_client, token, product_id, "6", "900", places["reserve"])
    before = _line(api_client, token, product_id)
    assert (
        _transfer(
            api_client, token, places["reserve"], places["store"], product_id, "6"
        ).status_code
        == 201
    )
    after = _line(api_client, token, product_id)
    for field in ("qty_on_hand", "avg_cost", "stock_value"):
        assert after[field] == before[field], field
    assert _by_kind(after) == {"store": 10, "reserve": 0}


def test_a_transfer_beyond_the_origin_writes_nothing(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    first = _product(api_client, token)
    second = _product(api_client, token)
    _deliver(api_client, token, first, "10", "500", places["reserve"])
    _deliver(api_client, token, second, "2", "500", places["reserve"])
    refused = api_client.post(
        "/api/v1/inventory/transfers",
        headers=write_headers(token),
        json={
            "from_location_id": places["reserve"],
            "to_location_id": places["store"],
            "lines": [{"product_id": first, "qty": "5"}, {"product_id": second, "qty": "3"}],
        },
    )
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == "insufficient_stock_at_location"
    assert error["message"] == "Il n'en reste que 2 sacs dans la réserve."
    assert error["details"]["product_id"] == second
    assert _by_kind(_line(api_client, token, first)) == {"store": 0, "reserve": 10}
    history = api_client.get("/api/v1/inventory/transfers", headers=auth_headers(token)).json()
    assert history["total"] == 0


def test_a_replayed_transfer_moves_once(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)
    _deliver(api_client, token, product_id, "10", "500", places["reserve"])
    key = uuid4().hex
    first = _transfer(api_client, token, places["reserve"], places["store"], product_id, "4", key)
    again = _transfer(api_client, token, places["reserve"], places["store"], product_id, "4", key)
    assert first.status_code == again.status_code == 201
    assert first.json() == again.json()
    assert _by_kind(_line(api_client, token, product_id)) == {"store": 4, "reserve": 6}
    history = api_client.get("/api/v1/inventory/transfers", headers=auth_headers(token)).json()
    assert history["total"] == 1
    assert history["items"][0]["lines"] == [
        {
            "product_id": product_id,
            "qty": "4.000",
            "product_name": history["items"][0]["lines"][0]["product_name"],
            "unit": "sac",
            "from_qty_after": None,
            "to_qty_after": None,
        }
    ]


def test_the_sale_is_refused_with_what_the_reserve_holds(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)
    _deliver(api_client, token, product_id, "12", "500", places["reserve"])
    sale_id = _draft(api_client, token)
    refused = _add_line(api_client, token, sale_id, product_id, qty="1")
    assert refused.status_code == 409
    error = refused.json()["error"]
    assert error["message"] == "Il n'en reste plus au magasin. 12 sacs dans la réserve."
    assert (error["details"]["available"], error["details"]["in_reserve"]) == ("0", "12.000")

    # Le transfert en un geste, puis la vente passe ; la confirmation relit le Magasin.
    assert (
        _transfer(
            api_client, token, places["reserve"], places["store"], product_id, "1"
        ).status_code
        == 201
    )
    assert _add_line(api_client, token, sale_id, product_id, qty="1").status_code == 201
    other = _draft(api_client, token)
    assert _add_line(api_client, token, other, product_id, qty="1").status_code == 201
    first = api_client.post(
        f"/api/v1/sales/{sale_id}/confirm",
        headers=write_headers(token),
        json={"paid_amount": "1000", "method": "cash"},
    )
    assert first.status_code == 200, first.text
    second = api_client.post(
        f"/api/v1/sales/{other}/confirm",
        headers=write_headers(token),
        json={"paid_amount": "1000", "method": "cash"},
    )
    assert second.status_code == 409
    assert second.json()["error"]["details"]["in_reserve"] == "11.000"


def test_a_shop_back_on_pro_can_only_empty_its_reserve(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    platform_session_factory: sessionmaker[Any],
) -> None:
    shop, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)
    _deliver(api_client, token, product_id, "10", "500", places["reserve"])
    set_subscription(platform_session_factory, shop.company_id, plan="starter")

    def refused(response: Any) -> None:
        assert response.status_code == 403, response.text
        assert response.json()["error"]["code"] == "plan_feature_required"

    refused(_transfer(api_client, token, places["store"], places["reserve"], product_id, "1"))
    refused(_deliver(api_client, token, product_id, "1", "500", places["reserve"]))
    refused(
        api_client.post(
            "/api/v1/inventory/movements",
            headers=auth_headers(token),
            json={
                "product_id": product_id,
                "qty_delta": "-1",
                "reason_code": "damaged",
                "location_id": places["reserve"],
            },
        )
    )
    # La Réserve reste, rien n'a bougé seul ; la vider vers le Magasin reste permis.
    assert _locations(api_client, token) == places
    assert _by_kind(_line(api_client, token, product_id)) == {"store": 0, "reserve": 10}
    emptied = _transfer(api_client, token, places["reserve"], places["store"], product_id, "10")
    assert emptied.status_code == 201, emptied.text
    assert _by_kind(_line(api_client, token, product_id)) == {"store": 10, "reserve": 0}
    assert _deliver(api_client, token, product_id, "1", "500", None).status_code == 201


def test_transferring_needs_its_right(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    """Le gérant d'office ; un vendeur seulement si le gérant coche la ligne."""
    shop, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _product(api_client, token)
    _deliver(api_client, token, product_id, "5", "500", places["reserve"])
    seller = create_user_with_role(
        api_client, token, shop, role="vendeur", email=f"v-{uuid4().hex[:6]}@depot.example.com"
    )
    denied = _transfer(api_client, seller, places["reserve"], places["store"], product_id, "1")
    assert denied.status_code == 403
    assert denied.json()["error"]["details"]["required_permission"] == "inventory:transfer"

    seller_role = role_id(api_client, token, "vendeur")
    grid = api_client.get("/api/v1/roles/abilities", headers=auth_headers(token))
    assert grid.status_code == 200, grid.text
    labels = {row["key"]: row["label"] for row in grid.json()["abilities"]}
    assert labels["transfer"] == "Transférer entre le magasin et la réserve"
    seller_row = next(row for row in grid.json()["roles"] if row["role_id"] == seller_role)
    assert "transfer" not in seller_row["abilities"], "pas au vendeur par défaut"
    granted = api_client.put(
        f"/api/v1/roles/{seller_role}/abilities",
        headers=auth_headers(token),
        json={"abilities": [*seller_row["abilities"], "transfer"]},
    )
    assert granted.status_code == 200, granted.text
    allowed = _transfer(api_client, seller, places["reserve"], places["store"], product_id, "1")
    assert allowed.status_code == 201, allowed.text


def test_another_company_gets_404_on_my_places(
    api_client: TestClient, business: tuple[DemoCompany, str], beta_token: str
) -> None:
    _, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    mine = _product(api_client, beta_token)
    crossed = _transfer(api_client, beta_token, places["reserve"], places["store"], mine, "1")
    assert crossed.status_code == 404
    assert places["reserve"] not in _locations(api_client, beta_token).values()


# ------------------------------------------------------------------ concurrence


@pytest.fixture
def concurrent_session_factory(
    migrated_database: str, database_urls: tuple[str, str]
) -> Iterator[sessionmaker[Any]]:
    _, app_url = database_urls
    engine: Engine = create_app_engine(app_url, pool_size=4, max_overflow=0)
    try:
        yield sessionmaker(bind=engine, expire_on_commit=False, future=True)
    finally:
        engine.dispose()


def test_two_transfers_and_a_sale_never_leave_a_place_negative(
    concurrent_session_factory: sessionmaker[Any], tenant_a: Tenant, owner_engine: Engine
) -> None:
    """Magasin 1, Réserve 3 : deux transferts de 2 et une vente de 2, lancés ensemble
    contre le verrou de l'article. Un seul transfert passe ; aucun lieu sous zéro."""
    ctx = TenantContext(user_id=tenant_a.user_id, company_id=tenant_a.company_id)
    with tenant_transaction(ctx, session_factory=concurrent_session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, store, "1", "500")
        _put(session, tenant_a, product_id, reserve, "3", "500")

    def transfer(_: int) -> str:
        try:
            with tenant_transaction(ctx, session_factory=concurrent_session_factory) as session:
                inventory_service.transfer_stock(
                    session,
                    ctx,
                    TransferCreate(
                        from_location_id=reserve,
                        to_location_id=store,
                        lines=[TransferLineCreate(product_id=product_id, qty=Decimal("2"))],
                    ),
                )
        except BusinessRuleError as exc:
            return exc.code
        return "transfert"

    def sell(_: int) -> str:
        try:
            with tenant_transaction(ctx, session_factory=concurrent_session_factory) as session:
                inventory_service.record_sale_out(
                    session, ctx, product_id=product_id, qty=Decimal("2"), sale_item_id=uuid4()
                )
        except BusinessRuleError as exc:
            return exc.code
        return "vente"

    with ThreadPoolExecutor(max_workers=3) as pool:
        with tenant_transaction(ctx, session_factory=concurrent_session_factory) as session:
            # Le test tient le verrou de l'article : les trois écritures s'y heurtent.
            session.execute(
                text("SELECT 1 FROM product_stock WHERE product_id = :p FOR UPDATE"),
                {"p": product_id},
            )
            futures = [pool.submit(transfer, 1), pool.submit(transfer, 2), pool.submit(sell, 3)]
        outcomes = sorted(future.result() for future in futures)

    assert outcomes.count("transfert") == 1
    assert "insufficient_stock_at_location" in outcomes
    with tenant_transaction(ctx, session_factory=concurrent_session_factory) as session:
        store_qty, reserve_qty = _at(session, product_id, store), _at(session, product_id, reserve)
        total = read_stock(session, product_id).qty_on_hand
    assert store_qty >= 0 and reserve_qty >= 0
    assert store_qty + reserve_qty == total
    sold = Decimal("2") if "vente" in outcomes else Decimal("0")
    assert total == Decimal("4") - sold
    assert _place_violations(owner_engine, tenant_a.company_id) == {}


def test_a_failed_trigger_is_translated(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    """Le service rend `insufficient_stock_at_location` si la base refuse (`CG070`)."""
    ctx = TenantContext(user_id=tenant_a.user_id, company_id=tenant_a.company_id)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, reserve, "1", "500")
    with (
        pytest.raises(BusinessRuleError) as refused,
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        inventory_service.transfer_stock(
            session,
            ctx,
            TransferCreate(
                from_location_id=reserve,
                to_location_id=store,
                lines=[TransferLineCreate(product_id=product_id, qty=Decimal("2"))],
            ),
        )
    assert refused.value.code == "insufficient_stock_at_location"


# ------------------------------------------------------------------ déploiement (ADR 0083)

#: Les colonnes du modèle `InventoryMovement` de `main` (avant la révision 0058) :
#: exactement ce que le code en production écrit, `location_id` absent.
_PRODUCTION_INSERT = text(
    """
    INSERT INTO inventory_movements
        (id, company_id, product_id, type, qty_delta, unit_cost, cost_unknown, ref_type,
         ref_id, reversal_of_movement_id, supplier_id, note, reason_code, created_by)
    VALUES (:id, :c, :p, CAST(:type AS movement_type), :qty, :cost, false, :ref_type,
            :ref_id, :reversal, NULL, NULL, CAST(:reason AS stock_reason), :user)
    """
)


def _production_insert(
    session: Session,
    tenant: Tenant,
    product_id: UUID,
    movement_type: str,
    qty: str,
    *,
    cost: str = "0",
    ref_type: str | None = None,
    reversal: UUID | None = None,
    reason: str | None = None,
) -> UUID:
    movement_id = uuid4()
    session.execute(
        _PRODUCTION_INSERT,
        {
            "id": movement_id,
            "c": tenant.company_id,
            "p": product_id,
            "type": movement_type,
            "qty": Decimal(qty),
            "cost": Decimal(cost),
            "ref_type": ref_type,
            "ref_id": uuid4() if ref_type else None,
            "reversal": reversal,
            "reason": reason,
            "user": tenant.user_id,
        },
    )
    return movement_id


def test_the_code_in_production_keeps_working_after_0058(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    """Pendant le déploiement, l'ancienne image tourne sur la base migrée : ses
    mouvements, sans `location_id`, sont acceptés et rangés au Magasin ; son inverse
    suit l'origine ; son appel du recalcul (colonnes lues par nom) marche toujours.

    Une transaction par mouvement, comme le vrai code : `now()` est l'heure de la
    transaction, et le recalcul rejoue `(occurred_at, id)`. Deux mouvements d'une même
    transaction seraient rejoués dans l'ordre de leurs UUID, tirés au hasard."""

    def step(write: Any) -> Any:
        with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
            return write(session)

    product_id = step(lambda session: make_product(session, tenant_a))
    store, reserve = step(lambda session: _store_and_reserve(session, tenant_a.company_id))
    step(lambda s: _production_insert(s, tenant_a, product_id, "purchase_in", "10", cost="500"))
    step(
        lambda s: _production_insert(
            s, tenant_a, product_id, "sale_out", "-3", ref_type="sale_item"
        )
    )
    lost = step(
        lambda s: _production_insert(s, tenant_a, product_id, "loss", "-1", reason="damaged")
    )
    step(lambda s: _production_insert(s, tenant_a, product_id, "adjustment", "1", reversal=lost))
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        placed = (
            session.execute(
                text("SELECT DISTINCT location_id FROM inventory_movements WHERE product_id = :p"),
                {"p": product_id},
            )
            .scalars()
            .all()
        )
        assert placed == [store]
        assert _at(session, product_id, store) == Decimal("7")
        assert read_stock(session, product_id).qty_on_hand == Decimal("7")

    # L'inverse écrit par l'ancien code d'un mouvement de la Réserve y retourne.
    step(lambda s: _put(s, tenant_a, product_id, reserve, "4", "500"))
    in_reserve = step(
        lambda s: s.execute(
            text("SELECT id FROM inventory_movements WHERE product_id = :p AND location_id = :l"),
            {"p": product_id, "l": reserve},
        ).scalar_one()
    )
    step(
        lambda s: _production_insert(
            s, tenant_a, product_id, "adjustment", "-4", reversal=in_reserve
        )
    )
    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        assert _at(session, product_id, reserve) == Decimal("0")
        rows = session.execute(
            text("SELECT * FROM rebuild_product_stock(:c)"), {"c": tenant_a.company_id}
        ).all()
        assert all(
            hasattr(row, name) for row in rows for name in ("product_id", "qty_ecart", "avg_ecart")
        )
        assert [row for row in rows if row.product_id == product_id] == []


# ------------------------------------------------------------------ migration


@pytest.fixture
def alembic_config(migrated_database: str) -> Any:
    from alembic.config import Config

    from tests.conftest import BACKEND_ROOT

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    return config


_TOTALS = text("SELECT product_id, qty_on_hand, avg_cost FROM product_stock ORDER BY product_id")


def test_the_migration_puts_history_in_the_store_and_keeps_totals(
    alembic_config: Any, session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    """Descente en 0057 (avec un transfert dans le journal) puis remontée : tout
    l'historique au Magasin, les totaux identiques avant et après."""
    from alembic import command

    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        product_id = make_product(session, tenant_a)
        store, reserve = _store_and_reserve(session, tenant_a.company_id)
        _put(session, tenant_a, product_id, store, "4", "500")
        _put(session, tenant_a, product_id, reserve, "6", "700")
        _raw_transfer(session, tenant_a, product_id, reserve, store, "2")
    command.downgrade(alembic_config, "0057")
    try:
        with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
            before = session.execute(_TOTALS).all()
    finally:
        command.upgrade(alembic_config, "head")

    with tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session:
        assert session.execute(_TOTALS).all() == before
        store = session.execute(
            text("SELECT id FROM stock_locations WHERE kind = 'store'")
        ).scalar_one()
        assert (
            session.execute(
                text("SELECT count(*) FROM inventory_movements WHERE location_id <> :s"),
                {"s": store},
            ).scalar_one()
            == 0
        )
        per_place = session.execute(
            text(
                "SELECT s.product_id FROM product_stock s LEFT JOIN product_location_stock l "
                "ON l.product_id = s.product_id AND l.location_id = :s "
                "WHERE coalesce(l.qty_on_hand, -1) <> s.qty_on_hand"
            ),
            {"s": store},
        ).all()
        assert per_place == []
        assert _at(session, product_id, store) == Decimal("10")
