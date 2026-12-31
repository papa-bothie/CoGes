"""Façade de services du module Stockcounts : l'inventaire physique (ADR 0157).

Règle des écarts : **écart = compté − stock du lieu à l'heure du comptage**. Tant que
l'inventaire est ouvert, ce stock se relit dans le journal (`inventory.quantities_at`) ;
la validation le fige. Une vente faite avant, pendant ou après le comptage d'une ligne ne
crée donc aucun écart.

Compter ne touche jamais au stock. Valider écrit, en une transaction, une correction
ordinaire par écart (`inventory.apply_count`) ; la base garantit qu'il y en a exactement
une par écart et qu'un inventaire fermé ne bouge plus (révision 0065).

Le module est au-dessus du stock et des exports : il lit Products, Categories, Inventory,
Companies et Users par leurs façades, et rien ne dépend de lui.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, NamedTuple
from uuid import UUID, uuid4

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import costs, units
from app.core.audit import AuditAction, audit_critical
from app.core.codes import next_document_number, scanned_code_candidates
from app.core.errors import (
    BusinessRuleError,
    NotFoundError,
    ValidationFailedError,
    constraint_name,
    sqlstate,
)
from app.core.money import amount, quantity
from app.core.search import fold_text
from app.core.tenancy import TenantContext
from app.modules.analytics import reports
from app.modules.categories import service as categories_service
from app.modules.importexport import tabular
from app.modules.importexport.importers import AmbiguousNumberError, number_text
from app.modules.inventory import service as inventory_service
from app.modules.products import service as products_service
from app.modules.products.schemas import ProductSummary
from app.modules.stockcounts import documents
from app.modules.stockcounts.models import StockCount, StockCountLine
from app.modules.stockcounts.repository import (
    StockCountEntryRepository,
    StockCountLineRepository,
    StockCountRepository,
)
from app.modules.stockcounts.schemas import (
    MAX_QTY,
    CountImportError,
    CountImportReport,
    CountImportRow,
    LineFilter,
    LineSort,
    Place,
    StockCountCreate,
    StockCountEntryCreate,
    StockCountEntryList,
    StockCountEntryRead,
    StockCountLinePage,
    StockCountLineRead,
    StockCountPage,
    StockCountRead,
    StockCountTotals,
    StockCountValidate,
)
from app.modules.users import service as users_service

DOCUMENT_TYPE = "stock_count"
#: Une heure tapée à la minute, ou l'horloge d'un téléphone : on la ramène dans l'inventaire.
CLOCK_TOLERANCE = timedelta(minutes=5)
MAX_IMPORT_ROWS = 10_000
MAX_REMARK = 200
_ZERO = Decimal("0")

# --------------------------------------------------------------- erreurs métier


class StockCountAlreadyOpenError(BusinessRuleError):
    code = "stock_count_already_open"
    default_message = "Un inventaire est déjà ouvert pour ce lieu : terminez-le d'abord."


class StockCountClosedError(BusinessRuleError):
    code = "stock_count_closed"
    default_message = "Cet inventaire est terminé : il ne se modifie plus."


class StockCountNothingToCountError(BusinessRuleError):
    code = "stock_count_nothing_to_count"
    default_message = "Aucun article à compter dans cette sélection."


class StockCountEmptyError(BusinessRuleError):
    code = "stock_count_empty"
    default_message = "Comptez au moins un article avant de valider."


class StockCountNotValidatedError(BusinessRuleError):
    code = "stock_count_not_validated"
    default_message = "Le rapport est prêt une fois l'inventaire validé."


class ProductOutsideCountError(BusinessRuleError):
    code = "product_outside_count"
    default_message = "Cet article n'est pas dans les catégories de cet inventaire."


class RecountNeededError(BusinessRuleError):
    code = "stock_count_recount_needed"
    default_message = "Le stock a trop bougé depuis le comptage : recomptez ces articles."


class CountTimeError(ValidationFailedError):
    code = "invalid_count_time"
    default_message = (
        "L'heure du comptage doit être entre l'ouverture de l'inventaire et maintenant."
    )


class CountPlaceRequiredError(ValidationFailedError):
    code = "count_place_required"
    default_message = "Dites si vous comptez en boutique ou au dépôt."


class CountFileUnreadableError(ValidationFailedError):
    code = "import_file_unreadable"
    default_message = "Le fichier est illisible : envoyez la feuille de comptage remplie."


class CountImportInvalidError(ValidationFailedError):
    """Au moins une ligne est refusée : rien n'a été enregistré."""

    code = "count_import_invalid"
    default_message = "La feuille contient des erreurs : rien n'a été enregistré."


