"""Schémas du module Analytics.

Tous les montants sont **hors taxe** et sérialisés en chaînes : une marge n'est pas
un flottant. `tax_total` reste isolé — une taxe collectée n'a jamais été un revenu
(§ 4.10).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.costs import ARTICLE_COST
from app.core.money import Amount, Quantity, UnitCost
from app.modules.finance.schemas import StoredPaymentMethod
from app.modules.inventory.schemas import MovementType, StockReason
from app.modules.sales.schemas import ReceiptCompany, ReceiptCustomer

#: Longueur maximale d'une plage d'analyse, en jours. Aucun texte ne la fixe ;
#: la borne existe pour qu'une plage saisie de travers ne balaye pas dix ans de
#: lignes de vente dans la transaction d'une requête HTTP.
MAX_PERIOD_DAYS = 366

#: Longueur de la série journalière rendue, en jours (fin de période comprise).
DAILY_SERIES_DAYS = 30


class DailyCashPoint(BaseModel):
    """Un jour de caisse, dans le fuseau de l'entreprise."""

    model_config = ConfigDict(extra="forbid")

    day: date
    cash_in: Amount
    cash_out: Amount
    net_cash: Amount


class FinanceOverview(BaseModel):
    """« Où en est mon argent ? » — la réponse de la V1, en un écran.

    Trois familles de chiffres, qui ne se confondent pas :

    * la **trésorerie** — ce qui est entré et sorti, compensations exclues ;
    * le **résultat** — ce qui a été vendu et ce que cela a coûté, qu'il soit
      encaissé ou non ;
    * les **encours** — ce qui reste dû, dans les deux sens, à l'instant présent.
    """

    model_config = ConfigDict(extra="forbid")

    period_from: date
    period_to: date

    # Trésorerie de la période (méthode `offset` exclue).
    cash_in: Amount
    cash_out: Amount
    net_cash: Amount

    # Résultat de la période, hors taxe.
    net_revenue: Amount
    cogs_net: Amount
    gross_margin: Amount
    expenses_total: Amount
    fixed_expenses: Amount
    variable_expenses: Amount
    estimated_result: Amount

    # Détail du revenu, pour qui veut vérifier la soustraction.
    gross_revenue: Amount
    discount_total: Amount
    refund_net_amount: Amount
    tax_total: Amount
    cogs_gross: Amount
    cogs_returned: Amount
    #: CA net des lignes vendues à coût inconnu, sorti de `gross_margin` (ADR 0138) ;
    #: `cogs_*` ne portent que les lignes connues.
    unknown_cost_revenue: Amount = Decimal("0")
    #: « Bénéfice incomplet : N articles sans prix d'achat ».
    unknown_cost_products: int = 0
    sale_count: int

    # Encours à l'instant présent, sans bornes de période.
    receivables_open: Amount
    payables_open: Amount

    daily: list[DailyCashPoint]


# --------------------------------------------------------- classements par métrique


class ProductMetric(StrEnum):
    """Les huit métriques du Diagramme 7, et « jours sans vente » (ADR 0074), **jamais
    équivalentes**.

    Un « produit à forte valeur » n'existe pas comme mesure unique. Chaque classement
    porte donc le nom de sa métrique, et aucune n'est fusionnée avec une autre dans un
    score opaque (décision 12).
    """

    REVENUE = "revenue"
    MARGIN = "margin"
    QUANTITY = "quantity"
    FREQUENCY = "frequency"
    ROTATION = "rotation"
    VELOCITY = "velocity"
    DEMAND_TREND = "demand_trend"
    FUTURE_POTENTIAL = "future_potential"
    #: Neuvième, ajoutée au lot 3e (ADR 0074) : « Vente rare » de l'écran 22b.
    DAYS_SINCE_LAST_SALE = "days_since_last_sale"


