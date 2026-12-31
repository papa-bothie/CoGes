"""Façade de services du module Inventory.

Le stock n'a qu'une **table** d'entrée, `inventory_movements`, et quatre portes vers
elle : `record_movement` pour une saisie humaine, `record_sale_out`,
`reverse_sale_out` et `record_customer_return_in` pour les flux de vente. Les trois
dernières existent parce que `sale_out` et `customer_return_in` ne sont pas des types
saisissables — personne ne « saisit » une sortie de vente, elle est la conséquence
d'une confirmation. Sales dit ce qui est vendu ou rendu ; c'est Inventory qui compose
le mouvement, ici et nulle part ailleurs.

Ce que ce module ne fait pas, et ne fera jamais :

* écrire `product_stock` — c'est le trigger `t20_inv_apply` qui la maintient (§ 5.6) ;
* recalculer un CMP en Python — la seule formule est `cmp_next_avg`, en base (§ 5.7) ;
* modifier ou supprimer un mouvement — le journal est append-only, on l'annule.

Son vrai travail est ailleurs : traduire les refus de PostgreSQL en erreurs métier
nommées, écrire l'audit critique des ajustements manuels, et poser l'événement
`stock.updated` dans la transaction.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, NamedTuple
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import clock, costs, money, plan_features, units
from app.core.audit import AuditAction, audit_critical
from app.core.codes import scanned_code_candidates
from app.core.display import qty_with_unit
from app.core.errors import (
    BusinessRuleError,
    NotFoundError,
    PermissionDeniedError,
    PlanFeatureRequiredError,
    ValidationFailedError,
    constraint_name,
    sqlstate,
)
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.repository import MAX_PAGE_SIZE
from app.core.search import fold_text
from app.core.tenancy import TenantContext
from app.core.units import is_whole
from app.modules.categories import service as categories_service
from app.modules.finance import service as finance_service
from app.modules.finance.schemas import AllocationInput, DebtCreate, PaymentCreate
from app.modules.inventory.events import (
    AGGREGATE_TYPE,
    cost_revalued_payload,
    cost_valued_payload,
    stock_updated_payload,
)
from app.modules.inventory.models import (
    InventoryMovement,
    ProductStock,
    StockLocation,
    StockTransfer,
    StockTransferLine,
)
from app.modules.inventory.repository import (
    CostValuationRepository,
    InventoryMovementRepository,
    LocationStockRepository,
    ProductStockRepository,
    StockHistoryRepository,
    StockLocationRepository,
    StockTransferLineRepository,
    StockTransferRepository,
)
from app.modules.inventory.schemas import (
    CORRECTION_TYPES,
    MANUAL_MOVEMENT_TYPES,
    CorrectionShortcuts,
    CostPendingPage,
    CostPendingRow,
    DeliveryCreate,
    DeliveryLineRead,
    DeliveryRead,
    LocationPage,
    LocationQty,
    LocationRead,
    LookalikeList,
    LookalikeProduct,
    MovementCreate,
    MovementRead,
    NewProductCreate,
    NewProductRead,
    ProductPriceUpdate,
    PurchaseCostCreate,
    PurchaseCostRead,
    ScannedProduct,
    StockLine,
    StockRebuildLine,
    StockSummary,
    TransferCreate,
    TransferLineRead,
    TransferPage,
    TransferRead,
)
from app.modules.products import service as products_service
from app.modules.products.schemas import (
    ProductPriceCreate,
    ProductPriceRead,
    ProductRead,
    ProductSummary,
)
from app.modules.users import service as users_service

# --------------------------------------------------------------- erreurs métier
# Une classe par règle, avec son code stable en anglais et son message en français.


class InsufficientStockError(BusinessRuleError):
    code = "insufficient_stock"
    default_message = "Stock insuffisant : cette sortie rendrait la quantité négative."


def _not_enough(
    product_id: UUID,
    unit: str,
    requested: Decimal,
    available: Decimal,
    *,
    in_reserve: Decimal | None = None,
) -> InsufficientStockError:
    """« Il n'en reste que 3 sacs. » : le même refus au panier et à la confirmation.

    Avec une Réserve (ADR 0148), `available` est ce que contient le Magasin, d'où l'on
    vend, et `details.in_reserve` dit ce que la Réserve garde : l'écran propose le
    transfert. Sans Réserve, rien ne change.
    """
    if in_reserve is None:
        message = (
            "Cet article est épuisé : il n'en reste plus."
            if available <= 0
            else f"Il n'en reste que {qty_with_unit(available, unit)}."
        )
    else:
        message = (
            "Il n'en reste plus en boutique."
            if available <= 0
            else f"Il n'en reste que {qty_with_unit(available, unit)} en boutique."
        )
        if in_reserve > 0:
            message += f" {qty_with_unit(in_reserve, unit)} au dépôt."
    details = {
        "product_id": str(product_id),
        "requested": str(requested),
        "available": str(available),
    }
    if in_reserve is not None:
        details["in_reserve"] = str(in_reserve)
    return InsufficientStockError(message, details=details)


class InsufficientStockAtLocationError(BusinessRuleError):
    """Le lieu de départ n'a pas assez (`CG070`, ADR 0148). Rien n'est écrit."""

    code = "insufficient_stock_at_location"
    default_message = "Ce lieu n'a pas assez de stock pour ce mouvement."


class LocationUnavailableError(BusinessRuleError):
    """Lieu fermé, ou mouvement qui ne peut pas y aller (`CG071`, ADR 0148)."""

    code = "location_unavailable"
    default_message = "Ce lieu de stock n'est pas ouvert."


class InvalidTransferError(BusinessRuleError):
    """Transfert incomplet ou différent de sa ligne (`CG072`), ou qu'on voudrait annuler."""

    code = "invalid_transfer"
    default_message = "Un transfert ne s'annule pas : faites le transfert inverse."


class LocationNotFoundError(NotFoundError):
    code = "location_not_found"
    default_message = "Lieu de stock introuvable."


class ProductNotStockTrackedError(BusinessRuleError):
    code = "product_not_stock_tracked"
    default_message = "Ce produit n'est pas suivi en stock : aucun mouvement n'est possible."


class MovementBackdatedTooFarError(BusinessRuleError):
    code = "movement_backdated_too_far"
    default_message = (
        "Date trop ancienne : un mouvement ne peut pas précéder de plus de 48 heures "
        "le dernier mouvement du produit."
    )


class MovementInFutureError(BusinessRuleError):
    code = "movement_in_future"
    default_message = "Date invalide : un mouvement de stock ne peut pas être daté dans le futur."


class AlreadyReversedError(BusinessRuleError):
    code = "already_reversed"
    default_message = "Ce mouvement a déjà été annulé."


class NotReversibleError(BusinessRuleError):
    code = "movement_not_reversible"
    default_message = "Une annulation ne s'annule pas : corriger par un ajustement."


class FlowMovementNotReversibleError(BusinessRuleError):
    """Un mouvement né d'une vente ou d'un retour ne se corrige pas depuis le stock."""

    code = "movement_not_reversible"
    default_message = (
        "Ce mouvement vient d'une vente ou d'un retour client : "
        "corrigez-le en annulant la vente ou en enregistrant un retour."
    )


class CountMovementNotReversibleError(BusinessRuleError):
    """`CG077` (révision 0065) : un inventaire validé ne se défait pas ligne à ligne."""

    code = "stock_count_closed"
    default_message = (
        "Cette correction vient d'un inventaire validé : elle ne s'annule pas. "
        "Faites plutôt une correction de stock."
    )


class EntryReversalSupersededError(BusinessRuleError):
    """L'entrée à annuler a été suivie d'autres mouvements (ADR 0087, `CG022`).

    Les sorties qui l'ont suivie ont été coûtées avec elle : la retirer après coup
    fausserait le CMP. La correction se fait par un ajustement daté.
    """

    code = "entry_reversal_superseded"
    default_message = (
        "D'autres mouvements ont suivi cette entrée : elle ne peut plus être annulée. "
        "Faites plutôt une correction de stock."
    )


class DuplicateMovementError(BusinessRuleError):
    code = "duplicate_movement"
    default_message = "Ce mouvement a déjà été enregistré avec la même clé d'idempotence."


class InitialStockAlreadySetError(BusinessRuleError):
    code = "initial_stock_already_set"
    default_message = "Le stock initial de ce produit a déjà été saisi."


class CostAlreadyKnownError(BusinessRuleError):
    """Plus rien à valoriser : le prix a déjà été renseigné, par vous ou par quelqu'un
    d'autre au même moment (ADR 0138). `details.cost_price` dit lequel."""

    code = "cost_already_known"
    default_message = "Le prix d'achat de cet article est déjà renseigné."


class CostRevaluationRefusedError(BusinessRuleError):
    """`CG076` (révision 0064, ADR 0156) : plus de stock, ou prix d'achat inconnu."""

    code = "cost_revaluation_refused"
    default_message = "Le stock de cet article ne peut pas être recompté à ce prix."


#: SQLSTATE applicatifs levés par les triggers des révisions 0004 (ADR 0018) et 0024.
_TRIGGER_ERRORS: dict[str, type[BusinessRuleError]] = {
    "CG010": MovementBackdatedTooFarError,
    "CG011": MovementInFutureError,
    "CG020": InsufficientStockError,
    "CG021": ProductNotStockTrackedError,
    "CG022": EntryReversalSupersededError,
    "CG070": InsufficientStockAtLocationError,
    "CG071": LocationUnavailableError,
    "CG072": InvalidTransferError,
    "CG076": CostRevaluationRefusedError,
}
_UNIQUE_VIOLATION = "23505"

#: `ref_type` des mouvements nés d'une ligne de vente (§ 5.1 étape 4).
SALE_ITEM_REF = "sale_item"

#: `ref_type` des mouvements nés d'une ligne de retour client (§ 5.3 étape 3).
SALE_RETURN_ITEM_REF = "sale_return_item"

#: `ref_type` des deux moitiés d'un transfert (ADR 0148).
TRANSFER_LINE_REF = "transfer_line"
#: `ref_type` de la correction née d'une ligne d'inventaire (ADR 0157).
COUNT_LINE_REF = "stock_count_line"
#: Natures de lieu.
STORE = "store"
RESERVE = "reserve"
#: Le droit d'offre des lieux de stock (ADR 0132, 0148).
LOCATIONS_FEATURE: plan_features.FeatureCode = "stock_locations"

_REBUILD_SQL = text("SELECT * FROM rebuild_product_stock(:company_id)")


def _translate(exc: DBAPIError, *, details: dict[str, Any]) -> BusinessRuleError | None:
    """Traduit un refus de PostgreSQL en erreur métier, ou rend None.

    Le SQLSTATE et le nom de contrainte sont stables ; le texte du message ne l'est
    pas (ADR 0014). Rien d'autre n'est inspecté.
    """
    state = sqlstate(exc)
    trigger_error = _TRIGGER_ERRORS.get(state or "")
    if trigger_error is not None:
        return trigger_error(details=details)

    if state == _UNIQUE_VIOLATION:
        name = constraint_name(exc)
        if name == "inv_reversal_uq":
            return AlreadyReversedError(details=details)
        if name == "inv_ref_idempotence":
            if details.get("ref_type") == "initial":
                return InitialStockAlreadySetError(details=details)
            return DuplicateMovementError(details=details)
    return None


# ------------------------------------------------------------------- lectures


