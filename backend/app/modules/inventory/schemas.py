"""Schémas du module Inventory.

Quantités et coûts sont des `Decimal` en Python et des **chaînes** en JSON (types
annotés de `app/core/money.py`). Aucun flottant ne traverse l'API : un CMP calculé
sur un flottant serait faux, et la valeur de stock avec lui.

Deux refus sont **structurels**, portés par le schéma plutôt que par un `if` du
service : `sale_out` et `customer_return_in` n'existent pas dans `ManualMovementType`.
Ces deux types appartiennent aux flux de vente (phases 05-06), qui passent par
`service.record_movement` sans traverser le router.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.costs import ARTICLE_COST, TOTAL_COST
from app.core.money import Amount, Quantity, UnitCost
from app.modules.finance.schemas import PaymentMethod
from app.modules.products.schemas import (
    ProductCreate,
    ProductPhoto,
    ProductPriceCreate,
    ProductRead,
    ProductUnit,
)

NOTE_MAX_LENGTH = 500

#: Tolérance sur la borne haute d'`occurred_at`, alignée sur la révision 0005 :
#: elle absorbe le décalage d'horloge entre l'API et PostgreSQL, rien de plus.
FUTURE_TOLERANCE = timedelta(minutes=5)

#: Les cinq types qu'un humain peut saisir. `sale_out` et `customer_return_in` en
#: sont volontairement absents (voir le docstring du module).
type ManualMovementType = Literal[
    "initial", "purchase_in", "supplier_return_out", "adjustment", "loss"
]
#: Les mêmes, pour un test d'appartenance : seuls ceux-là se corrigent par l'inverse
#: depuis le stock (ADR 0017, complément).
MANUAL_MOVEMENT_TYPES: frozenset[str] = frozenset(
    {"initial", "purchase_in", "supplier_return_out", "adjustment", "loss"}
)
#: Les valeurs de l'ENUM `movement_type`, pour la lecture et les filtres. Les deux moitiés
#: d'un transfert ne s'écrivent que par `POST /inventory/transfers` (ADR 0148).
type MovementType = Literal[
    "initial",
    "purchase_in",
    "sale_out",
    "customer_return_in",
    "supplier_return_out",
    "adjustment",
    "loss",
    "transfer_out",
    "transfer_in",
    "cost_revaluation",
]
#: Pourquoi le prix d'achat a changé (ADR 0156), en puces à l'écran.
type CostReason = Literal["typing_error", "supplier_price", "other"]

#: Nature d'un lieu de stock (ADR 0148) : le Magasin, où l'on vend, et la Réserve.
type LocationKind = Literal["store", "reserve"]
#: Plafond de lignes d'un transfert, comme une livraison.
MAX_TRANSFER_LINES = 100

#: Statut d'un article au regard de son seuil de réapprovisionnement.
type StockStatus = Literal["ok", "low", "out"]
#: Filtre de l'écran Stock : un statut, ou `watch` = bientôt épuisés **et** épuisés, la
#: carte « À surveiller » de l'accueil (prompt 34, bloc F, ADR 0110).
type StockFilter = Literal["ok", "low", "out", "watch"]
# Tri de la liste : par état puis par nom (défaut), ou par quantité, la plus grande d'abord
# (la quantité du lieu dans la vue d'un lieu ; page Dépôt, ADR 0148).
type StockSort = Literal["status", "qty"]

type MovementNote = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NOTE_MAX_LENGTH)
]

# Bornes des `CHECK` du § 8.5, doublées côté schéma : le client reçoit un 422 qui
# nomme le champ, la base reste l'autorité pour qui n'entre pas par l'API.
type MovementUnitCost = Annotated[UnitCost, Field(ge=Decimal("0"))]

#: Types dont le mouvement ne peut être que positif, et négatif (`inv_sign_coherent`).
POSITIVE_TYPES: frozenset[str] = frozenset({"initial", "purchase_in", "customer_return_in"})
NEGATIVE_TYPES: frozenset[str] = frozenset({"sale_out", "supplier_return_out", "loss"})
#: Corrections : les seules écritures de stock qui ne découlent d'aucun flux métier.
#: Elles exigent une raison (ADR 0067) et passent en audit critique.
CORRECTION_TYPES: frozenset[str] = frozenset({"adjustment", "loss"})

#: Raisons d'une correction, en liste fermée (révision 0015, ADR 0067).
type StockReason = Literal[
    "damaged", "expired", "lost_or_stolen", "home_use", "count_error", "found", "supplier_gift"
]
#: Raisons d'une perte (`loss`) : abîmé ou cassé, périmé, perdu ou volé, pris pour la
#: maison. Les autres sont des ajustements (`adjustment`).
LOSS_REASONS: frozenset[str] = frozenset({"damaged", "expired", "lost_or_stolen", "home_use"})
#: Raisons qui ne vont que dans un sens : un article retrouvé ou offert s'ajoute.
GAIN_REASONS: frozenset[str] = frozenset({"found", "supplier_gift"})


class MovementCreate(BaseModel):
    """Saisie d'un mouvement manuel."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    #: Omis avec une raison : déduit d'elle (`loss` ou `adjustment`, ADR 0067).
    type: ManualMovementType | None = None
    qty_delta: Quantity
    #: Interdit sur une sortie (le trigger estampille le CMP). Facultatif sur une entrée :
    #: absent, le coût est **inconnu** jusqu'à ce que le gérant le renseigne (ADR 0138) ;
    #: un ajustement positif sans coût reprend le CMP courant s'il est connu (ADR 0016).
    unit_cost: MovementUnitCost | None = None
    supplier_id: UUID | None = None
    note: MovementNote | None = None
    #: Obligatoire sur une correction (`adjustment`, `loss`), interdite ailleurs.
    reason_code: StockReason | None = None
    #: Date métier. Par défaut `now()`. Bornée des deux côtés (ADR 0015) : 48 h
    #: d'antidatage au plus, et jamais dans le futur.
    occurred_at: datetime | None = None
    #: Lieu du mouvement (ADR 0148) ; absent : le Magasin, comme avant.
    location_id: UUID | None = None

    @model_validator(mode="after")
    def _check_coherence(self) -> Self:
        """Double les `CHECK` de la base, pour un refus qui nomme le champ."""
        if self.reason_code is not None:
            deduced: ManualMovementType = (
                "loss" if self.reason_code in LOSS_REASONS else "adjustment"
            )
            if self.type is not None and self.type != deduced:
                raise ValueError(
                    f"reason_code : la raison « {self.reason_code} » ne va pas avec "
                    f"un mouvement « {self.type} »."
                )
            self.type = deduced
            if self.reason_code in GAIN_REASONS and self.qty_delta < 0:
                raise ValueError(
                    f"reason_code : la raison « {self.reason_code} » ajoute au stock (> 0)."
                )
        if self.type is None:
            raise ValueError("type : indiquez le type du mouvement ou la raison.")
        if self.type in CORRECTION_TYPES and self.reason_code is None:
            raise ValueError(f"reason_code : une correction « {self.type} » exige une raison.")
        if self.qty_delta == 0:
            raise ValueError("qty_delta : un mouvement de zéro n'a aucun sens.")
        if self.type in POSITIVE_TYPES and self.qty_delta < 0:
            raise ValueError(f"qty_delta : un mouvement « {self.type} » est une entrée (> 0).")
        if self.type in NEGATIVE_TYPES and self.qty_delta > 0:
            raise ValueError(f"qty_delta : un mouvement « {self.type} » est une sortie (< 0).")
        if self.qty_delta < 0 and self.unit_cost is not None:
            raise ValueError(
                "unit_cost : une sortie est valorisée au CMP courant, il ne se saisit pas."
            )
        if self.occurred_at is not None:
            if self.occurred_at.tzinfo is None:
                raise ValueError("occurred_at : la date doit porter un fuseau horaire.")
            # Une date future est une faute de frappe, jamais une intention. Non
            # refusée, elle devient le `max(occurred_at)` du produit et bloque tout
            # mouvement ultérieur, l'annulation comprise (ADR 0015).
            if self.occurred_at > datetime.now(UTC) + FUTURE_TOLERANCE:
                raise ValueError("occurred_at : un mouvement ne peut pas être daté dans le futur.")
        return self

    @property
    def movement_type(self) -> ManualMovementType:
        """Le type, saisi ou déduit de la raison : jamais nul après validation."""
        if self.type is None:  # pragma: no cover - garanti par `_check_coherence`
            raise ValueError("type manquant")
        return self.type


