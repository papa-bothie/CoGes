"""TVA ajoutée pour les clients entreprises (prompt 48, bloc V, ADR 0147).

Trois modes (`settings.tax_mode`) : « Pas de TVA », « TVA ajoutée aux prix, pour tous »
(le comportement d'avant, inchangé), « TVA ajoutée seulement pour les clients entreprises ».
Dans le dernier, une vente à un client coché passe « Avec TVA » : le prix affiché est hors
taxe, la TVA de chaque ligne (au franc) s'ajoute, le TTC est encaissé ou devient la dette.
Le serveur recalcule tout et fige le choix, les taux et les montants à la confirmation.
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.core.tenancy import TenantContext, tenant_transaction
from tests.conftest import (
    DemoCompany,
    _create_demo_company,
    auth_headers,
    create_user_with_role,
    lift_user_cap,
    login_token,
    read_scalar_in_tenant,
    write_headers,
)

pytestmark = pytest.mark.integration

D = Decimal


# ------------------------------------------------------------------ préparation


def _shop(
    client: TestClient, mode: str = "business", rate: str = "0.18"
) -> tuple[DemoCompany, str]:
    company = _create_demo_company(f"tva-{uuid4().hex[:8]}")
    token = login_token(client, company)
    _settings(client, token, {"tax_mode": mode, "default_tax_rate": rate})
    return company, token


def _settings(client: TestClient, token: str, settings: dict[str, Any]) -> dict[str, Any]:
    current = client.get("/api/v1/companies/me", headers=auth_headers(token)).json()["settings"]
    response = client.patch(
        "/api/v1/companies/me",
        headers=auth_headers(token),
        json={"settings": {**current, **settings}},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()["settings"]
    return body


def _product(
    client: TestClient, token: str, price: str, rate: str = "0", *, exempt: bool = False
) -> str:
    created = client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={
            "name": f"Article {uuid4().hex[:6]}",
            "unit_price": price,
            "default_tax_rate": rate,
            "tax_exempt": exempt,
        },
    )
    assert created.status_code == 201, created.text
    product_id = str(created.json()["id"])
    stocked = client.post(
        "/api/v1/inventory/movements",
        headers=auth_headers(token),
        json={"product_id": product_id, "type": "initial", "qty_delta": "100", "unit_cost": "100"},
    )
    assert stocked.status_code == 201, stocked.text
    return product_id


def _customer(client: TestClient, token: str, *, vat: bool, **extra: str) -> str:
    created = client.post(
        "/api/v1/customers",
        headers=auth_headers(token),
        json={"name": f"Client {uuid4().hex[:6]}", "vat_liable": vat, **extra},
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _draft(client: TestClient, token: str, customer_id: str | None = None) -> dict[str, Any]:
    created = client.post(
        "/api/v1/sales",
        headers=auth_headers(token),
        json={} if customer_id is None else {"customer_id": customer_id},
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


def _line(
    client: TestClient, token: str, sale_id: str, product_id: str, qty: str = "1", **extra: str
) -> dict[str, Any]:
    added = client.post(
        f"/api/v1/sales/{sale_id}/items",
        headers=auth_headers(token),
        json={"product_id": product_id, "qty": qty},
    )
    assert added.status_code == 201, added.text
    item: dict[str, Any] = added.json()
    if extra:
        changed = client.patch(
            f"/api/v1/sales/{sale_id}/items/{item['id']}", headers=auth_headers(token), json=extra
        )
        assert changed.status_code == 200, changed.text
        item = changed.json()
    return item


def _get(client: TestClient, token: str, sale_id: str) -> dict[str, Any]:
    response = client.get(f"/api/v1/sales/{sale_id}", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _confirm(client: TestClient, token: str, sale_id: str, **body: Any) -> dict[str, Any]:
    response = client.post(
        f"/api/v1/sales/{sale_id}/confirm",
        headers=write_headers(token),
        json=body or {"paid_amount": "0", "method": "cash"},
    )
    assert response.status_code == 200, response.text
    confirmed: dict[str, Any] = response.json()
    return confirmed


def _amounts(sale: dict[str, Any]) -> tuple[D, D, D]:
    """Hors taxe (après remises), TVA, TTC."""
    return (
        D(sale["subtotal"]) - D(sale["discount_total"]),
        D(sale["tax_total"]),
        D(sale["total"]),
    )


# --------------------------------------------------------------- le cas du prompt


def test_a_ticked_customer_pays_the_vat_on_top(api_client: TestClient) -> None:
    """10 000 F HT → 1 800 F de TVA → 11 800 F TTC ; à crédit, la dette est le TTC."""
    _, token = _shop(api_client)
    product = _product(api_client, token, "10000", "0.18")
    customer = _customer(
        api_client, token, vat=True, ninea="0012345 2G3", trade_register="SN-DKR-2024-B-1"
    )
    sale = _draft(api_client, token, customer)
    assert sale["with_vat"] is True
    _line(api_client, token, sale["id"], product)
    draft = _get(api_client, token, sale["id"])
    assert _amounts(draft) == (D("10000"), D("1800"), D("11800"))
    assert draft["tax_breakdown"] == [{"rate": "0.1800", "base": "10000.00", "tax": "1800.00"}]

    confirmed = _confirm(api_client, token, sale["id"])
    assert _amounts(confirmed) == (D("10000"), D("1800"), D("11800"))
    assert confirmed["with_vat"] is True
    assert D(confirmed["debt"]["principal"]) == D("11800")


def test_another_customer_pays_the_shown_price(api_client: TestClient) -> None:
    _, token = _shop(api_client)
    product = _product(api_client, token, "10000", "0.18")
    plain = _customer(api_client, token, vat=False)
    for customer in (plain, None):
        sale = _draft(api_client, token, customer)
        assert sale["with_vat"] is False
        _line(api_client, token, sale["id"], product)
        confirmed = _confirm(api_client, token, sale["id"], paid_amount="10000", method="cash")
        assert _amounts(confirmed) == (D("10000"), D("0"), D("10000"))
        assert confirmed["tax_breakdown"] == []


# --------------------------------------------------------------- lignes et taux


def test_discount_typed_price_exempt_and_two_rates(api_client: TestClient) -> None:
    """Remise : TVA sur le montant après remise. Prix tapé : hors taxe. Exonéré : 0.
    Article à 0 % non exonéré : taux par défaut de la boutique. Deux taux : deux lignes."""
    _, token = _shop(api_client, rate="0.18")
    at_18 = _product(api_client, token, "10000", "0.18")
    at_10 = _product(api_client, token, "5000", "0.10")
    exempt = _product(api_client, token, "2000", "0", exempt=True)
    unset = _product(api_client, token, "1000", "0")
    sale = _draft(api_client, token, _customer(api_client, token, vat=True))
    _line(api_client, token, sale["id"], at_18, discount="1000")  # 9 000 HT → 1 620
    _line(api_client, token, sale["id"], at_10, unit_price="6000")  # 6 000 HT → 600
    _line(api_client, token, sale["id"], exempt)  # 2 000 HT → 0
    _line(api_client, token, sale["id"], unset)  # 1 000 HT → 180 (taux par défaut)

    confirmed = _confirm(api_client, token, sale["id"])
    by_product = {item["product_id"]: item for item in confirmed["items"]}
    assert D(by_product[at_18]["tax_amount"]) == D("1620")
    assert D(by_product[at_10]["tax_amount"]) == D("600")
    assert D(by_product[exempt]["tax_amount"]) == D("0")
    assert D(by_product[unset]["tax_rate"]) == D("0.18")
    assert _amounts(confirmed) == (D("18000"), D("2400"), D("20400"))
    assert confirmed["tax_breakdown"] == [
        {"rate": "0.1000", "base": "6000.00", "tax": "600.00"},
        {"rate": "0.1800", "base": "10000.00", "tax": "1800.00"},
    ]


def test_vat_is_rounded_to_the_franc_on_each_line_and_lines_add_up(
    api_client: TestClient,
) -> None:
    """3 × 111 F à 18 % : 59,94 F ⇒ 60 F. La somme des lignes est le total."""
    _, token = _shop(api_client)
    product = _product(api_client, token, "111", "0.18")
    other = _product(api_client, token, "333", "0.18")
    sale = _draft(api_client, token, _customer(api_client, token, vat=True))
    _line(api_client, token, sale["id"], product, qty="3")
    _line(api_client, token, sale["id"], other, qty="1")  # 59,94 ⇒ 60
    confirmed = _confirm(api_client, token, sale["id"])
    taxes = [D(item["tax_amount"]) for item in confirmed["items"]]
    assert taxes == [D("60"), D("60")]
    assert sum(D(item["line_total"]) for item in confirmed["items"]) == D(confirmed["total"])
    assert D(confirmed["total"]) == D("786")
    assert sum(D(row["tax"]) for row in confirmed["tax_breakdown"]) == D(confirmed["tax_total"])


def test_the_box_on_the_sale_overrides_the_customer_for_this_sale_only(
    api_client: TestClient,
) -> None:
    _, token = _shop(api_client)
    product = _product(api_client, token, "10000", "0.18")
    ticked = _customer(api_client, token, vat=True)
    plain = _customer(api_client, token, vat=False)

    sale = _draft(api_client, token, ticked)
    _line(api_client, token, sale["id"], product)
    unticked = api_client.patch(
        f"/api/v1/sales/{sale['id']}", headers=auth_headers(token), json={"with_vat": False}
    )
    assert unticked.status_code == 200, unticked.text
    assert _amounts(unticked.json())[2] == D("10000")

    # Changer de client recalcule d'après sa fiche.
    switched = api_client.patch(
        f"/api/v1/sales/{sale['id']}", headers=auth_headers(token), json={"customer_id": plain}
    ).json()
    assert switched["with_vat"] is False
    switched = api_client.patch(
        f"/api/v1/sales/{sale['id']}", headers=auth_headers(token), json={"customer_id": ticked}
    ).json()
    assert switched["with_vat"] is True
    assert _amounts(switched)[2] == D("11800")

    # Un client sans la case, coché pour cette vente seulement.
    other = _draft(api_client, token, plain)
    _line(api_client, token, other["id"], product)
    ticked_once = api_client.patch(
        f"/api/v1/sales/{other['id']}", headers=auth_headers(token), json={"with_vat": True}
    ).json()
    assert _amounts(ticked_once)[2] == D("11800")
    customer = api_client.get(f"/api/v1/customers/{plain}", headers=auth_headers(token)).json()
    assert customer["vat_liable"] is False


def test_mixed_payment_and_credit_use_the_total_with_vat(api_client: TestClient) -> None:
    _, token = _shop(api_client)
    product = _product(api_client, token, "10000", "0.18")
    sale = _draft(api_client, token, _customer(api_client, token, vat=True))
    _line(api_client, token, sale["id"], product)
    confirmed = _confirm(
        api_client,
        token,
        sale["id"],
        payments=[{"method": "cash", "amount": "5000"}, {"method": "wave", "amount": "3000"}],
    )
    assert D(confirmed["paid_total"]) == D("8000")
    assert D(confirmed["debt"]["principal"]) == D("3800")


# ------------------------------------------------- retour, correction, devis, figé


def test_a_partial_return_refunds_its_share_of_the_total_with_vat(api_client: TestClient) -> None:
    _, token = _shop(api_client)
    product = _product(api_client, token, "333", "0.18")
    sale = _draft(api_client, token, _customer(api_client, token, vat=True))
    _line(api_client, token, sale["id"], product, qty="3")  # 999 HT, 179,82 ⇒ 180, 1 179
    confirmed = _confirm(api_client, token, sale["id"], paid_amount="1179", method="cash")
    item = confirmed["items"][0]
    assert D(item["line_total"]) == D("1179")

    returned = api_client.post(
        f"/api/v1/sales/{sale['id']}/returns",
        headers=write_headers(token),
        json={"lines": [{"sale_item_id": item["id"], "qty": "1"}]},
    )
    assert returned.status_code == 201, returned.text
    line = returned.json()["items"][0]
    assert D(line["tax_refund"]) == D("60")  # 333 × 18 % = 59,94 ⇒ 60, au franc
    assert D(line["refund_amount"]) == D("393")


def test_a_correction_keeps_the_with_vat_choice(api_client: TestClient) -> None:
    _, token = _shop(api_client)
    product = _product(api_client, token, "10000", "0.18")
    plain = _customer(api_client, token, vat=False)
    sale = _draft(api_client, token, plain)
    _line(api_client, token, sale["id"], product)
    api_client.patch(
        f"/api/v1/sales/{sale['id']}", headers=auth_headers(token), json={"with_vat": True}
    )
    _confirm(api_client, token, sale["id"], paid_amount="11800", method="cash")
    corrected = api_client.post(
        f"/api/v1/sales/{sale['id']}/correct", headers=write_headers(token), json={}
    )
    assert corrected.status_code == 200, corrected.text
    draft = corrected.json()
    assert draft["with_vat"] is True
    assert _amounts(draft)[2] == D("11800")


def test_a_quote_carries_its_choice_into_the_sale(
    api_client: TestClient, owner_engine: Engine
) -> None:
    company, token = _shop(api_client)
    lift_user_cap(owner_engine, company.company_id)  # palier qui a le droit `quotes`
    product = _product(api_client, token, "10000", "0.18")
    customer = _customer(api_client, token, vat=True)
    created = api_client.post(
        "/api/v1/quotes",
        headers=auth_headers(token),
        json={"customer_id": customer, "lines": [{"product_id": product, "qty": "1"}]},
    )
    assert created.status_code == 201, created.text
    quote = created.json()
    assert quote["with_vat"] is True
    assert D(quote["total"]) == D("11800")
    assert quote["tax_breakdown"] == [{"rate": "0.1800", "base": "10000.00", "tax": "1800.00"}]

    unticked = api_client.patch(
        f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token), json={"with_vat": False}
    ).json()
    assert D(unticked["total"]) == D("10000")
    ticked = api_client.patch(
        f"/api/v1/quotes/{quote['id']}", headers=auth_headers(token), json={"with_vat": True}
    ).json()
    assert D(ticked["total"]) == D("11800")

    sent = api_client.post(
        f"/api/v1/quotes/{quote['id']}/status", headers=auth_headers(token), json={"status": "sent"}
    )
    assert sent.status_code == 200, sent.text
    converted = api_client.post(
        f"/api/v1/quotes/{quote['id']}/convert", headers=write_headers(token), json={}
    )
    assert converted.status_code == 200, converted.text
    sale = _get(api_client, token, converted.json()["sale_id"])
    assert sale["with_vat"] is True
    assert _amounts(_confirm(api_client, token, sale["id"]))[2] == D("11800")


def test_a_confirmed_sale_never_changes_afterwards(
    api_client: TestClient, session_factory: sessionmaker[Any]
) -> None:
    company, token = _shop(api_client)
    product = _product(api_client, token, "10000", "0.18")
    customer = _customer(api_client, token, vat=True)
    sale = _draft(api_client, token, customer)
    _line(api_client, token, sale["id"], product)
    before = _confirm(api_client, token, sale["id"])

    api_client.patch(
        f"/api/v1/products/{product}",
        headers=auth_headers(token),
        json={"default_tax_rate": "0.05"},
    )
    api_client.patch(
        f"/api/v1/customers/{customer}", headers=auth_headers(token), json={"vat_liable": False}
    )
    _settings(api_client, token, {"tax_mode": "none"})
    after = _get(api_client, token, sale["id"])
    assert _amounts(after) == _amounts(before)
    assert after["with_vat"] is True

    # En base : « Avec TVA » ne se réécrit pas sur une vente confirmée (CG069).
    ctx = TenantContext(user_id=company.manager_id, company_id=company.company_id)
    with (
        pytest.raises(DBAPIError) as refused,
        tenant_transaction(ctx, session_factory=session_factory) as session,
    ):
        session.execute(
            text("UPDATE sales SET with_vat = false WHERE id = :id"), {"id": sale["id"]}
        )
    assert getattr(refused.value.orig, "sqlstate", None) == "CG069"


# --------------------------------------------------------------- les trois modes


def test_mode_all_is_unchanged_tax_on_top_to_the_cent(api_client: TestClient) -> None:
    """« Pour tous » : le taux de l'article, au centime, à tous ; 0 % reste 0 (non-régression)."""
    _, token = _shop(api_client, mode="all", rate="0.18")
    product = _product(api_client, token, "333", "0.18")
    zero = _product(api_client, token, "1000", "0")
    sale = _draft(api_client, token)
    assert sale["with_vat"] is None
    _line(api_client, token, sale["id"], product)
    _line(api_client, token, sale["id"], zero)
    confirmed = _confirm(api_client, token, sale["id"], paid_amount="1392.94", method="cash")
    taxes = sorted(D(item["tax_amount"]) for item in confirmed["items"])
    assert taxes == [D("0"), D("59.94")]
    refused = api_client.patch(
        f"/api/v1/sales/{_draft(api_client, token)['id']}",
        headers=auth_headers(token),
        json={"with_vat": True},
    )
    assert refused.status_code == 422


