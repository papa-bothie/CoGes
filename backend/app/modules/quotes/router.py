"""Routes HTTP du module Quotes. Aucune requête SQL ici.

Toutes exigent le droit d'offre `quotes` (Business et Premium, ADR 0136) : sur Pro, 403
`plan_feature_required` avec l'offre qui le donne. Un devis ne se supprime pas : il se
refuse, ou il expire.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.core import pdf
from app.core.deps import TenantSession, client_ip, require_feature, require_permission
from app.core.repository import MAX_PAGE_SIZE
from app.modules.quotes import service
from app.modules.quotes.schemas import (
    QuoteConversion,
    QuoteCreate,
    QuoteDetail,
    QuotePage,
    QuoteStatus,
    QuoteStatusChange,
    QuoteUpdate,
)

router = APIRouter(
    prefix="/quotes", tags=["quotes"], dependencies=[Depends(require_feature("quotes"))]
)


@router.get("", response_model=QuotePage)
def list_quotes(
    tenant: Annotated[TenantSession, Depends(require_permission("quotes:read"))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    quote_status: Annotated[list[QuoteStatus] | None, Query(alias="status")] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
) -> QuotePage:
    """Devis du plus récent au plus ancien ; `status` répétable ; `search` : client
    (nom, téléphone) ou numéro (« DEV-000012 » ou « 12 »)."""
    quotes, total = service.list_quotes(
        tenant.session,
        tenant.ctx,
        page=page,
        page_size=page_size,
        statuses=quote_status or [],
        search=search,
    )
    return QuotePage(
        items=service.build_page(tenant.session, tenant.ctx, quotes),
        page=page,
        page_size=page_size,
        total=total,
    )


@router.post("", response_model=QuoteDetail, status_code=status.HTTP_201_CREATED)
def create_quote(
    payload: QuoteCreate,
    tenant: Annotated[TenantSession, Depends(require_permission("quotes:create"))],
) -> QuoteDetail:
    """Nouveau devis brouillon, numéroté (`DEV-000001`). Aucun effet sur le stock ni l'argent."""
    quote = service.create_quote(tenant.session, tenant.ctx, payload)
    return service.build_detail(tenant.session, tenant.ctx, quote)


@router.get("/{quote_id}", response_model=QuoteDetail)
def read_quote(
    quote_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("quotes:read"))],
) -> QuoteDetail:
    quote = service.get_quote(tenant.session, tenant.ctx, quote_id)
    return service.build_detail(tenant.session, tenant.ctx, quote)


@router.patch("/{quote_id}", response_model=QuoteDetail)
def update_quote(
    quote_id: UUID,
    payload: QuoteUpdate,
    tenant: Annotated[TenantSession, Depends(require_permission("quotes:update"))],
) -> QuoteDetail:
    """Client, validité, note ; `lines` remplace toutes les lignes. Refusé (409) sur un
    devis transformé, refusé ou expiré."""
    quote = service.update_quote(tenant.session, tenant.ctx, quote_id, payload)
    return service.build_detail(tenant.session, tenant.ctx, quote)


@router.post("/{quote_id}/status", response_model=QuoteDetail)
def change_quote_status(
    quote_id: UUID,
    payload: QuoteStatusChange,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission("quotes:update"))],
) -> QuoteDetail:
    """Envoyé, en négociation, accepté ou refusé. Le même statut ne change rien."""
    quote = service.change_status(
        tenant.session, tenant.ctx, quote_id, payload, ip_address=client_ip(request)
    )
    return service.build_detail(tenant.session, tenant.ctx, quote)


@router.post(
    "/{quote_id}/duplicate", response_model=QuoteDetail, status_code=status.HTTP_201_CREATED
)
def duplicate_quote(
    quote_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("quotes:create"))],
) -> QuoteDetail:
    """Nouveau brouillon : nouveau numéro, mêmes client et lignes, prix du catalogue."""
    quote = service.duplicate_quote(tenant.session, tenant.ctx, quote_id)
    return service.build_detail(tenant.session, tenant.ctx, quote)


@router.post("/{quote_id}/convert", response_model=QuoteConversion)
def convert_quote(
    quote_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("quotes:convert"))],
) -> QuoteConversion:
    """Ouvre le brouillon de vente prérempli (ou le rouvre). La vente se confirme ensuite
    par `POST /sales/{id}/confirm`, qui passe le devis en « transformé »."""
    return service.convert_quote(tenant.session, tenant.ctx, quote_id)


@router.get(
    "/{quote_id}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "Le devis, en PDF"}},
)
def read_quote_pdf(
    quote_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("quotes:read"))],
) -> Response:
    """Le devis en PDF A4, à télécharger ou partager (D9)."""
    document = service.quote_pdf(tenant.session, tenant.ctx, quote_id)
    return Response(
        content=document.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": pdf.attachment(document.filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
