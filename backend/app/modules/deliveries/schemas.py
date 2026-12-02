"""Schémas du module Deliveries (ADR 0136)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.core.clock import ZonedDatetime
from app.core.money import Amount, Quantity
from app.core.validation import reject_explicit_nulls
from app.modules.products.schemas import ProductUnit

type DeliveryStatus = Literal["to_deliver", "in_transit", "delivered", "cancelled"]
type DeliveryTarget = Literal["in_transit", "delivered", "cancelled"]

#: Un bon se modifie et change de statut tant qu'il n'est ni livré ni annulé.
OPEN_STATUSES: frozenset[str] = frozenset({"to_deliver", "in_transit"})


type Address = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
type District = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
type PersonName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
type PersonPhone = Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)]
type Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class _Fields(BaseModel):
    address: Address | None = None
    district: District | None = None
    landmark: Address | None = None
    recipient_name: PersonName | None = None
    recipient_phone: PersonPhone | None = None
    courier: PersonName | None = None
    note: Note | None = None


class DeliveryNoteCreate(_Fields):
    """Bon d'une vente confirmée. Récepteur omis : le client de la vente."""

    model_config = ConfigDict(extra="forbid")

    sale_id: UUID
    show_prices: bool = False


class DeliveryNoteUpdate(_Fields):
    model_config = ConfigDict(extra="forbid")

    show_prices: bool | None = None

    @model_validator(mode="after")
    def _no_null_flag(self) -> Self:
        reject_explicit_nulls(self, ("show_prices",))
        return self


class DeliveryStatusChange(BaseModel):
    """En cours, livré (date et récepteur exigés, L3) ou annulé (tant que pas livré)."""

    model_config = ConfigDict(extra="forbid")

    status: DeliveryTarget
    delivered_at: ZonedDatetime | None = None
    recipient_name: PersonName | None = None

    @model_validator(mode="after")
    def _delivered_needs_who_and_when(self) -> Self:
        if self.status == "delivered" and (
            self.delivered_at is None or not (self.recipient_name or "").strip()
        ):
            raise ValueError("Pour « livré », donnez la date et le nom de qui a reçu.")
        return self


class DeliveryLineRead(BaseModel):
    """Une ligne de la vente, lue telle quelle : jamais recopiée dans le bon."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    name: str
    description: str | None
    unit: ProductUnit
    qty: Quantity
    unit_price: Amount
    line_total: Amount


class DeliverySaleLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    sale_no: str
    quote_id: UUID | None


class DeliveryNoteRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    delivery_no: str
    status: DeliveryStatus
    sale: DeliverySaleLink
    customer_name: str | None
    customer_phone: str | None
    address: str | None
    district: str | None
    landmark: str | None
    recipient_name: str | None
    recipient_phone: str | None
    courier: str | None
    delivered_at: datetime | None
    note: str | None
    show_prices: bool
    created_at: datetime
    editable: bool


class DeliveryNoteDetail(DeliveryNoteRead):
    lines: list[DeliveryLineRead]
    total: Amount


class DeliveryNotePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[DeliveryNoteRead]
    page: int
    page_size: int
    total: int