#: Libellé affiché et unité de chaque métrique. Le libellé est la phrase que le § 7
#: de l'Architecture attend à l'écran ; l'unité empêche de lire des unités par jour
#: comme des francs.
METRIC_LABELS: dict[ProductMetric, tuple[str, str]] = {
    ProductMetric.REVENUE: ("Ventes générées", "XOF"),
    ProductMetric.MARGIN: ("Gagné sur les ventes", "XOF"),
    ProductMetric.QUANTITY: ("Quantité vendue", "unité"),
    ProductMetric.FREQUENCY: ("Fréquence de vente", "vente"),
    ProductMetric.ROTATION: ("Rotation du stock", "fois"),
    ProductMetric.VELOCITY: ("Vélocité des ventes", "unité/jour"),
    ProductMetric.DEMAND_TREND: ("Évolution de la demande", "%"),
    ProductMetric.FUTURE_POTENTIAL: ("Potentiel futur estimé", "unité"),
    ProductMetric.DAYS_SINCE_LAST_SALE: ("Jours sans vente", "jour"),
}

#: Longueur maximale d'un classement. Dix lignes suffisent à décider ; cent lignes
#: sont un export, et un export est une autre route.
MAX_RANKING_LIMIT = 50


class ProductRankRow(BaseModel):
    """Un produit et **sa** valeur pour la métrique demandée."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    product_name: str
    #: Chaîne, comme tout nombre décimal du projet. La précision dépend de la
    #: métrique : deux décimales pour un montant, trois pour une quantité.
    value: str
    #: Métrique 8 seulement : intervalle et modèle qui ont produit la valeur
    #: (décision 13). Absents des sept métriques observées, qui n'estiment rien.
    lower: str | None = None
    upper: str | None = None
    model_name: str | None = None
    model_version: str | None = None


class ProductRanking(BaseModel):
    """Classement pour **une seule** métrique, qui se nomme dans la réponse."""

    model_config = ConfigDict(extra="forbid")

    metric: ProductMetric
    metric_label: str
    unit: str
    period_from: date
    period_to: date
    #: Renseigné quand la métrique n'est pas encore calculable ; `items` est alors
    #: vide. « Données insuffisantes » plutôt qu'une valeur inventée (décision 13).
    unavailable_reason: str | None = None
    #: Métrique 8 seulement : date de production de la prévision — jamais « en
    #: direct » — et horizon couvert à partir de `forecast_as_of`.
    computed_at: datetime | None = None
    forecast_as_of: date | None = None
    horizon_days: int | None = None
    items: list[ProductRankRow]


class TimeseriesMeasure(StrEnum):
    """Les deux séries que la V1 sait tracer."""

    REVENUE = "revenue"
    MARGIN = "margin"


#: Libellé affiché de chaque série (mots simples, phase 15).
SERIES_LABELS: dict[TimeseriesMeasure, str] = {
    TimeseriesMeasure.REVENUE: "Vendu",
    TimeseriesMeasure.MARGIN: "Gagné sur les ventes",
}


class TimeseriesPoint(BaseModel):
    """Un jour de la série, dans le fuseau de l'entreprise."""

    model_config = ConfigDict(extra="forbid")

    day: date
    value: Amount


class Timeseries(BaseModel):
    """Série journalière d'une mesure nommée, jours creux à zéro.

    Les jours sans vente valent zéro et ne sont jamais omis : une courbe trouée se lit
    comme une absence de données, pas comme une caisse immobile.
    """

    model_config = ConfigDict(extra="forbid")

    measure: TimeseriesMeasure
    measure_label: str
    period_from: date
    period_to: date
    points: list[TimeseriesPoint]


class ProductHistoryItem(BaseModel):
    """Un mouvement de l'article, avec de quoi l'écrire en phrase (écran 08, ADR 0071)."""

    model_config = ConfigDict(extra="forbid")

    movement_id: UUID
    occurred_at: datetime
    type: MovementType
    reason_code: StockReason | None
    qty_delta: Quantity
    #: Client de la vente ou du retour, fournisseur de la livraison ; `None` sinon.
    counterparty: str | None
    #: Annulation d'un autre mouvement (ADR 0017).
    is_reversal: bool
    #: « Prix d'achat changé : 500 F → 600 F » (`cost_revaluation`, ADR 0156), au gérant seul.
    previous_unit_cost: Annotated[UnitCost | None, ARTICLE_COST] = None
    new_unit_cost: Annotated[UnitCost | None, ARTICLE_COST] = None


