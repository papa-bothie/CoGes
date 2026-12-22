"""Schémas du module Sales.

Montants, quantités et taux sont des `Decimal` en Python et des **chaînes** en JSON
(types annotés de `app/core/money.py`). Aucun flottant ne traverse l'API.

Ce que le client n'envoie **jamais** : le taux de taxe, le coût unitaire, les totaux.
Le taux vient de `products` ou de la TVA de l'entreprise, le coût du CMP, et les
totaux sont produits par la base (§ 4.4 et § 4.5). Le prix vient de `product_prices`,
sauf quand la caisse le change sur une ligne de brouillon (ADR 0107) : la ligne garde
alors le prix de la fiche (`list_price`) à côté du prix appliqué.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.clock import ZonedDatetime
from app.core.costs import ARTICLE_COST
from app.core.money import Amount, Quantity, Rate, UnitCost
from app.modules.finance.schemas import (
    DebtRead,
    DebtStatus,
    PaymentMethod,
    PaymentPart,
    PaymentParts,
    PaymentRead,
    RefundLinkRead,
    RefundMethod,
)
from app.modules.products.schemas import ProductUnit

CANCEL_REASON_MAX_LENGTH = 500
RETURN_REASON_MAX_LENGTH = 500

#: Les trois valeurs de l'ENUM `sale_status` (§ 8.1). « Retournée » n'en est pas
#: une : c'est une information dérivée, exposée par `has_returns`.
type SaleStatus = Literal["draft", "confirmed", "cancelled"]

#: Filtre « état » de la liste des ventes (maquette v2, écran 03, ADR 0070). Dérivé :
#: payée (plus rien à payer), pas encore payée (un reste), avec retour, annulée.
type SalePaymentState = Literal["paid", "unpaid", "returned", "cancelled"]

#: Bornes des `CHECK` du § 8.4, doublées côté schéma : le client reçoit un 422 qui
#: nomme le champ, la base reste l'autorité pour qui n'entre pas par l'API.
type SaleQty = Annotated[Quantity, Field(gt=Decimal("0"))]
type LineDiscount = Annotated[Amount, Field(ge=Decimal("0"))]
type PaidAmount = Annotated[Amount, Field(ge=Decimal("0"))]
#: Prix appliqué à une ligne (ADR 0107) : jamais négatif, 0 accepté (cadeau), aucun plafond.
type LinePrice = Annotated[Amount, Field(ge=Decimal("0"))]

PRICE_REASON_MAX_LENGTH = 120
#: Motif facultatif d'un prix changé ; vide = aucun motif.
type PriceReason = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=PRICE_REASON_MAX_LENGTH)
]

type CancelReason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=CANCEL_REASON_MAX_LENGTH),
]

#: Les quatre valeurs de l'ENUM `return_refund_status` (§ 8.1). Dérivé par trigger du
#: couple (`total_refund`, `refunded_total`) : jamais choisi, jamais envoyé.
type RefundStatus = Literal["none_due", "pending", "partial", "settled"]

type ReturnReason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=RETURN_REASON_MAX_LENGTH),
]

#: `CHECK (amount > 0)` de `sale_return_refunds`, doublé côté schéma : un
#: remboursement de zéro n'est pas un remboursement.
type RefundAmount = Annotated[Amount, Field(gt=Decimal("0"))]


# ------------------------------------------------------------------- entrées


class SaleCreate(BaseModel):
    """Ouverture d'un brouillon. Aucun effet de bord (§ 5.1)."""

    model_config = ConfigDict(extra="forbid")

    customer_id: UUID | None = None
    #: Date métier de la vente. Par défaut `now()`. Le mouvement de stock, lui,
    #: est daté de la confirmation : c'est à ce moment que la marchandise part.
    sold_at: ZonedDatetime | None = None