def list_movements(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    product_id: UUID | None = None,
    movement_type: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> tuple[Sequence[InventoryMovement], int]:
    """Page du journal, du plus récent au plus ancien."""
    repository = InventoryMovementRepository(session, ctx)
    filters: dict[str, Any] = {
        "product_id": product_id,
        "movement_type": movement_type,
        "date_from": date_from,
        "date_to": date_to,
    }
    return (
        repository.page_filtered(page=page, page_size=page_size, **filters),
        repository.count_filtered(**filters),
    )


def net_sold(
    session: Session, ctx: TenantContext, product_id: UUID, *, since: datetime, until: datetime
) -> Decimal:
    """Quantité vendue nette d'un article sur une période (« Vendu ce mois »)."""
    return InventoryMovementRepository(session, ctx).net_sold(product_id, since=since, until=until)


def get_movement(session: Session, ctx: TenantContext, movement_id: UUID) -> InventoryMovement:
    """Mouvement du tenant courant. Celui d'une autre entreprise donne 404."""
    movement = InventoryMovementRepository(session, ctx).get(movement_id)
    if movement is None:
        raise NotFoundError("Mouvement de stock introuvable.")
    return movement


def _status(qty_on_hand: Decimal, reorder_point: Decimal | None) -> str:
    """Statut d'un article : rupture, seuil atteint, ou rien à signaler."""
    if qty_on_hand == 0:
        return "out"
    if reorder_point is not None and qty_on_hand <= reorder_point:
        return "low"
    return "ok"


#: Une livraison rattache ses entrées à la dette fournisseur qui la porte (révision 0017).
DELIVERY_REF_TYPE = "supplier_debt"

#: Fenêtre du niveau d'un article : son stock rapporté au plus haut des 90 derniers jours.
LEVEL_WINDOW_DAYS = 90
_STATUS_ORDER = {"out": 0, "low": 1, "ok": 2}


class _StockRow(NamedTuple):
    """Une ligne de la vue Stock : la projection, ou un article encore jamais entré."""

    product_id: UUID
    qty_on_hand: Decimal
    avg_cost: Decimal
    stock_value: Decimal
    last_movement_at: datetime | None
    cost_pending: bool = False


def _stock_rows(
    session: Session, ctx: TenantContext, product_ids: Sequence[UUID] | None
) -> tuple[list[_StockRow], dict[UUID, ProductSummary]]:
    """Lignes de stock et fiches. Sans lot d'articles, les articles actifs qui n'ont
    encore aucun mouvement (créés sans stock, ou non suivis) y figurent à zéro : l'écran
    Stock les montre aussi (ADR 0071)."""
    repository = ProductStockRepository(session, ctx)
    stored = list(repository.many(list(product_ids)).values()) if product_ids else repository.all()
    rows = [
        _StockRow(
            row.product_id,
            row.qty_on_hand,
            row.avg_cost,
            row.stock_value,
            row.last_movement_at,
            row.cost_pending,
        )
        for row in stored
    ]
    summaries = products_service.get_summaries(session, ctx, [row.product_id for row in rows])
    if not product_ids:
        active = products_service.active_summaries(session, ctx)
        known = {row.product_id for row in rows}
        for product_id, summary in active.items():
            if product_id not in known:
                rows.append(_StockRow(product_id, Decimal("0"), Decimal("0"), Decimal("0"), None))
                summaries[product_id] = summary
    return rows, summaries


def _row_status(row: _StockRow, summary: ProductSummary) -> str:
    """Un article non suivi n'est jamais « épuisé » : il n'a pas de stock à compter."""
    if not summary.is_stock_tracked:
        return "ok"
    return _status(row.qty_on_hand, summary.reorder_point)


def _level(qty: Decimal, highest: Decimal | None) -> Decimal:
    """Part du plus haut stock récent qui reste (0 à 1), au centième."""
    peak = qty if highest is None else max(highest, qty)
    if peak <= 0:
        return Decimal("0.00")
    return (qty / peak).quantize(Decimal("0.01"))


class _PlaceView(NamedTuple):
    """Ce qu'un article garde au Magasin et dans la Réserve, et ce qu'en dit l'écran."""

    store_qty: Decimal
    reserve_qty: Decimal
    #: Réserve garnie et Magasin au seuil magasin (à 0 sans seuil) : la règle de l'alerte
    #: `stock_to_move` (ADR 0148).
    to_move: bool


def _place_views(
    session: Session, ctx: TenantContext, product_ids: Sequence[UUID]
) -> tuple[dict[UUID, Decimal], dict[UUID, Decimal]] | None:
    """Magasin et Réserve de chaque article, ou `None` sans Réserve (même fermée)."""
    locations = StockLocationRepository(session, ctx)
    reserve = locations.of_kind(RESERVE, active_only=False)
    if reserve is None:
        return None
    store = store_location(session, ctx)
    stored = LocationStockRepository(session, ctx).by_product(product_ids)
    zero = Decimal("0")
    return (
        {pid: stored.get(pid, {}).get(store.id, zero) for pid in product_ids},
        {pid: stored.get(pid, {}).get(reserve.id, zero) for pid in product_ids},
    )


def _place_view(
    places: tuple[dict[UUID, Decimal], dict[UUID, Decimal]] | None,
    product_id: UUID,
    summary: ProductSummary,
) -> _PlaceView | None:
    if places is None or not summary.is_stock_tracked:
        return None
    store_qty = places[0].get(product_id, Decimal("0"))
    reserve_qty = places[1].get(product_id, Decimal("0"))
    point = summary.store_reorder_point
    threshold = point if point is not None else Decimal("0")
    return _PlaceView(store_qty, reserve_qty, reserve_qty > 0 and store_qty <= threshold)


def split_value(total: Decimal, reserve: Decimal) -> tuple[Decimal, Decimal]:
    """Une valeur totale partagée entre la boutique et le dépôt (ADR 0155).

    Le total ne bouge pas. Le dépôt est arrondi au franc, la boutique prend le reste :
    la somme est exacte au centime, et le reste encore une fois chaque chiffre arrondi au
    franc par l'écran ou un PDF (retirer un nombre entier ne change pas l'arrondi). Un
    lieu vide vaut 0 et l'autre garde le total tel quel ; aucune valeur n'est négative.
    """
    if reserve not in (0, total):
        reserve = min(money.amount(reserve.quantize(Decimal(1), rounding=ROUND_HALF_UP)), total)
    return total - reserve, reserve


def _reserve_value(row: _StockRow, view: _PlaceView | None) -> Decimal:
    """Ce que vaut la part du dépôt, au centime : sa quantité × le coût moyen de l'article.
    Tout l'article quand la boutique est vide."""
    if view is None:
        return Decimal("0")
    if view.store_qty == 0:
        return row.stock_value
    return min(money.amount(view.reserve_qty * row.avg_cost), row.stock_value)


def _place_status(view: _PlaceView, location: str, summary: ProductSummary) -> str:
    """État d'un article **dans un lieu** (ADR 0148, amendement du 17 décembre) : au
    Magasin, contre le seuil magasin, sinon celui de l'article ; dans la Réserve, vide ou
    pas, sans seuil."""
    if location == STORE:
        point = summary.store_reorder_point
        return _status(view.store_qty, point if point is not None else summary.reorder_point)
    return "out" if view.reserve_qty == 0 else "ok"


def _in_place(view: _PlaceView | None, location: str) -> bool:
    """La vue d'un lieu (ADR 0148, point 7 de l'amendement du 17 décembre) : la boutique
    est l'écran Stock, qui liste **tous** les articles (non suivis compris) ; le dépôt ne
    liste que ce qu'il contient."""
    if location == STORE:
        return True
    return view is not None and view.reserve_qty > 0


type _Places = tuple[dict[UUID, Decimal], dict[UUID, Decimal]] | None


def _select_stock(
    session: Session,
    ctx: TenantContext,
    *,
    product_ids: Sequence[UUID] | None = None,
    status: str | None = None,
    category_ids: Collection[UUID] | None = None,
    in_stock: bool = False,
    search: str | None = None,
    location: str | None = None,
) -> tuple[list[tuple[_StockRow, ProductSummary, str]], _Places]:
    """Les articles retenus par des filtres, avec leur état ; et les quantités par lieu.

    Une seule règle pour la liste (`get_stock`) et ses totaux (`stock_totals`). `in_stock`
    ne garde que ce qui a une quantité, dans le lieu s'il y en a un.
    """
    rows, summaries = _stock_rows(session, ctx, product_ids)
    matching = None if not search else products_service.ids_matching(session, ctx, search)
    # « Magasin » ou « Réserve » : la vue du lieu (ADR 0148, amendement du 17 décembre).
    # État, tri et puces se lisent alors sur la quantité du lieu.
    places = _place_views(session, ctx, [row.product_id for row in rows])
    selected: list[tuple[_StockRow, ProductSummary, str]] = []
    for row in rows:
        summary = summaries.get(row.product_id)
        if summary is None:
            # Produit supprimé logiquement : sa projection survit (le journal aussi),
            # mais la fiche n'est plus lisible. On ne devine rien, on n'affiche rien.
            continue
        view = _place_view(places, row.product_id, summary)
        if location is not None:
            if not _in_place(view, location):
                continue
            # Un article non suivi n'a pas de lieu : son état reste celui de la fiche.
            state = (
                _row_status(row, summary)
                if view is None
                else _place_status(view, location, summary)
            )
        else:
            state = _row_status(row, summary)
        if status == "watch":
            if state == "ok":
                continue
        elif status is not None and state != status:
            continue
        if category_ids is not None and summary.category_id not in category_ids:
            continue
        if in_stock and _qty_at(row, view, location) <= 0:
            continue
        if matching is not None and row.product_id not in matching:
            continue
        selected.append((row, summary, state))
    return selected, places


def _qty_at(row: _StockRow, view: _PlaceView | None, location: str | None) -> Decimal:
    """La quantité de la vue : celle du lieu, sinon tout l'article."""
    if location is None or view is None:
        return row.qty_on_hand
    return view.store_qty if location == STORE else view.reserve_qty


class StockTotals(NamedTuple):
    """Ce que valent des articles retenus par des filtres (ADR 0160)."""

    #: Même règle que l'écran (`stock_summary`), égale à lui sans filtre.
    value: Decimal
    #: Valeur au centime par catégorie (`None` : sans catégorie), avant tout arrondi de lieu.
    by_category: dict[UUID | None, Decimal]
    #: Articles en stock sans prix d'achat : jamais comptés à 0 F (ADR 0138).
    incomplete_count: int


def stock_totals(
    session: Session,
    ctx: TenantContext,
    *,
    status: str | None = None,
    category_ids: Collection[UUID] | None = None,
    in_stock: bool = False,
    location: str | None = None,
) -> StockTotals:
    """Les totaux des articles que `get_stock` liste avec les mêmes filtres."""
    selected, places = _select_stock(
        session,
        ctx,
        status=status,
        category_ids=category_ids,
        in_stock=in_stock,
        location=location,
    )
    total = reserve = Decimal("0")
    by_category: dict[UUID | None, Decimal] = {}
    incomplete = 0
    for row, summary, _ in selected:
        view = _place_view(places, row.product_id, summary)
        if row.cost_pending:
            incomplete += _qty_at(row, view, location) > 0
            continue
        at_reserve = _reserve_value(row, view)
        total += row.stock_value
        reserve += at_reserve
        here = (
            row.stock_value
            if location is None
            else row.stock_value - at_reserve
            if location == STORE
            else at_reserve
        )
        by_category[summary.category_id] = by_category.get(summary.category_id, 0) + here
    total = money.amount(total)
    store_value, reserve_value = split_value(total, reserve)
    value = total if location is None else store_value if location == STORE else reserve_value
    if status is None and category_ids is None and not in_stock:
        # Sans filtre, le chiffre de l'écran : son arrondi de lieu dépend de tout le stock,
        # pas seulement des articles que ce lieu contient.
        value = stock_summary(session, ctx, location=location).stock_value or Decimal("0")
    return StockTotals(value, by_category, incomplete)


def get_stock(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    product_ids: Sequence[UUID] | None = None,
    status: str | None = None,
    category_id: UUID | None = None,
    category_ids: Collection[UUID] | None = None,
    in_stock: bool = False,
    search: str | None = None,
    location: str | None = None,
    sort: str = "status",
) -> tuple[list[StockLine], int]:
    """Stock valorisé, joint aux fiches produit, filtré et trié (ADR 0012, ADR 0071).

    Inventory (bande C) lit Products (bande B) **par sa façade**, jamais par son modèle.
    Épuisés d'abord, puis bientôt épuisés, puis les autres, par nom : c'est ce que le
    gérant cherche. `product_ids` restreint la liste à un lot d'articles (saisie d'une
    vente, ADR 0050) ; `status`, `category_id` et `search` sont les puces et la
    recherche de l'écran Stock ; `category_ids` et `in_stock`, les choix de la situation à
    imprimer (ADR 0160). Chaque ligne donne son prix de vente et son niveau, le
    stock rapporté au plus haut des 90 derniers jours.
    """
    stock_repository = ProductStockRepository(session, ctx)
    if category_id is not None:
        category_ids = {category_id}
    selected, places = _select_stock(
        session,
        ctx,
        product_ids=product_ids,
        status=status,
        category_ids=category_ids,
        in_stock=in_stock,
        search=search,
        location=location,
    )
    # Une recherche met d'abord le nom exact, puis ceux qui commencent par le terme
    # (ADR 0050) : parmi trente « Riz … », « Riz brisé 25 kg » tapé en entier vient en tête.
    wanted = fold_text(search or "")

    def closeness(name: str) -> int:
        if not wanted:
            return 0
        folded = fold_text(name)
        return 0 if folded == wanted else 1 if folded.startswith(wanted) else 2

    # En boutique, « À sortir du dépôt » d'abord : l'écran les groupe sous ce titre.
    moving = (
        set()
        if location != STORE or places is None
        else {
            row.product_id
            for row, summary, _ in selected
            if (view := _place_view(places, row.product_id, summary)) is not None and view.to_move
        }
    )

    def quantity(row: _StockRow, summary: ProductSummary) -> Decimal:
        return _qty_at(row, _place_view(places, row.product_id, summary), location)

    if sort == "qty":
        # Par quantité, la plus grande d'abord (la quantité du lieu dans sa vue).
        selected.sort(
            key=lambda item: (
                closeness(item[1].name),
                -quantity(item[0], item[1]),
                item[1].name.casefold(),
            )
        )
    else:
        selected.sort(
            key=lambda item: (
                closeness(item[1].name),
                item[0].product_id not in moving,
                _STATUS_ORDER[item[2]],
                item[1].name.casefold(),
            )
        )
    shown = selected[(page - 1) * page_size : page * page_size]

    shown_ids = [row.product_id for row, _, _ in shown]
    category_names = categories_service.get_names(
        session,
        ctx,
        [summary.category_id for _, summary, _ in shown if summary.category_id is not None],
    )
    prices = products_service.current_unit_prices(session, ctx, shown_ids)
    since = clock.now() - timedelta(days=LEVEL_WINDOW_DAYS)
    highest = stock_repository.highest_on_hand_since(shown_ids, since)
    quantities = _location_quantities(
        session, ctx, shown_ids, StockLocationRepository(session, ctx).all()
    )

    lines = [
        StockLine(
            product_id=row.product_id,
            sku=summary.sku,
            name=summary.name,
            description=summary.description,
            unit=summary.unit,
            category_id=summary.category_id,
            category_name=(
                None if summary.category_id is None else category_names.get(summary.category_id)
            ),
            qty_on_hand=row.qty_on_hand,
            avg_cost=row.avg_cost,
            # Valeur incomplète : jamais comptée à 0 F en silence (ADR 0138).
            stock_value=None if row.cost_pending else row.stock_value,
            cost_pending=row.cost_pending,
            reorder_point=summary.reorder_point,
            status=_row_status(row, summary),
            last_movement_at=row.last_movement_at,
            unit_price=prices.get(row.product_id),
            level=_level(row.qty_on_hand, highest.get(row.product_id)),
            is_stock_tracked=summary.is_stock_tracked,
            photo=summary.photo,
            store_reorder_point=summary.store_reorder_point,
            locations=quantities.get(row.product_id, []) if summary.is_stock_tracked else [],
            **_place_fields(
                _place_view(places, row.product_id, summary),
                location,
                state,
                row,
                highest.get(row.product_id),
            ),
        )
        for row, summary, state in shown
    ]
    return lines, len(selected)


def _place_fields(
    view: _PlaceView | None,
    location: str | None,
    state: str,
    row: _StockRow,
    highest: Decimal | None,
) -> dict[str, Any]:
    """Les champs de la vue d'un lieu sur une ligne : rien sans Réserve."""
    if view is None:
        return {}
    fields: dict[str, Any] = {"to_move": view.to_move}
    if not row.cost_pending:
        store_value, reserve_value = split_value(row.stock_value, _reserve_value(row, view))
        fields |= {"store_value": store_value, "reserve_value": reserve_value}
    if location is not None:
        place_qty = view.store_qty if location == STORE else view.reserve_qty
        # Le niveau du lieu, rapporté au même plus haut des 90 jours que le total.
        peak = row.qty_on_hand if highest is None else max(highest, row.qty_on_hand)
        fields |= {
            "place_qty": place_qty,
            "place_status": state,
            "place_level": (
                Decimal("0.00")
                if peak <= 0
                else min(Decimal("1"), place_qty / peak).quantize(Decimal("0.01"))
            ),
        }
    return fields


class InvalidBarcodeError(ValidationFailedError):
    """Code EAN/UPC dont la clé de contrôle est fausse, ou code vide ou trop long."""

    code = "invalid_barcode"
    default_message = "Ce code-barres n'est pas valide : vérifiez-le ou scannez-le de nouveau."


class ProductNotFoundError(NotFoundError):
    """Aucun article vivant de l'entreprise ne porte ce code (ADR 0106).

    `deleted_product` dit si un article supprimé le portait : l'écran l'annonce au lieu de
    proposer de recréer un doublon. Un code d'une autre entreprise répond comme un code
    inconnu : rien n'en est révélé.
    """

    code = "product_not_found"
    default_message = "Aucun article ne porte ce code."


def find_by_code(session: Session, ctx: TenantContext, code: str) -> ScannedProduct:
    """L'article qui porte **exactement** ce code, avec son stock (scan d'une livraison).

    Inventory compose la façade de Products (la fiche) et la sienne (stock, coût moyen,
    dernière entrée) : Products n'a pas le droit de lire le stock (ADR 0012).
    """
    codes = scanned_code_candidates(code)
    if codes is None:
        raise InvalidBarcodeError(details={"code": code})
    summary = products_service.find_by_code(session, ctx, codes)
    if summary is None:
        raise ProductNotFoundError(
            details={
                "code": codes[0],
                "deleted_product": products_service.code_was_deleted(session, ctx, codes),
            }
        )
    stock = ProductStockRepository(session, ctx).get(summary.id)
    names = (
        {}
        if summary.category_id is None
        else categories_service.get_names(session, ctx, [summary.category_id])
    )
    return ScannedProduct(
        product_id=summary.id,
        sku=summary.sku,
        barcode=summary.barcode,
        name=summary.name,
        description=summary.description,
        unit=summary.unit,
        category_id=summary.category_id,
        category_name=None if summary.category_id is None else names.get(summary.category_id),
        is_stock_tracked=summary.is_stock_tracked,
        qty_on_hand=Decimal("0") if stock is None else stock.qty_on_hand,
        avg_cost=Decimal("0") if stock is None else stock.avg_cost,
        last_purchase_cost=InventoryMovementRepository(session, ctx).last_entry_cost(summary.id),
        unit_price=products_service.current_unit_prices(session, ctx, [summary.id]).get(summary.id),
    )


def stock_summary(
    session: Session, ctx: TenantContext, *, location: str | None = None
) -> StockSummary:
    """En tête de l'écran Stock : articles, valeur au prix d'achat, alertes (ADR 0071).

    Avec `location`, le résumé du lieu (ADR 0148, amendement du 17 décembre) : ses
    articles, sa quantité, et sa valeur, quantité du lieu × coût moyen de l'article (un
    seul coût moyen par article). Avec un dépôt, les valeurs des deux lieux accompagnent
    toujours le total, dans la même réponse (`split_value`, ADR 0155).
    """
    rows, summaries = _stock_rows(session, ctx, None)
    live = [(row, summaries[row.product_id]) for row in rows if row.product_id in summaries]
    places = _place_views(session, ctx, [row.product_id for row, _ in live])
    views = {row.product_id: _place_view(places, row.product_id, summary) for row, summary in live}
    to_move_count = (
        None
        if places is None
        else sum(1 for view in views.values() if view is not None and view.to_move)
    )
    priced = [row for row, _ in live if not row.cost_pending]
    pending = [views[row.product_id] for row, _ in live if row.cost_pending]
    total = money.amount(sum((row.stock_value for row in priced), Decimal("0")))
    by_place: dict[str, Any] = {}
    if places is not None:
        reserve = sum((_reserve_value(row, views[row.product_id]) for row in priced), Decimal("0"))
        store_value, reserve_value = split_value(total, reserve)
        by_place = {
            "store_value": store_value,
            "reserve_value": reserve_value,
            "store_incomplete_count": sum(1 for v in pending if v is None or v.store_qty > 0),
            "reserve_incomplete_count": sum(
                1 for v in pending if v is not None and v.reserve_qty > 0
            ),
        }
    if location is None:
        states = [_row_status(row, summary) for row, summary in live]
        return StockSummary(
            product_count=len(live),
            stock_value=total,
            incomplete_count=len(pending),
            low_count=states.count("low"),
            out_count=states.count("out"),
            to_move_count=to_move_count,
            **by_place,
        )
    shown: list[tuple[_StockRow, ProductSummary, _PlaceView | None]] = []
    for row, summary in live:
        view = views[row.product_id]
        if _in_place(view, location):
            shown.append((row, summary, view))
    place_states = [
        _row_status(row, summary) if view is None else _place_status(view, location, summary)
        for row, summary, view in shown
    ]

    def qty_at(view: _PlaceView | None) -> Decimal:
        if view is None:
            return Decimal("0")
        return view.store_qty if location == STORE else view.reserve_qty

    return StockSummary(
        product_count=sum(1 for _, _, view in shown if qty_at(view) > 0),
        # Sans dépôt, tout le stock est en boutique.
        stock_value=by_place.get(f"{location}_value", total if location == STORE else Decimal("0")),
        incomplete_count=sum(1 for row, _, view in shown if row.cost_pending and qty_at(view) > 0),
        low_count=place_states.count("low"),
        out_count=place_states.count("out"),
        to_move_count=to_move_count,
        place_qty=sum((qty_at(view) for _, _, view in shown), Decimal("0")),
        **by_place,
    )


# ------------------------------------------------------------------- écritures


# ------------------------------------------------------------- lieux (ADR 0148)


def store_location(session: Session, ctx: TenantContext) -> StockLocation:
    """Le Magasin de l'entreprise : il naît avec elle (`companies_create_store`)."""
    store = StockLocationRepository(session, ctx).of_kind(STORE)
    if store is None:  # pragma: no cover - la base le crée avec l'entreprise
        raise LocationUnavailableError("Le stock en boutique est introuvable.")
    return store


def reserve_location(session: Session, ctx: TenantContext) -> StockLocation | None:
    """La Réserve active, s'il y en a une."""
    return StockLocationRepository(session, ctx).of_kind(RESERVE)


def has_reserve(session: Session, ctx: TenantContext) -> bool:
    return reserve_location(session, ctx) is not None


def _location(session: Session, ctx: TenantContext, location_id: UUID | None) -> StockLocation:
    """Le lieu demandé, le Magasin s'il manque. Celui d'une autre entreprise : 404."""
    if location_id is None:
        return store_location(session, ctx)
    location = StockLocationRepository(session, ctx).get(location_id)
    if location is None:
        raise LocationNotFoundError(details={"location_id": str(location_id)})
    return location


def _has_locations_feature(session: Session) -> bool:
    plan = plan_features.read_current_plan(session)
    return plan is not None and plan.has(LOCATIONS_FEATURE)


def _locations_feature_required() -> PlanFeatureRequiredError:
    return PlanFeatureRequiredError(
        details={
            "feature": LOCATIONS_FEATURE,
            "required_plan": plan_features.REQUIRED_PLAN.get(LOCATIONS_FEATURE, "business"),
        }
    )


def _assert_usable(session: Session, location: StockLocation, *, entering: bool) -> None:
    """Un mouvement ordinaire dans ce lieu est-il permis ?

    Le Magasin, toujours. Tout autre lieu demande l'offre Business (`stock_locations`) :
    une boutique repassée sur Pro garde sa Réserve, et ne peut plus que la vider vers le
    Magasin par un transfert (ADR 0148). Rien n'entre dans un lieu fermé.
    """
    if location.kind == STORE:
        return
    if entering and not location.is_active:
        raise LocationUnavailableError(details={"location_id": str(location.id)})
    if not _has_locations_feature(session):
        raise _locations_feature_required()


def _place(location: StockLocation) -> str:
    return "en boutique" if location.kind == STORE else "au dépôt"


def _location_quantities(
    session: Session,
    ctx: TenantContext,
    product_ids: Sequence[UUID],
    locations: Sequence[StockLocation],
) -> dict[UUID, list[LocationQty]]:
    """Quantité de chaque article dans chaque lieu ouvert (ou fermé mais encore garni)."""
    stored = LocationStockRepository(session, ctx).by_product(product_ids)
    result: dict[UUID, list[LocationQty]] = {}
    for product_id in product_ids:
        quantities = stored.get(product_id, {})
        result[product_id] = [
            LocationQty(
                location_id=location.id,
                kind=location.kind,
                name=location.name,
                qty_on_hand=quantities.get(location.id, Decimal("0")),
            )
            for location in locations
            if location.is_active or quantities.get(location.id, Decimal("0")) > 0
        ]
    return result


def list_locations(
    session: Session, ctx: TenantContext, *, page: int, page_size: int
) -> LocationPage:
    """Les lieux de l'entreprise, Magasin d'abord (`inventory:read`)."""
    locations = list(StockLocationRepository(session, ctx).all())
    stock = LocationStockRepository(session, ctx)
    shown = locations[(page - 1) * page_size : page * page_size]
    return LocationPage(
        items=[_location_read(location, stock.products_at(location.id)) for location in shown],
        page=page,
        page_size=page_size,
        total=len(locations),
    )


def _location_read(location: StockLocation, product_count: int) -> LocationRead:
    return LocationRead(
        id=location.id,
        name=location.name,
        kind=location.kind,
        is_active=location.is_active,
        created_at=location.created_at,
        product_count=product_count,
    )


def activate_reserve(
    session: Session, ctx: TenantContext, *, ip_address: str | None = None
) -> tuple[LocationRead, bool]:
    """« Activer la réserve » (gérant, Business ; vérifié par le router).

    Une Réserve déjà active est rendue telle quelle (`False`) : un second appui ne crée
    rien. Deux appuis simultanés : l'index `stock_locations_one_reserve` n'en laisse
    passer qu'un, l'autre relit celle qui vient d'être créée.
    """
    repository = StockLocationRepository(session, ctx)
    stock = LocationStockRepository(session, ctx)
    existing = repository.of_kind(RESERVE)
    if existing is not None:
        return _location_read(existing, stock.products_at(existing.id)), False
    try:
        with session.begin_nested():
            reserve = repository.add(
                StockLocation(company_id=ctx.company_id, name="Réserve", kind=RESERVE)
            )
            session.flush()
    except IntegrityError:
        concurrent = repository.of_kind(RESERVE)
        if concurrent is None:  # pragma: no cover - seul l'index unique refuse ici
            raise
        return _location_read(concurrent, stock.products_at(concurrent.id)), False
    session.refresh(reserve)
    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="stock_locations",
        entity_id=reserve.id,
        after={"name": reserve.name, "kind": reserve.kind},
        ip_address=ip_address,
    )
    return _location_read(reserve, 0), True


