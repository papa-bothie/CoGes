"""Les chiffres des exports PDF pour le comptable (prompt 35, bloc X, ADR 0114).

Chaque rapport est lu **par les façades** qui servent déjà l'écran correspondant, avec la
même règle : c'est ce qui garantit que le PDF dit exactement ce que l'écran dit pour la
même période (tests `test_accountant_pdf.py`). Aucune requête ici, aucun HTTP ; la mise en
page vit dans `documents.py`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal, TypedDict
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core import clock, costs
from app.core.display import PAYMENT_METHODS
from app.core.errors import BusinessRuleError, PermissionDeniedError, ValidationFailedError
from app.core.tenancy import NIL_USER_ID, TenantContext
from app.modules.analytics.schemas import CashJournalLine, CashLineKind
from app.modules.analytics.service import (
    DocumentTooLongError,
    _bounds,
    _check_period,
    _method_rank,
    journal_lines,
)
from app.modules.categories import service as categories_service
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.expenses import service as expenses_service
from app.modules.finance import service as finance_service
from app.modules.inventory import service as inventory_service
from app.modules.inventory.schemas import StockLine
from app.modules.sales import service as sales_service
from app.modules.suppliers import service as suppliers_service
from app.modules.users import service as users_service

if TYPE_CHECKING:
    from app.modules.analytics.purchases import PurchaseFilters

ZERO = Decimal("0")
#: Ventes, articles ou dépenses lus par page.
_PAGE = 100
#: Ventes ou lignes de caisse au plus dans un document de la file : au-delà, la période
#: est trop chargée pour un document lisible, refusée en clair (ADR 0114).
MAX_DOCUMENT_LINES = 20_000
#: Lignes au plus d'un document fait dans la requête (stock, dépenses, dettes), environ
#: 3 s de rendu : au-delà, il passe par la file d'exports (ADR 0114).
MAX_IMMEDIATE_LINES = 1_000
#: Bornes de l'ancienneté d'une dette, en jours (0-30, 31-60, 61-90, plus de 90).
AGING_BUCKETS: tuple[tuple[str, int | None], ...] = (
    ("0 à 30 jours", 30),
    ("31 à 60 jours", 60),
    ("61 à 90 jours", 90),
    ("Plus de 90 jours", None),
)

ReportKind = Literal["sales", "cash", "stock", "expenses", "debts", "purchases"]


@dataclass(frozen=True, slots=True)
class Masthead:
    """L'en-tête commun : qui édite, pour qui, quand, sur quelle période."""

    company_name: str
    address: str | None
    phone: str | None
    ninea: str | None
    rc: str | None
    currency: str
    timezone: str
    logo_png: bytes | None
    edited_at: datetime
    edited_by: str
    period_from: date | None
    period_to: date | None


def masthead(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
) -> Masthead:
    company = companies_service.get_current_company(session, ctx)
    if ctx.user_id == NIL_USER_ID:
        author = "Accès support CoGes"
    else:
        author = users_service.names_by_id(session, ctx, [ctx.user_id]).get(ctx.user_id) or ""
    return Masthead(
        company_name=company.name,
        address=company.address,
        phone=company.phone,
        ninea=company.ninea,
        rc=company.rc,
        currency=company.currency,
        timezone=company.timezone,
        logo_png=companies_service.logo_png(session, ctx),
        edited_at=clock.now().astimezone(ZoneInfo(company.timezone)),
        edited_by=author,
        period_from=period_from,
        period_to=period_to,
    )


def check_period(period_from: date, period_to: date) -> None:
    """366 jours au plus, et la fin après le début (règle de l'écran Argent)."""
    _check_period(period_from, period_to)


def _method(method: str) -> str:
    return PAYMENT_METHODS.get(method, method)


# --------------------------------------------------------------------------- ventes


@dataclass(frozen=True, slots=True)
class SaleLine:
    sale_no: str
    sold_at: datetime
    customer: str
    total: Decimal
    paid: Decimal
    remaining: Decimal
    methods: str


@dataclass
class SalesReport:
    masthead: Masthead
    lines: list[SaleLine] = field(default_factory=list)
    #: (jour local, nombre de ventes, total), comme `GET /sales/day-totals`.
    by_day: list[tuple[date, int, Decimal]] = field(default_factory=list)
    #: Encaissé à la vente par moyen ; le reste du payé l'a été plus tard, sur la dette.
    by_method: list[tuple[str, Decimal]] = field(default_factory=list)
    settled_later: Decimal = ZERO
    subtotal: Decimal = ZERO
    discounts: Decimal = ZERO
    taxes: Decimal = ZERO
    total: Decimal = ZERO
    returned: Decimal = ZERO
    paid: Decimal = ZERO
    remaining: Decimal = ZERO
    cancelled_count: int = 0

    @property
    def net(self) -> Decimal:
        return self.total - self.returned


