"""Schémas du module Deliveries (ADR 0136)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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
type Observation = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
type Reservations = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

#: Lignes d'une vente, bornées comme une page.
MAX_LINES = 200


class DeliveryLineInput(BaseModel):
    """Ce que le bon livre d'une ligne de la vente (ADR 0139). 0 : la ligne ne
    s'imprime pas ; jamais plus que le reste à livrer."""

    model_config = ConfigDict(extra="forbid")

    sale_item_id: UUID
    qty_delivered: Quantity
    observation: Observation | None = None

    @model_validator(mode="after")
    def _not_negative(self) -> Self:
        if self.qty_delivered < 0:
            raise ValueError("La quantité livrée ne peut pas être négative.")
        return self


def _distinct_lines(lines: list[DeliveryLineInput] | None) -> None:
    if lines is not None and len({line.sale_item_id for line in lines}) != len(lines):
        raise ValueError("Une ligne de la vente apparaît deux fois.")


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
    #: Omises : chaque ligne reçoit son reste à livrer. Une ligne absente : 0.
    lines: Annotated[list[DeliveryLineInput], Field(max_length=MAX_LINES)] | None = None

    @model_validator(mode="after")
    def _lines_once(self) -> Self:
        _distinct_lines(self.lines)
        return self


class DeliveryNoteUpdate(_Fields):
    model_config = ConfigDict(extra="forbid")

    show_prices: bool | None = None
    #: Les lignes envoyées seulement changent ; les autres gardent leur quantité.
    lines: Annotated[list[DeliveryLineInput], Field(max_length=MAX_LINES)] | None = None

    @model_validator(mode="after")
    def _no_null_flag(self) -> Self:
        reject_explicit_nulls(self, ("show_prices", "lines"))
        _distinct_lines(self.lines)
        return self


class DeliveryStatusChange(BaseModel):
    """En cours, livré (date et récepteur exigés, L3 ; réserves facultatives, ADR 0139)
    ou annulé (tant que pas livré)."""

    model_config = ConfigDict(extra="forbid")

    status: DeliveryTarget
    delivered_at: ZonedDatetime | None = None
    recipient_name: PersonName | None = None
    reservations: Reservations | None = None

    @model_validator(mode="after")
    def _delivered_needs_who_and_when(self) -> Self:
        if self.status == "delivered" and (
            self.delivered_at is None or not (self.recipient_name or "").strip()
        ):
            raise ValueError("Pour « livré », donnez la date et le nom de qui a reçu.")
        if self.status != "delivered" and self.reservations:
            raise ValueError("Les réserves se notent au passage à « livré ».")
        return self


class DeliveryLineRead(BaseModel):
    """Une ligne du bordereau (ADR 0139) : commandé (vendu − rendu), livré par ce bon,
    reste à livrer après ce bon et ceux d'avant. Nom et prix lus sur la vente."""

    model_config = ConfigDict(extra="forbid")

    sale_item_id: UUID
    product_id: UUID
    name: str
    description: str | None
    unit: ProductUnit
    qty_ordered: Quantity
    qty_delivered: Quantity
    qty_remaining: Quantity
    observation: str | None
    unit_price: Amount
    #: Montant de ce qui est livré : le total de la ligne au prorata.
    amount: Amount


class DeliveryRemainingLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sale_item_id: UUID
    product_id: UUID
    name: str
    description: str | None
    unit: ProductUnit
    qty_ordered: Quantity
    qty_remaining: Quantity


class DeliveryRemaining(BaseModel):
    """Ce qui reste à livrer d'une vente : de quoi préremplir un nouveau bon."""

    model_config = ConfigDict(extra="forbid")

    sale_id: UUID
    lines: list[DeliveryRemainingLine]
    has_remaining: bool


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
    reservations: str | None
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
