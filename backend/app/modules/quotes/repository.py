"""Accès aux données du module Quotes. Requêtes filtrées par tenant, aucune règle métier."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ColumnElement, Select, func, or_, select

from app.core.repository import TenantRepository
from app.core.search import name_matches, phone_matches
from app.modules.quotes.models import Quote, QuoteLine


class QuoteRepository(TenantRepository[Quote]):
    model = Quote

    def get_for_update(self, quote_id: UUID) -> Quote | None:
        """Verrouille le devis : deux transformations ou deux modifications se suivent."""
        stmt = (
            self._select()
            .where(Quote.id == quote_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def _filters(
        self,
        *,
        statuses: Sequence[str],
        search: str | None,
        number: str | None,
        customer_ids: Sequence[UUID],
    ) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = []
        if statuses:
            filters.append(Quote.status.in_(list(statuses)))
        if search is not None:
            matches: list[ColumnElement[bool]] = [
                name_matches(Quote.customer_name, search),  # type: ignore[arg-type]
                phone_matches(Quote.customer_phone, search),
            ]
            if number is not None:
                matches.append(Quote.quote_no == number)
            if customer_ids:
                matches.append(Quote.customer_id.in_(list(customer_ids)))
            filters.append(or_(*matches))
        return filters

    def page_filtered(
        self,
        *,
        page: int,
        page_size: int,
        statuses: Sequence[str],
        search: str | None,
        number: str | None,
        customer_ids: Sequence[UUID],
    ) -> tuple[Sequence[Quote], int]:
        filters = self._filters(
            statuses=statuses, search=search, number=number, customer_ids=customer_ids
        )
        stmt: Select[tuple[Quote]] = self._select().where(*filters)
        total = self.session.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
        rows = self.session.execute(
            stmt.order_by(Quote.created_at.desc(), Quote.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
        return list(rows), int(total)

    def to_expire(self, today: date) -> Sequence[Quote]:
        """Devis échus encore ouverts : brouillon, envoyé, en négociation (pas accepté)."""
        stmt = (
            self._select()
            .where(
                Quote.status.in_(("draft", "sent", "negotiating")),
                Quote.valid_until < today,
            )
            .with_for_update(skip_locked=True)
        )
        return list(self.session.execute(stmt).scalars())

    def to_remind(self, today: date, last_day: date) -> Sequence[Quote]:
        """Devis envoyés ou en négociation qui expirent d'ici `last_day`, jamais relancés."""
        stmt = (
            self._select()
            .where(
                Quote.status.in_(("sent", "negotiating")),
                Quote.reminded_at.is_(None),
                Quote.valid_until >= today,
                Quote.valid_until <= last_day,
            )
            .with_for_update(skip_locked=True)
        )
        return list(self.session.execute(stmt).scalars())


class QuoteLineRepository(TenantRepository[QuoteLine]):
    model = QuoteLine

    def live_for(self, quote_id: UUID) -> Sequence[QuoteLine]:
        stmt = (
            self._select()
            .where(QuoteLine.quote_id == quote_id, QuoteLine.removed_at.is_(None))
            .order_by(QuoteLine.position)
        )
        return list(self.session.execute(stmt).scalars())

    def amounts_for_quotes(
        self, quote_ids: Sequence[UUID]
    ) -> dict[UUID, list[tuple[Decimal, Decimal, Decimal, Decimal]]]:
        """Quantité, prix, remise et taux des lignes vivantes de toute une page de devis.

        Une seule requête, quatre colonnes : de quoi calculer les totaux, sans charger les
        lignes entières (une page peut en compter des milliers).
        """
        found: dict[UUID, list[tuple[Decimal, Decimal, Decimal, Decimal]]] = {
            quote_id: [] for quote_id in quote_ids
        }
        if not quote_ids:
            return found
        stmt = (
            select(
                QuoteLine.quote_id,
                QuoteLine.qty,
                QuoteLine.unit_price,
                QuoteLine.discount,
                QuoteLine.tax_rate,
            )
            .where(
                QuoteLine.company_id == self.ctx.company_id,
                QuoteLine.quote_id.in_(list(quote_ids)),
                QuoteLine.removed_at.is_(None),
            )
            .order_by(QuoteLine.quote_id, QuoteLine.position)
        )
        for quote_id, qty, unit_price, discount, tax_rate in self.session.execute(stmt):
            found[quote_id].append((qty, unit_price, discount, tax_rate))
        return found
        stmt = (
            self._select()
            .where(QuoteLine.quote_id.in_(list(quote_ids)), QuoteLine.removed_at.is_(None))
            .order_by(QuoteLine.quote_id, QuoteLine.position)
        )
        for line in self.session.execute(stmt).scalars():
            found[line.quote_id].append(line)
        return found