class SaleUpdate(BaseModel):
    """Ce qu'on peut encore changer sur un brouillon : le client et la date."""

    model_config = ConfigDict(extra="forbid")

    customer_id: UUID | None = None
    sold_at: ZonedDatetime | None = None
    #: « Avec TVA », pour cette vente seulement (mode « clients entreprises », ADR 0147).
    #: Changer de client la remet à la case de son nouveau client.
    with_vat: bool | None = None


class SaleItemCreate(BaseModel):
    """Ajout d'une ligne à un brouillon."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    qty: SaleQty
    discount: LineDiscount = Decimal("0")


class SaleItemUpdate(BaseModel):
    """Correction d'une ligne de brouillon."""

    model_config = ConfigDict(extra="forbid")

    qty: SaleQty | None = None
    discount: LineDiscount | None = None
    #: Prix changé à la caisse (ADR 0107). Le prix de la fiche le remet « habituel ».
    unit_price: LinePrice | None = None
    #: Lu seulement avec `unit_price` ; effacé quand le prix redevient celui de la fiche.
    price_reason: PriceReason | None = None


class SaleItemRestore(BaseModel):
    """Une ligne retirée, telle qu'elle était, pour « Annuler » (prompt 50, bloc P, ADR 0150).

    Le prix de la fiche n'est pas repris du client : le serveur le relit, comme à l'ajout.
    """

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    qty: SaleQty
    unit_price: LinePrice
    price_reason: PriceReason | None = None
    discount: LineDiscount = Decimal("0")
    #: Rang d'origine : entre la création du brouillon et maintenant, sinon 422.
    created_at: datetime


class SaleItemsRestore(BaseModel):
    """« Annuler » : une ligne retirée, ou tout le panier vidé."""

    model_config = ConfigDict(extra="forbid")

    items: Annotated[list[SaleItemRestore], Field(min_length=1, max_length=200)]


class SaleConfirm(BaseModel):
    """Règlement présenté à la confirmation.

    `paid_amount` à 0 est une vente entièrement à crédit : elle exige un client.
    `paid_amount` égal au total est une vente payée comptant, sans dette.
    """

    model_config = ConfigDict(extra="forbid")

    paid_amount: PaidAmount = Decimal("0")
    method: PaymentMethod = "cash"
    #: Paiement mixte (ADR 0141) : de une à quatre parts, chacune un vrai paiement. À la
    #: place de `paid_amount` + `method`, jamais avec ; la somme des parts tient leur rôle.
    payments: PaymentParts | None = None
    #: Échéance de la dette éventuelle. Sans échéance, la dette reste exigible.
    due_date: datetime | None = None

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        if self.payments is not None and {"paid_amount", "method"} & self.model_fields_set:
            raise ValueError(
                "Donnez soit « payments », soit « paid_amount » et « method », pas les deux."
            )
        return self

    def parts(self) -> list[PaymentPart]:
        """Ce qui est encaissé à la confirmation, part par part (vide : tout à crédit)."""
        if self.payments is not None:
            return list(self.payments)
        if self.paid_amount > 0:
            return [PaymentPart(method=self.method, amount=self.paid_amount)]
        return []


class SaleCancel(BaseModel):
    """Annulation. Le motif est obligatoire : `sales_cancel_coherent` l'exige."""

    model_config = ConfigDict(extra="forbid")

    reason: CancelReason


# ------------------------------------------------------------------- sorties


