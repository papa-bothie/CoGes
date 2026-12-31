"""Rapports et saisie par lieu (prompt 49, lot F3, ADR 0149).

L'état du stock en PDF et en Excel se fait pour la boutique, le dépôt ou les deux ; ses
totaux sont ceux de l'écran ; le coût reste au gérant (ADR 0137). Une boutique sans
dépôt garde son document d'avant. L'historique des transferts s'exporte sur une
période. L'import des articles range le stock initial au dépôt par la colonne « Lieu ».
« Nouvel article » trouve les doublons par le code-barres ou le nom normalisé.
"""

from __future__ import annotations

import io
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy.orm import sessionmaker

from app.modules.analytics import documents, reports
from app.modules.products.service import normalized_name
from tests.conftest import DemoCompany, auth_headers, create_user_with_role, write_headers
from tests.integration.billing_harness import set_subscription
from tests.integration.test_stock_locations import (
    _activate,
    _deliver,
    _locations,
    _product,
    _transfer,
    new_business_shop,
)

pytestmark = pytest.mark.usefixtures("app_bound_to_test_database")

TODAY = date.today()
PERIOD = {"from": (TODAY - timedelta(days=1)).isoformat(), "to": TODAY.isoformat()}


@pytest.fixture
def business(
    api_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> tuple[DemoCompany, str]:
    return new_business_shop(api_client, platform_session_factory)


def _text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    text = "\n".join(page.extract_text() for page in reader.pages)
    return text.replace(" ", " ").replace(" ", " ")


def _rows(content: bytes) -> list[list[Any]]:
    sheet = load_workbook(io.BytesIO(content), read_only=True).active
    assert sheet is not None
    return [list(row) for row in sheet.iter_rows(values_only=True)]


def _split(
    client: TestClient, token: str, places: dict[str, str], *, store: str, reserve: str
) -> str:
    """Un article à 600 F : `store` en boutique, `reserve` au dépôt."""
    product_id = _product(client, token, name=f"Huile {uuid4().hex[:6]}")
    total = Decimal(store) + Decimal(reserve)
    response = _deliver(client, token, product_id, str(total), "600", places["reserve"])
    assert response.status_code == 201, response.text
    if Decimal(store):
        moved = _transfer(client, token, places["reserve"], places["store"], product_id, store)
        assert moved.status_code == 201, moved.text
    return product_id


@pytest.fixture
def depot(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> tuple[DemoCompany, str, dict[str, str], str]:
    """Un dépôt actif ; un article 8 en boutique et 30 au dépôt (38 × 600 F)."""
    shop, token = business
    _activate(api_client, token)
    places = _locations(api_client, token)
    product_id = _split(api_client, token, places, store="8", reserve="30")
    return shop, token, places, product_id


def _summary(client: TestClient, token: str, location: str | None) -> dict[str, Any]:
    params = {"location": location} if location else {}
    response = client.get(
        "/api/v1/inventory/stock/summary", params=params, headers=auth_headers(token)
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


# --------------------------------------------------------- état du stock par lieu


@pytest.mark.parametrize(
    ("location", "title", "value"),
    [
        ("store", "État du stock en boutique", "4 800 F"),
        ("reserve", "État du stock au dépôt", "18 000 F"),
        ("all", "État du stock, boutique et dépôt", "22 800 F"),
    ],
)
def test_the_stock_pdf_of_a_place_names_it_and_matches_the_screen(
    api_client: TestClient,
    depot: tuple[DemoCompany, str, dict[str, str], str],
    location: str,
    title: str,
    value: str,
) -> None:
    _, token, _, _ = depot
    response = api_client.get(
        "/api/v1/analytics/stock/pdf", params={"location": location}, headers=auth_headers(token)
    )
    assert response.status_code == 200, response.text
    assert ("boutique" in response.headers["content-disposition"]) == (location != "reserve")
    text = _text(response.content)
    assert title in " ".join(text.split())
    assert value in text, "valeur du lieu = quantité du lieu × coût moyen de l'article"
    screen = _summary(api_client, token, None if location == "all" else location)
    assert Decimal(screen["stock_value"]) == Decimal(value.replace(" F", "").replace(" ", ""))
    if location == "all":
        assert "EN BOUTIQUE" in text.upper() and "AU DÉPÔT" in text.upper(), text
        assert "8 bidons" in text or "8 sacs" in text


def test_the_three_stock_spreadsheets_add_up(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str], str]
) -> None:
    """Boutique + dépôt = Tout, ligne par ligne et en valeur (le propriétaire, point 4)."""
    _, token, _, _ = depot

    def sheet(location: str) -> list[list[Any]]:
        response = api_client.get(
            "/api/v1/analytics/stock/xlsx",
            params={"location": location},
            headers=auth_headers(token),
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/vnd.openxmlformats")
        return _rows(response.content)

    store, reserve, every = sheet("store"), sheet("reserve"), sheet("all")
    assert every[0] == [
        "Article",
        "Catégorie",
        "Unité",
        "En boutique",
        "Au dépôt",
        "Total",
        "Coût moyen",
        "Valeur",
    ]
    assert store[0][3] == reserve[0][3] == "Quantité"
    by_name = {row[0]: row for row in every[1:-1]}
    for row in reserve[1:-1]:
        assert Decimal(str(by_name[row[0]][4])) == Decimal(str(row[3]))
    for row in store[1:-1]:
        assert Decimal(str(by_name[row[0]][3])) == Decimal(str(row[3]))
    totals = [Decimal(str(rows[-1][-1])) for rows in (store, reserve, every)]
    assert totals == [Decimal("4800"), Decimal("18000"), Decimal("22800")]
    assert totals[0] + totals[1] == totals[2]


def test_the_accountant_gets_quantities_and_the_total_only(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str], str]
) -> None:
    shop, token, _, _ = depot
    accountant = create_user_with_role(
        api_client, token, shop, role="comptable", email=f"c-{uuid4().hex[:8]}@t.sn"
    )
    pdf = api_client.get(
        "/api/v1/analytics/stock/pdf",
        params={"location": "reserve"},
        headers=auth_headers(accountant),
    )
    assert pdf.status_code == 200, pdf.text
    text = _text(pdf.content)
    assert "18 000 F" in text, "la valeur totale du lieu reste au comptable"
    assert "600 F" not in text, "aucun coût moyen par article"
    sheet = api_client.get(
        "/api/v1/analytics/stock/xlsx",
        params={"location": "all"},
        headers=auth_headers(accountant),
    )
    assert sheet.status_code == 200, sheet.text
    rows = _rows(sheet.content)
    assert "Coût moyen" not in rows[0] and "Valeur" not in rows[0]
    assert Decimal(str(rows[-1][-1])) == Decimal("22800")


