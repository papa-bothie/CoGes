"""Chercher d'abord (prompt 51, bloc C, ADR 0151).

« Encaisser » et « Payer un fournisseur » cherchent parmi ceux qui doivent, côté serveur,
par nom sans accent ou par téléphone ; « Corriger le stock » propose 5 raccourcis : les
plus urgents, sinon les derniers corrigés. Rien d'une autre entreprise.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.conftest import _create_demo_company, auth_headers, login_token

pytestmark = pytest.mark.integration

CUSTOMERS = "/api/v1/analytics/customers"
SUPPLIERS = "/api/v1/analytics/suppliers"
SHORTCUTS = "/api/v1/inventory/stock/correction-shortcuts"


def _post(client: TestClient, token: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
    response = client.post(path, headers=auth_headers(token), json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())


def _owing_customer(client: TestClient, token: str, name: str, phone: str) -> str:
    customer = _post(client, token, "/api/v1/customers", {"name": name, "phone": phone})
    _post(
        client,
        token,
        "/api/v1/debts",
        {"party_type": "customer", "customer_id": customer["id"], "principal": "5000"},
    )
    return str(customer["id"])


def _names(client: TestClient, token: str, path: str, search: str) -> list[str]:
    response = client.get(
        path, headers=auth_headers(token), params={"owing": True, "search": search}
    )
    assert response.status_code == 200, response.text
    return [row["name"] for row in response.json()["items"]]


def test_owing_customers_are_found_by_name_without_accents_and_by_phone(
    api_client: TestClient, alpha_token: str, beta_token: str
) -> None:
    marker = uuid4().hex[:6]
    name = f"Aïssatou Ndiaye {marker}"
    digits = f"77{uuid4().int % 10**7:07d}"
    _owing_customer(api_client, alpha_token, name, digits)
    # Un homonyme qui ne doit rien n'est pas proposé.
    _post(api_client, alpha_token, "/api/v1/customers", {"name": f"Aissatou Sow {marker}"})
    # Un homonyme d'une autre entreprise non plus.
    _owing_customer(api_client, beta_token, f"Aissatou Ndiaye {marker}", "776543210")

    assert _names(api_client, alpha_token, CUSTOMERS, f"aissatou ndiaye {marker}") == [name]
    assert _names(api_client, alpha_token, CUSTOMERS, f"AÏSSATOU {marker}") == [name]
    assert _names(api_client, alpha_token, CUSTOMERS, digits[-6:]) == [name]
    assert _names(api_client, alpha_token, CUSTOMERS, f"personne {marker}") == []


def test_a_search_puts_the_typed_name_first_before_a_later_namesake(
    api_client: TestClient, alpha_token: str
) -> None:
    """Le nom tapé en entier passe avant un homonyme qui doit autant (ADR 0050, 0151)."""
    marker = uuid4().hex[:6]
    for suffix in ("aa", "zz"):
        _owing_customer(
            api_client, alpha_token, f"Fatou Bâ {marker}{suffix}", f"70{uuid4().int % 10**7:07d}"
        )
    found = _names(api_client, alpha_token, CUSTOMERS, f"fatou ba {marker}zz")
    assert found[0] == f"Fatou Bâ {marker}zz"


def test_owing_suppliers_are_searched_the_same_way(
    api_client: TestClient, alpha_token: str, beta_token: str
) -> None:
    marker = uuid4().hex[:6]
    name = f"Grossiste Médina {marker}"
    supplier = _post(api_client, alpha_token, "/api/v1/suppliers", {"name": name})
    _post(
        api_client,
        alpha_token,
        "/api/v1/debts",
        {"party_type": "supplier", "supplier_id": supplier["id"], "principal": "60000"},
    )
    _post(api_client, beta_token, "/api/v1/suppliers", {"name": f"Grossiste Medina {marker}"})

    assert _names(api_client, alpha_token, SUPPLIERS, f"medina {marker}") == [name]
    assert _names(api_client, beta_token, SUPPLIERS, f"medina {marker}") == []


def _fresh(client: TestClient) -> str:
    company = _create_demo_company(f"lot-51c-{uuid4().hex[:8]}")
    return login_token(client, company)


def _product(client: TestClient, token: str, name: str, *, stock: str, reorder: str) -> str:
    product = _post(
        client,
        token,
        "/api/v1/products",
        {
            "name": name,
            "unit_price": "1000",
            "default_tax_rate": "0",
            "reorder_point": reorder,
        },
    )
    if stock != "0":
        _post(
            client,
            token,
            "/api/v1/inventory/movements",
            {
                "product_id": product["id"],
                "type": "initial",
                "qty_delta": stock,
                "unit_cost": "500",
            },
        )
    return str(product["id"])


def _shortcuts(client: TestClient, token: str) -> dict[str, Any]:
    response = client.get(SHORTCUTS, headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_shortcuts_put_the_most_urgent_first_then_fall_back_to_last_corrected(
    api_client: TestClient, beta_token: str
) -> None:
    token = _fresh(api_client)
    assert _shortcuts(api_client, token) == {"kind": "none", "items": []}

    calm = [_product(api_client, token, f"Calme {i}", stock="50", reorder="5") for i in range(7)]
    assert _shortcuts(api_client, token)["kind"] == "none"

    # Corrigés l'un après l'autre : le dernier corrigé vient en tête, chacun une fois.
    for product_id in [calm[0], calm[1], calm[2], calm[0], calm[3], calm[4], calm[5]]:
        _post(
            api_client,
            token,
            "/api/v1/inventory/movements",
            {"product_id": product_id, "qty_delta": "-1", "reason_code": "damaged"},
        )
    recent = _shortcuts(api_client, token)
    assert recent["kind"] == "recent"
    assert [row["product_id"] for row in recent["items"]] == [
        calm[5],
        calm[4],
        calm[3],
        calm[0],
        calm[2],
    ]

    # Des articles à surveiller : épuisé d'abord, puis le plus bas par rapport au seuil.
    low = _product(api_client, token, "Bas", stock="4", reorder="5")
    lower = _product(api_client, token, "Plus bas", stock="2", reorder="10")
    # Un article jamais reçu n'a pas de stock ; celui-ci a été vendu jusqu'au dernier.
    out = _product(api_client, token, "Épuisé", stock="1", reorder="5")
    _post(
        api_client,
        token,
        "/api/v1/inventory/movements",
        {"product_id": out, "qty_delta": "-1", "reason_code": "damaged"},
    )
    urgent = _shortcuts(api_client, token)
    assert urgent["kind"] == "urgent"
    assert [row["product_id"] for row in urgent["items"]][:3] == [out, lower, low]

    # Rien d'une autre entreprise.
    assert out not in [row["product_id"] for row in _shortcuts(api_client, beta_token)["items"]]


def test_shortcuts_need_the_stock_right(api_client: TestClient) -> None:
    response = api_client.get(SHORTCUTS)
    assert response.status_code == 401
