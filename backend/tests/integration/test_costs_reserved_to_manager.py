"""Le prix d'achat et le gain par article : gérant seulement (prompt 46, bloc G ; ADR 0137).

Avant ce lot, le vendeur recevait le coût **par l'API** : `ProductRead.cost_price`,
`StockLine.avg_cost`, `MovementRead.unit_cost`, `SaleItemRead.unit_cost`… L'écran
calculait le gain dans le navigateur ; le cacher n'aurait rien protégé.

Un même jeu de données est lu par cinq personnes : le gérant, le comptable par défaut,
le vendeur par défaut, un rôle sur mesure qui a « Voir l'argent », et l'accès support
(lecture seule). Seul le gérant porte `costs:read` ; chez les autres, chaque champ de
coût par article est absent ou `null`. La valeur **totale** du stock reste à qui voit
déjà les bénéfices (`analytics:read`), jamais au vendeur ni au support : comparée avant
et après une vente, elle donnerait le coût de l'article vendu.

Le registre `COST_READS` liste chaque lecture de l'inventaire de l'ADR 0137 ;
`tests/architecture/test_cost_fields_registry.py` échoue si un champ de coût apparaît
dans une réponse sans y être classé.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.orm import sessionmaker

from tests.conftest import (
    TEST_PASSWORD,
    DemoCompany,
    _create_demo_company,
    accept_legal,
    auth_headers,
    create_user_with_role,
    login_token,
    read_scalar_in_tenant,
    write_headers,
)

pytestmark = pytest.mark.integration

#: Clés d'un `diff` d'audit qui portent un coût par article.
COST_KEYS = frozenset(
    {"cost_price", "unit_cost", "avg_cost", "avg_ecart", "last_purchase_cost", "stock_value"}
)

#: Droits de « Voir les articles… » et « Voir l'argent, les bénéfices et les conseils ».
SEE = [
    "products:read",
    "categories:read",
    "prices:read",
    "inventory:read",
    "suppliers:read",
    "customers:read",
    "sales:read",
    "sale_returns:read",
    "quotes:read",
    "deliveries:read",
]
SEE_MONEY = [
    "analytics:read",
    "expenses:read",
    "payments:read",
    "debts:read",
    "insights:read",
    "insights:update",
]


# ------------------------------------------------------------------- le jeu de données


@dataclass
class World:
    company: DemoCompany
    manager: str
    rice: str
    oil: str
    rice_code: str
    sale_id: str
    return_id: str


def _post(client: TestClient, token: str, path: str, body: Any) -> dict[str, Any]:
    response = client.post(path, headers=write_headers(token), json=body)
    assert response.status_code in (200, 201), f"{path} : {response.text}"
    return dict(response.json())


def _build(client: TestClient) -> World:
    """Riz : 10 à 637 F, vendu 1 000 F. Huile : 4 à 251 F, puis 6 livrés à 251 F.

    Deux riz vendus, un revenu : 9 riz (5 733 F) et 10 huiles (2 510 F), 8 243 F en tout.
    """
    company = _create_demo_company(f"couts-{uuid4().hex[:8]}")
    manager = login_token(client, company)
    rice = _post(
        client,
        manager,
        "/api/v1/inventory/products",
        {
            "name": "Riz parfumé",
            "unit_price": "1000",
            "cost_price": "637",
            "default_tax_rate": "0",
            "opening_qty": "10",
        },
    )["product"]
    oil = _post(
        client,
        manager,
        "/api/v1/inventory/products",
        {
            "name": "Huile",
            "unit_price": "500",
            "cost_price": "251",
            "default_tax_rate": "0",
            "opening_qty": "4",
        },
    )["product"]
    supplier = client.post(
        "/api/v1/suppliers", headers=auth_headers(manager), json={"name": "Grossiste"}
    )
    assert supplier.status_code == 201, supplier.text
    _post(
        client,
        manager,
        "/api/v1/inventory/deliveries",
        {
            "supplier_id": supplier.json()["id"],
            "lines": [{"product_id": oil["id"], "qty": "6", "unit_cost": "251"}],
            "payment_mode": "now",
        },
    )
    sale_id = _post(client, manager, "/api/v1/sales", {})["id"]
    _post(client, manager, f"/api/v1/sales/{sale_id}/items", {"product_id": rice["id"], "qty": "2"})
    _post(
        client,
        manager,
        f"/api/v1/sales/{sale_id}/confirm",
        {"paid_amount": "2000", "method": "cash"},
    )
    item_id = client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(manager)).json()["items"][
        0
    ]["id"]
    returned = _post(
        client,
        manager,
        f"/api/v1/sales/{sale_id}/returns",
        {"lines": [{"sale_item_id": item_id, "qty": "1"}], "reason": "Abîmé"},
    )
    return World(
        company=company,
        manager=manager,
        rice=str(rice["id"]),
        oil=str(oil["id"]),
        rice_code=str(rice["barcode"]),
        sale_id=str(sale_id),
        return_id=str(returned["id"]),
    )


def _account_with(client: TestClient, world: World, permissions: list[str]) -> str:
    role = client.post(
        "/api/v1/roles",
        headers=auth_headers(world.manager),
        json={"name": f"Rôle {uuid4().hex[:6]}", "permissions": permissions},
    )
    assert role.status_code == 201, role.text
    email = f"r-{uuid4().hex[:8]}@test.sn"
    created = client.post(
        "/api/v1/users",
        headers=auth_headers(world.manager),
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
        json={"company_slug": world.company.slug, "email": email, "password": TEST_PASSWORD},
    )
    assert login.status_code == 200, login.text
    return accept_legal(client, str(login.json()["access_token"]))


def _support(world: World, platform_session_factory: sessionmaker[Any]) -> str:
    from tests.integration.platform_harness import create_platform_account
    from tests.integration.support_harness import open_support_session

    account = create_platform_account("support")
    _, token = open_support_session(platform_session_factory, world.company.company_id, account.id)
    return token


# ---------------------------------------------------------------------- le registre


@dataclass(frozen=True)
class CostRead:
    """Une lecture de l'inventaire et les chemins de ses champs de coût."""

    name: str
    path: Callable[[World], str]
    #: Chemins pointés : `items[].cost_price`, `product.cost_price`…
    fields: tuple[str, ...]
    #: `article` : réservé au gérant ; `total` : aussi à qui a `analytics:read`.
    scope: str = "article"
    params: tuple[tuple[str, str], ...] = ()


