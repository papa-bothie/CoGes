"""Limite d'articles par offre (prompt 58, bloc L, ADR 0162).

La base d'abord, attaquée directement sous `coges_app` : c'est `products_plan_limit` qui
refuse l'article de trop, à la création comme à la réactivation, y compris en concurrence.
Puis l'API (création, création avec stock, modification, import), l'exception d'une
boutique, la licence sur site et la migration aller-retour.

Pro permet 500 articles depuis la révision 0070 (ADR 0165) ; `product_cap` pose une limite
plus petite le temps d'un test.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.core.errors import sqlstate
from app.core.tenancy import TenantContext, tenant_transaction
from tests.conftest import (
    BACKEND_ROOT,
    DemoCompany,
    _create_demo_company,
    auth_headers,
    create_user_with_role,
    login_token,
    write_headers,
)
from tests.integration.billing_harness import product_cap, set_subscription, subscription_row
from tests.integration.platform_harness import create_platform_account, platform_login

pytestmark = pytest.mark.usefixtures(
    "app_bound_to_test_database", "platform_bound_to_test_database"
)

LIMIT = "CG080"
CODE = "plan_product_limit_reached"


@pytest.fixture
def shop() -> DemoCompany:
    return _create_demo_company(f"limite-{uuid4().hex[:8]}")


@pytest.fixture
def cap_of_5(owner_engine: Engine) -> Iterator[None]:
    with product_cap(owner_engine, 5):
        yield


def _insert(session: Session, company_id: UUID, count: int = 1, *, active: bool = True) -> None:
    session.execute(
        text(
            "INSERT INTO products (company_id, sku, name, is_active) "
            "SELECT :company_id, CAST(:marker AS text) || n, 'Article ' || n, :active "
            "FROM generate_series(1, :count) n"
        ),
        {
            "company_id": company_id,
            "marker": f"L-{uuid4().hex[:8]}-",
            "count": count,
            "active": active,
        },
    )


def _fill(
    session_factory: sessionmaker[Any], company_id: UUID, count: int, *, active: bool = True
) -> None:
    with tenant_transaction(
        TenantContext.bootstrap(company_id), session_factory=session_factory
    ) as session:
        _insert(session, company_id, count, active=active)


def _execute(session_factory: sessionmaker[Any], company_id: UUID, sql: str) -> int:
    with tenant_transaction(
        TenantContext.bootstrap(company_id), session_factory=session_factory
    ) as session:
        return session.execute(text(sql)).rowcount  # type: ignore[no-any-return,attr-defined]


def _usage(session_factory: sessionmaker[Any], company_id: UUID) -> tuple[int | None, int]:
    with tenant_transaction(
        TenantContext.bootstrap(company_id), session_factory=session_factory
    ) as session:
        row = session.execute(
            text("SELECT max_products, active_products FROM current_plan()")
        ).one()
        return row.max_products, row.active_products


def _refused(session_factory: sessionmaker[Any], company_id: UUID, count: int = 1) -> None:
    with pytest.raises(DBAPIError) as caught:
        _fill(session_factory, company_id, count)
    assert sqlstate(caught.value) == LIMIT


def _create(client: TestClient, token: str, **fields: Any) -> Any:
    return client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": f"Savon {uuid4().hex[:6]}", "unit": "piece", "unit_price": "500", **fields},
    )


# ------------------------------------------------------------------ la base


def test_only_pro_has_a_limit_of_500(owner_engine: Engine) -> None:
    """Entrée en vigueur avec les CGU 1.2 (révision 0070, ADR 0165)."""
    with owner_engine.connect() as connection:
        caps = {
            row.code: row.max_products
            for row in connection.execute(
                text(
                    "SELECT code, max_products FROM plans "
                    "WHERE code IN ('starter', 'business', 'premium')"
                )
            )
        }
    assert caps == {"starter": 500, "business": None, "premium": None}


def test_the_500th_enters_and_the_501st_is_refused(
    owner_engine: Engine, session_factory: sessionmaker[Any], shop: DemoCompany
) -> None:
    with product_cap(owner_engine, 500):
        _fill(session_factory, shop.company_id, 499)
        _fill(session_factory, shop.company_id, 1)
        _refused(session_factory, shop.company_id)
        assert _usage(session_factory, shop.company_id) == (500, 500)


def test_a_bulk_insert_cannot_jump_over_the_limit(
    session_factory: sessionmaker[Any], shop: DemoCompany, cap_of_5: None
) -> None:
    _refused(session_factory, shop.company_id, 6)
    assert _usage(session_factory, shop.company_id) == (5, 0)


def test_inactive_and_deleted_articles_take_no_place(
    session_factory: sessionmaker[Any], shop: DemoCompany, cap_of_5: None
) -> None:
    company = shop.company_id
    _fill(session_factory, company, 3, active=False)
    _fill(session_factory, company, 5)
    _fill(session_factory, company, 1, active=False)  # inactif : toujours accepté
    _refused(session_factory, company)
    one = "(SELECT id FROM products WHERE is_active AND deleted_at IS NULL LIMIT 1)"
    _execute(session_factory, company, f"UPDATE products SET is_active = false WHERE id = {one}")
    _fill(session_factory, company, 1)
    _execute(session_factory, company, f"UPDATE products SET deleted_at = now() WHERE id = {one}")
    _fill(session_factory, company, 1)
    _refused(session_factory, company)


@pytest.mark.parametrize(
    ("leave", "come_back"),
    [
        ("is_active = false", "is_active = true"),
        ("deleted_at = now()", "deleted_at = NULL"),
    ],
)
def test_coming_back_needs_a_place(
    session_factory: sessionmaker[Any],
    shop: DemoCompany,
    cap_of_5: None,
    leave: str,
    come_back: str,
) -> None:
    company = shop.company_id
    _fill(session_factory, company, 5)
    _execute(
        session_factory,
        company,
        f"UPDATE products SET {leave} WHERE id = (SELECT id FROM products LIMIT 1)",
    )
    _fill(session_factory, company, 1)
    with pytest.raises(DBAPIError) as caught:
        _execute(
            session_factory,
            company,
            f"UPDATE products SET {come_back} WHERE NOT is_active OR deleted_at IS NOT NULL",
        )
    assert sqlstate(caught.value) == LIMIT


def test_a_shop_above_the_limit_keeps_and_edits_everything(
    session_factory: sessionmaker[Any],
    platform_session_factory: sessionmaker[Any],
    shop: DemoCompany,
    cap_of_5: None,
) -> None:
    """Business puis Pro : rien n'est retiré, seule une nouvelle place est refusée."""
    company = shop.company_id
    set_subscription(platform_session_factory, company, plan="business")
    _fill(session_factory, company, 8)
    assert _usage(session_factory, company) == (None, 8)
    set_subscription(platform_session_factory, company, plan="starter")
    assert _usage(session_factory, company) == (5, 8)
    changed = "UPDATE products SET name = name || ' bis', is_active = true, deleted_at = NULL"
    assert _execute(session_factory, company, changed) == 8
    _refused(session_factory, company)


