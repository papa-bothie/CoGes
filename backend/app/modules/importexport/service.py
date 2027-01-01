"""Import et export des référentiels et des ventes (module Import/Export, ADR 0041).

**Import** — tout ou rien, dans la transaction de la requête :

* chaque ligne est préparée (schémas des modules), puis écrite par la façade du module
  sous son propre `SAVEPOINT`. Une ligne refusée par la base ou par une règle métier
  est annulée seule et rapportée, et l'import **continue** : le rapport donne toutes
  les erreurs d'un coup, pas la première ;
* le tout est enveloppé dans un `SAVEPOINT` de fichier : en simulation (`dry_run`), ou
  dès qu'une erreur existe, il est annulé. Rien n'est écrit — ni référentiel, ni
  audit, ni événement. Sinon il est confirmé, et le COMMIT de la requête publie tout.

La simulation exécute donc **exactement** le chemin réel : un doublon en base, un
trigger, une contrainte y sont vus comme ils le seraient à l'import.

**Export** — les référentiels sont exportés dans la requête, bornés à
`MAX_SYNC_EXPORT_ROWS` ; les ventes d'une période sont un export volumineux, confié
au worker, qui écrit le fichier dans `export_files`, servi ensuite par l'API.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core import costs
from app.core.errors import (
    BusinessRuleError,
    CogesError,
    NotFoundError,
    PermissionDeniedError,
    ValidationFailedError,
)
from app.core.tenancy import TenantContext
from app.modules.analytics import service as analytics_service
from app.modules.categories import service as categories_service
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.importexport.importers import (
    IMPORTERS,
    WRITE_ERROR_COLUMNS,
    RowRejectedError,
    headers_for,
    initial_state,
)
from app.modules.importexport.models import ExportFile
from app.modules.importexport.repository import ExportFileRepository
from app.modules.importexport.schemas import (
    ExportFormat,
    ImportKind,
    ImportReport,
    ImportRowError,
    PdfExportCreate,
    ReferentialKind,
    SalesExportCreate,
    StockPlace,
)
from app.modules.importexport.tabular import (
    UnreadableFileError,
    read_table,
    write_csv,
    write_xlsx,
)
from app.modules.inventory import service as inventory_service
from app.modules.products import service as products_service
from app.modules.sales import service as sales_service
from app.modules.suppliers import service as suppliers_service

logger = logging.getLogger(__name__)

#: Lignes par fichier importé. Au-delà, la transaction dépasserait le budget de
#: durée d'une fonction Vercel ; un catalogue plus grand se découpe.
MAX_IMPORT_ROWS = 5000

#: Lignes d'un export de référentiel servi dans la requête.
MAX_SYNC_EXPORT_ROWS = 10_000

#: Plafond de `export_files.content` (révision 0013).
MAX_EXPORT_BYTES = 10 * 1024 * 1024

#: Page de lecture des façades : leur maximum (`?page_size=` borné à 100).
_PAGE = 100


class ImportInvalidError(ValidationFailedError):
    """Au moins une ligne est refusée : rien n'a été écrit."""

    code = "import_invalid"
    default_message = "Le fichier contient des erreurs : aucune ligne n'a été importée."


class ImportFileUnreadableError(ValidationFailedError):
    code = "import_file_unreadable"
    default_message = "Le fichier est illisible : envoyez un CSV ou un fichier Excel (.xlsx)."


class ImportTooLargeError(ValidationFailedError):
    code = "import_too_large"
    default_message = f"Un import compte au plus {MAX_IMPORT_ROWS} lignes : découpez le fichier."


class ExportTooLargeError(BusinessRuleError):
    code = "export_too_large"
    default_message = (
        f"Plus de {MAX_SYNC_EXPORT_ROWS} lignes : cet export est trop volumineux pour être "
        "servi immédiatement."
    )


class ExportNotReadyError(BusinessRuleError):
    code = "export_not_ready"
    default_message = "Le fichier n'est pas disponible : export en cours, en échec ou expiré."


# ------------------------------------------------------------------- import


def _plan_limit_error(
    row: int, passing: int, total: int, exc: products_service.PlanProductLimitReachedError
) -> ImportRowError:
    """« 40 articles passeront sur 120 : votre offre en permet 500, vous en avez 460. »"""
    if passing == 0:
        count = "Aucun article ne passera"
    else:
        count = (
            f"{passing} article{'s' if passing > 1 else ''} passer{'ont' if passing > 1 else 'a'}"
        )
    return ImportRowError(
        row=row,
        column=None,
        code=exc.code,
        message=(
            f"{count} sur {total} : votre offre en permet {exc.max_products}, "
            f"vous en avez {exc.active_products - passing}."
        ),
    )