class ProductHistory(BaseModel):
    """« Ce qui s'est passé » et « Vendu ce mois » d'un article."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    #: Vendu depuis le 1er du mois, retours et annulations déduits.
    month_sold_qty: Quantity
    #: Jours écoulés du mois, aujourd'hui compris (« Environ 1 sac par jour »).
    month_days: int
    items: list[ProductHistoryItem]


# ------------------------------------------- clients et fournisseurs (écrans 13 à 16)

#: Taille par défaut des listes de personnes et de leurs historiques (ADR 0072).
PEOPLE_PAGE_SIZE = 50
#: Articles nommés sur une ligne d'achat ou de livraison, et sur la fiche fournisseur.
NAMED_ITEMS = 3
SUPPLIER_NAMED_PRODUCTS = 4


class PersonRow(BaseModel):
    """Un client ou un fournisseur dans la liste de l'écran 13.

    `owed` est `null` pour qui n'a pas le droit de lire les dettes (un vendeur) : il voit
    les personnes, jamais l'argent qu'elles doivent.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    phone: str | None
    #: Client : ce qu'il vous doit ; fournisseur : ce que vous lui devez.
    owed: Amount | None
    #: La plus ancienne dette encore ouverte (« Depuis 12 jours »).
    owed_since: datetime | None
    #: L'échéance ouverte la plus proche (« Avant le 10 octobre »).
    due_date: date | None
    #: Client : sa dernière vente confirmée ; fournisseur : sa dernière livraison.
    last_seen_at: datetime | None
    #: Le plus grand retard, en jours du fuseau de la boutique (« 12 jours de retard ») :
    #: `null` sans retard ou sans le droit de lire les dettes (ADR 0140).
    overdue_days: int | None = None
    #: Client : sa dernière relance WhatsApp (ADR 0143) ; `null` sans le droit des dettes.
    last_reminded_at: datetime | None = None
    #: Client « Facturer avec TVA » (ADR 0147) : la petite mention « TVA » de la liste.
    vat_liable: bool = False


class PeoplePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PersonRow]
    page: int
    page_size: int
    total: int
    #: Combien doivent (ou à combien on doit), et combien en tout ; `null` sans le droit.
    owing_count: int | None
    owed_total: Amount | None
    #: Les deux compteurs du sélecteur « Clients (15) · Fournisseurs (5) ».
    customer_count: int
    supplier_count: int


class OpenInvoiceRow(BaseModel):
    """Une facture non soldée d'un client, telle qu'« Encaisser » la propose (ADR 0140).

    `sale_id` et `sale_no` sont `null` pour une dette saisie à la main. `overdue_days`
    compte les jours depuis la date promise, dans le fuseau de la boutique : `null` le
    jour promis, avant, ou sans date promise.
    """

    model_config = ConfigDict(extra="forbid")

    debt_id: UUID
    sale_id: UUID | None
    sale_no: str | None
    invoice_date: datetime
    principal: Amount
    amount_paid: Amount
    balance: Amount
    due_date: date | None
    overdue_days: int | None


class OpenInvoicePage(BaseModel):
    """Les factures non soldées, les plus en retard d'abord, puis de la plus ancienne à la
    plus récente ; toutes, sans pagination (une boutique en compte quelques dizaines)."""

    model_config = ConfigDict(extra="forbid")

    items: list[OpenInvoiceRow]
    balance_total: Amount


class OpenDeliveryRow(BaseModel):
    """Une livraison reçue à crédit et pas encore soldée, telle que « Payer » la propose
    (prompt 47, bloc E ; ADR 0144). Une dette saisie à la main n'a aucun article."""

    model_config = ConfigDict(extra="forbid")

    debt_id: UUID
    delivered_at: datetime
    #: Les premiers articles, le plus gros (en valeur) d'abord ; `line_count` en tout.
    product_names: list[str]
    line_count: int
    principal: Amount
    amount_paid: Amount
    balance: Amount
    due_date: date | None
    overdue_days: int | None


class OpenDeliveryPage(BaseModel):
    """Les livraisons non soldées, les plus en retard d'abord, puis de la plus ancienne à
    la plus récente ; toutes, sans pagination."""

    model_config = ConfigDict(extra="forbid")

    items: list[OpenDeliveryRow]
    balance_total: Amount


