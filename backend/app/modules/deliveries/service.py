"""Façade de services du module Deliveries (prompt 45, bloc L, ADR 0136).

Un bon de livraison est un **document** de la vente : il ne touche ni au stock (déjà sorti
à la vente), ni à la caisse, ni aux dettes. Une vente se livre en une ou plusieurs fois
(ADR 0139) : chaque bon porte ses quantités, jamais plus que le reste à livrer (vendu −
rendu − ce que portent les autres bons non annulés). Une livraison qui échoue ou une
marchandise renvoyée passe par le retour existant, qui gère déjà stock, remboursement et dette.

Deliveries est au-dessus de Sales : il lit la vente et ses lignes par la façade
(`build_receipt`, la même lecture que le reçu), sans jamais les recopier.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import pdf_a4, units
from app.core.audit import AuditAction, audit_critical
from app.core.codes import DOCUMENT_PREFIXES, DOCUMENT_WIDTH, next_document_number
from app.core.errors import BusinessRuleError, NotFoundError, constraint_name, sqlstate
from app.core.tenancy import TenantContext
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.deliveries import documents
from app.modules.deliveries.models import DeliveryNote, DeliveryNoteLine
from app.modules.deliveries.repository import DeliveryNoteLineRepository, DeliveryNoteRepository
from app.modules.deliveries.schemas import (
    OPEN_STATUSES,
    DeliveryLineInput,
    DeliveryLineRead,
    DeliveryNoteCreate,
    DeliveryNoteDetail,
    DeliveryNoteRead,
    DeliveryNoteUpdate,
    DeliveryRemaining,
    DeliveryRemainingLine,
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


class DeliveryNothingToDeliverError(BusinessRuleError):
    code = "delivery_nothing_to_deliver"
    default_message = "Ce bon ne livre rien : tout est déjà livré ou prévu sur un autre bon."


class DeliveryQtyExceedsRemainingError(BusinessRuleError):
    code = "delivery_qty_exceeds_remaining"
    default_message = "La quantité livrée dépasse ce qui reste à livrer."


class DeliveryLineNotInSaleError(BusinessRuleError):
    status_code = 422
    code = "delivery_line_not_in_sale"
    default_message = "Cette ligne n'est pas dans la vente du bon."


class DeliveryNoteClosedError(BusinessRuleError):
    code = "delivery_note_closed"
    default_message = "Ce bon est livré ou annulé : il ne se modifie plus."


class DeliveryStatusChangeError(BusinessRuleError):
    code = "delivery_status_invalid"
    default_message = "Ce changement de statut n'est pas possible pour ce bon."


_UNIQUE_VIOLATION = "23505"
_SALE_NOT_CONFIRMED = "CG063"
_CLOSED = "CG064"
_EXCEEDS = "CG065"
_NOT_IN_SALE = "CG066"


def _flush(session: Session, *, details: dict[str, Any]) -> None:
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        state = sqlstate(exc)
        if state == _SALE_NOT_CONFIRMED:
            raise DeliverySaleNotConfirmedError(details=details) from exc
        if state == _CLOSED:
            raise DeliveryNoteClosedError(details=details) from exc
        if state == _EXCEEDS:
            raise DeliveryQtyExceedsRemainingError(details=details) from exc
        if state == _NOT_IN_SALE:
            raise DeliveryLineNotInSaleError(details=details) from exc
        if state == _UNIQUE_VIOLATION and constraint_name(exc) == "delivery_note_lines_item_uq":
            raise DeliveryLineNotInSaleError(details=details) from exc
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
        reservations=note.reservations,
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


def _ordered(item: sales_service.DeliveryItem) -> Decimal:
    """Ce qui est à livrer d'une ligne : vendu moins rendu (ADR 0139), jamais négatif."""
    return max(item.qty - item.returned_qty, Decimal("0"))