def import_file(
    session: Session,
    ctx: TenantContext,
    kind: ImportKind,
    content: bytes,
    *,
    dry_run: bool,
    ip_address: str | None = None,
) -> ImportReport:
    """Valide puis importe un fichier ; lève `ImportInvalidError` (422) s'il a des erreurs."""
    importer = IMPORTERS[kind]
    try:
        table = importer.canonical(read_table(content, max_rows=MAX_IMPORT_ROWS))
    except UnreadableFileError as exc:
        raise ImportFileUnreadableError(str(exc)) from exc
    if len(table.rows) > MAX_IMPORT_ROWS:
        raise ImportTooLargeError(details={"max_rows": MAX_IMPORT_ROWS})

    errors: list[ImportRowError] = [
        ImportRowError(row=1, column=header, code="missing_column", message="Colonne absente.")
        for header in importer.missing_headers(table.headers)
    ]
    created = 0
    plan_limited = False
    if not errors:
        state = initial_state(session, ctx)
        file_savepoint = session.begin_nested()
        try:
            for row in table.rows:
                try:
                    payload = importer.prepare(row, state)
                except RowRejectedError as rejected:
                    errors.extend(rejected.errors)
                    continue
                if plan_limited:
                    continue
                try:
                    with session.begin_nested():
                        importer.write(session, ctx, payload, state, ip_address)
                except products_service.PlanProductLimitReachedError as exc:
                    # Une fois, et non une erreur par ligne ; la suite du fichier est
                    # encore contrôlée (ADR 0162).
                    plan_limited = True
                    errors.append(_plan_limit_error(row.number, created, len(table.rows), exc))
                    continue
                except CogesError as exc:
                    column = WRITE_ERROR_COLUMNS.get(exc.code)
                    errors.append(
                        ImportRowError(
                            row=row.number, column=column, code=exc.code, message=exc.message
                        )
                    )
                    continue
                except DBAPIError:
                    logger.warning("Ligne d'import refusée par la base", exc_info=True)
                    errors.append(
                        ImportRowError(
                            row=row.number,
                            column=None,
                            code="rejected_by_database",
                            message="La base a refusé cette ligne.",
                        )
                    )
                    continue
                created += 1
        except BaseException:
            file_savepoint.rollback()
            raise
        # Simulation, ou fichier fautif : rien ne sort du savepoint de fichier.
        if dry_run or errors:
            file_savepoint.rollback()
        else:
            file_savepoint.commit()

    report = ImportReport(
        kind=kind,
        dry_run=dry_run,
        rows=len(table.rows),
        created=0 if errors and not dry_run else created,
        errors=errors,
    )
    if errors and not dry_run:
        raise ImportInvalidError(details=report.model_dump(mode="json"))
    return report


def import_template(session: Session, ctx: TenantContext, kind: ImportKind) -> bytes:
    """En-têtes attendus pour un type d'import, en CSV vide (« Lieu » avec un dépôt)."""
    return write_csv(headers_for(session, ctx, IMPORTERS[kind]), [])


# ------------------------------------------------------ export des référentiels


def _pages[ItemT](fetch: Callable[[int], tuple[Sequence[ItemT], int]]) -> Iterator[ItemT]:
    """Parcourt une façade paginée jusqu'au bout, en refusant un volume excessif."""
    page = 1
    while True:
        items, total = fetch(page)
        if total > MAX_SYNC_EXPORT_ROWS:
            raise ExportTooLargeError(details={"rows": total, "max_rows": MAX_SYNC_EXPORT_ROWS})
        yield from items
        if page * _PAGE >= total:
            return
        page += 1