_CLOSED = "CG077"
_OPEN_INDEXES = frozenset({"stock_counts_one_open_store", "stock_counts_one_open_reserve"})


def _flush(session: Session) -> None:
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        if constraint_name(exc) in _OPEN_INDEXES:
            raise StockCountAlreadyOpenError from exc
        if sqlstate(exc) == _CLOSED:
            raise StockCountClosedError from exc
        raise


# ------------------------------------------------------------------- lectures


def get_count(session: Session, ctx: TenantContext, count_id: UUID) -> StockCount:
    count = StockCountRepository(session, ctx).get(count_id)
    if count is None:
        raise NotFoundError("Inventaire introuvable.")
    return count


def _open_count(
    session: Session, ctx: TenantContext, count_id: UUID, *, lock: bool = False
) -> StockCount:
    repository = StockCountRepository(session, ctx)
    count = repository.get_for_update(count_id) if lock else repository.get(count_id)
    if count is None:
        raise NotFoundError("Inventaire introuvable.")
    if count.status != "open":
        raise StockCountClosedError(details={"status": count.status})
    return count


def _places(count: StockCount) -> dict[UUID, Place]:
    places: dict[UUID, Place] = {}
    if count.store_location_id is not None:
        places[count.store_location_id] = "store"
    if count.reserve_location_id is not None:
        places[count.reserve_location_id] = "reserve"
    return places


def _reads(
    session: Session, ctx: TenantContext, counts: Sequence[StockCount]
) -> list[StockCountRead]:
    progress = StockCountLineRepository(session, ctx).progress([count.id for count in counts])
    people = users_service.names_by_id(
        session,
        ctx,
        [user for count in counts for user in (count.opened_by, count.closed_by) if user],
    )
    categories = categories_service.get_names(
        session, ctx, [category for count in counts for category in count.category_ids]
    )
    reads = []
    for count in counts:
        places = _places(count)
        total, counted = progress.get(count.id, (0, 0))
        reads.append(
            StockCountRead(
                id=count.id,
                count_no=count.count_no,
                place="both" if len(places) == 2 else next(iter(places.values())),
                status=count.status,
                category_ids=count.category_ids,
                category_names=sorted(
                    (categories[key] for key in count.category_ids if key in categories),
                    key=fold_text,
                ),
                print_expected=count.print_expected,
                opened_at=count.opened_at,
                opened_by_name=people.get(count.opened_by, ""),
                closed_at=count.closed_at,
                closed_by_name=None if count.closed_by is None else people.get(count.closed_by),
                line_count=total,
                counted_count=counted,
            )
        )
    return reads


def read(session: Session, ctx: TenantContext, count: StockCount) -> StockCountRead:
    return _reads(session, ctx, [count])[0]


def list_counts(
    session: Session, ctx: TenantContext, *, page: int, page_size: int
) -> StockCountPage:
    repository = StockCountRepository(session, ctx)
    return StockCountPage(
        items=_reads(session, ctx, repository.recent(page=page, page_size=page_size)),
        page=page,
        page_size=page_size,
        total=repository.count(),
    )


def _expected(
    session: Session, ctx: TenantContext, count: StockCount, lines: Sequence[StockCountLine]
) -> dict[UUID, Decimal]:
    """Stock du registre par ligne : à l'heure du comptage, ou maintenant si non compté.
    Une fois l'inventaire fermé, une ligne validée garde la valeur figée."""
    found = {line.id: line.expected_qty for line in lines if line.expected_qty is not None}
    pending = [line for line in lines if line.id not in found]
    if not pending:
        return found
    now = StockCountRepository(session, ctx).db_now()
    points = {
        line.id: inventory_service.CountPoint(
            line.product_id, line.location_id, line.counted_at or count.closed_at or now
        )
        for line in pending
    }
    quantities = inventory_service.quantities_at(session, ctx, list(points.values()))
    return found | {line_id: quantities[point] for line_id, point in points.items()}


