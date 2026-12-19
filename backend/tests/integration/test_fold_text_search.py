"""Recherche sans accent ni majuscule (prompt 50, bloc S, ADR 0150, révision 0061).

« cafe » trouve « Café Touba », « CAFÉ » aussi ; pareil pour les clients et les
fournisseurs. Le code-barres et la référence restent cherchés à l'égalité stricte.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests.conftest import DemoCompany, _create_demo_company, auth_headers, login_token

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def shop(app_bound_to_test_database: None) -> DemoCompany:
    return _create_demo_company(f"accents-{uuid4().hex[:8]}")


@pytest.fixture
def token(api_client: TestClient, shop: DemoCompany) -> str:
    return login_token(api_client, shop)


def _names(client: TestClient, token: str, path: str, search: str) -> list[str]:
    found = client.get(path, headers=auth_headers(token), params={"search": search})
    assert found.status_code == 200, found.text
    return [item["name"] for item in found.json()["items"]]


def test_fold_text_in_database(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        folded = connection.execute(
            text(
                "SELECT fold_text('Café ÉPICÉ Noël Ça Où'), fold_text(NULL), "
                "fold_text('Cœur ŒUF Ætna ex æquo')"
            )
        ).one()
    assert folded == ("cafe epice noel ca ou", None, "coeur oeuf aetna ex aequo")


def test_coeur_finds_coeur_with_ligature(api_client: TestClient, token: str) -> None:
    """« coeur » trouve « Cœur » : œ et æ s'écrivent en deux lettres (ADR 0150)."""
    marker = uuid4().hex[:6]
    name = f"Cœur de palmier {marker}"
    created = api_client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": name, "unit_price": "900", "unit": "piece"},
    )
    assert created.status_code == 201, created.text
    for typed in (f"coeur {marker}", f"COEUR de palmier {marker}", f"cœur {marker}"):
        assert name in _names(api_client, token, "/api/v1/products", typed), typed


def test_product_found_without_accent(api_client: TestClient, token: str) -> None:
    marker = uuid4().hex[:6]
    name = f"Café Touba {marker}"
    created = api_client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": name, "unit_price": "1500", "unit": "paquet"},
    )
    assert created.status_code == 201, created.text
    for typed in (f"cafe touba {marker}", f"CAFÉ {marker}", f"cafe {marker}"):
        assert name in _names(api_client, token, "/api/v1/products", typed), typed
        # Même recherche, par l'écran de stock (« Corriger le stock », livraison).
        assert name in _names(api_client, token, "/api/v1/inventory/stock", typed), typed


def test_people_found_without_accent(api_client: TestClient, token: str) -> None:
    marker = uuid4().hex[:6]
    for path, name in (
        ("/api/v1/customers", f"Aïssatou Ndéye {marker}"),
        ("/api/v1/suppliers", f"Société Générale Dépôt {marker}"),
    ):
        created = api_client.post(path, headers=auth_headers(token), json={"name": name})
        assert created.status_code == 201, created.text
        typed = name.split()[0].replace("ï", "i").replace("é", "e").upper() + f" {marker}"
        assert name in _names(api_client, token, path, typed), (path, typed)


def test_exact_name_still_ranks_first(api_client: TestClient, token: str) -> None:
    marker = uuid4().hex[:6]
    for name in (f"Thé vert {marker} grand", f"The {marker}"):
        created = api_client.post(
            "/api/v1/products",
            headers=auth_headers(token),
            json={"name": name, "unit_price": "500", "unit": "piece"},
        )
        assert created.status_code == 201, created.text
    # « thé <marqueur> » est exactement le second nom, accent ôté : il passe devant.
    assert _names(api_client, token, "/api/v1/products", f"thé {marker}")[0] == f"The {marker}"
