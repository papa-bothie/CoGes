"""Chiffres par boutique dans l'administration (prompt 58, bloc B, ADR 0163).

Articles actifs, photos et date de la dernière vente **confirmée** : deux nombres et une
date, rendus par `company_usage()`. Aucun nombre de ventes, aucun montant, aucune ligne.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.core import clock
from app.core.tenancy import TenantContext, tenant_transaction
from app.main import app
from tests.conftest import (
    BACKEND_ROOT,
    TEST_BASE_URL,
    DemoCompany,
    _create_demo_company,
    auth_headers,
)
from tests.integration import sales_harness as sales
from tests.integration.billing_harness import product_cap, set_subscription
from tests.integration.facts_harness import backdate
from tests.integration.platform_harness import create_platform_account, platform_login

LIST = "/api/v1/platform/companies"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
USAGE_KEYS = {
    "plan_name",
    "active_products",
    "max_products",
    "photo_count",
    "last_sale_at",
    "days_since_last_sale",
}


@pytest.fixture
def client(platform_bound_to_test_database: None) -> Iterator[TestClient]:
    with TestClient(app, base_url=TEST_BASE_URL) as test_client:
        yield test_client


@pytest.fixture
def headers(client: TestClient) -> dict[str, str]:
    """Le profil support suffit : ce sont des lectures."""
    return auth_headers(platform_login(client, create_platform_account("support")))


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "now", lambda: NOW)


def _shop(marker: str = "usage") -> DemoCompany:
    return _create_demo_company(f"{marker}-{uuid4().hex[:8]}")


def _run(session_factory: sessionmaker[Any], company_id: UUID, sql: str, **params: Any) -> None:
    with tenant_transaction(
        TenantContext.bootstrap(company_id), session_factory=session_factory
    ) as session:
        session.execute(text(sql), {"company": company_id, **params})


def _products(session_factory: sessionmaker[Any], company_id: UUID, count: int) -> None:
    _run(
        session_factory,
        company_id,
        "INSERT INTO products (company_id, sku, name) "
        "SELECT :company, CAST(:marker AS text) || n, 'Article ' || n "
        "FROM generate_series(1, :count) n",
        marker=f"U-{uuid4().hex[:8]}-",
        count=count,
    )


def _sale(
    session_factory: sessionmaker[Any],
    shop: DemoCompany,
    sold_at: datetime,
    status: str = "confirmed",
) -> None:
    tenant: Any = SimpleNamespace(company_id=shop.company_id, user_id=shop.manager_id)
    with tenant_transaction(
        TenantContext.bootstrap(shop.company_id), session_factory=session_factory
    ) as session:
        product = session.execute(
            text(
                "INSERT INTO products (company_id, sku, name, is_active, is_stock_tracked) "
                "VALUES (:company, :sku, 'Service', false, false) RETURNING id"
            ),
            {"company": shop.company_id, "sku": f"S-{uuid4().hex[:10]}"},
        ).scalar_one()
        sale = sales.make_sale(session, tenant)
        sales.add_line(session, tenant, sale, product)
        backdate(session, tenant, sale, sold_at)
        if status != "draft":
            sales.confirm(session, tenant, sale)
        if status == "cancelled":
            sales.cancel(session, tenant, sale)


def _one(client: TestClient, headers: dict[str, str], shop: DemoCompany) -> dict[str, Any]:
    response = client.get(f"{LIST}/{shop.company_id}", headers=headers)
    assert response.status_code == 200, response.text
    detail: dict[str, Any] = response.json()
    [row] = client.get(LIST, headers=headers, params={"search": shop.slug}).json()["items"]
    usage = {key: detail[key] for key in USAGE_KEYS}
    assert {key: row[key] for key in USAGE_KEYS} == usage, "liste et fiche se contredisent"
    return usage


# ------------------------------------------------------------------ les chiffres


def test_a_new_shop_has_never_sold(client: TestClient, headers: dict[str, str]) -> None:
    assert _one(client, headers, _shop()) == {
        "plan_name": "Pro",
        "active_products": 0,
        "max_products": None,
        "photo_count": 0,
        "last_sale_at": None,
        "days_since_last_sale": None,
    }


def test_only_active_articles_and_kept_photos_count(
    client: TestClient,
    headers: dict[str, str],
    session_factory: sessionmaker[Any],
    owner_engine: Engine,
) -> None:
    shop, other = _shop(), _shop()
    _products(session_factory, shop.company_id, 5)
    _products(session_factory, other.company_id, 2)
    one = "(SELECT id FROM products WHERE is_active AND deleted_at IS NULL LIMIT 1)"
    _run(session_factory, shop.company_id, f"UPDATE products SET is_active = false WHERE id={one}")
    _run(session_factory, shop.company_id, f"UPDATE products SET deleted_at = now() WHERE id={one}")
    folder = f"coges-test/{shop.company_id}"
    _run(
        session_factory,
        shop.company_id,
        "UPDATE products SET photo_public_id = CAST(:folder AS text) || '/' || "
        "replace(id::text, '-', ''), photo_version = 1, photo_width = 10, photo_height = 10 "
        "WHERE is_active AND deleted_at IS NULL",
        folder=folder,
    )
    usage = _one(client, headers, shop)
    assert (usage["active_products"], usage["photo_count"]) == (3, 3)
    assert _one(client, headers, other)["active_products"] == 2
    with product_cap(owner_engine, 500):
        assert _one(client, headers, shop)["max_products"] == 500


def test_the_limit_follows_the_plan_and_the_exception(
    client: TestClient,
    headers: dict[str, str],
    platform_session_factory: sessionmaker[Any],
    owner_engine: Engine,
) -> None:
    shop = _shop()
    with product_cap(owner_engine, 500):
        set_subscription(platform_session_factory, shop.company_id, max_products_override=800)
        assert _one(client, headers, shop)["max_products"] == 800
        set_subscription(platform_session_factory, shop.company_id, plan="business")
        usage = _one(client, headers, shop)
    assert (usage["plan_name"], usage["max_products"]) == ("Business", None)


def test_drafts_and_cancelled_sales_are_not_sales(
    client: TestClient,
    headers: dict[str, str],
    session_factory: sessionmaker[Any],
    frozen: None,
) -> None:
    shop = _shop()
    _sale(session_factory, shop, NOW - timedelta(days=1), "draft")
    _sale(session_factory, shop, NOW - timedelta(days=2), "cancelled")
    assert _one(client, headers, shop)["last_sale_at"] is None
    _sale(session_factory, shop, NOW - timedelta(days=40))
    _sale(session_factory, shop, NOW - timedelta(days=90))
    usage = _one(client, headers, shop)
    assert usage["days_since_last_sale"] == 40
    assert datetime.fromisoformat(usage["last_sale_at"]) == NOW - timedelta(days=40)


@pytest.mark.parametrize(
    ("timezone", "sold_at", "days"),
    [
        ("Africa/Dakar", NOW - timedelta(hours=2), 0),
        # 23 h 30 la veille : treize heures plus tôt, mais un jour de calendrier.
        ("Africa/Dakar", datetime(2026, 12, 14, 23, 30, tzinfo=UTC), 1),
        # Le même instant, déjà le 15 à Paris.
        ("Europe/Paris", datetime(2026, 12, 14, 23, 30, tzinfo=UTC), 0),
        # Une vente datée plus tard que maintenant ne donne jamais un nombre négatif.
        ("Africa/Dakar", NOW + timedelta(days=2), 0),
    ],
)
def test_days_are_counted_on_the_calendar_of_the_shop(
    client: TestClient,
    headers: dict[str, str],
    session_factory: sessionmaker[Any],
    frozen: None,
    timezone: str,
    sold_at: datetime,
    days: int,
) -> None:
    shop = _shop()
    _run(
        session_factory,
        shop.company_id,
        "UPDATE companies SET timezone = :tz WHERE id = :company",
        tz=timezone,
    )
    _sale(session_factory, shop, sold_at)
    assert _one(client, headers, shop)["days_since_last_sale"] == days


# ------------------------------------------------------------------ les tris


@pytest.fixture
def ranked(session_factory: sessionmaker[Any]) -> tuple[str, dict[str, DemoCompany]]:
    """Cinq boutiques d'un même marqueur : deux n'ont jamais vendu."""
    marker = f"rang{uuid4().hex[:6]}"
    shops = {name: _shop(f"{marker}-{name}") for name in ("neuve", "active", "morte", "lente")}
    shops["vide"] = _shop(f"{marker}-vide")
    for name, days in (("active", 1), ("lente", 20), ("morte", 200)):
        _sale(session_factory, shops[name], datetime.now(UTC) - timedelta(days=days))
    for name, count in (("active", 3), ("lente", 7), ("neuve", 1)):
        _products(session_factory, shops[name].company_id, count)
    return marker, shops


def _order(client: TestClient, headers: dict[str, str], marker: str, **params: Any) -> list[str]:
    response = client.get(LIST, headers=headers, params={"search": marker, **params})
    assert response.status_code == 200, response.text
    return [item["slug"].split("-")[1] for item in response.json()["items"]]


def test_the_most_inactive_shops_come_first(
    client: TestClient, headers: dict[str, str], ranked: tuple[str, dict[str, DemoCompany]]
) -> None:
    marker, _ = ranked
    # « jamais » en tête, l'inscription la plus ancienne d'abord.
    expected = ["neuve", "vide", "morte", "lente", "active"]
    assert _order(client, headers, marker, sort="last_sale") == expected
    pages = [
        name
        for page in (1, 2, 3)
        for name in _order(client, headers, marker, sort="last_sale", page=page, page_size=2)
    ]
    assert pages == expected


def test_the_biggest_catalogues_come_first(
    client: TestClient, headers: dict[str, str], ranked: tuple[str, dict[str, DemoCompany]]
) -> None:
    marker, _ = ranked
    order = _order(client, headers, marker, sort="products")
    assert order[:3] == ["lente", "active", "neuve"] and set(order[3:]) == {"morte", "vide"}


def test_the_default_order_and_the_filters_stay(
    client: TestClient,
    headers: dict[str, str],
    ranked: tuple[str, dict[str, DemoCompany]],
) -> None:
    marker, _ = ranked
    assert _order(client, headers, marker) == ["vide", "lente", "morte", "active", "neuve"]
    assert len(_order(client, headers, marker, sort="last_sale", status="trial")) == 5
    assert _order(client, headers, marker, sort="last_sale", status="suspended") == []
    refused = client.get(LIST, headers=headers, params={"sort": "sales_count"})
    assert refused.status_code == 422


# ------------------------------------------------------------------ la fuite


def test_the_function_gives_three_values_and_restores_the_context(
    platform_session_factory: sessionmaker[Any], session_factory: sessionmaker[Any]
) -> None:
    shop, other = _shop(), _shop()
    _products(session_factory, shop.company_id, 1)
    session = platform_session_factory()
    try:
        session.execute(
            text("SELECT set_config('app.company_id', :id, true)"), {"id": str(other.company_id)}
        )
        rows = session.execute(
            text("SELECT * FROM company_usage(CAST(:ids AS uuid[]))"),
            {"ids": [str(shop.company_id), str(uuid4())]},
        )
        assert set(rows.keys()) == {
            "company_id",
            "active_products",
            "photo_count",
            "last_sale_at",
        }
        values = {row.company_id: row.active_products for row in rows}
        assert values[shop.company_id] == 1
        context = session.execute(text("SELECT current_setting('app.company_id', true)"))
        assert context.scalar_one() == str(other.company_id)
    finally:
        session.rollback()
        session.close()


def test_a_shop_cannot_call_the_function(
    session_factory: sessionmaker[Any], owner_engine: Engine
) -> None:
    shop = _shop()
    with pytest.raises(ProgrammingError, match="permission denied"):
        _run(
            session_factory,
            shop.company_id,
            "SELECT * FROM company_usage(ARRAY[CAST(:company AS uuid)])",
        )
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT pg_get_userbyid(proowner) AS owner, prosecdef FROM pg_proc "
                "WHERE proname = 'company_usage'"
            )
        ).one()
    assert (row.owner, row.prosecdef) == ("coges_billing", True)


def test_sorting_the_whole_directory_stays_fast(
    client: TestClient, headers: dict[str, str], platform_session_factory: sessionmaker[Any]
) -> None:
    """Le tri lit les chiffres de toutes les boutiques : 500 d'un coup, sous la seconde."""
    session = platform_session_factory()
    try:
        ids = session.execute(text("SELECT id FROM companies LIMIT 500")).scalars().all()
        ids = (list(ids) * 500)[:500]
        start = time.perf_counter()
        session.execute(
            text("SELECT count(*) FROM company_usage(CAST(:ids AS uuid[]))"),
            {"ids": [str(company) for company in ids]},
        ).scalar_one()
        elapsed = time.perf_counter() - start
    finally:
        session.rollback()
        session.close()
    assert elapsed < 1.0, f"500 boutiques en {elapsed:.2f} s"


# ------------------------------------------------------------ la migration


def test_the_revision_goes_down_and_up(owner_engine: Engine, migrated_database: str) -> None:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    exists = text(
        "SELECT to_regprocedure('company_usage(uuid[])') IS NOT NULL, "
        "has_column_privilege('coges_billing', 'sales', 'sold_at', 'SELECT')"
    )
    command.downgrade(config, "0067")
    try:
        with owner_engine.connect() as connection:
            assert tuple(connection.execute(exists).one()) == (False, False)
    finally:
        command.upgrade(config, "head")
    with owner_engine.connect() as connection:
        assert tuple(connection.execute(exists).one()) == (True, True)