class SaleItemRead(BaseModel):
    """Ligne de vente, avec ses montants calculés par la base."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    product_id: UUID
    #: Libellés relus au référentiel pour l'affichage (ADR 0050) : ni montant ni
    #: règle. `None` quand le produit a été supprimé logiquement depuis.
    product_name: str | None
    #: Sous le nom sur le ticket, pour distinguer deux articles de même nom (ADR 0108).
    product_description: str | None = None
    #: Pavé du téléphone et accord de l'unité sur les écrans (ADR 0150).
    product_unit: ProductUnit | None = None
    sku: str | None
    price_id: UUID | None
    qty: Quantity
    #: Prix appliqué : celui que le client paie (ADR 0107).
    unit_price: Amount
    #: Prix de la fiche ; `None` sur une ligne d'avant la révision 0034.
    list_price: Amount | None
    #: `unit_price` différent du prix de la fiche : la caisse l'a changé.
    price_changed: bool
    price_reason: str | None
    #: `numeric(14,4)` : le CMP a besoin de quatre décimales. Au gérant seul (ADR 0137).
    unit_cost: Annotated[UnitCost | None, ARTICLE_COST]
    #: Vendue sur un stock à coût inconnu : hors du bénéfice (ADR 0138).
    cost_unknown: bool = False
    discount: Amount
    tax_rate: Rate
    net_amount: Amount
    tax_amount: Amount
    line_total: Amount
    #: Quantité déjà revenue par des retours : le reste retournable est `qty - returned_qty`,
    #: borne que `sri_check` impose de toute façon en base (ADR 0050).
    returned_qty: Quantity
    #: Rang de la ligne dans le panier ; « Annuler » le rend tel quel (ADR 0150).
    created_at: datetime | None = None


class RestoreRefusal(BaseModel):
    """Une ligne qui ne revient pas : le stock a changé entre-temps (ADR 0109)."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    code: str
    message: str


class SaleItemsRestored(BaseModel):
    """Ce qui est revenu, et ce qui ne tient plus."""

    model_config = ConfigDict(extra="forbid")

    items: list[SaleItemRead]
    refused: list[RestoreRefusal]


class SaleItemsCleared(BaseModel):
    """Les lignes retirées par « Vider le panier », telles qu'elles étaient."""

    model_config = ConfigDict(extra="forbid")

    items: list[SaleItemRead]


class SaleCorrect(BaseModel):
    """« Corriger cette vente » : rien à dire de plus, le serveur sait tout (ADR 0119).

    Un corps vide plutôt qu'aucun : la clé d'idempotence s'enregistre avec une
    empreinte du corps, comme pour les autres écritures financières.
    """

    model_config = ConfigDict(extra="forbid")


class SaleLink(BaseModel):
    """Une vente reliée par une correction (ADR 0119) : de quoi l'écrire et y mener."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    sale_no: str
    status: SaleStatus


type DeliveryState = Literal["not_delivered", "partial", "delivered"]


class SaleRead(BaseModel):
    """Vente en liste : l'en-tête, sans ses lignes."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    sale_no: str
    customer_id: UUID | None
    #: Nom du client pour la liste (ADR 0050). `None` : vente anonyme ou client supprimé.
    customer_name: str | None
    status: SaleStatus
    sold_at: datetime
    subtotal: Amount
    discount_total: Amount
    tax_total: Amount
    total: Amount
    paid_total: Amount
    #: Solde restant dû. Dérivé, pas stocké : `total - paid_total`. `paid_total` compte
    #: l'encaissé direct **et** ce qui a été lettré sur la dette de la vente (ADR 0062).
    balance: Amount
    #: Statut de la dette née de la vente, ou `None` si elle n'en a pas. Distingue une
    #: dette abandonnée, dont le solde n'est plus réclamé, d'un reste à payer (ADR 0062).
    debt_status: DebtStatus | None
    #: La vente a au moins un retour. Dérivé : ce n'est pas un statut de la base.
    has_returns: bool
    #: Total remboursable de ses retours. Dérivé lui aussi : « retournée » n'est pas
    #: un statut, c'est la somme de faits qui ont eu lieu.
    returned_total: Amount
    cancel_reason: str | None
    confirmed_at: datetime | None
    cancelled_at: datetime | None
    #: Nombre de lignes (« 3 articles » dans la liste, ADR 0070).
    item_count: int
    #: Vente confirmée dont une ligne reste à retourner : la liste propose « Retour »
    #: pour les mêmes ventes que la fiche (ADR 0097). Dérivé, jamais stocké.
    returnable: bool
    #: Secondes qui restent pour « Corriger cette vente », à l'heure du serveur ; `null`
    #: si elle ne se corrige pas (délai passé, retour, dette réglée, déjà corrigée). Le
    #: droit de vendre reste à vérifier : ce champ ne dit rien de la personne (ADR 0119).
    correction_seconds_left: int | None = None
    #: État de livraison (ADR 0139), tenu par la base d'après les bons livrés : `None`
    #: si la vente n'a aucun bon vivant.
    delivery_state: DeliveryState | None = None
    #: Le devis d'où vient la vente (ADR 0136), ou `None`.
    quote_id: UUID | None = None
    #: Client rapide du devis, sans fiche jusqu'à la confirmation (brouillon seulement).
    pending_customer_name: str | None = None
    pending_customer_phone: str | None = None
    #: La vente annulée que ce brouillon (ou cette vente) remplace.
    corrects_sale: SaleLink | None = None
    #: La vente qui remplace celle-ci : `draft` tant qu'elle n'est pas réencaissée.
    corrected_by_sale: SaleLink | None = None
    #: Moyens encaissés à la confirmation, vivants, un par moyen, dans l'ordre (liste
    #: seulement, « Dernières ventes », ADR 0145) ; vide pour une vente à crédit.
    payment_methods: list[PaymentMethod] = []
    #: « Avec TVA » (mode « clients entreprises », ADR 0147) : le prix affiché est hors
    #: taxe, la TVA s'ajoute. `null` hors de ce mode ; figé à la confirmation.
    with_vat: bool | None = None