def test_an_exception_raises_the_limit_and_never_binds_business(
    session_factory: sessionmaker[Any],
    platform_session_factory: sessionmaker[Any],
    shop: DemoCompany,
    cap_of_5: None,
) -> None:
    company = shop.company_id
    set_subscription(platform_session_factory, company, max_products_override=7)
    _fill(session_factory, company, 7)
    _refused(session_factory, company)
    assert _usage(session_factory, company) == (7, 7)
    set_subscription(platform_session_factory, company, plan="business")
    _fill(session_factory, company, 1)
    assert _usage(session_factory, company) == (None, 8)


def test_the_limit_counts_one_shop_only(
    session_factory: sessionmaker[Any], shop: DemoCompany, cap_of_5: None
) -> None:
    other = _create_demo_company(f"limite-voisine-{uuid4().hex[:8]}")
    _fill(session_factory, other.company_id, 5)
    assert _usage(session_factory, shop.company_id) == (5, 0)
    _fill(session_factory, shop.company_id, 5)
    _refused(session_factory, shop.company_id)


def test_two_creations_racing_for_the_last_place_let_only_one_through(
    concurrent_session_factory: sessionmaker[Any], shop: DemoCompany, cap_of_5: None
) -> None:
    company = shop.company_id
    _fill(concurrent_session_factory, company, 4)
    first = concurrent_session_factory()
    first.execute(text("SELECT set_config('app.company_id', :id, true)"), {"id": str(company)})
    _insert(first, company)
    outcome: dict[str, BaseException | None] = {}

    def second() -> None:
        try:
            _fill(concurrent_session_factory, company, 1)
            outcome["error"] = None
        except BaseException as exc:  # noqa: BLE001 - rapporté au fil principal
            outcome["error"] = exc

    racer = threading.Thread(target=second)
    racer.start()
    racer.join(timeout=1)
    waited = racer.is_alive()
    first.commit()
    first.close()
    racer.join(timeout=10)
    assert waited, "la seconde création aurait dû attendre le verrou"
    error = outcome["error"]
    assert error is not None and sqlstate(error) == LIMIT
    assert _usage(concurrent_session_factory, company) == (5, 5)