#: Chaque lecture qui renvoie un coût ou une marge, par article ou en total (ADR 0137).
COST_READS: tuple[CostRead, ...] = (
    CostRead("products", lambda w: "/api/v1/products", ("items[].cost_price",)),
    CostRead("product", lambda w: f"/api/v1/products/{w.rice}", ("cost_price",)),
    CostRead(
        "product-prices", lambda w: f"/api/v1/products/{w.rice}/prices", ("items[].cost_price",)
    ),
    CostRead(
        "stock", lambda w: "/api/v1/inventory/stock", ("items[].avg_cost", "items[].stock_value")
    ),
    CostRead(
        "stock-summary", lambda w: "/api/v1/inventory/stock/summary", ("stock_value",), "total"
    ),
    CostRead("movements", lambda w: "/api/v1/inventory/movements", ("items[].unit_cost",)),
    CostRead(
        "by-barcode",
        lambda w: f"/api/v1/inventory/products/by-barcode/{w.rice_code}",
        ("avg_cost", "last_purchase_cost"),
    ),
    CostRead("sale", lambda w: f"/api/v1/sales/{w.sale_id}", ("items[].unit_cost",)),
    CostRead(
        "sale-return", lambda w: f"/api/v1/sale-returns/{w.return_id}", ("items[].unit_cost",)
    ),
)