def _line_reads(
    session: Session, ctx: TenantContext, count: StockCount
) -> tuple[list[StockCountLineRead], StockCountTotals]:
    """Toutes les lignes, par lieu, catégorie puis nom, avec écarts et valeurs, et leurs
    totaux. Le router masque les valeurs (`costs:read`)."""
    lines = StockCountLineRepository(session, ctx).for_count(count.id)
    product_ids = list({line.product_id for line in lines})
    products = products_service.get_summaries(session, ctx, product_ids, include_deleted=True)
    paths = categories_service.paths_by_id(session, ctx)
    people = users_service.names_by_id(
        session, ctx, list({line.counted_by for line in lines if line.counted_by})
    )
    expected = _expected(session, ctx, count, lines)
    unit_costs = (
        inventory_service.known_unit_costs(session, ctx, product_ids)
        if count.status == "open"
        else {}
    )
    written = (
        inventory_service.count_movements(session, ctx, [line.id for line in lines])
        if count.status == "validated"
        else {}
    )
    places = _places(count)

    def value_of(line: StockCountLine, gap: Decimal | None) -> Decimal | None:
        if gap is None:
            return None
        if gap == 0:
            return amount(_ZERO)
        movement = written.get(line.id)
        cost = movement.unit_cost if movement else unit_costs.get(line.product_id)
        return None if cost is None else amount(gap * cost)

    reads: list[StockCountLineRead] = []
    for line in lines:
        product = products[line.product_id]
        gap = None if line.counted_qty is None else line.counted_qty - expected[line.id]
        reads.append(
            StockCountLineRead(
                id=line.id,
                product_id=line.product_id,
                product_name=product.name,
                sku=product.sku,
                barcode=product.barcode,
                unit=product.unit,
                photo=product.photo,
                category_id=product.category_id,
                category_name=(
                    None if product.category_id is None else paths.get(product.category_id)
                ),
                place=places[line.location_id],
                expected_qty=expected[line.id],
                counted_qty=line.counted_qty,
                gap=gap,
                gap_value=value_of(line, gap),
                counted_at=line.counted_at,
                counted_by_name=(None if line.counted_by is None else people.get(line.counted_by)),
                remark=line.remark,
                zeroed=line.zeroed,
            )
        )
    reads.sort(
        key=lambda item: (
            item.place != "store",
            item.category_name is None,
            fold_text(item.category_name or ""),
            fold_text(item.product_name),
            item.sku,
        )
    )
    return reads, _totals(reads)


def _totals(lines: Sequence[StockCountLineRead]) -> StockCountTotals:
    gaps = [line for line in lines if line.gap]
    values = [line.gap_value for line in gaps if line.gap_value is not None]
    return StockCountTotals(
        gap_count=len(gaps),
        missing_count=sum(1 for line in gaps if line.gap is not None and line.gap < 0),
        surplus_count=sum(1 for line in gaps if line.gap is not None and line.gap > 0),
        missing_value=-sum((value for value in values if value < 0), _ZERO),
        surplus_value=sum((value for value in values if value > 0), _ZERO),
        unvalued_count=len(gaps) - len(values),
    )


