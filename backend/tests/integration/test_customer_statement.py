"""Relevé de compte et relance d'un client (prompt 47, bloc A ; ADR 0143).

* relevé : solde au début et à la fin, chaque type de mouvement (facture, règlement avec
  son reçu, retour déduit, règlement annulé, dette abandonnée, vente annulée), période
  vide, période inversée refusée ;
* les chiffres sont EXACTEMENT ceux des dettes : solde de fin = reste dû des dettes
  ouvertes, pour plusieurs clients et dans tous les cas ;
* PDF relu par pypdf ; droits (`debts:read`), isolation ;
* relance : date et personne notées, journal, droit, isolation, contrainte en base.
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.tenancy import TenantContext, tenant_transaction
from tests.conftest import (
    DemoCompany,
    _create_demo_company,
    auth_headers,
    login_token,
    write_headers,
)

pytestmark = pytest.mark.integration


def _fresh(client: TestClient) -> tuple[DemoCompany, str]:
    company = _create_demo_company(f"lot-47a-{uuid4().hex[:8]}")
    return company, login_token(client, company)


def _product(client: TestClient, token: str) -> str:
    created = client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": f"Riz {uuid4().hex[:6]}", "unit_price": "1000", "default_tax_rate": "0"},
    )
    assert created.status_code == 201, created.text
    product_id = str(created.json()["id"])
    stocked = client.post(
        "/api/v1/inventory/movements",
        headers=auth_headers(token),
        json={"product_id": product_id, "type": "initial", "qty_delta": "500", "unit_cost": "500"},
    )
    assert stocked.status_code == 201, stocked.text
    return product_id


def _customer(
    client: TestClient, token: str, name: str = "Moussa Fall", phone: str | None = None
) -> str:
    body: dict[str, Any] = {"name": name}
    if phone:
        body["phone"] = phone
    created = client.post("/api/v1/customers", headers=auth_headers(token), json=body)
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _credit_sale(
    client: TestClient, token: str, product: str, customer: str, qty: str, paid: str = "0"
) -> dict[str, Any]:
    sale = client.post(
        "/api/v1/sales", headers=auth_headers(token), json={"customer_id": customer}
    ).json()
    line = client.post(
        f"/api/v1/sales/{sale['id']}/items",
        headers=auth_headers(token),
        json={"product_id": product, "qty": qty},
    )
    assert line.status_code == 201, line.text
    confirmed = client.post(
        f"/api/v1/sales/{sale['id']}/confirm",
        headers=write_headers(token),
        json={"paid_amount": paid, "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    return {
        "sale_id": body["id"],
        "sale_no": body["sale_no"],
        "debt_id": body["debt"]["id"],
        "item_id": body["items"][0]["id"],
    }


def _settle(client: TestClient, token: str, method: str, debt: str, amount: str) -> Any:
    settled = client.post(
        "/api/v1/settlements",
        headers=write_headers(token),
        json={
            "direction": "inflow",
            "parts": [{"method": method, "amount": amount}],
            "allocations": [{"debt_id": debt, "amount": amount}],
        },
    )
    assert settled.status_code == 201, settled.text
    return settled.json()


def _narrow_seller(client: TestClient, token: str, company: DemoCompany) -> str:
    """Un vendeur réduit à la grille « base » : sans `debts:read`."""
    from tests.conftest import create_user_with_role

    grid = client.get("/api/v1/roles/abilities", headers=auth_headers(token)).json()
    role_id = next(role["role_id"] for role in grid["roles"] if role["name"] == "vendeur")
    narrowed = client.put(
        f"/api/v1/roles/{role_id}/abilities",
        headers=auth_headers(token),
        json={"abilities": ["base"]},
    )
    assert narrowed.status_code == 200, narrowed.text
    return create_user_with_role(
        client, token, company, role="vendeur", email=f"v-{uuid4().hex[:8]}@lot47.example.com"
    )


def _statement(client: TestClient, token: str, customer: str, **query: str) -> Any:
    return client.get(
        f"/api/v1/analytics/customers/{customer}/statement",
        headers=auth_headers(token),
        params=query,
    )


def _open_balance(client: TestClient, token: str, customer: str) -> Decimal:
    page = client.get(
        f"/api/v1/analytics/customers/{customer}/open-invoices", headers=auth_headers(token)
    )
    assert page.status_code == 200, page.text
    return Decimal(page.json()["balance_total"])


def _check_sums(body: dict[str, Any]) -> None:
    running = Decimal(body["opening_balance"])
    for line in body["lines"]:
        running += Decimal(line["debit"]) - Decimal(line["credit"])
        assert Decimal(line["balance"]) == running, line
        assert Decimal(line["debit"]) == 0 or Decimal(line["credit"]) == 0
    assert Decimal(body["closing_balance"]) == running
    assert running == (
        Decimal(body["opening_balance"])
        + Decimal(body["total_debit"])
        - Decimal(body["total_credit"])
    )


@pytest.fixture
def shop(api_client: TestClient) -> tuple[DemoCompany, str, str, str]:
    company, token = _fresh(api_client)
    return company, token, _product(api_client, token), _customer(api_client, token)


# ------------------------------------------------------------------ relevé


def test_every_kind_of_movement_and_the_closing_balance_equals_the_debts(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    first = _credit_sale(api_client, token, product, customer, "10")  # 10 000 F
    second = _credit_sale(api_client, token, product, customer, "8")  # 8 000 F
    third = _credit_sale(api_client, token, product, customer, "5")  # 5 000 F, annulée
    fourth = _credit_sale(api_client, token, product, customer, "4")  # 4 000 F, abandonnée
    paid = _settle(api_client, token, "cash", first["debt_id"], "3000")
    cancelled = _settle(api_client, token, "wave", first["debt_id"], "2000")
    reversal = api_client.post(
        f"/api/v1/payments/{cancelled['payments'][0]['id']}/cancel",
        headers=write_headers(token),
        json={"reason": "Erreur de saisie"},
    )
    assert reversal.status_code == 201, reversal.text
    returned = api_client.post(
        f"/api/v1/sales/{second['sale_id']}/returns",
        headers=write_headers(token),
        json={"lines": [{"sale_item_id": second["item_id"], "qty": "2"}], "offset_debt": True},
    )
    assert returned.status_code == 201, returned.text
    sale_cancel = api_client.post(
        f"/api/v1/sales/{third['sale_id']}/cancel",
        headers=write_headers(token),
        json={"reason": "Erreur de saisie"},
    )
    assert sale_cancel.status_code == 200, sale_cancel.text
    write_off = api_client.post(
        f"/api/v1/debts/{fourth['debt_id']}/write-off",
        headers=write_headers(token),
        json={"reason": "Client parti, créance jugée irrécouvrable"},
    )
    assert write_off.status_code == 200, write_off.text

    statement = _statement(api_client, token, customer, **{"from": "2020-01-01"})
    assert statement.status_code == 200, statement.text
    body = statement.json()
    kinds = [line["kind"] for line in body["lines"]]
    assert kinds.count("invoice") == 4
    assert {"payment", "payment_cancelled", "offset", "sale_cancelled", "write_off"} <= set(kinds)
    assert body["opening_balance"] == "0.00"
    _check_sums(body)
    # 10 000 − 3 000 (les 2 000 annulés reviennent) + 8 000 − 2 000 de retour = 13 000.
    assert body["closing_balance"] == "13000.00"
    assert Decimal(body["closing_balance"]) == _open_balance(api_client, token, customer)

    payment = next(
        line
        for line in body["lines"]
        if line["kind"] == "payment" and line["settlement_id"] == paid["id"]
    )
    assert payment["receipt_no"] == paid["receipt_no"]
    assert payment["credit"] == "3000.00"
    assert "reçu n° 1" in payment["label"]
    assert next(line for line in body["lines"] if line["kind"] == "write_off")["credit"] == (
        "4000.00"
    )
    assert (
        next(line for line in body["lines"] if line["kind"] == "sale_cancelled")["credit"]
        == "5000.00"
    )


def test_opening_balance_and_period_boundaries(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    sale = _credit_sale(api_client, token, product, customer, "6")
    _settle(api_client, token, "cash", sale["debt_id"], "1000")
    tomorrow = (date.today() + timedelta(days=2)).isoformat()
    later = (date.today() + timedelta(days=5)).isoformat()
    # Période future : tout est avant, le solde au début porte tout, aucune ligne.
    empty = _statement(api_client, token, customer, **{"from": tomorrow, "to": later})
    assert empty.status_code == 200, empty.text
    body = empty.json()
    assert body["lines"] == []
    assert body["opening_balance"] == body["closing_balance"] == "5000.00"
    assert body["total_debit"] == body["total_credit"] == "0.00"
    # Période passée : rien n'est encore arrivé.
    past = _statement(api_client, token, customer, **{"from": "2020-01-01", "to": "2020-01-31"})
    assert past.json()["closing_balance"] == "0.00"
    assert past.json()["lines"] == []


def test_default_period_starts_at_the_oldest_open_invoice(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    _credit_sale(api_client, token, product, customer, "3")
    body = _statement(api_client, token, customer).json()
    assert body["period_from"] <= body["period_to"]
    assert [line["kind"] for line in body["lines"]] == ["invoice"]
    assert body["closing_balance"] == "3000.00"


def test_a_customer_who_never_owed_gets_an_empty_statement(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, _, customer = shop
    body = _statement(api_client, token, customer).json()
    assert body["lines"] == []
    assert body["opening_balance"] == body["closing_balance"] == "0.00"


def test_an_inverted_period_is_refused(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, _, customer = shop
    refused = _statement(api_client, token, customer, **{"from": "2026-12-07", "to": "2026-12-01"})
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == "period_inverted"


def test_statement_pdf_has_the_same_figures(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    sale = _credit_sale(api_client, token, product, customer, "12")
    _settle(api_client, token, "orange_money", sale["debt_id"], "4500")
    document = api_client.get(
        f"/api/v1/analytics/customers/{customer}/statement/pdf",
        headers=auth_headers(token),
    )
    assert document.status_code == 200, document.text
    assert document.headers["content-type"] == "application/pdf"
    assert document.headers["cache-control"] == "no-store"
    assert "Releve-Moussa-Fall" in document.headers["content-disposition"]
    # Une vraie feuille A4 (210 × 297 mm), jamais une bande de ticket.
    sheet = PdfReader(io.BytesIO(document.content)).pages[0].mediabox
    assert abs(float(sheet.width) - 595.28) < 1 and abs(float(sheet.height) - 841.89) < 1
    raw = (
        " ".join(
            page.extract_text() or "" for page in PdfReader(io.BytesIO(document.content)).pages
        )
        .replace(" ", " ")
        .replace("\xa0", " ")
    )
    raw = " ".join(raw.split())
    assert "RELEVÉ DE COMPTE" in raw
    assert "Moussa Fall" in raw
    assert "Solde au début" in raw
    assert f"Facture n° {int(sale['sale_no'].rsplit('-', 1)[-1])}" in raw
    assert "Orange Money" in raw
    assert "12 000 F" in raw and "4 500 F" in raw and "7 500 F" in raw


def test_statement_needs_debts_read(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    company, token, _, customer = shop
    seller = _narrow_seller(api_client, token, company)
    for path in ("statement", "statement/pdf"):
        refused = api_client.get(
            f"/api/v1/analytics/customers/{customer}/{path}", headers=auth_headers(seller)
        )
        assert refused.status_code == 403, refused.text


def test_statement_of_another_company_is_404(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, _, _, customer = shop
    _, other = _fresh(api_client)
    for path in ("statement", "statement/pdf"):
        hidden = api_client.get(
            f"/api/v1/analytics/customers/{customer}/{path}", headers=auth_headers(other)
        )
        assert hidden.status_code == 404, hidden.text


# ------------------------------------------------------------------ relance


def test_a_reminder_is_noted_on_the_sheet_and_in_the_journal(
    api_client: TestClient,
    shop: tuple[DemoCompany, str, str, str],
    session_factory: sessionmaker[Any],
) -> None:
    company, token, product, customer = shop
    _credit_sale(api_client, token, product, customer, "2")
    sheet = api_client.get(f"/api/v1/analytics/customers/{customer}", headers=auth_headers(token))
    assert sheet.json()["last_reminded_at"] is None
    noted = api_client.post(f"/api/v1/customers/{customer}/reminders", headers=auth_headers(token))
    assert noted.status_code == 201, noted.text
    assert noted.json()["last_reminded_at"] is not None
    sheet = api_client.get(f"/api/v1/analytics/customers/{customer}", headers=auth_headers(token))
    assert sheet.json()["last_reminded_at"] == noted.json()["last_reminded_at"]
    listed = api_client.get("/api/v1/analytics/customers", headers=auth_headers(token))
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json()["items"] if item["id"] == customer)
    assert row["last_reminded_at"] == noted.json()["last_reminded_at"]

    ctx = TenantContext.bootstrap(company.company_id)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        by, audits = session.execute(
            text(
                "SELECT c.last_reminded_by, (SELECT count(*) FROM audit_logs a "
                " WHERE a.entity_id = c.id AND a.diff->'after'->>'reminder' = 'whatsapp') "
                "FROM customers c WHERE c.id = :id"
            ),
            {"id": customer},
        ).one()
    assert by == company.manager_id
    assert audits == 1


def test_a_seller_without_debts_read_cannot_note_a_reminder(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    company, token, _, customer = shop
    seller = _narrow_seller(api_client, token, company)
    refused = api_client.post(
        f"/api/v1/customers/{customer}/reminders", headers=auth_headers(seller)
    )
    assert refused.status_code == 403, refused.text


def test_a_reminder_on_another_company_customer_is_404(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, _, _, customer = shop
    _, other = _fresh(api_client)
    hidden = api_client.post(f"/api/v1/customers/{customer}/reminders", headers=auth_headers(other))
    assert hidden.status_code == 404, hidden.text


def test_reminder_date_and_person_go_together_in_the_database(
    shop: tuple[DemoCompany, str, str, str], session_factory: sessionmaker[Any]
) -> None:
    company, _, _, customer = shop
    ctx = TenantContext.bootstrap(company.company_id)
    with (
        pytest.raises(Exception, match="customers_reminder_check"),
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text("UPDATE customers SET last_reminded_at = now() WHERE id = :id"),
            {"id": customer},
        )