class MovementRead(BaseModel):
    """Une ligne du journal, telle qu'elle a été figée."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    product_id: UUID
    type: MovementType
    qty_delta: Quantity
    #: Coût du mouvement : au gérant seul (ADR 0137).
    unit_cost: Annotated[UnitCost | None, ARTICLE_COST]
    #: Coût provisoire, en attente du prix d'achat (ADR 0138).
    cost_unknown: bool = False
    ref_type: str | None
    ref_id: UUID | None
    reversal_of_movement_id: UUID | None
    supplier_id: UUID | None
    note: str | None
    reason_code: StockReason | None
    #: Prix d'achat changé (ADR 0156) : le coût moyen d'avant, `unit_cost` étant le nouveau.
    previous_unit_cost: Annotated[UnitCost | None, ARTICLE_COST] = None
    cost_reason: CostReason | None = None
    occurred_at: datetime
    created_by: UUID | None
    created_at: datetime
    #: Lieu du mouvement (ADR 0148).
    location_id: UUID | None = None


class MovementPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[MovementRead]
    page: int
    page_size: int
    total: int


class LocationQty(BaseModel):
    """Ce qu'un lieu contient d'un article (« Magasin 8 · Réserve 30 », ADR 0148)."""

    model_config = ConfigDict(extra="forbid")

    location_id: UUID
    kind: LocationKind
    name: str
    qty_on_hand: Quantity


class StockLine(BaseModel):
    """Stock valorisé d'un article, joint à sa fiche produit.

    C'est la vue « produits + stock » de l'ADR 0012 : elle vit ici parce que
    Products (bande B) n'a pas le droit de lire le stock (bande C).
    """

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    sku: str
    name: str
    #: Sous le nom, pour distinguer deux articles de même nom (ADR 0108).
    description: str | None
    #: L'unité de l'article (« Plus que 2 sacs », phase 15 lot 1) : ajout de lecture.
    unit: ProductUnit
    category_id: UUID | None
    category_name: str | None
    qty_on_hand: Quantity
    #: Coût moyen et valeur de la ligne : au gérant seul (ADR 0137). Valeur `null` aussi
    #: quand l'article attend son prix d'achat (`cost_pending`, ADR 0138).
    avg_cost: Annotated[UnitCost | None, ARTICLE_COST]
    stock_value: Annotated[Amount | None, ARTICLE_COST]
    #: Des unités sans prix d'achat sont en stock : valeur incomplète (ADR 0138).
    cost_pending: bool = False
    reorder_point: Quantity | None
    status: StockStatus
    last_movement_at: datetime | None
    #: Prix de vente courant (« vendu 15 500 F », écran 07, ADR 0071).
    unit_price: Amount | None
    #: Stock rapporté au plus haut des 90 derniers jours, de 0 à 1 : la barre de niveau.
    level: Decimal
    #: Un article non suivi (service, recharge) figure sans quantité à compter.
    is_stock_tracked: bool
    #: Vignette de l'article (ADR 0121), `null` sans photo.
    photo: ProductPhoto | None = None
    #: Seuil Magasin (ADR 0148), `null` sans alerte Magasin.
    store_reorder_point: Quantity | None = None
    #: Quantité par lieu, Magasin d'abord (ADR 0148) ; la somme vaut `qty_on_hand`. Vide
    #: pour un article non suivi.
    locations: list[LocationQty] = Field(default_factory=list)
    #: Réserve garnie et Magasin au seuil magasin (à 0 sans seuil) : « Sortir du dépôt »
    #: (ADR 0148). `null` sans Réserve.
    to_move: bool | None = None
    #: Valeur en boutique et au dépôt, dont la somme vaut `stock_value` (ADR 0155) : au
    #: gérant seul. `null` sans dépôt ou en attente d'un prix d'achat.
    store_value: Annotated[Amount | None, ARTICLE_COST] = None
    reserve_value: Annotated[Amount | None, ARTICLE_COST] = None
    #: La vue d'un lieu (`?location=`, amendement du 17 décembre) : sa quantité, son état
    #: (au Magasin contre le seuil magasin, sinon celui de l'article ; dans la Réserve, vide
    #: ou pas) et son niveau. `null` hors de cette vue.
    place_qty: Quantity | None = None
    place_status: StockStatus | None = None
    place_level: Decimal | None = None


class LookalikeProduct(BaseModel):
    """Un article qui ressemble à celui qu'on va créer (prompt 49 F3, ADR 0149) : même
    code-barres, ou même nom sans majuscules, accents, espaces ni ponctuation."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    name: str
    description: str | None
    unit: ProductUnit
    is_stock_tracked: bool
    #: Le code-barres saisi est déjà le sien : la création sera refusée.
    same_barcode: bool
    qty_on_hand: Quantity
    #: « En boutique 8 · Au dépôt 30 » ; vide sans dépôt ou pour un article non suivi.
    locations: list[LocationQty] = Field(default_factory=list)


