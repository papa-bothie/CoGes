"""Ticket et facture : logo plus grand, Sous-total, TVA et Total toujours (prompt 51, T).

ADR 0151. Le bas d'un ticket ou d'une facture A4 dit toujours, dans cet ordre :
« Sous-total » (hors taxe, avant remise), « Remise » s'il y en a une, la TVA (« TVA » à
0 F quand il n'y en a pas, sinon une ligne par taux), puis le total. La mention « TVA non
applicable » disparaît, du devis aussi. Le logo du ticket prend 60 % de la largeur, 25 mm
de haut au plus, sans jamais être agrandi au-delà de la résolution de l'imprimante.
"""

from __future__ import annotations

import io
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image as PILImage
from pypdf import PdfReader
from sqlalchemy import Engine

from app.core import pdf
from app.modules.sales import documents
from tests.conftest import auth_headers, lift_user_cap
from tests.integration.test_vat_business_customers import (
    _confirm,
    _customer,
    _draft,
    _line,
    _product,
    _shop,
)

pytestmark = pytest.mark.integration

MM = 72 / 25.4


def _text(client: TestClient, token: str, sale_id: str, fmt: str) -> str:
    response = client.get(
        f"/api/v1/sales/{sale_id}/receipt/pdf",
        headers=auth_headers(token),
        params={"format": fmt},
    )
    assert response.status_code == 200, response.text
    reader = PdfReader(io.BytesIO(response.content))
    text = "\n".join(page.extract_text() for page in reader.pages)
    return re.sub(r"[\u00a0\u202f]", " ", text)


def _sale(client: TestClient, token: str, lines: list[tuple[str, dict[str, str]]]) -> str:
    sale = _draft(client, token)
    for product_id, extra in lines:
        _line(client, token, sale["id"], product_id, **extra)
    total = client.get(f"/api/v1/sales/{sale['id']}", headers=auth_headers(token)).json()["total"]
    confirmed: dict[str, Any] = _confirm(
        client, token, sale["id"], paid_amount=total, method="cash"
    )
    return str(confirmed["id"])


def _order(text: str, *words: str) -> None:
    """Les mots se suivent dans le texte, dans cet ordre."""
    position = -1
    for word in words:
        found = text.find(word, position + 1)
        assert found > position, f"« {word} » manque ou n'est pas à sa place :\n{text}"
        position = found


@pytest.mark.parametrize("fmt", ["ticket", "a4"])
def test_a_sale_without_vat_says_vat_0_f(api_client: TestClient, fmt: str) -> None:
    _, token = _shop(api_client, mode="none", rate="0")
    sale_id = _sale(api_client, token, [(_product(api_client, token, "1500"), {"qty": "2"})])
    text = _text(api_client, token, sale_id, fmt)
    _order(text, "Sous-total", "3 000 F", "TVA", "0 F", "TOTAL" if fmt == "ticket" else "Total")
    assert "TVA non applicable" not in text
    assert "Remise" not in text


@pytest.mark.parametrize("fmt", ["ticket", "a4"])
def test_a_discount_comes_between_subtotal_and_vat(api_client: TestClient, fmt: str) -> None:
    _, token = _shop(api_client, mode="none", rate="0")
    product = _product(api_client, token, "1000")
    sale_id = _sale(api_client, token, [(product, {"qty": "2", "discount": "200"})])
    text = _text(api_client, token, sale_id, fmt)
    _order(text, "Sous-total", "2 000 F", "Remise", "-200 F", "TVA", "0 F", "1 800 F")


@pytest.mark.parametrize("fmt", ["ticket", "a4"])
def test_vat_for_everyone_shows_each_rate(api_client: TestClient, fmt: str) -> None:
    _, token = _shop(api_client, mode="all", rate="0.18")
    at_18 = _product(api_client, token, "10000", "0.18")
    at_10 = _product(api_client, token, "5000", "0.10")
    sale_id = _sale(api_client, token, [(at_18, {}), (at_10, {})])
    text = _text(api_client, token, sale_id, fmt)
    _order(text, "Sous-total", "15 000 F", "TVA (10 %)", "500 F", "TVA (18 %)", "1 800 F")
    assert "17 300 F" in text
    assert "TVA non applicable" not in text


def test_a_business_customer_keeps_its_detail(api_client: TestClient) -> None:
    _, token = _shop(api_client, mode="business", rate="0.18")
    product = _product(api_client, token, "10000", "0.18")
    sale = _draft(
        api_client,
        token,
        _customer(api_client, token, vat=True, ninea="0099887", trade_register="SN-DKR-1"),
    )
    _line(api_client, token, sale["id"], product)
    sale_id = str(_confirm(api_client, token, sale["id"])["id"])
    text = _text(api_client, token, sale_id, "a4")
    _order(text, "Sous-total", "10 000 F", "Total HT", "10 000 F", "TVA (18 %)", "1 800 F")
    _order(text, "Total TTC", "11 800 F")
    assert "NINEA 0099887" in text and "RC SN-DKR-1" in text


def test_the_quote_has_the_same_block(api_client: TestClient, owner_engine: Engine) -> None:
    company, token = _shop(api_client, mode="none", rate="0")
    lift_user_cap(owner_engine, company.company_id)  # l'offre qui a les devis
    product = _product(api_client, token, "1500")
    created = api_client.post(
        "/api/v1/quotes",
        headers=auth_headers(token),
        json={"customer_name": "Awa Ndiaye", "lines": [{"product_id": product, "qty": "2"}]},
    )
    assert created.status_code == 201, created.text
    response = api_client.get(
        f"/api/v1/quotes/{created.json()['id']}/pdf", headers=auth_headers(token)
    )
    assert response.status_code == 200, response.text
    text = re.sub(
        r"[\u00a0\u202f]",
        " ",
        "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(response.content)).pages),
    )
    _order(text, "Sous-total", "3 000 F", "TVA", "0 F", "Total")
    assert "TVA non applicable" not in text


# ------------------------------------------------------------------ logo du ticket


def _png(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    PILImage.new("RGB", (width, height), (10, 120, 60)).save(buffer, format="PNG")
    return buffer.getvalue()


def _header_logo(png: bytes) -> Any:
    company = documents.ReceiptCompany.model_construct(name="Keur Fatou", address=None, phone=None)
    return documents.ticket_header(company, png, large_logo=True)[0]


def test_a_wide_logo_takes_60_percent_of_the_ticket() -> None:
    image = _header_logo(_png(512, 128))
    assert abs(image.drawWidth - 48 * MM) < 0.1
    assert abs(image.drawHeight / image.drawWidth - 128 / 512) < 0.001


def test_a_tall_logo_stops_at_25_mm_and_keeps_its_shape() -> None:
    image = _header_logo(_png(256, 512))
    assert abs(image.drawHeight - 25 * MM) < 0.1
    assert abs(image.drawWidth / image.drawHeight - 0.5) < 0.001


def test_the_return_slip_keeps_its_small_logo() -> None:
    company = documents.ReceiptCompany.model_construct(name="Keur Fatou", address=None, phone=None)
    image = documents.ticket_header(company, _png(512, 128))[0]
    assert abs(image.drawWidth - 40 * MM) < 0.1


def test_a_small_logo_is_never_blown_up() -> None:
    """60 px à 203 points par pouce : 7,5 mm, pas 48 mm d'une image floue."""
    image = _header_logo(_png(60, 30))
    assert abs(image.drawWidth - 60 * 72 / pdf.THERMAL_DPI) < 0.1