def test_a_shop_without_depot_keeps_its_stock_document(
    api_client: TestClient, alpha_token: str
) -> None:
    """Sans dépôt : « store » rend le document d'avant ; dépôt et « Tout » : 409."""
    before = api_client.get("/api/v1/analytics/stock/pdf", headers=auth_headers(alpha_token))
    same = api_client.get(
        "/api/v1/analytics/stock/pdf",
        params={"location": "store"},
        headers=auth_headers(alpha_token),
    )
    assert before.status_code == same.status_code == 200
    assert _text(before.content).split("Édité le")[0] == _text(same.content).split("Édité le")[0]
    assert "État du stock" in _text(before.content)
    assert "boutique" not in _text(before.content).split("\n")[0:3]
    assert before.headers["content-disposition"] == same.headers["content-disposition"]
    for location in ("reserve", "all"):
        for fmt in ("pdf", "xlsx"):
            refused = api_client.get(
                f"/api/v1/analytics/stock/{fmt}",
                params={"location": location},
                headers=auth_headers(alpha_token),
            )
            assert refused.status_code == 409, refused.text
            assert refused.json()["error"]["code"] == "depot_not_active"


def test_without_a_place_the_report_is_unchanged() -> None:
    """Le document d'avant : même titre, même nom de fichier (pur, sans base)."""
    assert reports.STOCK_PLACE_TITLES.get("", "État du stock") == "État du stock"
    head = reports.Masthead(
        company_name="Keur Fatou",
        address=None,
        phone=None,
        ninea=None,
        rc=None,
        currency="XOF",
        timezone="Africa/Dakar",
        logo_png=None,
        edited_at=reports.clock.now(),
        edited_by="",
        period_from=None,
        period_to=None,
    )
    assert documents.filename("stock", head).startswith("Stock-")
    assert documents.filename("stock", head, place="reserve").startswith("Stock-depot-")


def test_the_queued_stock_pdf_keeps_the_place(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str], str]
) -> None:
    _, token, _, _ = depot
    response = api_client.post(
        "/api/v1/exports/pdf",
        headers=write_headers(token),
        json={"kind": "stock", "location": "reserve"},
    )
    assert response.status_code == 202, response.text
    assert response.json()["params"]["location"] == "reserve"
    wrong = api_client.post(
        "/api/v1/exports/pdf",
        headers=write_headers(token),
        json={"kind": "debts", "location": "reserve"},
    )
    assert wrong.status_code == 422, wrong.text


# ---------------------------------------------------------------- transferts