def _category_rows(session: Session, ctx: TenantContext) -> list[list[Any]]:
    categories = list(
        _pages(
            lambda page: categories_service.list_categories(
                session, ctx, page=page, page_size=_PAGE
            )
        )
    )
    names = {category.id: category.name for category in categories}
    # Parents d'abord : le fichier se réimporte ligne à ligne sans référence en avant.
    depth: dict[UUID, int] = {}

    def level(category_id: UUID | None) -> int:
        if category_id is None or category_id not in names:
            return 0
        if category_id not in depth:
            parent = next(c.parent_id for c in categories if c.id == category_id)
            depth[category_id] = 1 + level(parent)
        return depth[category_id]

    ordered = sorted(categories, key=lambda category: (level(category.id), category.name))
    # Le parent par son chemin complet : deux « Lait » sous deux rayons restent
    # distincts à la réimportation (ADR 0088).
    paths = categories_service.paths_by_id(session, ctx)
    return [
        [
            category.name,
            paths.get(category.parent_id, names.get(category.parent_id, ""))
            if category.parent_id
            else "",
        ]
        for category in ordered
    ]


def _product_rows(session: Session, ctx: TenantContext) -> list[list[Any]]:
    pairs = list(
        _pages(
            lambda page: products_service.list_products(session, ctx, page=page, page_size=_PAGE)
        )
    )
    category_names = categories_service.paths_by_id(session, ctx)
    sees_costs = costs.can_see_costs(ctx)
    with_place = inventory_service.usable_reserve(session, ctx) is not None
    return [
        [
            product.sku,
            product.name,
            product.description,
            price.unit_price if price else None,
            category_names.get(product.category_id, "") if product.category_id else "",
            product.unit,
            product.barcode,
            product.default_tax_rate,
            # Vide sans `costs:read` (ADR 0137) : la colonne reste, l'import la relit.
            price.cost_price if price and sees_costs else None,
            product.reorder_point,
            product.is_stock_tracked,
            None,
            None,
            # « Lieu » : vide (le stock initial ne se réimporte pas), seulement avec un
            # dépôt qui sert (ADR 0149).
            *([None] if with_place else []),
        ]
        for product, price in pairs
    ]


def _customer_rows(session: Session, ctx: TenantContext) -> list[list[Any]]:
    customers = _pages(
        lambda page: customers_service.list_customers(session, ctx, page=page, page_size=_PAGE)
    )
    return [
        [customer.name, customer.code, customer.phone, customer.email, customer.credit_limit]
        for customer in customers
    ]


def _supplier_rows(session: Session, ctx: TenantContext) -> list[list[Any]]:
    suppliers = _pages(
        lambda page: suppliers_service.list_suppliers(session, ctx, page=page, page_size=_PAGE)
    )
    return [
        [supplier.name, supplier.code, supplier.phone, supplier.payment_terms_days]
        for supplier in suppliers
    ]


_REFERENTIAL_ROWS: dict[str, Callable[[Session, TenantContext], list[list[Any]]]] = {
    "categories": _category_rows,
    "products": _product_rows,
    "customers": _customer_rows,
    "suppliers": _supplier_rows,
}


@dataclass(frozen=True, slots=True)
class ExportedFile:
    filename: str
    media_type: str
    content: bytes
    row_count: int


MEDIA_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}

#: Droit qui ouvre les tableurs de la file ; les PDF suivent leurs propres droits
#: (`analytics_service.can_export_pdf`, ADR 0114).
SPREADSHEET_PERMISSION = "importexport:export"
SPREADSHEET_FORMATS = ("csv", "xlsx")
PDF_KINDS = ("sales", "cash", "stock", "expenses", "debts", "purchases")


def visible_exports(ctx: TenantContext) -> list[tuple[str, tuple[str, ...]]]:
    """Les couples (type, formats) que cette personne voit dans Réglages → Fichiers."""
    visible: list[tuple[str, tuple[str, ...]]] = []
    if ctx.has_permission(SPREADSHEET_PERMISSION):
        visible.append(("sales", SPREADSHEET_FORMATS))
    for kind in PDF_KINDS:
        if analytics_service.can_export_pdf(ctx, kind):
            visible.append((kind, ("pdf",)))
    return visible


def _can_see(ctx: TenantContext, export: ExportFile) -> bool:
    return any(
        export.kind == kind and export.format in formats for kind, formats in visible_exports(ctx)
    ) and _sees_its_costs(ctx, export)


def _sees_its_costs(ctx: TenantContext, export: ExportFile) -> bool:
    """L'état du stock et les achats du gérant portent les coûts par article : jamais
    ouverts à un autre (ADR 0137, 0161). Les autres documents n'en portent aucun."""
    if export.kind not in ("stock", "purchases"):
        return True
    return costs.can_read_view(ctx, export.params.get("costs"))


