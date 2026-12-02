"""Accès aux données du module Deliveries. Requêtes filtrées par tenant."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import ColumnElement, case, func, or_, select

from app.core.repository import TenantRepository
from app.core.search import name_matches, phone_matches
from app.modules.deliveries.models import DeliveryNote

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

    def live_for_sale(self, sale_id: UUID) -> DeliveryNote | None:
        """Le bon non annulé de la vente : un seul au plus (`delivery_notes_sale_uq`)."""
        stmt = self._select().where(
            DeliveryNote.sale_id == sale_id, DeliveryNote.status != "cancelled"
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def all_for_sale(self, sale_id: UUID) -> Sequence[DeliveryNote]:
        """Les bons de la vente, le vivant d'abord, puis les annulés du plus récent."""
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
