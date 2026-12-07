"""Routes HTTP du module Deliveries. Aucune requête SQL ici.

Toutes les offres y ont droit (`documents`, ADR 0136). Un bon ne se supprime pas : il
s'annule tant qu'il n'est pas livré.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.core import pdf
from app.core.deps import TenantSession, client_ip, require_feature, require_permission
from app.core.repository import MAX_PAGE_SIZE
from app.modules.deliveries import service
from app.modules.deliveries.schemas import (
    DeliveryNoteCreate,
    DeliveryNoteDetail,
    DeliveryNotePage,
    DeliveryNoteUpdate,
    DeliveryRemaining,
    DeliveryStatus,
    DeliveryStatusChange,
)

router = APIRouter(
    prefix="/delivery-notes",
    tags=["delivery_notes"],
    dependencies=[Depends(require_feature("documents"))],
)


@router.get("", response_model=DeliveryNotePage)
def list_delivery_notes(
    tenant: Annotated[TenantSession, Depends(require_permission("deliveries:read"))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    note_status: Annotated[list[DeliveryStatus] | None, Query(alias="status")] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    sale_id: Annotated[UUID | None, Query()] = None,
) -> DeliveryNotePage:
    """« À livrer » d'abord, puis en cours, puis livrés et annulés. `sale_id` : les bons
    d'une vente, dans le même ordre."""
    notes, total = service.list_notes(
        tenant.session,
        tenant.ctx,
        page=page,
        page_size=page_size,
        statuses=note_status or [],
        search=search,
        sale_id=sale_id,
    )
    return DeliveryNotePage(
        items=service.build_page(tenant.session, tenant.ctx, notes),
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/remaining", response_model=DeliveryRemaining)
def read_delivery_remaining(
    sale_id: Annotated[UUID, Query()],
    tenant: Annotated[TenantSession, Depends(require_permission("deliveries:read"))],
) -> DeliveryRemaining:
    """Ce qui reste à livrer d'une vente, ligne par ligne : de quoi préremplir un bon."""
    return service.remaining(tenant.session, tenant.ctx, sale_id)


@router.post("", response_model=DeliveryNoteDetail, status_code=status.HTTP_201_CREATED)
def create_delivery_note(
    payload: DeliveryNoteCreate,
    tenant: Annotated[TenantSession, Depends(require_permission("deliveries:create"))],
) -> DeliveryNoteDetail:
    """Bon d'une vente validée, pour tout ou partie du reste à livrer (plusieurs bons par
    vente). Ne touche ni au stock ni à la caisse."""
    note = service.create_note(tenant.session, tenant.ctx, payload)
    return service.build_detail(tenant.session, tenant.ctx, note)


@router.get("/{note_id}", response_model=DeliveryNoteDetail)
def read_delivery_note(
    note_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("deliveries:read"))],
) -> DeliveryNoteDetail:
    note = service.get_note(tenant.session, tenant.ctx, note_id)
    return service.build_detail(tenant.session, tenant.ctx, note)


@router.patch("/{note_id}", response_model=DeliveryNoteDetail)
def update_delivery_note(
    note_id: UUID,
    payload: DeliveryNoteUpdate,
    tenant: Annotated[TenantSession, Depends(require_permission("deliveries:update"))],
) -> DeliveryNoteDetail:
    note = service.update_note(tenant.session, tenant.ctx, note_id, payload)
    return service.build_detail(tenant.session, tenant.ctx, note)


@router.post("/{note_id}/status", response_model=DeliveryNoteDetail)
def change_delivery_status(
    note_id: UUID,
    payload: DeliveryStatusChange,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission("deliveries:update"))],
) -> DeliveryNoteDetail:
    """En cours, livré (date, récepteur, réserves), annulé (tant que pas livré : son reste
    revient à livrer)."""
    note = service.change_status(
        tenant.session, tenant.ctx, note_id, payload, ip_address=client_ip(request)
    )
    return service.build_detail(tenant.session, tenant.ctx, note)


@router.get(
    "/{note_id}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "Le bon, en PDF"}},
)
def read_delivery_note_pdf(
    note_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("deliveries:read"))],
) -> Response:
    """Le bon en PDF A4 : prix masqués sauf si le bon les montre (L4)."""
    document = service.note_pdf(tenant.session, tenant.ctx, note_id)
    return Response(
        content=document.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": pdf.attachment(document.filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
