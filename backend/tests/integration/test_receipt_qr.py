"""QR code sur le ticket (prompt 51, bloc Q, ADR 0151).

Réglage dans `companies.settings["receipt_qr"]` (sans révision), réservé au gérant
(`company:update`) et audité comme tout réglage. Quatre choix : aucun, WhatsApp (numéro
seul, lien fabriqué par CoGes), Avis Google ou autre lien (`https://` seulement, 300
caractères au plus). Le QR code est **relu** dans les tests par zxing-cpp : il mène bien
au lien. Il s'imprime en bas du ticket, au-dessus du message de bas de ticket.
"""

from __future__ import annotations

import io
import re
from typing import Any
from uuid import uuid4

import pytest
import zxingcpp
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from app.core.tenancy import TenantContext, tenant_transaction
from tests.conftest import (
    DemoCompany,
    _create_demo_company,
    auth_headers,
    create_user_with_role,
    login_token,
    write_headers,
)

pytestmark = pytest.mark.integration

QR = "/api/v1/companies/me/receipt-qr"
PREVIEW = f"{QR}/preview"


@pytest.fixture
def shop(app_bound_to_test_database: None) -> DemoCompany:
    return _create_demo_company(f"qr-{uuid4().hex[:8]}")


@pytest.fixture
def manager(api_client: TestClient, shop: DemoCompany) -> str:
    return login_token(api_client, shop)


def _set(client: TestClient, token: str, qr: Any, footer: str | None = None) -> Any:
    current = client.get("/api/v1/companies/me", headers=auth_headers(token)).json()["settings"]
    body: dict[str, Any] = {"settings": {**current, "receipt_qr": qr}}
    if footer is not None:
        body["receipt_footer"] = footer
    return client.patch("/api/v1/companies/me", headers=auth_headers(token), json=body)


def _decode(png: bytes) -> str:
    with Image.open(io.BytesIO(png)) as image:
        found = zxingcpp.read_barcodes(image.convert("L"))
    assert len(found) == 1, "un seul QR code, lisible"
    assert found[0].format == zxingcpp.BarcodeFormat.QRCode
    assert found[0].ec_level == "M"
    return str(found[0].text)


@pytest.mark.parametrize(
    ("qr", "url"),
    [
        (
            {"kind": "whatsapp", "number": "+221 77 123 45 67", "caption": "Écrivez-nous"},
            "https://wa.me/221771234567",
        ),
        (
            {"kind": "google_review", "url": "https://g.page/r/CbKeurFatou/review"},
            "https://g.page/r/CbKeurFatou/review",
        ),
        (
            {"kind": "link", "url": "https://www.facebook.com/keurfatou?ref=ticket"},
            "https://www.facebook.com/keurfatou?ref=ticket",
        ),
    ],
)
def test_each_choice_leads_to_its_link(
    api_client: TestClient, manager: str, qr: dict[str, str], url: str
) -> None:
    saved = _set(api_client, manager, qr)
    assert saved.status_code == 200, saved.text
    response = api_client.get(QR, headers=auth_headers(manager))
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert _decode(response.content) == url
    # Gardé et revérifié : le même lien répond 304, sans renvoyer l'image.
    etag = response.headers["etag"]
    again = api_client.get(QR, headers={**auth_headers(manager), "If-None-Match": etag})
    assert again.status_code == 304


def test_no_qr_code_is_the_default_and_can_be_chosen(api_client: TestClient, manager: str) -> None:
    missing = api_client.get(QR, headers=auth_headers(manager))
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "receipt_qr_not_set"
    assert (
        _set(api_client, manager, {"kind": "link", "url": "https://exemple.sn"}).status_code == 200
    )
    removed = _set(api_client, manager, {"kind": "none", "url": "https://exemple.sn"})
    assert removed.json()["settings"]["receipt_qr"] == {"kind": "none"}
    assert api_client.get(QR, headers=auth_headers(manager)).status_code == 404


@pytest.mark.parametrize(
    "qr",
    [
        {"kind": "link", "url": "http://exemple.sn"},
        {"kind": "link", "url": "javascript:alert(1)"},
        {"kind": "link", "url": "data:text/html,<script>alert(1)</script>"},
        {"kind": "link", "url": "https://exemple.sn/" + "a" * 290},
        {"kind": "link", "url": "https://exemple.sn/avec espace"},
        {"kind": "link", "url": "https://user:secret@exemple.sn"},
        {"kind": "link", "url": "https://localhost"},
        {"kind": "google_review", "url": ""},
        {"kind": "whatsapp", "number": "12"},
        {"kind": "whatsapp", "number": "77 abc 45 67"},
        {"kind": "whatsapp", "number": "0771234567"},
        {"kind": "link", "url": "https://exemple.sn", "caption": "x" * 41},
        {"kind": "link", "url": "https://exemple.sn", "extra": "?"},
        {"kind": "sms", "number": "221771234567"},
    ],
)
def test_a_bad_setting_is_refused(api_client: TestClient, manager: str, qr: dict[str, str]) -> None:
    refused = _set(api_client, manager, qr)
    assert refused.status_code == 422, refused.text
    assert api_client.get(QR, headers=auth_headers(manager)).status_code == 404


