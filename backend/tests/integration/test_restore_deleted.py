"""« Annuler » une suppression (prompt 50, bloc E, ADR 0150).

`POST /api/v1/{categories,customers,suppliers}/{id}/restore` remet une fiche supprimée
logiquement, au même droit que la suppression, dans les 10 minutes, si son nom ou son
code n'a pas été repris ; le journal le raconte.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core import restore
from tests.conftest import (
    DemoCompany,
    _create_demo_company,
    auth_headers,
    login_token,
    write_headers,
)
from tests.integration.test_sales_api import _token_for_role

pytestmark = pytest.mark.integration

KINDS = ["categories", "customers", "suppliers"]


def _fresh(client: TestClient) -> tuple[DemoCompany, str]:
    company = _create_demo_company(f"rst-{uuid4().hex[:8]}")
    return company, login_token(client, company)


def _create(client: TestClient, token: str, kind: str, **fields: Any) -> dict[str, Any]:
    body = {"name": f"Fiche {uuid4().hex[:6]}", **fields}
    response = client.post(f"/api/v1/{kind}", headers=write_headers(token), json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())


def _delete(client: TestClient, token: str, kind: str, entity_id: str) -> None:
    response = client.delete(f"/api/v1/{kind}/{entity_id}", headers=auth_headers(token))
    assert response.status_code == 200, response.text


def _restore(client: TestClient, token: str, kind: str, entity_id: str) -> Any:
    return client.post(f"/api/v1/{kind}/{entity_id}/restore", headers=auth_headers(token))


def _live(client: TestClient, token: str, kind: str, entity_id: str) -> bool:
    return client.get(f"/api/v1/{kind}/{entity_id}", headers=auth_headers(token)).status_code == 200


@pytest.mark.parametrize("kind", KINDS)
def test_undo_puts_the_record_back_and_the_history_says_so(
    api_client: TestClient, kind: str
) -> None:
    _, token = _fresh(api_client)
    record = _create(api_client, token, kind)
    _delete(api_client, token, kind, record["id"])
    assert not _live(api_client, token, kind, record["id"])

    restored = _restore(api_client, token, kind, record["id"])
    assert restored.status_code == 200, restored.text
    assert restored.json()["id"] == record["id"]
    assert _live(api_client, token, kind, record["id"])

    # Second appui : rien ne change, aucune erreur.
    again = _restore(api_client, token, kind, record["id"])
    assert again.status_code == 200, again.text

    history = api_client.get("/api/v1/analytics/history", headers=auth_headers(token)).json()
    phrases = [line["sentence"] for line in history["items"]]
    assert any("a remis" in phrase and record["name"] in phrase for phrase in phrases), phrases
    assert sum("a remis" in phrase for phrase in phrases) == 1, phrases


@pytest.mark.parametrize("kind", KINDS)
def test_refused_after_ten_minutes(
    api_client: TestClient, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _fresh(api_client)
    record = _create(api_client, token, kind)
    _delete(api_client, token, kind, record["id"])
    real_now = restore.now
    monkeypatch.setattr(restore, "now", lambda: real_now() + timedelta(minutes=11))
    refused = _restore(api_client, token, kind, record["id"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "restore_window_closed"
    assert not _live(api_client, token, kind, record["id"])


def test_a_category_name_taken_again_is_refused(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    first = _create(api_client, token, "categories", name="Épices")
    _delete(api_client, token, "categories", first["id"])
    _create(api_client, token, "categories", name="Épices")
    refused = _restore(api_client, token, "categories", first["id"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "restore_conflict"
    assert not _live(api_client, token, "categories", first["id"])


@pytest.mark.parametrize("kind", ["customers", "suppliers"])
def test_a_code_taken_again_is_refused(api_client: TestClient, kind: str) -> None:
    _, token = _fresh(api_client)
    first = _create(api_client, token, kind)
    _delete(api_client, token, kind, first["id"])
    _create(api_client, token, kind, code=first["code"])
    refused = _restore(api_client, token, kind, first["id"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "restore_conflict"


def test_a_sub_category_waits_for_its_parent(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    parent = _create(api_client, token, "categories")
    child = _create(api_client, token, "categories", parent_id=parent["id"])
    _delete(api_client, token, "categories", child["id"])
    _delete(api_client, token, "categories", parent["id"])
    refused = _restore(api_client, token, "categories", child["id"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "category_parent_deleted"
    assert _restore(api_client, token, "categories", parent["id"]).status_code == 200
    assert _restore(api_client, token, "categories", child["id"]).status_code == 200


@pytest.mark.parametrize("kind", KINDS)
def test_same_right_as_deleting(api_client: TestClient, kind: str) -> None:
    company, token = _fresh(api_client)
    record = _create(api_client, token, kind)
    _delete(api_client, token, kind, record["id"])
    seller = _token_for_role(api_client, token, company, "vendeur")
    deleting = api_client.delete(f"/api/v1/{kind}/{uuid4()}", headers=auth_headers(seller))
    undoing = _restore(api_client, seller, kind, record["id"])
    # Même réponse au vendeur pour les deux gestes : refusé (403) ou permis.
    assert (undoing.status_code == 403) == (deleting.status_code == 403), (
        deleting.text,
        undoing.text,
    )


@pytest.mark.parametrize("kind", KINDS)
def test_another_company_gets_404(api_client: TestClient, kind: str) -> None:
    _, token_a = _fresh(api_client)
    _, token_b = _fresh(api_client)
    record = _create(api_client, token_a, kind)
    _delete(api_client, token_a, kind, record["id"])
    response = _restore(api_client, token_b, kind, record["id"])
    assert response.status_code == 404, response.text
    assert not _live(api_client, token_a, kind, record["id"])