class LookalikeList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[LookalikeProduct]


class ScannedProduct(BaseModel):
    """L'article retrouvé par son code, tel que l'écran de livraison le montre (ADR 0106).

    `last_purchase_cost` préremplit le prix d'achat de la ligne : c'est le coût de la
    dernière entrée, pas le « prix d'achat » de la fiche, que la livraison ne change pas.
    """

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    sku: str
    barcode: str | None
    name: str
    description: str | None
    unit: ProductUnit
    category_id: UUID | None
    category_name: str | None
    is_stock_tracked: bool
    qty_on_hand: Quantity
    #: Au gérant seul (ADR 0137) : pour les autres, le prix d'achat se tape sans être prérempli.
    avg_cost: Annotated[UnitCost | None, ARTICLE_COST]
    last_purchase_cost: Annotated[UnitCost | None, ARTICLE_COST]
    unit_price: Amount | None


class CorrectionShortcuts(BaseModel):
    """Raccourcis de « Corriger le stock » (prompt 51, bloc C, ADR 0151), 5 au plus.

    `urgent` : épuisés puis les plus bas par rapport à leur seuil ; à défaut, `recent` : les
    derniers corrigés ; `none` : rien à proposer.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["urgent", "recent", "none"]
    items: list[StockLine]


class StockPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[StockLine]
    page: int
    page_size: int
    total: int


class StockRebuildLine(BaseModel):
    """Écart constaté par `rebuild_product_stock` pour un produit."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    qty_ecart: Quantity
    avg_ecart: Annotated[UnitCost | None, ARTICLE_COST]
    #: Somme des écarts, lieu par lieu (ADR 0148).
    location_ecart: Quantity = Decimal("0")


