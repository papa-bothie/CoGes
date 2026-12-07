"""Accès aux données du module Deliveries. Requêtes filtrées par tenant."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ColumnElement, and_, case, func, literal, or_, select, tuple_

from app.core.repository import TenantRepository
from app.core.search import name_matches, phone_matches
from app.modules.deliveries.models import DeliveryNote, DeliveryNoteLine

#: « À livrer » d'abord (L5), puis en cours, puis ce qui est fini.
_STATUS_ORDER = case(
    {"to_deliver": 0, "in_transit": 1, "delivered": 2, "cancelled": 3},
    value=DeliveryNote.status,
    else_=4,
)


class DeliveryNoteRepository(TenantRepository[DeliveryNote]):
    model = DeliveryNote

    def get_for_update(self, note_id: UUID) -> DeliveryNote | None:
        stmt = (
            self._select()
            .where(DeliveryNote.id == note_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def all_for_sale(self, sale_id: UUID) -> Sequence[DeliveryNote]:
        """Les bons de la vente : à livrer et en cours d'abord, puis livrés et annulés,
        du plus récent au plus ancien."""
        stmt = (
            self._select()
            .where(DeliveryNote.sale_id == sale_id)
            .order_by(_STATUS_ORDER, DeliveryNote.created_at.desc(), DeliveryNote.id.desc())
        )
        return list(self.session.execute(stmt).scalars())

    def page_filtered(
        self,
        *,
        page: int,
        page_size: int,
        statuses: Sequence[str],
        search: str | None,
        number: str | None,
        sale_ids: Sequence[UUID],
    ) -> tuple[Sequence[DeliveryNote], int]:
        filters: list[ColumnElement[bool]] = []
        if statuses:
            filters.append(DeliveryNote.status.in_(list(statuses)))
        if search is not None:
            found: list[ColumnElement[bool]] = [
                name_matches(DeliveryNote.recipient_name, search),  # type: ignore[arg-type]
                phone_matches(DeliveryNote.recipient_phone, search),
            ]
            if number is not None:
                found.append(DeliveryNote.delivery_no == number)
            if sale_ids:
                found.append(DeliveryNote.sale_id.in_(list(sale_ids)))
            filters.append(or_(*found))
        stmt = self._select().where(*filters)
        total = self.session.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
        rows = self.session.execute(
            stmt.order_by(_STATUS_ORDER, DeliveryNote.created_at.desc(), DeliveryNote.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
        return list(rows), int(total)


class DeliveryNoteLineRepository(TenantRepository[DeliveryNoteLine]):
    model = DeliveryNoteLine

    def for_note(self, note_id: UUID) -> dict[UUID, DeliveryNoteLine]:
        """Les lignes du bon, par ligne de vente."""
        stmt = self._select().where(DeliveryNoteLine.delivery_note_id == note_id)
        return {line.sale_item_id: line for line in self.session.execute(stmt).scalars()}

    def for_note_for_update(self, note_id: UUID) -> dict[UUID, DeliveryNoteLine]:
        stmt = (
            self._select()
            .where(DeliveryNoteLine.delivery_note_id == note_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return {line.sale_item_id: line for line in self.session.execute(stmt).scalars()}

    def on_live_notes(
        self, sale_id: UUID, *, exclude_note_id: UUID | None = None
    ) -> dict[UUID, Decimal]:
        """Quantité portée par les bons non annulés de la vente, par ligne de vente."""
        filters: list[ColumnElement[bool]] = [
            DeliveryNote.sale_id == sale_id,
            DeliveryNote.status != "cancelled",
        ]
        if exclude_note_id is not None:
            filters.append(DeliveryNote.id != exclude_note_id)
        return self._sums(filters)

    def up_to(self, note: DeliveryNote) -> dict[UUID, Decimal]:
        """Ce que portent ce bon et les bons non annulés créés avant lui : le « reste à
        livrer » imprimé sur un bordereau ne bouge pas quand un bon suivant arrive."""
        earlier = tuple_(DeliveryNote.created_at, DeliveryNote.id) < tuple_(
            literal(note.created_at), literal(note.id)
        )
        return self._sums(
            [
                DeliveryNote.sale_id == note.sale_id,
                or_(
                    DeliveryNote.id == note.id,
                    and_(DeliveryNote.status != "cancelled", earlier),
                ),
            ]
        )

    def _sums(self, filters: list[ColumnElement[bool]]) -> dict[UUID, Decimal]:
        stmt = (
            select(DeliveryNoteLine.sale_item_id, func.sum(DeliveryNoteLine.qty_delivered))
            .join(
                DeliveryNote,
                and_(
                    DeliveryNote.company_id == DeliveryNoteLine.company_id,
                    DeliveryNote.id == DeliveryNoteLine.delivery_note_id,
                ),
            )
            .where(DeliveryNoteLine.company_id == self.ctx.company_id, *filters)
            .group_by(DeliveryNoteLine.sale_item_id)
        )
        return {item: Decimal(qty) for item, qty in self.session.execute(stmt).all()}