def test_mode_none_taxes_nobody(api_client: TestClient) -> None:
    _, token = _shop(api_client, mode="none")
    product = _product(api_client, token, "10000", "0.18")
    sale = _draft(api_client, token, _customer(api_client, token, vat=True))
    _line(api_client, token, sale["id"], product)
    confirmed = _confirm(api_client, token, sale["id"])
    assert _amounts(confirmed) == (D("10000"), D("0"), D("10000"))
    assert confirmed["with_vat"] is None


def test_the_mode_keeps_tax_enabled_in_step(api_client: TestClient) -> None:
    """L'ancienne API ne lit que `tax_enabled` : « entreprises » l'écrit à faux."""
    _, token = _shop(api_client, mode="business")
    for mode, enabled in (("business", False), ("all", True), ("none", False)):
        settings = _settings(api_client, token, {"tax_mode": mode})
        assert settings["tax_enabled"] is enabled
        me = api_client.get("/api/v1/auth/me", headers=auth_headers(token)).json()
        assert me["company"]["tax_mode"] == mode
    bad = api_client.patch(
        "/api/v1/companies/me",
        headers=auth_headers(token),
        json={"settings": {"tax_mode": "sometimes"}},
    )
    assert bad.status_code == 422


# ------------------------------------------------------- fiche client, droits, isolation


