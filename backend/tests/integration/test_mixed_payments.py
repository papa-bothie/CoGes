"""Paiement mixte : plusieurs moyens pour un même règlement (prompt 47, bloc M ; ADR 0141).

Vente :
* `SaleConfirm.payments` : de une à quatre parts, chacune un vrai paiement, dans la même
  transaction ; le reste devient la dette (client exigé) ; l'ancienne forme
  `paid_amount` + `method` marche toujours ; les deux à la fois sont refusées ;
* somme au-delà du total, moyen en double, part nulle, cinq parts : refusés ;
* caisse du jour par moyen exacte ; retour remboursé et correction d'une vente mixte
  (toutes les parts annulées ensemble).

Encaisser et payer (`POST /settlements`) :
* un règlement, plusieurs paiements, un seul `settlement_id` ; les factures se
  remplissent part après part dans l'ordre donné ;
* somme des parts ≠ somme des affectations, personnes mêlées, moyen en double : refusés ;
* paiement fournisseur mixte ; vendeur : encaisser oui, payer un fournisseur non ;
* même clé d'idempotence : un seul règlement ; isolation en base (RLS) et par l'API.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.tenancy import TenantContext, tenant_transaction
from tests.conftest import (
    DemoCompany,
    _create_demo_company,
    auth_headers,
    create_user_with_role,
    login_token,
    read_scalar_in_tenant,
    write_headers,
)

pytestmark = pytest.mark.integration


def _fresh(client: TestClient) -> tuple[DemoCompany, str]:
    company = _create_demo_company(f"lot-47m-{uuid4().hex[:8]}")
    return company, login_token(client, company)


def _product(client: TestClient, token: str, price: str = "2500") -> str:
    created = client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": f"Riz {uuid4().hex[:6]}", "unit_price": price, "default_tax_rate": "0"},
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


def _customer(client: TestClient, token: str) -> str:
    created = client.post(
        "/api/v1/customers", headers=auth_headers(token), json={"name": "Moussa Fall"}
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _supplier(client: TestClient, token: str) -> str:
    created = client.post(
        "/api/v1/suppliers", headers=auth_headers(token), json={"name": "Grossiste Sandaga"}
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _draft(
    client: TestClient, token: str, product: str, qty: str, customer_id: str | None = None
) -> str:
    sale = client.post(
        "/api/v1/sales",
        headers=auth_headers(token),
        json={} if customer_id is None else {"customer_id": customer_id},
    ).json()
    line = client.post(
        f"/api/v1/sales/{sale['id']}/items",
        headers=auth_headers(token),
        json={"product_id": product, "qty": qty},
    )
    assert line.status_code == 201, line.text
    return str(sale["id"])


def _confirm(client: TestClient, token: str, sale_id: str, body: dict[str, Any]) -> Any:
    return client.post(f"/api/v1/sales/{sale_id}/confirm", headers=write_headers(token), json=body)


def _parts(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"method": method, "amount": amount} for method, amount in pairs]


def _by_method(client: TestClient, token: str) -> dict[str, Decimal]:
    response = client.get("/api/v1/analytics/cash", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return {row["method"]: Decimal(row["net"]) for row in response.json()["by_method"]}


def _debt_of(client: TestClient, token: str, sale_id: str) -> dict[str, Any] | None:
    debt: dict[str, Any] | None = client.get(
        f"/api/v1/sales/{sale_id}", headers=auth_headers(token)
    ).json()["debt"]
    return debt


def _credit_sale(
    client: TestClient, token: str, product: str, customer_id: str, qty: str
) -> dict[str, Any]:
    sale_id = _draft(client, token, product, qty, customer_id)
    confirmed = _confirm(client, token, sale_id, {"paid_amount": "0", "method": "cash"})
    assert confirmed.status_code == 200, confirmed.text
    debt = _debt_of(client, token, sale_id)
    assert debt is not None
    return debt


# ----------------------------------------------------------------------- vente


def test_a_mixed_sale_paid_in_full_makes_one_payment_per_method(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    sale_id = _draft(api_client, token, product, "7")  # 17 500 F
    confirmed = _confirm(
        api_client, token, sale_id, {"payments": _parts(("cash", "5000"), ("wave", "12500"))}
    )
    assert confirmed.status_code == 200, confirmed.text
    sale = confirmed.json()
    assert sale["paid_total"] == "17500.00"
    assert sorted((p["method"], p["amount"]) for p in sale["payments"]) == [
        ("cash", "5000.00"),
        ("wave", "12500.00"),
    ]
    assert _debt_of(api_client, token, sale_id) is None
    by_method = _by_method(api_client, token)
    assert by_method["cash"] == Decimal("5000.00")
    assert by_method["wave"] == Decimal("12500.00")


def test_a_mixed_sale_leaves_the_rest_on_credit(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    customer = _customer(api_client, token)
    sale_id = _draft(api_client, token, product, "7", customer)
    confirmed = _confirm(
        api_client,
        token,
        sale_id,
        {"payments": _parts(("cash", "5000"), ("orange_money", "5000"))},
    )
    assert confirmed.status_code == 200, confirmed.text
    debt = _debt_of(api_client, token, sale_id)
    assert debt is not None
    assert debt["balance"] == "7500.00"

    # Sans client, le reste ne peut pas devenir une dette.
    walk_in = _draft(api_client, token, product, "7")
    refused = _confirm(
        api_client, token, walk_in, {"payments": _parts(("cash", "5000"), ("wave", "5000"))}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "customer_required_for_credit"


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"payments": _parts(("cash", "10000"), ("wave", "10000"))}, 409, "overpayment"),
        (
            {"payments": _parts(("cash", "5000"), ("cash", "5000"))},
            422,
            "payment_method_duplicated",
        ),
        ({"payments": _parts(("cash", "0"))}, 422, "validation_failed"),
        (
            {
                "payments": _parts(
                    ("cash", "100"),
                    ("wave", "100"),
                    ("orange_money", "100"),
                    ("card", "100"),
                    ("cheque", "100"),
                )
            },
            422,
            "validation_failed",
        ),
        (
            {"paid_amount": "5000", "method": "cash", "payments": _parts(("wave", "5000"))},
            422,
            "validation_failed",
        ),
    ],
    ids=["somme-trop-forte", "moyen-en-double", "part-nulle", "cinq-parts", "deux-formes"],
)
def test_a_wrong_mix_is_refused_and_nothing_is_written(
    api_client: TestClient, body: dict[str, Any], status: int, code: str
) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    sale_id = _draft(api_client, token, product, "7")
    refused = _confirm(api_client, token, sale_id, body)
    assert refused.status_code == status, refused.text
    assert refused.json()["error"]["code"] == code
    detail = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()
    assert detail["status"] == "draft"
    assert detail["payments"] == []


def test_the_old_form_still_works(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    sale_id = _draft(api_client, token, product, "2")
    confirmed = _confirm(api_client, token, sale_id, {"paid_amount": "5000", "method": "card"})
    assert confirmed.status_code == 200, confirmed.text
    assert [(p["method"], p["amount"]) for p in confirmed.json()["payments"]] == [
        ("card", "5000.00")
    ]


def test_a_mixed_sale_is_refunded_up_to_what_was_paid(api_client: TestClient) -> None:
    """Retour complet d'une vente payée 3 000 + 2 000 F, 5 000 F à crédit : la dette est
    déduite d'abord, puis l'argent versé (les deux parts) est rendu, jamais plus."""
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    customer = _customer(api_client, token)
    sale_id = _draft(api_client, token, product, "4", customer)  # 10 000 F
    confirmed = _confirm(
        api_client, token, sale_id, {"payments": _parts(("cash", "3000"), ("wave", "2000"))}
    )
    assert confirmed.status_code == 200, confirmed.text
    item_id = confirmed.json()["items"][0]["id"]
    returned = api_client.post(
        f"/api/v1/sales/{sale_id}/returns",
        headers=write_headers(token),
        json={"lines": [{"sale_item_id": item_id, "qty": "4"}], "offset_debt": True},
    )
    assert returned.status_code == 201, returned.text
    body = returned.json()
    assert body["total_refund"] == "10000.00"
    assert body["refund_due"] == "5000.00"
    too_much = api_client.post(
        f"/api/v1/sale-returns/{body['id']}/refunds",
        headers=write_headers(token),
        json={"amount": "5001", "method": "cash"},
    )
    assert too_much.status_code in (409, 422), too_much.text
    refunded = api_client.post(
        f"/api/v1/sale-returns/{body['id']}/refunds",
        headers=write_headers(token),
        json={"amount": "5000", "method": "cash"},
    )
    assert refunded.status_code == 200, refunded.text
    assert refunded.json()["refunded_total"] == "10000.00"
    debt = _debt_of(api_client, token, sale_id)
    assert debt is not None and debt["balance"] == "0.00"


def test_correcting_a_mixed_sale_cancels_every_part(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token)
    sale_id = _draft(api_client, token, product, "7")
    confirmed = _confirm(
        api_client, token, sale_id, {"payments": _parts(("cash", "5000"), ("wave", "12500"))}
    )
    assert confirmed.status_code == 200, confirmed.text
    corrected = api_client.post(
        f"/api/v1/sales/{sale_id}/correct", headers=write_headers(token), json={}
    )
    assert corrected.status_code in (200, 201), corrected.text
    by_method = _by_method(api_client, token)
    assert by_method.get("cash", Decimal("0")) == Decimal("0")
    assert by_method.get("wave", Decimal("0")) == Decimal("0")
    payments = api_client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token)).json()[
        "payments"
    ]
    originals = [p for p in payments if p["reversal_of_payment_id"] is None]
    assert len(originals) == 2
    assert all(p["cancelled"] for p in originals)


# ----------------------------------------------------------- encaisser, payer


def _settle(client: TestClient, token: str, body: dict[str, Any], key: str | None = None) -> Any:
    return client.post("/api/v1/settlements", headers=write_headers(token, key), json=body)


def test_a_mixed_collection_is_one_settlement_over_the_chosen_invoices(
    api_client: TestClient,
) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token, price="1000")
    customer = _customer(api_client, token)
    first = _credit_sale(api_client, token, product, customer, "20")
    second = _credit_sale(api_client, token, product, customer, "8")

    settled = _settle(
        api_client,
        token,
        {
            "direction": "inflow",
            "parts": _parts(("cash", "10000"), ("wave", "15000")),
            "allocations": [
                {"debt_id": first["id"], "amount": "20000"},
                {"debt_id": second["id"], "amount": "5000"},
            ],
        },
    )
    assert settled.status_code == 201, settled.text
    body = settled.json()
    assert body["direction"] == "inflow"
    assert body["customer_id"] == customer
    assert body["amount"] == "25000.00"
    parts = {p["method"]: p for p in body["payments"]}
    assert parts["cash"]["amount"] == "10000.00"
    assert [(a["debt_id"], a["amount"]) for a in parts["cash"]["allocations"]] == [
        (first["id"], "10000.00")
    ]
    assert sorted((a["debt_id"], a["amount"]) for a in parts["wave"]["allocations"]) == sorted(
        [(first["id"], "10000.00"), (second["id"], "5000.00")]
    )
    debts = api_client.get(
        "/api/v1/debts", headers=auth_headers(token), params={"customer_id": customer}
    ).json()["items"]
    balances = {d["id"]: d["balance"] for d in debts}
    assert balances[first["id"]] == "0.00"
    assert balances[second["id"]] == "3000.00"


@pytest.mark.parametrize(
    ("parts", "allocated", "code"),
    [
        (_parts(("cash", "6000")), "5000", "settlement_amount_mismatch"),
        (_parts(("cash", "4000")), "5000", "settlement_amount_mismatch"),
        (_parts(("cash", "2000"), ("cash", "3000")), "5000", "payment_method_duplicated"),
    ],
    ids=["trop-percu", "pas-assez", "moyen-en-double"],
)
def test_a_settlement_must_add_up(
    api_client: TestClient, parts: list[dict[str, str]], allocated: str, code: str
) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token, price="1000")
    customer = _customer(api_client, token)
    debt = _credit_sale(api_client, token, product, customer, "8")
    refused = _settle(
        api_client,
        token,
        {
            "direction": "inflow",
            "parts": parts,
            "allocations": [{"debt_id": debt["id"], "amount": allocated}],
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == code


def test_a_settlement_serves_one_person_only(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    product = _product(api_client, token, price="1000")
    moussa = _customer(api_client, token)
    awa = _customer(api_client, token)
    first = _credit_sale(api_client, token, product, moussa, "2")
    second = _credit_sale(api_client, token, product, awa, "2")
    refused = _settle(
        api_client,
        token,
        {
            "direction": "inflow",
            "parts": _parts(("cash", "4000")),
            "allocations": [
                {"debt_id": first["id"], "amount": "2000"},
                {"debt_id": second["id"], "amount": "2000"},
            ],
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == "settlement_mixed_parties"


def test_a_mixed_supplier_payment(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    supplier = _supplier(api_client, token)
    debt = api_client.post(
        "/api/v1/debts",
        headers=write_headers(token),
        json={"party_type": "supplier", "supplier_id": supplier, "principal": "60000"},
    )
    assert debt.status_code == 201, debt.text
    paid = _settle(
        api_client,
        token,
        {
            "direction": "outflow",
            "parts": _parts(("cash", "20000"), ("bank_transfer", "30000")),
            "allocations": [{"debt_id": debt.json()["id"], "amount": "50000"}],
        },
    )
    assert paid.status_code == 201, paid.text
    assert paid.json()["supplier_id"] == supplier
    assert len(paid.json()["payments"]) == 2
    left = api_client.get(f"/api/v1/debts/{debt.json()['id']}", headers=auth_headers(token))
    assert left.json()["balance"] == "10000.00"


def test_a_seller_collects_but_never_pays_a_supplier(api_client: TestClient) -> None:
    company, token = _fresh(api_client)
    product = _product(api_client, token, price="1000")
    customer = _customer(api_client, token)
    supplier = _supplier(api_client, token)
    customer_debt = _credit_sale(api_client, token, product, customer, "3")
    supplier_debt = api_client.post(
        "/api/v1/debts",
        headers=write_headers(token),
        json={"party_type": "supplier", "supplier_id": supplier, "principal": "1000"},
    ).json()
    seller = create_user_with_role(
        api_client, token, company, role="vendeur", email=f"v-{uuid4().hex[:8]}@lot47.example.com"
    )
    # « Encaisser une dette » donné au vendeur (ADR 0099), sans « gérer l'argent ».
    grid = api_client.get("/api/v1/roles/abilities", headers=auth_headers(token)).json()
    role_id = next(role["role_id"] for role in grid["roles"] if role["name"] == "vendeur")
    granted = api_client.put(
        f"/api/v1/roles/{role_id}/abilities",
        headers=auth_headers(token),
        json={"abilities": ["base", "see", "sell", "collect_debt"]},
    )
    assert granted.status_code == 200, granted.text
    collected = _settle(
        api_client,
        seller,
        {
            "direction": "inflow",
            "parts": _parts(("cash", "1000"), ("wave", "2000")),
            "allocations": [{"debt_id": customer_debt["id"], "amount": "3000"}],
        },
    )
    assert collected.status_code == 201, collected.text
    refused = _settle(
        api_client,
        seller,
        {
            "direction": "outflow",
            "parts": _parts(("cash", "1000")),
            "allocations": [{"debt_id": supplier_debt["id"], "amount": "1000"}],
        },
    )
    assert refused.status_code == 403, refused.text


def test_the_same_key_makes_one_settlement(
    api_client: TestClient, session_factory: sessionmaker[Any]
) -> None:
    company, token = _fresh(api_client)
    product = _product(api_client, token, price="1000")
    customer = _customer(api_client, token)
    debt = _credit_sale(api_client, token, product, customer, "5")
    body = {
        "direction": "inflow",
        "parts": _parts(("cash", "2000"), ("wave", "3000")),
        "allocations": [{"debt_id": debt["id"], "amount": "5000"}],
    }
    key = uuid4().hex
    first = _settle(api_client, token, body, key)
    again = _settle(api_client, token, body, key)
    assert first.status_code == 201, first.text
    assert again.status_code == 201, again.text
    assert again.json()["id"] == first.json()["id"]
    count = read_scalar_in_tenant(
        session_factory, company.company_id, "SELECT count(*) FROM settlements"
    )
    assert count == 1
    parts = read_scalar_in_tenant(
        session_factory,
        company.company_id,
        "SELECT count(*) FROM payments WHERE settlement_id = :s",
        {"s": first.json()["id"]},
    )
    assert parts == 2


def test_settlements_stay_in_their_company(
    api_client: TestClient, session_factory: sessionmaker[Any]
) -> None:
    company_a, token_a = _fresh(api_client)
    company_b, token_b = _fresh(api_client)
    product = _product(api_client, token_a, price="1000")
    customer = _customer(api_client, token_a)
    debt = _credit_sale(api_client, token_a, product, customer, "2")
    settled = _settle(
        api_client,
        token_a,
        {
            "direction": "inflow",
            "parts": _parts(("cash", "2000")),
            "allocations": [{"debt_id": debt["id"], "amount": "2000"}],
        },
    )
    assert settled.status_code == 201, settled.text

    # Par la base : B ne voit pas le règlement de A, et ne peut pas en écrire pour A.
    assert (
        read_scalar_in_tenant(
            session_factory,
            company_b.company_id,
            "SELECT count(*) FROM settlements WHERE id = :s",
            {"s": settled.json()["id"]},
        )
        == 0
    )
    ctx_b = TenantContext.bootstrap(company_b.company_id)
    with (
        pytest.raises(Exception, match="row-level security"),
        tenant_transaction(ctx_b, session_factory=session_factory) as session,
    ):
        session.execute(
            text(
                "INSERT INTO settlements (company_id, direction, customer_id, created_by) "
                "VALUES (:company, 'inflow', :customer, :user)"
            ),
            {
                "company": company_a.company_id,
                "customer": UUID(customer),
                "user": uuid4(),
            },
        )

    # Par l'API : la dette de A est introuvable pour B.
    refused = _settle(
        api_client,
        token_b,
        {
            "direction": "inflow",
            "parts": _parts(("cash", "1000")),
            "allocations": [{"debt_id": debt["id"], "amount": "1000"}],
        },
    )
    assert refused.status_code == 404, refused.text
