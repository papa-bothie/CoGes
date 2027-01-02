"""Requêtes du module System — l'outbox de l'entreprise du contexte.

`business_events` est sous RLS comme le reste : cette lecture passe par `coges_app`
et ne voit donc **que** l'entreprise du contexte. Le relais, lui, franchit la RLS par
des fonctions `SECURITY DEFINER` — deux chemins, deux portées, et c'est voulu : un
gérant n'a aucune raison de compter les événements de ses concurrents.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import TextClause, text
from sqlalchemy.orm import Session

from app.core.tenancy import TenantContext

_OUTBOX_HEALTH = text(
    """
    SELECT
      count(*) FILTER (WHERE published_at IS NULL AND attempts < :max_attempts) AS pending,
      count(*) FILTER (WHERE published_at IS NULL AND attempts >= :max_attempts) AS dead_lettered,
      count(*) FILTER (WHERE published_at IS NOT NULL)                          AS published,
      min(occurred_at) FILTER (WHERE published_at IS NULL)  AS oldest_pending_at,
      max(published_at)                                     AS last_published_at
      FROM business_events
     WHERE company_id = :company_id
    """
)


class OutboxHealthRepository:
    """Compteurs de l'outbox. Aucune écriture : l'API ne publie ni ne rejoue."""

    def __init__(self, session: Session, ctx: TenantContext) -> None:
        self.session = session
        self.ctx = ctx

    def health(self, *, max_attempts: int) -> dict[str, object]:
        row = self.session.execute(
            _OUTBOX_HEALTH,
            {"company_id": self.ctx.company_id, "max_attempts": max_attempts},
        ).one()
        return {
            "pending": int(row.pending),
            "dead_lettered": int(row.dead_lettered),
            "published": int(row.published),
            "oldest_pending_at": row.oldest_pending_at,
            "last_published_at": row.last_published_at,
        }


_OUTBOX_LAG = text("SELECT pending, dead_lettered, oldest_pending_at FROM outbox_lag()")
_JOB_RUNS_LATEST = text(
    """
    SELECT job, last_status, last_started_at, last_finished_at, last_ok_at,
           companies_ok, companies_failed
      FROM job_runs_latest(make_interval(secs => :stale_seconds))
    """
)

_JOB_RUNS_HISTORY = text(
    """
    SELECT id, job, status, started_at, finished_at, error, per_company, total
      FROM job_runs_history(:job, :status, make_interval(secs => :stale_seconds),
                            :limit, :offset)
    """
)
_DEAD_LETTERS = text(
    "SELECT id, event_type, occurred_at, attempts, total FROM outbox_dead_letters(:limit, :offset)"
)

#: Le catalogue seulement, sans une ligne d'audit : les partitions rattachées, et si la
#: partition par défaut a déjà reçu quelque chose (sa taille). Un `count(*)` rendrait
#: toujours zéro ici, la RLS masquant les lignes de toutes les entreprises.
_AUDIT_PARTITIONS = text(
    """
    SELECT child.relname,
           child.relname = 'audit_logs_default' AND pg_relation_size(child.oid) > 0 AS in_default
      FROM pg_catalog.pg_inherits link
      JOIN pg_catalog.pg_class child      ON child.oid = link.inhrelid
      JOIN pg_catalog.pg_class parent     ON parent.oid = link.inhparent
      JOIN pg_catalog.pg_namespace schema ON schema.oid = parent.relnamespace
     WHERE schema.nspname = 'public' AND parent.relname = 'audit_logs'
    """
)


class PlatformHealthRepository:
    """Lectures de plate-forme, sans entreprise (ADR 0077).

    Des fonctions `SECURITY DEFINER`, et le catalogue pour les partitions :
    `coges_app` n'a aucun droit sur `job_runs` et ne voit `business_events` que sous RLS ;
    `coges_app_platform` n'a aucun droit sur l'une ni l'autre. Aucun identifiant
    d'entreprise ne revient. L'historique et le rebut ne s'exécutent que sous
    `coges_app_platform` (ADR 0090).
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def outbox_lag(self) -> dict[str, object]:
        row = self.session.execute(_OUTBOX_LAG).one()
        return {
            "pending": int(row.pending),
            "dead_lettered": int(row.dead_lettered),
            "oldest_pending_at": row.oldest_pending_at,
        }

    def job_runs_latest(self, *, stale_seconds: int) -> list[dict[str, object]]:
        rows = self.session.execute(_JOB_RUNS_LATEST, {"stale_seconds": stale_seconds}).all()
        return [dict(row._mapping) for row in rows]

    def audit_partitions(self) -> tuple[frozenset[str], bool]:
        """Noms des partitions d'`audit_logs`, et si celle par défaut a servi."""
        rows = self.session.execute(_AUDIT_PARTITIONS).all()
        return frozenset(row.relname for row in rows), any(row.in_default for row in rows)

    def job_runs_history(
        self, *, job: str | None, status: str | None, stale_seconds: int, limit: int, offset: int
    ) -> tuple[list[dict[str, object]], int]:
        params = {"job": job, "status": status, "stale_seconds": stale_seconds}
        return self._page(_JOB_RUNS_HISTORY, params, limit=limit, offset=offset)

    def dead_letters(self, *, limit: int, offset: int) -> tuple[list[dict[str, object]], int]:
        return self._page(_DEAD_LETTERS, {}, limit=limit, offset=offset)

    def _page(
        self, query: TextClause, params: dict[str, Any], *, limit: int, offset: int
    ) -> tuple[list[dict[str, object]], int]:
        """Lignes sans la colonne `total` (`count(*) OVER ()`), et ce total.

        Au-delà de la dernière page, aucune ligne ne porte le total : on le relit sur
        la première, pour que l'écran sache combien il y en a.
        """
        rows = self.session.execute(query, {**params, "limit": limit, "offset": offset}).all()
        if not rows and offset:
            first = self.session.execute(query, {**params, "limit": 1, "offset": 0}).all()
            return [], int(first[0].total) if first else 0
        total = int(rows[0].total) if rows else 0
        return [{k: v for k, v in row._mapping.items() if k != "total"} for row in rows], total