def test_the_customer_box_and_numbers_are_audited(
    api_client: TestClient, session_factory: sessionmaker[Any]
) -> None:
    company, token = _shop(api_client)
    customer = _customer(api_client, token, vat=False)
    changed = api_client.patch(
        f"/api/v1/customers/{customer}",
        headers=auth_headers(token),
        json={"vat_liable": True, "ninea": "0012345 2G3", "trade_register": "SN-DKR-B-1"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["ninea"] == "0012345 2G3"
    lines = read_scalar_in_tenant(
        session_factory,
        company.company_id,
        "SELECT count(*) FROM audit_logs WHERE entity_table = 'customers' "
        "AND entity_id = :id AND (diff->'after'->>'vat_liable')::boolean",
        {"id": customer},
    )
    assert lines == 1


def test_only_who_may_update_a_customer_changes_the_box(api_client: TestClient) -> None:
    company, token = _shop(api_client)
    customer = _customer(api_client, token, vat=False)
    accountant = create_user_with_role(
        api_client, token, company, role="comptable", email=f"c-{uuid4().hex[:8]}@test.sn"
    )
    refused = api_client.patch(
        f"/api/v1/customers/{customer}",
        headers=auth_headers(accountant),
        json={"vat_liable": True},
    )
    assert refused.status_code == 403


def test_who_may_create_but_not_update_a_customer_never_ticks_the_box(
    api_client: TestClient, owner_engine: Engine
) -> None:
    """Créer un client oui ; « Facturer avec TVA » non sans `customers:update`."""
    from tests.integration.test_dashboard_rights import _account

    company, token = _shop(api_client)
    lift_user_cap(owner_engine, company.company_id)
    clerk = _account(api_client, token, company, ["customers:read", "customers:create"])
    plain = api_client.post(
        "/api/v1/customers", headers=auth_headers(clerk), json={"name": "Awa Diop"}
    )
    assert plain.status_code == 201, plain.text
    assert plain.json()["vat_liable"] is False
    for extra in ({"vat_liable": True}, {"ninea": "0012345"}, {"trade_register": "SN-1"}):
        refused = api_client.post(
            "/api/v1/customers",
            headers=auth_headers(clerk),
            json={"name": "Entreprise", **extra},
        )
        assert refused.status_code == 403, extra


def test_another_shops_customer_is_never_found(api_client: TestClient) -> None:
    _, token_a = _shop(api_client)
    _, token_b = _shop(api_client)
    customer_b = _customer(api_client, token_b, vat=True, ninea="B-NINEA")
    sale = _draft(api_client, token_a)
    response = api_client.patch(
        f"/api/v1/sales/{sale['id']}",
        headers=auth_headers(token_a),
        json={"customer_id": customer_b},
    )
    assert response.status_code == 404
    assert (
        api_client.get(f"/api/v1/customers/{customer_b}", headers=auth_headers(token_a)).status_code
        == 404
    )


# -------------------------------------------------------------------------- PDF


def test_the_a4_invoice_shows_ht_vat_ttc_and_the_customer_numbers(api_client: TestClient) -> None:
    _, token = _shop(api_client)
    product = _product(api_client, token, "10000", "0.18")
    customer = _customer(
        api_client, token, vat=True, ninea="0012345 2G3", trade_register="SN-DKR-2024-B-1"
    )
    sale = _draft(api_client, token, customer)
    _line(api_client, token, sale["id"], product)
    _confirm(api_client, token, sale["id"])
    for fmt in ("a4", "ticket"):
        response = api_client.get(
            f"/api/v1/sales/{sale['id']}/receipt/pdf",
            headers=auth_headers(token),
            params={"format": fmt},
        )
        assert response.status_code == 200, response.text
        reader = PdfReader(io.BytesIO(response.content))
        content = "\n".join(page.extract_text() for page in reader.pages)
        content = content.replace(" ", " ").replace(" ", " ")
        assert "Total HT" in content, fmt
        assert "TVA (18 %)" in content, fmt
        assert "Total TTC" in content, fmt
        assert "11 800" in content, fmt
        assert "1 800" in content, fmt
        assert "NINEA 0012345 2G3" in content, fmt
        assert "RC SN-DKR-2024-B-1" in content, fmt


def test_the_quote_pdf_shows_ht_vat_ttc(api_client: TestClient, owner_engine: Engine) -> None:
    company, token = _shop(api_client)
    lift_user_cap(owner_engine, company.company_id)
    product = _product(api_client, token, "10000", "0.18")
    quote = api_client.post(
        "/api/v1/quotes",
        headers=auth_headers(token),
        json={
            "customer_id": _customer(api_client, token, vat=True),
            "lines": [{"product_id": product, "qty": "1"}],
        },
    ).json()
    response = api_client.get(f"/api/v1/quotes/{quote['id']}/pdf", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    reader = PdfReader(io.BytesIO(response.content))
    content = "\n".join(page.extract_text() for page in reader.pages)
    content = content.replace(" ", " ").replace(" ", " ")
    assert "Total HT" in content
    assert "TVA (18 %)" in content
    assert "Total TTC" in content
    assert "11 800" in content


# ---------------------------------------------------------------------- révision


def test_revision_0057_round_trip_keeps_every_shop_as_it_was(
    api_client: TestClient,
    session_factory: sessionmaker[Any],
    migrated_database: str,
) -> None:
    """Le mode reprend `tax_enabled` (absent = « pour tous ») ; une vente déjà taxée au
    centime garde sa TVA après descente et remontée. Réversible."""
    from alembic import command

    from tests.integration.test_review_32_rights import _alembic

    taxed, taxed_token = _shop(api_client, mode="all")
    product = _product(api_client, taxed_token, "333", "0.18")
    sale = _draft(api_client, taxed_token)
    _line(api_client, taxed_token, sale["id"], product)
    _confirm(api_client, taxed_token, sale["id"], paid_amount="392.94", method="cash")
    off, _ = _shop(api_client, mode="none")

    config = _alembic(migrated_database)
    command.downgrade(config, "0056")
    try:
        for company in (taxed, off):
            mode = read_scalar_in_tenant(
                session_factory,
                company.company_id,
                "SELECT settings->>'tax_mode' FROM companies WHERE id = :id",
                {"id": company.company_id},
            )
            assert mode is None
    finally:
        command.upgrade(config, "head")

    for company, expected in ((taxed, "all"), (off, "none")):
        mode = read_scalar_in_tenant(
            session_factory,
            company.company_id,
            "SELECT settings->>'tax_mode' FROM companies WHERE id = :id",
            {"id": company.company_id},
        )
        assert mode == expected
    after = _get(api_client, taxed_token, sale["id"])
    assert D(after["tax_total"]) == D("59.94")
    assert D(after["total"]) == D("392.94")
    assert after["with_vat"] is None