def test_the_transfer_history_exports_on_a_period(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str], str]
) -> None:
    _, token, places, product_id = depot
    moved = _transfer(api_client, token, places["store"], places["reserve"], product_id, "2")
    assert moved.status_code == 201, moved.text
    pdf = api_client.get(
        "/api/v1/analytics/transfers/pdf", params=PERIOD, headers=auth_headers(token)
    )
    assert pdf.status_code == 200, pdf.text
    text = _text(pdf.content)
    assert "Du dépôt vers la boutique" in text and "De la boutique vers le dépôt" in text
    assert "2 transferts" in text
    # Un montant est un chiffre, une espace, puis F ou FCFA : la boutique de test, au nom
    # tiré au hasard, peut s'appeler « Depot Fb93Fa14 ».
    assert not re.search(r"\d\sF(CFA)?\b", text), "aucun montant dans l'historique"
    sheet = api_client.get(
        "/api/v1/analytics/transfers/xlsx", params=PERIOD, headers=auth_headers(token)
    )
    assert sheet.status_code == 200, sheet.text
    rows = _rows(sheet.content)
    assert rows[0] == ["Date", "Heure", "Sens", "Article", "Quantité", "Unité", "Par", "Note"]
    assert sorted(Decimal(str(row[4])) for row in rows[1:]) == [Decimal("2"), Decimal("8")]

    long_ago = {"from": "2020-01-01", "to": "2020-01-31"}
    empty = api_client.get(
        "/api/v1/analytics/transfers/pdf", params=long_ago, headers=auth_headers(token)
    )
    assert "Aucun transfert sur la période." in _text(empty.content)
    too_long = api_client.get(
        "/api/v1/analytics/transfers/pdf",
        params={"from": "2024-01-01", "to": "2025-06-01"},
        headers=auth_headers(token),
    )
    assert too_long.status_code == 422, too_long.text


def test_the_transfer_history_needs_read_and_export(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str], str]
) -> None:
    shop, token, _, _ = depot
    seller = create_user_with_role(
        api_client, token, shop, role="vendeur", email=f"v-{uuid4().hex[:8]}@t.sn"
    )
    accountant = create_user_with_role(
        api_client, token, shop, role="comptable", email=f"c-{uuid4().hex[:8]}@t.sn"
    )
    for fmt in ("pdf", "xlsx"):
        path = f"/api/v1/analytics/transfers/{fmt}"
        assert api_client.get(path, params=PERIOD, headers=auth_headers(seller)).status_code == 403
        assert (
            api_client.get(path, params=PERIOD, headers=auth_headers(accountant)).status_code == 200
        )


# --------------------------------------------------------------- import « Lieu »


def _import(client: TestClient, token: str, rows: list[str], *, dry_run: bool = False) -> Any:
    header = "Nom;Prix de vente;Unité;Prix d'achat;Stock initial;Lieu"
    content = "\n".join([header, *rows]).encode("utf-8")
    return client.post(
        "/api/v1/imports/products",
        params={"dry_run": "true"} if dry_run else None,
        headers=write_headers(token),
        files={"file": ("import.csv", content, "application/octet-stream")},
    )


def _stock_of(client: TestClient, token: str, name: str) -> dict[str, Decimal]:
    response = client.get(
        "/api/v1/inventory/stock", params={"search": name}, headers=auth_headers(token)
    )
    assert response.status_code == 200, response.text
    line = next(item for item in response.json()["items"] if item["name"] == name)
    return {place["kind"]: Decimal(place["qty_on_hand"]) for place in line["locations"]}