def sales_report(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> SalesReport:
    """Ventes confirmées de la période, par jour local (mêmes bornes que la liste)."""
    head = masthead(session, ctx, period_from=period_from, period_to=period_to)
    start, end = _bounds(period_from, period_to, head.timezone)
    zone = ZoneInfo(head.timezone)
    report = SalesReport(masthead=head)
    by_day: dict[date, list[Decimal]] = {}
    by_method: dict[str, Decimal] = {}
    page = 1
    while True:
        sales, total, returned = sales_service.list_sales(
            session,
            ctx,
            page=page,
            page_size=_PAGE,
            status="confirmed",
            date_from=start,
            date_to=end,
            include_drafts=False,
        )
        if page == 1 and total > MAX_DOCUMENT_LINES:
            # Compté avant de lire le détail : rien n'est mis en page pour rien.
            raise DocumentTooLongError("ventes", MAX_DOCUMENT_LINES)
        customers = customers_service.names_by_ids(
            session, ctx, [sale.customer_id for sale in sales if sale.customer_id]
        )
        paid_by_sale = finance_service.paid_by_sales(session, ctx, [sale.id for sale in sales])
        for sale in sales:
            direct = paid_by_sale.get(sale.id, {})
            ranked = sorted(direct.items(), key=lambda item: _method_rank(item[0]))
            for method, amount in ranked:
                by_method[method] = by_method.get(method, ZERO) + amount
            remaining = sale.total - sale.paid_total
            report.lines.append(
                SaleLine(
                    sale_no=sale.sale_no,
                    sold_at=sale.sold_at.astimezone(zone),
                    customer=customers.get(sale.customer_id, "") if sale.customer_id else "",
                    total=sale.total,
                    paid=sale.paid_total,
                    remaining=remaining,
                    methods=" + ".join(_method(m) for m, _ in ranked) or "À crédit",
                )
            )
            report.subtotal += sale.subtotal
            report.discounts += sale.discount_total
            report.taxes += sale.tax_total
            report.total += sale.total
            report.paid += sale.paid_total
            report.remaining += remaining
            report.returned += returned.get(sale.id, ZERO)
            day = by_day.setdefault(sale.sold_at.astimezone(zone).date(), [ZERO, ZERO])
            day[0] += 1
            day[1] += sale.total
        if page * _PAGE >= total:
            break
        page += 1
    report.lines.sort(key=lambda line: (line.sold_at, line.sale_no))
    report.by_day = [(day, int(count), amount) for day, (count, amount) in sorted(by_day.items())]
    report.by_method = [
        (_method(method), amount)
        for method, amount in sorted(by_method.items(), key=lambda item: _method_rank(item[0]))
    ]
    report.settled_later = report.paid - sum(by_method.values(), ZERO)
    _, cancelled_count, _ = sales_service.list_sales(
        session,
        ctx,
        page=1,
        page_size=1,
        status="cancelled",
        date_from=start,
        date_to=end,
        include_drafts=False,
    )
    report.cancelled_count = cancelled_count
    return report


# --------------------------------------------------------------------------- caisse


@dataclass
class CashReport:
    masthead: Masthead
    opening: Decimal
    cash_in: Decimal
    cash_out: Decimal
    #: (jour local, entré, sorti).
    by_day: list[tuple[date, Decimal, Decimal]]
    by_method: list[tuple[str, Decimal]]
    lines: list[CashJournalLine]

    @property
    def closing(self) -> Decimal:
        return self.opening + self.cash_in - self.cash_out


def cash_report(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> CashReport:
    """Entrées et sorties de la période, compensations exclues, soldes de début et de fin.

    Mêmes règles que l'écran 17 et l'écran 21 (`finance_service.cash_summary` : ni
    compensation, ni paiement annulé, ni annulation). Les lignes annulées sont listées
    sans être comptées, comme à l'écran.
    """
    head = masthead(session, ctx, period_from=period_from, period_to=period_to)
    start, end = _bounds(period_from, period_to, head.timezone)
    before = finance_service.cash_summary(
        session,
        ctx,
        period_from=datetime(1970, 1, 1, tzinfo=UTC),
        period_to=start - timedelta(microseconds=1),
    )
    cash = finance_service.cash_summary(session, ctx, period_from=start, period_to=end)
    days: dict[date, list[Decimal]] = {}
    for day, direction, total in finance_service.daily_cash(
        session, ctx, period_from=start, period_to=end, timezone=head.timezone
    ):
        pair = days.setdefault(day, [ZERO, ZERO])
        pair[0 if direction == "inflow" else 1] += total
    by_method = finance_service.cash_by_method(session, ctx, period_from=start, period_to=end)
    raw = finance_service.cash_journal(
        session, ctx, period_from=start, period_to=end, limit=MAX_DOCUMENT_LINES + 1
    )
    if len(raw) > MAX_DOCUMENT_LINES:
        raise DocumentTooLongError("lignes de caisse", MAX_DOCUMENT_LINES)
    lines = journal_lines(session, ctx, list(reversed(raw)))
    return CashReport(
        masthead=head,
        opening=before["inflow"] - before["outflow"],
        cash_in=cash["inflow"],
        cash_out=cash["outflow"],
        by_day=[(day, pair[0], pair[1]) for day, pair in sorted(days.items())],
        by_method=[
            (_method(method), net)
            for method, net in sorted(by_method.items(), key=lambda item: _method_rank(item[0]))
        ],
        lines=lines,
    )


def cash_line_label(line: CashJournalLine) -> str:
    """Ce qu'une ligne de caisse raconte, en mots (comme la liste de l'écran 21)."""
    number = (line.document_no or "").rsplit("-", 1)[-1].lstrip("0") or line.document_no or ""
    who = f" — {line.party_name}" if line.party_name else ""
    kind = line.kind
    if kind is CashLineKind.SALE:
        text = f"Vente n° {number}{who}"
    elif kind is CashLineKind.DEBT_IN:
        text = f"Dette réglée{who}"
    elif kind is CashLineKind.DEBT_OUT:
        text = f"Fournisseur payé{who}"
    elif kind is CashLineKind.EXPENSE:
        label = f" : {line.expense_label}" if line.expense_label else ""
        text = f"Dépense{who}{label}"
    elif kind is CashLineKind.REFUND:
        text = f"Remboursement, retour n° {number}{who}"
    else:
        text = "Autre entrée" if line.signed_amount >= 0 else "Autre sortie"
    if line.is_reversal:
        return f"Annulation : {text}"
    if line.cancelled:
        return f"{text} (annulé)"
    return text


# ---------------------------------------------------------------------------- stock


#: Le lieu d'un état du stock (prompt 49 F3, ADR 0149) : la boutique, le dépôt, ou les
#: deux en colonnes. `None` : l'état d'avant le dépôt, identique à l'octet près.
type StockPlace = Literal["store", "reserve", "all"]

#: Le lieu en mots, dans le titre du document (amendement 1 : « boutique », « dépôt »).
STOCK_PLACE_TITLES: dict[str, str] = {
    "store": "État du stock en boutique",
    "reserve": "État du stock au dépôt",
    "all": "État du stock, boutique et dépôt",
}


#: Catégories choisies au plus pour un document, comme pour un inventaire.
MAX_CATEGORIES = 100


@dataclass(frozen=True, slots=True)
class StockFilters:
    """Ce que l'on choisit d'imprimer (ADR 0160) ; vide : tout le stock, comme avant."""

    #: Chaque catégorie emporte ses sous-catégories.
    category_ids: tuple[UUID, ...] = ()
    in_stock: bool = False
    #: Épuisés et bientôt épuisés : le filtre `watch` de l'écran Stock.
    watch: bool = False
    #: « Avec » ou « Sans les valeurs » ; `None` : ce que la personne a le droit de voir.
    values: bool | None = None

    @property
    def narrowed(self) -> bool:
        return bool(self.category_ids) or self.in_stock or self.watch

    def params(self) -> dict[str, object]:
        """Pour la file d'exports et l'audit : seulement ce qui est choisi."""
        chosen: dict[str, object] = {}
        if self.category_ids:
            chosen["category_ids"] = [str(key) for key in self.category_ids]
        if self.in_stock:
            chosen["in_stock"] = True
        if self.watch:
            chosen["watch"] = True
        if self.values is not None:
            chosen["values"] = self.values
        return chosen

    @classmethod
    def from_params(cls, params: dict[str, Any]) -> StockFilters:
        return cls(
            category_ids=tuple(UUID(key) for key in params.get("category_ids") or ()),
            in_stock=bool(params.get("in_stock", False)),
            watch=bool(params.get("watch", False)),
            values=params.get("values"),
        )


def stock_cost_view(ctx: TenantContext, filters: StockFilters) -> str:
    """Ce que ce document montre des coûts, pour cette personne (ADR 0137, 0160).

    Demander les valeurs sans voir les prix d'achat : 403. Qui ne voit que le total
    général le perd dès qu'un filtre réduit la liste : filtrée jusqu'à un seul article,
    elle donnerait son prix d'achat.
    """
    if filters.values and not costs.can_see_costs(ctx):
        raise PermissionDeniedError(details={"required_permission": costs.COSTS_READ})
    if filters.values is False:
        return costs.NONE
    shown = costs.view(ctx)
    return costs.NONE if shown == costs.TOTAL and filters.narrowed else shown


def apportion(total: Decimal, exact: Sequence[Decimal]) -> list[Decimal]:
    """Partage `total` entre des parts connues au centime, dont la somme peut s'en écarter
    d'un arrondi de lieu (`split_value`, ADR 0155).

    Toutes les parts sont des francs entiers, sauf la plus grande, qui porte les centimes :
    la somme est exacte, et le reste une fois chaque part arrondie au franc sur le papier.
    """
    if not exact:
        return []
    shares = [Decimal(int(value)) for value in exact]
    rest = total - sum(shares, ZERO)
    by_fraction = sorted(range(len(exact)), key=lambda i: exact[i] - shares[i], reverse=True)
    for index in by_fraction[: max(int(rest), 0)]:
        shares[index] += 1
    largest = max(range(len(exact)), key=lambda i: shares[i])
    shares[largest] += total - sum(shares, ZERO)
    return shares


@dataclass(frozen=True, slots=True)
class StockGroup:
    """Une catégorie de l'état : ses articles, et sa valeur au gérant seul."""

    name: str
    count: int
    value: Decimal | None


@dataclass(frozen=True, slots=True)
class StockReportLine:
    name: str
    #: Chemin de la catégorie (« Boissons > Eau ») : deux sous-catégories de même nom, sous
    #: deux parents, restent deux groupes.
    category: str
    qty: Decimal
    unit: str
    #: `None` sans `costs:read` : le comptable a les quantités et le total (ADR 0137).
    avg_cost: Decimal | None
    value: Decimal | None
    tracked: bool
    #: Colonnes « En boutique » et « Au dépôt » de l'état « Tout » (ADR 0149).
    store_qty: Decimal | None = None
    reserve_qty: Decimal | None = None
    #: En stock sans prix d'achat : ni coût ni valeur, jamais 0 F (ADR 0138).
    cost_pending: bool = False


@dataclass
class StockReport:
    masthead: Masthead
    lines: list[StockReportLine]
    #: `None` pour qui ne voit ni les coûts ni les bénéfices (`costs.can_see_total`).
    total_value: Decimal | None
    #: Coût moyen et valeur par ligne : au gérant seul (ADR 0137).
    detailed: bool = True
    #: Le lieu choisi, écrit dans l'en-tête ; `None` sans dépôt (ADR 0149).
    place: StockPlace | None = None
    #: Une par catégorie, dans l'ordre des lignes ; la somme des valeurs est `total_value`.
    groups: list[StockGroup] = field(default_factory=list)
    #: Les choix en mots, sous le titre (ADR 0160) ; vide sans choix.
    choices: list[str] = field(default_factory=list)
    #: Articles sans prix d'achat, hors de la valeur ; 0 quand aucune valeur n'est montrée.
    incomplete_count: int = 0


class DepotNotActiveError(BusinessRuleError):
    """Un état « au dépôt » ou « Tout » demandé par une boutique sans dépôt."""

    code = "depot_not_active"
    default_message = "Le dépôt n'est pas activé : l'état du stock est celui de la boutique."


def stock_place(value: str | None) -> StockPlace | None:
    """Un lieu venu d'ailleurs (file d'exports), vérifié."""
    if value is None:
        return None
    if value not in STOCK_PLACE_TITLES:
        raise ValueError(f"lieu inconnu : {value}")
    return value  # type: ignore[return-value]


def check_stock_place(
    session: Session, ctx: TenantContext, place: StockPlace | None
) -> StockPlace | None:
    """Le lieu retenu : sans dépôt, l'état d'avant (« store » compris), sinon 409."""
    if place is None or inventory_service.has_reserve(session, ctx):
        return place
    if place == "store":
        return None
    raise DepotNotActiveError(details={"location": place})


def _place_value(line: StockLine, place: StockPlace) -> Decimal | None:
    """Valeur d'un lieu, celle de l'écran (ADR 0155) ; un article qui n'a pas de lieu (non
    suivi) est compté en boutique."""
    if place == "reserve":
        return line.reserve_value
    return line.stock_value if line.store_value is None else line.store_value


def _kind_qty(line: StockLine, kind: str) -> Decimal:
    return sum((place.qty_on_hand for place in line.locations if place.kind == kind), Decimal("0"))


NO_CATEGORY = "Sans catégorie"


def _report_line(
    line: StockLine, place: StockPlace | None, detailed: bool, paths: dict[UUID, str]
) -> StockReportLine:
    name = line.name
    category = NO_CATEGORY if line.category_id is None else paths.get(line.category_id, NO_CATEGORY)
    if place in ("store", "reserve"):
        qty = line.place_qty if line.place_qty is not None else Decimal("0")
        return StockReportLine(
            name=name,
            category=category,
            qty=qty,
            unit=line.unit,
            avg_cost=line.avg_cost if detailed else None,
            value=_place_value(line, place) if detailed else None,
            tracked=line.is_stock_tracked,
            cost_pending=line.cost_pending,
        )
    return StockReportLine(
        name=name,
        category=category,
        qty=line.qty_on_hand,
        unit=line.unit,
        avg_cost=line.avg_cost if detailed else None,
        value=line.stock_value if detailed else None,
        tracked=line.is_stock_tracked,
        store_qty=_kind_qty(line, "store") if place == "all" else None,
        reserve_qty=_kind_qty(line, "reserve") if place == "all" else None,
        cost_pending=line.cost_pending,
    )


NO_FILTERS = StockFilters()


class StockQuery(TypedDict):
    """Les filtres tels que la façade du Stock les prend, liste et totaux."""

    status: str | None
    category_ids: set[UUID] | None
    in_stock: bool
    location: str | None


def _stock_query(
    session: Session, ctx: TenantContext, filters: StockFilters, location: str | None
) -> StockQuery:
    return {
        "status": "watch" if filters.watch else None,
        "category_ids": check_categories(session, ctx, filters) if filters.category_ids else None,
        "in_stock": filters.in_stock,
        "location": location,
    }


def check_categories(session: Session, ctx: TenantContext, filters: StockFilters) -> set[UUID]:
    """Les catégories choisies et leurs sous-catégories ; une inconnue : 404."""
    return categories_service.with_descendants(session, ctx, filters.category_ids)


def _choices(filters: StockFilters, paths: dict[UUID, str]) -> list[str]:
    said: list[str] = []
    if filters.category_ids:
        names = sorted({paths[key] for key in filters.category_ids}, key=str.casefold)
        said.append(f"{'Catégories' if len(names) > 1 else 'Catégorie'} : {', '.join(names)}")
    if filters.in_stock:
        said.append("Seulement les articles en stock")
    if filters.watch:
        said.append("Seulement à surveiller (épuisés et bientôt épuisés)")
    if filters.values is False:
        said.append("Sans les valeurs")
    return said


def stock_report(
    session: Session,
    ctx: TenantContext,
    *,
    cost_view: str | None = None,
    place: StockPlace | None = None,
    filters: StockFilters = NO_FILTERS,
) -> StockReport:
    """État du stock **à l'instant** : l'historique ne garde pas le CMP après chaque
    mouvement, une date passée demanderait de rejouer tout le journal (ADR 0114).

    `place` (ADR 0149) : la boutique ou le dépôt seuls (quantité du lieu, valeur du lieu
    au coût moyen de l'article), ou « all » (colonnes En boutique, Au dépôt, Total).
    `filters` (ADR 0160) : les articles choisis, avec ou sans les valeurs.
    """
    place = check_stock_place(session, ctx, place)
    head = masthead(session, ctx)
    # Le worker passe la vue décidée à la demande : il ne consulte aucun droit (ADR 0114).
    shown = cost_view if cost_view is not None else stock_cost_view(ctx, filters)
    detailed = shown == costs.ARTICLE
    location = place if place in ("store", "reserve") else None
    wanted = _stock_query(session, ctx, filters, location)
    paths = categories_service.paths_by_id(session, ctx)
    lines: list[StockReportLine] = []
    page = 1
    while True:
        items, total = inventory_service.get_stock(
            session, ctx, page=page, page_size=_PAGE, **wanted
        )
        lines += [_report_line(item, place, detailed, paths) for item in items]
        if page * _PAGE >= total:
            break
        page += 1
    # « Sans catégorie » en dernier ; ailleurs, l'ordre des mots.
    lines.sort(
        key=lambda line: (
            line.category == NO_CATEGORY,
            line.category.casefold(),
            line.category,
            line.name.casefold(),
        )
    )
    counts: dict[str, int] = {}
    for line in lines:
        counts[line.category] = counts.get(line.category, 0) + 1
    totals = inventory_service.stock_totals(session, ctx, **wanted)
    exact = dict.fromkeys(counts, ZERO)
    for category_id, value in totals.by_category.items():
        name = NO_CATEGORY if category_id is None else paths.get(category_id, NO_CATEGORY)
        exact[name] = exact.get(name, ZERO) + value
    shares = dict(zip(exact, apportion(totals.value, list(exact.values())), strict=True))
    return StockReport(
        masthead=head,
        lines=lines,
        total_value=totals.value if shown != costs.NONE else None,
        detailed=detailed,
        place=place,
        groups=[
            StockGroup(name, count, shares[name] if detailed else None)
            for name, count in counts.items()
        ],
        choices=_choices(filters, paths),
        incomplete_count=totals.incomplete_count if shown != costs.NONE else 0,
    )


# --------------------------------------------------------------- transferts (ADR 0149)


@dataclass(frozen=True, slots=True)
class TransferReportLine:
    #: À l'heure de la boutique.
    done_at: datetime
    #: « Du dépôt vers la boutique » ou l'inverse, en mots affichés (amendement 1).
    direction: str
    product: str
    qty: Decimal
    unit: str
    by: str
    note: str


@dataclass
class TransfersReport:
    masthead: Masthead
    lines: list[TransferReportLine]
    #: Nombre de transferts (une ligne par article transféré).
    transfer_count: int


#: Lire l'historique des transferts, puis exporter (comme l'état du stock, ADR 0114).
TRANSFERS_RIGHTS: tuple[str, str] = ("inventory:read", "analytics:export")


def _direction(source: str, target: str) -> str:
    if source == "reserve" and target == "store":
        return "Du dépôt vers la boutique"
    if source == "store" and target == "reserve":
        return "De la boutique vers le dépôt"
    return "Entre deux lieux"


def transfers_report(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> TransfersReport:
    """Les transferts de la période, une ligne par article : quand, sens, quoi, qui.

    Des quantités seulement, aucun coût (un transfert ne change ni le coût moyen ni la
    valeur, ADR 0148). Jours dans le fuseau de la boutique ; 366 jours au plus.
    """
    head = masthead(session, ctx, period_from=period_from, period_to=period_to)
    since, until = _bounds(period_from, period_to, head.timezone)
    transfers = inventory_service.transfers_between(session, ctx, since=since, until=until)
    places = {
        location_id: location.kind
        for location_id, location in inventory_service.locations_by_id(session, ctx).items()
    }
    zone = ZoneInfo(head.timezone)
    lines = [
        TransferReportLine(
            done_at=transfer.created_at.astimezone(zone),
            direction=_direction(
                places.get(transfer.from_location_id, ""), places.get(transfer.to_location_id, "")
            ),
            product=line.product_name or "Article supprimé",
            qty=line.qty,
            unit=line.unit or "",
            by=transfer.created_by_name or "",
            note=transfer.note or "",
        )
        for transfer in transfers
        for line in transfer.lines
    ]
    return TransfersReport(masthead=head, lines=lines, transfer_count=len(transfers))


# ------------------------------------------------------------------------- dépenses


@dataclass(frozen=True, slots=True)
class ExpenseLine:
    expense_no: str
    spent_at: date
    category: str
    label: str
    amount: Decimal
    #: Note de la dépense (ADR 0151), imprimée après le libellé.
    note: str | None = None


@dataclass
class ExpensesReport:
    masthead: Masthead
    by_category: list[tuple[str, Decimal]]
    lines: list[ExpenseLine]
    total: Decimal


def expenses_report(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> ExpensesReport:
    """Dépenses vivantes de la période, par type puis en détail (règle de l'écran 20)."""
    _check_period(period_from, period_to)
    head = masthead(session, ctx, period_from=period_from, period_to=period_to)
    by_category = expenses_service.totals_by_category(
        session, ctx, period_from=period_from, period_to=period_to
    )
    lines: list[ExpenseLine] = []
    page = 1
    while True:
        rows, total = expenses_service.list_expenses(
            session, ctx, page=page, page_size=_PAGE, period_from=period_from, period_to=period_to
        )
        lines += [
            ExpenseLine(
                expense_no=expense.expense_no,
                spent_at=expense.spent_at,
                category=category_name,
                label=expense.label,
                amount=expense.amount,
                note=expense.note,
            )
            for expense, category_name, _ in rows
        ]
        if page * _PAGE >= total:
            break
        page += 1
    lines.sort(key=lambda line: (line.category.casefold(), line.spent_at, line.expense_no))
    return ExpensesReport(
        masthead=head,
        by_category=[(name, amount) for _, name, amount in by_category],
        lines=lines,
        total=sum((amount for _, _, amount in by_category), ZERO),
    )


# ---------------------------------------------------------------------------- dettes


def aging_bucket(opened_on: date, today: date) -> int:
    """Rang de la tranche d'ancienneté : 0 à 30 jours ⇒ 0, … plus de 90 jours ⇒ 3."""
    days = (today - opened_on).days
    for index, (_, limit) in enumerate(AGING_BUCKETS):
        if limit is None or days <= limit:
            return index
    return len(AGING_BUCKETS) - 1


@dataclass
class PartyDebt:
    name: str
    since: date
    due_date: date | None
    #: Reste dû par tranche d'ancienneté, dans l'ordre de `AGING_BUCKETS`.
    buckets: list[Decimal]

    @property
    def total(self) -> Decimal:
        return sum(self.buckets, ZERO)


@dataclass
class DebtSection:
    title: str
    parties: list[PartyDebt]

    @property
    def buckets(self) -> list[Decimal]:
        return [sum((p.buckets[i] for p in self.parties), ZERO) for i in range(len(AGING_BUCKETS))]

    @property
    def total(self) -> Decimal:
        return sum(self.buckets, ZERO)


@dataclass
class DebtsReport:
    masthead: Masthead
    today: date
    sections: list[DebtSection]


def debts_report(session: Session, ctx: TenantContext) -> DebtsReport:
    """Qui doit quoi, depuis quand : dettes ouvertes à ce jour, par ancienneté.

    L'ancienneté se compte depuis la naissance de chaque dette, dans le fuseau de
    l'entreprise. Les totaux sont ceux des cartes « On vous doit » et « Vous devez » de
    l'écran 17 (`debt_summaries`, mêmes statuts ouverts).
    """
    head = masthead(session, ctx)
    zone = ZoneInfo(head.timezone)
    today = clock.today_in(head.timezone)
    debts = finance_service.open_debts(session, ctx)
    sections: list[DebtSection] = []
    for party_type, title in (
        ("customer", "Clients qui vous doivent"),
        ("supplier", "Ce que vous devez aux fournisseurs"),
    ):
        mine = [debt for debt in debts if debt.party_type == party_type]
        ids = list({debt.party_id for debt in mine})
        names = (
            customers_service.names_by_ids(session, ctx, ids)
            if party_type == "customer"
            else suppliers_service.names_by_ids(session, ctx, ids)
        )
        parties: dict[UUID, PartyDebt] = {}
        for debt in mine:
            opened = debt.opened_at.astimezone(zone).date()
            party = parties.setdefault(
                debt.party_id,
                PartyDebt(
                    name=names.get(debt.party_id, ""),
                    since=opened,
                    due_date=debt.due_date,
                    buckets=[ZERO] * len(AGING_BUCKETS),
                ),
            )
            party.since = min(party.since, opened)
            if debt.due_date is not None:
                party.due_date = min(party.due_date or debt.due_date, debt.due_date)
            party.buckets[aging_bucket(opened, today)] += debt.balance
        ordered = sorted(parties.values(), key=lambda p: (-p.total, p.name.casefold()))
        sections.append(DebtSection(title=title, parties=ordered))
    return DebtsReport(masthead=head, today=today, sections=sections)


# ------------------------------------------------------------------- façade des PDF

#: Droit de lecture de l'écran, puis droit d'export existant (ADR 0114, réponses du
#: propriétaire le 2026-11-04).
PDF_RIGHTS: dict[ReportKind, tuple[str, str]] = {
    "sales": ("sales:read", "sales:export"),
    "cash": ("analytics:read", "analytics:export"),
    "stock": ("inventory:read", "analytics:export"),
    "expenses": ("expenses:read", "analytics:export"),
    "debts": ("debts:read", "analytics:export"),
    "purchases": ("debts:read", "analytics:export"),
}


def report_kind(value: str) -> ReportKind:
    """Le type d'un rapport, vérifié (une chaîne venue de la file d'exports)."""
    if value not in PDF_RIGHTS:
        raise ValueError(f"rapport inconnu : {value}")
    return value


def can_export(ctx: TenantContext, kind: ReportKind) -> bool:
    return all(ctx.has_permission(code) for code in PDF_RIGHTS[kind])


@dataclass(frozen=True, slots=True)
class PdfReport:
    filename: str
    content: bytes


class PeriodRequiredError(ValidationFailedError):
    code = "period_required"
    default_message = "Choisissez la période du document."


class ReportTooLargeError(BusinessRuleError):
    """Trop de lignes pour un document fait tout de suite : l'écran propose la file."""

    code = "report_too_large"
    default_message = (
        "Ce document est trop long pour être fait tout de suite : préparez-le, il arrivera "
        "dans Réglages → Fichiers."
    )


def immediate_rows(
    session: Session,
    ctx: TenantContext,
    kind: ReportKind,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
    place: StockPlace | None = None,
    filters: StockFilters = NO_FILTERS,
) -> int:
    """Lignes que mettrait en page un document immédiat, comptées sans tout lire."""
    if kind == "stock":
        location = place if place in ("store", "reserve") else None
        wanted = _stock_query(session, ctx, filters, location)
        return inventory_service.get_stock(session, ctx, page=1, page_size=1, **wanted)[1]
    if kind == "expenses" and period_from is not None and period_to is not None:
        return expenses_service.list_expenses(
            session, ctx, page=1, page_size=1, period_from=period_from, period_to=period_to
        )[1]
    # Une ligne par client ou fournisseur, quel que soit le nombre de ses dettes.
    return len(
        {(debt.party_type, debt.party_id) for debt in finance_service.open_debts(session, ctx)}
    )


def _too_large(kind: ReportKind, rows: int) -> ReportTooLargeError:
    return ReportTooLargeError(details={"kind": kind, "rows": rows, "limit": MAX_IMMEDIATE_LINES})


def _period_of(period_from: date | None, period_to: date | None) -> tuple[date, date]:
    if period_from is None or period_to is None:
        raise PeriodRequiredError()
    check_period(period_from, period_to)
    return period_from, period_to


def pdf_report(
    session: Session,
    ctx: TenantContext,
    kind: ReportKind,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
    immediate: bool = False,
    cost_view: str | None = None,
    place: StockPlace | None = None,
    filters: StockFilters = NO_FILTERS,
    purchase_filters: PurchaseFilters | None = None,
) -> PdfReport:
    """Le PDF d'un rapport : les chiffres de l'écran, mis en page (`documents.py`).

    `immediate` : fait dans la requête (stock, dépenses, dettes) ; au-delà de
    `MAX_IMMEDIATE_LINES` lignes, 409 `report_too_large` et l'écran passe par la file.
    """
    from app.modules.analytics import documents, purchases

    if kind == "purchases":
        first, last = _period_of(period_from, period_to)
        if immediate:
            rows = purchases.count(session, ctx, period_from=first, period_to=last)
            if rows > MAX_DOCUMENT_LINES:
                raise _too_large(kind, rows)
        bought = purchases.purchases_report(
            session,
            ctx,
            period_from=first,
            period_to=last,
            filters=purchase_filters or purchases.NO_PURCHASE_FILTERS,
            view=cost_view,
        )
        if immediate and bought.rows > MAX_IMMEDIATE_LINES:
            raise _too_large(kind, bought.rows)
        return PdfReport(
            documents.filename(kind, bought.masthead), documents.render_purchases(bought)
        )
    if kind == "stock":
        place = check_stock_place(session, ctx, place)
        if cost_view is None:
            # Le refus d'abord : ni compte ni « trop long » pour qui demande un coût réservé.
            cost_view = stock_cost_view(ctx, filters)
    if immediate:
        if kind == "expenses":
            period_from, period_to = _period_of(period_from, period_to)
        rows = immediate_rows(
            session,
            ctx,
            kind,
            period_from=period_from,
            period_to=period_to,
            place=place,
            filters=filters,
        )
        if rows > MAX_IMMEDIATE_LINES:
            raise _too_large(kind, rows)

    if kind == "stock":
        stock = stock_report(session, ctx, cost_view=cost_view, place=place, filters=filters)
        return PdfReport(
            documents.filename(kind, stock.masthead, place=stock.place),
            documents.render_stock(stock),
        )
    if kind == "debts":
        debts = debts_report(session, ctx)
        return PdfReport(documents.filename(kind, debts.masthead), documents.render_debts(debts))
    first, last = _period_of(period_from, period_to)
    if kind == "sales":
        sales = sales_report(session, ctx, period_from=first, period_to=last)
        return PdfReport(documents.filename(kind, sales.masthead), documents.render_sales(sales))
    if kind == "cash":
        cash = cash_report(session, ctx, period_from=first, period_to=last)
        return PdfReport(documents.filename(kind, cash.masthead), documents.render_cash(cash))
    spent = expenses_report(session, ctx, period_from=first, period_to=last)
    return PdfReport(documents.filename(kind, spent.masthead), documents.render_expenses(spent))
