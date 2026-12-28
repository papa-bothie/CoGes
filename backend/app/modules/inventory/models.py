"""Modèles du module Inventory. Privés : aucun autre module ne les importe.

Deux tables aux statuts opposés (et, depuis l'ADR 0148, les lieux et leurs transferts) :

* `inventory_movements` est la **source de vérité**, append-only. Elle ne se corrige
  pas : on lui ajoute un mouvement inverse ou un ajustement.
* `product_stock` est une **projection**, maintenue par le trigger `t20_inv_apply`.
  Aucun code applicatif ne l'écrit (§ 5.6) — pas même ce module.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, Computed, DateTime, Numeric, Text
from sqlalchemy.dialects.postgresql import ENUM as PG_ENUM
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import NOW, IdentifiedTenantBase, TenantBase

#: L'ENUM `movement_type` est créé par la révision 0001, pas par l'ORM
#: (`create_type=False`). Déclaré ici pour que psycopg envoie le bon type : sans
#: lui, PostgreSQL refuse un `character varying` sur une colonne ENUM.
MOVEMENT_TYPE = PG_ENUM(
    "initial",
    "purchase_in",
    "sale_out",
    "customer_return_in",
    "supplier_return_out",
    "adjustment",
    "loss",
    # Les deux moitiés d'un transfert entre lieux (révision 0058, ADR 0148).
    "transfer_out",
    "transfer_in",
    # Prix d'achat changé : quantité 0, nouveau coût moyen (révision 0064, ADR 0156).
    "cost_revaluation",
    name="movement_type",
    create_type=False,
)

#: Raison d'une correction de stock (révision 0015, ADR 0067).
STOCK_REASON = PG_ENUM(
    "damaged",
    "expired",
    "lost_or_stolen",
    "home_use",
    "count_error",
    "found",
    "supplier_gift",
    name="stock_reason",
    create_type=False,
)


class InventoryMovement(IdentifiedTenantBase):
    """Une ligne du journal de stock. Écrite une fois, jamais modifiée."""

    __tablename__ = "inventory_movements"

    product_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    type: Mapped[str] = mapped_column(MOVEMENT_TYPE)
    qty_delta: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    #: Entrée : coût d'acquisition fourni. Sortie : estampillé au CMP par le
    #: trigger. Inverse : coût du mouvement d'origine (§ 4.8).
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    #: Coût provisoire : entrée sans prix d'achat, ou sortie d'un article qui en attend un.
    #: Passe à faux, avec le vrai coût, par `value_unknown_cost` seulement (ADR 0138).
    cost_unknown: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    ref_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    ref_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    reversal_of_movement_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_code: Mapped[str | None] = mapped_column(STOCK_REASON, nullable=True)
    #: Prix d'achat changé (`cost_revaluation`, ADR 0156) : le coût moyen d'avant, posé par
    #: le trigger, et le motif donné. `None` sur tout autre mouvement.
    previous_unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    cost_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Le lieu du mouvement (ADR 0148). Laissé vide, `t20_inv_apply` y met le Magasin ; un
    #: inverse reprend celui de son origine. Toujours rempli une fois écrit.
    location_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    #: Date **métier** du mouvement, qui fixe l'ordre canonique du recalcul (§ 5.7).
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class ProductStock(TenantBase):
    """Projection du journal. La clé primaire est le produit, pas un `id` propre.

    Elle n'hérite donc pas d'`IdentifiedTenantBase`, et son repository ne peut pas
    s'appuyer sur `TenantRepository`, qui suppose une colonne `id`.
    """

    __tablename__ = "product_stock"

    product_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    qty_on_hand: Mapped[Decimal] = mapped_column(Numeric(14, 3), server_default="0")
    avg_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), server_default="0")
    #: Colonne générée par PostgreSQL : l'ORM la lit, ne l'écrit jamais.
    stock_value: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), Computed("round(qty_on_hand * avg_cost, 2)", persisted=True)
    )
    last_movement_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: Des unités sans prix d'achat sont en stock : l'article attend son prix (ADR 0138).
    cost_pending: Mapped[bool] = mapped_column(Boolean, server_default="false")
    recomputed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class StockLocation(IdentifiedTenantBase):
    """Un lieu où dort le stock : le Magasin (on y vend) ou la Réserve (ADR 0148).

    Créé par la base : le Magasin avec l'entreprise (`companies_create_store`), la Réserve
    par `activate_reserve`. Un lieu ne change ni de nature ni d'entreprise.
    """

    __tablename__ = "stock_locations"

    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class ProductLocationStock(TenantBase):
    """Quantité d'un article dans un lieu. Projection, comme `product_stock` : seul
    `t20_inv_apply` l'écrit, et la somme des lieux vaut le total."""

    __tablename__ = "product_location_stock"

    product_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    location_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    qty_on_hand: Mapped[Decimal] = mapped_column(Numeric(14, 3), server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class StockTransfer(IdentifiedTenantBase):
    """Un transfert entre deux lieux : qui, quand, de, vers. Écrit une fois."""

    __tablename__ = "stock_transfers"

    from_location_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    to_location_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class StockTransferLine(IdentifiedTenantBase):
    """Un article transféré. Ses deux mouvements (`transfer_out`, `transfer_in`) le
    désignent par `ref_type = 'transfer_line'` ; la base exige la paire au COMMIT."""

    __tablename__ = "stock_transfer_lines"

    transfer_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    product_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True))
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 3))
