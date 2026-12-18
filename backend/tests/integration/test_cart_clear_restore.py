"""Panier : vider en une requête, puis « Annuler » (prompt 50, bloc P, ADR 0150).

`DELETE /sales/{id}/items` retire toutes les lignes d'un brouillon (client, TVA et date
restent) ; `POST /sales/{id}/items/restore` remet des lignes retirées telles qu'elles
étaient : quantité, prix changé et son motif, remise, rang. Le stock est revérifié :
une ligne qui ne tient plus est refusée avec le message habituel, les autres reviennent.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import TEST_BASE_URL, DemoCompany, auth_headers, write_headers
from tests.integration.test_sales_api import (
    _add_line,
    _draft,
    _make_customer,
    _make_product,
    _token_for_role,
)

pytestmark = pytest.mark.integration


def _items(client: TestClient, token: str, sale_id: str) -> list[dict[str, Any]]:
    detail = client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token))
    assert detail.status_code == 200, detail.text
    items: list[dict[str, Any]] = detail.json()["items"]
    return items


def _clear(client: TestClient, token: str, sale_id: str, key: str | None = None) -> Any:
    return client.delete(f"/api/v1/sales/{sale_id}/items", headers=write_headers(token, key))


def _restore(
    client: TestClient,
    token: str,
    sale_id: str,
    lines: list[dict[str, Any]],
    key: str | None = None,
) -> Any:
    body = {
        "items": [
            {
                "product_id": line["product_id"],
                "qty": line["qty"],
                "unit_price": line["unit_price"],
                "price_reason": line.get("price_reason"),
                "discount": line["discount"],
                "created_at": line["created_at"],
            }
            for line in lines
        ]
    }
    return client.post(
        f"/api/v1/sales/{sale_id}/items/restore", headers=write_headers(token, key), json=body
    )


def _shape(line: dict[str, Any]) -> tuple[Any, ...]:
    return (
        line["product_id"],
        line["qty"],
        line["unit_price"],
        line.get("price_reason"),
        line["discount"],
        line["line_total"],
    )


def _filled_cart(client: TestClient, token: str) -> tuple[str, str, list[dict[str, Any]]]:
    """Trois lignes : quantité 5, prix changé avec motif, remise ; un client et une date."""
    customer = _make_customer(client, token)
    sale_id = _draft(client, token, customer_id=customer)
    first, second, third = (_make_product(client, token) for _ in range(3))
    assert _add_line(client, token, sale_id, first, qty="5").status_code == 201
    priced = _add_line(client, token, sale_id, second, qty="1")
    assert priced.status_code == 201
    changed = client.patch(
        f"/api/v1/sales/{sale_id}/items/{priced.json()['id']}",
        headers=auth_headers(token),
        json={"unit_price": "1200", "price_reason": "Client fidèle"},
    )
    assert changed.status_code == 200, changed.text
    assert _add_line(client, token, sale_id, third, qty="2", discount="300").status_code == 201
    return sale_id, customer, _items(client, token, sale_id)


def test_clear_removes_every_line_and_keeps_the_sale(
    api_client: TestClient, alpha_token: str
) -> None:
    sale_id, customer, before = _filled_cart(api_client, alpha_token)
    cleared = _clear(api_client, alpha_token, sale_id)
    assert cleared.status_code == 200, cleared.text
    assert [_shape(line) for line in cleared.json()["items"]] == [_shape(line) for line in before]
    assert _items(api_client, alpha_token, sale_id) == []
    detail = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(alpha_token)).json()
    assert detail["customer_id"] == customer
    assert detail["status"] == "draft"
    assert detail["total"] == "0.00"


def test_restore_after_clear_puts_back_everything_in_order(
    api_client: TestClient, alpha_token: str
) -> None:
    sale_id, _, before = _filled_cart(api_client, alpha_token)
    assert _clear(api_client, alpha_token, sale_id).status_code == 200
    restored = _restore(api_client, alpha_token, sale_id, before)
    assert restored.status_code == 200, restored.text
    assert restored.json()["refused"] == []
    after = _items(api_client, alpha_token, sale_id)
    assert [_shape(line) for line in after] == [_shape(line) for line in before]
    total = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(alpha_token))
    assert total.json()["total"] != "0.00"


def test_restore_one_line_goes_back_to_its_place(api_client: TestClient, alpha_token: str) -> None:
    sale_id, _, before = _filled_cart(api_client, alpha_token)
    middle = before[1]
    removed = api_client.delete(
        f"/api/v1/sales/{sale_id}/items/{middle['id']}", headers=auth_headers(alpha_token)
    )
    assert removed.status_code == 204
    assert _restore(api_client, alpha_token, sale_id, [middle]).status_code == 200
    after = _items(api_client, alpha_token, sale_id)
    assert [line["product_id"] for line in after] == [line["product_id"] for line in before]
    assert after[1]["price_reason"] == "Client fidèle"
    assert after[1]["unit_price"] == "1200.00"


def test_restore_after_stock_ran_out_refuses_that_line_only(
    api_client: TestClient, alpha_token: str
) -> None:
    sale_id = _draft(api_client, alpha_token)
    scarce = _make_product(api_client, alpha_token, stock="3")
    plenty = _make_product(api_client, alpha_token)
    assert _add_line(api_client, alpha_token, sale_id, scarce, qty="3").status_code == 201
    assert _add_line(api_client, alpha_token, sale_id, plenty, qty="1").status_code == 201
    before = _items(api_client, alpha_token, sale_id)
    assert _clear(api_client, alpha_token, sale_id).status_code == 200

    # Pendant ce temps, une autre vente prend deux des trois.
    other = _draft(api_client, alpha_token)
    assert _add_line(api_client, alpha_token, other, scarce, qty="2").status_code == 201
    confirmed = api_client.post(
        f"/api/v1/sales/{other}/confirm",
        headers=write_headers(alpha_token),
        json={"paid_amount": "3000", "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text

    restored = _restore(api_client, alpha_token, sale_id, before)
    assert restored.status_code == 200, restored.text
    refused = restored.json()["refused"]
    assert [entry["product_id"] for entry in refused] == [scarce]
    assert refused[0]["code"] == "insufficient_stock"
    assert "1" in refused[0]["message"]
    assert [line["product_id"] for line in _items(api_client, alpha_token, sale_id)] == [plenty]


def test_clear_and_restore_are_idempotent(api_client: TestClient, alpha_token: str) -> None:
    sale_id, _, before = _filled_cart(api_client, alpha_token)
    key = str(uuid4())
    first = _clear(api_client, alpha_token, sale_id, key)
    again = _clear(api_client, alpha_token, sale_id, key)
    assert again.status_code == first.status_code == 200
    assert again.json() == first.json()

    restore_key = str(uuid4())
    one = _restore(api_client, alpha_token, sale_id, before, restore_key)
    two = _restore(api_client, alpha_token, sale_id, before, restore_key)
    assert one.status_code == two.status_code == 200
    assert two.json() == one.json()
    # Double « Annuler » : la seconde clé ne double rien, les lignes sont déjà là.
    assert len(_items(api_client, alpha_token, sale_id)) == len(before)


def test_double_restore_with_new_key_adds_nothing(api_client: TestClient, alpha_token: str) -> None:
    sale_id, _, before = _filled_cart(api_client, alpha_token)
    assert _clear(api_client, alpha_token, sale_id).status_code == 200
    assert _restore(api_client, alpha_token, sale_id, before).status_code == 200
    second = _restore(api_client, alpha_token, sale_id, before)
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == "restore_already_done"
    assert len(_items(api_client, alpha_token, sale_id)) == len(before)


def test_clear_needs_a_draft_and_a_key(api_client: TestClient, alpha_token: str) -> None:
    sale_id = _draft(api_client, alpha_token)
    product = _make_product(api_client, alpha_token)
    assert _add_line(api_client, alpha_token, sale_id, product, qty="1").status_code == 201
    # Le client de test pose une clé à chaque requête : un client nu n'en pose pas.
    with TestClient(app, base_url=TEST_BASE_URL) as bare_client:
        no_key = bare_client.delete(
            f"/api/v1/sales/{sale_id}/items", headers=auth_headers(alpha_token)
        )
    assert no_key.status_code == 422
    confirmed = api_client.post(
        f"/api/v1/sales/{sale_id}/confirm",
        headers=write_headers(alpha_token),
        json={"paid_amount": "1500", "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text
    refused = _clear(api_client, alpha_token, sale_id)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "sale_not_draft"


def test_restore_refuses_a_forged_date(api_client: TestClient, alpha_token: str) -> None:
    sale_id, _, before = _filled_cart(api_client, alpha_token)
    assert _clear(api_client, alpha_token, sale_id).status_code == 200
    forged = [{**before[0], "created_at": "2001-01-01T00:00:00+00:00"}]
    refused = _restore(api_client, alpha_token, sale_id, forged)
    assert refused.status_code == 422, refused.text


def test_accountant_cannot_clear(
    api_client: TestClient, alpha_token: str, company_alpha: DemoCompany
) -> None:
    sale_id = _draft(api_client, alpha_token)
    accountant = _token_for_role(api_client, alpha_token, company_alpha, "comptable")
    assert _clear(api_client, accountant, sale_id).status_code == 403


def test_other_company_sale_is_404(
    api_client: TestClient, alpha_token: str, beta_token: str
) -> None:
    sale_id, _, before = _filled_cart(api_client, alpha_token)
    assert _clear(api_client, beta_token, sale_id).status_code == 404
    assert _restore(api_client, beta_token, sale_id, before).status_code == 404
    assert len(_items(api_client, alpha_token, sale_id)) == 3
