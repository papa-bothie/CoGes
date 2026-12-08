"""Moyens d'une vente dans la liste, pour les icônes de « Dernières ventes » (prompt 47,
bloc I ; ADR 0145) : un par moyen, dans l'ordre des puces de l'écran, sans paiement annulé ni
compensation ; vide pour une vente à crédit ; isolé par entreprise."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import auth_headers, write_headers
from tests.integration.test_mixed_payments import (
    _confirm,
    _customer,
    _draft,
    _fresh,
    _parts,
    _product,
)

pytestmark = pytest.mark.integration


def _listed(client: TestClient, token: str) -> dict[str, list[str]]:
    page = client.get(
        "/api/v1/sales",
        headers=auth_headers(token),
        params={"include_drafts": "false", "page_size": "20"},
    )
    assert page.status_code == 200, page.text
    items: list[dict[str, Any]] = page.json()["items"]
    return {item["sale_no"]: item["payment_methods"] for item in items}


def test_the_list_names_each_method_of_a_sale(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    customer = _customer(api_client, token)

    mixed = _draft(api_client, token, product, "7")
    assert (
        _confirm(
            api_client, token, mixed, {"payments": _parts(("wave", "5000"), ("cash", "12500"))}
        ).status_code
        == 200
    )
    credit = _draft(api_client, token, product, "1", customer)
    assert (
        _confirm(api_client, token, credit, {"paid_amount": "0", "method": "cash"}).status_code
        == 200
    )
    corrected = _draft(api_client, token, product, "1")
    assert (
        _confirm(
            api_client, token, corrected, {"paid_amount": "2500", "method": "card"}
        ).status_code
        == 200
    )
    assert api_client.post(
        f"/api/v1/sales/{corrected}/correct", headers=write_headers(token), json={}
    ).status_code in (200, 201)

    numbers = {
        sale_id: api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()[
            "sale_no"
        ]
        for sale_id in (mixed, credit, corrected)
    }
    listed = _listed(api_client, token)
    assert listed[numbers[mixed]] == ["cash", "wave"]
    assert listed[numbers[credit]] == []
    # Encaissement contre-passé par la correction : plus rien à montrer.
    assert listed[numbers[corrected]] == []


def test_methods_stay_in_their_company(api_client: TestClient) -> None:
    _, token_a = _fresh(api_client)
    product = _product(api_client, token_a)
    sale = _draft(api_client, token_a, product, "1")
    assert (
        _confirm(api_client, token_a, sale, {"paid_amount": "2500", "method": "wave"}).status_code
        == 200
    )
    _, token_b = _fresh(api_client)
    assert _listed(api_client, token_b) == {}
