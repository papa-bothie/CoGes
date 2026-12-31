"""Schémas du module Import/Export."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

type ImportKind = Literal["categories", "products", "customers", "suppliers"]
type ReferentialKind = Literal["categories", "products", "customers", "suppliers"]
type ExportFormat = Literal["csv", "xlsx"]
#: Format d'un fichier de la file : les tableurs, et les PDF du comptable (ADR 0114).
type StoredExportFormat = Literal["csv", "xlsx", "pdf"]
#: Documents PDF assez longs pour passer par le worker (ADR 0114).
type PdfExportKind = Literal["sales", "cash", "stock", "expenses", "debts", "purchases"]
#: Le lieu d'un état du stock (ADR 0149), comme `GET /analytics/stock/pdf?location=`.
type StockPlace = Literal["store", "reserve", "all"]
#: Documents qui portent sur une période ; le stock et les dettes sont « à ce jour ».
DATED_PDF_KINDS = ("sales", "cash", "expenses", "purchases")
type ExportStatus = Literal["pending", "ready", "failed", "expired"]

#: Une période d'export de ventes ne dépasse pas un an : au-delà, le fichier
#: approcherait le plafond de 10 Mo de `export_files`.
MAX_EXPORT_DAYS = 366


class ImportRowError(BaseModel):
    """Une erreur, rattachée à sa ligne (l'en-tête est la ligne 1) et à sa colonne."""

    model_config = ConfigDict(extra="forbid")

    row: int
    column: str | None
    code: str
    message: str


class ImportReport(BaseModel):
    """Rapport d'un import, simulé (`dry_run`) ou réel.

    `created` compte les lignes écrites — ou qui l'auraient été, en simulation. Un
    import réel n'écrit rien dès qu'une seule erreur existe (tout ou rien).
    """

    model_config = ConfigDict(extra="forbid")

    kind: ImportKind
    dry_run: bool
    rows: int
    created: int
    errors: list[ImportRowError]

    @property
    def valid(self) -> bool:
        return not self.errors


class ImportFingerprint(BaseModel):
    """Empreinte d'un import pour la clé d'idempotence : le type et le condensat du fichier."""

    model_config = ConfigDict(extra="forbid")

    kind: ImportKind
    sha256: str


class SalesExportCreate(BaseModel):
    """Période d'un export de ventes, dans le fuseau de l'entreprise, bornes incluses."""

    model_config = ConfigDict(extra="forbid")

    date_from: date
    date_to: date
    format: ExportFormat = "xlsx"

    @model_validator(mode="after")
    def _check_period(self) -> SalesExportCreate:
        if self.date_to < self.date_from:
            raise ValueError("date_to : la fin de période précède son début.")
        if (self.date_to - self.date_from).days >= MAX_EXPORT_DAYS:
            raise ValueError(
                f"date_to : une période d'export ne dépasse pas {MAX_EXPORT_DAYS} jours."
            )
        return self


class PdfExportCreate(BaseModel):
    """Document PDF demandé au worker (ADR 0114) : ventes ou caisse, et stock, dépenses ou
    dettes trop longs pour un téléchargement immédiat.

    Période dans le fuseau de l'entreprise, bornes incluses, 366 jours au plus ; exigée
    pour les ventes, la caisse, les dépenses et les achats, refusée pour le stock et les dettes.
    """

    model_config = ConfigDict(extra="forbid")

    kind: PdfExportKind
    date_from: date | None = None
    date_to: date | None = None
    #: L'état du stock d'un lieu, ou des deux en colonnes (ADR 0149) ; stock seulement.
    location: StockPlace | None = None
    #: Les choix de la situation du stock (ADR 0160) ; stock seulement.
    category_ids: Annotated[list[UUID], Field(max_length=100)] | None = None
    in_stock: bool | None = None
    #: Épuisés et bientôt épuisés.
    watch: bool | None = None
    #: Avec ou sans les valeurs ; absent : ce que la personne a le droit de voir.
    values: bool | None = None
    #: Les choix de l'export des achats (ADR 0161), avec `location` ; achats seulement.
    supplier_ids: Annotated[list[UUID], Field(max_length=100)] | None = None
    status: Literal["paid", "partial", "due"] | None = None

    @model_validator(mode="after")
    def _check_period(self) -> PdfExportCreate:
        only_stock = {"category_ids", "in_stock", "watch", "values"} & self.model_fields_set
        if only_stock and self.kind != "stock":
            raise ValueError(f"{min(only_stock)} : seul l'état du stock se filtre ainsi.")
        only_purchases = {"supplier_ids", "status"} & self.model_fields_set
        if only_purchases and self.kind != "purchases":
            raise ValueError(f"{min(only_purchases)} : seuls les achats se filtrent ainsi.")
        if self.location is not None and self.kind not in ("stock", "purchases"):
            raise ValueError("location : seuls l'état du stock et les achats se font par lieu.")
        if self.location == "all" and self.kind == "purchases":
            raise ValueError("location : laissez vide pour les achats de tous les lieux.")
        if self.kind not in DATED_PDF_KINDS:
            if self.date_from is not None or self.date_to is not None:
                raise ValueError("date_from : ce document n'a pas de période, il est à ce jour.")
            return self
        if self.date_from is None or self.date_to is None:
            raise ValueError("date_from : choisissez la période du document.")
        if self.date_to < self.date_from:
            raise ValueError("date_to : la fin de période précède son début.")
        if (self.date_to - self.date_from).days >= MAX_EXPORT_DAYS:
            raise ValueError(
                f"date_to : une période d'export ne dépasse pas {MAX_EXPORT_DAYS} jours."
            )
        return self


class ExportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    kind: str
    format: StoredExportFormat
    status: ExportStatus
    #: Période demandée (`date_from`, `date_to`) : l'écran 24e nomme le fichier avant
    #: qu'il soit prêt (« Ventes de septembre 2026 »).
    params: dict[str, Any]
    filename: str | None
    row_count: int | None = Field(default=None, ge=0)
    error: str | None
    created_at: datetime
    completed_at: datetime | None
    expires_at: datetime


class ExportList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ExportRead]