class TaxLine(BaseModel):
    """Une ligne « TVA (18 %) » du récapitulatif : un taux, sa base hors taxe, sa TVA."""

    model_config = ConfigDict(extra="forbid")

    rate: Rate
    base: Amount
    tax: Amount


class SaleDetail(SaleRead):
    """Vente complète : en-tête, lignes, règlements et dette éventuelle."""

    #: Nom de l'utilisateur qui a saisi la vente (« servie par Fatou », ADR 0070).
    seller_name: str | None
    items: list[SaleItemRead]
    payments: list[PaymentRead]
    debt: DebtRead | None
    #: TVA par taux, du plus petit au plus grand, taux nuls exclus (ADR 0147).
    tax_breakdown: list[TaxLine] = []


class CustomerChoice(BaseModel):
    """Un client tel que la liste de « Nouvelle vente » le montre (ADR 0063)."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    phone: str | None
    #: Ce qu'il doit encore : somme de ses dettes ouvertes, `0` s'il ne doit rien.
    open_debt: Amount
    #: Parmi ses derniers acheteurs : la liste les montre en tête.
    recent: bool


class CustomerChoicePage(BaseModel):
    """Page de la liste. La page 1 commence par les clients récents, puis tous les autres
    par ordre alphabétique ; `total` les compte tous, récents compris."""

    model_config = ConfigDict(extra="forbid")

    items: list[CustomerChoice]
    page: int
    page_size: int
    total: int


class SalePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[SaleRead]
    page: int
    page_size: int
    total: int


class SaleDayTotal(BaseModel):
    """Les ventes d'un jour, dans le fuseau de l'entreprise (ADR 0070), brouillons exclus."""

    model_config = ConfigDict(extra="forbid")

    day: date
    #: Ventes du groupe, annulées comprises (« 5 ventes » dans la maquette 03).
    sale_count: int
    #: Ventes encaissées seulement (« Aujourd'hui : 4 ventes »).
    confirmed_count: int
    #: Total des ventes encaissées, tel que confirmé : ni retours ni annulations.
    total: Amount


class SaleDayTotals(BaseModel):
    """Totaux par jour de la liste des ventes, du plus récent au plus ancien. Un jour sans
    vente est absent : la liste n'affiche pas de groupe vide."""

    model_config = ConfigDict(extra="forbid")

    items: list[SaleDayTotal]