def test_the_guard_belongs_to_the_billing_role(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT pg_get_userbyid(proowner) AS owner, prosecdef, "
                "has_function_privilege('coges_app', oid, 'EXECUTE') AS callable "
                "FROM pg_proc WHERE proname = 'products_plan_limit'"
            )
        ).one()
    assert (row.owner, row.prosecdef, row.callable) == ("coges_billing", True, False)


# -------------------------------------------------------------------- l'API


def test_creating_one_too_many_says_what_to_do(
    api_client: TestClient, session_factory: sessionmaker[Any], shop: DemoCompany, cap_of_5: None
) -> None:
    token = login_token(api_client, shop)
    _fill(session_factory, shop.company_id, 4)
    last = _create(api_client, token)
    assert last.status_code == 201, last.text
    for refused in (
        _create(api_client, token),
        # Un code lu au scanner prend le même chemin.
        _create(api_client, token, barcode=f"6{uuid4().int % 10**12:012d}"),
        api_client.post(
            "/api/v1/inventory/products",
            headers=auth_headers(token),
            json={
                "name": "Riz",
                "unit": "sac",
                "unit_price": "15500",
                "cost_price": "14000",
                "opening_qty": "12",
            },
        ),
    ):
        assert refused.status_code == 409, refused.text
        error = refused.json()["error"]
        assert error["code"] == CODE
        assert error["message"] == (
            "Votre offre Pro permet 5 articles actifs. Désactivez-en, ou passez à Business."
        )
        assert error["details"] == {"max_products": 5, "active_products": 5}
    assert _usage(session_factory, shop.company_id) == (5, 5)


def test_deactivate_then_create_then_reactivation_is_refused(
    api_client: TestClient, session_factory: sessionmaker[Any], shop: DemoCompany, cap_of_5: None
) -> None:
    token = login_token(api_client, shop)
    _fill(session_factory, shop.company_id, 4)
    product = _create(api_client, token).json()
    url = f"/api/v1/products/{product['id']}"
    off = api_client.patch(url, headers=auth_headers(token), json={"is_active": False})
    assert off.status_code == 200, off.text
    assert _create(api_client, token).status_code == 201
    back = api_client.patch(url, headers=auth_headers(token), json={"is_active": True})
    assert back.status_code == 409
    assert back.json()["error"]["code"] == CODE


def test_my_subscription_gives_the_count_and_the_limit(
    api_client: TestClient, session_factory: sessionmaker[Any], shop: DemoCompany, cap_of_5: None
) -> None:
    _fill(session_factory, shop.company_id, 3)
    _fill(session_factory, shop.company_id, 2, active=False)
    body = api_client.get(
        "/api/v1/subscription", headers=auth_headers(login_token(api_client, shop))
    ).json()
    assert (body["active_products"], body["max_products"]) == (3, 5)


# ------------------------------------------------------------------ l'import


def _import(client: TestClient, token: str, rows: list[str], *, dry_run: bool) -> Any:
    content = "\n".join(["sku;nom;prix_vente;stock_initial;cout_unitaire", *rows])
    return client.post(
        "/api/v1/imports/products",
        params={"dry_run": "true"} if dry_run else None,
        headers=write_headers(token),
        files={"file": ("articles.csv", content.encode(), "text/csv")},
    )


def _rows(count: int) -> list[str]:
    prefix = uuid4().hex[:6]
    return [f"{prefix}-{n};Article {n};1000;2;600" for n in range(count)]


@pytest.fixture
def importer(platform_session_factory: sessionmaker[Any], shop: DemoCompany) -> DemoCompany:
    set_subscription(platform_session_factory, shop.company_id, extra_features='["imports"]')
    return shop