def require_any_export_right(ctx: TenantContext) -> None:
    """La file s'ouvre à qui peut y voir au moins un type de fichier ; sinon 403."""
    if not visible_exports(ctx):
        raise PermissionDeniedError(
            "Vous n'avez pas la permission d'effectuer cette action.",
            details={"required_permission": SPREADSHEET_PERMISSION},
        )


def _render(headers: Sequence[str], rows: list[list[Any]], fmt: ExportFormat, name: str) -> bytes:
    if fmt == "csv":
        return write_csv(headers, rows)
    return write_xlsx(headers, rows, title=name)


def export_referential(
    session: Session, ctx: TenantContext, kind: ReferentialKind, fmt: ExportFormat
) -> ExportedFile:
    """Référentiel complet, aux colonnes de l'import : le fichier se réimporte tel quel."""
    rows = _REFERENTIAL_ROWS[kind](session, ctx)
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    return ExportedFile(
        filename=f"{kind}-{stamp}.{fmt}",
        media_type=MEDIA_TYPES[fmt],
        content=_render(headers_for(session, ctx, IMPORTERS[kind]), rows, fmt, kind),
        row_count=len(rows),
    )


# ------------------------------------------------------------ export des ventes

SALES_HEADERS = (
    "Vente n°",
    "Date",
    "Statut",
    "Client",
    "Sous-total",
    "Remise",
    "Taxes",
    "Total",
    "Payé",
    "Retourné",
)

_SALE_STATUS_LABELS = {"confirmed": "confirmée", "cancelled": "annulée", "draft": "brouillon"}


#: Exports de ventes en attente par entreprise (ADR 0088) : chacun construit tout son
#: fichier en mémoire dans le worker.
MAX_PENDING_EXPORTS = 3


class TooManyPendingExportsError(BusinessRuleError):
    code = "too_many_pending_exports"
    default_message = (
        "Des exports sont déjà en préparation : attendez qu'ils soient prêts avant d'en "
        "demander un autre."
    )


def request_pdf_export(
    session: Session, ctx: TenantContext, payload: PdfExportCreate
) -> ExportFile:
    """Un document PDF demandé à la file : ventes ou caisse toujours, stock, dépenses ou
    dettes quand ils sont trop longs pour être faits tout de suite (ADR 0114).

    Le droit de lecture de l'écran **et** le droit d'export du document.
    """
    if not analytics_service.can_export_pdf(ctx, payload.kind):
        raise PermissionDeniedError(
            "Vous n'avez pas la permission d'effectuer cette action.",
            details={"kind": payload.kind},
        )
    place = analytics_service.check_stock_place(session, ctx, payload.location)
    filters: dict[str, object] = {}
    if payload.kind == "stock":
        chosen = payload.model_dump(
            mode="json", include={"category_ids", "in_stock", "watch", "values"}
        )
        filters, shown = analytics_service.check_stock_filters(session, ctx, chosen)
        # Ce que le document montre des coûts, figé pour le worker (ADR 0137, 0160).
        filters["costs"] = shown
    elif payload.kind == "purchases":
        chosen = payload.model_dump(mode="json", include={"supplier_ids", "location", "status"})
        filters, shown = analytics_service.check_purchase_filters(session, ctx, chosen)
        filters["costs"] = shown
        place = None
    repository = ExportFileRepository(session, ctx)
    if repository.pending_count(kind=payload.kind) >= MAX_PENDING_EXPORTS:
        raise TooManyPendingExportsError(details={"max_pending": MAX_PENDING_EXPORTS})
    export = repository.add(
        ExportFile(
            company_id=ctx.company_id,
            kind=payload.kind,
            format="pdf",
            params={
                **{
                    key: day.isoformat()
                    for key, day in (("date_from", payload.date_from), ("date_to", payload.date_to))
                    if day is not None
                },
                **filters,
                # Le lieu choisi, absent sans dépôt : le document d'avant (ADR 0149).
                **({"location": place} if place is not None else {}),
            },
            requested_by=ctx.user_id,
        )
    )
    session.flush()
    session.refresh(export)
    return export


def request_sales_export(
    session: Session, ctx: TenantContext, payload: SalesExportCreate
) -> ExportFile:
    """Enregistre la demande ; le fichier est produit par le worker (`build_sales_export`)."""
    repository = ExportFileRepository(session, ctx)
    if repository.pending_count(kind="sales") >= MAX_PENDING_EXPORTS:
        raise TooManyPendingExportsError(details={"max_pending": MAX_PENDING_EXPORTS})
    export = repository.add(
        ExportFile(
            company_id=ctx.company_id,
            kind="sales",
            format=payload.format,
            params={
                "date_from": payload.date_from.isoformat(),
                "date_to": payload.date_to.isoformat(),
            },
            requested_by=ctx.user_id,
        )
    )
    session.flush()
    session.refresh(export)
    return export


