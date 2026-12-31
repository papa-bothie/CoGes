"""Les chiffres de l'export des achats (prompt 54, bloc A ; ADR 0161).

Lus par les façades du Stock (les entrées d'achat), de Finance (ce que doit chaque
livraison) et des Fournisseurs. Une livraison est une dette et ses entrées de stock ; ce qui
est entré sans dette (hors livraison, ou livraison sans aucun prix connu) est à part : CoGes
n'en connaît ni payé ni reste. Aucune requête ici, aucune mise en page.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core import costs, money
from app.core.errors import NotFoundError
from app.core.tenancy import TenantContext
from app.modules.analytics.reports import (
    MAX_DOCUMENT_LINES,
    ZERO,
    Masthead,
    check_stock_place,
    masthead,
)
from app.modules.analytics.service import DocumentTooLongError, _bounds
from app.modules.finance import service as finance_service
from app.modules.inventory import service as inventory_service
from app.modules.products import service as products_service
from app.modules.suppliers import service as suppliers_service

#: Fournisseurs choisis au plus pour un document.
MAX_SUPPLIERS = 100

type PurchasePlace = Literal["store", "reserve"]
type PurchaseStatus = Literal["paid", "partial", "due"]

#: Le choix de l'écran, en statut de dette.
_DEBT_STATUS: dict[str, str] = {"paid": "paid", "partial": "partially_paid", "due": "open"}
STATUS_LABELS: dict[str, str] = {
    "open": "À payer",
    "partially_paid": "Payée en partie",
    "paid": "Payée",
    "written_off": "Abandonnée",
}
_CHOSEN_STATUS: dict[str, str] = {
    "paid": "Seulement les livraisons payées",
    "partial": "Seulement les livraisons payées en partie",
    "due": "Seulement les livraisons à payer",
}
_CHOSEN_PLACE: dict[str, str] = {"store": "Reçu en boutique", "reserve": "Reçu au dépôt"}


@dataclass(frozen=True, slots=True)
class PurchaseFilters:
    """Ce que l'on choisit d'exporter ; vide : tous les achats de la période."""

    supplier_ids: tuple[UUID, ...] = ()
    location: PurchasePlace | None = None
    status: PurchaseStatus | None = None

    def params(self) -> dict[str, object]:
        """Pour la file d'exports et l'audit : seulement ce qui est choisi."""
        chosen: dict[str, object] = {}
        if self.supplier_ids:
            chosen["supplier_ids"] = [str(key) for key in self.supplier_ids]
        if self.location is not None:
            chosen["location"] = self.location
        if self.status is not None:
            chosen["status"] = self.status
        return chosen

    @classmethod
    def from_params(cls, params: dict[str, Any]) -> PurchaseFilters:
        return cls(
            supplier_ids=tuple(UUID(key) for key in params.get("supplier_ids") or ()),
            location=params.get("location"),
            status=params.get("status"),
        )


NO_PURCHASE_FILTERS = PurchaseFilters()


@dataclass(frozen=True, slots=True)
class PurchaseLine:
    product: str
    qty: Decimal
    unit: str
    #: `None` : prix à renseigner, ou réservé à qui voit les prix d'achat (`detailed`).
    unit_cost: Decimal | None
    total: Decimal | None


@dataclass
class Delivery:
    delivery_no: str | None
    #: À l'heure de la boutique.
    received_at: datetime
    supplier: str
    #: « En boutique » ou « Au dépôt » ; vide sans dépôt.
    place: str
    status: str
    total: Decimal
    paid: Decimal
    remaining: Decimal
    #: Reste auquel on a renoncé : ni payé, ni à payer.
    abandoned: Decimal
    #: Articles encore au journal ; vide quand toutes les entrées ont été annulées.
    lines: list[PurchaseLine]
    #: Valeur dont le prix a été donné après la livraison, hors de la dette (ADR 0138).
    late_value: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class LooseEntry:
    """Une entrée d'achat sans dette : ni total de livraison, ni payé, ni reste."""

    received_at: datetime
    supplier: str
    place: str
    line: PurchaseLine


@dataclass
class SupplierTotals:
    name: str
    count: int = 0
    total: Decimal = ZERO
    paid: Decimal = ZERO
    remaining: Decimal = ZERO
    abandoned: Decimal = ZERO

    def add(self, delivery: Delivery) -> None:
        self.count += 1
        self.total += delivery.total
        self.paid += delivery.paid
        self.remaining += delivery.remaining
        self.abandoned += delivery.abandoned


