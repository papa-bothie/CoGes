"""Façade de services du module Deliveries (prompt 45, bloc L, ADR 0136).

Un bon de livraison est un **document** de la vente : il ne touche ni au stock, ni à la
caisse, ni aux dettes. Une livraison qui échoue ou une marchandise renvoyée passe par le
retour existant, qui gère déjà stock, remboursement et dette.

Deliveries est au-dessus de Sales : il lit la vente et ses lignes par la façade
(`build_receipt`, la même lecture que le reçu), sans jamais les recopier.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import pdf_a4
from app.core.audit import AuditAction, audit_critical
from app.core.codes import DOCUMENT_PREFIXES, DOCUMENT_WIDTH, next_document_number
from app.core.errors import BusinessRuleError, NotFoundError, constraint_name, sqlstate
from app.core.tenancy import TenantContext
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.deliveries import documents
from app.modules.deliveries.models import DeliveryNote
from app.modules.deliveries.repository import DeliveryNoteRepository
from app.modules.deliveries.schemas import (
    OPEN_STATUSES,
    DeliveryLineRead,
    DeliveryNoteCreate,
    DeliveryNoteDetail,
    DeliveryNoteRead,
    DeliveryNoteUpdate,
    DeliverySaleLink,
    DeliveryStatus,
    DeliveryStatusChange,
)
from app.modules.sales import service as sales_service
from app.modules.sales.schemas import ReceiptRead

#: `BL-000001` (ADR 0021).
DOCUMENT_TYPE = "delivery_note"

#: Changements de statut : vers quoi, depuis quoi (L3).
TRANSITIONS: dict[str, frozenset[str]] = {
    "in_transit": frozenset({"to_deliver"}),
    "delivered": frozenset({"to_deliver", "in_transit"}),
    "cancelled": frozenset({"to_deliver", "in_transit"}),
}

_FIELDS = (
    "address",
    "district",
    "landmark",
    "recipient_name",
    "recipient_phone",
    "courier",
    "note",
)

# --------------------------------------------------------------- erreurs métier


class DeliverySaleNotConfirmedError(BusinessRuleError):
    code = "delivery_sale_not_confirmed"
    default_message = "Un bon de livraison se fait sur une vente validée."


class DeliveryNoteExistsError(BusinessRuleError):
    code = "delivery_note_exists"
    default_message = "Cette vente a déjà son bon de livraison."


class DeliveryNoteClosedError(BusinessRuleError):
    code = "delivery_note_closed"
    default_message = "Ce bon est livré ou annulé : il ne se modifie plus."


class DeliveryStatusChangeError(BusinessRuleError):
    code = "delivery_status_invalid"
    default_message = "Ce changement de statut n'est pas possible pour ce bon."


_UNIQUE_VIOLATION = "23505"
_SALE_NOT_CONFIRMED = "CG063"
_CLOSED = "CG064"


def _flush(session: Session, *, details: dict[str, Any]) -> None:
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        state = sqlstate(exc)
        if state == _SALE_NOT_CONFIRMED:
            raise DeliverySaleNotConfirmedError(details=details) from exc
        if state == _CLOSED:
            raise DeliveryNoteClosedError(details=details) from exc
        if state == _UNIQUE_VIOLATION and constraint_name(exc) == "delivery_notes_sale_uq":
            raise DeliveryNoteExistsError(details=details) from exc
        raise


# ------------------------------------------------------------------- lectures


def get_note(session: Session, ctx: TenantContext, note_id: UUID) -> DeliveryNote:
    note = DeliveryNoteRepository(session, ctx).get(note_id)
    if note is None:
        raise NotFoundError("Bon de livraison introuvable.")
    return note


def _locked(session: Session, ctx: TenantContext, note_id: UUID) -> DeliveryNote:
    note = DeliveryNoteRepository(session, ctx).get_for_update(note_id)
    if note is None:
        raise NotFoundError("Bon de livraison introuvable.")
    return note


def delivery_number_of(term: str) -> str | None:
    """« BL-000078 », « bl-78 » ou « 78 » → « BL-000078 » ; sinon `None`."""
    cleaned = term.strip().upper()
    prefix = DOCUMENT_PREFIXES[DOCUMENT_TYPE]
    if cleaned.startswith(f"{prefix}-"):
        cleaned = cleaned[len(prefix) + 1 :]
    if not cleaned.isdigit() or len(cleaned) > DOCUMENT_WIDTH:
        return None
    return f"{prefix}-{int(cleaned):0{DOCUMENT_WIDTH}d}"


def list_notes(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    statuses: Sequence[DeliveryStatus],
    search: str | None,
    sale_id: UUID | None,
) -> tuple[Sequence[DeliveryNote], int]:
    repository = DeliveryNoteRepository(session, ctx)
    if sale_id is not None:
        notes = repository.all_for_sale(sale_id)
        return notes, len(notes)
    term = (search or "").strip() or None
    sale_ids: list[UUID] = []
    if term:
        for customer_id in customers_service.ids_matching(session, ctx, term):
            sale_ids += sales_service.sale_ids_of_customer(session, ctx, customer_id)
    return repository.page_filtered(
        page=page,
        page_size=page_size,
        statuses=list(statuses),
        search=term,
        number=delivery_number_of(term) if term else None,
        sale_ids=sale_ids,
    )


def _read(note: DeliveryNote, receipt: ReceiptRead, quote_id: UUID | None) -> DeliveryNoteRead:
    return DeliveryNoteRead(
        id=note.id,
        delivery_no=note.delivery_no,
        status=note.status,
        sale=DeliverySaleLink(id=receipt.sale_id, sale_no=receipt.sale_no, quote_id=quote_id),
        customer_name=receipt.customer.name if receipt.customer else None,
        customer_phone=receipt.customer.phone if receipt.customer else None,
        address=note.address,
        district=note.district,
        landmark=note.landmark,
        recipient_name=note.recipient_name,
        recipient_phone=note.recipient_phone,
        courier=note.courier,
        delivered_at=note.delivered_at,
        note=note.note,
        show_prices=note.show_prices,
        created_at=note.created_at,
        editable=note.status in OPEN_STATUSES,
    )


def build_page(
    session: Session, ctx: TenantContext, notes: Sequence[DeliveryNote]
) -> list[DeliveryNoteRead]:
    return [
        _read(
            note,
            sales_service.build_receipt(session, ctx, note.sale_id),
            sales_service.get_sale(session, ctx, note.sale_id).quote_id,
        )
        for note in notes
    ]


def build_detail(session: Session, ctx: TenantContext, note: DeliveryNote) -> DeliveryNoteDetail:
    receipt = sales_service.build_receipt(session, ctx, note.sale_id)
    head = _read(note, receipt, sales_service.get_sale(session, ctx, note.sale_id).quote_id)
    return DeliveryNoteDetail(
        **head.model_dump(),
        lines=[
            DeliveryLineRead(
                product_id=line.product_id,
                name=line.name,
                description=line.description,
                unit=line.unit,
                qty=line.qty,
                unit_price=line.unit_price,
                line_total=line.line_total,
            )
            for line in receipt.lines
        ],
        total=receipt.total,
    )


# ------------------------------------------------------------------- écritures


def create_note(session: Session, ctx: TenantContext, payload: DeliveryNoteCreate) -> DeliveryNote:
    """Bon d'une vente validée, un seul vivant par vente (L1) : un bon annulé se refait.
    Récepteur omis : le client."""
    sale = sales_service.get_sale(session, ctx, payload.sale_id)
    details = {"sale_id": str(sale.id)}
    if sale.status != "confirmed":
        raise DeliverySaleNotConfirmedError(details={**details, "status": sale.status})
    existing = DeliveryNoteRepository(session, ctx).live_for_sale(sale.id)
    if existing is not None:
        raise DeliveryNoteExistsError(details={**details, "delivery_note_id": str(existing.id)})

    values = payload.model_dump(include=set(_FIELDS))
    if not values.get("recipient_name") and sale.customer_id is not None:
        customer = customers_service.get_customer(session, ctx, sale.customer_id)
        values["recipient_name"] = customer.name
        values["recipient_phone"] = values.get("recipient_phone") or customer.phone
    note = DeliveryNote(
        company_id=ctx.company_id,
        sale_id=sale.id,
        status="to_deliver",
        show_prices=payload.show_prices,
        created_by=ctx.user_id,
        **{key: (value or None) for key, value in values.items()},
    )
    # Le numéro après les contrôles : un refus ne consomme pas de numéro.
    note.delivery_no = next_document_number(session, ctx, DOCUMENT_TYPE)
    DeliveryNoteRepository(session, ctx).add(note)
    _flush(session, details=details)
    session.refresh(note)
    return note


def update_note(
    session: Session, ctx: TenantContext, note_id: UUID, payload: DeliveryNoteUpdate
) -> DeliveryNote:
    note = _locked(session, ctx, note_id)
    if note.status not in OPEN_STATUSES:
        raise DeliveryNoteClosedError(details={"delivery_note_id": str(note.id)})
    for field in payload.model_fields_set & set(_FIELDS):
        setattr(note, field, getattr(payload, field) or None)
    if payload.show_prices is not None:
        note.show_prices = payload.show_prices
    _flush(session, details={"delivery_note_id": str(note.id)})
    session.refresh(note)
    return note


def change_status(
    session: Session,
    ctx: TenantContext,
    note_id: UUID,
    payload: DeliveryStatusChange,
    *,
    ip_address: str | None = None,
) -> DeliveryNote:
    """En cours, livré, annulé : un geste, écrit au journal. Le même statut ne change rien."""
    note = _locked(session, ctx, note_id)
    target = payload.status
    if note.status == target:
        return note
    if note.status not in TRANSITIONS[target]:
        raise DeliveryStatusChangeError(
            details={"delivery_note_id": str(note.id), "status": note.status, "target": target}
        )
    before = {"status": note.status}
    note.status = target
    if target == "delivered":
        assert payload.delivered_at is not None
        note.delivered_at = payload.delivered_at
        note.recipient_name = payload.recipient_name
    _flush(session, details={"delivery_note_id": str(note.id)})
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="delivery_notes",
        entity_id=note.id,
        before=before,
        after={"status": target, "delivery_no": note.delivery_no},
        ip_address=ip_address,
    )
    session.refresh(note)
    return note


# ------------------------------------------------------------------- PDF


def note_pdf(session: Session, ctx: TenantContext, note_id: UUID) -> sales_service.PdfDocument:
    """Le bon en PDF A4 (L4) : prix masqués sauf si le bon les montre."""
    note = get_note(session, ctx, note_id)
    receipt = sales_service.build_receipt(session, ctx, note.sale_id)
    detail = build_detail(session, ctx, note)
    company = receipt.company
    shop = pdf_a4.A4Shop(
        name=company.name,
        currency=company.currency,
        address=company.address,
        phone=company.phone,
        ninea=company.ninea,
        rc=company.rc,
        # Le message de bas de ticket reste au ticket et à la facture (retouches du lot 45).
        receipt_footer=None,
    )
    content = documents.render_delivery_note(
        detail,
        shop=shop,
        logo_png=companies_service.logo_png(session, ctx),
        tz=companies_service.get_timezone(session, ctx),
    )
    return sales_service.PdfDocument(documents.filename(detail.delivery_no, shop.name), content)