def _sales_rows(
    session: Session, ctx: TenantContext, date_from: str, date_to: str
) -> list[list[Any]]:
    zone = ZoneInfo(companies_service.get_timezone(session, ctx))
    start = datetime.combine(datetime.fromisoformat(date_from).date(), time.min, zone)
    end = datetime.combine(datetime.fromisoformat(date_to).date(), time.min, zone) + timedelta(
        days=1
    )
    rows: list[list[Any]] = []
    for status in ("confirmed", "cancelled"):
        page = 1
        while True:
            sales, total, returned = sales_service.list_sales(
                session,
                ctx,
                page=page,
                page_size=_PAGE,
                status=status,
                date_from=start,
                date_to=end - timedelta(microseconds=1),
            )
            customers = customers_service.names_by_ids(
                session, ctx, [sale.customer_id for sale in sales if sale.customer_id]
            )
            for sale in sales:
                rows.append(
                    [
                        sale.sale_no,
                        sale.sold_at.astimezone(zone).strftime("%d/%m/%Y %H:%M"),
                        _SALE_STATUS_LABELS.get(sale.status, sale.status),
                        customers.get(sale.customer_id, "") if sale.customer_id else "",
                        sale.subtotal,
                        sale.discount_total,
                        sale.tax_total,
                        sale.total,
                        sale.paid_total,
                        returned.get(sale.id),
                    ]
                )
            if page * _PAGE >= total:
                break
            page += 1
    rows.sort(key=lambda row: str(row[0]))
    return rows


class ExportNotVisibleError(Exception):
    """La demande n'est pas (encore) visible : l'API l'enfile avant son COMMIT.

    Seule erreur que le worker réessaie ; toute autre, `NotFoundError` comprise, met
    l'export en échec (ADR 0114).
    """


@dataclass(frozen=True, slots=True)
class BuiltExport:
    """Le fichier produit, ou la raison claire de son refus (`error`)."""

    content: bytes | None
    filename: str | None
    row_count: int
    error: str | None = None


def render_export(session: Session, ctx: TenantContext, export_id: UUID) -> BuiltExport | None:
    """Produit le fichier d'un export en attente **sans rien écrire** ; `None` s'il est
    déjà traité.

    Le worker l'appelle dans une transaction `REPEATABLE READ, READ ONLY`
    (`tenant_transaction(snapshot=True)`) : chaque lecture du document voit la base au
    même instant, une vente confirmée pendant la génération n'entre ni dans le détail
    ni dans les totaux (ADR 0114).
    """
    export = ExportFileRepository(session, ctx).get(export_id)
    if export is None:
        raise ExportNotVisibleError(str(export_id))
    if export.status != "pending":
        return None
    if export.format == "pdf":
        return _render_pdf(session, ctx, export)
    rows = _sales_rows(session, ctx, export.params["date_from"], export.params["date_to"])
    fmt: ExportFormat = "csv" if export.format == "csv" else "xlsx"
    content = _render(SALES_HEADERS, rows, fmt, "ventes")
    if len(content) > MAX_EXPORT_BYTES:
        return BuiltExport(None, None, len(rows), "Fichier trop volumineux : réduisez la période.")
    filename = f"ventes-{export.params['date_from']}-au-{export.params['date_to']}.{export.format}"
    return BuiltExport(content, filename, len(rows))


def store_export(
    session: Session, ctx: TenantContext, export_id: UUID, built: BuiltExport | None
) -> tuple[str, bool]:
    """Range le fichier produit : (statut final, rangé par cet appel).

    Verrouille la ligne : deux livraisons de la même tâche ne rangent pas deux fois le
    fichier. Un export déjà traité est laissé tel quel.
    """
    export = ExportFileRepository(session, ctx).get_for_update(export_id)
    if export is None:
        raise ExportNotVisibleError(str(export_id))
    if export.status != "pending" or built is None:
        return export.status, False
    export.completed_at = datetime.now(UTC)
    export.row_count = built.row_count
    if built.error is not None or built.content is None:
        export.status = "failed"
        export.error = built.error or "Le fichier n'a pas pu être produit."
        return export.status, True
    export.content = built.content
    export.filename = built.filename
    export.status = "ready"
    return export.status, True


