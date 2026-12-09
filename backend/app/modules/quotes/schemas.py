"""Schémas du module Quotes (ADR 0136)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.money import Amount, Quantity, Rate
from app.core.validation import reject_explicit_nulls
from app.modules.products.schemas import ProductUnit

type QuoteStatus = Literal[
    "draft", "sent", "negotiating", "accepted", "refused", "expired", "converted"
]
#: Ce que le commerçant change à la main ; `expired` et `converted` viennent du serveur.
type QuoteStatusTarget = Literal["sent", "negotiating", "accepted", "refused"]

#: Statuts où le devis se modifie encore (D4) ; les autres sont figés.
EDITABLE_STATUSES: frozenset[str] = frozenset({"draft", "sent", "negotiating", "accepted"})
#: Statuts d'où « Transformer en vente » part (D7).
CONVERTIBLE_STATUSES: frozenset[str] = frozenset({"sent", "negotiating", "accepted"})
#: Statuts qui expirent à la date dépassée (D4) : jamais accepté, refusé ni transformé.
EXPIRING_STATUSES: frozenset[str] = frozenset({"draft", "sent", "negotiating"})

DEFAULT_VALIDITY_DAYS = 30
MAX_VALIDITY_DAYS = 365
MAX_LINES = 200

type ValidityDays = Annotated[int, Field(ge=1, le=MAX_VALIDITY_DAYS)]
type QuoteQty = Annotated[Quantity, Field(gt=Decimal("0"))]
type QuotePrice = Annotated[Amount, Field(ge=Decimal("0"))]
type QuoteDiscount = Annotated[Amount, Field(ge=Decimal("0"))]
type CustomerName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
type CustomerPhone = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)
]
type QuoteNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class QuoteLineInput(BaseModel):
    """Une ligne saisie : prix omis = prix du catalogue du moment."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    qty: QuoteQty
    unit_price: QuotePrice | None = None
    discount: QuoteDiscount = Decimal("0")


class GlobalDiscountInput(BaseModel):
    """Remise globale du devis : un montant **ou** un taux (0,1 = 10 %), pas les deux.

    Elle porte sur le hors-taxe des lignes après leurs remises (ADR 0136, retouches).
    """

    model_config = ConfigDict(extra="forbid")

    amount: Annotated[Amount, Field(ge=Decimal("0"))] | None = None
    rate: Annotated[Rate, Field(ge=Decimal("0"), le=Decimal("1"))] | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        if (self.amount is None) == (self.rate is None):
            raise ValueError("Donnez la remise globale en montant ou en pourcentage, pas les deux.")
        return self


class GlobalDiscountRead(BaseModel):
    """La remise globale telle que saisie : `amount` ou `rate`, l'autre à `null`."""

    model_config = ConfigDict(extra="forbid")

    amount: Amount | None
    rate: Rate | None


class _Customer(BaseModel):
    """Un client existant **ou** un client rapide (nom, téléphone facultatif)."""

    customer_id: UUID | None = None
    customer_name: CustomerName | None = None
    customer_phone: CustomerPhone | None = None


class QuoteCreate(_Customer):
    model_config = ConfigDict(extra="forbid")

    validity_days: ValidityDays = DEFAULT_VALIDITY_DAYS
    note: QuoteNote | None = None
    lines: Annotated[list[QuoteLineInput], Field(max_length=MAX_LINES)] = []
    global_discount: GlobalDiscountInput | None = None
    #: « Avec TVA » (mode « clients entreprises », ADR 0147) ; omis : la case du client.
    with_vat: bool | None = None

    @model_validator(mode="after")
    def _one_customer(self) -> Self:
        _check_customer(self.customer_id, self.customer_name, self.customer_phone)
        return self


class QuoteUpdate(_Customer):
    """Modification : champs omis inchangés ; `lines` remplace toutes les lignes.

    `global_discount` à `null` retire la remise globale ; omis, elle reste.
    """

    model_config = ConfigDict(extra="forbid")

    validity_days: ValidityDays | None = None
    note: QuoteNote | None = None
    lines: Annotated[list[QuoteLineInput], Field(max_length=MAX_LINES)] | None = None
    global_discount: GlobalDiscountInput | None = None
    #: « Avec TVA » pour ce devis ; omis, changer de client la remet à sa case.
    with_vat: bool | None = None

    @model_validator(mode="after")
    def _one_customer(self) -> Self:
        reject_explicit_nulls(self, ("validity_days", "lines"))
        touched = self.model_fields_set & {"customer_id", "customer_name", "customer_phone"}
        if touched:
            _check_customer(self.customer_id, self.customer_name, self.customer_phone)
        return self


def _check_customer(customer_id: UUID | None, name: str | None, phone: str | None) -> None:
    if customer_id is not None and (name is not None or phone is not None):
        raise ValueError("Choisissez un client existant ou saisissez un nom, pas les deux.")
    if customer_id is None and name is None:
        raise ValueError("Le devis doit nommer un client.")


class QuoteStatusChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: QuoteStatusTarget


class QuoteSaleLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    sale_no: str
    status: Literal["draft", "confirmed", "cancelled"]


class QuoteLineRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    position: int
    product_id: UUID
    label: str
    unit: ProductUnit
    qty: Quantity
    unit_price: Amount
    discount: Amount
    tax_rate: Rate
    net_amount: Amount
    tax_amount: Amount
    line_total: Amount


class QuoteRead(BaseModel):
    """Devis en liste : l'en-tête et ses totaux, sans ses lignes."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    quote_no: str
    status: QuoteStatus
    customer_id: UUID | None
    #: Nom affiché : celui de la fiche, ou celui du client rapide.
    customer_name: str | None
    customer_phone: str | None
    #: `true` : client rapide, sans fiche (elle sera créée à la transformation).
    is_quick_customer: bool
    issued_on: date
    valid_until: date
    validity_days: int
    #: Jours avant l'expiration (0 = dernier jour), `null` si le devis n'expire plus.
    expires_in_days: int | None
    note: str | None
    subtotal: Amount
    #: Remises de ligne seulement.
    discount_total: Amount
    #: Remise globale saisie, `null` sans remise globale.
    global_discount: GlobalDiscountRead | None
    #: Son montant, réparti sur les lignes (0 sans remise globale).
    global_discount_total: Amount
    #: TVA et total **après** répartition de la remise globale : ceux de la future vente.
    tax_total: Amount
    total: Amount
    line_count: int
    #: La vente née du devis : brouillon en cours ou vente confirmée.
    sale: QuoteSaleLink | None
    sent_at: datetime | None
    converted_at: datetime | None
    created_at: datetime
    editable: bool
    convertible: bool
    #: « Avec TVA » (ADR 0147) : `null` hors du mode « clients entreprises ».
    with_vat: bool | None = None


class QuoteTaxLine(BaseModel):
    """TVA d'un taux, remise globale répartie (ADR 0147)."""

    model_config = ConfigDict(extra="forbid")

    rate: Rate
    base: Amount
    tax: Amount


class QuoteDetail(QuoteRead):
    lines: list[QuoteLineRead]
    tax_breakdown: list[QuoteTaxLine] = []


class QuotePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[QuoteRead]
    page: int
    page_size: int
    total: int


class QuoteConversion(BaseModel):
    """Le brouillon prérempli qui transforme le devis : l'écran de vente s'y ouvre."""

    model_config = ConfigDict(extra="forbid")

    sale_id: UUID
    sale_no: str