def list_lines(
    session: Session,
    ctx: TenantContext,
    count_id: UUID,
    *,
    page: int,
    page_size: int,
    show: LineFilter = "all",
    sort: LineSort = "name",
    place: Place | None = None,
    category_id: UUID | None = None,
    product_id: UUID | None = None,
    search: str | None = None,
) -> StockCountLinePage:
    """« Attendu · Compté · Écart ». `gap_value` : du plus gros écart au plus petit, par
    valeur pour qui voit les coûts, par quantité sinon (l'ordre trahirait le coût)."""
    count = get_count(session, ctx, count_id)
    lines, totals = _line_reads(session, ctx, count)
    words = fold_text(search).split() if search else []
    codes = set(scanned_code_candidates(search) or ()) if search else set()
    category_ids = None if category_id is None else _with_children(session, ctx, [category_id])

    def kept(line: StockCountLineRead) -> bool:
        if show == "gap" and not line.gap:
            return False
        if show == "uncounted" and line.counted_qty is not None:
            return False
        if show == "counted" and line.counted_qty is None:
            return False
        if place is not None and line.place != place:
            return False
        if product_id is not None and line.product_id != product_id:
            return False
        if category_ids is not None and line.category_id not in category_ids:
            return False
        if words:
            text = fold_text(f"{line.product_name} {line.sku}")
            return line.barcode in codes or all(word in text for word in words)
        return True

    shown = [line for line in lines if kept(line)]
    if sort == "gap_value":
        by_value = costs.can_see_costs(ctx)

        def weight(line: StockCountLineRead) -> tuple[bool, Decimal, Decimal]:
            size = abs(line.gap or _ZERO)
            value = abs(line.gap_value or _ZERO) if by_value else _ZERO
            return (not line.gap, -value, -size)

        shown.sort(key=weight)
    return StockCountLinePage(
        items=shown[(page - 1) * page_size : page * page_size],
        page=page,
        page_size=page_size,
        total=len(shown),
        totals=totals,
    )


def list_entries(
    session: Session, ctx: TenantContext, count_id: UUID, line_id: UUID
) -> StockCountEntryList:
    """Les saisies d'une ligne, de la dernière à la première : qui, quand, combien."""
    get_count(session, ctx, count_id)
    line = StockCountLineRepository(session, ctx).get(line_id)
    if line is None or line.count_id != count_id:
        raise NotFoundError("Ligne d'inventaire introuvable.")
    entries = StockCountEntryRepository(session, ctx).for_line(line_id)
    people = users_service.names_by_id(session, ctx, list({entry.created_by for entry in entries}))
    return StockCountEntryList(
        items=[
            StockCountEntryRead(
                id=entry.id,
                qty=entry.qty,
                counted_at=entry.counted_at,
                created_at=entry.created_at,
                source=entry.source,
                remark=entry.remark,
                by_name=people.get(entry.created_by, ""),
            )
            for entry in entries
        ]
    )


# ------------------------------------------------------------------- ouvrir


def _with_children(session: Session, ctx: TenantContext, chosen: Sequence[UUID]) -> set[UUID]:
    """Des catégories et leurs sous-catégories (le chemin commence par celui du parent)."""
    paths = categories_service.paths_by_id(session, ctx)
    kept: set[UUID] = set()
    for category_id in chosen:
        if category_id not in paths:
            raise NotFoundError("Catégorie introuvable.", details={"category_id": str(category_id)})
        prefix = paths[category_id] + categories_service.PATH_SEPARATOR
        kept |= {category_id} | {key for key, path in paths.items() if path.startswith(prefix)}
    return kept


def open_count(
    session: Session,
    ctx: TenantContext,
    payload: StockCountCreate,
    *,
    ip_address: str | None = None,
) -> StockCount:
    """Ouvre un inventaire et liste ses articles : tous ceux suivis en stock de l'étendue,
    même à 0. Un seul ouvert par lieu, garanti par la base."""
    store_id = reserve_id = None
    if payload.place in ("store", "both"):
        store_id = inventory_service.store_location(session, ctx).id
    if payload.place in ("reserve", "both"):
        reserve = inventory_service.reserve_location(session, ctx)
        if reserve is None:
            raise inventory_service.LocationUnavailableError("Votre dépôt n'est pas activé.")
        inventory_service.assert_place_usable(session, reserve)
        reserve_id = reserve.id
    scope = _with_children(session, ctx, payload.category_ids) if payload.category_ids else set()
    products = [
        product
        for product in products_service.active_summaries(session, ctx).values()
        if product.is_stock_tracked and (not scope or product.category_id in scope)
    ]
    if not products:
        raise StockCountNothingToCountError

    count = StockCountRepository(session, ctx).add(
        StockCount(
            id=uuid4(),
            company_id=ctx.company_id,
            count_no=next_document_number(session, ctx, DOCUMENT_TYPE),
            store_location_id=store_id,
            reserve_location_id=reserve_id,
            category_ids=sorted(scope, key=str),
            print_expected=payload.print_expected,
            opened_by=ctx.user_id,
        )
    )
    _flush(session)
    session.refresh(count)
    StockCountLineRepository(session, ctx).add_many(
        [
            {"id": uuid4(), "count_id": count.id, "product_id": product.id, "location_id": place}
            for place in _places(count)
            for product in products
        ]
    )
    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="stock_counts",
        entity_id=count.id,
        after={
            "count_no": count.count_no,
            "place": payload.place,
            "category_ids": [str(key) for key in count.category_ids],
            "lines": len(products) * len(_places(count)),
        },
        ip_address=ip_address,
    )
    return count