@dataclass
class PurchasesReport:
    masthead: Masthead
    #: Avec les prix d'achat et les totaux de ligne (`costs:read`, ADR 0137).
    detailed: bool
    #: La boutique a un dépôt : le lieu de réception se montre.
    with_places: bool
    choices: list[str]
    #: Livraisons rangées par fournisseur, puis de la plus ancienne à la plus récente.
    suppliers: list[tuple[SupplierTotals, list[Delivery]]] = field(default_factory=list)
    grand_total: SupplierTotals = field(default_factory=lambda: SupplierTotals("Total général"))
    loose: list[LooseEntry] = field(default_factory=list)
    #: Articles dont le prix d'achat reste à renseigner.
    unpriced_count: int = 0
    #: Un choix de statut écarte les entrées sans dette, qui n'en ont pas.
    loose_left_out: bool = False

    @property
    def rows(self) -> int:
        """Lignes mises en page, une livraison comptant pour la sienne."""
        deliveries = [delivery for _, group in self.suppliers for delivery in group]
        return len(self.loose) + sum(1 + len(delivery.lines) for delivery in deliveries)

    @property
    def loose_total(self) -> Decimal:
        return sum((entry.line.total or ZERO for entry in self.loose), ZERO)


def cost_view(ctx: TenantContext) -> str:
    """Le détail des prix à qui voit les prix d'achat, sinon aucun (ADR 0137, 0161)."""
    return costs.ARTICLE if costs.can_see_costs(ctx) else costs.NONE


def check_filters(
    session: Session, ctx: TenantContext, filters: PurchaseFilters
) -> dict[UUID, str]:
    """Le nom des fournisseurs choisis ; un inconnu, ou celui d'une autre boutique : 404.
    Le dépôt demandé sans dépôt : 409."""
    check_stock_place(session, ctx, filters.location)
    names = suppliers_service.names_by_ids(session, ctx, list(filters.supplier_ids))
    if any(key not in names for key in filters.supplier_ids):
        raise NotFoundError("Fournisseur introuvable.")
    return names


def count(session: Session, ctx: TenantContext, *, period_from: date, period_to: date) -> int:
    """Entrées d'achat de la période, avant tout filtre et sans rien lire de plus."""
    since, until = _bounds(period_from, period_to, masthead(session, ctx).timezone)
    return inventory_service.count_purchase_entries(session, ctx, since=since, until=until)


