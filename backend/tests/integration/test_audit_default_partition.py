"""La partition d'audit par défaut bloque la création du mois qu'elle contient (ADR 0159).

Reproduit le piège, puis vérifie les deux réponses : la tâche de nuit crée quand même les
autres mois, et `deploy/sql/move_audit_default_rows.sql` remet le journal d'aplomb.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import sqlstate
from app.core.tenancy import TenantContext, tenant_transaction
from app.modules.system.repository import PlatformHealthRepository
from app.modules.system.service import _partition_problems
from app.workers.tasks import reconcile

REPAIR = Path(__file__).resolve().parents[3] / "deploy" / "sql" / "move_audit_default_rows.sql"
#: Des mois qu'aucun autre test ne touche.
NOW = datetime(2031, 5, 10, 12, tzinfo=UTC)
MONTHS = ("2031m05", "2031m06", "2031m07", "2031m08")


def _insert(connection: Connection | Session, company: UUID, day: str, marker: str) -> None:
    connection.execute(
        text(
            "INSERT INTO audit_logs (company_id, action, entity_table, diff, occurred_at) "
            "VALUES (:company, 'insert', 'test', "
            "        jsonb_build_object('marker', CAST(:marker AS text)), "
            "        CAST(:day AS timestamptz))"
        ),
        {"company": company, "day": day, "marker": marker},
    )


def _as_company(connection: Connection, company: UUID) -> None:
    connection.execute(
        text("SELECT set_config('app.company_id', :company, true)"), {"company": str(company)}
    )


def _existing(connection: Connection) -> set[str]:
    names = [f"audit_logs_{month}" for month in MONTHS]
    rows = connection.execute(
        text("SELECT relname FROM pg_class WHERE relname = ANY(:names)"), {"names": names}
    ).scalars()
    return {name.removeprefix("audit_logs_") for name in rows}


@pytest.fixture
def blocked_month(
    owner_engine: Engine,
    session_factory: sessionmaker[Any],
    workers_bound_to_test_database: None,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[UUID]:
    """Le 10 mai 2031, une ligne de juin est déjà tombée dans la partition par défaut."""

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return NOW

    company = uuid4()
    with tenant_transaction(
        TenantContext.bootstrap(company), session_factory=session_factory
    ) as session:
        _insert(session, company, "2031-06-02 08:00+00", "juin")
    monkeypatch.setattr(reconcile, "datetime", FixedDatetime)
    yield company
    with owner_engine.begin() as connection:
        for month in MONTHS:
            connection.execute(text(f"DROP TABLE IF EXISTS audit_logs_{month}"))
        _as_company(connection, company)
        connection.execute(
            text("DELETE FROM audit_logs_default WHERE company_id = :company"),
            {"company": company},
        )


def test_a_blocked_month_does_not_stop_the_others(
    blocked_month: UUID, owner_engine: Engine
) -> None:
    with pytest.raises(DBAPIError) as failure:
        reconcile.ensure_audit_partitions()
    assert sqlstate(failure.value) == "23514"
    with owner_engine.connect() as connection:
        assert _existing(connection) == {"2031m05", "2031m07", "2031m08"}


def test_the_health_names_the_month_then_the_default_partition(
    blocked_month: UUID, session_factory: sessionmaker[Any]
) -> None:
    """Le mois manque : signalé. Le mois **courant** manque : relancer ne suffit plus."""
    with pytest.raises(DBAPIError):
        reconcile.ensure_audit_partitions()
    with session_factory() as session:
        repository = PlatformHealthRepository(session)
        assert _partition_problems(repository, NOW) == ["audit_partition_missing:2031-06"]
        assert _partition_problems(repository, NOW.replace(month=6)) == [
            "audit_partition_missing:2031-06",
            "audit_default_not_empty",
        ]


def test_the_repair_script_moves_every_row_and_restores_rls(owner_engine: Engine) -> None:
    """Joué en entier dans une transaction annulée : rien ne reste dans la base."""
    script = REPAIR.read_text(encoding="utf-8")
    assert script.count("\nBEGIN;\n") == 1 and script.endswith("\nCOMMIT;\n")
    body = script.replace("\nBEGIN;\n", "\n").removesuffix("COMMIT;\n")
    first, second = uuid4(), uuid4()
    read = text("SELECT id, occurred_at, diff, tableoid::regclass::text AS place FROM audit_logs")

    with owner_engine.connect() as connection:
        before = {}
        for company, day in ((first, "2031-06-02 08:00+00"), (second, "2031-07-31 23:59+00")):
            _as_company(connection, company)
            _insert(connection, company, day, str(company))
            before[company] = connection.execute(read).one()
            assert before[company].place == "audit_logs_default"

        cursor = connection.connection.cursor()
        cursor.execute(body)

        for company, place in ((first, "2031m06"), (second, "2031m07")):
            _as_company(connection, company)
            after = connection.execute(read).one()
            assert after.place == f"audit_logs_{place}"
            assert after[:3] == before[company][:3]
        size = connection.execute(text("SELECT pg_relation_size('audit_logs_default')"))
        assert size.scalar_one() == 0
        forced = connection.execute(
            text(
                "SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class "
                "WHERE relname LIKE 'audit_logs%' AND relkind IN ('r', 'p')"
            )
        )
        assert forced.scalar_one() is True
        connection.rollback()
