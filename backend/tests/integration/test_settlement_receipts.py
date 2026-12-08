"""Reçu de règlement (prompt 47, bloc R ; ADR 0142).

* chaque encaissement d'un client donne un reçu `RG-000001`, numéroté sans trou par
  entreprise (un refus ne consomme aucun numéro), même à deux en même temps ;
* contenu figé : un autre règlement ensuite ne change pas un reçu déjà émis ;
* encaissement annulé : le reçu reste lisible, marqué annulé ;
* PDF ticket et A4 relus par pypdf ; liste des reçus d'un client ;
* droits (`payments:read`, support en lecture), isolation, lignes figées en base (`CG068`) ;
* un paiement de fournisseur n'a pas de reçu de règlement (il a sa pièce `PF-…`).
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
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
    TEST_BASE_URL,
    DemoCompany,
    _create_demo_company,
    auth_headers,
    login_token,
    write_headers,
)

pytestmark = pytest.mark.integration


def _fresh(client: TestClient) -> tuple[DemoCompany, str]:
    company = _create_demo_company(f"lot-47r-{uuid4().hex[:8]}")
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


def _customer(client: TestClient, token: str, name: str = "Moussa Fall") -> str:
    created = client.post("/api/v1/customers", headers=auth_headers(token), json={"name": name})
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _credit_sale(
    client: TestClient, token: str, product: str, customer: str, qty: str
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
        json={"paid_amount": "0", "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    return {"sale_id": body["id"], "sale_no": body["sale_no"], "debt_id": body["debt"]["id"]}


def _settle(
    client: TestClient,
    token: str,
    parts: list[tuple[str, str]],
    allocations: list[tuple[str, str]],
) -> Any:
    return client.post(
        "/api/v1/settlements",
        headers=write_headers(token),
        json={
            "direction": "inflow",
            "parts": [{"method": method, "amount": amount} for method, amount in parts],
            "allocations": [{"debt_id": debt, "amount": amount} for debt, amount in allocations],
        },
    )


def _receipt(client: TestClient, token: str, settlement_id: str) -> Any:
    return client.get(f"/api/v1/settlements/{settlement_id}/receipt", headers=auth_headers(token))


def _pdf_text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    raw = " ".join(page.extract_text() or "" for page in reader.pages)
    return raw.replace("\u202f", " ").replace("\xa0", " ")


@pytest.fixture
def shop(api_client: TestClient) -> tuple[DemoCompany, str, str, str]:
    company, token = _fresh(api_client)
    return company, token, _product(api_client, token), _customer(api_client, token)


# ------------------------------------------------------------------ numéro


def test_each_collection_gets_the_next_receipt_number(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    debt = _credit_sale(api_client, token, product, customer, "10")["debt_id"]
    first = _settle(api_client, token, [("cash", "3000")], [(debt, "3000")])
    assert first.status_code == 201, first.text
    assert first.json()["receipt_no"] == "RG-000001"
    # Un refus (trop-perçu) ne consomme pas de numéro : le ROLLBACK le rend.
    refused = _settle(api_client, token, [("cash", "9000")], [(debt, "9000")])
    assert refused.status_code in (409, 422), refused.text
    second = _settle(api_client, token, [("wave", "2000")], [(debt, "2000")])
    assert second.status_code == 201, second.text
    assert second.json()["receipt_no"] == "RG-000002"


def _race(calls: list[Callable[[TestClient], Any]]) -> list[Any]:
    from app.main import app

    clients = [TestClient(app, base_url=TEST_BASE_URL) for _ in calls]
    for client in clients:
        client.__enter__()
    try:
        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            return list(pool.map(lambda pair: pair[0](pair[1]), zip(calls, clients, strict=True)))
    finally:
        for client in clients:
            client.__exit__(None, None, None)


def test_two_collections_at_once_get_two_numbers_without_a_gap(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    other = _customer(api_client, token, "Awa Ndiaye")
    debt_a = _credit_sale(api_client, token, product, customer, "2")["debt_id"]
    debt_b = _credit_sale(api_client, token, product, other, "3")["debt_id"]
    results = _race(
        [
            lambda client: _settle(client, token, [("cash", "2000")], [(debt_a, "2000")]),
            lambda client: _settle(client, token, [("cash", "3000")], [(debt_b, "3000")]),
        ]
    )
    assert [result.status_code for result in results] == [201, 201]
    assert sorted(result.json()["receipt_no"] for result in results) == [
        "RG-000001",
        "RG-000002",
    ]


# ------------------------------------------------------------------ contenu


def test_the_receipt_holds_the_invoices_as_they_were(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    older = _credit_sale(api_client, token, product, customer, "10")  # 10 000 F
    newer = _credit_sale(api_client, token, product, customer, "5")  # 5 000 F
    partial = _settle(api_client, token, [("cash", "4000")], [(older["debt_id"], "4000")])
    assert partial.status_code == 201, partial.text

    settled = _settle(
        api_client,
        token,
        [("cash", "5000"), ("wave", "3000")],
        [(older["debt_id"], "6000"), (newer["debt_id"], "2000")],
    )
    assert settled.status_code == 201, settled.text
    receipt = _receipt(api_client, token, settled.json()["id"])
    assert receipt.status_code == 200, receipt.text
    body = receipt.json()
    assert body["receipt_no"] == "RG-000002"
    assert body["customer"]["name"] == "Moussa Fall"
    assert body["amount"] == "8000.00"
    assert body["cancelled"] is False
    assert [(p["method"], p["amount"]) for p in body["parts"]] == [
        ("cash", "5000.00"),
        ("wave", "3000.00"),
    ]
    assert [
        (
            line["sale_no"],
            line["principal"],
            line["paid_before"],
            line["paid_now"],
            line["balance_after"],
        )
        for line in body["lines"]
    ] == [
        (older["sale_no"], "10000.00", "4000.00", "6000.00", "0.00"),
        (newer["sale_no"], "5000.00", "0.00", "2000.00", "3000.00"),
    ]
    assert body["balance_after"] == "3000.00"
    assert body["received_by"]

    # Un autre règlement ensuite : le premier reçu ne bouge pas.
    later = _settle(api_client, token, [("cash", "3000")], [(newer["debt_id"], "3000")])
    assert later.status_code == 201, later.text
    again = _receipt(api_client, token, settled.json()["id"]).json()
    assert again["lines"] == body["lines"]
    assert again["balance_after"] == "3000.00"


def test_a_cancelled_collection_keeps_its_receipt_marked_cancelled(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    debt = _credit_sale(api_client, token, product, customer, "4")["debt_id"]
    settled = _settle(api_client, token, [("cash", "1000"), ("wave", "3000")], [(debt, "4000")])
    assert settled.status_code == 201, settled.text
    for payment in settled.json()["payments"]:
        cancelled = api_client.post(
            f"/api/v1/payments/{payment['id']}/cancel",
            headers=write_headers(token),
            json={"reason": "Erreur de saisie"},
        )
        assert cancelled.status_code == 201, cancelled.text
    receipt = _receipt(api_client, token, settled.json()["id"])
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["cancelled"] is True
    assert all(part["cancelled"] for part in receipt.json()["parts"])
    pdf = api_client.get(
        f"/api/v1/settlements/{settled.json()['id']}/receipt/pdf",
        headers=auth_headers(token),
        params={"format": "a4"},
    )
    assert pdf.status_code == 200, pdf.text
    assert "ANNULÉ" in _pdf_text(pdf.content)


@pytest.mark.parametrize("fmt", ["ticket", "a4"])
def test_the_pdf_reads_like_the_receipt(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str], fmt: str
) -> None:
    _, token, product, customer = shop
    sale = _credit_sale(api_client, token, product, customer, "7")
    settled = _settle(
        api_client, token, [("cash", "2500"), ("orange_money", "2000")], [(sale["debt_id"], "4500")]
    )
    assert settled.status_code == 201, settled.text
    response = api_client.get(
        f"/api/v1/settlements/{settled.json()['id']}/receipt/pdf",
        headers=auth_headers(token),
        params={"format": fmt},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert "Recu" in response.headers["content-disposition"]
    content = _pdf_text(response.content)
    assert "RG-000001" in content or "Reçu n° 1" in content
    assert "Moussa Fall" in content
    assert "4 500 F" in content
    assert "2 500 F" in content
    assert "Orange Money" in content
    assert "2 500 F" in content  # reste dû après ce règlement
    assert str(int(sale["sale_no"].split("-")[-1])) in content


# A4 = 210 × 297 mm en points PDF ; une bande de ticket fait 80 mm de large.
A4_POINTS = (595.28, 841.89)
MM = 72 / 25.4


def _page_size(content: bytes) -> tuple[float, float]:
    page = PdfReader(io.BytesIO(content)).pages[0]
    return float(page.mediabox.width), float(page.mediabox.height)


def test_the_a4_receipt_is_a_full_a4_sheet_not_a_bigger_ticket(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    """Correctif des blocs R et E : `format=a4` donne une vraie feuille A4 au tableau des
    factures, numérotée en bas de page ; `format=ticket` reste une bande de 80 mm."""
    _, token, product, customer = shop
    first = _credit_sale(api_client, token, product, customer, "4")
    second = _credit_sale(api_client, token, product, customer, "3")
    settled = _settle(
        api_client,
        token,
        [("cash", "5000"), ("wave", "2000")],
        [(first["debt_id"], "4000"), (second["debt_id"], "3000")],
    )
    assert settled.status_code == 201, settled.text
    url = f"/api/v1/settlements/{settled.json()['id']}/receipt/pdf"

    a4 = api_client.get(url, headers=auth_headers(token), params={"format": "a4"})
    assert a4.status_code == 200, a4.text
    width, height = _page_size(a4.content)
    assert abs(width - A4_POINTS[0]) < 1 and abs(height - A4_POINTS[1]) < 1, (width, height)
    text = " ".join(_pdf_text(a4.content).split())
    assert "RG-000001" in text
    for header in ("FACTURE", "MONTANT", "DÉJÀ PAYÉ", "PAYÉ CE JOUR", "RESTE"):
        assert header in text, header
    for sale in (first, second):
        assert f"Facture n° {int(sale['sale_no'].split('-')[-1])}" in text
    assert "Montant reçu" in text and "7 000 F" in text
    assert "Espèces" in text and "Wave" in text
    assert "Page 1/1" in text
    assert "ANNULÉ" not in text

    ticket = api_client.get(url, headers=auth_headers(token), params={"format": "ticket"})
    assert ticket.status_code == 200, ticket.text
    assert abs(_page_size(ticket.content)[0] - 80 * MM) < 0.5


def test_the_customer_sheet_lists_its_receipts(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    _, token, product, customer = shop
    debt = _credit_sale(api_client, token, product, customer, "6")["debt_id"]
    for amount in ("1000", "2000"):
        assert _settle(api_client, token, [("cash", amount)], [(debt, amount)]).status_code == 201
    page = api_client.get(
        f"/api/v1/analytics/customers/{customer}/receipts", headers=auth_headers(token)
    )
    assert page.status_code == 200, page.text
    assert [(row["receipt_no"], row["amount"]) for row in page.json()["items"]] == [
        ("RG-000002", "2000.00"),
        ("RG-000001", "1000.00"),
    ]
    assert page.json()["total"] == 2


def test_a_supplier_payment_has_no_settlement_receipt(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    supplier = api_client.post(
        "/api/v1/suppliers", headers=auth_headers(token), json={"name": "Grossiste"}
    ).json()["id"]
    debt = api_client.post(
        "/api/v1/debts",
        headers=write_headers(token),
        json={"party_type": "supplier", "supplier_id": supplier, "principal": "5000"},
    )
    assert debt.status_code == 201, debt.text
    paid = api_client.post(
        "/api/v1/settlements",
        headers=write_headers(token),
        json={
            "direction": "outflow",
            "parts": [{"method": "cash", "amount": "5000"}],
            "allocations": [{"debt_id": debt.json()["id"], "amount": "5000"}],
        },
    )
    assert paid.status_code == 201, paid.text
    # Le fournisseur a sa propre pièce, `PF-…` (bloc E, ADR 0144), pas un reçu `RG-…`.
    assert paid.json()["receipt_no"] == "PF-000001"
    assert _receipt(api_client, token, paid.json()["id"]).status_code == 404


# ------------------------------------------------------------------ droits et isolation


def test_reading_a_receipt_needs_payments_read(
    api_client: TestClient, shop: tuple[DemoCompany, str, str, str]
) -> None:
    company, token, product, customer = shop
    debt = _credit_sale(api_client, token, product, customer, "2")["debt_id"]
    settled = _settle(api_client, token, [("cash", "2000")], [(debt, "2000")]).json()
    grid = api_client.get("/api/v1/roles/abilities", headers=auth_headers(token)).json()
    role_id = next(role["role_id"] for role in grid["roles"] if role["name"] == "vendeur")
    narrowed = api_client.put(
        f"/api/v1/roles/{role_id}/abilities",
        headers=auth_headers(token),
        json={"abilities": ["base"]},
    )
    assert narrowed.status_code == 200, narrowed.text
    from tests.conftest import create_user_with_role

    seller = create_user_with_role(
        api_client, token, company, role="vendeur", email=f"v-{uuid4().hex[:8]}@lot47.example.com"
    )
    for path in (
        f"/api/v1/settlements/{settled['id']}/receipt",
        f"/api/v1/settlements/{settled['id']}/receipt/pdf",
        f"/api/v1/analytics/customers/{customer}/receipts",
    ):
        refused = api_client.get(path, headers=auth_headers(seller))
        assert refused.status_code == 403, (path, refused.text)


def test_another_company_never_sees_a_receipt(
    api_client: TestClient,
    shop: tuple[DemoCompany, str, str, str],
    session_factory: sessionmaker[Any],
) -> None:
    _, token, product, customer = shop
    company_b, token_b = _fresh(api_client)
    debt = _credit_sale(api_client, token, product, customer, "2")["debt_id"]
    settled = _settle(api_client, token, [("cash", "2000")], [(debt, "2000")]).json()
    for path in (
        f"/api/v1/settlements/{settled['id']}/receipt",
        f"/api/v1/settlements/{settled['id']}/receipt/pdf",
        f"/api/v1/analytics/customers/{customer}/receipts",
    ):
        assert api_client.get(path, headers=auth_headers(token_b)).status_code == 404, path
    ctx_b = TenantContext.bootstrap(company_b.company_id)
    with tenant_transaction(ctx_b, session_factory=session_factory) as session:
        seen = session.execute(text("SELECT count(*) FROM settlement_lines")).scalar_one()
    assert seen == 0


def test_receipt_lines_and_number_are_frozen_in_the_database(
    api_client: TestClient,
    shop: tuple[DemoCompany, str, str, str],
    session_factory: sessionmaker[Any],
) -> None:
    company, token, product, customer = shop
    debt = _credit_sale(api_client, token, product, customer, "2")["debt_id"]
    settled = _settle(api_client, token, [("cash", "2000")], [(debt, "2000")]).json()
    ctx = TenantContext.bootstrap(company.company_id)
    for statement in (
        "UPDATE settlement_lines SET paid_now = paid_now WHERE settlement_id = :s",
        "UPDATE settlements SET receipt_no = 'RG-999999' WHERE id = :s",
        "UPDATE settlements SET balance_after = 1 WHERE id = :s",
    ):
        with (
            pytest.raises(Exception, match="never changes"),
            tenant_transaction(ctx, session_factory=session_factory) as session,
        ):
            session.execute(text(statement), {"s": settled["id"]})


@pytest.fixture
def support_client(platform_bound_to_test_database: None) -> Iterator[TestClient]:
    from app.main import app

    with TestClient(app, base_url=TEST_BASE_URL, raise_server_exceptions=False) as test_client:
        yield test_client


def test_the_support_access_reads_a_receipt(
    support_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> None:
    from tests.integration.platform_harness import create_platform_account
    from tests.integration.support_harness import open_support_session

    company, token = _fresh(support_client)
    product = _product(support_client, token)
    customer = _customer(support_client, token)
    debt = _credit_sale(support_client, token, product, customer, "2")["debt_id"]
    settled = _settle(support_client, token, [("cash", "2000")], [(debt, "2000")]).json()
    account = create_platform_account("support")
    _, support = open_support_session(platform_session_factory, company.company_id, account.id)
    for path in (
        f"/api/v1/settlements/{settled['id']}/receipt",
        f"/api/v1/settlements/{settled['id']}/receipt/pdf",
    ):
        response = support_client.get(path, headers=auth_headers(support))
        assert response.status_code == 200, (path, response.text)
    assert Decimal(_receipt(support_client, token, settled["id"]).json()["amount"]) == 2000