def build_sales_export(session: Session, ctx: TenantContext, export_id: UUID) -> str:
    """Les deux temps dans une même transaction (démo, seed) ; le worker les sépare pour
    lire dans un instantané. Renvoie le statut final."""
    status, _ = store_export(session, ctx, export_id, render_export(session, ctx, export_id))
    return status


def _day(value: Any) -> date | None:
    return date.fromisoformat(value) if isinstance(value, str) else None


def _place(value: Any) -> StockPlace | None:
    return value if value in ("store", "reserve", "all") else None


def _render_pdf(session: Session, ctx: TenantContext, export: ExportFile) -> BuiltExport:
    """Un document PDF, depuis les lectures de l'écran (façade Analytics)."""
    try:
        filename, content = analytics_service.pdf_report(
            session,
            ctx,
            export.kind,
            period_from=_day(export.params.get("date_from")),
            period_to=_day(export.params.get("date_to")),
            # Sans vue gardée (demande d'avant l'ADR 0137) : aucun coût.
            cost_view=str(export.params.get("costs", costs.NONE)),
            place=_place(export.params.get("location")),
            stock_filters=export.params if export.kind == "stock" else None,
            purchase_filters=export.params if export.kind == "purchases" else None,
        )
    except (analytics_service.DocumentTooLongError, BusinessRuleError) as refused:
        # Un dépôt fermé depuis la demande : refus en clair, comme un document trop long.
        return BuiltExport(None, None, 0, refused.message)
    if len(content) > MAX_EXPORT_BYTES:
        return BuiltExport(None, None, 0, "Document trop volumineux : réduisez la période.")
    return BuiltExport(content, filename, 0)


def export_nature(session: Session, ctx: TenantContext, export_id: UUID) -> dict[str, str]:
    """Type et format d'un export, pour l'audit du worker (qui n'a pas de droits à lui)."""
    export = ExportFileRepository(session, ctx).get(export_id)
    return {} if export is None else {"kind": export.kind, "format": str(export.format)}


def mark_export_failed(session: Session, ctx: TenantContext, export_id: UUID, reason: str) -> None:
    export = ExportFileRepository(session, ctx).get_for_update(export_id)
    if export is not None and export.status == "pending":
        export.status = "failed"
        export.error = reason[:500]
        export.completed_at = datetime.now(UTC)


def get_export(session: Session, ctx: TenantContext, export_id: UUID) -> ExportFile:
    """Un export visible par cette personne ; un type qu'elle ne peut pas voir ⇒ 404."""
    require_any_export_right(ctx)
    export = ExportFileRepository(session, ctx).get(export_id)
    if export is None or not _can_see(ctx, export):
        raise NotFoundError("Export introuvable.")
    return export


def list_exports(session: Session, ctx: TenantContext, *, limit: int = 20) -> Sequence[ExportFile]:
    require_any_export_right(ctx)
    recent = ExportFileRepository(session, ctx).recent(limit=limit, visible=visible_exports(ctx))
    return [export for export in recent if _sees_its_costs(ctx, export)]


def export_content(session: Session, ctx: TenantContext, export_id: UUID) -> ExportedFile:
    export = get_export(session, ctx, export_id)
    if export.status != "ready" or export.expires_at <= datetime.now(UTC):
        raise ExportNotReadyError(details={"status": export.status})
    content = ExportFileRepository(session, ctx).content_of(export_id) or b""
    return ExportedFile(
        filename=export.filename or f"export.{export.format}",
        media_type=MEDIA_TYPES[export.format],
        content=content,
        row_count=export.row_count or 0,
    )


def expire_exports(session: Session, ctx: TenantContext) -> int:
    """Vide les fichiers de plus de 24 h ; les lignes restent (aucun DELETE)."""
    return ExportFileRepository(session, ctx).expire_before(datetime.now(UTC))


def pending_export_ids(session: Session, ctx: TenantContext) -> list[UUID]:
    return ExportFileRepository(session, ctx).pending_ids()


def requesters(
    session: Session, ctx: TenantContext, export_ids: Sequence[UUID]
) -> dict[UUID, UUID]:
    """Auteur de chaque export : le worker agit en son nom (audit, contexte)."""
    repository = ExportFileRepository(session, ctx)
    found = {export_id: repository.get(export_id) for export_id in export_ids}
    return {export_id: export.requested_by for export_id, export in found.items() if export}