def _values(body: Any, dotted: str) -> list[Any]:
    """Les valeurs au bout d'un chemin pointé ; une clé absente compte comme masquée."""
    nodes = [body]
    for part in dotted.split("."):
        many = part.endswith("[]")
        key = part.removesuffix("[]")
        following: list[Any] = []
        for node in nodes:
            if not isinstance(node, dict) or key not in node:
                following.append(None)
                continue
            value = node[key]
            if many:
                following.extend(value or [])
            else:
                following.append(value)
        nodes = following
    return nodes


@dataclass(frozen=True)
class Viewer:
    name: str
    #: Voit le coût par article.
    costs: bool
    #: Voit la valeur totale du stock.
    total: bool


VIEWERS = (
    Viewer("gerant", costs=True, total=True),
    Viewer("comptable", costs=False, total=True),
    Viewer("vendeur", costs=False, total=False),
    Viewer("voir-l-argent", costs=False, total=True),
    # Le support lit `analytics:read` (ADR 0092) : il voit la valeur totale, pas le détail.
    Viewer("support", costs=False, total=True),
)


@pytest.fixture
def client(platform_bound_to_test_database: None) -> Iterator[TestClient]:
    from app.main import app
    from tests.conftest import TEST_BASE_URL

    with TestClient(app, base_url=TEST_BASE_URL, raise_server_exceptions=False) as test_client:
        yield test_client


def _token(
    client: TestClient,
    world: World,
    viewer: Viewer,
    platform_session_factory: sessionmaker[Any],
) -> str:
    if viewer.name == "gerant":
        return world.manager
    if viewer.name in ("comptable", "vendeur"):
        return create_user_with_role(
            client,
            world.manager,
            world.company,
            role=viewer.name,
            email=f"{viewer.name}-{uuid4().hex[:8]}@test.sn",
        )
    if viewer.name == "voir-l-argent":
        return _account_with(client, world, [*SEE, *SEE_MONEY])
    return _support(world, platform_session_factory)


@pytest.mark.parametrize("viewer", VIEWERS, ids=lambda v: v.name)
def test_each_cost_read_is_shown_or_masked_by_the_server(
    client: TestClient, viewer: Viewer, platform_session_factory: sessionmaker[Any]
) -> None:
    world = _build(client)
    token = _token(client, world, viewer, platform_session_factory)
    leaks: list[str] = []
    for read in COST_READS:
        response = client.get(read.path(world), headers=auth_headers(token), params=read.params)
        assert response.status_code == 200, f"{read.name} : {response.text}"
        visible = viewer.costs or (read.scope == "total" and viewer.total)
        for field in read.fields:
            values = _values(response.json(), field)
            shown = [value for value in values if value is not None]
            if visible and not shown:
                leaks.append(f"{read.name}.{field} : masqué à tort")
            if not visible and shown:
                leaks.append(f"{read.name}.{field} : {shown[:3]}")
    assert leaks == [], f"{viewer.name} : " + " ; ".join(leaks)


@pytest.mark.parametrize("viewer", VIEWERS[1:], ids=lambda v: v.name)
def test_the_audit_log_diff_hides_costs(
    client: TestClient, viewer: Viewer, platform_session_factory: sessionmaker[Any]
) -> None:
    world = _build(client)
    manager = client.get(
        "/api/v1/audit-logs", headers=auth_headers(world.manager), params={"page_size": 100}
    ).json()
    assert any(_cost_keys(log) for log in manager["items"]), "le gérant voit les coûts du journal"
    token = _token(client, world, viewer, platform_session_factory)
    response = client.get(
        "/api/v1/audit-logs", headers=auth_headers(token), params={"page_size": 100}
    )
    if response.status_code == 403:  # le vendeur ne lit pas le journal
        return
    assert response.status_code == 200, response.text
    leaked = [log["entity_table"] for log in response.json()["items"] if _cost_keys(log)]
    assert leaked == [], f"{viewer.name} lit un coût dans le journal : {leaked}"


def _cost_keys(log: dict[str, Any]) -> set[str]:
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in COST_KEYS and value is not None:
                    found.add(key)
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(log.get("diff"))
    return found


def _pdf_text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    text = "\n".join(page.extract_text() for page in reader.pages)
    return text.replace(" ", " ").replace(" ", " ")


