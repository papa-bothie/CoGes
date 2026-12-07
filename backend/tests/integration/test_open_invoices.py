"""Encaisser facture par facture, et voir les retards (prompt 47, bloc S ; ADR 0140).

* `GET /analytics/customers/{id}/open-invoices` liste les factures non soldées d'un
  client : numéro, date, montant, déjà payé, reste, date promise et jours de retard ;
* le retard se compte en jours du fuseau de la boutique : échéance aujourd'hui = pas de
  retard, hier = 1 jour ;
* les plus en retard d'abord, puis les autres de la plus ancienne à la plus récente ;
* la liste et la fiche du client donnent le plus grand retard (`overdue_days`), et la
  liste classe d'abord sur ce retard ;
* un encaissement lettré sur une facture sur deux laisse l'autre intacte ;
* sans `debts:read`, ni la route ni le retard ; client d'une autre entreprise : 404.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core import clock
from tests.conftest import (
    DemoCompany,
    _create_demo_company,
    auth_headers,
    create_user_with_role,
    login_token,
    write_headers,
)

pytestmark = pytest.mark.integration


def _fresh(client: TestClient) -> tuple[DemoCompany, str]:
    company = _create_demo_company(f"lot-47s-{uuid4().hex[:8]}")
    return company, login_token(client, company)


def _product(client: TestClient, token: str) -> str:
    created = client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": "Riz brisé 25 kg", "unit_price": "1000", "default_tax_rate": "0"},
    )
    assert created.status_code == 201, created.text
    product_id = str(created.json()["id"])
    stocked = client.post(
        "/api/v1/inventory/movements",
        headers=auth_headers(token),
        json={"product_id": product_id, "type": "initial", "qty_delta": "100", "unit_cost": "500"},
    )
    assert stocked.status_code == 201, stocked.text
    return product_id


def _customer(client: TestClient, token: str, name: str) -> str:
    created = client.post("/api/v1/customers", headers=auth_headers(token), json={"name": name})
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _sell_on_credit(
    client: TestClient,
    token: str,
    product: str,
    customer_id: str,
    qty: str,
    *,
    paid: str = "0",
    due: date | None = None,
) -> dict[str, Any]:
    sale = client.post(
        "/api/v1/sales", headers=auth_headers(token), json={"customer_id": customer_id}
    ).json()
    line = client.post(
        f"/api/v1/sales/{sale['id']}/items",
        headers=auth_headers(token),
        json={"product_id": product, "qty": qty},
    )
    assert line.status_code == 201, line.text
    body: dict[str, Any] = {"paid_amount": paid, "method": "cash"}
    if due is not None:
        body["due_date"] = datetime.combine(due, datetime.min.time(), tzinfo=UTC).isoformat()
    confirmed = client.post(
        f"/api/v1/sales/{sale['id']}/confirm", headers=write_headers(token), json=body
    )
    assert confirmed.status_code == 200, confirmed.text
    result: dict[str, Any] = confirmed.json()
    return result


def _get(client: TestClient, token: str, path: str, **params: str) -> dict[str, Any]:
    response = client.get(f"/api/v1{path}", headers=auth_headers(token), params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _freeze(monkeypatch: pytest.MonkeyPatch, at: datetime) -> None:
    monkeypatch.setattr(clock, "now", lambda: at)


def _set_timezone(client: TestClient, token: str, zone: str) -> None:
    changed = client.patch(
        "/api/v1/companies/me", headers=auth_headers(token), json={"timezone": zone}
    )
    assert changed.status_code == 200, changed.text


def test_open_invoices_tell_number_date_amounts_and_delay(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    moussa = _customer(api_client, token, "Moussa Fall")
    today = date.today()
    late = _sell_on_credit(
        api_client, token, product, moussa, "25", paid="5000", due=today + timedelta(days=2)
    )
    soon = _sell_on_credit(api_client, token, product, moussa, "18", due=today + timedelta(days=20))
    _sell_on_credit(api_client, token, product, moussa, "4", paid="4000")  # soldée : absente

    # Quatorze jours plus tard, la première promesse est dépassée de 12 jours.
    _freeze(monkeypatch, datetime.now(UTC) + timedelta(days=14))
    body = _get(api_client, token, f"/analytics/customers/{moussa}/open-invoices")
    rows = body["items"]
    assert [row["sale_id"] for row in rows] == [late["id"], soon["id"]]
    first = rows[0]
    assert first["sale_no"] == late["sale_no"]
    assert first["principal"] == "20000.00"
    assert first["amount_paid"] == "0.00"
    assert first["balance"] == "20000.00"
    assert first["due_date"] == (today + timedelta(days=2)).isoformat()
    assert first["overdue_days"] == 12
    assert first["invoice_date"] is not None
    assert rows[1]["overdue_days"] is None
    assert rows[1]["balance"] == "18000.00"
    assert body["balance_total"] == "38000.00"


def test_the_delay_is_counted_in_the_shop_time_zone(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    awa = _customer(api_client, token, "Awa Diop")
    due = date.today() + timedelta(days=3)
    _sell_on_credit(api_client, token, product, awa, "2", due=due)
    path = f"/analytics/customers/{awa}/open-invoices"

    # Le jour promis : pas de retard.
    _freeze(
        monkeypatch, datetime.combine(due, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)
    )
    assert _get(api_client, token, path)["items"][0]["overdue_days"] is None
    # Le lendemain : 1 jour.
    _freeze(
        monkeypatch, datetime.combine(due, datetime.min.time(), tzinfo=UTC) + timedelta(hours=36)
    )
    assert _get(api_client, token, path)["items"][0]["overdue_days"] == 1
    # Dix jours après.
    _freeze(
        monkeypatch,
        datetime.combine(due, datetime.min.time(), tzinfo=UTC) + timedelta(days=10, hours=12),
    )
    assert _get(api_client, token, path)["items"][0]["overdue_days"] == 10

    # 23 h à Dakar (UTC) le jour promis, mais déjà le lendemain à Tokyo (UTC+9).
    _freeze(
        monkeypatch, datetime.combine(due, datetime.min.time(), tzinfo=UTC) + timedelta(hours=23)
    )
    assert _get(api_client, token, path)["items"][0]["overdue_days"] is None
    _set_timezone(api_client, token, "Asia/Tokyo")
    assert _get(api_client, token, path)["items"][0]["overdue_days"] == 1


def test_most_late_first_then_oldest_to_newest(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    fatou = _customer(api_client, token, "Fatou Ba")
    today = date.today()
    no_due_old = _sell_on_credit(api_client, token, product, fatou, "1")
    a_bit_late = _sell_on_credit(
        api_client, token, product, fatou, "1", due=today + timedelta(days=8)
    )
    very_late = _sell_on_credit(
        api_client, token, product, fatou, "1", due=today + timedelta(days=1)
    )
    not_yet = _sell_on_credit(
        api_client, token, product, fatou, "1", due=today + timedelta(days=30)
    )
    no_due_new = _sell_on_credit(api_client, token, product, fatou, "1")

    _freeze(monkeypatch, datetime.now(UTC) + timedelta(days=10))
    rows = _get(api_client, token, f"/analytics/customers/{fatou}/open-invoices")["items"]
    assert [row["sale_id"] for row in rows] == [
        very_late["id"],
        a_bit_late["id"],
        no_due_old["id"],
        not_yet["id"],
        no_due_new["id"],
    ]
    assert [row["overdue_days"] for row in rows] == [9, 2, None, None, None]


def test_the_list_and_the_sheet_give_the_largest_delay_and_sort_on_it(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    today = date.today()
    big = _customer(api_client, token, "Gros montant")
    late = _customer(api_client, token, "En retard")
    _sell_on_credit(api_client, token, product, big, "50", due=today + timedelta(days=30))
    _sell_on_credit(api_client, token, product, late, "1", due=today + timedelta(days=2))
    _sell_on_credit(api_client, token, product, late, "1", due=today + timedelta(days=5))

    _freeze(monkeypatch, datetime.now(UTC) + timedelta(days=14))
    owing = _get(api_client, token, "/analytics/customers", owing="true")["items"]
    assert [row["name"] for row in owing] == ["En retard", "Gros montant"]
    assert owing[0]["overdue_days"] == 12
    assert owing[1]["overdue_days"] is None
    everyone = _get(api_client, token, "/analytics/customers")["items"]
    assert [row["name"] for row in everyone][:2] == ["En retard", "Gros montant"]
    assert _get(api_client, token, f"/analytics/customers/{late}")["overdue_days"] == 12
    assert _get(api_client, token, f"/analytics/customers/{big}")["overdue_days"] is None


def test_paying_one_invoice_of_two_leaves_the_other_whole(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    moussa = _customer(api_client, token, "Moussa Fall")
    older = _sell_on_credit(api_client, token, product, moussa, "25")
    newer = _sell_on_credit(api_client, token, product, moussa, "18")
    rows = _get(api_client, token, f"/analytics/customers/{moussa}/open-invoices")["items"]
    newer_debt = next(row["debt_id"] for row in rows if row["sale_id"] == newer["id"])

    paid = api_client.post(
        "/api/v1/payments",
        headers=write_headers(token),
        json={
            "direction": "inflow",
            "method": "wave",
            "amount": "10000",
            "allocations": [{"debt_id": newer_debt, "amount": "10000"}],
        },
    )
    assert paid.status_code == 201, paid.text
    rows = _get(api_client, token, f"/analytics/customers/{moussa}/open-invoices")["items"]
    by_sale = {row["sale_id"]: row for row in rows}
    assert by_sale[older["id"]]["balance"] == "25000.00"
    assert by_sale[older["id"]]["amount_paid"] == "0.00"
    assert by_sale[newer["id"]]["amount_paid"] == "10000.00"
    assert by_sale[newer["id"]]["balance"] == "8000.00"


def test_without_debts_read_no_invoices_and_no_delay(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company, token = _fresh(api_client)
    product = _product(api_client, token)
    moussa = _customer(api_client, token, "Moussa Fall")
    _sell_on_credit(api_client, token, product, moussa, "1", due=date.today() + timedelta(days=1))
    seller_token = create_user_with_role(
        api_client, token, company, role="vendeur", email=f"v-{uuid4().hex[:8]}@lot47.example.com"
    )
    _freeze(monkeypatch, datetime.now(UTC) + timedelta(days=5))

    denied = api_client.get(
        f"/api/v1/analytics/customers/{moussa}/open-invoices",
        headers=auth_headers(seller_token),
    )
    assert denied.status_code == 403
    rows = _get(api_client, seller_token, "/analytics/customers")["items"]
    assert all(row["overdue_days"] is None for row in rows)
    assert _get(api_client, seller_token, f"/analytics/customers/{moussa}")["overdue_days"] is None


def test_a_customer_of_another_company_is_not_found(api_client: TestClient) -> None:
    _, token_a = _fresh(api_client)
    _, token_b = _fresh(api_client)
    product = _product(api_client, token_b)
    theirs = _customer(api_client, token_b, "Client de B")
    _sell_on_credit(api_client, token_b, product, theirs, "1")
    response = api_client.get(
        f"/api/v1/analytics/customers/{theirs}/open-invoices", headers=auth_headers(token_a)
    )
    assert response.status_code == 404
