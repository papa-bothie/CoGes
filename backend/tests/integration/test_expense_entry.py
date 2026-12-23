"""Enregistrer une dépense (prompt 51, bloc D, ADR 0151).

Ce que ces tests tiennent :

* une note facultative de 120 caractères voyage avec la dépense : relue par la fiche,
  « Toutes les dépenses », « Dernières dépenses » et le PDF du comptable ;
* le montant est refusé à zéro, négatif ou au-delà de ce que la colonne tient (422, pas
  500) ; un double appui ne crée qu'une dépense ;
* un type se crée depuis le formulaire, et un nom déjà pris est refusé sans tenir compte
  des accents ni des majuscules ;
* un type reçoit une icône, se cache s'il a des dépenses, se retire s'il n'en a pas, et
  « Annuler » le remet dans les 10 minutes ;
* les types disent combien de dépenses ils ont rangé en 90 jours (les 4 tuiles) ;
* droits et isolation.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.core import restore
from tests.conftest import (
    DemoCompany,
    auth_headers,
    create_user_with_role,
    write_headers,
)

pytestmark = pytest.mark.integration

CATEGORIES = "/api/v1/expense-categories"
EXPENSES = "/api/v1/expenses"


def _category(client: TestClient, token: str, **extra: Any) -> dict[str, Any]:
    created = client.post(
        CATEGORIES,
        headers=auth_headers(token),
        json={"name": f"Charge {uuid4().hex[:8]}", "kind": "variable", **extra},
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


def _expense(
    client: TestClient, token: str, category_id: str, *, key: str | None = None, **extra: Any
) -> Any:
    return client.post(
        EXPENSES,
        headers=write_headers(token, key),
        json={
            "category_id": category_id,
            "label": "Électricité",
            "amount": "15000",
            "spent_at": date.today().isoformat(),
            **extra,
        },
    )


def _listed(client: TestClient, token: str) -> dict[str, dict[str, Any]]:
    response = client.get(f"{CATEGORIES}?page_size=100", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["items"]}


# ------------------------------------------------------------------------- note


def test_a_note_is_saved_and_read_everywhere(api_client: TestClient, alpha_token: str) -> None:
    category = _category(api_client, alpha_token)
    note = f"Facture Senelec novembre {uuid4().hex[:4]}"
    created = _expense(api_client, alpha_token, category["id"], note=f"  {note}  ")
    assert created.status_code == 201, created.text
    assert created.json()["note"] == note

    one = api_client.get(f"{EXPENSES}/{created.json()['id']}", headers=auth_headers(alpha_token))
    assert one.json()["note"] == note

    page = api_client.get(
        f"{EXPENSES}?category_id={category['id']}", headers=auth_headers(alpha_token)
    )
    assert [item["note"] for item in page.json()["items"]] == [note]

    summary = api_client.get(
        "/api/v1/analytics/expenses-summary", headers=auth_headers(alpha_token)
    )
    recent = {row["expense_id"]: row for row in summary.json()["recent"]}
    assert recent[created.json()["id"]]["note"] == note

    today = date.today().isoformat()
    pdf = api_client.get(
        f"/api/v1/analytics/expenses/pdf?from={today}&to={today}",
        headers=auth_headers(alpha_token),
    )
    assert pdf.status_code == 200, pdf.text
    text = "".join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)
    assert note in " ".join(text.split())


def test_a_note_is_optional_and_bounded(api_client: TestClient, alpha_token: str) -> None:
    category = _category(api_client, alpha_token)
    blank = _expense(api_client, alpha_token, category["id"], note="   ")
    assert blank.status_code == 201, blank.text
    assert blank.json()["note"] is None

    absent = _expense(api_client, alpha_token, category["id"])
    assert absent.json()["note"] is None

    too_long = _expense(api_client, alpha_token, category["id"], note="x" * 121)
    assert too_long.status_code == 422, too_long.text


# ---------------------------------------------------------------------- montant


@pytest.mark.parametrize("amount", ["0", "-500", "1000000000000"])
def test_a_wrong_amount_is_refused_clearly(
    api_client: TestClient, alpha_token: str, amount: str
) -> None:
    category = _category(api_client, alpha_token)
    response = _expense(api_client, alpha_token, category["id"], amount=amount)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]


def test_a_double_tap_makes_one_expense(api_client: TestClient, alpha_token: str) -> None:
    category = _category(api_client, alpha_token)
    key = str(uuid4())
    first = _expense(api_client, alpha_token, category["id"], key=key, note="Une fois")
    second = _expense(api_client, alpha_token, category["id"], key=key, note="Une fois")
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    page = api_client.get(
        f"{EXPENSES}?category_id={category['id']}", headers=auth_headers(alpha_token)
    )
    assert page.json()["total"] == 1


# ------------------------------------------------------------------------ types


def test_a_taken_name_is_refused_without_accents_or_capitals(
    api_client: TestClient, alpha_token: str
) -> None:
    marker = uuid4().hex[:6]
    first = api_client.post(
        CATEGORIES,
        headers=auth_headers(alpha_token),
        json={"name": f"Électricité {marker}", "kind": "fixed"},
    )
    assert first.status_code == 201, first.text
    again = api_client.post(
        CATEGORIES,
        headers=auth_headers(alpha_token),
        json={"name": f"ELECTRICITE {marker}", "kind": "fixed"},
    )
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "expense_category_name_taken"


def test_a_type_has_an_icon(api_client: TestClient, alpha_token: str) -> None:
    category = _category(api_client, alpha_token, icon="zap")
    assert category["icon"] == "zap"
    changed = api_client.patch(
        f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token), json={"icon": "truck"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["icon"] == "truck"
    # Banque et nettoyage complètent la grille de quinze icônes (retouche du 23 décembre).
    for key in ("landmark", "sparkles"):
        picked = api_client.patch(
            f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token), json={"icon": key}
        )
        assert picked.status_code == 200, picked.text
        assert picked.json()["icon"] == key
    cleared = api_client.patch(
        f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token), json={"icon": None}
    )
    assert cleared.json()["icon"] is None
    unknown = api_client.patch(
        f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token), json={"icon": "<svg>"}
    )
    assert unknown.status_code == 422, unknown.text


def test_a_type_with_expenses_is_hidden_not_removed(
    api_client: TestClient, alpha_token: str
) -> None:
    category = _category(api_client, alpha_token)
    assert _expense(api_client, alpha_token, category["id"]).status_code == 201

    removed = api_client.delete(f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token))
    assert removed.status_code == 409, removed.text
    assert removed.json()["error"]["code"] == "expense_category_has_expenses"

    hidden = api_client.patch(
        f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token), json={"hidden": True}
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["hidden"] is True
    # Toujours listé (filtres, récapitulatif), marqué caché.
    assert _listed(api_client, alpha_token)[category["id"]]["hidden"] is True

    shown = api_client.patch(
        f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token), json={"hidden": False}
    )
    assert shown.json()["hidden"] is False


def test_an_unused_type_is_removed_then_put_back(api_client: TestClient, alpha_token: str) -> None:
    category = _category(api_client, alpha_token)
    removed = api_client.delete(f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token))
    assert removed.status_code == 200, removed.text
    assert category["id"] not in _listed(api_client, alpha_token)
    # Plus de dépense dans un type retiré.
    assert _expense(api_client, alpha_token, category["id"]).status_code == 404

    back = api_client.post(
        f"{CATEGORIES}/{category['id']}/restore", headers=auth_headers(alpha_token)
    )
    assert back.status_code == 200, back.text
    assert category["id"] in _listed(api_client, alpha_token)
    # Second appui : rien ne change.
    again = api_client.post(
        f"{CATEGORIES}/{category['id']}/restore", headers=auth_headers(alpha_token)
    )
    assert again.status_code == 200, again.text


def test_a_removed_name_can_be_used_again_but_not_restored_over(
    api_client: TestClient, alpha_token: str
) -> None:
    category = _category(api_client, alpha_token)
    api_client.delete(f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token))
    reused = api_client.post(
        CATEGORIES,
        headers=auth_headers(alpha_token),
        json={"name": category["name"], "kind": "fixed"},
    )
    assert reused.status_code == 201, reused.text
    back = api_client.post(
        f"{CATEGORIES}/{category['id']}/restore", headers=auth_headers(alpha_token)
    )
    assert back.status_code == 409, back.text
    assert back.json()["error"]["code"] == "restore_conflict"


def test_restore_is_refused_after_ten_minutes(
    api_client: TestClient, alpha_token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    category = _category(api_client, alpha_token)
    api_client.delete(f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token))
    later = datetime.now(UTC) + timedelta(minutes=11)
    monkeypatch.setattr(restore, "now", lambda: later)
    back = api_client.post(
        f"{CATEGORIES}/{category['id']}/restore", headers=auth_headers(alpha_token)
    )
    assert back.status_code == 409, back.text
    assert back.json()["error"]["code"] == "restore_window_closed"


def test_types_count_their_expenses_over_ninety_days(
    api_client: TestClient, alpha_token: str
) -> None:
    busy = _category(api_client, alpha_token)
    quiet = _category(api_client, alpha_token)
    for _ in range(2):
        assert _expense(api_client, alpha_token, busy["id"]).status_code == 201
    old = (date.today() - timedelta(days=100)).isoformat()
    assert _expense(api_client, alpha_token, quiet["id"], spent_at=old).status_code == 201
    gone = _expense(api_client, alpha_token, quiet["id"]).json()
    api_client.delete(f"{EXPENSES}/{gone['id']}", headers=auth_headers(alpha_token))

    listed = _listed(api_client, alpha_token)
    assert listed[busy["id"]]["uses_90d"] == 2
    assert listed[quiet["id"]]["uses_90d"] == 0
    # Une dépense ancienne ou supprimée suffit : le type se cache, il ne se retire plus.
    assert listed[quiet["id"]]["has_expenses"] is True
    fresh = _category(api_client, alpha_token)
    assert _listed(api_client, alpha_token)[fresh["id"]]["has_expenses"] is False


# ------------------------------------------------------------- droits, isolation


def test_a_salesperson_cannot_manage_types(
    api_client: TestClient, alpha_token: str, company_alpha: DemoCompany
) -> None:
    category = _category(api_client, alpha_token)
    seller = create_user_with_role(
        api_client,
        alpha_token,
        company_alpha,
        role="vendeur",
        email=f"vendeur-{uuid4().hex[:6]}@alpha.example.com",
    )
    for response in (
        api_client.delete(f"{CATEGORIES}/{category['id']}", headers=auth_headers(seller)),
        api_client.post(f"{CATEGORIES}/{category['id']}/restore", headers=auth_headers(seller)),
        api_client.patch(
            f"{CATEGORIES}/{category['id']}", headers=auth_headers(seller), json={"hidden": True}
        ),
    ):
        assert response.status_code == 403, response.text


def test_another_company_type_is_not_found(
    api_client: TestClient, alpha_token: str, beta_token: str
) -> None:
    category = _category(api_client, alpha_token)
    api_client.delete(f"{CATEGORIES}/{category['id']}", headers=auth_headers(alpha_token))
    for response in (
        api_client.delete(f"{CATEGORIES}/{category['id']}", headers=auth_headers(beta_token)),
        api_client.post(f"{CATEGORIES}/{category['id']}/restore", headers=auth_headers(beta_token)),
        api_client.patch(
            f"{CATEGORIES}/{category['id']}",
            headers=auth_headers(beta_token),
            json={"hidden": True},
        ),
    ):
        assert response.status_code == 404, response.text
    assert category["id"] not in _listed(api_client, beta_token)


# ------------------------------------------------------------------- migration


@pytest.fixture
def alembic_config(migrated_database: str) -> Any:
    from alembic.config import Config

    from tests.conftest import BACKEND_ROOT

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    return config


def test_the_revision_goes_down_and_up_with_a_reused_name(
    api_client: TestClient,
    alpha_token: str,
    alembic_config: Any,
    company_alpha: DemoCompany,
    session_factory: Any,
) -> None:
    """Descente en 0061 avec un type retiré dont le nom est repris : l'ancienne contrainte
    unique se repose (le retiré prend un nom marqué), puis la remontée rend les colonnes."""
    from alembic import command
    from sqlalchemy import text

    from app.core.tenancy import TenantContext, tenant_transaction

    gone = _category(api_client, alpha_token)
    api_client.delete(f"{CATEGORIES}/{gone['id']}", headers=auth_headers(alpha_token))
    reused = api_client.post(
        CATEGORIES, headers=auth_headers(alpha_token), json={"name": gone["name"], "kind": "fixed"}
    )
    assert reused.status_code == 201, reused.text

    ctx = TenantContext(company_id=company_alpha.company_id, user_id=company_alpha.manager_id)
    command.downgrade(alembic_config, "0061")
    try:
        with tenant_transaction(ctx, session_factory=session_factory) as session:
            names = dict(
                session.execute(
                    text("SELECT id::text, name FROM expense_categories WHERE id IN (:a, :b)"),
                    {"a": gone["id"], "b": reused.json()["id"]},
                ).all()
            )
    finally:
        command.upgrade(alembic_config, "head")

    assert names[reused.json()["id"]] == gone["name"]
    assert names[gone["id"]].startswith(gone["name"]) and "(retiré" in names[gone["id"]]
    listed = _listed(api_client, alpha_token)
    assert listed[reused.json()["id"]]["hidden"] is False