# ------------------------------------------------------------ consommation (ADR 0164)

_DATABASE_SIZE = text("SELECT pg_database_size(current_database())")

#: Données, index et TOAST ; les partitions d'une table comptent avec elle.
_LARGEST_TABLES = text(
    """
    SELECT COALESCE(parent.relname, c.relname)::text AS name,
           sum(pg_total_relation_size(c.oid))::bigint AS size_bytes
      FROM pg_catalog.pg_class c
      LEFT JOIN pg_catalog.pg_inherits link ON link.inhrelid = c.oid
      LEFT JOIN pg_catalog.pg_class parent  ON parent.oid = link.inhparent
     WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
     GROUP BY 1
     ORDER BY 2 DESC, 1
     LIMIT :limit
    """
)
_SAVE_DAY = text(
    """
    INSERT INTO platform_usage_daily AS u
      (day, measured_at, cloudinary_state, cloudinary_percent, cloudinary_basis,
       cloudinary_used, cloudinary_limit, cloudinary_as_of, database_bytes, largest_tables,
       disk_total_bytes, disk_free_bytes, disk_percent)
    VALUES (:day, :measured_at, :cloudinary_state, :cloudinary_percent, :cloudinary_basis,
            :cloudinary_used, :cloudinary_limit, :cloudinary_as_of, :database_bytes,
            CAST(:largest_tables AS jsonb), :disk_total_bytes, :disk_free_bytes, :disk_percent)
    ON CONFLICT (day) DO UPDATE SET
      measured_at = EXCLUDED.measured_at,
      cloudinary_state = EXCLUDED.cloudinary_state,
      cloudinary_percent = EXCLUDED.cloudinary_percent,
      cloudinary_basis = EXCLUDED.cloudinary_basis,
      cloudinary_used = EXCLUDED.cloudinary_used,
      cloudinary_limit = EXCLUDED.cloudinary_limit,
      cloudinary_as_of = EXCLUDED.cloudinary_as_of,
      database_bytes = EXCLUDED.database_bytes,
      largest_tables = EXCLUDED.largest_tables,
      disk_total_bytes = EXCLUDED.disk_total_bytes,
      disk_free_bytes = EXCLUDED.disk_free_bytes,
      disk_percent = EXCLUDED.disk_percent
    """
)
_LATEST_DAY = text("SELECT * FROM platform_usage_daily ORDER BY day DESC LIMIT 1")
_FIRST_MEASURE = text("SELECT min(day) FROM platform_usage_daily")
_MONTHS = text(
    """
    SELECT day, database_bytes FROM (
      SELECT DISTINCT ON (date_trunc('month', day)) day, database_bytes
        FROM platform_usage_daily ORDER BY date_trunc('month', day), day
    ) firsts
    ORDER BY day DESC LIMIT :limit
    """
)
_ALERT_COLUMNS = "id, key, detail, opened_at, last_notified_at, resolved_at"
_OPEN_ALERTS = text(
    f"SELECT {_ALERT_COLUMNS} FROM platform_alerts WHERE resolved_at IS NULL "
    "ORDER BY opened_at, key"
)
_UNTOLD_RESOLUTIONS = text(
    f"SELECT {_ALERT_COLUMNS} FROM platform_alerts WHERE resolved_at IS NOT NULL "
    "AND last_notified_at IS NOT NULL AND resolution_notified_at IS NULL ORDER BY resolved_at, key"
)
_RAISE_ALERT = text(
    """
    INSERT INTO platform_alerts (key, detail, opened_at) VALUES (:key, :detail, :now)
    ON CONFLICT (key) WHERE resolved_at IS NULL DO UPDATE SET
      detail = EXCLUDED.detail
    """
)
_RESOLVE_ALERT = text(
    """
    UPDATE platform_alerts
       SET resolved_at = :now,
           resolution_notified_at = CASE WHEN :quiet THEN CAST(:now AS timestamptz) END
     WHERE key = :key AND resolved_at IS NULL;
    """
)
_MARK_NOTIFIED = text(
    """
    UPDATE platform_alerts SET last_notified_at = :now WHERE id = ANY(:ids);
    """
)
_MARK_RESOLUTION = text(
    """
    UPDATE platform_alerts SET resolution_notified_at = :now WHERE id = ANY(:ids);
    """
)