class ReceiptCompany(BaseModel):
    """En-tête du reçu : qui vend."""

    model_config = ConfigDict(extra="forbid")

    name: str
    currency: str
    #: Coordonnées de la boutique (révision 0016) ; absentes, la ligne ne s'imprime pas.
    address: str | None
    phone: str | None
    wave_number: str | None
    ninea: str | None
    rc: str | None
    receipt_footer: str | None
    #: Adresse e-mail de la boutique (ADR 0139), en tête des documents A4.
    email: str | None = None
    #: Date du logo présent, ou `None` (ADR 0111) : le front lit l'image s'il y en a une.
    logo_updated_at: datetime | None
    #: Lien du QR code imprimé en bas du ticket (ADR 0151), et sa phrase ; `None` sans.
    qr_url: str | None = None
    qr_caption: str | None = None


class ReceiptCustomer(BaseModel):
    """Client du reçu, absent sur une vente au comptoir."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    code: str | None
    name: str
    #: Pour envoyer le reçu par WhatsApp (ADR 0070).
    phone: str | None
    #: Numéros du client entreprise, sur la facture s'ils sont renseignés (ADR 0147).
    ninea: str | None = None
    trade_register: str | None = None


class ReceiptLine(BaseModel):
    """Ligne du reçu : ce que le client a acheté, au prix qu'il a payé."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    sku: str
    name: str
    #: Sous la désignation de la facture (ADR 0108, 0112) ; relue comme le nom.
    description: str | None
    #: Unité de l'article, pour « 2,5 kg » (ADR 0112) ; relue comme le nom.
    unit: ProductUnit
    qty: Quantity
    #: Prix **appliqué** : le prix de la fiche et la raison d'un prix changé ne sont
    #: jamais montrés au client (ADR 0107, 0112).
    unit_price: Amount
    discount: Amount
    tax_rate: Rate
    tax_amount: Amount
    line_total: Amount


class ReceiptReturn(BaseModel):
    """Retour lié à la vente, rappelé sur la facture (ADR 0112)."""

    model_config = ConfigDict(extra="forbid")

    return_no: str
    returned_at: datetime
    total_refund: Amount


class ReceiptRead(BaseModel):
    """Reçu simple d'une vente confirmée.

    Un JSON complet, que le frontend met en page : l'API ne rend ni PDF ni HTML
    (ADR 0022). Tout y est figé — le reçu d'une vente de l'an dernier reste exact
    même si les prix, les taux et les noms ont changé depuis.
    """

    model_config = ConfigDict(extra="forbid")

    sale_id: UUID
    sale_no: str
    status: SaleStatus
    sold_at: datetime
    confirmed_at: datetime | None
    company: ReceiptCompany
    customer: ReceiptCustomer | None
    #: « Servi par » : l'utilisateur qui a saisi la vente.
    seller_name: str | None
    lines: list[ReceiptLine]
    subtotal: Amount
    discount_total: Amount
    tax_total: Amount
    total: Amount
    paid_total: Amount
    balance: Amount
    payments: list[PaymentRead]
    #: Vente annulée par « Corriger cette vente » (ADR 0119) : les pièces portent
    #: « ANNULÉE — corrigée ». `false` pour toute autre vente.
    corrected: bool = False
    #: Du plus ancien au plus récent.
    returns: list[ReceiptReturn]
    #: « Avec TVA » : la facture montre Total HT, TVA par taux et Total TTC (ADR 0147).
    with_vat: bool | None = None
    tax_breakdown: list[TaxLine] = []


# --------------------------------------------------------- retours et remboursements


class SaleReturnLineCreate(BaseModel):
    """Une ligne rendue : la ligne de vente d'origine, et la quantité."""

    model_config = ConfigDict(extra="forbid")

    sale_item_id: UUID
    qty: SaleQty