def test_the_preview_draws_without_saving(api_client: TestClient, manager: str) -> None:
    preview = api_client.get(
        PREVIEW,
        headers=auth_headers(manager),
        params={"kind": "whatsapp", "number": "221 76 555 44 33"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.headers["cache-control"] == "no-store"
    assert _decode(preview.content) == "https://wa.me/221765554433"
    bad = api_client.get(
        PREVIEW, headers=auth_headers(manager), params={"kind": "link", "url": "http://x.sn"}
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "invalid_receipt_qr"
    assert api_client.get(QR, headers=auth_headers(manager)).status_code == 404


def _ticket(client: TestClient, token: str) -> tuple[PdfReader, str]:
    product = client.post(
        "/api/v1/products",
        headers=auth_headers(token),
        json={"name": f"Riz {uuid4().hex[:6]}", "unit_price": "1500"},
    ).json()["id"]
    client.post(
        "/api/v1/inventory/movements",
        headers=write_headers(token),
        json={"product_id": product, "type": "initial", "qty_delta": "10", "unit_cost": "900"},
    )
    sale = client.post("/api/v1/sales", headers=write_headers(token), json={}).json()["id"]
    client.post(
        f"/api/v1/sales/{sale}/items",
        headers=write_headers(token),
        json={"product_id": product, "qty": "1"},
    )
    confirmed = client.post(
        f"/api/v1/sales/{sale}/confirm",
        headers=write_headers(token),
        json={"paid_amount": "1500", "method": "cash"},
    )
    assert confirmed.status_code == 200, confirmed.text
    response = client.get(
        f"/api/v1/sales/{sale}/receipt/pdf",
        headers=auth_headers(token),
        params={"format": "ticket"},
    )
    assert response.status_code == 200, response.text
    reader = PdfReader(io.BytesIO(response.content))
    text_content = "\n".join(page.extract_text() for page in reader.pages)
    return reader, re.sub(r"[\u00a0\u202f]", " ", text_content)


def test_the_ticket_prints_the_code_above_the_footer(api_client: TestClient, manager: str) -> None:
    caption = "<b>Avis</b> & merci"
    saved = _set(
        api_client,
        manager,
        {"kind": "google_review", "url": "https://g.page/r/kf/review", "caption": caption},
        footer="Merci et à bientôt",
    )
    assert saved.status_code == 200, saved.text
    reader, content = _ticket(api_client, manager)
    images = [image for page in reader.pages for image in page.images]
    assert len(images) == 1, "le QR code, seule image sans logo"
    assert _decode(images[0].data) == "https://g.page/r/kf/review"
    # La phrase est échappée : imprimée telle quelle, jamais lue comme du balisage.
    assert caption in content
    assert content.index(caption) < content.index("Merci et à bientôt")

    receipt = api_client.get(
        f"/api/v1/sales/{_last_sale(api_client, manager)}/receipt", headers=auth_headers(manager)
    ).json()
    assert receipt["company"]["qr_url"] == "https://g.page/r/kf/review"
    assert receipt["company"]["qr_caption"] == caption


def _last_sale(client: TestClient, token: str) -> str:
    return str(
        client.get("/api/v1/sales", headers=auth_headers(token), params={"page_size": 1}).json()[
            "items"
        ][0]["id"]
    )


def test_without_a_code_the_ticket_has_no_image(api_client: TestClient, manager: str) -> None:
    reader, _ = _ticket(api_client, manager)
    assert sum(len(page.images) for page in reader.pages) == 0


def test_only_the_manager_sets_it_everyone_prints_it(
    api_client: TestClient, manager: str, shop: DemoCompany
) -> None:
    assert (
        _set(api_client, manager, {"kind": "link", "url": "https://exemple.sn"}).status_code == 200
    )
    seller = create_user_with_role(
        api_client, manager, shop, role="vendeur", email=f"v-{uuid4().hex[:8]}@test.sn"
    )
    assert api_client.get(QR, headers=auth_headers(seller)).status_code == 200
    assert (
        api_client.get(
            PREVIEW, headers=auth_headers(seller), params={"kind": "link", "url": "https://a.sn"}
        ).status_code
        == 403
    )
    refused = api_client.patch(
        "/api/v1/companies/me",
        headers=auth_headers(seller),
        json={"settings": {"receipt_qr": {"kind": "none"}}},
    )
    assert refused.status_code == 403


def test_the_change_is_audited(
    api_client: TestClient,
    manager: str,
    shop: DemoCompany,
    session_factory: sessionmaker[Any],
) -> None:
    assert (
        _set(api_client, manager, {"kind": "whatsapp", "number": "221771234567"}).status_code == 200
    )
    ctx = TenantContext.bootstrap(shop.company_id)
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        diffs = (
            session.execute(
                text(
                    "SELECT diff FROM audit_logs WHERE entity_table = 'companies' "
                    "ORDER BY id DESC LIMIT 1"
                )
            )
            .scalars()
            .all()
        )
    assert diffs and "221771234567" in str(diffs[0])


def test_each_company_has_its_own_code(api_client: TestClient, manager: str) -> None:
    other = _create_demo_company(f"qr-b-{uuid4().hex[:8]}")
    other_token = login_token(api_client, other)
    assert (
        _set(api_client, manager, {"kind": "link", "url": "https://a.exemple.sn"}).status_code
        == 200
    )
    assert (
        _set(api_client, other_token, {"kind": "link", "url": "https://b.exemple.sn"}).status_code
        == 200
    )
    assert _decode(api_client.get(QR, headers=auth_headers(manager)).content) == (
        "https://a.exemple.sn"
    )
    assert _decode(api_client.get(QR, headers=auth_headers(other_token)).content) == (
        "https://b.exemple.sn"
    )