def _delivered_amount(item: sales_service.DeliveryItem, qty: Decimal) -> Decimal:
    """Le total figé de la ligne au prorata de la quantité livrée, au centime."""
    if item.qty <= 0 or qty <= 0:
        return Decimal("0.00")
    if qty == item.qty:
        return item.line_total
    return (item.line_total * qty / item.qty).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def build_detail(session: Session, ctx: TenantContext, note: DeliveryNote) -> DeliveryNoteDetail:
    receipt = sales_service.build_receipt(session, ctx, note.sale_id)
    head = _read(note, receipt, sales_service.get_sale(session, ctx, note.sale_id).quote_id)
    lines_repo = DeliveryNoteLineRepository(session, ctx)
    mine = lines_repo.for_note(note.id)
    up_to = lines_repo.up_to(note)
    lines: list[DeliveryLineRead] = []
    for item in sales_service.delivery_items(session, ctx, note.sale_id):
        line = mine.get(item.id)
        delivered = Decimal("0") if line is None else line.qty_delivered
        ordered = _ordered(item)
        lines.append(
            DeliveryLineRead(
                sale_item_id=item.id,
                product_id=item.product_id,
                name=item.name,
                description=item.description,
                unit=item.unit,
                qty_ordered=ordered,
                qty_delivered=delivered,
                qty_remaining=max(ordered - up_to.get(item.id, Decimal("0")), Decimal("0")),
                observation=None if line is None else line.observation,
                unit_price=item.unit_price,
                amount=_delivered_amount(item, delivered),
            )
        )
    return DeliveryNoteDetail(
        **head.model_dump(),
        lines=lines,
        total=sum((line.amount for line in lines), Decimal("0.00")),
    )


def _remaining_by_item(
    session: Session, ctx: TenantContext, sale_id: UUID, *, exclude_note_id: UUID | None = None
) -> tuple[list[sales_service.DeliveryItem], dict[UUID, Decimal]]:
    items = sales_service.delivery_items(session, ctx, sale_id)
    taken = DeliveryNoteLineRepository(session, ctx).on_live_notes(
        sale_id, exclude_note_id=exclude_note_id
    )
    return items, {
        item.id: max(_ordered(item) - taken.get(item.id, Decimal("0")), Decimal("0"))
        for item in items
    }


def remaining(session: Session, ctx: TenantContext, sale_id: UUID) -> DeliveryRemaining:
    """Ce qui reste à livrer d'une vente confirmée, ligne par ligne (ADR 0139)."""
    sale = sales_service.get_sale(session, ctx, sale_id)
    if sale.status != "confirmed":
        return DeliveryRemaining(sale_id=sale.id, lines=[], has_remaining=False)
    items, left = _remaining_by_item(session, ctx, sale.id)
    lines = [
        DeliveryRemainingLine(
            sale_item_id=item.id,
            product_id=item.product_id,
            name=item.name,
            description=item.description,
            unit=item.unit,
            qty_ordered=_ordered(item),
            qty_remaining=left[item.id],
        )
        for item in items
    ]
    return DeliveryRemaining(
        sale_id=sale.id, lines=lines, has_remaining=any(line.qty_remaining > 0 for line in lines)
    )


def _check_lines(
    lines: Sequence[DeliveryLineInput],
    left: dict[UUID, Decimal],
    *,
    items: Sequence[sales_service.DeliveryItem],
    details: dict[str, Any],
) -> None:
    unit_of = {item.id: item.unit for item in items}
    for line in lines:
        if line.sale_item_id not in left:
            raise DeliveryLineNotInSaleError(
                details={**details, "sale_item_id": str(line.sale_item_id)}
            )
        if line.qty_delivered > left[line.sale_item_id]:
            raise DeliveryQtyExceedsRemainingError(
                details={
                    **details,
                    "sale_item_id": str(line.sale_item_id),
                    "remaining": str(left[line.sale_item_id]),
                }
            )
        # Entiers pour ce qui se compte (ADR 0150), sauf pour livrer tout le reste d'une
        # ancienne ligne décimale.
        units.assert_fits(
            unit_of[line.sale_item_id],
            line.qty_delivered,
            settles=line.qty_delivered == left[line.sale_item_id],
        )


# ------------------------------------------------------------------- écritures


