"""Modèles du module Deliveries. Privés : aucun autre module ne les importe."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Numeric, Text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import NOW, IdentifiedTenantBase


class DeliveryNote(IdentifiedTenantBase):
    """Un bon de livraison : un document de la vente, jamais un mouvement de stock.

    Une vente peut en avoir plusieurs (livraison en plusieurs fois, ADR 0139) ; ce que
    chacun livre est dans `delivery_note_lines`, le reste (nom, prix) vient de la vente.
    """

    __tablename__ = "delivery_notes"

    delivery_no: Mapped[str] = mapped_column(Text)
    sale_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    district: Mapped[str | None] = mapped_column(Text, nullable=True)
    landmark: Mapped[str | None] = mapped_column(Text, nullable=True)
    recipient_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    recipient_phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    courier: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, server_default="to_deliver")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Réserves du client, saisies au passage à « livré » (ADR 0139).
    reservations: Mapped[str | None] = mapped_column(Text, nullable=True)
    show_prices: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_by: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class DeliveryNoteLine(IdentifiedTenantBase):
    """Ce qu'un bon livre d'une ligne de la vente (révision 0051, ADR 0139).

    `delivery_note_lines_guard` refuse une quantité au-delà du reste à livrer (`CG065`)
    et toute écriture sur un bon livré ou annulé (`CG064`). Jamais supprimée.
    """

    __tablename__ = "delivery_note_lines"

    delivery_note_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    sale_item_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    qty_delivered: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    observation: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
