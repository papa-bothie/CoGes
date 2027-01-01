"""« Entrées et sorties » par jour, semaine ou mois (prompt 51, bloc P, ADR 0151).

Un seul calcul : un jour est une période d'un jour. Les bornes sont des jours du fuseau
de la boutique (Dakar ici), 31 jours au plus ; le total de la période est la somme des
jours ; une ligne annulée reste listée sans compter ; l'ancien `?day=` répond comme
avant ; les lignes viennent par pages.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from tests.conftest import auth_headers, write_headers
from tests.integration.test_lot_3d_money import (
    _category,
    _fresh,
    _get,
    _product,
    _sell,
    _today,
)

pytestmark = pytest.mark.integration

DAKAR = ZoneInfo("Africa/Dakar")


def _spend_at(
    client: TestClient, token: str, category: str, amount: str, at: datetime
) -> dict[str, Any]:
    created = client.post(
        "/api/v1/expenses",
        headers=write_headers(token),
        json={
            "category_id": category,
            "label": "Dépense",
            "amount": amount,
            "spent_at": at.date().isoformat(),
            "payment": {"method": "cash", "paid_at": at.isoformat()},
        },
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


def _local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=DAKAR)


def _dakar(client: TestClient, token: str) -> None:
    """La boutique à l'heure de Dakar, pour que les bornes du test soient les siennes."""
    response = client.patch(
        "/api/v1/companies/me", headers=auth_headers(token), json={"timezone": "Africa/Dakar"}
    )
    assert response.status_code == 200, response.text


def test_a_week_counts_its_seven_local_days_and_their_sum(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    _dakar(api_client, token)
    today = _today(api_client, token)
    monday = today - timedelta(days=today.weekday())
    if monday == today:  # au moins un jour passé dans la semaine
        monday -= timedelta(days=7)
    loyer = _category(api_client, token, "Loyer")
    # Lundi 00 h 05 et la veille 23 h 55, heure de Dakar : l'un dedans, l'autre dehors.
    _spend_at(api_client, token, loyer, "1000", _local(monday, 0, 5))
    _spend_at(api_client, token, loyer, "700", _local(monday - timedelta(days=1), 23, 55))
    _spend_at(api_client, token, loyer, "300", _local(monday, 12))
    sunday = monday + timedelta(days=6)
    if sunday < today:
        _spend_at(api_client, token, loyer, "50", _local(sunday, 23, 59))

    week = _get(
        api_client,
        token,
        "/analytics/cash",
        **{"from": monday.isoformat(), "to": sunday.isoformat()},
    )
    expected = Decimal("1300") + (Decimal("50") if sunday < today else 0)
    assert week["period_from"] == monday.isoformat()
    assert week["period_to"] == sunday.isoformat()
    assert Decimal(week["cash_out"]) == expected
    assert sum(Decimal(day["cash_out"]) for day in week["days"]) == expected
    assert sum(Decimal(day["net_cash"]) for day in week["days"]) == Decimal(week["net_cash"])
    assert [day["day"] for day in week["days"]] == sorted(
        (day["day"] for day in week["days"]), reverse=True
    )
    assert {day["day"] for day in week["days"]} <= {
        (monday + timedelta(days=offset)).isoformat() for offset in range(7)
    }
    assert week["total_lines"] == len(week["lines"]) == (4 if sunday < today else 3) - 1


def test_a_month_and_the_31_day_limit(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    _dakar(api_client, token)
    today = _today(api_client, token)
    first = today.replace(day=1)
    loyer = _category(api_client, token, "Loyer")
    # Minuit, et non 9 h : le 1er du mois au matin, 9 h serait dans le futur.
    _spend_at(api_client, token, loyer, "2000", _local(first, 0))
    _spend_at(api_client, token, loyer, "999", _local(first - timedelta(days=1), 20))

    month = _get(
        api_client, token, "/analytics/cash", **{"from": first.isoformat(), "to": today.isoformat()}
    )
    assert Decimal(month["cash_out"]) == Decimal("2000")

    too_long = api_client.get(
        "/api/v1/analytics/cash",
        headers=auth_headers(token),
        params={"from": (today - timedelta(days=31)).isoformat(), "to": today.isoformat()},
    )
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "period_too_long"
    inverted = api_client.get(
        "/api/v1/analytics/cash",
        headers=auth_headers(token),
        params={"from": today.isoformat(), "to": (today - timedelta(days=1)).isoformat()},
    )
    assert inverted.json()["error"]["code"] == "period_inverted"


def test_the_old_day_link_and_a_one_day_period_agree(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    _dakar(api_client, token)
    today = _today(api_client, token)
    riz = _product(api_client, token, "Riz")
    _sell(api_client, token, riz, "2")
    by_day = _get(api_client, token, "/analytics/cash", day=today.isoformat())
    by_period = _get(
        api_client, token, "/analytics/cash", **{"from": today.isoformat(), "to": today.isoformat()}
    )
    assert by_day == by_period
    assert by_day["day"] == today.isoformat()
    assert _get(api_client, token, "/analytics/cash") == by_day


def test_a_cancelled_line_is_listed_without_counting(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    _dakar(api_client, token)
    today = _today(api_client, token)
    loyer = _category(api_client, token, "Loyer")
    yesterday = today - timedelta(days=1)
    expense = _spend_at(api_client, token, loyer, "4000", _local(yesterday, 10))
    payment_id = _get(api_client, token, "/analytics/cash", day=yesterday.isoformat())["lines"][0][
        "payment_id"
    ]
    cancelled = api_client.post(
        f"/api/v1/payments/{payment_id}/cancel",
        headers=write_headers(token),
        json={"reason": "Erreur de saisie"},
    )
    assert cancelled.status_code == 201, cancelled.text

    period = _get(
        api_client,
        token,
        "/analytics/cash",
        **{"from": yesterday.isoformat(), "to": today.isoformat()},
    )
    assert Decimal(period["cash_out"]) == Decimal("0")
    assert all(Decimal(day["cash_out"]) == 0 for day in period["days"])
    listed = [line for line in period["lines"] if line["expense_label"] or line["is_reversal"]]
    assert any(line["cancelled"] for line in listed)
    assert expense["id"]


def test_lines_come_in_pages(api_client: TestClient) -> None:
    _, token = _fresh(api_client)
    _dakar(api_client, token)
    today = _today(api_client, token)
    loyer = _category(api_client, token, "Loyer")
    for minute in range(5):
        _spend_at(api_client, token, loyer, "100", _local(today - timedelta(days=1), 8, minute))
    first = _get(
        api_client,
        token,
        "/analytics/cash",
        **{"from": (today - timedelta(days=1)).isoformat(), "to": today.isoformat()},
        page_size="2",
    )
    assert first["total_lines"] == 5 and len(first["lines"]) == 2 and first["truncated"]
    assert Decimal(first["cash_out"]) == Decimal("500")
    last = _get(
        api_client,
        token,
        "/analytics/cash",
        **{"from": (today - timedelta(days=1)).isoformat(), "to": today.isoformat()},
        page_size="2",
        page="3",
    )
    assert len(last["lines"]) == 1 and not last["truncated"]
    seen = {line["payment_id"] for line in first["lines"]} | {
        line["payment_id"] for line in last["lines"]
    }
    assert len(seen) == 3
