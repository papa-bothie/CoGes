"""Inventaire physique (prompt 54, bloc I, ADR 0157).

La base d'abord (SQL brut en `coges_app`) : un seul inventaire ouvert par lieu, un inventaire
fermé ne bouge plus, un comptage passe par une saisie, une correction est exactement l'écart
de sa ligne et ne s'annule pas. Puis l'API : l'écart se mesure à l'heure du comptage (vente
avant, pendant, après), les deux lieux, les catégories, l'import tout ou rien, la validation
atomique et idempotente, l'abandon, les droits, l'offre, les coûts, les documents.
"""

from __future__ import annotations

import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import openpyxl
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import constraint_name, sqlstate
from app.core.tenancy import TenantContext, tenant_transaction
from tests.conftest import (
    DemoCompany,
    auth_headers,
    create_user_with_role,
    login_token,
    role_id,
    write_headers,
)
from tests.helpers.invariants import assert_consistent
from tests.integration.billing_harness import set_subscription
from tests.integration.stock_harness import make_product
from tests.integration.test_stock_locations import (
    _activate,
    _by_kind,
    _deliver,
    _line,
    _locations,
    _product,
    _put,
    _sell,
    _store_and_reserve,
    _transfer,
    alembic_config,
    new_business_shop,
)
from tests.tenancy.harness import Tenant

__all__ = ["alembic_config"]

pytestmark = pytest.mark.usefixtures("app_bound_to_test_database")

API = "/api/v1/stock-counts"


# ------------------------------------------------------------------ outils


@pytest.fixture
def business(
    api_client: TestClient, platform_session_factory: sessionmaker[Any]
) -> tuple[DemoCompany, str]:
    return new_business_shop(api_client, platform_session_factory)


def _stocked(client: TestClient, token: str, qty: str, cost: str = "600", **body: Any) -> str:
    product = _product(client, token, **body)
    delivered = _deliver(client, token, product, qty, cost, None)
    assert delivered.status_code == 201, delivered.text
    return product


def _open(client: TestClient, token: str, **body: Any) -> dict[str, Any]:
    response = client.post(API, headers=auth_headers(token), json=body)
    assert response.status_code == 201, response.text
    opened: dict[str, Any] = response.json()
    return opened


def _enter(client: TestClient, token: str, count: str, product: str, qty: Any, **body: Any) -> Any:
    return client.post(
        f"{API}/{count}/entries",
        headers=auth_headers(token),
        json={"product_id": product, "qty": qty, **body},
    )


def _count_it(
    client: TestClient, token: str, count: str, product: str, qty: Any, **body: Any
) -> dict[str, Any]:
    response = _enter(client, token, count, product, qty, **body)
    assert response.status_code == 201, response.text
    line: dict[str, Any] = response.json()
    return line