def test_the_stock_pdf_gives_the_accountant_the_total_only(
    client: TestClient, platform_session_factory: sessionmaker[Any]
) -> None:
    world = _build(client)
    manager = client.get("/api/v1/analytics/stock/pdf", headers=auth_headers(world.manager))
    assert manager.status_code == 200, manager.text
    full = _pdf_text(manager.content)
    assert "637 F" in full and "5 733 F" in full and "8 243 F" in full

    accountant = create_user_with_role(
        client, world.manager, world.company, role="comptable", email=f"c-{uuid4().hex[:8]}@t.sn"
    )
    response = client.get("/api/v1/analytics/stock/pdf", headers=auth_headers(accountant))
    assert response.status_code == 200, response.text
    text = _pdf_text(response.content)
    assert "8 243 F" in text, "la valeur totale reste au comptable"
    assert "Riz parfumé" in text and "9" in text, "les quantités par article restent"
    for detail in ("637 F", "251 F", "5 733 F", "2 510 F"):
        assert detail not in text, f"coût par article dans le PDF du comptable : {detail}"


def test_the_margin_ranking_is_reserved_to_the_manager(
    client: TestClient, platform_session_factory: sessionmaker[Any]
) -> None:
    world = _build(client)
    today = date.today()
    period = {"from": (today - timedelta(days=30)).isoformat(), "to": today.isoformat()}
    params = {"metric": "margin", **period}
    manager = client.get(
        "/api/v1/analytics/products", headers=auth_headers(world.manager), params=params
    ).json()
    assert manager["unavailable_reason"] != "costs_reserved", "le gérant voit son classement"

    accountant = create_user_with_role(
        client, world.manager, world.company, role="comptable", email=f"c-{uuid4().hex[:8]}@t.sn"
    )
    body = client.get(
        "/api/v1/analytics/products", headers=auth_headers(accountant), params=params
    ).json()
    assert body["items"] == []
    assert body["unavailable_reason"] == "costs_reserved"
    # Les autres métriques restent ouvertes.
    revenue = client.get(
        "/api/v1/analytics/products",
        headers=auth_headers(accountant),
        params={"metric": "revenue", **period},
    ).json()
    assert revenue["unavailable_reason"] is None


def test_the_products_export_leaves_the_purchase_price_empty(
    client: TestClient, platform_session_factory: sessionmaker[Any]
) -> None:
    world = _build(client)

    def rows(token: str) -> list[dict[str, str]]:
        response = client.get(
            "/api/v1/exports/referentials/products",
            headers=auth_headers(token),
            params={"format": "csv"},
        )
        assert response.status_code == 200, response.text
        return list(
            csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";")
        )

    manager = {row["Nom"]: row for row in rows(world.manager)}
    assert manager["Riz parfumé"]["Prix d'achat"].startswith("637")

    accountant = create_user_with_role(
        client, world.manager, world.company, role="comptable", email=f"c-{uuid4().hex[:8]}@t.sn"
    )
    hidden = {row["Nom"]: row for row in rows(accountant)}
    assert hidden["Riz parfumé"]["Prix d'achat"] == ""
    assert hidden["Riz parfumé"]["Prix de vente"].startswith("1000")


# ------------------------------------------------------------------- le droit lui-même


