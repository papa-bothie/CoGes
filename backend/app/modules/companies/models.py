"""Modèles du module Companies — racine de l'isolation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CHAR, DateTime, Integer, LargeBinary, String, Text
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.database import Base


class Company(Base):
    """Entreprise. Seule table tenant-scoped sans colonne `company_id` : elle est
    protégée par une politique sur `id`, qui empêche l'énumération des tenants."""

    __tablename__ = "companies"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(String(3))
    timezone: Mapped[str] = mapped_column(Text)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Coordonnées imprimées sur le reçu (révision 0016, ADR 0070), toutes facultatives.
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    wave_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    ninea: Mapped[str | None] = mapped_column(Text, nullable=True)
    rc: Mapped[str | None] = mapped_column(Text, nullable=True)
    receipt_footer: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Adresse e-mail de la boutique, en tête des documents A4 (révision 0051, ADR 0139).
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    # `trial`, `active` ou `suspended` (révision 0026, ADR 0089). Lu ici, jamais écrit :
    # seule l'administration de la plateforme le change (trigger `companies_status_guard`).
    status: Mapped[str] = mapped_column(
        ENUM("trial", "active", "suspended", name="company_status", create_type=False),
        server_default=text("'active'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CompanyLogo(Base):
    """Logo de l'entreprise, ré-encodé en PNG (révision 0036, ADR 0111).

    Une ligne par entreprise ; « retiré » = `png` et ses colonnes à `NULL` (`coges_app`
    n'a pas de DELETE). Jamais chargé avec `companies` : table à part.
    """

    __tablename__ = "company_logos"

    company_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    png: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    sha256: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    byte_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