class CustomerSheet(BaseModel):
    """Les tuiles de la fiche client (écran 14)."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    phone: str | None
    created_at: datetime
    owed: Amount | None
    owed_since: datetime | None
    #: Le plus grand retard de ses factures, comme dans la liste (ADR 0140).
    overdue_days: int | None = None
    #: Ventes confirmées depuis le 1er du mois, dans le fuseau de l'entreprise.
    month_total: Amount
    month_visits: int
    last_visit_at: datetime | None
    #: Dernière relance WhatsApp (ADR 0143) ; `null` jamais ou sans le droit des dettes.
    last_reminded_at: datetime | None = None


class CustomerSaleRow(BaseModel):
    """Un achat du client : la vente, ses premiers articles et ce qu'il en reste dû."""

    model_config = ConfigDict(extra="forbid")

    sale_id: UUID
    sale_no: str
    sold_at: datetime
    status: Literal["confirmed", "cancelled"]
    total: Amount
    balance: Amount
    debt_status: Literal["open", "partially_paid", "paid", "written_off"] | None
    has_returns: bool
    returned_total: Amount
    #: Les trois premiers articles, dans l'ordre de saisie, et le nombre de lignes.
    item_names: list[str]
    item_count: int


class CustomerSalePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CustomerSaleRow]
    page: int
    page_size: int
    total: int


class PersonPaymentRow(BaseModel):
    """Un versement d'un client, ou à un fournisseur, et ce qu'il paie."""

    model_config = ConfigDict(extra="forbid")

    payment_id: UUID
    paid_at: datetime
    amount: Amount
    method: str
    #: Client : vrai si le versement règle une dette, faux s'il est payé à la vente.
    on_debt: bool
    #: La vente payée (client), directement ou par sa dette.
    sale_id: UUID | None
    sale_no: str | None
    #: La dette réglée et sa date (fournisseur : « Livraison du 3 oct. »).
    debt_id: UUID | None
    debt_created_at: datetime | None


class PersonPaymentPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PersonPaymentRow]
    page: int
    page_size: int
    total: int


class SupplierSheet(BaseModel):
    """Les tuiles de la fiche fournisseur (écran 16)."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    phone: str | None
    address: str | None
    created_at: datetime
    owed: Amount | None
    due_date: date | None
    #: Livré depuis le 1er du mois (montant `null` sans le droit de lire les dettes).
    month_total: Amount | None
    month_deliveries: int
    #: Le plus grand retard de ses livraisons à payer (ADR 0144), comme dans la liste.
    overdue_days: int | None = None
    #: Ce qu'il livre : quatre articles nommés, et combien en tout.
    product_names: list[str]
    product_count: int


class DeliveryLineRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    name: str
    qty: Quantity
    unit: str


class SupplierDeliveryRow(BaseModel):
    """Une livraison (une dette fournisseur) et ses principaux articles."""

    model_config = ConfigDict(extra="forbid")

    debt_id: UUID
    #: `LF-000001` (ADR 0161) ; `null` pour une dette saisie à la main.
    delivery_no: str | None = None
    created_at: datetime
    total: Amount
    balance: Amount
    status: Literal["open", "partially_paid", "paid", "written_off"]
    due_date: date | None
    #: Les trois plus grosses lignes ; une dette saisie à la main n'en a aucune.
    lines: list[DeliveryLineRow]
    line_count: int


class SupplierDeliveryPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[SupplierDeliveryRow]
    page: int
    page_size: int
    total: int


# ------------------------------------------------------------- l'argent (écrans 17 à 21)


class MoneyPeriod(StrEnum):
    """Les trois puces de l'écran 17. « Choisir des dates » passe par `from` et `to`."""

    TODAY = "today"
    WEEK = "week"
    MONTH = "month"


class MoneyBucket(BaseModel):
    """Une paire de barres du graphique « Entrées et sorties ».

    `key` dit le découpage : moment de la journée (`morning`, `noon`, `afternoon`,
    `evening`), jour (`2026-10-06`) ou semaine (`week-1` à `week-5`). Le front en tire le
    mot affiché ; `start` et `end` sont les jours couverts.
    """

    model_config = ConfigDict(extra="forbid")

    key: str
    start: date
    end: date
    cash_in: Amount
    cash_out: Amount


