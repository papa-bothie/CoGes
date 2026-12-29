"""Réglages du lot 3e-2 de la phase 15 (ADR 0075) : écrans 24 à 24d.

* la grille « Qui peut faire quoi » coche une ligne quand le rôle porte toutes ses
  permissions, garde les droits hors grille et refuse le gérant ;
* couper l'accès d'une personne date la coupure, le lui redonner l'efface ;
* le reçu par défaut est « ticket » ou « a4 », rien d'autre ;
* l'Historique raconte le journal en phrases, sans le geste courant.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.tenancy import TenantContext, tenant_transaction
from tests.conftest import (
    TEST_PASSWORD,
    DemoCompany,
    _create_demo_company,
    accept_legal,
    auth_headers,
    login_token,
    write_headers,
)

pytestmark = pytest.mark.integration


def _fresh(client: TestClient) -> tuple[DemoCompany, str]:
    company = _create_demo_company(f"lot-3e2-{uuid4().hex[:8]}")
    return company, login_token(client, company)


def _grid(client: TestClient, token: str) -> dict[str, Any]:
    response = client.get("/api/v1/roles/abilities", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _role(grid: dict[str, Any], name: str) -> dict[str, Any]:
    return next(role for role in grid["roles"] if role["name"] == name)


def _permissions(client: TestClient, token: str, role_id: str) -> set[str]:
    detail = client.get(f"/api/v1/roles/{role_id}", headers=auth_headers(token)).json()
    return set(detail["permissions"])


def _set(client: TestClient, token: str, role_id: str, abilities: list[str]) -> Any:
    return client.put(
        f"/api/v1/roles/{role_id}/abilities",
        headers=auth_headers(token),
        json={"abilities": abilities},
    )


# ------------------------------------------------------------------- la grille


def test_the_grid_lists_every_line_and_three_system_roles(api_client: TestClient) -> None:
    """La grille regroupée de l'ADR 0099 : chaque droit du catalogue y figure."""
    _, token = _fresh(api_client)
    grid = _grid(api_client, token)
    assert [line["label"] for line in grid["abilities"]] == [
        "Recevoir ses alertes et voir l’accueil",
        "Voir la caisse du jour",
        "Voir le total des dettes clients",
        "Voir le graphique des ventes de la semaine",
        "Voir les articles, le stock, les ventes et les fiches",
        "Vendre et enregistrer des retours",
        "Faire des devis et les transformer en vente",
        "Faire les bons de livraison",
        "Annuler une vente, rembourser un retour, abandonner une dette",
        "Gérer les articles et les prix (aussi par fichier)",
        "Corriger le stock et recevoir des livraisons",
        "Transférer entre la boutique et le dépôt",
        "Compter un inventaire",
        "Valider un inventaire (corrige le stock)",
        "Gérer les clients et les fournisseurs",
        "Voir l’argent, les bénéfices et les conseils",
        "Encaisser une dette",
        "Gérer les dettes, les dépenses et les paiements",
        "Voir le journal d’activité et les réglages",
        "Exporter des fichiers",
        "Gérer les personnes",
        "Modifier les réglages et voir l’état du système",
    ]
    assert [line["key"] for line in grid["abilities"] if line["locked"]] == [
        "base",
        "manage_people",
        "shop_settings",
    ]
    assert [(role["name"], role["label"], role["locked"]) for role in grid["roles"]] == [
        ("gerant", "Gérant", True),
        ("vendeur", "Vendeur", False),
        ("comptable", "Comptable", False),
    ]
    assert len(_role(grid, "gerant")["abilities"]) == 22
    # Les rôles par défaut sont exactement une somme de lignes : rien n'est « en partie ».
    assert _role(grid, "vendeur")["abilities"] == [
        "base",
        "home_trend",
        "see",
        "sell",
        "quotes",
        "deliveries",
    ]
    assert set(_role(grid, "comptable")["abilities"]) == {
        "base",
        "home_cash",
        "home_receivables",
        "home_trend",
        "see",
        "see_money",
        "collect_debt",
        "manage_money",
        "audit",
        "export",
    }
    assert _role(grid, "vendeur")["partial"] == [] == _role(grid, "comptable")["partial"]


