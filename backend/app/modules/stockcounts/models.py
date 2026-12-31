"""Modèles du module Stockcounts. Privés : aucun autre module ne les importe."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Numeric, Text, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import NOW, IdentifiedTenantBase


class StockCount(IdentifiedTenantBase):
    """Un inventaire : son lieu (ou les deux), son étendue, qui l'a ouvert et fermé."""

    __tablename__ = "stock_counts"

    count_no: Mapped[str] = mapped_column(Text)
    store_location_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    reserve_location_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    #: Catégories choisies, sous-catégories comprises ; vide = tout le stock.
    category_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)))
    print_expected: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(Text, server_default="open")
    opened_by: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StockCountLine(IdentifiedTenantBase):
    """Un article dans un lieu. Les champs `counted_*` viennent de la dernière saisie,
    reportée par `stock_count_entries_apply` : le service ne les écrit jamais."""

    __tablename__ = "stock_count_lines"

    count_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    product_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    location_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    counted_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    counted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    counted_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    remark: Mapped[str | None] = mapped_column(Text)
    #: Stock du lieu à l'heure du comptage, figé à la validation.
    expected_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    #: Non compté, passé à 0 à la validation.
    zeroed: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)


class StockCountEntry(IdentifiedTenantBase):
    """Une saisie. Append-only : la dernière compte, les autres restent."""

    __tablename__ = "stock_count_entries"

    line_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    #: `None` : la ligne redevient « non comptée ».
    qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    counted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("clock_timestamp()")
    )
    source: Mapped[str] = mapped_column(Text)
    remark: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("clock_timestamp()")
    )