class BiggestExpense(BaseModel):
    """La plus grosse dépense de la période : la raison d'une perte."""

    model_config = ConfigDict(extra="forbid")

    expense_id: UUID
    expense_no: str
    category_name: str
    label: str
    amount: Amount
    spent_at: date


class OwedRow(BaseModel):
    """Une personne qui doit, ou à qui l'on doit, dans les cartes du bas de l'écran 17."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    owed: Amount
    owed_since: datetime | None
    due_date: date | None


class OwedSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: Amount
    count: int
    #: Clients : les trois qui doivent le plus ; fournisseurs : tous, échéance proche d'abord.
    rows: list[OwedRow]


class MoneyOverview(BaseModel):
    """Écran 17 « L'argent » : gagné ou perdu, la caisse, le graphique, ce qui est dû.

    Le résultat suit les définitions de `FinanceOverview` (§ 4.10) : vendu = chiffre
    d'affaires net hors taxe, prix d'achat = coût des ventes net, gagné = vendu − prix
    d'achat − dépenses. Les cartes du bas sont `null` sans le droit de lire les dettes.
    """

    model_config = ConfigDict(extra="forbid")

    period: MoneyPeriod | None
    period_from: date
    period_to: date
    sold: Amount
    cogs: Amount
    expenses: Amount
    #: Gagné = vendu − ventes à coût inconnu − prix d'achat − dépenses (ADR 0138).
    result: Amount
    #: Vendu sur un stock à coût inconnu : compté dans `sold`, sorti de `result`.
    unknown_cost_sold: Amount = Decimal("0")
    #: « Bénéfice incomplet : N articles sans prix d'achat ».
    unknown_cost_products: int = 0
    cash_in: Amount
    cash_out: Amount
    net_cash: Amount
    grain: Literal["moment", "day", "week"]
    buckets: list[MoneyBucket]
    biggest_expense: BiggestExpense | None
    receivables: OwedSummary | None
    payables: OwedSummary | None


class CashLineKind(StrEnum):
    """De quoi parle une ligne de caisse (écran 21)."""

    SALE = "sale"
    DEBT_IN = "debt_in"
    DEBT_OUT = "debt_out"
    EXPENSE = "expense"
    REFUND = "refund"
    OTHER_IN = "other_in"
    OTHER_OUT = "other_out"


class CashJournalLine(BaseModel):
    """Une ligne de l'écran 21. Une annulation (`is_reversal`) décrit le paiement
    qu'elle contre-passe : mêmes `kind` et noms, montant de sens opposé."""

    model_config = ConfigDict(extra="forbid")

    payment_id: UUID
    kind: CashLineKind
    paid_at: datetime
    method: str
    #: Positif pour une entrée, négatif pour une sortie.
    signed_amount: Amount
    cancelled: bool
    is_reversal: bool
    reversal_of: UUID | None
    cancel_reason: str | None
    #: « V-001046 », « R-000003 », « D-000012 » : la pièce concernée, s'il y en a une.
    document_no: str | None
    sale_id: UUID | None
    #: Le client, le fournisseur ou la catégorie de dépense ; `null` pour un client de passage.
    party_name: str | None
    expense_label: str | None
    #: Ligne d'une correction de vente (ADR 0119) : l'annulation de l'encaissement de la
    #: vente corrigée, ou l'encaissement de la vente qui la remplace.
    correction: bool = False


class CashMethodTotal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: str
    net: Amount


class CashDayTotal(BaseModel):
    """Le total d'un jour de la période (ADR 0151), mêmes règles que les totaux."""

    model_config = ConfigDict(extra="forbid")

    day: date
    cash_in: Amount
    cash_out: Amount
    net_cash: Amount


class CashJournal(BaseModel):
    """Écran 21 « Entrées et sorties » d'un jour, d'une semaine ou d'un mois (ADR 0151)."""

    model_config = ConfigDict(extra="forbid")

    #: Premier jour de la période (le jour demandé pour l'ancien `?day=`).
    day: date
    period_from: date
    period_to: date
    cash_in: Amount
    cash_out: Amount
    net_cash: Amount
    by_method: list[CashMethodTotal]
    #: Les jours qui ont bougé, du plus récent au plus ancien.
    days: list[CashDayTotal]
    #: Une page de lignes, de la plus récente à la plus ancienne.
    lines: list[CashJournalLine]
    page: int
    page_size: int
    #: Toutes les lignes de la période, toutes pages comprises.
    total_lines: int
    #: Vrai s'il reste des lignes après cette page.
    truncated: bool