class NewProductCreate(ProductCreate):
    """Un article et ce qu'on en a déjà (ADR 0066) : « Combien en avez-vous ? ».

    Inventory compose la façade de Products : l'article et son mouvement `initial`
    naissent dans la même transaction. Le stock d'ouverture est valorisé au prix d'achat.
    """

    opening_qty: Annotated[Quantity, Field(ge=Decimal("0"))] = Decimal("0")
    #: Où ranger le stock d'ouverture (ADR 0148) ; absent : le Magasin.
    location_id: UUID | None = None

    @model_validator(mode="after")
    def _opening_stock_is_tracked(self) -> Self:
        # Sans prix d'achat, le stock d'ouverture entre à coût inconnu (ADR 0138).
        if self.opening_qty > 0 and not self.is_stock_tracked:
            raise ValueError("opening_qty : un article sans suivi du stock n'a pas de stock.")
        return self

    def product(self) -> ProductCreate:
        """La fiche seule, telle que Products la reçoit."""
        return ProductCreate.model_validate(self.model_dump(exclude={"opening_qty", "location_id"}))


class NewProductRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product: ProductRead
    #: Le mouvement `initial`, ou rien si la quantité était nulle.
    opening_movement: MovementRead | None


class StockSummary(BaseModel):
    """En tête de l'écran Stock (maquette v2, écran 07, ADR 0071)."""

    model_config = ConfigDict(extra="forbid")

    #: Articles qui ont une ligne de stock (un article jamais entré n'en a pas).
    product_count: int
    #: Valeur au prix d'achat moyen (CMP), comme la valorisation du § 5.6. Totale : au gérant
    #: et à qui voit les bénéfices (`analytics:read`), jamais au vendeur (ADR 0137).
    stock_value: Annotated[Amount | None, TOTAL_COST]
    #: Articles en attente d'un prix d'achat, hors de `stock_value` (ADR 0138).
    incomplete_count: int = 0
    low_count: int
    out_count: int
    #: Articles « À sortir du dépôt » (ADR 0148) : `null` sans Réserve.
    to_move_count: int | None = None
    #: Avec un dépôt (ADR 0155) : la valeur de chaque lieu, dont la somme vaut le total, et
    #: ses articles sans prix d'achat (un article présent aux deux compte dans les deux).
    #: Au gérant seul ; `null` sans dépôt.
    store_value: Annotated[Amount | None, ARTICLE_COST] = None
    reserve_value: Annotated[Amount | None, ARTICLE_COST] = None
    store_incomplete_count: Annotated[int | None, ARTICLE_COST] = None
    reserve_incomplete_count: Annotated[int | None, ARTICLE_COST] = None
    #: Quantité rangée dans le lieu demandé (`?location=`), toutes unités confondues.
    place_qty: Quantity | None = None


