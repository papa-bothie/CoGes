"""Modèles du module Quotes. Privés : aucun autre module ne les importe."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Computed, Date, DateTime, Integer, Numeric, Text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import NOW, IdentifiedTenantBase


class Quote(IdentifiedTenantBase):
    """En-tête d'un devis. Ses totaux se lisent sur ses lignes vivantes, jamais stockés."""

    __tablename__ = "quotes"

    quote_no: Mapped[str] = mapped_column(Text)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    #: Client rapide : la fiche n'est créée qu'à la transformation en vente.
    customer_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    customer_phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    issued_on: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Remise globale (révision 0048) : un montant **ou** un taux, jamais les deux.
    global_discount_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    global_discount_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    status: Mapped[str] = mapped_column(Text)
    #: « Avec TVA » (ADR 0147) : comme `sales.with_vat`, repris à la transformation.
    with_vat: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    #: Posés par `sale_confirm_converts_quote` à la confirmation de la vente, jamais ici.
    sale_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    converted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Relance « expire dans 3 jours » déjà faite : une seule par devis.
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class QuoteLine(IdentifiedTenantBase):
    """Ligne d'un devis : libellé, unité et taux figés à l'écriture de la ligne."""

    __tablename__ = "quote_lines"

    quote_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    position: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    label: Mapped[str] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(Text)
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    discount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    net_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), Computed("round(qty * unit_price - discount, 2)", persisted=True)
    )
    #: TVA de la ligne arrondie au franc : ventes « Avec TVA » des clients entreprises
    #: (révision 0057, ADR 0147) ; au centime partout ailleurs, comme avant.
    tax_whole_franc: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        Computed(
            "round((qty * unit_price - discount) * tax_rate,"
            " CASE WHEN tax_whole_franc THEN 0 ELSE 2 END)",
            persisted=True,
        ),
    )
    line_total: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        Computed(
            "round(qty * unit_price - discount, 2)"
            " + round((qty * unit_price - discount) * tax_rate,"
            " CASE WHEN tax_whole_franc THEN 0 ELSE 2 END)",
            persisted=True,
        ),
    )
    #: Ligne remplacée par une modification : `coges_app` n'a pas de DELETE (T36).
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