def test_ticking_a_line_adds_its_permissions_and_unticking_removes_them(
    api_client: TestClient,
) -> None:
    _, token = _fresh(api_client)
    seller = _role(_grid(api_client, token), "vendeur")
    before = _permissions(api_client, token, seller["role_id"])

    lines = ["base", "home_trend", "see", "sell", "quotes", "deliveries", "stock"]
    ticked = _set(api_client, token, seller["role_id"], lines)
    assert ticked.status_code == 200, ticked.text
    assert ticked.json()["abilities"] == lines
    after = _permissions(api_client, token, seller["role_id"])
    assert {"inventory:create", "inventory:update", "debts:create"} <= after
    assert before <= after

    # Décocher une ligne retire tous ses droits, sauf ceux qu'une ligne cochée demande.
    unticked = _set(api_client, token, seller["role_id"], ["base", "sell"])
    assert unticked.status_code == 200, unticked.text
    final = _permissions(api_client, token, seller["role_id"])
    assert not final & {"inventory:create", "inventory:update", "debts:create", "products:read"}
    # `payments:read` appartient aussi à « Vendre », cochée : il reste.
    assert "payments:read" in final


def test_a_shared_permission_stays_while_another_ticked_line_needs_it(
    api_client: TestClient,
) -> None:
    _, token = _fresh(api_client)
    accountant = _role(_grid(api_client, token), "comptable")
    # `debts:read` est dans « Voir l'argent » et dans « Encaisser une dette ».
    kept = _set(api_client, token, accountant["role_id"], ["base", "see", "collect_debt"])
    assert kept.status_code == 200, kept.text
    permissions = _permissions(api_client, token, accountant["role_id"])
    assert "debts:read" in permissions and "analytics:read" not in permissions


def test_an_incomplete_line_shows_as_partial_and_keeps_its_rights(
    api_client: TestClient, session_factory: Any
) -> None:
    """Un rôle réglé avant l'ADR 0099 garde ce qu'il a tant que le gérant n'y touche pas."""
    company, token = _fresh(api_client)
    seller = _role(_grid(api_client, token), "vendeur")
    # Ancienne ligne « Corriger le stock » seule : `inventory:create` et `inventory:update`.
    ctx = TenantContext(user_id=company.manager_id, company_id=company.company_id)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        session.execute(
            text(
                "INSERT INTO role_permissions (company_id, role_id, permission_id) "
                "SELECT :company, :role, id FROM permissions "
                "WHERE code IN ('inventory:create', 'inventory:update')"
            ),
            {"company": str(company.company_id), "role": seller["role_id"]},
        )
    grid = _grid(api_client, token)
    assert _role(grid, "vendeur")["partial"] == ["stock"]

    # Un autre réglage de la grille ne lui retire rien.
    kept = _set(api_client, token, seller["role_id"], ["base", "see", "sell", "collect_debt"])
    assert kept.status_code == 200, kept.text
    assert kept.json()["partial"] == ["stock"]
    assert {"inventory:create", "inventory:update"} <= _permissions(
        api_client, token, seller["role_id"]
    )

    # Cochée, la ligne devient entière ; décochée ensuite, elle retire tous ses droits.
    whole = _set(api_client, token, seller["role_id"], ["base", "see", "sell", "stock"])
    assert whole.json()["partial"] == []
    assert "debts:create" in _permissions(api_client, token, seller["role_id"])
    _set(api_client, token, seller["role_id"], ["base", "see", "sell"])
    assert not _permissions(api_client, token, seller["role_id"]) & {
        "inventory:create",
        "inventory:update",
        "debts:create",
    }