class ExpenseCategoryTotal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: UUID
    name: str
    total: Amount


class RecentExpense(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expense_id: UUID
    expense_no: str
    category_name: str
    label: str
    #: Note de la dépense (ADR 0151), `null` sans note.
    note: str | None = None
    amount: Amount
    spent_at: date
    #: Le moyen du paiement de la dépense ; `null` si elle n'est pas payée.
    method: str | None


class ExpensesSummary(BaseModel):
    """Écran 20, colonne de droite : ce mois-ci par type et les dernières dépenses."""

    model_config = ConfigDict(extra="forbid")

    period_from: date
    period_to: date
    total: Amount
    by_category: list[ExpenseCategoryTotal]
    recent: list[RecentExpense]


# ------------------------------------------------------------ conseils (écran 22c)


class NextWeekRow(BaseModel):
    """« La semaine prochaine, vous devriez vendre environ 7 sacs (entre 5 et 9) »."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    product_name: str
    unit: str
    #: Somme des 7 prochains jours prévus, et ses bornes.
    expected: Quantity
    lower: Quantity | None
    upper: Quantity | None
    #: Stock à l'instant ; `low` s'il ne couvre pas la quantité prévue.
    on_hand: Quantity
    low: bool


class NextWeekForecast(BaseModel):
    """Écran 22c. `enabled` faux : l'Intelligence est coupée ; `items` vide sans prévision."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    as_of: date | None
    computed_at: datetime | None
    model_name: str | None
    model_version: str | None
    items: list[NextWeekRow]
    #: Articles qui n'ont pas encore assez d'historique pour une prévision.
    insufficient_count: int


class HistoryLine(BaseModel):
    """Une ligne de l'Historique des réglages (écran 24d, ADR 0075)."""

    model_config = ConfigDict(extra="forbid")

    id: int
    occurred_at: datetime
    actor_user_id: UUID | None
    actor_name: str | None
    #: « FD » pour Fatou Diop, « CG » pour une action de CoGes lui-même.
    initials: str
    #: « Fatou a changé le prix de Riz brisé 25 kg : 15 000 FCFA → 15 500 FCFA ».
    sentence: str


class HistoryPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[HistoryLine]
    page: int
    page_size: int
    total: int


# ----------------------------------------------------- reçus de règlement (ADR 0142)


class SettlementReceiptPart(BaseModel):
    """Un moyen du règlement : « Espèces 5 000 F » ; annulé, il le dit."""

    model_config = ConfigDict(extra="forbid")

    method: StoredPaymentMethod
    amount: Amount
    cancelled: bool


class SettlementReceiptLine(BaseModel):
    """Une facture du reçu, telle qu'elle était au moment du règlement."""

    model_config = ConfigDict(extra="forbid")

    debt_id: UUID
    sale_id: UUID | None
    #: Numéro et date de la vente (immuables une fois la vente confirmée) ; `None` pour
    #: une dette saisie à la main.
    sale_no: str | None
    invoice_date: datetime | None
    principal: Amount
    paid_before: Amount
    paid_now: Amount
    balance_after: Amount


class SettlementReceipt(BaseModel):
    """Reçu de règlement `RG-000001` (prompt 47, bloc R ; ADR 0142).

    Montants lus dans le règlement et ses lignes figées, jamais dans les dettes : un reçu
    réimprimé dit ce qui était vrai au moment du règlement. Seuls l'en-tête de la boutique
    et l'état « annulé » sont lus au moment de l'affichage.
    """

    model_config = ConfigDict(extra="forbid")

    settlement_id: UUID
    receipt_no: str
    received_at: datetime
    #: Toutes les parts ont été annulées (ADR 0038) : le reçu porte « ANNULÉ ».
    cancelled: bool
    company: ReceiptCompany
    customer: ReceiptCustomer
    #: Prénom de qui a encaissé ; `None` si le compte n'existe plus.
    received_by: str | None
    parts: list[SettlementReceiptPart]
    amount: Amount
    lines: list[SettlementReceiptLine]
    #: Ce que le client doit encore, toutes factures, juste après ce règlement.
    balance_after: Amount


class ReceiptRow(BaseModel):
    """Un reçu dans la fiche du client."""

    model_config = ConfigDict(extra="forbid")

    settlement_id: UUID
    receipt_no: str
    received_at: datetime
    amount: Amount
    cancelled: bool
    methods: list[StoredPaymentMethod]


class ReceiptPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ReceiptRow]
    page: int
    page_size: int
    total: int


