"""Accueil réglable par rôle (prompt 48, bloc T, ADR 0146).

Trois droits fins, `dashboard:cash`, `dashboard:receivables`, `dashboard:trend`, décident de
ce que `GET /dashboard` **envoie** : un chiffre refusé part à `null`, jamais à 0, et jamais
seulement caché par l'écran. Ils n'ouvrent aucun autre écran.

- `cash_on_hand` : `analytics:read` **ou** `dashboard:cash` ;
- `receivables_open`, `receivables_customer_count`, `watch_debt` : `debts:read` **ou**
  `dashboard:receivables` ;
- `revenue_trend` : `dashboard:trend` seulement.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.modules.dashboard import service as dashboard_service
from tests.conftest import (
    TEST_PASSWORD,
    DemoCompany,
    _create_demo_company,
    accept_legal,
    auth_headers,
    create_user_with_role,
    lift_user_cap,
    login_token,
    read_scalar_in_tenant,
    write_headers,
)

pytestmark = pytest.mark.integration

DASHBOARD = "/api/v1/dashboard"
CASH = ("cash_on_hand",)
RECEIVABLES = ("receivables_open", "receivables_customer_count")
TREND = ("revenue_trend",)
#: Droits qui ouvrent un chiffre de l'accueil, anciens et nouveaux.
OPENERS = (
    "dashboard:cash",
    "dashboard:receivables",
    "dashboard:trend",
    "analytics:read",
    "debts:read",
)


def _get(client: TestClient, token: str, company: DemoCompany) -> dict[str, Any]:
    dashboard_service.invalidate(company.company_id)
    response = client.get(DASHBOARD, headers=auth_headers(token))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _account(client: TestClient, manager: str, company: DemoCompany, permissions: list[str]) -> str:
    role = client.post(
        "/api/v1/roles",
        headers=auth_headers(manager),
        json={"name": f"Rôle {uuid4().hex[:6]}", "permissions": permissions},
    )
    assert role.status_code == 201, role.text
    email = f"acc-{uuid4().hex[:8]}@test.sn"
    created = client.post(
        "/api/v1/users",
        headers=auth_headers(manager),
        json={
            "email": email,
            "full_name": "Compte sur mesure",
            "password": TEST_PASSWORD,
            "role_ids": [role.json()["id"]],
        },
    )
    assert created.status_code == 201, created.text
    login = client.post(
        "/api/v1/auth/login",
        json={"company_slug": company.slug, "email": email, "password": TEST_PASSWORD},
    )
    assert login.status_code == 200, login.text
    return accept_legal(client, str(login.json()["access_token"]))


def _debt(client: TestClient, manager: str) -> None:
    """Une vente à crédit : un client doit 5 000 F, la caisse a reçu 0."""
    customer = client.post(
        "/api/v1/customers", headers=auth_headers(manager), json={"name": "Awa Diop"}
    )
    assert customer.status_code == 201, customer.text
    product = client.post(
        "/api/v1/products",
        headers=auth_headers(manager),
        json={"name": f"Riz {uuid4().hex[:6]}", "unit_price": "5000", "default_tax_rate": "0"},
    )
    assert product.status_code == 201, product.text
    stocked = client.post(
        "/api/v1/inventory/movements",
        headers=auth_headers(manager),
        json={
            "product_id": product.json()["id"],
            "type": "initial",
            "qty_delta": "10",
            "unit_cost": "3000",
        },
    )
    assert stocked.status_code == 201, stocked.text
    sale = client.post(
        "/api/v1/sales", headers=auth_headers(manager), json={"customer_id": customer.json()["id"]}
    )
    assert sale.status_code == 201, sale.text
    line = client.post(
        f"/api/v1/sales/{sale.json()['id']}/items",
        headers=auth_headers(manager),
        json={"product_id": product.json()["id"], "qty": "1"},
    )
    assert line.status_code == 201, line.text
    confirmed = client.post(
        f"/api/v1/sales/{sale.json()['id']}/confirm",
        headers=write_headers(manager),
        json={"paid_amount": "0", "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text


_SHOP: list[DemoCompany] = []


@pytest.fixture
def shop(api_client: TestClient, owner_engine: Engine) -> tuple[DemoCompany, str]:
    """Une boutique à elle, avec une dette ouverte : la carte « À surveiller » la nomme.

    Créée une fois pour le module (`api_client` est par test, d'où la liste)."""
    if not _SHOP:
        company = _create_demo_company(f"accueil-{uuid4().hex[:8]}")
        lift_user_cap(owner_engine, company.company_id)
        _debt(api_client, login_token(api_client, company))
        _SHOP.append(company)
    return _SHOP[0], login_token(api_client, _SHOP[0])


def _subsets() -> list[tuple[str, ...]]:
    return [combo for size in range(len(OPENERS) + 1) for combo in combinations(OPENERS, size)]


@pytest.mark.parametrize("extra", _subsets(), ids=lambda combo: "+".join(combo) or "rien")
def test_each_field_is_sent_or_null_by_the_rights(
    api_client: TestClient, shop: tuple[DemoCompany, str], extra: tuple[str, ...]
) -> None:
    company, manager = shop
    token = _account(api_client, manager, company, ["dashboard:read", *extra])
    body = _get(api_client, token, company)
    rights = set(extra)

    sees_cash = bool(rights & {"analytics:read", "dashboard:cash"})
    sees_debts = bool(rights & {"debts:read", "dashboard:receivables"})
    sees_trend = "dashboard:trend" in rights

    for field in CASH:
        assert (body[field] is not None) is sees_cash, (field, extra)
    for field in RECEIVABLES:
        assert (body[field] is not None) is sees_debts, (field, extra)
    assert (body["watch_debt"] is not None) is sees_debts, extra
    assert (body["revenue_trend"] is not None) is sees_trend, extra
    if sees_cash:
        assert body["cash_on_hand"] == "0.00", "la caisse vide vaut 0, permis"
    if sees_debts:
        assert body["receivables_open"] == "5000.00"
        assert body["watch_debt"]["customer_name"] == "Awa Diop"
    if sees_trend:
        assert len(body["revenue_trend"]) == 30
    # La marge ne bouge pas : `analytics:read` seul l'ouvre.
    assert (body["estimated_margin_month"] is not None) is ("analytics:read" in rights)


def test_the_dashboard_rights_open_no_other_screen(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    company, manager = shop
    token = _account(
        api_client,
        manager,
        company,
        ["dashboard:read", "dashboard:cash", "dashboard:receivables", "dashboard:trend"],
    )
    for path in (
        "/api/v1/analytics/cash",
        "/api/v1/analytics/money",
        "/api/v1/debts",
        "/api/v1/analytics/customers",
    ):
        response = api_client.get(path, headers=auth_headers(token))
        assert response.status_code == 403, (path, response.text)


def test_the_manager_sees_everything(api_client: TestClient, shop: tuple[DemoCompany, str]) -> None:
    company, manager = shop
    body = _get(api_client, manager, company)
    for field in (*CASH, *RECEIVABLES, *TREND, "watch_debt"):
        assert body[field] is not None, field


def test_default_roles_keep_what_they_saw(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    """Le vendeur garde le graphique, sans caisse ni dettes ; le comptable garde tout."""
    company, manager = shop
    seller = create_user_with_role(
        api_client, manager, company, role="vendeur", email=f"v-{uuid4().hex[:8]}@test.sn"
    )
    accountant = create_user_with_role(
        api_client, manager, company, role="comptable", email=f"c-{uuid4().hex[:8]}@test.sn"
    )
    seen = _get(api_client, seller, company)
    assert seen["revenue_trend"] is not None
    for field in (*CASH, *RECEIVABLES, "watch_debt"):
        assert seen[field] is None, field
    seen = _get(api_client, accountant, company)
    for field in (*CASH, *RECEIVABLES, *TREND, "watch_debt"):
        assert seen[field] is not None, field


def _abilities(client: TestClient, manager: str, role: str) -> tuple[str, list[str]]:
    grid = client.get("/api/v1/roles/abilities", headers=auth_headers(manager))
    assert grid.status_code == 200, grid.text
    row = next(item for item in grid.json()["roles"] if item["name"] == role)
    return str(row["role_id"]), list(row["abilities"])


def _set(client: TestClient, manager: str, role_id: str, abilities: list[str]) -> None:
    saved = client.put(
        f"/api/v1/roles/{role_id}/abilities",
        headers=auth_headers(manager),
        json={"abilities": abilities},
    )
    assert saved.status_code == 200, saved.text


@pytest.mark.parametrize(
    ("line", "fields"),
    [("home_cash", CASH), ("home_receivables", RECEIVABLES), ("home_trend", TREND)],
)
def test_a_manager_change_applies_at_the_next_load_without_reconnecting(
    api_client: TestClient, line: str, fields: tuple[str, ...]
) -> None:
    company = _create_demo_company(f"accueil-grille-{uuid4().hex[:8]}")
    manager = login_token(api_client, company)
    seller = create_user_with_role(
        api_client, manager, company, role="vendeur", email=f"v-{uuid4().hex[:8]}@test.sn"
    )
    role_id, abilities = _abilities(api_client, manager, "vendeur")
    without = [key for key in abilities if key != line]

    _set(api_client, manager, role_id, [*without, line])
    seen = _get(api_client, seller, company)
    assert all(seen[field] is not None for field in fields), seen

    _set(api_client, manager, role_id, without)
    seen = _get(api_client, seller, company)
    assert all(seen[field] is None for field in fields), seen


def test_the_grid_groups_the_home_lines(api_client: TestClient) -> None:
    company = _create_demo_company(f"accueil-groupe-{uuid4().hex[:8]}")
    manager = login_token(api_client, company)
    grid = api_client.get("/api/v1/roles/abilities", headers=auth_headers(manager)).json()
    home = [line for line in grid["abilities"] if line["group"] == "home"]
    assert [(line["key"], line["label"]) for line in home] == [
        ("home_cash", "Voir la caisse du jour"),
        ("home_receivables", "Voir le total des dettes clients"),
        ("home_trend", "Voir le graphique des ventes de la semaine"),
    ]
    assert all(not line["locked"] for line in home)
    rows = {row["name"]: row for row in grid["roles"]}
    assert set(rows["vendeur"]["abilities"]) & {"home_cash", "home_receivables"} == set()
    assert "home_trend" in rows["vendeur"]["abilities"]
    assert {"home_cash", "home_receivables", "home_trend"} <= set(rows["comptable"]["abilities"])


def test_a_broader_line_keeps_its_home_figure(api_client: TestClient) -> None:
    """« Voir l'argent » cochée : décocher la caisse de l'accueil la laisse cochée."""
    company = _create_demo_company(f"accueil-large-{uuid4().hex[:8]}")
    manager = login_token(api_client, company)
    role_id, abilities = _abilities(api_client, manager, "comptable")
    assert "see_money" in abilities
    _set(api_client, manager, role_id, [key for key in abilities if key != "home_cash"])
    _, after = _abilities(api_client, manager, "comptable")
    assert "home_cash" in after


def test_the_receivables_never_cross_a_tenant(
    api_client: TestClient, shop: tuple[DemoCompany, str]
) -> None:
    """Une boutique neuve, droit « dettes » ouvert : 0 et personne, pas la dette de l'autre."""
    company = _create_demo_company(f"accueil-vide-{uuid4().hex[:8]}")
    manager = login_token(api_client, company)
    token = _account(api_client, manager, company, ["dashboard:read", "dashboard:receivables"])
    body = _get(api_client, token, company)
    assert body["receivables_open"] == "0.00"
    assert body["receivables_customer_count"] == 0
    assert body["watch_debt"] is None


def test_revision_0056_keeps_what_each_role_saw(
    api_client: TestClient,
    session_factory: sessionmaker[Any],
    migrated_database: str,
) -> None:
    """Les rôles d'avant la révision reçoivent ce que leur accueil montrait déjà, avec une
    ligne d'audit critique par rôle touché ; rien d'autre. Réversible."""
    from alembic import command

    from tests.integration.test_review_32_rights import _alembic
    from tests.integration.test_review_32_rights import _codes as codes

    company = _create_demo_company(f"rev56-{uuid4().hex[:8]}")
    manager = login_token(api_client, company)
    custom: dict[str, str] = {}
    for name, permissions in {
        "money": ["dashboard:read", "analytics:read"],
        "debts": ["dashboard:read", "debts:read"],
        "bare": ["dashboard:read"],
        "nohome": ["analytics:read", "debts:read"],
    }.items():
        created = api_client.post(
            "/api/v1/roles",
            headers=auth_headers(manager),
            json={"name": f"{name}-{uuid4().hex[:6]}", "permissions": permissions},
        )
        assert created.status_code == 201, created.text
        custom[name] = str(created.json()["id"])
    roles = {
        role["name"]: str(role["id"])
        for role in api_client.get("/api/v1/roles", headers=auth_headers(manager)).json()["items"]
    }
    roles.update(custom)
    new = {"dashboard:cash", "dashboard:receivables", "dashboard:trend"}

    config = _alembic(migrated_database)
    command.downgrade(config, "0055")
    try:
        for role in roles.values():
            assert not codes(session_factory, company, role) & new
    finally:
        command.upgrade(config, "head")

    expected = {
        "gerant": new,
        "vendeur": {"dashboard:trend"},
        "comptable": new,
        "money": {"dashboard:trend", "dashboard:cash"},
        "debts": {"dashboard:trend", "dashboard:receivables"},
        "bare": {"dashboard:trend"},
        "nohome": {"dashboard:cash", "dashboard:receivables"},
    }
    for name, wanted in expected.items():
        assert codes(session_factory, company, roles[name]) & new == wanted, name
        lines = read_scalar_in_tenant(
            session_factory,
            company.company_id,
            "SELECT count(*) FROM audit_logs WHERE entity_table = 'roles' "
            "AND diff->>'source' = '0056' AND actor_user_id IS NULL AND entity_id = :role",
            {"role": roles[name]},
        )
        assert lines == 1, name