def _reference(
    payload: MovementCreate, idempotency_key: UUID | None
) -> tuple[str | None, UUID | None]:
    """Couple `(ref_type, ref_id)` d'un mouvement manuel.

    `inv_ref_pair` impose les deux ou aucun. Deux usages, une seule mécanique —
    l'index partiel `inv_ref_idempotence` :

    * `initial` porte `ref_id = product_id`, ce qui rend **un seul** stock initial
      par produit possible, garanti en base plutôt que par un contrôle applicatif ;
    * un mouvement manuel accompagné d'une clé d'idempotence la porte telle quelle,
      ce qui rejette un double envoi du formulaire.
    """
    if payload.type == "initial":
        return "initial", payload.product_id
    if idempotency_key is not None:
        return "manual", idempotency_key
    return None, None


def _entry_unit_cost(payload: MovementCreate, current: ProductStock | None) -> tuple[Decimal, bool]:
    """Coût unitaire à inscrire sur le mouvement, et s'il est inconnu.

    Une sortie part à zéro : `t20_inv_apply` l'estampille au CMP applicable, et
    c'est lui qui fait foi (§ 5.6). Une entrée saisie porte son coût d'acquisition.
    Un ajustement positif sans coût reprend le CMP courant, pour ne pas déformer la
    valorisation en retrouvant de la marchandise déjà valorisée (ADR 0016) — s'il est
    connu. Sinon, et pour toute autre entrée sans prix, le coût est **inconnu** : le
    trigger le compte au CMP du moment, qui ne bouge pas, et l'article attend que le
    gérant renseigne son prix d'achat (ADR 0138).
    """
    if payload.unit_cost is not None:
        return payload.unit_cost, False
    if payload.qty_delta < 0:
        return Decimal("0"), False
    known = current is not None and current.avg_cost > 0 and not current.cost_pending
    if payload.type == "adjustment" and known and current is not None:
        return current.avg_cost, False
    return Decimal("0"), True


