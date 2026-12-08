"""Payer un fournisseur livraison par livraison, sa pièce et son relevé (prompt 47, bloc E ;
ADR 0144).

* `GET /analytics/suppliers/{id}/open-deliveries` : livraisons non soldées (date, articles,
  montant, déjà payé, reste, date promise, retard), les plus en retard d'abord ;
* payer une livraison sur deux, un montant réparti, un ajustement ligne par ligne ; somme
  fausse et trop-payé refusés ;
* pièce `PF-000001` : numéro sans trou (refus rendu, deux paiements simultanés), contenu
  figé, paiement annulé marqué, PDF ticket et A4 relus, liste de la fiche ;
* relevé : chaque type de mouvement, solde de fin = dettes ouvertes, PDF ;
* retard sur la fiche ; droits ; isolation.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core import clock
from app.core.tenancy import TenantContext, tenant_transaction
from tests.conftest import (
    TEST_BASE_URL,
    DemoCompany,
    _create_demo_company,
    auth_headers,
    create_user_with_role,
    login_token,
    write_headers,
)

pytestmark = pytest.mark.integration


def _fresh(client: TestClient) -> tuple[DemoCompany, str]:
    company = _create_demo_company(f"lot-47e-{uuid4().hex[:8]}")
    return company, login_token(client, company)


def _product(client: TestClient, token: str, name: str) -> str:
    created = client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": name, "unit_price": "1500", "default_tax_rate": "0"},
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _supplier(client: TestClient, token: str, name: str = "Grossiste Diop") -> str:
    created = client.post("/api/v1/suppliers", headers=auth_headers(token), json={"name": name})
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _deliver(
    client: TestClient,
    token: str,
    supplier: str,
    lines: list[tuple[str, str, str]],
    *,
    due: date | None = None,
    paid: str | None = None,
) -> str:
    """Une livraison à crédit (« Plus tard », ou « Une partie » si `paid`) ; rend la dette."""
    body: dict[str, Any] = {
        "supplier_id": supplier,
        "lines": [
            {"product_id": product, "qty": qty, "unit_cost": cost} for product, qty, cost in lines
        ],
        "payment_mode": "part" if paid else "later",
    }
    if paid:
        body["paid_amount"] = paid
    if due is not None:
        body["due_date"] = due.isoformat()
    received = client.post("/api/v1/inventory/deliveries", headers=write_headers(token), json=body)
    assert received.status_code == 201, received.text
    return str(received.json()["debt_id"])


def _pay(
    client: TestClient,
    token: str,
    parts: list[tuple[str, str]],
    allocations: list[tuple[str, str]],
) -> Any:
    return client.post(
        "/api/v1/settlements",
        headers=write_headers(token),
        json={
            "direction": "outflow",
            "parts": [{"method": method, "amount": amount} for method, amount in parts],
            "allocations": [{"debt_id": debt, "amount": amount} for debt, amount in allocations],
        },
    )


def _get(client: TestClient, token: str, path: str, **params: str) -> dict[str, Any]:
    response = client.get(f"/api/v1{path}", headers=auth_headers(token), params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _slip(client: TestClient, token: str, settlement_id: str) -> Any:
    return client.get(
        f"/api/v1/settlements/{settlement_id}/payment-slip", headers=auth_headers(token)
    )


def _pdf_text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    raw = " ".join(page.extract_text() or "" for page in reader.pages)
    return " ".join(raw.replace(" ", " ").replace("\xa0", " ").split())


@pytest.fixture
def shop(api_client: TestClient) -> tuple[DemoCompany, str, str, str, str]:
    company, token = _fresh(api_client)
    rice = _product(api_client, token, "Riz brisé")
    oil = _product(api_client, token, "Huile Niinal")
    return company, token, rice, oil, _supplier(api_client, token)


Shop = tuple[DemoCompany, str, str, str, str]


# ------------------------------------------------------------------ livraisons ouvertes


def test_open_deliveries_tell_date_articles_amounts_and_delay(
    api_client: TestClient, shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token, rice, oil, supplier = shop
    today = date.today()
    late = _deliver(
        api_client,
        token,
        supplier,
        [(rice, "10", "1000"), (oil, "5", "1800")],
        due=today + timedelta(days=2),
        paid="5000",
    )
    soon = _deliver(api_client, token, supplier, [(rice, "8", "1000")], due=today + timedelta(20))
    plain = _deliver(api_client, token, supplier, [(oil, "2", "2000")])
    paid_off = _deliver(api_client, token, supplier, [(oil, "1", "2000")])
    assert _pay(api_client, token, [("cash", "2000")], [(paid_off, "2000")]).status_code == 201

    monkeypatch.setattr(clock, "now", lambda: datetime.now(UTC) + timedelta(days=14))
    body = _get(api_client, token, f"/analytics/suppliers/{supplier}/open-deliveries")
    rows = body["items"]
    assert [row["debt_id"] for row in rows] == [late, soon, plain]
    first = rows[0]
    assert first["principal"] == "19000.00"
    assert first["amount_paid"] == "5000.00"
    assert first["balance"] == "14000.00"
    assert first["overdue_days"] == 12
    assert first["product_names"] == ["Riz brisé", "Huile Niinal"]
    assert first["line_count"] == 2
    assert rows[1]["overdue_days"] is None
    assert rows[2]["due_date"] is None
    assert body["balance_total"] == "26000.00"

    sheet = _get(api_client, token, f"/analytics/suppliers/{supplier}")
    assert sheet["overdue_days"] == 12
    listed = _get(api_client, token, "/analytics/suppliers", owing="true")
    assert listed["items"][0]["overdue_days"] == 12


def test_paying_one_delivery_of_two_leaves_the_other(api_client: TestClient, shop: Shop) -> None:
    _, token, rice, oil, supplier = shop
    first = _deliver(api_client, token, supplier, [(rice, "10", "1000")])
    second = _deliver(api_client, token, supplier, [(oil, "3", "2000")])
    paid = _pay(api_client, token, [("cash", "6000")], [(second, "6000")])
    assert paid.status_code == 201, paid.text
    rows = _get(api_client, token, f"/analytics/suppliers/{supplier}/open-deliveries")["items"]
    assert [(row["debt_id"], row["balance"]) for row in rows] == [(first, "10000.00")]


def test_an_amount_spread_and_adjusted_line_by_line(api_client: TestClient, shop: Shop) -> None:
    _, token, rice, oil, supplier = shop
    first = _deliver(api_client, token, supplier, [(rice, "10", "1000")])
    second = _deliver(api_client, token, supplier, [(oil, "5", "2000")])
    paid = _pay(
        api_client,
        token,
        [("cash", "5000"), ("wave", "4000")],
        [(first, "3000"), (second, "6000")],
    )
    assert paid.status_code == 201, paid.text
    rows = _get(api_client, token, f"/analytics/suppliers/{supplier}/open-deliveries")["items"]
    assert {row["debt_id"]: row["balance"] for row in rows} == {
        first: "7000.00",
        second: "4000.00",
    }


def test_a_wrong_sum_or_an_overpayment_is_refused(api_client: TestClient, shop: Shop) -> None:
    _, token, rice, _, supplier = shop
    debt = _deliver(api_client, token, supplier, [(rice, "10", "1000")])
    wrong = _pay(api_client, token, [("cash", "5000")], [(debt, "4000")])
    assert wrong.status_code == 422, wrong.text
    assert wrong.json()["error"]["code"] == "settlement_amount_mismatch"
    over = _pay(api_client, token, [("cash", "12000")], [(debt, "12000")])
    assert over.status_code in (409, 422), over.text
    assert (
        _get(api_client, token, f"/analytics/suppliers/{supplier}/open-deliveries")["balance_total"]
        == "10000.00"
    )


# ------------------------------------------------------------------ pièce PF


def test_each_supplier_payment_gets_the_next_slip_number(
    api_client: TestClient, shop: Shop
) -> None:
    _, token, rice, _, supplier = shop
    debt = _deliver(api_client, token, supplier, [(rice, "10", "1000")])
    first = _pay(api_client, token, [("cash", "3000")], [(debt, "3000")])
    assert first.status_code == 201, first.text
    assert first.json()["receipt_no"] == "PF-000001"
    refused = _pay(api_client, token, [("cash", "90000")], [(debt, "90000")])
    assert refused.status_code in (409, 422), refused.text
    second = _pay(api_client, token, [("wave", "2000")], [(debt, "2000")])
    assert second.json()["receipt_no"] == "PF-000002"
    # Le compteur des clients reste à part : leur premier reçu est RG-000001.
    assert _get(api_client, token, f"/analytics/suppliers/{supplier}/payment-slips")["total"] == 2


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


def test_two_payments_at_once_get_two_numbers_without_a_gap(
    api_client: TestClient, shop: Shop
) -> None:
    _, token, rice, oil, supplier = shop
    other = _supplier(api_client, token, "Sénégal Huiles")
    debt_a = _deliver(api_client, token, supplier, [(rice, "2", "1000")])
    debt_b = _deliver(api_client, token, other, [(oil, "2", "1500")])
    results = _race(
        [
            lambda client: _pay(client, token, [("cash", "2000")], [(debt_a, "2000")]),
            lambda client: _pay(client, token, [("cash", "3000")], [(debt_b, "3000")]),
        ]
    )
    assert [result.status_code for result in results] == [201, 201]
    assert sorted(result.json()["receipt_no"] for result in results) == [
        "PF-000001",
        "PF-000002",
    ]


def test_the_slip_holds_the_deliveries_as_they_were(api_client: TestClient, shop: Shop) -> None:
    _, token, rice, oil, supplier = shop
    older = _deliver(api_client, token, supplier, [(rice, "10", "1000"), (oil, "1", "500")])
    newer = _deliver(api_client, token, supplier, [(oil, "5", "1000")])
    assert _pay(api_client, token, [("cash", "4500")], [(older, "4500")]).status_code == 201
    paid = _pay(
        api_client, token, [("cash", "5000"), ("wave", "3000")], [(older, "6000"), (newer, "2000")]
    )
    assert paid.status_code == 201, paid.text
    slip = _slip(api_client, token, paid.json()["id"])
    assert slip.status_code == 200, slip.text
    body = slip.json()
    assert body["payment_no"] == "PF-000002"
    assert body["supplier"]["name"] == "Grossiste Diop"
    assert body["amount"] == "8000.00"
    assert body["cancelled"] is False
    assert body["paid_by"]
    assert [(p["method"], p["amount"]) for p in body["parts"]] == [
        ("cash", "5000.00"),
        ("wave", "3000.00"),
    ]
    assert [
        (
            line["debt_id"],
            line["product_names"],
            line["principal"],
            line["paid_before"],
            line["paid_now"],
            line["balance_after"],
        )
        for line in body["lines"]
    ] == [
        (older, ["Riz brisé", "Huile Niinal"], "10500.00", "4500.00", "6000.00", "0.00"),
        (newer, ["Huile Niinal"], "5000.00", "0.00", "2000.00", "3000.00"),
    ]
    assert body["lines"][0]["delivered_at"]
    assert body["balance_after"] == "3000.00"

    later = _pay(api_client, token, [("cash", "3000")], [(newer, "3000")])
    assert later.status_code == 201, later.text
    again = _slip(api_client, token, paid.json()["id"]).json()
    assert again["lines"] == body["lines"]
    assert again["balance_after"] == "3000.00"


def test_a_cancelled_payment_keeps_its_slip_marked_cancelled(
    api_client: TestClient, shop: Shop
) -> None:
    _, token, rice, _, supplier = shop
    debt = _deliver(api_client, token, supplier, [(rice, "4", "1000")])
    paid = _pay(api_client, token, [("cash", "4000")], [(debt, "4000")])
    for payment in paid.json()["payments"]:
        cancelled = api_client.post(
            f"/api/v1/payments/{payment['id']}/cancel",
            headers=write_headers(token),
            json={"reason": "Erreur de saisie"},
        )
        assert cancelled.status_code == 201, cancelled.text
    slip = _slip(api_client, token, paid.json()["id"])
    assert slip.json()["cancelled"] is True
    pdf = api_client.get(
        f"/api/v1/settlements/{paid.json()['id']}/payment-slip/pdf",
        headers=auth_headers(token),
        params={"format": "a4"},
    )
    assert pdf.status_code == 200, pdf.text
    assert "ANNULÉ" in _pdf_text(pdf.content)


@pytest.mark.parametrize("fmt", ["ticket", "a4"])
def test_the_slip_pdf_reads_like_the_screen(api_client: TestClient, shop: Shop, fmt: str) -> None:
    _, token, rice, _, supplier = shop
    debt = _deliver(api_client, token, supplier, [(rice, "7", "1000")])
    paid = _pay(api_client, token, [("cash", "2500"), ("orange_money", "2000")], [(debt, "4500")])
    response = api_client.get(
        f"/api/v1/settlements/{paid.json()['id']}/payment-slip/pdf",
        headers=auth_headers(token),
        params={"format": fmt},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert "Paiement-PF-000001" in response.headers["content-disposition"]
    content = _pdf_text(response.content)
    assert "PF-000001" in content
    assert "Grossiste Diop" in content
    assert "Livraison" in content
    assert "Facture" not in content
    assert "4 500 F" in content
    assert "Orange Money" in content
    assert "2 500 F" in content  # reste à payer après ce paiement


def test_the_a4_slip_is_a_full_a4_sheet_marked_when_cancelled(
    api_client: TestClient, shop: Shop
) -> None:
    """Correctif des blocs R et E : `format=a4` donne une vraie feuille A4 (tableau des
    livraisons, total, page numérotée) ; annulée, elle porte « PAIEMENT ANNULÉ »."""
    _, token, rice, oil, supplier = shop
    first = _deliver(api_client, token, supplier, [(rice, "5", "1000")])
    second = _deliver(api_client, token, supplier, [(oil, "2", "1500")])
    paid = _pay(api_client, token, [("cash", "6000")], [(first, "5000"), (second, "1000")])
    assert paid.status_code == 201, paid.text
    url = f"/api/v1/settlements/{paid.json()['id']}/payment-slip/pdf"

    a4 = api_client.get(url, headers=auth_headers(token), params={"format": "a4"})
    assert a4.status_code == 200, a4.text
    page = PdfReader(io.BytesIO(a4.content)).pages[0]
    assert abs(float(page.mediabox.width) - 595.28) < 1
    assert abs(float(page.mediabox.height) - 841.89) < 1
    text = " ".join(_pdf_text(a4.content).split())
    assert "PF-000001" in text
    for header in ("LIVRAISON", "MONTANT", "DÉJÀ PAYÉ", "PAYÉ CE JOUR", "RESTE"):
        assert header in text, header
    assert "Riz brisé" in text and "Huile Niinal" in text
    assert "Montant payé" in text and "6 000 F" in text
    assert "Reste à payer après ce paiement" in text and "2 000 F" in text
    assert "Page 1/1" in text
    assert "ANNULÉ" not in text

    for payment in paid.json()["payments"]:
        cancelled = api_client.post(
            f"/api/v1/payments/{payment['id']}/cancel",
            headers=write_headers(token),
            json={"reason": "Erreur de saisie"},
        )
        assert cancelled.status_code == 201, cancelled.text
    again = api_client.get(url, headers=auth_headers(token), params={"format": "a4"})
    assert again.status_code == 200, again.text
    assert abs(float(PdfReader(io.BytesIO(again.content)).pages[0].mediabox.width) - 595.28) < 1
    assert "PAIEMENT ANNULÉ" in _pdf_text(again.content)


def test_a_customer_receipt_is_not_a_payment_slip(api_client: TestClient, shop: Shop) -> None:
    _, token, rice, _, supplier = shop
    debt = _deliver(api_client, token, supplier, [(rice, "2", "1000")])
    paid = _pay(api_client, token, [("cash", "2000")], [(debt, "2000")]).json()
    # La pièce d'un fournisseur ne se lit pas comme le reçu d'un client, et inversement.
    receipt = api_client.get(
        f"/api/v1/settlements/{paid['id']}/receipt", headers=auth_headers(token)
    )
    assert receipt.status_code == 404


# ------------------------------------------------------------------ relevé


def test_the_statement_matches_the_open_deliveries(
    api_client: TestClient, shop: Shop, session_factory: sessionmaker[Any]
) -> None:
    company, token, rice, oil, supplier = shop
    first = _deliver(api_client, token, supplier, [(rice, "10", "1000")])  # 10 000
    second = _deliver(api_client, token, supplier, [(oil, "4", "2000")])  # 8 000
    paid = _pay(api_client, token, [("cash", "3000")], [(first, "3000")]).json()
    cancelled = _pay(api_client, token, [("wave", "2000")], [(second, "2000")]).json()
    refused = api_client.post(
        f"/api/v1/payments/{cancelled['payments'][0]['id']}/cancel",
        headers=write_headers(token),
        json={"reason": "Erreur de saisie"},
    )
    assert refused.status_code == 201, refused.text
    gift = _deliver(api_client, token, supplier, [(oil, "2", "2000")])  # 4 000
    written = api_client.post(
        f"/api/v1/debts/{gift}/write-off",
        headers=write_headers(token),
        json={"reason": "Remise du grossiste"},
    )
    assert written.status_code == 200, written.text

    body = _get(api_client, token, f"/analytics/suppliers/{supplier}/statement")
    kinds = [line["kind"] for line in body["lines"]]
    assert kinds == [
        "delivery",
        "delivery",
        "payment",
        "payment",
        "payment_cancelled",
        "delivery",
        "write_off",
    ]
    assert body["supplier"]["name"] == "Grossiste Diop"
    assert body["opening_balance"] == "0.00"
    assert body["closing_balance"] == "15000.00"
    open_total = _get(api_client, token, f"/analytics/suppliers/{supplier}/open-deliveries")[
        "balance_total"
    ]
    assert body["closing_balance"] == open_total
    payment_line = body["lines"][2]
    assert payment_line["receipt_no"] == paid["receipt_no"]
    assert payment_line["label"].startswith("Paiement Espèces (livraison du ")
    assert "pièce n° 1" in payment_line["label"]
    assert body["lines"][0]["label"].startswith("Livraison du ")

    pdf = api_client.get(
        f"/api/v1/analytics/suppliers/{supplier}/statement/pdf", headers=auth_headers(token)
    )
    assert pdf.status_code == 200, pdf.text
    content = _pdf_text(pdf.content)
    assert "RELEVÉ FOURNISSEUR" in content
    assert "Grossiste Diop" in content
    assert "15 000 F" in content
    assert "Releve-fournisseur-Grossiste-Diop" in pdf.headers["content-disposition"]
    sheet = PdfReader(io.BytesIO(pdf.content)).pages[0].mediabox
    assert abs(float(sheet.width) - 595.28) < 1 and abs(float(sheet.height) - 841.89) < 1

    ctx = TenantContext.bootstrap(company.company_id)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        owed = session.execute(
            text(
                "SELECT coalesce(sum(balance), 0) FROM debts WHERE supplier_id = :s "
                "AND status IN ('open', 'partially_paid')"
            ),
            {"s": supplier},
        ).scalar_one()
    assert Decimal(body["closing_balance"]) == Decimal(owed)


def test_an_inverted_statement_period_is_refused(api_client: TestClient, shop: Shop) -> None:
    _, token, *_, supplier = shop
    response = api_client.get(
        f"/api/v1/analytics/suppliers/{supplier}/statement",
        headers=auth_headers(token),
        params={"from": "2026-12-07", "to": "2026-12-01"},
    )
    assert response.status_code == 422, response.text


# ------------------------------------------------------------------ droits et isolation


def test_reading_the_supplier_money_needs_the_rights(api_client: TestClient, shop: Shop) -> None:
    company, token, rice, _, supplier = shop
    debt = _deliver(api_client, token, supplier, [(rice, "2", "1000")])
    paid = _pay(api_client, token, [("cash", "2000")], [(debt, "2000")]).json()
    grid = api_client.get("/api/v1/roles/abilities", headers=auth_headers(token)).json()
    role_id = next(role["role_id"] for role in grid["roles"] if role["name"] == "vendeur")
    narrowed = api_client.put(
        f"/api/v1/roles/{role_id}/abilities",
        headers=auth_headers(token),
        json={"abilities": ["base"]},
    )
    assert narrowed.status_code == 200, narrowed.text
    seller = create_user_with_role(
        api_client, token, company, role="vendeur", email=f"v-{uuid4().hex[:8]}@lot47.example.com"
    )
    for path in (
        f"/api/v1/settlements/{paid['id']}/payment-slip",
        f"/api/v1/settlements/{paid['id']}/payment-slip/pdf",
        f"/api/v1/analytics/suppliers/{supplier}/payment-slips",
        f"/api/v1/analytics/suppliers/{supplier}/open-deliveries",
        f"/api/v1/analytics/suppliers/{supplier}/statement",
        f"/api/v1/analytics/suppliers/{supplier}/statement/pdf",
    ):
        refused = api_client.get(path, headers=auth_headers(seller))
        assert refused.status_code == 403, (path, refused.text)
    # Payer un fournisseur demande toujours `payments:update` (ADR 0103).
    other = _deliver(api_client, token, supplier, [(rice, "1", "1000")])
    denied = _pay(api_client, seller, [("cash", "1000")], [(other, "1000")])
    assert denied.status_code == 403, denied.text


def test_another_company_never_sees_the_supplier_money(
    api_client: TestClient, shop: Shop, session_factory: sessionmaker[Any]
) -> None:
    _, token, rice, _, supplier = shop
    company_b, token_b = _fresh(api_client)
    debt = _deliver(api_client, token, supplier, [(rice, "2", "1000")])
    paid = _pay(api_client, token, [("cash", "2000")], [(debt, "2000")]).json()
    for path in (
        f"/api/v1/settlements/{paid['id']}/payment-slip",
        f"/api/v1/settlements/{paid['id']}/payment-slip/pdf",
        f"/api/v1/analytics/suppliers/{supplier}/payment-slips",
        f"/api/v1/analytics/suppliers/{supplier}/open-deliveries",
        f"/api/v1/analytics/suppliers/{supplier}/statement",
        f"/api/v1/analytics/suppliers/{supplier}/statement/pdf",
    ):
        assert api_client.get(path, headers=auth_headers(token_b)).status_code == 404, path
    ctx_b = TenantContext.bootstrap(company_b.company_id)
    with tenant_transaction(ctx_b, session_factory=session_factory) as session:
        seen = session.execute(
            text("SELECT count(*) FROM settlements WHERE receipt_no LIKE 'PF-%'")
        ).scalar_one()
    assert seen == 0