def test_the_import_places_the_opening_stock(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    _activate(api_client, token)
    tag = uuid4().hex[:6]
    response = _import(
        api_client,
        token,
        [
            f"Sucre {tag};800;sac;500;12;Dépôt",
            f"Lait {tag};600;pièce;400;5;",
            f"Thé {tag};300;pièce;200;7;boutique",
            f"Sel {tag};200;sac;100;4;RESERVE",
            f"Café {tag};900;pièce;600;3;au dépôt",
        ],
    )
    assert response.status_code == 201, response.text
    assert _stock_of(api_client, token, f"Sucre {tag}") == {
        "store": Decimal("0"),
        "reserve": Decimal("12"),
    }
    assert _stock_of(api_client, token, f"Lait {tag}")["store"] == Decimal("5")
    assert _stock_of(api_client, token, f"Thé {tag}")["store"] == Decimal("7")
    assert _stock_of(api_client, token, f"Sel {tag}")["reserve"] == Decimal("4")
    assert _stock_of(api_client, token, f"Café {tag}")["reserve"] == Decimal("3")


def test_the_import_refuses_depot_without_one_and_unknown_places(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    platform_session_factory: sessionmaker[Any],
) -> None:
    shop, token = business
    tag = uuid4().hex[:6]
    refused = _import(api_client, token, [f"Sucre {tag};800;sac;500;12;Dépôt"], dry_run=True)
    assert refused.status_code == 200, refused.text
    errors = refused.json()["errors"]
    assert [(e["column"], e["code"]) for e in errors] == [("Lieu", "depot_unavailable")]
    assert "Business" in errors[0]["message"]

    _activate(api_client, token)
    unknown = _import(api_client, token, [f"Sucre {tag};800;sac;500;12;Cave"], dry_run=True)
    assert [e["code"] for e in unknown.json()["errors"]] == ["invalid_place"]

    # Repassée sur Pro avec l'import acquis : le dépôt ne reçoit plus rien.
    set_subscription(
        platform_session_factory, shop.company_id, plan="starter", extra_features='["imports"]'
    )
    pro = _import(api_client, token, [f"Sucre {tag};800;sac;500;12;Dépôt"], dry_run=True)
    assert [e["code"] for e in pro.json()["errors"]] == ["depot_unavailable"]
    fine = _import(api_client, token, [f"Sucre {tag};800;sac;500;12;Boutique"], dry_run=True)
    assert fine.json()["errors"] == []


def _template(client: TestClient, token: str) -> str:
    response = client.get("/api/v1/imports/products/template", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return response.content.decode("utf-8-sig").splitlines()[0]


def test_the_place_column_shows_only_with_a_depot(
    api_client: TestClient, alpha_token: str, business: tuple[DemoCompany, str]
) -> None:
    assert not _template(api_client, alpha_token).endswith(";Lieu")
    _, token = business
    assert not _template(api_client, token).endswith(";Lieu")
    _activate(api_client, token)
    assert _template(api_client, token).endswith(";Coût unitaire;Lieu")
    exported = api_client.get(
        "/api/v1/exports/referentials/products",
        params={"format": "csv"},
        headers=auth_headers(token),
    )
    assert exported.status_code == 200, exported.text
    assert exported.content.decode("utf-8-sig").splitlines()[0].endswith(";Lieu")
    plain = api_client.get(
        "/api/v1/exports/referentials/products",
        params={"format": "csv"},
        headers=auth_headers(alpha_token),
    )
    assert not plain.content.decode("utf-8-sig").splitlines()[0].endswith(";Lieu")


# ------------------------------------------------------------------- doublons


def _ean13(twelve: str) -> str:
    total = sum(int(digit) * (3 if index % 2 else 1) for index, digit in enumerate(twelve))
    return twelve + str((10 - total % 10) % 10)


@pytest.mark.parametrize(
    ("typed", "same"),
    [
        ("riz brise 25kg", True),
        ("RIZ-BRISÉ 25 KG", True),
        ("  Riz  brisé  25 kg ", True),
        ("Riz brisé 5 kg", False),
        ("Riz brisés 25 kg", False),
    ],
)
def test_the_name_rule(typed: str, same: bool) -> None:
    assert (normalized_name(typed) == normalized_name("Riz brisé 25 kg")) is same


def test_lookalikes_by_name_and_barcode_with_places(
    api_client: TestClient, depot: tuple[DemoCompany, str, dict[str, str], str]
) -> None:
    _, token, _, product_id = depot
    name = api_client.get(f"/api/v1/products/{product_id}", headers=auth_headers(token)).json()[
        "name"
    ]
    found = api_client.get(
        "/api/v1/inventory/products/lookalikes",
        params={"name": f"  {name.upper()} "},
        headers=auth_headers(token),
    )
    assert found.status_code == 200, found.text
    items = found.json()["items"]
    assert [item["product_id"] for item in items] == [product_id]
    assert items[0]["same_barcode"] is False
    assert {p["kind"]: Decimal(p["qty_on_hand"]) for p in items[0]["locations"]} == {
        "store": Decimal("8"),
        "reserve": Decimal("30"),
    }

    code = _ean13(f"613{uuid4().int % 10**9:09d}")
    coded = _product(api_client, token, barcode=code)
    by_code = api_client.get(
        "/api/v1/inventory/products/lookalikes",
        params={"name": "Tout autre chose", "barcode": code},
        headers=auth_headers(token),
    ).json()["items"]
    assert [(item["product_id"], item["same_barcode"]) for item in by_code] == [(coded, True)]
    nothing = api_client.get(
        "/api/v1/inventory/products/lookalikes",
        params={"name": "Rien de pareil"},
        headers=auth_headers(token),
    ).json()["items"]
    assert nothing == []


def test_lookalikes_ignore_deleted_and_other_shops(
    api_client: TestClient, alpha_token: str, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    name = f"Savon {uuid4().hex[:6]}"
    other = _product(api_client, alpha_token, name=name)
    assert other
    mine = _product(api_client, token, name=name)
    deleted = api_client.delete(f"/api/v1/products/{mine}", headers=write_headers(token))
    assert deleted.status_code in (200, 204), deleted.text
    found = api_client.get(
        "/api/v1/inventory/products/lookalikes", params={"name": name}, headers=auth_headers(token)
    ).json()["items"]
    assert found == []