@pytest.mark.parametrize(
    ("already", "sent", "passing", "message"),
    [
        (2, 6, 3, "3 articles passeront sur 6 : votre offre en permet 5, vous en avez 2."),
        (4, 3, 1, "1 article passera sur 3 : votre offre en permet 5, vous en avez 4."),
        (5, 2, 0, "Aucun article ne passera sur 2 : votre offre en permet 5, vous en avez 5."),
    ],
)
def test_an_import_above_the_limit_writes_nothing_and_counts(
    api_client: TestClient,
    session_factory: sessionmaker[Any],
    importer: DemoCompany,
    cap_of_5: None,
    already: int,
    sent: int,
    passing: int,
    message: str,
) -> None:
    token = login_token(api_client, importer)
    _fill(session_factory, importer.company_id, already)
    rows = _rows(sent)
    preview = _import(api_client, token, rows, dry_run=True)
    assert preview.status_code == 200, preview.text
    report = preview.json()
    assert (report["rows"], report["created"]) == (sent, passing)
    [error] = report["errors"]
    assert (error["code"], error["message"]) == (CODE, message)
    # La première ligne refusée, en-tête compris.
    assert error["row"] == passing + 2

    real = _import(api_client, token, rows, dry_run=False)
    assert real.status_code == 422, real.text
    details = real.json()["error"]["details"]
    assert [item["message"] for item in details["errors"]] == [message]
    assert details["created"] == 0
    assert _usage(session_factory, importer.company_id) == (5, already)


def test_the_other_errors_of_the_file_stay_listed(
    api_client: TestClient, importer: DemoCompany, cap_of_5: None
) -> None:
    rows = _rows(8)
    rows[7] = "faute;Article faux;abc;2;600"
    report = _import(api_client, login_token(api_client, importer), rows, dry_run=True).json()
    assert [(error["row"], error["code"] == CODE) for error in report["errors"]] == [
        (7, True),
        (9, False),
    ]


def test_an_import_that_fills_the_last_places_passes(
    api_client: TestClient,
    session_factory: sessionmaker[Any],
    importer: DemoCompany,
    cap_of_5: None,
) -> None:
    _fill(session_factory, importer.company_id, 2)
    response = _import(api_client, login_token(api_client, importer), _rows(3), dry_run=False)
    assert response.status_code == 201, response.text
    assert _usage(session_factory, importer.company_id) == (5, 5)


# --------------------------------------------------------- l'administration


def _rights(client: TestClient, role: str, company_id: UUID, **body: Any) -> Any:
    return client.put(
        f"/api/v1/platform/companies/{company_id}/subscription/acquired-rights",
        headers=auth_headers(platform_login(client, create_platform_account(role))),
        json={"extra_features": [], "reason": "Gros catalogue", **body},
    )


def _last_diff(platform_session_factory: sessionmaker[Any], company_id: UUID) -> Any:
    with platform_session_factory.begin() as session:
        return session.execute(
            text(
                "SELECT diff FROM platform_audit_logs WHERE target_company_id = :id "
                "ORDER BY id DESC LIMIT 1"
            ),
            {"id": company_id},
        ).scalar_one()


def test_an_administrator_grants_an_exception_with_a_reason(
    api_client: TestClient,
    platform_session_factory: sessionmaker[Any],
    shop: DemoCompany,
    cap_of_5: None,
) -> None:
    company = shop.company_id
    response = _rights(api_client, "administrator", company, max_products_override=800)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["max_products_override"], body["max_products"]) == (800, 800)
    assert body["plan"]["max_products"] == 5
    diff = _last_diff(platform_session_factory, company)
    assert diff["before"]["max_products_override"] is None
    assert diff["after"]["max_products_override"] == 800
    assert diff["reason"] == "Gros catalogue"

    # Un écran d'avant, qui n'envoie pas le champ, ne retire pas l'exception.
    kept = _rights(api_client, "administrator", company, extra_features=["imports"])
    assert kept.json()["max_products_override"] == 800
    removed = _rights(api_client, "administrator", company, max_products_override=None)
    assert (removed.json()["max_products_override"], removed.json()["max_products"]) == (None, 5)


@pytest.mark.parametrize("value", [0, -1, 100_001])
def test_an_impossible_exception_is_422(
    api_client: TestClient, shop: DemoCompany, value: int
) -> None:
    response = _rights(api_client, "administrator", shop.company_id, max_products_override=value)
    assert response.status_code == 422


def test_support_cannot_grant_an_exception(api_client: TestClient, shop: DemoCompany) -> None:
    response = _rights(api_client, "support", shop.company_id, max_products_override=800)
    assert response.status_code == 403


def test_going_down_to_pro_above_the_limit_is_accepted(
    api_client: TestClient,
    session_factory: sessionmaker[Any],
    platform_session_factory: sessionmaker[Any],
    shop: DemoCompany,
    cap_of_5: None,
) -> None:
    set_subscription(platform_session_factory, shop.company_id, plan="business")
    _fill(session_factory, shop.company_id, 8)
    response = api_client.patch(
        f"/api/v1/platform/companies/{shop.company_id}/subscription",
        headers=auth_headers(platform_login(api_client, create_platform_account("administrator"))),
        json={"plan_code": "starter", "reason": "Retour à Pro"},
    )
    assert response.status_code == 200, response.text
    assert _usage(session_factory, shop.company_id) == (5, 8)