def record_movement(
    session: Session,
    ctx: TenantContext,
    payload: MovementCreate,
    *,
    idempotency_key: UUID | None = None,
    reference: tuple[str, UUID] | None = None,
    ip_address: str | None = None,
) -> InventoryMovement:
    """Écrit un mouvement, et avec lui le stock, l'audit et l'événement.

    Point d'entrée unique du stock : tout passe par ici, y compris les sorties de
    vente à partir de la phase 05. `reference` rattache le mouvement à la pièce qui
    l'a fait naître (la dette d'une livraison, ADR 0071).
    """
    if not products_service.is_stock_tracked(session, ctx, payload.product_id):
        # Le trigger `CG021` reste l'autorité ; ce contrôle rend la main plus tôt,
        # avec un message qui nomme le produit.
        raise ProductNotStockTrackedError(details={"product_id": str(payload.product_id)})

    location = _location(session, ctx, payload.location_id)
    _assert_usable(session, location, entering=payload.qty_delta > 0)

    stock_repository = ProductStockRepository(session, ctx)
    current = stock_repository.get(payload.product_id)
    # Capturés avant le `flush` risqué : après un rejet, la transaction est morte et
    # relire un attribut expiré échouerait à son tour (ADR 0010).
    available = Decimal("0") if current is None else current.qty_on_hand
    at_location = LocationStockRepository(session, ctx).qty(payload.product_id, location.id)
    # « 2,5 seaux » refusé (ADR 0150). Une sortie ou une correction qui ramène un ancien
    # stock décimal à un entier, partout, passe : la refuser laisserait ce reste à jamais.
    products_service.assert_quantity_fits(
        session,
        ctx,
        payload.product_id,
        payload.qty_delta,
        settles=(payload.qty_delta < 0 or payload.type in CORRECTION_TYPES)
        and is_whole(available + payload.qty_delta)
        and is_whole(at_location + payload.qty_delta),
    )
    ref_type, ref_id = reference or _reference(payload, idempotency_key)

    unit_cost, cost_unknown = _entry_unit_cost(payload, current)
    entry = InventoryMovement(
        company_id=ctx.company_id,
        product_id=payload.product_id,
        type=payload.movement_type,
        qty_delta=payload.qty_delta,
        unit_cost=unit_cost,
        cost_unknown=cost_unknown,
        ref_type=ref_type,
        ref_id=ref_id,
        supplier_id=payload.supplier_id,
        note=payload.note,
        reason_code=payload.reason_code,
        location_id=location.id,
        created_by=ctx.user_id,
    )
    if payload.occurred_at is not None:
        # Sans date saisie, on laisse le `DEFAULT now()` de PostgreSQL : affecter
        # `None` enverrait un NULL sur une colonne qui n'en accepte pas.
        entry.occurred_at = payload.occurred_at
    movement = InventoryMovementRepository(session, ctx).add(entry)
    _flush(
        session,
        movement,
        details={
            "product_id": str(payload.product_id),
            "ref_type": ref_type,
            "available": str(available),
            "location_id": str(location.id),
            "available_at_location": str(at_location),
        },
    )

    if payload.type in CORRECTION_TYPES:
        # Seule écriture de stock qui ne vient d'aucun flux métier : audit critique,
        # dans la transaction (liste des opérations, Architecture technique).
        audit_critical(
            session,
            ctx,
            action=AuditAction.INSERT,
            entity_table="inventory_movements",
            entity_id=movement.id,
            after=_audited(movement),
            ip_address=ip_address,
        )

    _emit_stock_updated(session, ctx, movement)
    return movement


def create_product_with_stock(
    session: Session,
    ctx: TenantContext,
    payload: NewProductCreate,
    *,
    ip_address: str | None = None,
) -> NewProductRead:
    """Crée l'article par la façade de Products, puis son stock d'ouverture (ADR 0066).

    Une seule transaction : si le mouvement est refusé, l'article ne reste pas.
    """
    product, price = products_service.create_product(
        session, ctx, payload.product(), ip_address=ip_address
    )
    movement = None
    if payload.opening_qty > 0:
        movement = record_movement(
            session,
            ctx,
            MovementCreate(
                product_id=product.id,
                type="initial",
                qty_delta=payload.opening_qty,
                unit_cost=payload.cost_price,
                location_id=payload.location_id,
            ),
            ip_address=ip_address,
        )
    return NewProductRead(
        product=ProductRead.build(product, price),
        opening_movement=None if movement is None else MovementRead.model_validate(movement),
    )


class DeliveryPaymentError(ValidationFailedError):
    """« Une partie » qui n'en est pas une : rien, ou le total ou plus.

    422 : la demande se contredit (le total se calcule sur ses propres lignes).
    """

    code = "invalid_delivery_payment"
    default_message = "Le montant payé doit être plus que 0 et moins que le total."


class EmptyDeliveryError(ValidationFailedError):
    code = "empty_delivery"
    default_message = "Une livraison sans montant ne s'enregistre pas : indiquez les prix d'achat."


def receive_delivery(
    session: Session,
    ctx: TenantContext,
    payload: DeliveryCreate,
    *,
    ip_address: str | None = None,
) -> DeliveryRead:
    """Reçoit une livraison fournisseur (écran 11, ADR 0071), tout ou rien.

    1. La dette fournisseur du total s'ouvre, avec son échéance : Finance vérifie le
       fournisseur (404 s'il n'est pas de l'entreprise) et audite la dette.
    2. Chaque article entre en stock (`purchase_in`, au coût tapé : le CMP se recalcule),
       rattaché à la dette par `ref_type = 'supplier_debt'`.
    3. Si l'on paie tout ou une partie, le décaissement est lettré sur la dette.

    Une seule transaction : un refus à n'importe quelle étape n'en laisse aucune trace.
    Inventory appelle Finance par sa façade, comme la confirmation d'une vente.
    """
    # « Où rangez-vous cette livraison ? » (ADR 0148) : vérifié avant toute écriture.
    location = _location(session, ctx, payload.location_id)
    _assert_usable(session, location, entering=True)
    # La dette porte les lignes dont le prix est connu ; une ligne sans prix entre en
    # stock à coût inconnu, et la dette se complète à la main (ADR 0138).
    total = money.amount(
        sum(
            (line.qty * line.unit_cost for line in payload.lines if line.unit_cost is not None),
            Decimal("0"),
        )
    )
    unpriced = any(line.unit_cost is None for line in payload.lines)
    if total <= 0 and not unpriced:
        raise EmptyDeliveryError(details={"total": str(total)})
    paid = {
        "now": total,
        "later": Decimal("0"),
        "part": payload.paid_amount or Decimal("0"),
    }[payload.payment_mode]
    if payload.payment_mode == "part" and not Decimal("0") < paid < total:
        raise DeliveryPaymentError(details={"paid_amount": str(paid), "total": str(total)})

    debt = (
        None
        if total <= 0
        else finance_service.create_debt(
            session,
            ctx,
            DebtCreate(
                party_type="supplier",
                principal=total,
                supplier_id=payload.supplier_id,
                due_date=None if payload.payment_mode == "now" else payload.due_date,
            ),
            delivery=True,
            ip_address=ip_address,
        )
    )
    # Le stock se verrouille par `product_id` croissant, comme à la confirmation d'une
    # vente (§ 5) : dans l'ordre de saisie, une livraison et une vente simultanées sur
    # les mêmes articles pouvaient s'interbloquer (ADR 0088). La réponse garde l'ordre
    # de saisie.
    written: dict[int, DeliveryLineRead] = {}
    ordered = sorted(enumerate(payload.lines), key=lambda pair: str(pair[1].product_id))
    for position, line in ordered:
        movement = record_movement(
            session,
            ctx,
            MovementCreate(
                product_id=line.product_id,
                type="purchase_in",
                qty_delta=line.qty,
                unit_cost=line.unit_cost,
                supplier_id=payload.supplier_id,
                location_id=location.id,
            ),
            reference=None if debt is None else (DELIVERY_REF_TYPE, debt.id),
            ip_address=ip_address,
        )
        written[position] = DeliveryLineRead(
            product_id=line.product_id,
            movement_id=movement.id,
            qty=line.qty,
            unit_cost=line.unit_cost,
            cost_unknown=movement.cost_unknown,
        )
    lines = [written[position] for position in sorted(written)]
    payment = None
    if paid > 0 and debt is not None:
        payment = finance_service.record_payment(
            session,
            ctx,
            PaymentCreate(
                direction="outflow",
                method=payload.method,
                amount=paid,
                allocations=[AllocationInput(debt_id=debt.id, amount=paid)],
            ),
            ip_address=ip_address,
        )
    return DeliveryRead(
        debt_id=None if debt is None else debt.id,
        supplier_id=payload.supplier_id,
        payment_id=None if payment is None else payment.id,
        total=total,
        paid=paid,
        balance=total - paid,
        due_date=None if debt is None else debt.due_date,
        lines=lines,
        location_id=location.id,
        delivery_no=None if debt is None else debt.delivery_no,
    )