def purchases_report(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: date,
    period_to: date,
    filters: PurchaseFilters = NO_PURCHASE_FILTERS,
    view: str | None = None,
) -> PurchasesReport:
    """Achats reçus dans la période (jours de la boutique), payé et reste à l'instant.

    Le total d'une livraison est celui de sa dette : total = payé + reste (+ abandonné). Un
    prix donné après coup n'y entre pas ; `late_value` le dit au gérant.
    `view` : la vue des prix décidée à la demande, pour le worker qui n'a pas de droits.
    """
    chosen_names = check_filters(session, ctx, filters)
    head = masthead(session, ctx, period_from=period_from, period_to=period_to)
    since, until = _bounds(period_from, period_to, head.timezone)
    total = inventory_service.count_purchase_entries(session, ctx, since=since, until=until)
    if total > MAX_DOCUMENT_LINES:
        raise DocumentTooLongError("entrées d'achat", MAX_DOCUMENT_LINES)

    zone = ZoneInfo(head.timezone)
    detailed = (view if view is not None else cost_view(ctx)) == costs.ARTICLE
    places = inventory_service.locations_by_id(session, ctx)
    with_places = inventory_service.has_reserve(session, ctx)

    def kind(entry: inventory_service.PurchaseEntry) -> str:
        place = places.get(entry.location_id) if entry.location_id else None
        return "store" if place is None else place.kind

    def place_of(entry: inventory_service.PurchaseEntry) -> str:
        if not with_places:
            return ""
        return "Au dépôt" if kind(entry) == "reserve" else "En boutique"

    entries = [
        entry
        for entry in inventory_service.purchase_entries(session, ctx, since=since, until=until)
        if (not filters.supplier_ids or entry.supplier_id in filters.supplier_ids)
        and (filters.location is None or kind(entry) == filters.location)
    ]
    names = suppliers_service.names_by_ids(
        session, ctx, list({entry.supplier_id for entry in entries if entry.supplier_id})
    )
    products = products_service.get_summaries(
        session, ctx, list({entry.product_id for entry in entries})
    )
    debts = finance_service.debts_by_ids(
        session, ctx, list({entry.debt_id for entry in entries if entry.debt_id})
    )

    def line_of(entry: inventory_service.PurchaseEntry) -> PurchaseLine:
        product = products.get(entry.product_id)
        shown = entry.unit_cost if detailed else None
        return PurchaseLine(
            product=product.name if product else "Article supprimé",
            qty=entry.qty,
            unit=product.unit if product else "",
            unit_cost=shown,
            total=None if shown is None else money.amount(entry.qty * shown),
        )

    report = PurchasesReport(
        masthead=head,
        detailed=detailed,
        with_places=with_places,
        choices=_choices(filters, chosen_names),
    )
    by_debt: dict[UUID, list[inventory_service.PurchaseEntry]] = {}
    for entry in entries:
        if entry.debt_id is not None and entry.debt_id in debts:
            by_debt.setdefault(entry.debt_id, []).append(entry)
        elif entry.cancelled:
            continue
        elif filters.status is not None:
            report.loose_left_out = True
        else:
            report.unpriced_count += entry.unit_cost is None
            report.loose.append(
                LooseEntry(
                    received_at=entry.occurred_at.astimezone(zone),
                    supplier=names.get(entry.supplier_id, "") if entry.supplier_id else "",
                    place=place_of(entry),
                    line=line_of(entry),
                )
            )

    groups: dict[UUID | None, tuple[SupplierTotals, list[Delivery]]] = {}
    for debt_id, received in by_debt.items():
        debt = debts[debt_id]
        if filters.status is not None and debt.status != _DEBT_STATUS[filters.status]:
            continue
        kept = [entry for entry in received if not entry.cancelled]
        report.unpriced_count += sum(entry.unit_cost is None for entry in kept)
        given_up = debt.status == "written_off"
        supplier = names.get(debt.supplier_id, "") if debt.supplier_id else ""
        delivery = Delivery(
            delivery_no=debt.delivery_no,
            received_at=received[0].occurred_at.astimezone(zone),
            supplier=supplier,
            place=place_of(received[0]),
            status=debt.status,
            total=debt.principal,
            paid=debt.amount_paid,
            remaining=ZERO if given_up else debt.balance,
            abandoned=debt.balance if given_up else ZERO,
            lines=sorted((line_of(entry) for entry in kept), key=lambda x: x.product.casefold()),
            late_value=_late_value(received, debt.principal) if detailed else ZERO,
        )
        totals, deliveries = groups.setdefault(debt.supplier_id, (SupplierTotals(supplier), []))
        totals.add(delivery)
        report.grand_total.add(delivery)
        deliveries.append(delivery)
    report.suppliers = sorted(groups.values(), key=lambda group: group[0].name.casefold())
    return report


def _late_value(received: Sequence[inventory_service.PurchaseEntry], principal: Decimal) -> Decimal:
    """Ce que valent en plus de la dette les articles dont le prix est venu après : la dette
    porte tous les prix connus à la réception, lignes annulées depuis comprises."""
    known = money.amount(
        sum((e.qty * e.unit_cost for e in received if e.unit_cost is not None), ZERO)
    )
    return max(known - principal, ZERO)


def _choices(filters: PurchaseFilters, names: dict[UUID, str]) -> list[str]:
    said: list[str] = []
    if filters.supplier_ids:
        chosen = sorted((names[key] for key in set(filters.supplier_ids)), key=str.casefold)
        said.append(f"{'Fournisseurs' if len(chosen) > 1 else 'Fournisseur'} : {', '.join(chosen)}")
    if filters.location is not None:
        said.append(_CHOSEN_PLACE[filters.location])
    if filters.status is not None:
        said.append(_CHOSEN_STATUS[filters.status])
    return said


def notes(report: PurchasesReport) -> list[str]:
    """Ce qu'il faut savoir pour lire les montants ; les mêmes phrases en PDF et en Excel."""
    said = [
        "Payé et reste : à la date et à l'heure d'édition, et non à la fin de la période.",
    ]
    if report.grand_total.abandoned:
        said.append("Abandonné : reste d'une livraison auquel on a renoncé, ni payé ni à payer.")
    if report.unpriced_count:
        many = report.unpriced_count > 1
        said.append(
            f"{report.unpriced_count} article{'s' if many else ''} sans prix d'achat : à "
            f"renseigner, compté{'s' if many else ''} dans aucun total."
        )
    if report.loose:
        said.append(
            "Entrées sans livraison à payer : stock acheté entré hors livraison, ou livraison "
            "reçue sans aucun prix. CoGes n'en connaît ni payé ni reste."
        )
    if report.loose_left_out:
        said.append(
            "Les entrées sans livraison à payer n'ont pas de statut : elles ne sont pas ici."
        )
    return said