class UsageRepository:
    """Relevés et alertes de la plateforme, sous `coges_app_platform` seulement."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def database_bytes(self) -> int:
        return int(self.session.execute(_DATABASE_SIZE).scalar_one())

    def largest_tables(self, *, limit: int) -> list[dict[str, object]]:
        rows = self.session.execute(_LARGEST_TABLES, {"limit": limit}).all()
        return [{"name": row.name, "size_bytes": int(row.size_bytes)} for row in rows]

    def save_day(self, values: dict[str, Any]) -> None:
        tables = json.dumps(values["largest_tables"])
        self.session.execute(_SAVE_DAY, {**values, "largest_tables": tables})

    def latest_day(self) -> Any | None:
        return self.session.execute(_LATEST_DAY).one_or_none()

    def first_measure(self) -> date | None:
        found: date | None = self.session.execute(_FIRST_MEASURE).scalar_one()
        return found

    def months(self, *, limit: int) -> list[Any]:
        """Le premier relevé de chaque mois, du plus ancien au plus récent."""
        return list(reversed(self.session.execute(_MONTHS, {"limit": limit}).all()))

    def open_alerts(self) -> list[Any]:
        return list(self.session.execute(_OPEN_ALERTS).all())

    def untold_resolutions(self) -> list[Any]:
        """Alertes finies dont l'équipe a reçu le début, pas encore la fin."""
        return list(self.session.execute(_UNTOLD_RESOLUTIONS).all())

    def raise_alert(self, key: str, detail: str, now: datetime) -> None:
        self.session.execute(_RAISE_ALERT, {"key": key, "detail": detail, "now": now})

    def resolve_alert(self, key: str, now: datetime, *, quiet: bool) -> None:
        self.session.execute(_RESOLVE_ALERT, {"key": key, "now": now, "quiet": quiet})

    def mark_notified(self, ids: list[UUID], now: datetime) -> None:
        self.session.execute(_MARK_NOTIFIED, {"ids": ids, "now": now})

    def mark_resolution_notified(self, ids: list[UUID], now: datetime) -> None:
        self.session.execute(_MARK_RESOLUTION, {"ids": ids, "now": now})