def create_note(session: Session, ctx: TenantContext, payload: DeliveryNoteCreate) -> DeliveryNote:
    """Bon d'une vente validée, pour tout ou partie de ce qui reste à livrer (ADR 0139).

    Lignes omises : chacune reçoit son reste. Un bon qui ne livre rien est refusé : plus de
    bon quand tout est livré ou prévu. La vente est verrouillée d'abord : deux bons
    simultanés passent l'un après l'autre, le second relit le reste. Récepteur omis : le
    client."""
    sale = sales_service.lock_sale(session, ctx, payload.sale_id)
    details: dict[str, Any] = {"sale_id": str(sale.id)}
    if sale.status != "confirmed":
        raise DeliverySaleNotConfirmedError(details={**details, "status": sale.status})
    items, left = _remaining_by_item(session, ctx, sale.id)
    wanted: dict[UUID, tuple[Decimal, str | None]]
    if payload.lines is None:
        wanted = {item.id: (left[item.id], None) for item in items}
    else:
        _check_lines(payload.lines, left, items=items, details=details)
        given = {
            line.sale_item_id: (line.qty_delivered, line.observation) for line in payload.lines
        }
        wanted = {item.id: given.get(item.id, (Decimal("0"), None)) for item in items}
    if not any(qty > 0 for qty, _ in wanted.values()):
        raise DeliveryNothingToDeliverError(details=details)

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
    lines_repo = DeliveryNoteLineRepository(session, ctx)
    for item in items:
        qty, observation = wanted[item.id]
        lines_repo.add(
            DeliveryNoteLine(
                company_id=ctx.company_id,
                delivery_note_id=note.id,
                sale_item_id=item.id,
                qty_delivered=qty,
                observation=observation or None,
            )
        )
    _flush(session, details=details)
    session.refresh(note)
    return note


def update_note(
    session: Session, ctx: TenantContext, note_id: UUID, payload: DeliveryNoteUpdate
) -> DeliveryNote:
    note = get_note(session, ctx, note_id)
    # Même ordre de verrous que la création : la vente, puis le bon.
    sales_service.lock_sale(session, ctx, note.sale_id)
    note = _locked(session, ctx, note_id)
    details: dict[str, Any] = {"delivery_note_id": str(note.id)}
    if note.status not in OPEN_STATUSES:
        raise DeliveryNoteClosedError(details=details)
    for field in payload.model_fields_set & set(_FIELDS):
        setattr(note, field, getattr(payload, field) or None)
    if payload.show_prices is not None:
        note.show_prices = payload.show_prices
    if payload.lines is not None:
        _update_lines(session, ctx, note, payload.lines, details=details)
    _flush(session, details=details)
    session.refresh(note)
    return note


def _update_lines(
    session: Session,
    ctx: TenantContext,
    note: DeliveryNote,
    lines: Sequence[DeliveryLineInput],
    *,
    details: dict[str, Any],
) -> None:
    """Quantités et observations d'un bon ouvert ; les lignes non envoyées ne bougent pas.
    Le reste se compte sans ce bon : sa propre quantité reste disponible."""
    items, left = _remaining_by_item(session, ctx, note.sale_id, exclude_note_id=note.id)
    _check_lines(lines, left, items=items, details=details)
    lines_repo = DeliveryNoteLineRepository(session, ctx)
    current = lines_repo.for_note_for_update(note.id)
    after = {item_id: line.qty_delivered for item_id, line in current.items()}
    for line in lines:
        after[line.sale_item_id] = line.qty_delivered
    if not any(qty > 0 for qty in after.values()):
        raise DeliveryNothingToDeliverError(details=details)
    for line in lines:
        row = current.get(line.sale_item_id)
        if row is None:
            lines_repo.add(
                DeliveryNoteLine(
                    company_id=ctx.company_id,
                    delivery_note_id=note.id,
                    sale_item_id=line.sale_item_id,
                    qty_delivered=line.qty_delivered,
                    observation=line.observation or None,
                )
            )
        else:
            row.qty_delivered = line.qty_delivered
            row.observation = line.observation or None


def change_status(
    session: Session,
    ctx: TenantContext,
    note_id: UUID,
    payload: DeliveryStatusChange,
    *,
    ip_address: str | None = None,
) -> DeliveryNote:
    """En cours, livré (réserves comprises), annulé : un geste, écrit au journal. Le même
    statut ne change rien. Annuler un bon rend son reste à livrer."""
    note = get_note(session, ctx, note_id)
    sales_service.lock_sale(session, ctx, note.sale_id)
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
        note.reservations = payload.reservations or None
    _flush(session, details={"delivery_note_id": str(note.id)})
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="delivery_notes",
        entity_id=note.id,
        before=before,
        after={
            "status": target,
            "delivery_no": note.delivery_no,
            "lines": {
                str(item_id): str(line.qty_delivered)
                for item_id, line in DeliveryNoteLineRepository(session, ctx)
                .for_note(note.id)
                .items()
            },
            **({"reservations": note.reservations} if note.reservations else {}),
        },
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
        email=company.email,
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