type StatementKind = Literal[
    "invoice",
    "delivery",
    "payment",
    "offset",
    "payment_cancelled",
    "write_off",
    "sale_cancelled",
]


class StatementLine(BaseModel):
    """Un mouvement du relevé de compte (ADR 0143), dans l'ordre du temps.

    `debit` : ce que le client doit en plus (facture, règlement annulé) ; `credit` : ce
    qui le diminue (règlement, retour déduit, dette abandonnée, vente annulée) ; l'un des
    deux est à zéro. `balance` : ce qu'il doit juste après. `label` : la ligne en mots,
    la même à l'écran et dans le PDF.
    """

    model_config = ConfigDict(extra="forbid")

    at: datetime
    kind: StatementKind
    label: str
    debt_id: UUID
    sale_id: UUID | None
    sale_no: str | None
    settlement_id: UUID | None
    receipt_no: str | None
    method: StoredPaymentMethod | None
    debit: Amount
    credit: Amount
    balance: Amount


class CustomerStatement(BaseModel):
    """Relevé de compte d'un client sur une période (prompt 47, bloc A ; ADR 0143).

    `closing_balance` = `opening_balance` + `total_debit` − `total_credit`, et, quand la
    période va jusqu'à aujourd'hui, ce que doivent ses dettes ouvertes (testé).
    """

    model_config = ConfigDict(extra="forbid")

    company: ReceiptCompany
    customer: ReceiptCustomer
    period_from: date
    period_to: date
    opening_balance: Amount
    total_debit: Amount
    total_credit: Amount
    closing_balance: Amount
    lines: list[StatementLine]


class ReceiptSupplier(BaseModel):
    """Le fournisseur d'une pièce de paiement ou d'un relevé (ADR 0144)."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    code: str | None
    name: str
    phone: str | None


class SupplierSlipLine(BaseModel):
    """Une livraison réglée par le paiement, telle qu'elle était à ce moment-là."""

    model_config = ConfigDict(extra="forbid")

    debt_id: UUID
    delivered_at: datetime
    product_names: list[str]
    principal: Amount
    paid_before: Amount
    paid_now: Amount
    balance_after: Amount


class SupplierPaymentSlip(BaseModel):
    """Pièce de paiement fournisseur `PF-000001` (prompt 47, bloc E ; ADR 0144).

    Document interne, même contenu que le reçu d'un client (ADR 0142) : montants lus dans
    le règlement et ses lignes figées, les livraisons concernées au lieu des factures.
    """

    model_config = ConfigDict(extra="forbid")

    settlement_id: UUID
    payment_no: str
    paid_at: datetime
    #: Toutes les parts ont été annulées (ADR 0038) : la pièce porte « ANNULÉ ».
    cancelled: bool
    company: ReceiptCompany
    supplier: ReceiptSupplier
    #: Prénom de qui a payé ; `None` si le compte n'existe plus.
    paid_by: str | None
    parts: list[SettlementReceiptPart]
    amount: Amount
    lines: list[SupplierSlipLine]
    #: Ce que la boutique doit encore au fournisseur, toutes livraisons, juste après.
    balance_after: Amount


class SupplierStatement(BaseModel):
    """Relevé d'un fournisseur : ce que la boutique lui doit (prompt 47, bloc E ; ADR 0144).

    Mêmes règles que le relevé d'un client (ADR 0143) : `debit` = livré à crédit (ou
    paiement annulé), `credit` = payé ou abandonné ; solde de fin = dettes ouvertes.
    """

    model_config = ConfigDict(extra="forbid")

    company: ReceiptCompany
    supplier: ReceiptSupplier
    period_from: date
    period_to: date
    opening_balance: Amount
    total_debit: Amount
    total_credit: Amount
    closing_balance: Amount
    lines: list[StatementLine]