def reverse_movement(
    session: Session,
    ctx: TenantContext,
    movement_id: UUID,
    *,
    ip_address: str | None = None,
) -> InventoryMovement:
    """Annule un mouvement par son inverse exact.

    Le journal ne se corrige pas : une erreur de saisie s'efface en ajoutant la
    ligne qui la compense, et qui la désigne. `inv_reversal_uq` garantit qu'un
    mouvement n'est annulé qu'une fois, `t10_inv_check_reversal` que l'inverse
    porte bien le même produit et la quantité opposée.
    """
    origin = get_movement(session, ctx, movement_id)
    if origin.type not in MANUAL_MOVEMENT_TYPES:
        # Inverser une sortie de vente remettrait l'article en stock sous une vente
        # toujours confirmée : les flux se corrigent par leur propre cas d'usage
        # (annulation, retour), qui passe par `reverse_sale_out` (ADR 0017, complément).
        raise FlowMovementNotReversibleError(
            details={"movement_id": str(origin.id), "type": origin.type}
        )
    if origin.ref_type == COUNT_LINE_REF:
        raise CountMovementNotReversibleError(details={"movement_id": str(origin.id)})
    _assert_usable(session, _location(session, ctx, origin.location_id), entering=False)
    reversal = _write_reversal(session, ctx, origin)

    audit_critical(
        session,
        ctx,
        action=AuditAction.CANCEL,
        entity_table="inventory_movements",
        entity_id=origin.id,
        before=_audited(origin),
        after=_audited(reversal),
        ip_address=ip_address,
    )
    return reversal


def assert_available(
    session: Session, ctx: TenantContext, *, product_id: UUID, qty: Decimal
) -> None:
    """Refuse au panier plus que le stock d'un article suivi (ADR 0109).

    Lecture sans verrou : c'est un confort de saisie. La confirmation reste l'autorité
    (`record_sale_out`, puis `CG020` en base) quand deux caisses vendent en même temps.
    Un article non suivi en stock n'a pas de limite.
    """
    summary = products_service.get_summaries(session, ctx, [product_id]).get(product_id)
    if summary is None or not summary.is_stock_tracked:
        return
    store = store_location(session, ctx)
    available = LocationStockRepository(session, ctx).qty(product_id, store.id)
    if qty > available:
        raise _not_enough(
            product_id,
            summary.unit,
            qty,
            available,
            in_reserve=_in_reserve(session, ctx, product_id),
        )


def _in_reserve(session: Session, ctx: TenantContext, product_id: UUID) -> Decimal | None:
    """Ce que la Réserve garde de cet article, ou `None` sans Réserve (ADR 0148)."""
    reserve = StockLocationRepository(session, ctx).of_kind(RESERVE, active_only=False)
    if reserve is None:
        return None
    return LocationStockRepository(session, ctx).qty(product_id, reserve.id)


def record_sale_out(
    session: Session,
    ctx: TenantContext,
    *,
    product_id: UUID,
    qty: Decimal,
    sale_item_id: UUID,
) -> InventoryMovement:
    """Sortie de stock d'une ligne de vente confirmée (§ 5.1 étape 4).

    `qty` est la quantité **vendue**, positive : c'est Inventory qui en fait un
    `qty_delta` négatif, pour que Sales n'ait jamais à connaître la convention de
    signe du journal.

    Le `unit_cost` part à zéro et revient estampillé au CMP par `t20_inv_apply` —
    c'est lui que Sales recopiera dans `sale_items.unit_cost`, le COGS historique
    de la ligne. Le couple `('sale_item', sale_item_id)` rend l'opération
    idempotente en base : `inv_ref_idempotence` refuse une seconde sortie pour la
    même ligne (T17).

    La date reste le `DEFAULT now()` de PostgreSQL : la marchandise part au moment
    de la confirmation, pas à la date de la vente, qu'un brouillon peut porter
    depuis plusieurs jours — et que la fenêtre d'antidatage refuserait (ADR 0015).
    """
    if not products_service.is_stock_tracked(session, ctx, product_id):
        # Le trigger `CG021` reste l'autorité ; ce contrôle rend la main plus tôt.
        raise ProductNotStockTrackedError(details={"product_id": str(product_id)})

    stock_repository = ProductStockRepository(session, ctx)
    # Verrouillée d'abord : le reste lu est exact, même quand une autre caisse vient de
    # vendre le même article, et le refus le dit en mots (ADR 0109). `CG020` reste
    # l'autorité si quelqu'un écrit sans passer par ici. On vend depuis le Magasin
    # (ADR 0148) : c'est lui qui doit suffire, lu sous le verrou de l'article.
    stock_repository.get_for_update(product_id)
    store = store_location(session, ctx)
    available = LocationStockRepository(session, ctx).qty(product_id, store.id)
    if qty > available:
        summary = products_service.get_summaries(session, ctx, [product_id]).get(product_id)
        raise _not_enough(
            product_id,
            "" if summary is None else summary.unit,
            qty,
            available,
            in_reserve=_in_reserve(session, ctx, product_id),
        )

    movement = InventoryMovementRepository(session, ctx).add(
        InventoryMovement(
            company_id=ctx.company_id,
            product_id=product_id,
            type="sale_out",
            qty_delta=-qty,
            unit_cost=Decimal("0"),
            ref_type=SALE_ITEM_REF,
            ref_id=sale_item_id,
            location_id=store.id,
            created_by=ctx.user_id,
        )
    )
    _flush(
        session,
        movement,
        details={
            "product_id": str(product_id),
            "ref_type": SALE_ITEM_REF,
            "requested": str(qty),
            "available": str(available),
        },
    )
    # Pas d'audit critique : une sortie de vente n'est pas une écriture de stock
    # isolée, c'est une conséquence. La confirmation, elle, est auditée par Sales.
    _emit_stock_updated(session, ctx, movement)
    return movement


def record_customer_return_in(
    session: Session,
    ctx: TenantContext,
    *,
    product_id: UUID,
    qty: Decimal,
    unit_cost: Decimal,
    return_item_id: UUID,
    cost_unknown: bool = False,
) -> InventoryMovement:
    """Remet en stock la marchandise d'une ligne de retour (§ 5.3 étape 3).

    Deux choses distinguent cette entrée de l'inverse écrit par `reverse_sale_out`,
    et elles ne sont pas des détails :

    * **aucun `reversal_of_movement_id`**. Un retour est un fait métier autonome, pas
      l'annulation d'un mouvement. Le client a gardé la marchandise, l'a utilisée
      peut-être, puis l'a rendue : la sortie de vente a bien eu lieu, et le journal
      doit continuer de la montrer. C'est aussi ce qui rend possibles trois retours
      partiels sur une même ligne, là où `inv_reversal_uq` n'en autorise qu'un ;
    * **`unit_cost` est fourni**, et c'est celui de la ligne de vente. La marchandise
      revient au coût auquel elle est sortie, pas au CMP du jour (T19) : le COGS
      historique reste exactement compensé, et une variation du CMP entre la vente et
      le retour ne fabrique ni profit ni perte. Conséquence assumée du § 5.3 : cette
      entrée pèse ensuite sur le CMP courant comme n'importe quelle autre.

    Le couple `('sale_return_item', return_item_id)` rend l'opération idempotente en
    base par `inv_ref_idempotence`. La date reste le `DEFAULT now()` : la marchandise
    rentre quand on la reçoit, pas à la date métier du retour, qu'un gérant peut
    antidater et que la fenêtre de l'ADR 0015 refuserait.
    """
    movement = InventoryMovementRepository(session, ctx).add(
        InventoryMovement(
            company_id=ctx.company_id,
            product_id=product_id,
            type="customer_return_in",
            qty_delta=qty,
            unit_cost=unit_cost,
            # Un retour client rentre au Magasin (ADR 0148).
            location_id=store_location(session, ctx).id,
            # Une ligne vendue à coût inconnu rentre à coût inconnu (ADR 0138).
            cost_unknown=cost_unknown,
            ref_type=SALE_RETURN_ITEM_REF,
            ref_id=return_item_id,
            created_by=ctx.user_id,
        )
    )
    _flush(
        session,
        movement,
        details={
            "product_id": str(product_id),
            "ref_type": SALE_RETURN_ITEM_REF,
            "qty": str(qty),
            "unit_cost": str(unit_cost),
        },
    )
    # Pas d'audit critique : c'est le retour qui est l'opération auditée, pas la
    # rentrée de stock qui en découle — même partage qu'à la confirmation de vente.
    _emit_stock_updated(session, ctx, movement)
    return movement


def sale_out_movements(
    session: Session, ctx: TenantContext, sale_item_ids: Sequence[UUID]
) -> list[InventoryMovement]:
    """Sorties de stock d'une vente, par `product_id` croissant.

    Façade de lecture pour l'annulation : Sales connaît ses lignes, pas le journal.
    L'ordre est celui des verrous de la confirmation (§ 5) : par date d'écriture, il
    suivait l'identifiant aléatoire du mouvement, et une annulation pouvait
    s'interbloquer avec une vente sur les mêmes articles (ADR 0088).
    """
    repository = InventoryMovementRepository(session, ctx)
    movements = repository.for_references(SALE_ITEM_REF, sale_item_ids)
    return sorted(movements, key=lambda movement: (str(movement.product_id), str(movement.id)))


def reverse_sale_out(
    session: Session, ctx: TenantContext, movement: InventoryMovement
) -> InventoryMovement:
    """Rend au stock la marchandise d'une sortie de vente annulée (§ 5.2 étape 2).

    Le mouvement d'origine n'est ni modifié ni supprimé : l'inverse le désigne par
    `reversal_of_movement_id`, et `inv_reversal_uq` garantit qu'il n'y en aura
    qu'un (T15). Aucun audit ici non plus : c'est l'annulation de la vente qui est
    l'opération auditée, et elle porte le motif.
    """
    return _write_reversal(session, ctx, movement)


class WatchedProduct(NamedTuple):
    """Un article sous son seuil ou épuisé, pour la carte « À surveiller »."""

    product_id: UUID
    name: str
    unit: str
    qty_on_hand: Decimal
    status: str


def _under_threshold(session: Session, ctx: TenantContext) -> list[tuple[UUID, Decimal, Decimal]]:
    """(produit, quantité, seuil) de chaque produit retombé à son seuil ou en dessous.

    Deux requêtes, pas une jointure : `products` porte le seuil, `product_stock` porte
    la quantité, et les deux tables appartiennent à des modules différents. Inventory
    passe donc par la façade de Products (décision 01).
    """
    thresholds = products_service.reorder_points(session, ctx)
    if not thresholds:
        return []
    stocks = ProductStockRepository(session, ctx).many(list(thresholds))
    return [
        (product_id, stock.qty_on_hand, threshold)
        for product_id, threshold in thresholds.items()
        if (stock := stocks.get(product_id)) is not None and stock.qty_on_hand <= threshold
    ]


