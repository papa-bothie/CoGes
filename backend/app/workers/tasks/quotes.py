"""Devis de la nuit (ADR 0136) : expiration et relance du commerçant.

Une entreprise après l'autre, chacune dans sa transaction. Les deux gestes sont
idempotents : un devis expiré ne l'est qu'une fois, une relance est marquée
(`reminded_at`) dans la même transaction que son alerte. La relance va **au commerçant**,
jamais au client : CoGes n'écrit à personne en dehors de la boutique.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

from app.core.tenancy import TenantContext, tenant_transaction
from app.modules.notifications import service as notifications_service
from app.modules.notifications.push import expiry_words, quote_expiring
from app.modules.notifications.schemas import NotificationType
from app.modules.quotes import service as quotes_service
from app.modules.quotes.documents import short_no
from app.workers.beat import QUOTES_DAILY
from app.workers.celery_app import celery_app
from app.workers.jobs import tracked_job
from app.workers.tenants import each_company


@celery_app.task(name="quotes.daily")
@tracked_job("quotes.daily", ping_as=QUOTES_DAILY)
def quotes_daily(company_id: str, today: str | None = None) -> int:
    """Expire les devis échus puis relance ceux qui expirent dans 3 jours. Rend le
    nombre de relances écrites."""
    ctx = TenantContext.bootstrap(UUID(company_id))
    reference = date.fromisoformat(today) if today else None
    sent = 0
    with tenant_transaction(ctx) as session:
        quotes_service.expire_overdue(session, ctx, reference)
        for quote in quotes_service.take_reminders(session, ctx, reference):
            number = short_no(quote.quote_no)
            sent += notifications_service.notify(
                session,
                ctx,
                notification_type=NotificationType.QUOTE_EXPIRING,
                title=f"Le devis n° {number} expire {expiry_words(quote.days_left)}",
                body="Pensez à relancer votre client avant la fin de sa validité.",
                entity_id=str(quote.quote_id),
                data={"quote_id": str(quote.quote_id), "quote_no": quote.quote_no},
                push=quote_expiring(number, quote.quote_id, quote.days_left),
            )
    return sent


@celery_app.task(name=QUOTES_DAILY)
@tracked_job(QUOTES_DAILY)
def quotes_daily_all() -> int:
    """Éventail : un passage par entreprise."""
    count = 0
    for company_id in each_company():
        quotes_daily.delay(str(company_id))
        count += 1
    return count