def test_costs_read_is_refused_to_a_custom_role(
    client: TestClient, platform_session_factory: sessionmaker[Any]
) -> None:
    world = _build(client)
    response = client.post(
        "/api/v1/roles",
        headers=auth_headers(world.manager),
        json={"name": "Presque gérant", "permissions": ["products:read", "costs:read"]},
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["reserved_permissions"] == ["costs:read"]


def test_the_manager_carries_costs_read(client: TestClient) -> None:
    world = _build(client)
    me = client.get("/api/v1/auth/me", headers=auth_headers(world.manager)).json()
    assert "costs:read" in me["permissions"]


# ------------------------------------------------------- écritures d'un rôle sans le droit


def test_a_stock_keeper_types_a_cost_but_never_reads_it_back(
    client: TestClient, platform_session_factory: sessionmaker[Any]
) -> None:
    """Celui qui réceptionne connaît la facture : il saisit, le serveur ne la lui rend pas."""
    world = _build(client)
    keeper = _account_with(
        client,
        world,
        [
            *SEE,
            "products:create",
            "products:update",
            "prices:create",
            "inventory:create",
            "debts:create",
        ],
    )
    created = _post(
        client,
        keeper,
        "/api/v1/inventory/products",
        {"name": "Sucre", "unit_price": "800", "cost_price": "613", "opening_qty": "3"},
    )
    assert created["product"]["cost_price"] is None
    assert created["opening_movement"]["unit_cost"] is None

    supplier = client.post(
        "/api/v1/suppliers", headers=auth_headers(world.manager), json={"name": "Autre"}
    ).json()["id"]
    delivery = _post(
        client,
        keeper,
        "/api/v1/inventory/deliveries",
        {
            "supplier_id": supplier,
            "lines": [{"product_id": world.rice, "qty": "2", "unit_cost": "641"}],
            "payment_mode": "later",
        },
    )
    assert [line["unit_cost"] for line in delivery["lines"]] == [None]

    salt = _post(
        client,
        keeper,
        "/api/v1/inventory/products",
        {"name": "Sel", "unit_price": "100", "opening_qty": "0"},
    )["product"]["id"]
    movement = _post(
        client,
        keeper,
        "/api/v1/inventory/movements",
        {"product_id": salt, "type": "initial", "qty_delta": "1", "unit_cost": "57"},
    )
    assert movement["unit_cost"] is None

    # Changer le prix de vente garde le prix d'achat ; le changer lui est refusé.
    changed = _post(client, keeper, f"/api/v1/products/{world.rice}/prices", {"unit_price": "1100"})
    assert changed["cost_price"] is None
    seen = client.get(f"/api/v1/products/{world.rice}", headers=auth_headers(world.manager)).json()
    assert seen["unit_price"].startswith("1100") and seen["cost_price"].startswith("637")
    refused = client.post(
        f"/api/v1/products/{world.rice}/prices",
        headers=write_headers(keeper),
        json={"unit_price": "1100", "cost_price": "1"},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "permission_denied"


def test_revision_0049_gives_costs_read_to_every_existing_manager(
    api_client: TestClient,
    session_factory: sessionmaker[Any],
    migrated_database: str,
) -> None:
    """Une entreprise d'avant la révision : son gérant reçoit `costs:read`, avec une ligne
    d'audit critique ; le vendeur et le comptable ne le reçoivent pas. Réversible."""
    from alembic import command

    from tests.integration.test_review_32_rights import _alembic

    company = _create_demo_company(f"rev49-{uuid4().hex[:8]}")
    manager = login_token(api_client, company)
    roles = {
        role["name"]: role["id"]
        for role in api_client.get("/api/v1/roles", headers=auth_headers(manager)).json()["items"]
    }
    config = _alembic(migrated_database)
    command.downgrade(config, "0048")
    try:
        assert "costs:read" not in _codes(session_factory, company, roles["gerant"])
    finally:
        command.upgrade(config, "head")

    assert "costs:read" in _codes(session_factory, company, roles["gerant"])
    assert "costs:read" not in _codes(session_factory, company, roles["vendeur"])
    assert "costs:read" not in _codes(session_factory, company, roles["comptable"])
    lines = read_scalar_in_tenant(
        session_factory,
        company.company_id,
        "SELECT count(*) FROM audit_logs WHERE entity_table = 'roles' "
        "AND diff->>'source' = '0049' AND actor_user_id IS NULL AND entity_id = :role",
        {"role": roles["gerant"]},
    )
    assert lines == 1


def _codes(session_factory: sessionmaker[Any], company: DemoCompany, role_id: str) -> set[str]:
    from tests.integration.test_review_32_rights import _codes as codes

    return codes(session_factory, company, role_id)