def stock_alert_count(session: Session, ctx: TenantContext) -> int:
    """Nombre de produits dont le stock est retombé à son seuil d'alerte ou en dessous."""
    return len(_under_threshold(session, ctx))


#: Raccourcis de « Corriger le stock » (prompt 51, bloc C).
CORRECTION_SHORTCUTS = 5


def correction_shortcuts(session: Session, ctx: TenantContext) -> CorrectionShortcuts:
    """Les 5 articles à proposer avant toute recherche (ADR 0151) : épuisés ou bientôt
    épuisés, les plus urgents d'abord (même ordre que l'accueil) ; à défaut, les derniers
    corrigés. Articles suivis et vivants seulement : rien n'est choisi d'avance."""
    kind: Literal["urgent", "recent"] = "urgent"
    ids = [
        watched.product_id for watched in stock_to_watch(session, ctx, limit=CORRECTION_SHORTCUTS)
    ]
    if not ids:
        kind = "recent"
        # Un article supprimé ou devenu non suivi disparaît : on en lit plus que 5.
        ids = InventoryMovementRepository(session, ctx).recently_corrected(
            limit=CORRECTION_SHORTCUTS * 4
        )
    if not ids:
        return CorrectionShortcuts(kind="none", items=[])
    lines, _ = get_stock(session, ctx, page=1, page_size=len(ids), product_ids=ids)
    by_id = {line.product_id: line for line in lines if line.is_stock_tracked is not False}
    items = [by_id[product_id] for product_id in ids if product_id in by_id]
    items = items[:CORRECTION_SHORTCUTS]
    return CorrectionShortcuts(kind=kind if items else "none", items=items)


def stock_to_watch(session: Session, ctx: TenantContext, *, limit: int) -> list[WatchedProduct]:
    """Les articles les plus urgents : épuisés d'abord, puis les plus bas par rapport à
    leur seuil (ADR 0070). Comparer au seuil plutôt qu'à la quantité : 2 sacs de riz et
    2 savons ne pressent pas autant."""

    def urgency(row: tuple[UUID, Decimal, Decimal]) -> tuple[Decimal, Decimal]:
        _, qty, threshold = row
        return (qty / threshold if threshold > 0 else Decimal("0"), qty)

    under = sorted(_under_threshold(session, ctx), key=urgency)
    summaries = products_service.get_summaries(session, ctx, [row[0] for row in under])
    watched: list[WatchedProduct] = []
    for product_id, qty, threshold in under:
        summary = summaries.get(product_id)
        if summary is None:
            continue
        watched.append(
            WatchedProduct(product_id, summary.name, summary.unit, qty, _status(qty, threshold))
        )
        if len(watched) == limit:
            break
    return watched


def average_on_hand(
    session: Session,
    ctx: TenantContext,
    *,
    product_ids: Sequence[UUID],
    period_from: date,
    period_to: date,
    timezone: str,
) -> dict[UUID, Decimal]:
    """Stock moyen détenu par produit sur la période, reconstitué depuis le journal.

    Exposé pour la métrique « rotation du stock » de la bande E (ADR 0033). Le stock
    courant ne suffit pas : un article écoulé puis réapprovisionné afficherait une
    rotation absurde. La moyenne porte sur les quantités de **fin de journée**, jours
    creux compris.

    Aucun module ne lit `inventory_movements` directement : cette façade est le seul
    accès, comme l'exige la règle des dépendances.
    """
    return StockHistoryRepository(session, ctx).average_on_hand(
        product_ids=product_ids,
        period_from=period_from,
        period_to=period_to,
        timezone=timezone,
    )


def daily_on_hand(
    session: Session,
    ctx: TenantContext,
    *,
    product_ids: Sequence[UUID],
    period_from: date,
    period_to: date,
    timezone: str,
) -> list[tuple[UUID, date, Decimal, date | None]]:
    """Stock de fin de journée, jour par jour, reconstitué depuis le journal.

    Façade pour CoGes Intelligence : le signal de rupture est le stock **à la date**,
    pas celui d'aujourd'hui (§ 6.2). Sans lui, un article à succès en rupture
    ressemble à un article sans demande, et sa prévision s'effondre durablement.

    Chaque ligne porte aussi le premier jour où le journal connaît le produit, pour
    qu'un stock nul **avant** tout mouvement ne soit pas lu comme une rupture.
    """
    return StockHistoryRepository(session, ctx).daily_on_hand(
        product_ids=product_ids,
        period_from=period_from,
        period_to=period_to,
        timezone=timezone,
    )


def rebuild_stock(session: Session, ctx: TenantContext) -> list[StockRebuildLine]:
    """Rejoue le journal et réaligne la projection (§ 5.7).

    La quantité est une somme, mais le CMP dépend de l'ordre des mouvements :
    la fonction `rebuild_product_stock` rejoue `(occurred_at, id)` croissant avec la
    **même** formule que le trigger. Aucun calcul n'est refait ici.

    `_rebuilt` est une table temporaire `ON COMMIT DROP` : un seul appel par
    transaction, donc une transaction par entreprise.
    """
    rows = session.execute(_REBUILD_SQL, {"company_id": ctx.company_id}).all()
    gaps = [
        StockRebuildLine(
            product_id=row.product_id,
            qty_ecart=row.qty_ecart,
            avg_ecart=row.avg_ecart,
            location_ecart=row.location_ecart,
        )
        for row in rows
    ]
    for gap in gaps:
        # Un écart signale un antidatage ou une intervention hors API : il doit
        # rester lisible après coup, donc audit critique et non simple log.
        audit_critical(
            session,
            ctx,
            action=AuditAction.REBUILD,
            entity_table="product_stock",
            entity_id=gap.product_id,
            after={
                "qty_ecart": str(gap.qty_ecart),
                "avg_ecart": str(gap.avg_ecart),
                "location_ecart": str(gap.location_ecart),
            },
        )
    return gaps


# -------------------------------------------------------------------- privés


def _flush(session: Session, movement: InventoryMovement, *, details: dict[str, Any]) -> None:
    """Pousse l'insertion, traduit le refus éventuel, puis relit le mouvement.

    La relecture n'est pas une précaution : les triggers `BEFORE INSERT` réécrivent
    la ligne. `t20_inv_apply` estampille `unit_cost` au CMP sur toute sortie, et
    `t10_inv_check_reversal` reprend `unit_cost`, `ref_type` et `ref_id` du
    mouvement d'origine. Sans `refresh`, l'API renverrait les valeurs envoyées, pas
    celles écrites — un coût de sortie à zéro, par exemple.
    """
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        business_error = _translate(exc, details=details)
        if business_error is None:
            raise
        raise business_error from exc
    session.refresh(movement)


def _write_reversal(
    session: Session, ctx: TenantContext, origin: InventoryMovement
) -> InventoryMovement:
    """Écrit l'inverse exact d'un mouvement, après avoir vérifié qu'il est annulable."""
    repository = InventoryMovementRepository(session, ctx)

    if origin.reversal_of_movement_id is not None:
        raise NotReversibleError(details={"movement_id": str(origin.id)})
    if repository.reversal_of(origin.id) is not None:
        # Contrôle applicatif indispensable, pas seulement confortable : les
        # triggers `BEFORE INSERT` s'exécutent **avant** la vérification d'unicité,
        # et une seconde annulation serait annoncée comme un manque de stock.
        raise AlreadyReversedError(details={"movement_id": str(origin.id)})

    reversal = repository.add(
        InventoryMovement(
            company_id=ctx.company_id,
            product_id=origin.product_id,
            # Le type de l'inverse reste sémantique (§ 4.8) : `customer_return_in`
            # pour une sortie de vente annulée, `adjustment` pour toute correction
            # d'inventaire — ce qui garde les rapports de mouvements lisibles.
            type="customer_return_in" if origin.type == "sale_out" else "adjustment",
            qty_delta=-origin.qty_delta,
            # Écrasés par `t10_inv_check_reversal`, qui reprend ceux de l'origine.
            unit_cost=origin.unit_cost,
            # Là d'où la marchandise est partie (repris aussi par le trigger, ADR 0148).
            location_id=origin.location_id,
            reversal_of_movement_id=origin.id,
            note=f"Annulation du mouvement {origin.id}",
            created_by=ctx.user_id,
        )
    )
    _flush(session, reversal, details={"movement_id": str(origin.id), "ref_type": origin.ref_type})
    _emit_stock_updated(session, ctx, reversal)
    return reversal


def _audited(movement: InventoryMovement) -> dict[str, Any]:
    """Vue d'un mouvement pour l'audit : ce qui engage, rien de plus."""
    return {
        "id": str(movement.id),
        "product_id": str(movement.product_id),
        "type": movement.type,
        "qty_delta": str(movement.qty_delta),
        "unit_cost": str(movement.unit_cost),
        "note": movement.note,
        "reason_code": movement.reason_code,
        "location_id": None if movement.location_id is None else str(movement.location_id),
    }


def _emit_stock_updated(
    session: Session, ctx: TenantContext, movement: InventoryMovement, *, transfer: bool = False
) -> None:
    """Relit la projection et pose `stock.updated` dans la transaction.

    Un transfert le dit (`transfer`) : le total n'a pas bougé, aucune alerte « à commander »
    n'est à refaire (ADR 0148).
    """
    stock = ProductStockRepository(session, ctx).get(movement.product_id)
    if stock is None:  # pragma: no cover - le trigger vient de la créer
        raise NotFoundError("Projection de stock introuvable après le mouvement.")
    session.refresh(stock)

    summaries = products_service.get_summaries(session, ctx, [movement.product_id])
    reorder_point = None
    summary = summaries.get(movement.product_id)
    if summary is not None:
        reorder_point = summary.reorder_point
    places = _places_for_alert(session, ctx, movement.product_id, summary)

    emit(
        session,
        ctx,
        event_type=EventType.STOCK_UPDATED,
        aggregate_type=AGGREGATE_TYPE,
        aggregate_id=movement.product_id,
        payload=stock_updated_payload(
            product_id=movement.product_id,
            qty_on_hand=stock.qty_on_hand,
            avg_cost=stock.avg_cost,
            movement_id=movement.id,
            below_reorder_point=(reorder_point is not None and stock.qty_on_hand <= reorder_point),
            transfer=transfer,
            places=places,
        ),
    )


QTY_STEP = Decimal("0.001")


def _places_for_alert(
    session: Session, ctx: TenantContext, product_id: UUID, summary: ProductSummary | None
) -> tuple[Decimal, Decimal, bool] | None:
    """Magasin, Réserve, et « Magasin au seuil magasin » (à 0 sans seuil), pour une
    boutique qui a une Réserve, même fermée ou repassée sur Pro (ADR 0148)."""
    reserve = StockLocationRepository(session, ctx).of_kind(RESERVE, active_only=False)
    if reserve is None:
        return None
    stocks = LocationStockRepository(session, ctx)
    # Quantités à trois décimales, comme `qty_on_hand` : un lieu jamais garni vaut 0.000.
    store_qty = stocks.qty(product_id, store_location(session, ctx).id).quantize(QTY_STEP)
    reserve_qty = stocks.qty(product_id, reserve.id).quantize(QTY_STEP)
    point = summary.store_reorder_point if summary is not None else None
    threshold = point if point is not None else Decimal("0")
    return store_qty, reserve_qty, store_qty <= threshold


class DeliveryLine(NamedTuple):
    """Un article d'une livraison, telle que la fiche fournisseur la raconte (ADR 0072)."""

    product_id: UUID
    qty: Decimal
    unit_cost: Decimal


def delivery_lines(
    session: Session, ctx: TenantContext, debt_ids: Sequence[UUID]
) -> dict[UUID, list[DeliveryLine]]:
    """Articles de chaque livraison, la plus grosse ligne (en valeur) d'abord.

    Une livraison écrit ses entrées dans le même instant : l'ordre de saisie n'est pas
    gardé, la valeur classe donc les lignes (« 10 sacs de riz, 24 huiles »). Une dette
    saisie à la main n'a aucune ligne.
    """
    movements = InventoryMovementRepository(session, ctx).for_references(
        DELIVERY_REF_TYPE, debt_ids
    )
    result: dict[UUID, list[DeliveryLine]] = {}
    for movement in movements:
        if movement.ref_id is None:
            continue
        result.setdefault(movement.ref_id, []).append(
            DeliveryLine(movement.product_id, movement.qty_delta, movement.unit_cost)
        )
    for lines in result.values():
        lines.sort(key=lambda line: (-(line.qty * line.unit_cost), str(line.product_id)))
    return result