#: Moments de paiement d'une livraison (maquette v2, écran 11) : tout maintenant, une
#: partie, plus tard.
type DeliveryPaymentMode = Literal["now", "part", "later"]
#: Plafond de lignes d'une livraison : une boutique reçoit rarement plus de cent articles
#: d'un coup, et la borne protège la transaction.
MAX_DELIVERY_LINES = 100


class DeliveryLineCreate(BaseModel):
    """Un article livré : quantité et prix d'achat unitaire, tous deux tapés librement.

    Prix absent : inconnu, hors de la dette du fournisseur, à renseigner par le gérant
    (ADR 0138). 0 reste un vrai prix (don, échantillon).
    """

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    qty: Annotated[Quantity, Field(gt=Decimal("0"))]
    unit_cost: Annotated[UnitCost, Field(ge=Decimal("0"))] | None = None


class DeliveryCreate(BaseModel):
    """Une livraison fournisseur (ADR 0071) : le stock entre, la dette s'ouvre, le paiement
    éventuel la règle, dans une seule transaction."""

    model_config = ConfigDict(extra="forbid")

    supplier_id: UUID
    lines: Annotated[list[DeliveryLineCreate], Field(min_length=1, max_length=MAX_DELIVERY_LINES)]
    payment_mode: DeliveryPaymentMode
    #: Ce qui est payé tout de suite, pour « Une partie » seulement : plus que 0, moins que
    #: le total (vérifié par le service, qui calcule le total).
    paid_amount: Annotated[Amount, Field(gt=Decimal("0"))] | None = None
    method: PaymentMethod = "cash"
    #: Échéance du reste (« À payer avant »), pour « Une partie » ou « Plus tard ».
    due_date: date | None = None
    #: « Où rangez-vous cette livraison ? » (ADR 0148) ; absent : le Magasin.
    location_id: UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        products = [line.product_id for line in self.lines]
        if len(set(products)) != len(products):
            raise ValueError("Un article ne figure qu'une fois dans une livraison.")
        if self.payment_mode == "part" and self.paid_amount is None:
            raise ValueError("« Une partie » demande le montant payé maintenant.")
        if self.payment_mode != "part" and self.paid_amount is not None:
            raise ValueError("Le montant payé ne se donne que pour « Une partie ».")
        return self


class DeliveryLineRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    movement_id: UUID
    qty: Quantity
    #: Tapé par celui qui reçoit, jamais réaffiché sans `costs:read` (ADR 0137).
    unit_cost: Annotated[UnitCost | None, ARTICLE_COST]
    cost_unknown: bool = False


class DeliveryRead(BaseModel):
    """Ce que la livraison a écrit : la dette qui la porte, ce qui est payé et ce qui reste."""

    model_config = ConfigDict(extra="forbid")

    #: `null` si aucune ligne n'a de prix : il n'y a pas de dette à ouvrir (ADR 0138).
    debt_id: UUID | None
    supplier_id: UUID
    #: Décaissement lettré sur la dette, s'il y en a un.
    payment_id: UUID | None
    total: Amount
    paid: Amount
    balance: Amount
    due_date: date | None
    lines: list[DeliveryLineRead]
    #: Le lieu où la livraison est rangée (ADR 0148).
    location_id: UUID | None = None
    #: `LF-000001` (ADR 0161) ; `null` sans dette, comme `debt_id`.
    delivery_no: str | None = None


