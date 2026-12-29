"""Routes HTTP du module Stockcounts. Aucune requête SQL ici.

Ouvrir, compter, importer, valider et imprimer la feuille demandent l'offre Business
(`physical_inventory`). Lire l'historique, son rapport, et abandonner restent permis à une
boutique repassée sur Pro (ADR 0157).
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile, status

from app.core import costs, idempotency, pdf
from app.core.clock import ZonedDatetime
from app.core.deps import TenantSession, client_ip, require_feature, require_permission
from app.core.idempotency import IdempotencyKey
from app.core.repository import MAX_PAGE_SIZE
from app.modules.stockcounts import service
from app.modules.stockcounts.schemas import (
    CountImportReport,
    LineFilter,
    LineSort,
    Place,
    StockCountCreate,
    StockCountEntryCreate,
    StockCountEntryList,
    StockCountLinePage,
    StockCountLineRead,
    StockCountPage,
    StockCountRead,
    StockCountValidate,
)

router = APIRouter(prefix="/stock-counts", tags=["stock-counts"])

PDF = "application/pdf"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

Reader = Annotated[TenantSession, Depends(require_permission("inventory:read"))]
Counter = Annotated[TenantSession, Depends(require_permission("inventory:count"))]
Validator = Annotated[TenantSession, Depends(require_permission("inventory:validate_count"))]
Business = Depends(require_feature("physical_inventory"))


def _attachment(document: service.CountDocument, media_type: str) -> Response:
    return Response(
        content=document.content,
        media_type=media_type,
        headers={
            "Content-Disposition": pdf.attachment(document.filename),
            "Cache-Control": "no-store",
        },
    )


@router.get("", response_model=StockCountPage)
def list_stock_counts(
    tenant: Reader,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> StockCountPage:
    """Les inventaires, du plus récent au plus ancien."""
    return service.list_counts(tenant.session, tenant.ctx, page=page, page_size=page_size)


@router.post(
    "",
    response_model=StockCountRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Business],
)
def open_stock_count(
    payload: StockCountCreate, request: Request, tenant: Counter
) -> StockCountRead:
    """« Nouvel inventaire ». Un seul ouvert par lieu : 409 `stock_count_already_open`."""
    count = service.open_count(tenant.session, tenant.ctx, payload, ip_address=client_ip(request))
    return service.read(tenant.session, tenant.ctx, count)


@router.get("/{count_id}", response_model=StockCountRead)
def read_stock_count(count_id: UUID, tenant: Reader) -> StockCountRead:
    count = service.get_count(tenant.session, tenant.ctx, count_id)
    return service.read(tenant.session, tenant.ctx, count)


@router.get("/{count_id}/lines", response_model=StockCountLinePage)
def list_stock_count_lines(
    count_id: UUID,
    tenant: Reader,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    show: Annotated[LineFilter, Query()] = "all",
    sort: Annotated[LineSort, Query()] = "name",
    place: Annotated[Place | None, Query()] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    product_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
) -> StockCountLinePage:
    """« Attendu · Compté · Écart ». Les valeurs demandent `costs:read` (`null` sinon)."""
    lines = service.list_lines(
        tenant.session,
        tenant.ctx,
        count_id,
        page=page,
        page_size=page_size,
        show=show,
        sort=sort,
        place=place,
        category_id=category_id,
        product_id=product_id,
        search=search,
    )
    return costs.mask(lines, tenant.ctx)


@router.get("/{count_id}/lines/{line_id}/entries", response_model=StockCountEntryList)
def list_stock_count_entries(count_id: UUID, line_id: UUID, tenant: Reader) -> StockCountEntryList:
    """L'historique des saisies d'une ligne."""
    return service.list_entries(tenant.session, tenant.ctx, count_id, line_id)


@router.post(
    "/{count_id}/entries",
    response_model=StockCountLineRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Business],
)
def record_stock_count_entry(
    count_id: UUID, payload: StockCountEntryCreate, tenant: Counter
) -> StockCountLineRead:
    """Une quantité comptée ; la dernière saisie remplace. Le stock ne bouge pas."""
    line = service.record_entry(tenant.session, tenant.ctx, count_id, payload)
    return costs.mask(line, tenant.ctx)


@router.post("/{count_id}/import", response_model=CountImportReport, dependencies=[Business])
def import_stock_count(
    count_id: UUID,
    tenant: Counter,
    file: Annotated[UploadFile, File(description="La feuille de comptage remplie (.xlsx)")],
    counted_at: Annotated[ZonedDatetime | None, Query()] = None,
    dry_run: Annotated[bool, Query()] = False,
) -> CountImportReport:
    """La feuille Excel remplie, tout ou rien ; `dry_run=true` rend l'aperçu sans écrire.

    Une ligne fausse : 422 `count_import_invalid` avec le détail ligne par ligne.
    """
    return service.import_file(
        tenant.session,
        tenant.ctx,
        count_id,
        file.file.read(),
        counted_at=counted_at,
        dry_run=dry_run,
    )


#: Identifie l'écriture dans `idempotency_keys` (ADR 0027).
VALIDATE_ENDPOINT = "POST /api/v1/stock-counts/{count_id}/validate"


@router.post("/{count_id}/validate", response_model=StockCountRead, dependencies=[Business])
def validate_stock_count(
    count_id: UUID,
    payload: StockCountValidate,
    request: Request,
    tenant: Validator,
    idempotency_key: IdempotencyKey,
) -> Response:
    """Corrige le stock de tous les écarts, en une transaction, tout ou rien.

    Un écart devenu impossible (trop de ventes depuis) : 409 `stock_count_recount_needed`,
    `details.products` nomme les articles, rien n'est écrit.
    """
    replay = idempotency.reserve(
        tenant.session,
        tenant.ctx,
        key=idempotency_key,
        endpoint=VALIDATE_ENDPOINT.format(count_id=count_id),
        payload=payload,
    )
    if replay is not None:
        return idempotency.replay_response(replay)
    count = service.validate(
        tenant.session, tenant.ctx, count_id, payload, ip_address=client_ip(request)
    )
    return idempotency.completed(
        tenant.session,
        tenant.ctx,
        key=idempotency_key,
        status_code=status.HTTP_200_OK,
        model=service.read(tenant.session, tenant.ctx, count),
    )


@router.post("/{count_id}/abandon", response_model=StockCountRead)
def abandon_stock_count(count_id: UUID, request: Request, tenant: Validator) -> StockCountRead:
    """Ferme l'inventaire sans toucher au stock."""
    count = service.abandon(tenant.session, tenant.ctx, count_id, ip_address=client_ip(request))
    return service.read(tenant.session, tenant.ctx, count)


@router.get("/{count_id}/sheet/pdf", response_class=Response, dependencies=[Business])
def stock_count_sheet_pdf(count_id: UUID, tenant: Counter) -> Response:
    """La feuille de comptage à imprimer."""
    return _attachment(service.sheet_pdf(tenant.session, tenant.ctx, count_id), PDF)


@router.get("/{count_id}/sheet/xlsx", response_class=Response, dependencies=[Business])
def stock_count_sheet_xlsx(count_id: UUID, tenant: Counter) -> Response:
    """La feuille de comptage en Excel, à remplir puis à renvoyer."""
    return _attachment(service.sheet_xlsx(tenant.session, tenant.ctx, count_id), XLSX)


@router.get("/{count_id}/report/pdf", response_class=Response)
def stock_count_report_pdf(count_id: UUID, tenant: Reader) -> Response:
    """Le rapport d'un inventaire validé ; les valeurs demandent `costs:read`."""
    return _attachment(service.report_pdf(tenant.session, tenant.ctx, count_id), PDF)
