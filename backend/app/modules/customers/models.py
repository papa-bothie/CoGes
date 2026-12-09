"""Modèles du module Customers. Privés : aucun autre module ne les importe."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Numeric, Text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import NOW, IdentifiedTenantBase


class Customer(IdentifiedTenantBase):
    """Client de l'entreprise : coordonnées et encours autorisé."""

    __tablename__ = "customers"

    code: Mapped[str | None] = mapped_column(Text, nullable=True)
    name: Mapped[str] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: NULL = aucun plafond de crédit. 0 = crédit interdit. Les deux sont voulus.
    credit_limit: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    #: « Facturer avec TVA (client entreprise) » et ses numéros (ADR 0147).
    vat_liable: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    ninea: Mapped[str | None] = mapped_column(Text, nullable=True)
    trade_register: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Dernière relance WhatsApp (ADR 0143) : posées ensemble, jamais lues par une tâche.
    last_reminded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_reminded_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