class PurchaseEntry(NamedTuple):
    """Une entrée d'achat au journal, telle que l'export des achats la lit (ADR 0161)."""

    product_id: UUID
    supplier_id: UUID | None
    #: La livraison (sa dette) ; `None` hors livraison, ou si aucun prix n'était connu.
    debt_id: UUID | None
    location_id: UUID | None
    occurred_at: datetime
    qty: Decimal
    #: `None` : prix d'achat à renseigner (ADR 0138).
    unit_cost: Decimal | None
    #: Annulée par son mouvement inverse.
    cancelled: bool


def count_purchase_entries(
    session: Session, ctx: TenantContext, *, since: datetime, until: datetime
) -> int:
    """Nombre d'entrées d'achat de `since` à `until` inclus, annulées comprises."""
    return InventoryMovementRepository(session, ctx).count_purchases(since, until)


def purchase_entries(
    session: Session, ctx: TenantContext, *, since: datetime, until: datetime
) -> list[PurchaseEntry]:
    """Entrées d'achat de `since` à `until` inclus, des plus anciennes aux plus récentes."""
    return [
        PurchaseEntry(
            product_id=movement.product_id,
            supplier_id=movement.supplier_id,
            debt_id=movement.ref_id if movement.ref_type == DELIVERY_REF_TYPE else None,
            location_id=movement.location_id,
            occurred_at=movement.occurred_at,
            qty=movement.qty_delta,
            unit_cost=None if movement.cost_unknown else movement.unit_cost,
            cancelled=cancelled,
        )
        for movement, cancelled in InventoryMovementRepository(session, ctx).purchases(since, until)
    ]


# ----------------------------------------------------- prix d'achat inconnu (ADR 0138)


def list_cost_pending(
    session: Session, ctx: TenantContext, *, page: int, page_size: int
) -> CostPendingPage:
    """Les articles « à compléter » : du stock ou des ventes à coût inconnu.

    Réservé au gérant (`costs:read`, vérifié par le router) : la liste dit quels coûts
    manquent, pas leur valeur, mais elle mène à les renseigner.
    """
    rows, total = CostValuationRepository(session, ctx).pending(page=page, page_size=page_size)
    summaries = products_service.get_summaries(session, ctx, [row.product_id for row in rows])
    items = [
        CostPendingRow(
            product_id=row.product_id,
            name=summary.name,
            description=summary.description,
            unit=summary.unit,
            qty_on_hand=Decimal(row.qty_on_hand),
            cost_pending=bool(row.cost_pending),
            unknown_sale_lines=int(row.unknown_sale_lines),
            since=row.since,
        )
        for row in rows
        if (summary := summaries.get(row.product_id)) is not None
    ]
    return CostPendingPage(items=items, page=page, page_size=page_size, total=total)


def give_purchase_cost(
    session: Session,
    ctx: TenantContext,
    product_id: UUID,
    payload: PurchaseCostCreate,
    *,
    ip_address: str | None = None,
) -> PurchaseCostRead:
    """« Renseigner le prix d'achat » d'un article en attente, en **une** transaction.

    1. `value_unknown_cost` verrouille l'article, rejoue son journal au coût moyen avec
       ce prix et fait passer chaque mouvement, ligne de vente et ligne de retour marqués
       à leur coût (seule voie permise par les triggers) ;
    2. la fiche prend ce prix d'achat (nouvel intervalle de prix, audité par Products) ;
    3. audit critique de la valorisation, et `cost.valued` pour réécrire les journées.

    Une validation arrivée après une autre ne trouve plus rien : 409
    `cost_already_known`, avec le prix déjà renseigné.
    """
    summary = products_service.get_summaries(session, ctx, [product_id]).get(product_id)
    if summary is None:
        raise NotFoundError("Article introuvable.")
    valued = CostValuationRepository(session, ctx).value(product_id, payload.cost_price)
    if valued.movements == 0:
        current = products_service.current_cost_price(session, ctx, product_id)
        raise CostAlreadyKnownError(
            details={
                "product_id": str(product_id),
                "cost_price": None if current is None else money.serialize(current),
            }
        )
    unit_price = products_service.current_unit_prices(session, ctx, [product_id]).get(product_id)
    if unit_price is not None:
        products_service.change_price(
            session,
            ctx,
            product_id,
            ProductPriceCreate(unit_price=unit_price, cost_price=payload.cost_price),
            ip_address=ip_address,
        )
    stock = ProductStockRepository(session, ctx).get(product_id)
    if stock is not None:
        session.refresh(stock)
    sale_days = sorted(day.isoformat() for day in valued.sale_days)
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="products",
        entity_id=product_id,
        after={
            "purchase_cost": {
                "cost_price": money.serialize(payload.cost_price),
                "movements": valued.movements,
                "sale_lines": valued.sale_lines,
                "return_lines": valued.return_lines,
            }
        },
        ip_address=ip_address,
    )
    emit(
        session,
        ctx,
        event_type=EventType.COST_VALUED,
        aggregate_type=AGGREGATE_TYPE,
        aggregate_id=product_id,
        payload=cost_valued_payload(
            product_id=product_id,
            cost_price=payload.cost_price,
            sale_days=sale_days,
            movements=valued.movements,
            sale_lines=valued.sale_lines,
            return_lines=valued.return_lines,
        ),
    )
    return PurchaseCostRead(
        product_id=product_id,
        cost_price=payload.cost_price,
        avg_cost=None if stock is None else stock.avg_cost,
        movements_valued=valued.movements,
        sale_lines_valued=valued.sale_lines,
        return_lines_valued=valued.return_lines,
    )


# ------------------------------------------------------ prix d'achat changé (ADR 0156)


def change_price(
    session: Session,
    ctx: TenantContext,
    product_id: UUID,
    payload: ProductPriceUpdate,
    *,
    ip_address: str | None = None,
) -> ProductPriceRead:
    """« Changer les prix », en **une** transaction.

    1. verrou de l'article d'abord, comme toute écriture de stock : une vente ou une
       livraison simultanée passe entièrement avant, ou entièrement après ;
    2. si le prix d'achat change et qu'il reste du stock au coût connu, un mouvement
       `cost_revaluation` fixe le coût moyen au nouveau prix ;
    3. la fiche ouvre son nouvel intervalle de prix (Products), sous audit critique, qui
       porte aussi le coût moyen et la valeur d'avant et d'après ;
    4. `cost.revalued`.

    Un article sans stock ne change que de prix ; un article au prix d'achat inconnu garde
    le chemin de l'ADR 0138.
    """
    products_service.get_product(session, ctx, product_id)
    if payload.revalue_stock and not costs.can_see_costs(ctx):
        raise PermissionDeniedError(
            "Le prix d'achat se change par le gérant.",
            details={"permission": costs.COSTS_READ},
        )
    stock = ProductStockRepository(session, ctx).get_for_update(product_id)
    # Lu après le verrou : un second envoi du même prix ne trouve plus rien à changer.
    current = products_service.current_price(session, ctx, product_id)
    given = payload.cost_price if "cost_price" in payload.model_fields_set else current.cost_price
    new_cost = given if costs.can_see_costs(ctx) else None
    movement: InventoryMovement | None = None
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    if (
        stock is not None
        and new_cost is not None
        and (payload.revalue_stock or new_cost != current.cost_price)
        and stock.qty_on_hand > 0
        and not stock.cost_pending
        and stock.avg_cost != new_cost
    ):
        before = {"avg_cost": stock.avg_cost, "stock_value": stock.stock_value}
        movement = InventoryMovementRepository(session, ctx).add(
            InventoryMovement(
                company_id=ctx.company_id,
                product_id=product_id,
                type="cost_revaluation",
                qty_delta=Decimal("0"),
                unit_cost=new_cost,
                cost_reason=payload.cost_reason,
                created_by=ctx.user_id,
            )
        )
        _flush(session, movement, details={"product_id": str(product_id)})
        session.refresh(stock)
        after = {"avg_cost": stock.avg_cost, "stock_value": stock.stock_value}
        if payload.cost_reason is not None:
            after["cost_reason"] = payload.cost_reason

    prices_unchanged = (payload.unit_price, given) == (current.unit_price, current.cost_price)
    if payload.revalue_stock and prices_unchanged:
        # Le prix de la fiche est déjà le bon : pas de second intervalle identique.
        price = current
        if movement is not None:
            shown = {"unit_price": current.unit_price, "cost_price": current.cost_price}
            audit_critical(
                session,
                ctx,
                action=AuditAction.UPDATE,
                entity_table="product_prices",
                entity_id=current.id,
                before={**shown, **before},
                after={"product_id": str(product_id), **shown, **after},
                ip_address=ip_address,
            )
    else:
        fields: dict[str, Any] = {"unit_price": payload.unit_price}
        if "cost_price" in payload.model_fields_set or payload.revalue_stock:
            fields["cost_price"] = given
        price = ProductPriceRead.model_validate(
            products_service.change_price(
                session,
                ctx,
                product_id,
                ProductPriceCreate(**fields),
                ip_address=ip_address,
                stock_before=before,
                stock_after=after,
            )
        )
    if movement is not None and movement.previous_unit_cost is not None:
        emit(
            session,
            ctx,
            event_type=EventType.COST_REVALUED,
            aggregate_type=AGGREGATE_TYPE,
            aggregate_id=product_id,
            payload=cost_revalued_payload(
                product_id=product_id,
                movement_id=movement.id,
                previous_cost=movement.previous_unit_cost,
                new_cost=movement.unit_cost,
            ),
        )
    return price


# ------------------------------------------------------- transferts (ADR 0148)


