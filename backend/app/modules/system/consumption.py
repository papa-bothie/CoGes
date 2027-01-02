"""Consommation de la plateforme et alertes de l'équipe (ADR 0164).

Chaque matin, le worker relève Cloudinary, la base et le disque, puis juge les seuils. Une
alerte s'ouvre, reste ouverte tant que la cause dure, puis se ferme. L'e-mail part au début,
tous les sept jours ensuite, et à la fin. Une mesure impossible ne change rien : ni alerte,
ni « revenu à la normale ».

Aucune donnée d'une entreprise : des tailles, des pourcentages, des noms de tables et de
tâches.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core import mailer
from app.core.config import get_settings
from app.core.deps import platform_transaction
from app.core.display import dmy
from app.modules.system import service
from app.modules.system.repository import PlatformHealthRepository, UsageRepository
from app.modules.system.schemas import (
    CloudinaryUsage,
    DatabaseMonth,
    DiskUsage,
    JobHealth,
    OpenAlert,
    PlatformUsage,
    TableSize,
    UsageDay,
)
from app.workers.beat import USAGE_DAILY

CLOUDINARY_THRESHOLD = 80
DISK_THRESHOLD = 85
REMINDER_DAYS = 7
LARGEST_TABLES = 10
MONTHS_SHOWN = 24

#: Le jour d'un relevé et l'heure des e-mails : ceux de l'équipe.
TEAM_ZONE = ZoneInfo("Africa/Dakar")

CLOUDINARY = "cloudinary"
DISK = "disk"
AUDIT_PARTITION = "audit_partition"
JOB_PREFIX = "job:"

_BASIS_WORDS = {
    "credits": "crédits",
    "transformations": "transformations d'images",
    "bandwidth": "trafic",
    "storage": "stockage",
}


def disk_percent(total: int, free: int, used: int) -> int:
    """Comme `df` : la part de ce qui est utilisable, arrondie au-dessus."""
    usable = used + free
    return min(100, math.ceil(used * 100 / usable)) if usable > 0 and total > 0 else 100


@dataclass(slots=True)
class Judgement:
    """Ce que dit la matinée, clé par clé. Une clé absente des trois reste comme elle est."""

    active: dict[str, str] = field(default_factory=dict)
    cleared: set[str] = field(default_factory=set)
    #: Fermées sans e-mail : ce n'est pas une guérison.
    dropped: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class Notice:
    """L'e-mail dû, et les lignes à marquer une fois qu'il est parti."""

    subject: str
    body: str
    notified: list[UUID]
    resolved: list[UUID]


def _when(moment: datetime) -> str:
    local = moment.astimezone(TEAM_ZONE)
    return f"{dmy(local.date())} à {local:%H:%M}"


def _judge_cloudinary(judgement: Judgement, usage: CloudinaryUsage) -> None:
    if usage.state == "not_configured":
        judgement.dropped.add(CLOUDINARY)
    elif usage.percent is not None:
        if usage.percent >= CLOUDINARY_THRESHOLD:
            basis = _BASIS_WORDS.get(usage.basis or "", usage.basis)
            judgement.active[CLOUDINARY] = (
                f"Photos (Cloudinary) : {math.floor(usage.percent)} % de la limite ({basis})."
            )
        else:
            judgement.cleared.add(CLOUDINARY)


def _judge_disk(judgement: Judgement, disk: DiskUsage | None) -> None:
    if disk is None:
        return
    if disk.percent >= DISK_THRESHOLD:
        free = f"{disk.free_bytes / 1024**3:.1f}".replace(".", ",")
        judgement.active[DISK] = (
            f"Disque du serveur : plein à {disk.percent} %, il reste {free} Go."
        )
    else:
        judgement.cleared.add(DISK)


def _judge_partitions(judgement: Judgement, problems: list[str]) -> None:
    if not problems:
        judgement.cleared.add(AUDIT_PARTITION)
        return
    months = [
        f"{code[-2:]}/{code[-7:-3]}"
        for code in problems
        if code.startswith("audit_partition_missing:")
    ]
    detail = f"Journal d'audit : partition manquante ({', '.join(months)})."
    if "audit_default_not_empty" in problems:
        detail += " Le journal s'écrit déjà dans la partition par défaut : lignes à déplacer."
    judgement.active[AUDIT_PARTITION] = detail


def _judge_job(
    judgement: Judgement,
    job: JobHealth,
    *,
    now: datetime,
    first_measure: date | None,
    sentry: bool,
) -> None:
    """« N'a pas tourné » d'abord : Sentry ne le voit pas. Un plantage, seulement sans Sentry."""
    key = f"{JOB_PREFIX}{job.job}"
    window = timedelta(hours=job.window_hours)
    if job.last_started_at is None:
        # Installation ou mise à jour récente : la tâche n'a pas encore eu son heure.
        if first_measure is not None and now.date() - first_measure > window:
            judgement.active[key] = f"Tâche de nuit « {job.job} » : jamais exécutée."
    elif now - job.last_started_at > window:
        judgement.active[key] = (
            f"Tâche de nuit « {job.job} » : pas exécutée depuis le {_when(job.last_started_at)}."
        )
    elif job.healthy:
        judgement.cleared.add(key)
    elif sentry:
        judgement.dropped.add(key)
    else:
        judgement.active[key] = f"Tâche de nuit « {job.job} » : en échec."


def record_day(
    *, cloudinary: CloudinaryUsage, disk: DiskUsage | None, now: datetime | None = None
) -> None:
    """Garde le relevé du jour (réécrit s'il existe), puis ouvre et ferme les alertes."""
    current = now or datetime.now(UTC)
    sentry = bool(dsn.get_secret_value()) if (dsn := get_settings().sentry_dsn) else False
    with platform_transaction() as session:
        usage = UsageRepository(session)
        usage.save_day(
            {
                "day": current.astimezone(TEAM_ZONE).date(),
                "measured_at": current,
                "cloudinary_state": cloudinary.state,
                "cloudinary_percent": cloudinary.percent,
                "cloudinary_basis": cloudinary.basis,
                "cloudinary_used": cloudinary.used,
                "cloudinary_limit": cloudinary.limit,
                "cloudinary_as_of": cloudinary.as_of,
                "database_bytes": usage.database_bytes(),
                "largest_tables": usage.largest_tables(limit=LARGEST_TABLES),
                "disk_total_bytes": disk.total_bytes if disk else None,
                "disk_free_bytes": disk.free_bytes if disk else None,
                "disk_percent": disk.percent if disk else None,
            }
        )
        judgement = Judgement()
        _judge_cloudinary(judgement, cloudinary)
        _judge_disk(judgement, disk)
        health = PlatformHealthRepository(session)
        _judge_partitions(judgement, service.partition_problems(health, current))
        jobs = [job for job in service.jobs_health(health, current) if job.job != USAGE_DAILY]
        first = usage.first_measure()
        for job in jobs:
            _judge_job(judgement, job, now=current, first_measure=first, sentry=sentry)
        known = {f"{JOB_PREFIX}{job.job}" for job in jobs}
        for key, detail in judgement.active.items():
            usage.raise_alert(key, detail, current)
        for alert in usage.open_alerts():
            retired = alert.key.startswith(JOB_PREFIX) and alert.key not in known
            if alert.key in judgement.cleared:
                usage.resolve_alert(alert.key, current, quiet=False)
            elif alert.key in judgement.dropped or retired:
                usage.resolve_alert(alert.key, current, quiet=True)


def _reminder_due(alert: Any, today: date) -> bool:
    if alert.last_notified_at is None:
        return True
    told: date = alert.last_notified_at.astimezone(TEAM_ZONE).date()
    return today - told >= timedelta(days=REMINDER_DAYS)


def due_notice(now: datetime) -> Notice | None:
    """L'e-mail à envoyer maintenant : un seul, qui regroupe tout ; `None` s'il n'y a rien."""
    today = now.astimezone(TEAM_ZONE).date()
    with platform_transaction() as session:
        usage = UsageRepository(session)
        alerts = [alert for alert in usage.open_alerts() if _reminder_due(alert, today)]
        resolved = usage.untold_resolutions()
    if not alerts and not resolved:
        return None
    new = [alert for alert in alerts if alert.last_notified_at is None]
    lasting = [alert for alert in alerts if alert.last_notified_at is not None]
    blocks: list[str] = []
    if new:
        blocks.append("À regarder :\n" + "\n".join(f"- {alert.detail}" for alert in new))
    if lasting:
        blocks.append(
            "Toujours en cours :\n"
            + "\n".join(f"- {a.detail} Depuis le {_when(a.opened_at)}." for a in lasting)
        )
    if resolved:
        blocks.append(
            "Revenu à la normale :\n"
            + "\n".join(f"- {a.detail} Terminé le {_when(a.resolved_at)}." for a in resolved)
        )
    if len(alerts) > 1:
        subject = f"CoGes — {len(alerts)} alertes à regarder"
    elif alerts:
        subject = "CoGes — une alerte à regarder" if new else "CoGes — une alerte dure toujours"
    else:
        subject = "CoGes — revenu à la normale"
    blocks.append("Le détail est dans l'administration, page Système.")
    return Notice(
        subject=subject,
        body="\n\n".join(blocks),
        notified=[alert.id for alert in alerts],
        resolved=[alert.id for alert in resolved],
    )


def mark_sent(notice: Notice, now: datetime) -> None:
    with platform_transaction() as session:
        usage = UsageRepository(session)
        usage.mark_notified(notice.notified, now)
        usage.mark_resolution_notified(notice.resolved, now)


def _email_missing() -> Literal["address", "smtp"] | None:
    if not (get_settings().platform_alert_email or "").strip():
        return "address"
    return None if mailer.is_configured() else "smtp"


def read_usage(session: Session) -> PlatformUsage:
    """Ce que montre la page Système : le dernier relevé, la courbe et les alertes."""
    repository = UsageRepository(session)
    row = repository.latest_day()
    latest = None
    if row is not None:
        latest = UsageDay(
            day=row.day,
            measured_at=row.measured_at,
            cloudinary=CloudinaryUsage(
                state=row.cloudinary_state,
                percent=row.cloudinary_percent,
                basis=row.cloudinary_basis,
                used=row.cloudinary_used,
                limit=row.cloudinary_limit,
                as_of=row.cloudinary_as_of,
            ),
            database_bytes=row.database_bytes,
            largest_tables=[TableSize.model_validate(item) for item in row.largest_tables],
            disk=None
            if row.disk_percent is None
            else DiskUsage(
                total_bytes=row.disk_total_bytes,
                free_bytes=row.disk_free_bytes,
                percent=row.disk_percent,
            ),
        )
    return PlatformUsage(
        latest=latest,
        months=[
            DatabaseMonth(day=month.day, database_bytes=month.database_bytes)
            for month in repository.months(limit=MONTHS_SHOWN)
        ],
        alerts=[
            OpenAlert(
                key=alert.key,
                detail=alert.detail,
                opened_at=alert.opened_at,
                last_notified_at=alert.last_notified_at,
            )
            for alert in repository.open_alerts()
        ],
        email_missing=_email_missing(),
        cloudinary_threshold=CLOUDINARY_THRESHOLD,
        disk_threshold=DISK_THRESHOLD,
    )