def _lines(client: TestClient, token: str, count: str, **params: Any) -> dict[str, Any]:
    response = client.get(f"{API}/{count}/lines", headers=auth_headers(token), params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _validate(
    client: TestClient, token: str, count: str, key: str | None = None, **body: Any
) -> Any:
    return client.post(f"{API}/{count}/validate", headers=write_headers(token, key), json=body)


def _ok(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _error(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    error: dict[str, Any] = response.json()["error"]
    assert error["code"] == code
    return error


def _on_hand(client: TestClient, token: str, product: str) -> Decimal:
    return Decimal(_line(client, token, product)["qty_on_hand"])


def _corrections(owner_engine: Engine, shop: DemoCompany) -> list[Any]:
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(shop.company_id)}
        )
        return list(
            connection.execute(
                text(
                    "SELECT product_id::text, qty_delta, unit_cost, cost_unknown, type::text, "
                    "reason_code::text, note FROM inventory_movements "
                    "WHERE ref_type = 'stock_count_line' ORDER BY qty_delta"
                )
            )
        )


def _sheet(client: TestClient, token: str, count: str) -> openpyxl.Workbook:
    response = client.get(f"{API}/{count}/sheet/xlsx", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return openpyxl.load_workbook(io.BytesIO(response.content))


def _fill(book: openpyxl.Workbook, counted: dict[str, Any]) -> bytes:
    """Remplit « Compté » par nom d'article, comme la personne qui compte."""
    sheet = book.active
    assert sheet is not None
    headers = [cell.value for cell in sheet[1]]
    name, target = headers.index("Article"), headers.index("Compté")
    for row in sheet.iter_rows(min_row=2):
        if row[name].value in counted:
            row[target].value = counted[row[name].value]
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _import(client: TestClient, token: str, count: str, content: bytes, **params: Any) -> Any:
    return client.post(
        f"{API}/{count}/import",
        headers=auth_headers(token),
        params=params,
        files={"file": ("feuille.xlsx", content, "application/octet-stream")},
    )


def _pdf_text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    return " ".join(" ".join(page.extract_text() for page in reader.pages).split())


# ------------------------------------------------------------------ la base


class _Raw:
    """Un inventaire écrit en SQL brut : 10 en boutique, compté `qty`."""

    def __init__(self, session: Session, tenant: Tenant) -> None:
        self.session, self.tenant = session, tenant
        self.store, self.reserve = _store_and_reserve(session, tenant.company_id)
        self.product = make_product(session, tenant)
        _put(session, tenant, self.product, self.store, "10", "500")
        # Le harnais partage ses entreprises : aucun inventaire ouvert ne doit rester.
        self.count = self.open()
        self.line = self.add_line(self.product, self.store)

    def one(self, sql: str, **values: Any) -> Any:
        return self.session.execute(
            text(sql),
            {"c": self.tenant.company_id, "u": self.tenant.user_id, **values},
        )

    def open(self) -> UUID:
        return UUID(
            str(
                self.one(
                    "INSERT INTO stock_counts (company_id, count_no, store_location_id, opened_by)"
                    " VALUES (:c, :n, :s, :u) RETURNING id",
                    n=f"INV-{uuid4().hex[:8]}",
                    s=self.store,
                ).scalar_one()
            )
        )

    def add_line(self, product: UUID, location: UUID) -> UUID:
        return UUID(
            str(
                self.one(
                    "INSERT INTO stock_count_lines (company_id, count_id, product_id, location_id)"
                    " VALUES (:c, :k, :p, :l) RETURNING id",
                    k=self.count,
                    p=product,
                    l=location,
                ).scalar_one()
            )
        )

    def enter(self, qty: str | None) -> None:
        self.one(
            "INSERT INTO stock_count_entries (company_id, line_id, qty, source, created_by) "
            "VALUES (:c, :l, :q, 'manual', :u)",
            l=self.line,
            q=qty,
        )

    def freeze(self, expected: str) -> None:
        self.one(
            "UPDATE stock_count_lines SET expected_qty = :e WHERE id = :l", e=expected, l=self.line
        )

    def correct(self, qty: str, *, reason: str = "count_error", place: UUID | None = None) -> None:
        self.one(
            "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta, unit_cost,"
            " ref_type, ref_id, reason_code, location_id) VALUES (:c, :p, 'adjustment', :q, 500,"
            " 'stock_count_line', :l, CAST(:r AS stock_reason), :w)",
            p=self.product,
            q=Decimal(qty),
            l=self.line,
            r=reason,
            w=place or self.store,
        )

    def close(self, status: str = "validated") -> None:
        self.one(
            "UPDATE stock_counts SET status = :s, closed_by = :u, closed_at = clock_timestamp() "
            "WHERE id = :k",
            s=status,
            k=self.count,
        )


def _raw(
    session_factory: sessionmaker[Any], tenant: Tenant, scenario: Any, state: str | None = None
) -> None:
    """Joue un scénario SQL puis annule tout ; `state` : le SQLSTATE attendu."""

    class _UndoError(Exception):
        pass

    try:
        with tenant_transaction(tenant.ctx, session_factory=session_factory) as session:
            raw = _Raw(session, tenant)
            if state is None:
                scenario(raw)
            else:
                with pytest.raises(DBAPIError) as refused:
                    scenario(raw)
                assert sqlstate(refused.value) == state
            raise _UndoError
    except _UndoError:
        pass


def test_the_database_applies_the_last_entry_and_keeps_the_others(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    def scenario(raw: _Raw) -> None:
        raw.enter("7")
        raw.enter("8")
        line = raw.one(
            "SELECT counted_qty, counted_by FROM stock_count_lines WHERE id = :l", l=raw.line
        ).one()
        assert (line.counted_qty, line.counted_by) == (Decimal("8"), tenant_a.user_id)
        raw.enter(None)
        assert (
            raw.one("SELECT counted_qty FROM stock_count_lines WHERE id = :l", l=raw.line).scalar()
            is None
        )
        kept = raw.one("SELECT count(*) FROM stock_count_entries WHERE line_id = :l", l=raw.line)
        assert kept.scalar_one() == 3

    _raw(session_factory, tenant_a, scenario)


def test_the_database_refuses_two_open_counts_for_one_place(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    with (
        pytest.raises(IntegrityError) as refused,
        tenant_transaction(tenant_a.ctx, session_factory=session_factory) as session,
    ):
        _Raw(session, tenant_a).open()
    assert constraint_name(refused.value) == "stock_counts_one_open_store"


@pytest.mark.parametrize(
    ("name", "state"),
    [
        ("counted_by_hand", "CG078"),
        ("line_elsewhere", "CG078"),
        ("wrong_gap", "CG078"),
        ("wrong_reason", "CG078"),
        ("wrong_place", "CG078"),
        ("gap_without_correction", "CG078"),
        ("entry_after_close", "CG077"),
        ("reopen", "CG077"),
        ("reverse", "CG077"),
        ("rewrite_entry", "23001"),
        ("counted_before_opening", "CG079"),
        ("counted_tomorrow", "CG079"),
    ],
)
def test_the_database_refuses(
    session_factory: sessionmaker[Any], tenant_a: Tenant, name: str, state: str
) -> None:
    def scenario(raw: _Raw) -> None:
        if name == "counted_by_hand":
            raw.one(
                "UPDATE stock_count_lines SET counted_qty = 3, counted_at = now(), counted_by = :u"
                " WHERE id = :l",
                l=raw.line,
            )
        elif name == "line_elsewhere":
            raw.add_line(raw.product, raw.reserve)
        elif name.startswith("counted_"):
            shift = "-1 hour" if name == "counted_before_opening" else "1 day"
            raw.one(
                "INSERT INTO stock_count_entries (company_id, line_id, qty, source, created_by,"
                " counted_at) VALUES (:c, :l, 1, 'manual', :u, now() + CAST(:s AS interval))",
                l=raw.line,
                s=shift,
            )
        elif name == "rewrite_entry":
            raw.enter("7")
            raw.one("UPDATE stock_count_entries SET qty = 9 WHERE line_id = :l", l=raw.line)
        else:
            raw.enter("7")
            raw.freeze("10")
            if name == "wrong_gap":
                raw.correct("-4")
            elif name == "wrong_reason":
                raw.correct("-3", reason="found")
            elif name == "wrong_place":
                raw.correct("-3", place=raw.reserve)
            elif name == "gap_without_correction":
                raw.close()
            raw.correct("-3")
            if name == "reverse":
                raw.one(
                    "INSERT INTO inventory_movements (company_id, product_id, type, qty_delta,"
                    " unit_cost, ref_type, ref_id, reversal_of_movement_id)"
                    " SELECT company_id, product_id, 'adjustment', -qty_delta, unit_cost,"
                    " ref_type, ref_id, id FROM inventory_movements WHERE ref_id = :l",
                    l=raw.line,
                )
            raw.close()
            if name == "entry_after_close":
                raw.enter("8")
            raw.close("abandoned")

    _raw(session_factory, tenant_a, scenario, state)


def test_a_validated_count_moves_the_stock_by_its_gap(
    session_factory: sessionmaker[Any], tenant_a: Tenant
) -> None:
    def scenario(raw: _Raw) -> None:
        raw.enter("7")
        raw.freeze("10")
        raw.correct("-3")
        raw.close()
        left = raw.one("SELECT qty_on_hand FROM product_stock WHERE product_id = :p", p=raw.product)
        assert left.scalar_one() == Decimal("7")

    _raw(session_factory, tenant_a, scenario)


# ------------------------------------------------------------------ compter et valider


def test_a_simple_count_corrects_the_stock(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    short = _stocked(api_client, token, "10")
    extra = _stocked(api_client, token, "5", "200")
    exact = _stocked(api_client, token, "4")
    empty = _product(api_client, token)
    count = _open(api_client, token)
    assert (count["count_no"], count["place"], count["status"]) == ("INV-000001", "store", "open")
    assert (count["line_count"], count["counted_count"]) == (4, 0)

    line = _count_it(api_client, token, count["id"], short, "7", remark="Sac percé")
    assert (line["expected_qty"], line["gap"], line["gap_value"]) == (
        "10.000",
        "-3.000",
        "-1800.00",
    )
    _count_it(api_client, token, count["id"], extra, "6")
    _count_it(api_client, token, count["id"], exact, "4")
    assert _on_hand(api_client, token, short) == 10, "compter ne touche pas au stock"

    listed = _lines(api_client, token, count["id"], sort="gap_value")
    assert [item["product_id"] for item in listed["items"]][:2] == [short, extra]
    assert listed["totals"] == {
        "gap_count": 2,
        "missing_count": 1,
        "surplus_count": 1,
        "missing_value": "1800.00",
        "surplus_value": "200.00",
        "unvalued_count": 0,
    }
    gaps = _lines(api_client, token, count["id"], show="gap")
    assert {item["product_id"] for item in gaps["items"]} == {short, extra}
    uncounted = _lines(api_client, token, count["id"], show="uncounted")
    assert [item["product_id"] for item in uncounted["items"]] == [empty]

    closed = _ok(_validate(api_client, token, count["id"]))
    assert (closed["status"], closed["counted_count"]) == ("validated", 3)
    assert closed["closed_by_name"]
    assert [_on_hand(api_client, token, key) for key in (short, extra, exact)] == [7, 6, 4]
    written = _corrections(owner_engine, shop)
    assert [(row[0], row[1], row[2], row[4], row[5], row[6]) for row in written] == [
        (
            short,
            Decimal("-3"),
            Decimal("600"),
            "adjustment",
            "count_error",
            "Inventaire INV-000001",
        ),
        (extra, Decimal("1"), Decimal("200"), "adjustment", "count_error", "Inventaire INV-000001"),
    ]
    # Rejouable : l'écart et sa valeur restent ceux de la validation.
    _sell(api_client, token, short, "2")
    frozen = _lines(api_client, token, count["id"], product_id=short)["items"][0]
    assert (frozen["expected_qty"], frozen["gap"], frozen["gap_value"]) == (
        "10.000",
        "-3.000",
        "-1800.00",
    )
    assert_consistent(owner_engine, shop.company_id)


def test_sales_before_during_and_after_the_count_create_no_gap(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    _sell(api_client, token, product, "1")
    count = _open(api_client, token)["id"]
    _sell(api_client, token, product, "2")
    line = _count_it(api_client, token, count, product, "7")
    assert line["gap"] == "0.000"
    _sell(api_client, token, product, "3")
    [line] = _lines(api_client, token, count, product_id=product)["items"]
    assert (line["expected_qty"], line["gap"]) == ("7.000", "0.000")
    _ok(_validate(api_client, token, count))
    assert _on_hand(api_client, token, product) == 4
    assert _corrections(owner_engine, shop) == []
    assert_consistent(owner_engine, shop.company_id)


def test_a_paper_count_typed_later_uses_the_time_of_the_count(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    _, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)
    seen_at = datetime.now(UTC).isoformat()
    _sell(api_client, token, product, "4")
    # 9 comptés sur papier avant la vente : il en manquait 1, pas 5 de trop.
    line = _count_it(api_client, token, count["id"], product, "9", counted_at=seen_at)
    assert (line["expected_qty"], line["gap"]) == ("10.000", "-1.000")
    _ok(_validate(api_client, token, count["id"]))
    assert _on_hand(api_client, token, product) == 5


def test_the_time_of_the_count_stays_inside_the_count(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    now = datetime.now(UTC)
    for moment in (now - timedelta(hours=2), now + timedelta(hours=2)):
        refused = _enter(api_client, token, count, product, "9", counted_at=moment.isoformat())
        _error(refused, 422, "invalid_count_time")
    # À la minute près, l'heure tapée est ramenée à l'ouverture.
    rounded = (now - timedelta(minutes=1)).isoformat()
    assert _enter(api_client, token, count, product, "9", counted_at=rounded).status_code == 201


def test_a_correction_made_by_hand_meanwhile_is_not_applied_twice(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    """10 au registre, 8 comptés, puis quelqu'un corrige de -2 « erreur de comptage » :
    l'écart est déjà réglé, la validation ne retire rien de plus."""
    _, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, product, "8")
    fixed = api_client.post(
        "/api/v1/inventory/movements",
        headers=write_headers(token),
        json={
            "product_id": product,
            "type": "adjustment",
            "qty_delta": "-2",
            "reason_code": "count_error",
        },
    )
    assert fixed.status_code == 201, fixed.text
    _ok(_validate(api_client, token, count))
    assert _on_hand(api_client, token, product) == 8


def test_store_and_reserve_are_counted_apart(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    _error(
        api_client.post(API, headers=auth_headers(token), json={"place": "reserve"}),
        409,
        "location_unavailable",
    )
    _activate(api_client, token)
    places = _locations(api_client, token)
    moved = _transfer(api_client, token, places["store"], places["reserve"], product, "6")
    assert moved.status_code == 201, moved.text

    count = _open(api_client, token, place="both")
    assert (count["place"], count["line_count"]) == ("both", 2)
    _error(_enter(api_client, token, count["id"], product, "1"), 422, "count_place_required")
    _count_it(api_client, token, count["id"], product, "5", place="store")
    # Un transfert après le comptage ne crée pas d'écart.
    moved = _transfer(api_client, token, places["reserve"], places["store"], product, "1")
    assert moved.status_code == 201, moved.text
    line = _count_it(api_client, token, count["id"], product, "3", place="reserve")
    assert (line["expected_qty"], line["gap"]) == ("5.000", "-2.000")
    for place in ("store", "reserve"):
        _error(
            api_client.post(API, headers=auth_headers(token), json={"place": place}),
            409,
            "stock_count_already_open",
        )
    _ok(_validate(api_client, token, count["id"]))
    assert _by_kind(_line(api_client, token, product)) == {"store": 6, "reserve": 3}
    assert_consistent(owner_engine, shop.company_id)
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(shop.company_id)}
        )
        state = text("SELECT product_id, qty_on_hand, avg_cost FROM product_stock ORDER BY 1")
        before = connection.execute(state).all()
        connection.execute(text("SELECT rebuild_product_stock(:c)"), {"c": shop.company_id})
        assert connection.execute(state).all() == before


def test_one_count_can_be_open_in_each_place(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    _stocked(api_client, token, "10")
    _activate(api_client, token)
    assert _open(api_client, token, place="store")["place"] == "store"
    assert _open(api_client, token, place="reserve")["place"] == "reserve"


def test_a_count_by_category_takes_its_subcategories(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business

    def category(name: str, parent: str | None = None) -> str:
        created = api_client.post(
            "/api/v1/categories",
            headers=auth_headers(token),
            json={"name": name, **({"parent_id": parent} if parent else {})},
        )
        assert created.status_code == 201, created.text
        return str(created.json()["id"])

    drinks = category("Boissons")
    milk = category("Lait", drinks)
    food = category("Épicerie")
    inside = _stocked(api_client, token, "3", category_id=milk)
    outside = _stocked(api_client, token, "3", category_id=food)
    count = _open(api_client, token, category_ids=[drinks])
    assert count["line_count"] == 1
    assert count["category_names"] == ["Boissons", "Lait"]
    _count_it(api_client, token, count["id"], inside, "3")
    _error(_enter(api_client, token, count["id"], outside, "3"), 409, "product_outside_count")
    # Un article créé pendant le comptage s'ajoute quand on le compte.
    late = _product(api_client, token, category_id=milk)
    assert _count_it(api_client, token, count["id"], late, "2")["gap"] == "2.000"
    _error(
        api_client.post(API, headers=auth_headers(token), json={"category_ids": [str(uuid4())]}),
        404,
        "not_found",
    )


def test_zero_is_a_count_and_empty_is_not(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    _error(_validate(api_client, token, count), 409, "stock_count_empty")
    assert _count_it(api_client, token, count, product, "0")["gap"] == "-10.000"
    back = _count_it(api_client, token, count, product, None)
    assert (back["counted_qty"], back["gap"]) == (None, None)
    _count_it(api_client, token, count, product, "0")
    _ok(_validate(api_client, token, count))
    assert _on_hand(api_client, token, product) == 0


def test_uncounted_products_stay_or_go_to_zero(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    counted = _stocked(api_client, token, "10")
    forgotten = _stocked(api_client, token, "6")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, counted, "9")
    _ok(_validate(api_client, token, count))
    assert _on_hand(api_client, token, forgotten) == 6

    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, counted, "9")
    _ok(_validate(api_client, token, count, zero_uncounted=True))
    assert _on_hand(api_client, token, forgotten) == 0
    [line] = _lines(api_client, token, count, product_id=forgotten)["items"]
    assert (line["zeroed"], line["counted_qty"], line["gap"]) == (True, "0.000", "-6.000")
    assert_consistent(owner_engine, shop.company_id)


def test_whole_units_and_untracked_products(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    product = _stocked(api_client, token, "10")
    service = _product(api_client, token, is_stock_tracked=False)
    count = _open(api_client, token)["id"]
    assert _enter(api_client, token, count, product, "2.5").status_code == 422
    assert _enter(api_client, token, count, product, "-1").status_code == 422
    assert _enter(api_client, token, count, service, "1").status_code in (409, 422)
    assert _enter(api_client, token, count, str(uuid4()), "1").status_code == 404


# ------------------------------------------------------------------ à plusieurs


def test_two_people_count_the_last_one_wins_and_history_stays(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    helper = _seller(api_client, shop, token, ["inventory:count"])
    count = _open(api_client, token)["id"]

    def enter(item: tuple[str, str]) -> int:
        who, qty = item
        return int(_enter(api_client, who, count, product, qty).status_code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(enter, [(token, "8"), (helper, "9")])) == [201, 201]
    last = _count_it(api_client, helper, count, product, "7")
    assert last["counted_qty"] == "7.000"
    history = api_client.get(
        f"{API}/{count}/lines/{last['id']}/entries", headers=auth_headers(token)
    )
    items = _ok(history)["items"]
    assert items[0]["qty"] == "7.000"
    assert sorted(item["qty"] for item in items) == ["7.000", "8.000", "9.000"]
    assert len({item["by_name"] for item in items}) == 2


def _seller(client: TestClient, shop: DemoCompany, token: str, permissions: list[str]) -> str:
    """Un vendeur à qui le gérant a donné ces droits, et son jeton."""
    base = role_id(client, token, "vendeur")
    granted = client.get(f"/api/v1/roles/{base}", headers=auth_headers(token))
    codes = granted.json().get("permissions", []) if granted.status_code == 200 else []
    codes = [code if isinstance(code, str) else code["code"] for code in codes]
    created = client.post(
        "/api/v1/roles",
        headers=auth_headers(token),
        json={
            "name": f"Aide {uuid4().hex[:6]}",
            "permissions": sorted({*codes, "inventory:read", *permissions}),
        },
    )
    assert created.status_code == 201, created.text
    return _user(client, shop, token, created.json()["name"])


def _user(client: TestClient, shop: DemoCompany, token: str, role: str) -> str:
    email = f"aide-{uuid4().hex[:8]}@example.com"
    return create_user_with_role(client, token, shop, role=role, email=email)


def test_a_sale_and_a_validation_at_the_same_time_both_hold(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "20")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, product, "15")

    def act(step: str) -> bool:
        if step == "sell":
            return bool(_sell(api_client, token, product, "4"))
        return bool(_validate(api_client, token, count).status_code == 200)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(act, ["sell", "validate"]))
    assert _on_hand(api_client, token, product) == 11
    assert_consistent(owner_engine, shop.company_id)


# ------------------------------------------------------------------ valider


def test_an_impossible_gap_stops_everything_and_names_the_products(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    """10 attendus, 4 comptés, puis 5 vendus : -6 est impossible sur 5."""
    shop, token = business
    blocked = _stocked(api_client, token, "10", name="Lait Bloqué")
    other = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, blocked, "4")
    _count_it(api_client, token, count, other, "9")
    _sell(api_client, token, blocked, "5")
    error = _error(_validate(api_client, token, count), 409, "stock_count_recount_needed")
    assert [item["name"] for item in error["details"]["products"]] == ["Lait Bloqué"]
    assert _on_hand(api_client, token, other) == 10, "rien n'est écrit"
    assert _corrections(owner_engine, shop) == []
    _count_it(api_client, token, count, blocked, "5")
    _ok(_validate(api_client, token, count))
    assert [_on_hand(api_client, token, key) for key in (blocked, other)] == [5, 9]


def test_validating_twice_writes_once(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, product, "8")
    # Le client de test pose une clé de lui-même : ici, sans.
    missing = TestClient.request(
        api_client, "POST", f"{API}/{count}/validate", headers=auth_headers(token), json={}
    )
    assert missing.status_code in (400, 422)
    key = str(uuid4())
    first = _validate(api_client, token, count, key)
    again = _validate(api_client, token, count, key)
    assert _ok(first) == _ok(again)
    _error(_validate(api_client, token, count), 409, "stock_count_closed")
    assert len(_corrections(owner_engine, shop)) == 1
    _error(_enter(api_client, token, count, product, "3"), 409, "stock_count_closed")


def test_a_validated_correction_cannot_be_reversed(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, product, "8")
    _ok(_validate(api_client, token, count))
    moves = api_client.get(
        "/api/v1/inventory/movements",
        headers=auth_headers(token),
        params={"product_id": product},
    ).json()["items"]
    movement = next(item for item in moves if item["type"] == "adjustment")
    refused = api_client.post(
        f"/api/v1/inventory/movements/{movement['id']}/reverse", headers=write_headers(token)
    )
    _error(refused, 409, "stock_count_closed")


def test_abandoning_changes_nothing(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, product, "3")
    closed = _ok(api_client.post(f"{API}/{count}/abandon", headers=auth_headers(token)))
    assert closed["status"] == "abandoned"
    assert _on_hand(api_client, token, product) == 10
    assert _corrections(owner_engine, shop) == []
    _error(_validate(api_client, token, count), 409, "stock_count_closed")
    _open(api_client, token)
    listed = _ok(api_client.get(API, headers=auth_headers(token)))
    assert [item["status"] for item in listed["items"]] == ["open", "abandoned"]


def test_a_product_deleted_meanwhile_does_not_block(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    kept = _stocked(api_client, token, "10")
    gone = _product(api_client, token)
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, kept, "9")
    _count_it(api_client, token, count, gone, "2")
    deleted = api_client.delete(f"/api/v1/products/{gone}", headers=auth_headers(token))
    assert deleted.status_code == 200, deleted.text
    _ok(_validate(api_client, token, count, zero_uncounted=True))
    assert _on_hand(api_client, token, kept) == 9


def test_a_surplus_without_known_cost_stays_unvalued(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _product(api_client, token)
    count = _open(api_client, token)["id"]
    line = _count_it(api_client, token, count, product, "4")
    assert line["gap_value"] is None
    assert _lines(api_client, token, count)["totals"]["unvalued_count"] == 1
    _ok(_validate(api_client, token, count))
    [row] = _corrections(owner_engine, shop)
    assert (row.qty_delta, row.cost_unknown) == (Decimal("4"), True)


# ------------------------------------------------------------------ la feuille


def test_the_sheet_filled_in_excel_comes_back(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    rice = _stocked(api_client, token, "10", name="Riz brisé")
    oil = _stocked(api_client, token, "5", name="Huile", unit="litre")
    _stocked(api_client, token, "2", name="Sucre")
    count = _open(api_client, token)["id"]
    book = _sheet(api_client, token, count)
    sheet = book.active
    assert sheet is not None
    headers = [cell.value for cell in sheet[1]]
    assert headers[-4:] == ["Attendu", "Compté", "Remarque", "Identifiant"]
    hidden = openpyxl.utils.get_column_letter(len(headers))
    assert sheet.column_dimensions[hidden].hidden
    assert not sheet.column_dimensions["B"].hidden

    seen_at = datetime.now(UTC).isoformat()
    _sell(api_client, token, rice, "1")
    content = _fill(book, {"Riz brisé": 9, "Huile": "4,5"})
    preview = _ok(_import(api_client, token, count, content, dry_run=True, counted_at=seen_at))
    assert (preview["rows"], preview["counted"], preview["blank"]) == (3, 2, 1)
    assert {row["product_name"]: row["gap"] for row in preview["lines"]} == {
        "Riz brisé": "-1.000",
        "Huile": "-0.500",
    }
    assert _lines(api_client, token, count, show="counted")["total"] == 0, "aperçu seulement"

    _ok(_import(api_client, token, count, content, counted_at=seen_at))
    _ok(_validate(api_client, token, count))
    assert _on_hand(api_client, token, rice) == 8
    assert _on_hand(api_client, token, oil) == Decimal("4.5")


def test_a_wrong_sheet_is_refused_line_by_line_and_nothing_is_kept(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    for name in ("Bon", "Lettres", "Moitié", "Négatif", "Inconnu"):
        _stocked(api_client, token, "10", name=name)
    count = _open(api_client, token)["id"]
    book = _sheet(api_client, token, count)
    sheet = book.active
    assert sheet is not None
    for row in sheet.iter_rows(min_row=2):
        if row[1].value == "Inconnu":
            row[-1].value = str(uuid4())
    content = _fill(
        book, {"Bon": 9, "Lettres": "neuf", "Moitié": "2,5", "Négatif": -1, "Inconnu": 3}
    )
    preview = _ok(_import(api_client, token, count, content, dry_run=True))
    assert {error["code"] for error in preview["errors"]} == {
        "invalid_qty",
        "whole_quantity_required",
        "unknown_line",
    }
    assert len(preview["errors"]) == 4
    _error(_import(api_client, token, count, content), 422, "count_import_invalid")
    assert _lines(api_client, token, count, show="counted")["total"] == 0
    _error(
        _import(api_client, token, count, b"PK\x03\x04 pas un classeur"),
        422,
        "import_file_unreadable",
    )
    other = _import(api_client, token, count, "Article;Compté\nBon;3\n".encode(), dry_run=True)
    assert [error["code"] for error in _ok(other)["errors"]] == ["missing_column"]


def test_the_sheet_can_hide_the_expected_quantity(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    _, token = business
    _stocked(api_client, token, "137", name="Riz brisé")
    count = _open(api_client, token, print_expected=False)["id"]
    sheet = _sheet(api_client, token, count).active
    assert sheet is not None
    assert "Attendu" not in [cell.value for cell in sheet[1]]
    printed = api_client.get(f"{API}/{count}/sheet/pdf", headers=auth_headers(token))
    words = _pdf_text(printed.content)
    assert "ATTENDU" not in words
    assert "137" not in words


def test_the_printed_sheet_and_report(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10", name="Riz brisé")
    count = _open(api_client, token)["id"]
    printed = api_client.get(f"{API}/{count}/sheet/pdf", headers=auth_headers(token))
    assert printed.headers["content-type"] == "application/pdf"
    assert "Feuille-de-comptage-1-" in printed.headers["content-disposition"]
    words = _pdf_text(printed.content)
    for expected in ("Inventaire n° 1", "En boutique", "Riz brisé", "ATTENDU", "Compté par"):
        assert expected in words
    assert "Vérifié par" in words
    early = api_client.get(f"{API}/{count}/report/pdf", headers=auth_headers(token))
    _error(early, 409, "stock_count_not_validated")

    _count_it(api_client, token, count, product, "7")
    _ok(_validate(api_client, token, count))
    late = api_client.get(f"{API}/{count}/sheet/pdf", headers=auth_headers(token))
    _error(late, 409, "stock_count_closed")
    report = _pdf_text(
        api_client.get(f"{API}/{count}/report/pdf", headers=auth_headers(token)).content
    )
    for expected in ("Rapport d'inventaire", "Riz brisé", "-3 sacs", "Validé le", "1 800"):
        assert expected in report.replace("\u202f", " ").replace("\xa0", " ").replace("’", "'")

    reader = _seller(api_client, shop, token, [])
    masked = _pdf_text(
        api_client.get(f"{API}/{count}/report/pdf", headers=auth_headers(reader)).content
    )
    assert "Riz brisé" in masked
    assert "VALEUR" not in masked
    assert "Valeur" not in masked


# ------------------------------------------------------------------ droits et offre


def test_counting_and_validating_are_two_rights(
    api_client: TestClient, business: tuple[DemoCompany, str]
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    seller = _user(api_client, shop, token, "vendeur")
    refused = api_client.post(API, headers=auth_headers(seller), json={})
    assert refused.status_code == 403
    helper = _seller(api_client, shop, token, ["inventory:count"])
    count = _open(api_client, helper)["id"]
    line = _count_it(api_client, helper, count, product, "8")
    assert (line["gap"], line["gap_value"]) == ("-2.000", None)
    totals = _lines(api_client, helper, count, sort="gap_value")["totals"]
    assert (totals["missing_value"], totals["surplus_value"]) == (None, None)
    denied = _validate(api_client, helper, count)
    assert denied.status_code == 403
    assert denied.json()["error"]["details"]["required_permission"] == "inventory:validate_count"
    left = api_client.post(f"{API}/{count}/abandon", headers=auth_headers(helper))
    assert left.status_code == 403
    _ok(_validate(api_client, token, count))


def test_back_on_pro_reads_and_abandons_only(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    platform_session_factory: sessionmaker[Any],
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    done = _open(api_client, token)["id"]
    _count_it(api_client, token, done, product, "9")
    _ok(_validate(api_client, token, done))
    count = _open(api_client, token)["id"]
    set_subscription(platform_session_factory, shop.company_id, plan="starter")
    headers = auth_headers(token)
    for refused in (
        _enter(api_client, token, count, product, "8"),
        _validate(api_client, token, count),
        _import(api_client, token, count, b"x"),
        api_client.get(f"{API}/{count}/sheet/pdf", headers=headers),
    ):
        _error(refused, 403, "plan_feature_required")
    assert _ok(api_client.get(API, headers=headers))["total"] == 2
    assert api_client.get(f"{API}/{done}/report/pdf", headers=headers).status_code == 200
    _ok(api_client.post(f"{API}/{count}/abandon", headers=headers))
    _error(api_client.post(API, headers=headers, json={}), 403, "plan_feature_required")


def test_the_audit_names_the_count_without_any_cost(
    api_client: TestClient, business: tuple[DemoCompany, str], owner_engine: Engine
) -> None:
    shop, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, product, "8")
    _ok(_validate(api_client, token, count))
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(shop.company_id)}
        )
        rows = connection.execute(
            text(
                "SELECT action, diff::text FROM audit_logs WHERE entity_table = 'stock_counts' "
                "AND entity_id = :id ORDER BY id"
            ),
            {"id": count},
        ).all()
    assert sorted(row.action for row in rows) == ["confirm", "insert"]
    # Un identifiant tiré au hasard peut contenir « 600 » : on le retire avant de chercher.
    said = [re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "", row[1]) for row in rows]
    assert all("cost" not in diff and "600" not in diff for diff in said)


# ------------------------------------------------------------------ migration


def test_the_migration_goes_down_and_up_without_moving_the_stock(
    api_client: TestClient,
    business: tuple[DemoCompany, str],
    alembic_config: Any,
    session_factory: sessionmaker[Any],
) -> None:
    from alembic import command

    shop, token = business
    product = _stocked(api_client, token, "10")
    count = _open(api_client, token)["id"]
    _count_it(api_client, token, count, product, "8")
    _ok(_validate(api_client, token, count))
    ctx = TenantContext(user_id=shop.manager_id, company_id=shop.company_id)
    stock = text("SELECT product_id, qty_on_hand, avg_cost FROM product_stock ORDER BY product_id")
    command.downgrade(alembic_config, "0064")
    try:
        with tenant_transaction(ctx, session_factory=session_factory) as session:
            before = session.execute(stock).all()
            refs = session.execute(
                text("SELECT ref_type FROM inventory_movements WHERE reason_code = 'count_error'")
            ).scalars()
            assert list(refs) == ["manual"]
    finally:
        command.upgrade(alembic_config, "head")
    with tenant_transaction(ctx, session_factory=session_factory) as session:
        assert session.execute(stock).all() == before
    assert [row[1] for row in before] == [Decimal("8")]
    fresh = login_token(api_client, shop)
    assert _open(api_client, fresh)["count_no"] == "INV-000001"