def transfer_stock(
    session: Session,
    ctx: TenantContext,
    payload: TransferCreate,
    *,
    ip_address: str | None = None,
) -> TransferRead:
    """Déplace du stock d'un lieu à l'autre, en une transaction, tout ou rien.

    Pour chaque article, dans l'ordre des `product_id` (celui des ventes et des
    livraisons) : verrou de l'article, puis lecture du lieu de départ ; s'il n'a pas
    assez, 409 `insufficient_stock_at_location` et rien n'est écrit. Sinon une ligne et
    sa paire de mouvements (`transfer_out` au départ, `transfer_in` à l'arrivée) : ni le
    total, ni le coût moyen, ni la valeur ne bougent. Audit critique, `stock.updated`.

    Offre : aller vers la Réserve demande Business ; la vider vers le Magasin reste
    permis à une boutique repassée sur Pro.
    """
    origin = _location(session, ctx, payload.from_location_id)
    target = _location(session, ctx, payload.to_location_id)
    if not target.is_active:
        raise LocationUnavailableError(details={"location_id": str(target.id)})
    if target.kind != STORE and not _has_locations_feature(session):
        raise _locations_feature_required()

    product_ids = [line.product_id for line in payload.lines]
    summaries = products_service.get_summaries(session, ctx, product_ids)
    for product_id in product_ids:
        summary = summaries.get(product_id)
        if summary is None:
            raise NotFoundError("Article introuvable.", details={"product_id": str(product_id)})
        if not summary.is_stock_tracked:
            raise ProductNotStockTrackedError(details={"product_id": str(product_id)})

    transfer = StockTransferRepository(session, ctx).add(
        StockTransfer(
            company_id=ctx.company_id,
            from_location_id=origin.id,
            to_location_id=target.id,
            note=payload.note,
            created_by=ctx.user_id,
        )
    )
    session.flush()

    stock_repository = ProductStockRepository(session, ctx)
    places = LocationStockRepository(session, ctx)
    lines_repository = StockTransferLineRepository(session, ctx)
    movements = InventoryMovementRepository(session, ctx)
    written: dict[UUID, TransferLineRead] = {}
    for line in sorted(payload.lines, key=lambda item: str(item.product_id)):
        stock_repository.get_for_update(line.product_id)
        available = places.qty(line.product_id, origin.id)
        if line.qty > available:
            unit = summaries[line.product_id].unit
            raise InsufficientStockAtLocationError(
                (
                    f"Il n'y en a plus {_place(origin)}."
                    if available <= 0
                    else f"Il n'en reste que {qty_with_unit(available, unit)} {_place(origin)}."
                ),
                details={
                    "product_id": str(line.product_id),
                    "location_id": str(origin.id),
                    "requested": str(line.qty),
                    "available": str(available),
                },
            )
        # Entiers pour ce qui se compte (ADR 0150) ; vider un ancien reste décimal du lieu
        # de départ reste permis.
        units.assert_fits(
            summaries[line.product_id].unit,
            line.qty,
            product_id=line.product_id,
            settles=is_whole(available - line.qty),
        )
        transfer_line = lines_repository.add(
            StockTransferLine(
                company_id=ctx.company_id,
                transfer_id=transfer.id,
                product_id=line.product_id,
                qty=line.qty,
            )
        )
        session.flush()
        details = {
            "product_id": str(line.product_id),
            "location_id": str(origin.id),
            "requested": str(line.qty),
            "available": str(available),
        }
        for kind, location, delta in (
            ("transfer_out", origin, -line.qty),
            ("transfer_in", target, line.qty),
        ):
            movement = movements.add(
                InventoryMovement(
                    company_id=ctx.company_id,
                    product_id=line.product_id,
                    type=kind,
                    qty_delta=delta,
                    # Timbré au coût moyen par `t20_inv_apply` : un déplacement.
                    unit_cost=Decimal("0"),
                    ref_type=TRANSFER_LINE_REF,
                    ref_id=transfer_line.id,
                    location_id=location.id,
                    note=payload.note,
                    created_by=ctx.user_id,
                )
            )
            _flush(session, movement, details=details)
        _emit_stock_updated(session, ctx, movement, transfer=True)
        written[line.product_id] = TransferLineRead(
            product_id=line.product_id,
            qty=line.qty,
            from_qty_after=places.qty(line.product_id, origin.id),
            to_qty_after=places.qty(line.product_id, target.id),
        )

    session.refresh(transfer)
    lines = [written[line.product_id] for line in payload.lines]
    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="stock_transfers",
        entity_id=transfer.id,
        after={
            "from_location_id": str(origin.id),
            "to_location_id": str(target.id),
            "note": payload.note,
            "lines": [{"product_id": str(line.product_id), "qty": str(line.qty)} for line in lines],
        },
        ip_address=ip_address,
    )
    return TransferRead(
        id=transfer.id,
        from_location_id=origin.id,
        to_location_id=target.id,
        note=transfer.note,
        created_by=transfer.created_by,
        created_at=transfer.created_at,
        lines=lines,
    )


def _transfer_reads(
    session: Session, ctx: TenantContext, transfers: Sequence[StockTransfer]
) -> list[TransferRead]:
    """Les transferts avec leurs lignes, le nom des articles et de qui a transféré."""
    lines = StockTransferLineRepository(session, ctx).for_transfers([t.id for t in transfers])
    product_ids = list({line.product_id for group in lines.values() for line in group})
    products = products_service.get_summaries(session, ctx, product_ids, include_deleted=True)
    people = users_service.names_by_id(
        session, ctx, [t.created_by for t in transfers if t.created_by is not None]
    )

    def line_read(line: StockTransferLine) -> TransferLineRead:
        product = products.get(line.product_id)
        return TransferLineRead(
            product_id=line.product_id,
            qty=line.qty,
            product_name=None if product is None else product.name,
            unit=None if product is None else product.unit,
        )

    return [
        TransferRead(
            id=transfer.id,
            from_location_id=transfer.from_location_id,
            to_location_id=transfer.to_location_id,
            note=transfer.note,
            created_by=transfer.created_by,
            created_by_name=(
                None if transfer.created_by is None else people.get(transfer.created_by)
            ),
            created_at=transfer.created_at,
            lines=[
                line_read(line)
                for line in sorted(lines.get(transfer.id, []), key=lambda item: str(item.id))
            ],
        )
        for transfer in transfers
    ]


def list_transfers(
    session: Session, ctx: TenantContext, *, page: int, page_size: int
) -> TransferPage:
    """Historique des transferts, du plus récent au plus ancien (qui, quand, quoi)."""
    repository = StockTransferRepository(session, ctx)
    transfers = repository.page(page=page, page_size=page_size)
    return TransferPage(
        items=_transfer_reads(session, ctx, transfers),
        page=page,
        page_size=page_size,
        total=repository.count(),
    )


#: Au-delà, l'historique exporté demande une période plus courte (ADR 0149).
MAX_EXPORTED_TRANSFERS = 5000


class TooManyTransfersError(BusinessRuleError):
    code = "too_many_transfers"
    default_message = "Trop de transferts sur cette période : choisissez une période plus courte."


def transfers_between(
    session: Session, ctx: TenantContext, *, since: datetime, until: datetime
) -> list[TransferRead]:
    """Transferts faits de `since` à `until` inclus, du plus ancien au plus récent (exports)."""
    repository = StockTransferRepository(session, ctx)
    count = repository.count_between(since, until)
    if count > MAX_EXPORTED_TRANSFERS:
        raise TooManyTransfersError(details={"rows": count, "limit": MAX_EXPORTED_TRANSFERS})
    return _transfer_reads(
        session, ctx, repository.between(since, until, limit=MAX_EXPORTED_TRANSFERS)
    )


def locations_by_id(session: Session, ctx: TenantContext) -> dict[UUID, StockLocation]:
    """Les lieux de la boutique, ouverts ou fermés, par identifiant."""
    return {location.id: location for location in StockLocationRepository(session, ctx).all()}


def place_label(location: StockLocation) -> str:
    """Le lieu en mots affichés : « En boutique » ou « Au dépôt » (amendement 1)."""
    return "En boutique" if location.kind == STORE else "Au dépôt"


def usable_reserve(session: Session, ctx: TenantContext) -> StockLocation | None:
    """La Réserve, si l'on peut y faire entrer du stock : ouverte, et l'offre Business."""
    reserve = reserve_location(session, ctx)
    if reserve is None or not reserve.is_active or not _has_locations_feature(session):
        return None
    return reserve


def lookalikes(
    session: Session, ctx: TenantContext, *, name: str | None, barcode: str | None
) -> LookalikeList:
    """Articles qui ressemblent à celui qu'on va créer, avec leur stock par lieu (ADR 0149)."""
    found = products_service.lookalikes(session, ctx, name=name, barcode=barcode)
    if not found:
        return LookalikeList(items=[])
    lines, _ = get_stock(
        session, ctx, page=1, page_size=MAX_PAGE_SIZE, product_ids=[p.id for p in found]
    )
    stock = {line.product_id: line for line in lines}
    code = (barcode or "").strip()
    items = []
    for product in found:
        line = stock.get(product.id)
        items.append(
            LookalikeProduct(
                product_id=product.id,
                name=product.name,
                description=product.description,
                unit=product.unit,
                is_stock_tracked=product.is_stock_tracked,
                same_barcode=bool(code) and product.barcode == code,
                qty_on_hand=line.qty_on_hand if line is not None else Decimal("0"),
                locations=line.locations if line is not None else [],
            )
        )
    return LookalikeList(items=items)


# ------------------------------------------------- inventaire physique (ADR 0157)


class CountPoint(NamedTuple):
    """Un article, dans un lieu, à une heure : ce que le registre y disait."""

    product_id: UUID
    location_id: UUID
    at: datetime


class CountCorrection(NamedTuple):
    """L'écart d'une ligne d'inventaire, à écrire tel quel."""

    line_id: UUID
    product_id: UUID
    location_id: UUID
    gap: Decimal


class CountMovement(NamedTuple):
    """La correction écrite pour une ligne : sa quantité et son coût (réservé)."""

    qty_delta: Decimal
    unit_cost: Decimal | None


def assert_place_usable(session: Session, location: StockLocation) -> None:
    """Compter au dépôt demande un dépôt ouvert et l'offre qui le donne (ADR 0148)."""
    _assert_usable(session, location, entering=True)


def quantities_at(
    session: Session, ctx: TenantContext, points: Sequence[CountPoint]
) -> dict[CountPoint, Decimal]:
    """Stock d'un lieu à une heure : ce qu'il y a maintenant, moins ce qui a bougé depuis.

    Une correction « erreur de comptage » faite depuis n'est pas un mouvement de
    marchandise : elle corrige le registre, elle compte donc à toute heure (ADR 0157).
    """
    if not points:
        return {}
    product_ids = sorted({point.product_id for point in points}, key=str)
    current = LocationStockRepository(session, ctx).by_product(product_ids)
    moves: dict[tuple[UUID, UUID], list[tuple[datetime, Decimal]]] = {}
    for product_id, location_id, occurred_at, delta in InventoryMovementRepository(
        session, ctx
    ).goods_moved_since(product_ids, min(point.at for point in points)):
        moves.setdefault((product_id, location_id), []).append((occurred_at, delta))
    return {
        point: current.get(point.product_id, {}).get(point.location_id, Decimal("0"))
        - sum(
            (
                delta
                for occurred_at, delta in moves.get((point.product_id, point.location_id), [])
                if occurred_at > point.at
            ),
            Decimal("0"),
        )
        for point in points
    }


def quantities_now(
    session: Session, ctx: TenantContext, product_ids: Sequence[UUID]
) -> dict[UUID, dict[UUID, Decimal]]:
    """Stock actuel de chaque article, par lieu."""
    return LocationStockRepository(session, ctx).by_product(product_ids)


def lock_products(session: Session, ctx: TenantContext, product_ids: Sequence[UUID]) -> None:
    """Verrouille des articles dans l'ordre des ventes et des livraisons (`product_id`)."""
    stocks = ProductStockRepository(session, ctx)
    for product_id in sorted(set(product_ids), key=str):
        stocks.get_for_update(product_id)


def known_unit_costs(
    session: Session, ctx: TenantContext, product_ids: Sequence[UUID]
) -> dict[UUID, Decimal]:
    """Coût moyen des articles dont le prix d'achat est connu. Un coût : `costs:read`."""
    return {
        product_id: stock.avg_cost
        for product_id, stock in ProductStockRepository(session, ctx).many(product_ids).items()
        if stock.avg_cost > 0 and not stock.cost_pending
    }


def count_movements(
    session: Session, ctx: TenantContext, line_ids: Sequence[UUID]
) -> dict[UUID, CountMovement]:
    """Corrections écrites pour des lignes d'inventaire ; coût `None` s'il est inconnu."""
    movements = InventoryMovementRepository(session, ctx).for_references(COUNT_LINE_REF, line_ids)
    return {
        movement.ref_id: CountMovement(
            movement.qty_delta, None if movement.cost_unknown else movement.unit_cost
        )
        for movement in movements
        if movement.ref_id is not None
    }


def apply_count(
    session: Session, ctx: TenantContext, corrections: Sequence[CountCorrection], *, note: str
) -> None:
    """Écrit les écarts d'un inventaire : des corrections ordinaires, raison « erreur de
    comptage », dans la transaction de l'appelant, qui tient les verrous et l'audit.

    Le coût suit l'ADR 0016 (surplus au coût moyen courant, inconnu si l'article attend son
    prix, ADR 0138) ; un manque est timbré par la base.
    """
    stocks = ProductStockRepository(session, ctx)
    movements = InventoryMovementRepository(session, ctx)
    for item in sorted(corrections, key=lambda c: (str(c.product_id), str(c.location_id))):
        current = stocks.get(item.product_id)
        if current is not None:
            session.refresh(current)
        known = current is not None and current.avg_cost > 0 and not current.cost_pending
        surplus = item.gap > 0
        movement = movements.add(
            InventoryMovement(
                company_id=ctx.company_id,
                product_id=item.product_id,
                type="adjustment",
                qty_delta=item.gap,
                unit_cost=(
                    current.avg_cost if surplus and known and current is not None else Decimal("0")
                ),
                cost_unknown=surplus and not known,
                ref_type=COUNT_LINE_REF,
                ref_id=item.line_id,
                reason_code="count_error",
                location_id=item.location_id,
                note=note,
                created_by=ctx.user_id,
            )
        )
        _flush(
            session,
            movement,
            details={
                "product_id": str(item.product_id),
                "location_id": str(item.location_id),
                "ref_type": COUNT_LINE_REF,
            },
        )
        _emit_stock_updated(session, ctx, movement)