# ------------------------------------------------------------------- compter


def _count_time(count: StockCount, asked: datetime | None, now: datetime) -> datetime:
    """L'heure du comptage, ramenée dans l'inventaire à quelques minutes près."""
    if asked is None:
        return now
    if now < asked <= now + CLOCK_TOLERANCE:
        return now
    if count.opened_at - CLOCK_TOLERANCE <= asked < count.opened_at:
        return count.opened_at
    if not count.opened_at <= asked <= now:
        raise CountTimeError(details={"opened_at": count.opened_at.isoformat()})
    return asked


def _countable(product: ProductSummary | None) -> bool:
    return product is not None and product.is_stock_tracked


def record_entry(
    session: Session, ctx: TenantContext, count_id: UUID, payload: StockCountEntryCreate
) -> StockCountLineRead:
    """Une quantité comptée. La dernière saisie enregistrée remplace, l'historique reste.

    Un article créé depuis l'ouverture s'ajoute s'il est dans l'étendue.
    """
    count = _open_count(session, ctx, count_id)
    places = {place: location_id for location_id, place in _places(count).items()}
    if payload.place is None and len(places) > 1:
        raise CountPlaceRequiredError
    place = payload.place or next(iter(places))
    if place not in places:
        raise CountPlaceRequiredError("Cet inventaire ne porte pas sur ce lieu.")

    product = products_service.get_summaries(session, ctx, [payload.product_id]).get(
        payload.product_id
    )
    if product is None:
        raise NotFoundError("Article introuvable.")
    if not product.is_stock_tracked:
        raise inventory_service.ProductNotStockTrackedError
    if payload.qty is not None:
        units.assert_fits(product.unit, payload.qty, product_id=product.id)

    lines = StockCountLineRepository(session, ctx)
    line = lines.find(count.id, product.id, places[place])
    if line is None:
        if count.category_ids and product.category_id not in count.category_ids:
            raise ProductOutsideCountError(details={"product_id": str(product.id)})
        line = lines.ensure(count.id, product.id, places[place])
    now = StockCountRepository(session, ctx).db_now()
    _write_entries(
        session,
        ctx,
        [
            {
                "line_id": line.id,
                "qty": payload.qty,
                "counted_at": _count_time(count, payload.counted_at, now),
                "source": "manual",
                "remark": payload.remark or None,
            }
        ],
    )
    reads, _ = _line_reads(session, ctx, count)
    return next(item for item in reads if item.id == line.id)


def _write_entries(session: Session, ctx: TenantContext, rows: list[dict[str, Any]]) -> None:
    """Écrit des saisies, dans l'ordre des lignes : deux feuilles ne s'attendent pas en croix."""
    try:
        StockCountEntryRepository(session, ctx).add_many(
            [
                {"id": uuid4(), "created_by": ctx.user_id, **row}
                for row in sorted(rows, key=lambda row: str(row["line_id"]))
            ]
        )
    except DBAPIError as exc:
        if sqlstate(exc) == _CLOSED:
            raise StockCountClosedError from exc
        raise


# ------------------------------------------------------------------- importer