def test_the_manager_column_and_the_locked_lines_are_locked(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    grid = _grid(api_client, token)
    manager = _role(grid, "gerant")
    refused = _set(api_client, token, manager["role_id"], ["sell"])
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "role_locked"

    seller = _role(grid, "vendeur")
    for line in ("manage_people", "shop_settings"):
        refused = _set(api_client, token, seller["role_id"], ["base", "see", "sell", line])
        assert refused.status_code == 422, line
    # Les alertes et l'accueil restent à tous.
    without_base = _set(api_client, token, seller["role_id"], ["see", "sell"])
    assert without_base.status_code == 422
    unknown = _set(api_client, token, seller["role_id"], ["base", "sell", "fly"])
    assert unknown.status_code == 422


def test_shop_settings_and_system_health_stay_with_the_manager(api_client: TestClient) -> None:
    """`company:update` et `system:read` ne se délèguent pas, même par un rôle sur mesure."""
    _, token = _fresh(api_client)
    for code in ("company:update", "system:read"):
        created = api_client.post(
            "/api/v1/roles",
            headers=auth_headers(token),
            json={"name": f"Sur mesure {uuid4().hex[:6]}", "permissions": [code]},
        )
        assert created.status_code == 422, created.text
        assert created.json()["error"]["details"]["reserved_permissions"] == [code]


def test_a_ticked_line_takes_effect_for_the_person(api_client: TestClient) -> None:
    company, token = _fresh(api_client)
    seller = _role(_grid(api_client, token), "vendeur")
    created = api_client.post(
        "/api/v1/users",
        headers=auth_headers(token),
        json={
            "full_name": "Modou Sène",
            "email": "modou@example.com",
            "password": TEST_PASSWORD,
            "role_ids": [seller["role_id"]],
        },
    )
    assert created.status_code == 201, created.text
    logged = api_client.post(
        "/api/v1/auth/login",
        json={
            "company_slug": company.slug,
            "identifier": "modou@example.com",
            "password": TEST_PASSWORD,
        },
    )
    modou = accept_legal(api_client, logged.json()["access_token"])
    assert api_client.get("/api/v1/debts", headers=auth_headers(modou)).status_code == 403

    _set(api_client, token, seller["role_id"], ["base", "see", "sell", "collect_debt"])
    assert api_client.get("/api/v1/debts", headers=auth_headers(modou)).status_code == 200

    # Le retrait vaut lui aussi dès la requête suivante, avec le même jeton.
    _set(api_client, token, seller["role_id"], ["base", "sell"])
    assert api_client.get("/api/v1/debts", headers=auth_headers(modou)).status_code == 403
    assert api_client.get("/api/v1/products", headers=auth_headers(modou)).status_code == 403


def test_changing_the_grid_is_audited(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    seller = _role(_grid(api_client, token), "vendeur")
    _set(api_client, token, seller["role_id"], ["base", "see", "sell", "cancel_sale"])
    logs = api_client.get(
        f"/api/v1/audit-logs?entity_table=roles&entity_id={seller['role_id']}",
        headers=auth_headers(token),
    ).json()
    assert logs["total"] == 1
    diff = logs["items"][0]["diff"]
    assert diff["after"]["abilities"] == ["base", "cancel_sale", "see", "sell"]
    assert "sales:cancel" in diff["after"]["permissions"]


# ---------------------------------------------------------- accès et réglages


def test_cutting_access_dates_it_and_giving_it_back_clears_it(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    seller = _role(_grid(api_client, token), "vendeur")
    awa = api_client.post(
        "/api/v1/users",
        headers=auth_headers(token),
        json={"full_name": "Awa Ndiaye", "phone": "770001122", "role_ids": [seller["role_id"]]},
    ).json()
    assert awa["deactivated_at"] is None

    cut = api_client.patch(
        f"/api/v1/users/{awa['id']}", headers=auth_headers(token), json={"is_active": False}
    )
    assert cut.status_code == 200, cut.text
    assert cut.json()["deactivated_at"] is not None

    back = api_client.patch(
        f"/api/v1/users/{awa['id']}", headers=auth_headers(token), json={"is_active": True}
    )
    assert back.json()["deactivated_at"] is None


def test_the_default_receipt_is_a_ticket_or_an_a4_invoice(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    company = api_client.get("/api/v1/companies/me", headers=auth_headers(token)).json()
    saved = api_client.patch(
        "/api/v1/companies/me",
        headers=auth_headers(token),
        json={"settings": {**company["settings"], "receipt_format": "a4"}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["settings"]["receipt_format"] == "a4"

    refused = api_client.patch(
        "/api/v1/companies/me",
        headers=auth_headers(token),
        json={"settings": {**company["settings"], "receipt_format": "pdf"}},
    )
    assert refused.status_code == 422


# ------------------------------------------------------------------ historique


def test_history_tells_what_was_done_in_sentences(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    created = api_client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": "Riz brisé 25 kg", "unit_price": "15000", "unit": "sac"},
    )
    assert created.status_code == 201, created.text
    rice = created.json()["id"]
    stocked = api_client.post(
        "/api/v1/inventory/movements",
        headers=auth_headers(token),
        json={"product_id": rice, "type": "initial", "qty_delta": "10", "unit_cost": "12000"},
    )
    assert stocked.status_code == 201, stocked.text
    priced = api_client.post(
        f"/api/v1/products/{rice}/prices",
        headers=auth_headers(token),
        json={"unit_price": "15500"},
    )
    assert priced.status_code == 201, priced.text
    lost = api_client.post(
        "/api/v1/inventory/movements",
        headers=auth_headers(token),
        json={"product_id": rice, "reason_code": "damaged", "qty_delta": "-1"},
    )
    assert lost.status_code == 201, lost.text

    # Une vente confirmée à crédit et sa dette : du geste courant, pas de l'historique.
    customer = api_client.post(
        "/api/v1/customers",
        headers=auth_headers(token),
        json={"name": "Moussa Fall", "credit_limit": "1000000"},
    ).json()
    sale = api_client.post(
        "/api/v1/sales", headers=auth_headers(token), json={"customer_id": customer["id"]}
    ).json()
    api_client.post(
        f"/api/v1/sales/{sale['id']}/items",
        headers=auth_headers(token),
        json={"product_id": rice, "qty": "1"},
    )
    detail = api_client.get(f"/api/v1/sales/{sale['id']}", headers=auth_headers(token)).json()
    confirmed = api_client.post(
        f"/api/v1/sales/{sale['id']}/confirm",
        headers=write_headers(token),
        json={"paid_amount": "0", "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text
    cancelled = api_client.post(
        f"/api/v1/sales/{sale['id']}/cancel",
        headers=auth_headers(token),
        json={"reason": "Enregistrée deux fois"},
    )
    assert cancelled.status_code == 200, cancelled.text

    response = api_client.get("/api/v1/analytics/history", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    lines = response.json()["items"]
    sentences = [line["sentence"].replace(" ", " ").replace("\xa0", " ") for line in lines]
    number = detail["sale_no"].split("-")[-1].lstrip("0")
    assert sentences[0] == f"Gérante a annulé la vente n° {number} (enregistrée deux fois)"
    assert "Gérante a corrigé le stock de Riz brisé 25 kg : −1 sac (abîmé)" in sentences
    assert "Gérante a changé le prix de Riz brisé 25 kg : 15 000 FCFA → 15 500 FCFA" in sentences
    assert "Gérante a ajouté l’article Riz brisé 25 kg à 15 000 FCFA" in sentences
    assert not any("dette" in sentence or "confirmé" in sentence for sentence in sentences)
    assert {line["initials"] for line in lines} == {"GT"}


def test_history_needs_the_audit_permission(api_client: TestClient) -> None:
    company, token = _fresh(api_client)
    seller = _role(_grid(api_client, token), "vendeur")
    api_client.post(
        "/api/v1/users",
        headers=auth_headers(token),
        json={
            "full_name": "Modou Sène",
            "email": "modou@example.com",
            "password": TEST_PASSWORD,
            "role_ids": [seller["role_id"]],
        },
    )
    modou = accept_legal(
        api_client,
        api_client.post(
            "/api/v1/auth/login",
            json={
                "company_slug": company.slug,
                "identifier": "modou@example.com",
                "password": TEST_PASSWORD,
            },
        ).json()["access_token"],
    )
    assert (
        api_client.get("/api/v1/analytics/history", headers=auth_headers(modou)).status_code == 403
    )
    assert api_client.get("/api/v1/roles/abilities", headers=auth_headers(modou)).status_code == 403
