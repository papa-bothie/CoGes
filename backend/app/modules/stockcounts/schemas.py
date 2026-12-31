"""Schémas du module Stockcounts (inventaire physique, ADR 0157).

Quantités en chaînes dans le JSON. La valeur d'un écart et les totaux de valeur portent
`ARTICLE_COST` : le router les masque sans `costs:read` (ADR 0137).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.clock import ZonedDatetime
from app.core.costs import ARTICLE_COST
from app.core.money import Amount, Quantity
from app.modules.products.schemas import ProductPhoto, ProductUnit

type Place = Literal["store", "reserve"]
type CountPlace = Literal["store", "reserve", "both"]
type CountStatus = Literal["open", "validated", "abandoned"]
type EntrySource = Literal["manual", "import", "zeroed"]
type LineFilter = Literal["all", "gap", "uncounted", "counted"]
type LineSort = Literal["name", "gap_value"]

MAX_CATEGORIES = 200
Remark = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
#: `numeric(14,3)` : onze chiffres avant la virgule.
MAX_QTY = Decimal("99999999999")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StockCountCreate(_Strict):
    place: CountPlace = "store"
    #: Vide : tout le stock. Une catégorie prend ses sous-catégories avec elle.
    category_ids: Annotated[list[UUID], Field(max_length=MAX_CATEGORIES)] = []
    print_expected: bool = True


class StockCountEntryCreate(_Strict):
    product_id: UUID
    #: Facultatif quand l'inventaire ne porte que sur un lieu.
    place: Place | None = None
    #: 0 est permis ; `null` remet l'article à « non compté ».
    qty: Quantity | None
    #: Heure du comptage, si elle n'est pas celle de la saisie.
    counted_at: ZonedDatetime | None = None
    remark: Remark | None = None

    @model_validator(mode="after")
    def _qty_in_range(self) -> Self:
        if self.qty is not None and not 0 <= self.qty <= MAX_QTY:
            raise ValueError("La quantité comptée doit être 0 ou plus.")
        return self


class StockCountValidate(_Strict):
    #: Passer à 0 les articles non comptés. Par défaut, ils restent tels quels.
    zero_uncounted: bool = False


class StockCountRead(_Strict):
    id: UUID
    count_no: str
    place: CountPlace
    status: CountStatus
    category_ids: list[UUID]
    #: Vide : tout le stock.
    category_names: list[str]
    print_expected: bool
    opened_at: datetime
    opened_by_name: str
    closed_at: datetime | None
    closed_by_name: str | None
    line_count: int
    counted_count: int


class StockCountPage(_Strict):
    items: list[StockCountRead]
    page: int
    page_size: int
    total: int


class StockCountTotals(_Strict):
    """Les écarts de tout l'inventaire, quels que soient les filtres de la liste."""

    gap_count: int
    #: Articles qui manquent, articles en trop.
    missing_count: int
    surplus_count: int
    missing_value: Annotated[Amount | None, ARTICLE_COST]
    surplus_value: Annotated[Amount | None, ARTICLE_COST]
    #: Écarts sans valeur : leur prix d'achat n'est pas connu.
    unvalued_count: int


class StockCountLineRead(_Strict):
    id: UUID
    product_id: UUID
    product_name: str
    sku: str
    barcode: str | None
    unit: ProductUnit
    photo: ProductPhoto | None
    category_id: UUID | None
    category_name: str | None
    place: Place
    #: Stock du lieu à l'heure du comptage ; non compté : le stock actuel.
    expected_qty: Quantity
    counted_qty: Quantity | None
    gap: Quantity | None
    gap_value: Annotated[Amount | None, ARTICLE_COST]
    counted_at: datetime | None
    counted_by_name: str | None
    remark: str | None
    zeroed: bool


class StockCountLinePage(_Strict):
    items: list[StockCountLineRead]
    page: int
    page_size: int
    total: int
    totals: StockCountTotals


class StockCountEntryRead(_Strict):
    id: UUID
    qty: Quantity | None
    counted_at: datetime
    created_at: datetime
    source: EntrySource
    remark: str | None
    by_name: str


class StockCountEntryList(_Strict):
    items: list[StockCountEntryRead]


class CountImportError(_Strict):
    row: int
    column: str | None
    code: str
    message: str


class CountImportRow(_Strict):
    row: int
    product_name: str
    unit: ProductUnit
    place: Place
    expected_qty: Quantity
    counted_qty: Quantity
    gap: Quantity
    #: Une quantité déjà saisie sera remplacée.
    replaces: Quantity | None


class CountImportReport(_Strict):
    """Lecture d'une feuille remplie, simulée (`dry_run`) ou enregistrée (tout ou rien)."""

    dry_run: bool
    counted_at: datetime
    #: Lignes de la feuille, lignes comptées, lignes laissées vides.
    rows: int
    counted: int
    blank: int
    lines: list[CountImportRow]
    errors: list[CountImportError]