class _SheetRow(NamedTuple):
    number: int
    line: StockCountLineRead
    qty: Decimal
    remark: str | None


def _parse_sheet(
    table: tabular.Table, lines: dict[UUID, StockCountLineRead], products: dict[UUID, Any]
) -> tuple[list[_SheetRow], int, list[CountImportError]]:
    """Lignes comptées, nombre de lignes vides, erreurs. Une case « Compté » vide : article
    pas compté, laissé tel quel."""
    counted_key = tabular.normalise_header(documents.COUNTED_HEADER)
    remark_key = tabular.normalise_header(documents.REMARK_HEADER)
    id_key = tabular.normalise_header(documents.ID_HEADER)
    errors = [
        CountImportError(
            row=1,
            column=header,
            code="missing_column",
            message=f"Colonne « {header} » absente : repartez de la feuille de cet inventaire.",
        )
        for header, key in ((documents.COUNTED_HEADER, counted_key), (documents.ID_HEADER, id_key))
        if key not in table.headers
    ]
    if errors:
        return [], 0, errors

    rows: list[_SheetRow] = []
    seen: dict[UUID, int] = {}
    blank = 0
    for row in table.rows:

        def refuse(column: str, code: str, message: str, number: int = row.number) -> None:
            errors.append(CountImportError(row=number, column=column, code=code, message=message))

        raw = row.cells.get(counted_key, "").strip()
        if not raw:
            blank += 1
            continue
        try:
            line = lines.get(UUID(row.cells.get(id_key, "").strip()))
        except ValueError:
            line = None
        if line is None:
            refuse(
                documents.ID_HEADER, "unknown_line", "Cette ligne n'est pas dans cet inventaire."
            )
            continue
        if line.id in seen:
            refuse(
                documents.ID_HEADER,
                "duplicate_line",
                f"« {line.product_name} » est déjà compté à la ligne {seen[line.id]}.",
            )
            continue
        seen[line.id] = row.number
        if not _countable(products.get(line.product_id)):
            refuse(
                documents.ID_HEADER,
                "unknown_line",
                f"« {line.product_name} » n'est plus suivi en stock.",
            )
            continue
        try:
            qty = quantity(number_text(raw))
        except AmbiguousNumberError as exc:
            refuse(documents.COUNTED_HEADER, "ambiguous_number", str(exc))
            continue
        except ValueError:
            refuse(documents.COUNTED_HEADER, "invalid_qty", f"« {raw} » n'est pas une quantité.")
            continue
        if not 0 <= qty <= MAX_QTY:
            refuse(documents.COUNTED_HEADER, "invalid_qty", "La quantité doit être 0 ou plus.")
            continue
        if not units.accepts(line.unit, qty):
            refuse(
                documents.COUNTED_HEADER, "whole_quantity_required", units.whole_message(line.unit)
            )
            continue
        remark = row.cells.get(remark_key, "").strip() or None
        if remark is not None and len(remark) > MAX_REMARK:
            refuse(
                documents.REMARK_HEADER,
                "remark_too_long",
                f"La remarque compte au plus {MAX_REMARK} caractères.",
            )
            continue
        rows.append(_SheetRow(row.number, line, qty, remark))
    return rows, blank, errors