class CostPendingRow(BaseModel):
    """Un article « à compléter » : du stock ou des ventes à coût inconnu (ADR 0138)."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    name: str
    description: str | None
    unit: ProductUnit
    #: Stock en attente de prix (toutes les unités de l'article, s'il attend).
    qty_on_hand: Quantity
    cost_pending: bool
    #: Lignes de vente vendues à coût inconnu, hors du bénéfice.
    unknown_sale_lines: int
    #: Première entrée sans prix encore à valoriser.
    since: datetime


class CostPendingPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CostPendingRow]
    page: int
    page_size: int
    total: int


class ProductPriceUpdate(ProductPriceCreate):
    """« Changer les prix » (ADR 0156). Un prix d'achat nouveau recompte le stock en place."""

    model_config = ConfigDict(extra="forbid")

    #: Motif du changement de prix d'achat, facultatif.
    cost_reason: CostReason | None = None
    #: « Compter le stock à 600 F » : recompte le stock même si le prix d'achat est déjà
    #: celui-là (prix changé avant l'ADR 0156). Absent, un prix inchangé ne recompte rien.
    revalue_stock: bool | None = None


class PurchaseCostCreate(BaseModel):
    """« Renseigner le prix d'achat » d'un article en attente (ADR 0138)."""

    model_config = ConfigDict(extra="forbid")

    cost_price: Annotated[UnitCost, Field(ge=Decimal("0"))]


class PurchaseCostRead(BaseModel):
    """Ce que le prix a valorisé, en une transaction."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    cost_price: Annotated[UnitCost | None, ARTICLE_COST]
    avg_cost: Annotated[UnitCost | None, ARTICLE_COST]
    movements_valued: int
    sale_lines_valued: int
    return_lines_valued: int


# ---------------------------------------------------------- lieux et transferts (ADR 0148)


class LocationRead(BaseModel):
    """Un lieu de stock : le Magasin, ou la Réserve."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    kind: LocationKind
    is_active: bool
    created_at: datetime
    #: Articles qui y ont encore du stock (« Votre réserve contient encore N articles »).
    product_count: int


class LocationPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[LocationRead]
    page: int
    page_size: int
    total: int


class TransferLineCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    qty: Annotated[Quantity, Field(gt=Decimal("0"))]


class TransferCreate(BaseModel):
    """Déplacer du stock d'un lieu à l'autre, en une transaction (ADR 0148).

    Daté de l'instant, sans antidatage : un déplacement glissé avant une vente pourrait
    faire passer un lieu sous zéro dans le passé reconstitué.
    """

    model_config = ConfigDict(extra="forbid")

    from_location_id: UUID
    to_location_id: UUID
    lines: Annotated[list[TransferLineCreate], Field(min_length=1, max_length=MAX_TRANSFER_LINES)]
    note: MovementNote | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.from_location_id == self.to_location_id:
            raise ValueError("Un transfert va d'un lieu à un autre.")
        products = [line.product_id for line in self.lines]
        if len(set(products)) != len(products):
            raise ValueError("Un article ne figure qu'une fois dans un transfert.")
        return self


class TransferLineRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    qty: Quantity
    #: Nom et unité de l'article, pour l'historique (supprimé depuis : son nom reste).
    product_name: str | None = None
    unit: str | None = None
    #: Ce qui reste au départ et ce qu'il y a à l'arrivée, après le transfert (lu en
    #: réponse seulement : l'historique ne les garde pas).
    from_qty_after: Quantity | None = None
    to_qty_after: Quantity | None = None


class TransferRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    from_location_id: UUID
    to_location_id: UUID
    note: str | None
    created_by: UUID | None
    #: Qui a transféré, pour l'historique (« qui, quand, quoi »).
    created_by_name: str | None = None
    created_at: datetime
    lines: list[TransferLineRead]


class TransferPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[TransferRead]
    page: int
    page_size: int
    total: int