class SaleReturnCreate(BaseModel):
    """Enregistrement d'un retour sur une vente confirmée (§ 5.3).

    Ni montant ni coût : ils se calculent sur les snapshots de la ligne de vente. Un
    client qui pourrait fixer son remboursement ne serait pas un client.
    """

    model_config = ConfigDict(extra="forbid")

    lines: list[SaleReturnLineCreate] = Field(min_length=1)
    reason: ReturnReason | None = None
    #: Date métier du retour. Par défaut `now()`, bornée par `sold_at` et l'instant
    #: présent. Le mouvement de stock, lui, est daté de l'enregistrement.
    returned_at: ZonedDatetime | None = None
    #: Déduire d'abord la valeur rendue de la dette encore ouverte de la vente, dans la
    #: même transaction (ADR 0097). Aucun argent ne sort : c'est une compensation
    #: (ADR 0024), permise à qui enregistre le retour ; le surplus éventuel reste à
    #: rembourser, et ce remboursement-là exige toujours `sale_returns:confirm`.
    offset_debt: bool = False

    @field_validator("lines")
    @classmethod
    def _one_line_per_sale_item(
        cls, lines: list[SaleReturnLineCreate]
    ) -> list[SaleReturnLineCreate]:
        """Refuse deux lignes visant la même ligne de vente.

        Le trigger `sri_check` les accepterait l'une après l'autre en bornant leur
        cumul, mais le retour porterait alors deux lignes pour un même article, sans
        que rien ne dise pourquoi. Mieux vaut un 422 qui nomme le doublon.
        """
        seen = {line.sale_item_id for line in lines}
        if len(seen) != len(lines):
            raise ValueError("Une même ligne de vente ne peut apparaître qu'une fois.")
        return lines


class RefundCreate(BaseModel):
    """Règlement, total ou partiel, d'un retour (§ 5.4).

    `offset` n'est pas un moyen de payer : c'est la compensation d'une dette du
    client par ce qui lui est dû, sans qu'aucune caisse ne bouge (ADR 0024).
    """

    model_config = ConfigDict(extra="forbid")

    amount: RefundAmount
    method: RefundMethod
    reference: str | None = None


class SaleReturnItemRead(BaseModel):
    """Ligne de retour, avec ses montants figés."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    sale_item_id: UUID
    qty: Quantity
    #: TTC, calculé au prix et au taux historiques de la ligne (§ 4.7).
    refund_amount: Amount
    tax_refund: Amount
    #: Coût auquel la marchandise est sortie, pas le CMP du jour (§ 5.3). Au gérant seul.
    unit_cost: Annotated[UnitCost | None, ARTICLE_COST]
    #: Vendue sur un stock à coût inconnu : hors du bénéfice (ADR 0138).
    cost_unknown: bool = False


class SaleReturnRead(BaseModel):
    """Retour en liste : l'en-tête, sans ses lignes."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    sale_id: UUID
    return_no: str
    reason: str | None
    returned_at: datetime
    total_refund: Amount
    refunded_total: Amount
    #: Soldé sans argent : la part d'une dette abandonnée, que le client n'a jamais versée.
    waived_total: Amount
    refund_status: RefundStatus
    #: Reste à rembourser. Dérivé : `total_refund - refunded_total - waived_total`.
    refund_due: Amount
    created_at: datetime


class SaleReturnDetail(SaleReturnRead):
    """Retour complet : en-tête, lignes rendues et remboursements versés."""

    items: list[SaleReturnItemRead]
    refunds: list[RefundLinkRead]
    payments: list[PaymentRead]


class SaleReturnList(BaseModel):
    """Retours d'une vente. Pas de pagination : une vente en porte une poignée."""

    model_config = ConfigDict(extra="forbid")

    items: list[SaleReturnRead]
    total: int