def import_file(
    session: Session,
    ctx: TenantContext,
    count_id: UUID,
    content: bytes,
    *,
    counted_at: datetime | None,
    dry_run: bool,
) -> CountImportReport:
    """Relit la feuille remplie : tout ou rien. `dry_run` rend l'aperçu sans rien écrire."""
    count = _open_count(session, ctx, count_id)
    now = StockCountRepository(session, ctx).db_now()
    moment = _count_time(count, counted_at, now)
    try:
        table = tabular.read_table(content, max_rows=MAX_IMPORT_ROWS)
    except tabular.UnreadableFileError as exc:
        raise CountFileUnreadableError(str(exc)) from exc
    if len(table.rows) > MAX_IMPORT_ROWS:
        raise CountFileUnreadableError(f"Une feuille compte au plus {MAX_IMPORT_ROWS} lignes.")

    reads, _ = _line_reads(session, ctx, count)
    lines = {line.id: line for line in reads}
    products = products_service.get_summaries(
        session, ctx, list({line.product_id for line in reads})
    )
    rows, blank, errors = _parse_sheet(table, lines, products)
    if not rows and not errors:
        errors.append(
            CountImportError(
                row=1,
                column=documents.COUNTED_HEADER,
                code="nothing_counted",
                message="Aucune quantité dans la colonne « Compté ».",
            )
        )
    locations = {place: location_id for location_id, place in _places(count).items()}
    points = {
        row.line.id: inventory_service.CountPoint(
            row.line.product_id, locations[row.line.place], moment
        )
        for row in rows
    }
    expected = inventory_service.quantities_at(session, ctx, list(points.values()))
    report = CountImportReport(
        dry_run=dry_run,
        counted_at=moment,
        rows=len(table.rows),
        counted=len(rows),
        blank=blank,
        lines=[
            CountImportRow(
                row=row.number,
                product_name=row.line.product_name,
                unit=row.line.unit,
                place=row.line.place,
                expected_qty=expected[points[row.line.id]],
                counted_qty=row.qty,
                gap=row.qty - expected[points[row.line.id]],
                replaces=row.line.counted_qty,
            )
            for row in rows
        ],
        errors=errors,
    )
    if dry_run:
        return report
    if errors:
        raise CountImportInvalidError(details=report.model_dump(mode="json"))
    _write_entries(
        session,
        ctx,
        [
            {
                "line_id": row.line.id,
                "qty": row.qty,
                "counted_at": moment,
                "source": "import",
                "remark": row.remark,
            }
            for row in rows
        ],
    )
    return report


# ------------------------------------------------------------------- terminer


def validate(
    session: Session,
    ctx: TenantContext,
    count_id: UUID,
    payload: StockCountValidate,
    *,
    ip_address: str | None = None,
) -> StockCount:
    """Valide les écarts en une transaction : tout, ou rien.

    Ordre : l'inventaire est verrouillé (plus aucune saisie), puis les articles dans
    l'ordre des ventes. Le stock attendu est figé, et chaque écart devient une correction
    « erreur de comptage ». Un écart que le stock actuel ne peut plus porter arrête tout,
    en nommant les articles à recompter.
    """
    count = _open_count(session, ctx, count_id, lock=True)
    repository = StockCountLineRepository(session, ctx)
    lines = repository.for_count(count.id)
    products = products_service.get_summaries(
        session, ctx, list({line.product_id for line in lines}), include_deleted=True
    )
    # Supprimé ou plus suivi depuis l'ouverture : il n'a plus de stock à corriger.
    alive = products_service.get_summaries(session, ctx, list(products))
    gone = {key for key in products if not _countable(alive.get(key))}
    if not any(line.counted_qty is not None and line.product_id not in gone for line in lines):
        raise StockCountEmptyError

    concerned = [
        line
        for line in lines
        if line.product_id not in gone and (line.counted_qty is not None or payload.zero_uncounted)
    ]
    inventory_service.lock_products(session, ctx, [line.product_id for line in concerned])

    now = StockCountRepository(session, ctx).db_now()
    uncounted = {line.id for line in concerned if line.counted_qty is None}
    entries: list[dict[str, Any]] = [
        {"line_id": key, "qty": _ZERO, "counted_at": now, "source": "zeroed", "remark": None}
        for key in uncounted
    ]
    entries += [
        {"line_id": line.id, "qty": None, "counted_at": now, "source": "manual", "remark": None}
        for line in lines
        if line.product_id in gone and line.counted_qty is not None
    ]
    _write_entries(session, ctx, entries)

    counted = [line for line in repository.for_count(count.id) if line.counted_qty is not None]
    expected = _expected(session, ctx, count, counted)
    current = inventory_service.quantities_now(
        session, ctx, list({line.product_id for line in counted})
    )
    places = _places(count)
    corrections: list[inventory_service.CountCorrection] = []
    blocked: list[dict[str, str]] = []
    for line in counted:
        assert line.counted_qty is not None
        gap = line.counted_qty - expected[line.id]
        line.expected_qty = expected[line.id]
        line.zeroed = line.id in uncounted
        if gap == 0:
            continue
        in_place = current.get(line.product_id, {}).get(line.location_id, _ZERO)
        if in_place + gap < 0:
            blocked.append(
                {
                    "line_id": str(line.id),
                    "product_id": str(line.product_id),
                    "name": products[line.product_id].name,
                    "place": places[line.location_id],
                }
            )
            continue
        corrections.append(
            inventory_service.CountCorrection(line.id, line.product_id, line.location_id, gap)
        )
    if blocked:
        blocked.sort(key=lambda item: fold_text(item["name"]))
        raise RecountNeededError(details={"products": blocked})
    _flush(session)

    inventory_service.apply_count(session, ctx, corrections, note=f"Inventaire {count.count_no}")
    _close(session, ctx, count, "validated")
    audit_critical(
        session,
        ctx,
        action=AuditAction.CONFIRM,
        entity_table="stock_counts",
        entity_id=count.id,
        before={"status": "open"},
        after={
            "status": "validated",
            "count_no": count.count_no,
            "counted": len(counted) - len(uncounted),
            "uncounted": len(lines) - len(counted) + len(uncounted),
            "zero_uncounted": payload.zero_uncounted,
            "gaps": [
                {
                    "product_id": str(item.product_id),
                    "location_id": str(item.location_id),
                    "qty_delta": str(item.gap),
                }
                for item in corrections
            ],
        },
        ip_address=ip_address,
    )
    return count