def test_a_seller_allowed_to_create_meets_the_same_limit(
    api_client: TestClient, session_factory: sessionmaker[Any], shop: DemoCompany, cap_of_5: None
) -> None:
    manager = login_token(api_client, shop)
    email = f"gerant-{uuid4().hex[:6]}@test.example"
    other = create_user_with_role(api_client, manager, shop, role="gerant", email=email)
    _fill(session_factory, shop.company_id, 5)
    assert _create(api_client, other).json()["error"]["code"] == CODE


# ------------------------------------------------------- licence sur site


def test_the_licence_follows_its_plan_and_takes_an_exception(
    session_factory: sessionmaker[Any],
    platform_session_factory: sessionmaker[Any],
    shop: DemoCompany,
    cap_of_5: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    base = ["activate-license", "--slug", shop.slug, "--plan", "starter"]
    assert cli.main(base) == 0
    assert "Articles         : 5 actifs au plus" in capsys.readouterr().out
    _fill(session_factory, shop.company_id, 5)
    _refused(session_factory, shop.company_id)

    assert cli.main([*base, "--max-products", "6"]) == 0
    assert "Articles         : 6 actifs au plus" in capsys.readouterr().out
    diff = _last_diff(platform_session_factory, shop.company_id)
    assert (diff["before"]["max_products_override"], diff["after"]["max_products_override"]) == (
        None,
        6,
    )
    _fill(session_factory, shop.company_id, 1)
    _refused(session_factory, shop.company_id)

    # Relancée à l'identique, ou sans l'option : rien ne change.
    for argv in ([*base, "--max-products", "6"], base):
        assert cli.main(argv) == 0
        assert "rien à faire" in capsys.readouterr().out
    row = subscription_row(platform_session_factory, shop.company_id)
    assert row.max_products_override == 6
    assert cli.main(["license-status", "--slug", shop.slug]) == 0
    assert "Articles         : 6 actifs au plus" in capsys.readouterr().out
    assert cli.main(["activate-license", "--slug", shop.slug, "--plan", "business"]) == 0
    assert "Articles         : sans limite" in capsys.readouterr().out


@pytest.mark.parametrize("value", ["0", "100001"])
def test_an_impossible_licence_exception_is_refused(
    shop: DemoCompany, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    argv = ["activate-license", "--slug", shop.slug, "--plan", "starter", "--max-products", value]
    assert cli.main(argv) == cli.EXIT_PLAN_REFUSED
    assert "entre 1 et 100000" in capsys.readouterr().err


# ------------------------------------------------------------ la migration


def test_the_revision_goes_down_and_up(
    owner_engine: Engine,
    session_factory: sessionmaker[Any],
    migrated_database: str,
    shop: DemoCompany,
) -> None:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    _fill(session_factory, shop.company_id, 2)
    columns = text(
        "SELECT count(*) FROM information_schema.columns "
        "WHERE column_name IN ('max_products', 'max_products_override') "
        "AND table_schema = 'public'"
    )
    command.downgrade(config, "0066")
    try:
        with owner_engine.connect() as connection:
            assert connection.execute(columns).scalar_one() == 0
        with tenant_transaction(
            TenantContext.bootstrap(shop.company_id), session_factory=session_factory
        ) as session:
            row = session.execute(text("SELECT * FROM current_plan()")).one()
            assert (row.plan_code, row.max_users) == ("starter", 3)
            assert not hasattr(row, "max_products")
    finally:
        command.upgrade(config, "head")
    with owner_engine.connect() as connection:
        assert connection.execute(columns).scalar_one() == 2
    assert _usage(session_factory, shop.company_id) == (500, 2)


def test_the_limit_of_500_spares_a_shop_already_above(
    owner_engine: Engine,
    session_factory: sessionmaker[Any],
    migrated_database: str,
    shop: DemoCompany,
) -> None:
    """La révision 0070 posée sur une boutique de 501 articles : rien n'est retiré, tout se
    modifie, seule une nouvelle place est refusée. Redescendre rend la limite à NULL."""
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    command.downgrade(config, "0069")
    try:
        _fill(session_factory, shop.company_id, 501)
        assert _usage(session_factory, shop.company_id) == (None, 501)
    finally:
        command.upgrade(config, "head")
    assert _usage(session_factory, shop.company_id) == (500, 501)
    assert (
        _execute(session_factory, shop.company_id, "UPDATE products SET name = name || ' bis'")
        == 501
    )
    _refused(session_factory, shop.company_id)