def _close(session: Session, ctx: TenantContext, count: StockCount, status: str) -> None:
    count.status = status
    count.closed_by = ctx.user_id
    count.closed_at = StockCountRepository(session, ctx).db_now()
    _flush(session)


def abandon(
    session: Session, ctx: TenantContext, count_id: UUID, *, ip_address: str | None = None
) -> StockCount:
    """Ferme l'inventaire sans toucher au stock. Permis aussi après un retour en Pro."""
    count = _open_count(session, ctx, count_id, lock=True)
    _close(session, ctx, count, "abandoned")
    audit_critical(
        session,
        ctx,
        action=AuditAction.CANCEL,
        entity_table="stock_counts",
        entity_id=count.id,
        before={"status": "open"},
        after={"status": "abandoned", "count_no": count.count_no},
        ip_address=ip_address,
    )
    return count


# ------------------------------------------------------------------- documents


@dataclass(frozen=True, slots=True)
class CountDocument:
    filename: str
    content: bytes


def sheet_pdf(session: Session, ctx: TenantContext, count_id: UUID) -> CountDocument:
    count = _open_count(session, ctx, count_id)
    detail = read(session, ctx, count)
    lines, _ = _line_reads(session, ctx, count)
    head = reports.masthead(session, ctx)
    return CountDocument(
        documents.filename("Feuille-de-comptage", detail, head, "pdf"),
        documents.sheet_pdf(detail, lines, head),
    )


def sheet_xlsx(session: Session, ctx: TenantContext, count_id: UUID) -> CountDocument:
    count = _open_count(session, ctx, count_id)
    detail = read(session, ctx, count)
    lines, _ = _line_reads(session, ctx, count)
    head = reports.masthead(session, ctx)
    return CountDocument(
        documents.filename("Feuille-de-comptage", detail, head, "xlsx"),
        documents.sheet_xlsx(detail, lines),
    )


def report_pdf(session: Session, ctx: TenantContext, count_id: UUID) -> CountDocument:
    """Le rapport d'un inventaire validé, refait à chaque demande depuis ce qui est figé."""
    count = get_count(session, ctx, count_id)
    if count.status != "validated":
        raise StockCountNotValidatedError
    detail = read(session, ctx, count)
    lines, totals = _line_reads(session, ctx, count)
    head = reports.masthead(session, ctx)
    return CountDocument(
        documents.filename("Rapport-inventaire", detail, head, "pdf"),
        documents.report_pdf(detail, lines, totals, head, costs=costs.can_see_costs(ctx)),
    )
