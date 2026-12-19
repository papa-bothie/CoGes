"""Façade de services du module Quotes (prompt 45, bloc D, ADR 0136).

Un devis est une **proposition** : il n'a d'effet ni sur le stock, ni sur la caisse, ni
sur les dettes, ni sur les rapports de ventes (D5). Il ne touche qu'à ses deux tables.

Quotes est au-dessus de Sales : il lit Products, Customers, Companies et Sales par leurs
façades. « Transformer en vente » ouvre un **brouillon** de vente prérempli
(`sales_service.open_draft_for_quote`) ; c'est la confirmation de cette vente, par la
route habituelle, qui passe le devis en « transformé » dans la même transaction
(trigger `sale_confirm_converts_quote`) : Sales n'a jamais à connaître Quotes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import clock, pdf_a4, units
from app.core.audit import AuditAction, audit_critical
from app.core.codes import DOCUMENT_PREFIXES, DOCUMENT_WIDTH, next_document_number
from app.core.errors import BusinessRuleError, NotFoundError, constraint_name, sqlstate
from app.core.tenancy import TenantContext
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.products import service as products_service
from app.modules.quotes import discount, documents
from app.modules.quotes.models import Quote, QuoteLine
from app.modules.quotes.repository import QuoteLineRepository, QuoteRepository
from app.modules.quotes.schemas import (
    CONVERTIBLE_STATUSES,
    EDITABLE_STATUSES,
    EXPIRING_STATUSES,
    GlobalDiscountInput,
    GlobalDiscountRead,
    QuoteConversion,
    QuoteCreate,
    QuoteDetail,
    QuoteLineInput,
    QuoteLineRead,
    QuoteRead,
    QuoteSaleLink,
    QuoteStatus,
    QuoteStatusChange,
    QuoteTaxLine,
    QuoteUpdate,
)
from app.modules.sales import service as sales_service

#: Type de document numéroté par `document_counters` (ADR 0021) : `DEV-000001`.
DOCUMENT_TYPE = "quote"
#: Jours avant l'expiration où le commerçant est prévenu (D6).
REMINDER_DAYS = 3

#: Changements de statut à la main : vers quoi, depuis quoi (D4).
TRANSITIONS: dict[str, frozenset[str]] = {
    "sent": frozenset({"draft"}),
    "negotiating": frozenset({"sent", "accepted"}),
    "accepted": frozenset({"draft", "sent", "negotiating"}),
    "refused": frozenset({"draft", "sent", "negotiating", "accepted"}),
}

# --------------------------------------------------------------- erreurs métier


class QuoteNotEditableError(BusinessRuleError):
    code = "quote_not_editable"
    default_message = "Ce devis ne se modifie plus : il est transformé, refusé ou expiré."


class QuoteNotConvertibleError(BusinessRuleError):
    code = "quote_not_convertible"
    default_message = (
        "Ce devis ne peut pas devenir une vente : il doit être envoyé, en négociation ou accepté."
    )


class QuoteEmptyError(BusinessRuleError):
    code = "quote_empty"
    default_message = "Ajoutez au moins un article au devis."


class QuoteStatusChangeError(BusinessRuleError):
    code = "quote_status_invalid"
    default_message = "Ce changement de statut n'est pas possible pour ce devis."


class QuoteDiscountExceedsLineError(BusinessRuleError):
    code = "discount_exceeds_line"
    default_message = "La remise d'une ligne dépasse son montant."


class QuoteGlobalDiscountTooLargeError(BusinessRuleError):
    code = "global_discount_exceeds_total"
    default_message = "La remise globale dépasse le total du devis."


_CHECK_VIOLATION = "23514"
#: `quotes_guard` (verrou d'un devis transformé) et `quote_lines_guard` (lignes figées).
_QUOTE_LOCKED = "CG061"
_QUOTE_LINES_FROZEN = "CG062"


def _flush(session: Session, *, details: dict[str, Any]) -> None:
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        state = sqlstate(exc)
        if state in (_QUOTE_LOCKED, _QUOTE_LINES_FROZEN):
            raise QuoteNotEditableError(details=details) from exc
        if state == _CHECK_VIOLATION and constraint_name(exc) == "quote_lines_discount_bounds":
            raise QuoteDiscountExceedsLineError(details=details) from exc
        raise


# ------------------------------------------------------------------- dates


def today(session: Session, ctx: TenantContext) -> date:
    """La date du jour dans le fuseau de l'entreprise (horloge figée comprise)."""
    return clock.today_in(companies_service.get_timezone(session, ctx))


def effective_status(quote: Quote, on: date, *, drafting: bool = False) -> str:
    """Le statut tel qu'il est vraiment : un devis échu est expiré, même avant la nuit.

    `drafting` : sa vente est un brouillon en cours. Il n'expire pas alors : le commerçant
    l'a transformé avant l'échéance, la vente se confirme encore le lendemain.
    """
    if drafting:
        return quote.status
    if quote.status in EXPIRING_STATUSES and quote.valid_until < on:
        return "expired"
    return quote.status


# ------------------------------------------------------------------- lectures


def get_quote(session: Session, ctx: TenantContext, quote_id: UUID) -> Quote:
    """Devis du tenant courant. Celui d'une autre entreprise donne 404."""
    quote = QuoteRepository(session, ctx).get(quote_id)
    if quote is None:
        raise NotFoundError("Devis introuvable.")
    return quote


def _locked(session: Session, ctx: TenantContext, quote_id: UUID) -> Quote:
    quote = QuoteRepository(session, ctx).get_for_update(quote_id)
    if quote is None:
        raise NotFoundError("Devis introuvable.")
    return quote


def quote_number_of(term: str) -> str | None:
    """« DEV-000012 », « dev-12 » ou « 12 » → « DEV-000012 » ; sinon `None`."""
    cleaned = term.strip().upper()
    prefix = DOCUMENT_PREFIXES[DOCUMENT_TYPE]
    if cleaned.startswith(f"{prefix}-"):
        cleaned = cleaned[len(prefix) + 1 :]
    if not cleaned.isdigit() or len(cleaned) > DOCUMENT_WIDTH:
        return None
    return f"{prefix}-{int(cleaned):0{DOCUMENT_WIDTH}d}"


def list_quotes(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    statuses: Sequence[QuoteStatus],
    search: str | None,
) -> tuple[Sequence[Quote], int]:
    term = search.strip() if search else None
    term = term or None
    customer_ids = customers_service.ids_matching(session, ctx, term) if term else []
    # Un devis échu non encore passé par la nuit se range déjà avec les expirés.
    wanted: set[str] = set(statuses)
    if "expired" in wanted:
        wanted |= EXPIRING_STATUSES
    return QuoteRepository(session, ctx).page_filtered(
        page=page,
        page_size=page_size,
        statuses=sorted(wanted),
        search=term,
        number=quote_number_of(term) if term else None,
        customer_ids=customer_ids,
    )


def build_page(session: Session, ctx: TenantContext, quotes: Sequence[Quote]) -> list[QuoteRead]:
    on = today(session, ctx)
    ids = [quote.id for quote in quotes]
    amounts = QuoteLineRepository(session, ctx).amounts_for_quotes(ids)
    sales = sales_service.sales_of_quotes(session, ctx, ids)
    names = customers_service.names_by_ids(
        session, ctx, [q.customer_id for q in quotes if q.customer_id is not None]
    )
    return [
        _read(
            quote,
            on=on,
            totals=_totals(quote, [discount.PricedLine(*row) for row in amounts[quote.id]]),
            sale=sales.get(quote.id),
            names=names,
        )
        for quote in quotes
    ]


def build_detail(session: Session, ctx: TenantContext, quote: Quote) -> QuoteDetail:
    (head,) = build_page(session, ctx, [quote])
    lines = QuoteLineRepository(session, ctx).live_for(quote.id)
    return QuoteDetail(
        **head.model_dump(),
        tax_breakdown=tax_breakdown(lines, totals_of(quote, lines)),
        lines=[
            QuoteLineRead(
                id=line.id,
                position=line.position,
                product_id=line.product_id,
                label=line.label,
                unit=line.unit,
                qty=line.qty,
                unit_price=line.unit_price,
                discount=line.discount,
                tax_rate=line.tax_rate,
                net_amount=line.net_amount,
                tax_amount=line.tax_amount,
                line_total=line.line_total,
            )
            for line in lines
        ],
    )


def _priced(lines: Sequence[QuoteLine]) -> list[discount.PricedLine]:
    return [
        discount.PricedLine(
            qty=line.qty,
            unit_price=line.unit_price,
            discount=line.discount,
            tax_rate=line.tax_rate,
            whole_franc=line.tax_whole_franc,
        )
        for line in lines
    ]


def tax_breakdown(lines: Sequence[QuoteLine], totals: discount.QuoteTotals) -> list[QuoteTaxLine]:
    """TVA par taux, remise globale répartie : la somme est le `tax_total` du devis."""
    groups: dict[Decimal, tuple[Decimal, Decimal]] = {}
    for line, net, tax in zip(lines, totals.nets, totals.taxes, strict=True):
        if line.tax_rate <= 0:
            continue
        base, total = groups.get(line.tax_rate, (Decimal("0"), Decimal("0")))
        groups[line.tax_rate] = (base + net, total + tax)
    return [
        QuoteTaxLine(rate=rate, base=base, tax=tax) for rate, (base, tax) in sorted(groups.items())
    ]


def totals_of(quote: Quote, lines: Sequence[QuoteLine]) -> discount.QuoteTotals:
    """Totaux du devis depuis ses lignes chargées (voir `_totals`)."""
    return _totals(quote, _priced(lines))


def _totals(quote: Quote, priced: Sequence[discount.PricedLine]) -> discount.QuoteTotals:
    """Totaux du devis, remise globale répartie : ceux de la vente qu'il deviendra.

    Une remise devenue trop grande (lignes retirées depuis) est refusée à l'écriture ; si
    une ancienne donnée la portait quand même, la lecture la borne au hors-taxe.
    """
    try:
        return discount.compute(
            priced, amount=quote.global_discount_amount, rate=quote.global_discount_rate
        )
    except discount.GlobalDiscountTooLargeError as exc:
        return discount.compute(priced, amount=exc.base, rate=None)


def _read(
    quote: Quote,
    *,
    on: date,
    totals: discount.QuoteTotals,
    sale: Any,
    names: dict[UUID, str],
) -> QuoteRead:
    status = effective_status(quote, on, drafting=sale is not None and sale.status == "draft")
    expires = (quote.valid_until - on).days if status in EXPIRING_STATUSES else None
    return QuoteRead(
        id=quote.id,
        quote_no=quote.quote_no,
        status=status,
        customer_id=quote.customer_id,
        customer_name=(
            names.get(quote.customer_id) if quote.customer_id is not None else quote.customer_name
        ),
        customer_phone=quote.customer_phone,
        is_quick_customer=quote.customer_id is None,
        issued_on=quote.issued_on,
        valid_until=quote.valid_until,
        validity_days=(quote.valid_until - quote.issued_on).days,
        expires_in_days=expires,
        note=quote.note,
        subtotal=totals.subtotal,
        discount_total=totals.discount_total,
        global_discount=None
        if quote.global_discount_amount is None and quote.global_discount_rate is None
        else GlobalDiscountRead(
            amount=quote.global_discount_amount, rate=quote.global_discount_rate
        ),
        global_discount_total=totals.global_discount,
        tax_total=totals.tax_total,
        total=totals.total,
        line_count=totals.line_count,
        sale=None
        if sale is None
        else QuoteSaleLink(id=sale.id, sale_no=sale.sale_no, status=sale.status),
        sent_at=quote.sent_at,
        converted_at=quote.converted_at,
        created_at=quote.created_at,
        editable=status in EDITABLE_STATUSES,
        convertible=status in CONVERTIBLE_STATUSES and totals.line_count > 0,
        with_vat=quote.with_vat,
    )


# ------------------------------------------------------------------- écritures


def _write_lines(
    session: Session, ctx: TenantContext, quote: Quote, inputs: Sequence[QuoteLineInput]
) -> None:
    """Remplace les lignes vivantes : les anciennes sont retirées, jamais effacées (T36).

    Libellé, unité et taux sont figés à l'écriture ; un prix omis est celui du catalogue
    du moment. Le taux suit la règle des ventes (paramètre d'entreprise d'abord).
    """
    repository = QuoteLineRepository(session, ctx)
    now = datetime.now(UTC)
    for old in repository.live_for(quote.id):
        old.removed_at = now
    _flush(session, details={"quote_id": str(quote.id)})

    summaries = products_service.get_summaries(session, ctx, [line.product_id for line in inputs])
    for position, line in enumerate(inputs, start=1):
        price = products_service.assert_sellable(session, ctx, line.product_id)
        summary = summaries[line.product_id]
        units.assert_fits(summary.unit, line.qty, product_id=line.product_id)
        tax_rate, whole_franc = sales_service.quote_line_tax(
            session, ctx, line.product_id, with_vat=quote.with_vat
        )
        repository.add(
            QuoteLine(
                company_id=ctx.company_id,
                quote_id=quote.id,
                position=position,
                product_id=line.product_id,
                label=summary.name,
                unit=summary.unit,
                qty=line.qty,
                unit_price=price.unit_price if line.unit_price is None else line.unit_price,
                discount=line.discount,
                tax_rate=tax_rate,
                tax_whole_franc=whole_franc,
            )
        )
    _flush(session, details={"quote_id": str(quote.id)})


def _set_customer(
    session: Session,
    ctx: TenantContext,
    quote: Quote,
    *,
    customer_id: UUID | None,
    name: str | None,
    phone: str | None,
) -> None:
    if customer_id is not None:
        customers_service.assert_exists(session, ctx, customer_id)
        quote.customer_id, quote.customer_name, quote.customer_phone = customer_id, None, None
    else:
        quote.customer_id, quote.customer_name, quote.customer_phone = None, name, phone


def _set_global_discount(quote: Quote, value: GlobalDiscountInput | None) -> None:
    quote.global_discount_amount = None if value is None else value.amount
    quote.global_discount_rate = None if value is None else value.rate


def _check_global_discount(session: Session, ctx: TenantContext, quote: Quote) -> None:
    """Une remise globale en montant ne dépasse jamais le hors-taxe des lignes."""
    if quote.global_discount_amount is None:
        return
    lines = QuoteLineRepository(session, ctx).live_for(quote.id)
    try:
        discount.compute(_priced(lines), amount=quote.global_discount_amount, rate=None)
    except discount.GlobalDiscountTooLargeError as exc:
        raise QuoteGlobalDiscountTooLargeError(
            details={
                "quote_id": str(quote.id),
                "global_discount": str(exc.discount),
                "lines_total": str(exc.base),
            }
        ) from exc


def _with_vat(
    session: Session, ctx: TenantContext, quote: Quote, wanted: bool | None
) -> bool | None:
    """« Avec TVA » du devis (ADR 0147) : la case envoyée, sinon celle du client.

    Hors du mode « clients entreprises », toujours `None`. Un client rapide n'a pas de
    fiche, donc pas de case : sans TVA, sauf si le commerçant la coche.
    """
    default = sales_service.with_vat_for_customer(session, ctx, quote.customer_id)
    if default is None:
        return None
    return default if wanted is None else wanted


def _retax_lines(session: Session, ctx: TenantContext, quote: Quote) -> None:
    """Taux et arrondi des lignes vivantes, après un changement de « Avec TVA »."""
    for line in QuoteLineRepository(session, ctx).live_for(quote.id):
        line.tax_rate, line.tax_whole_franc = sales_service.quote_line_tax(
            session, ctx, line.product_id, with_vat=quote.with_vat
        )
    _flush(session, details={"quote_id": str(quote.id)})


def create_quote(session: Session, ctx: TenantContext, payload: QuoteCreate) -> Quote:
    """Nouveau devis brouillon, numéroté tout de suite (comme une vente, ADR 0021)."""
    issued = today(session, ctx)
    quote = Quote(
        company_id=ctx.company_id,
        quote_no=next_document_number(session, ctx, DOCUMENT_TYPE),
        issued_on=issued,
        valid_until=issued + timedelta(days=payload.validity_days),
        note=payload.note or None,
        status="draft",
        created_by=ctx.user_id,
    )
    _set_customer(
        session,
        ctx,
        quote,
        customer_id=payload.customer_id,
        name=payload.customer_name,
        phone=payload.customer_phone,
    )
    _set_global_discount(quote, payload.global_discount)
    quote.with_vat = _with_vat(session, ctx, quote, payload.with_vat)
    QuoteRepository(session, ctx).add(quote)
    _flush(session, details={})
    if payload.lines:
        _write_lines(session, ctx, quote, payload.lines)
    _check_global_discount(session, ctx, quote)
    session.refresh(quote)
    return quote


def _drafting(session: Session, ctx: TenantContext, quote: Quote) -> bool:
    return quote.id in sales_service.quotes_with_live_draft(session, ctx, [quote.id])


def _assert_editable(quote: Quote, on: date, *, drafting: bool) -> None:
    status = effective_status(quote, on, drafting=drafting)
    if status not in EDITABLE_STATUSES:
        raise QuoteNotEditableError(details={"quote_id": str(quote.id), "status": status})


def update_quote(
    session: Session, ctx: TenantContext, quote_id: UUID, payload: QuoteUpdate
) -> Quote:
    """Modifie un devis tant qu'il n'est ni transformé, ni refusé, ni expiré (D4)."""
    quote = _locked(session, ctx, quote_id)
    _assert_editable(quote, today(session, ctx), drafting=_drafting(session, ctx, quote))
    fields = payload.model_fields_set
    if fields & {"customer_id", "customer_name", "customer_phone"}:
        _set_customer(
            session,
            ctx,
            quote,
            customer_id=payload.customer_id,
            name=payload.customer_name,
            phone=payload.customer_phone,
        )
    if payload.validity_days is not None:
        quote.valid_until = quote.issued_on + timedelta(days=payload.validity_days)
    if "note" in fields:
        quote.note = payload.note or None
    if "global_discount" in fields:
        _set_global_discount(quote, payload.global_discount)
    retax = False
    if "with_vat" in fields or fields & {"customer_id", "customer_name", "customer_phone"}:
        before = quote.with_vat
        quote.with_vat = _with_vat(session, ctx, quote, payload.with_vat)
        retax = quote.with_vat != before
    _flush(session, details={"quote_id": str(quote.id)})
    if payload.lines is not None:
        _write_lines(session, ctx, quote, payload.lines)
    elif retax:
        _retax_lines(session, ctx, quote)
    _check_global_discount(session, ctx, quote)
    session.refresh(quote)
    return quote


def change_status(
    session: Session,
    ctx: TenantContext,
    quote_id: UUID,
    payload: QuoteStatusChange,
    *,
    ip_address: str | None = None,
) -> Quote:
    """Envoyé, en négociation, accepté, refusé. Même statut : rien ne change.

    Le journal le garde (audit critique) : un devis accepté ou refusé engage la boutique
    auprès du client.
    """
    quote = _locked(session, ctx, quote_id)
    on = today(session, ctx)
    current = effective_status(quote, on, drafting=_drafting(session, ctx, quote))
    target = payload.status
    if current == target:
        return quote
    if current not in TRANSITIONS[target]:
        raise QuoteStatusChangeError(
            details={"quote_id": str(quote.id), "status": current, "target": target}
        )
    if target != "refused" and not QuoteLineRepository(session, ctx).live_for(quote.id):
        raise QuoteEmptyError(details={"quote_id": str(quote.id)})
    before = {"status": current}
    quote.status = target
    if target == "sent" and quote.sent_at is None:
        quote.sent_at = datetime.now(UTC)
    _flush(session, details={"quote_id": str(quote.id)})
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="quotes",
        entity_id=quote.id,
        before=before,
        after={"status": target, "quote_no": quote.quote_no},
        ip_address=ip_address,
    )
    return quote


def duplicate_quote(session: Session, ctx: TenantContext, quote_id: UUID) -> Quote:
    """Nouveau brouillon, nouveau numéro, mêmes client et lignes, prix du catalogue (D8).

    Sans remise : ni de ligne, ni globale.
    """
    source = get_quote(session, ctx, quote_id)
    lines = QuoteLineRepository(session, ctx).live_for(source.id)
    return create_quote(
        session,
        ctx,
        QuoteCreate(
            customer_id=source.customer_id,
            customer_name=source.customer_name,
            customer_phone=source.customer_phone,
            validity_days=(source.valid_until - source.issued_on).days,
            note=source.note,
            with_vat=source.with_vat,
            lines=[
                QuoteLineInput(product_id=line.product_id, qty=line.qty, discount=Decimal("0"))
                for line in lines
            ],
        ),
    )


def convert_quote(session: Session, ctx: TenantContext, quote_id: UUID) -> QuoteConversion:
    """Ouvre le brouillon de vente prérempli, ou rouvre celui qui existe déjà (D7).

    Le devis est verrouillé : deux appuis simultanés ouvrent un seul brouillon. Rien n'est
    vendu ici : la vente se confirme sur l'écran de vente, après les retouches du
    commerçant, et c'est cette confirmation qui passe le devis en « transformé ».
    Client rapide : il reste en attente sur le brouillon ; sa fiche est retrouvée par le
    téléphone ou créée à la confirmation de la vente, jamais ici.
    """
    quote = _locked(session, ctx, quote_id)
    existing = sales_service.live_sale_for_quote(session, ctx, quote.id)
    status = effective_status(
        quote,
        today(session, ctx),
        drafting=existing is not None and existing.status == "draft",
    )
    if status not in CONVERTIBLE_STATUSES:
        raise QuoteNotConvertibleError(details={"quote_id": str(quote.id), "status": status})
    if existing is not None:
        return QuoteConversion(sale_id=existing.id, sale_no=existing.sale_no)
    lines = QuoteLineRepository(session, ctx).live_for(quote.id)
    if not lines:
        raise QuoteEmptyError(details={"quote_id": str(quote.id)})
    _check_global_discount(session, ctx, quote)
    # La vente n'a pas de remise globale : sa part s'ajoute à la remise de chaque ligne,
    # et le total de la vente est celui du devis (TVA recalculée par ligne, à l'identique).
    shares = totals_of(quote, lines).shares
    pending = (
        None
        if quote.customer_id is not None or quote.customer_name is None
        else (quote.customer_name, quote.customer_phone)
    )
    sale = sales_service.open_draft_for_quote(
        session,
        ctx,
        quote_id=quote.id,
        customer_id=quote.customer_id,
        pending_customer=pending,
        with_vat=quote.with_vat,
        lines=[
            sales_service.QuoteDraftLine(
                product_id=line.product_id,
                qty=line.qty,
                unit_price=line.unit_price,
                discount=line.discount + share,
            )
            for line, share in zip(lines, shares, strict=True)
        ],
    )
    return QuoteConversion(sale_id=sale.id, sale_no=sale.sale_no)


# ------------------------------------------------------------------- nuit


@dataclass(frozen=True, slots=True)
class ExpiringQuote:
    quote_id: UUID
    quote_no: str
    #: Jours avant l'expiration : 3 d'habitude, moins après une nuit manquée.
    days_left: int


def expire_overdue(session: Session, ctx: TenantContext, on: date | None = None) -> int:
    """Passe en « expiré » les devis échus encore ouverts. Idempotent : rend le compte.

    Un devis dont la vente est un brouillon en cours n'expire pas : transformé le soir, il
    se confirme encore le lendemain matin (ADR 0136).
    """
    reference = on or today(session, ctx)
    candidates = QuoteRepository(session, ctx).to_expire(reference)
    drafting = sales_service.quotes_with_live_draft(
        session, ctx, [quote.id for quote in candidates]
    )
    quotes = [quote for quote in candidates if quote.id not in drafting]
    for quote in quotes:
        quote.status = "expired"
    _flush(session, details={})
    return len(quotes)


def take_reminders(
    session: Session, ctx: TenantContext, on: date | None = None
) -> list[ExpiringQuote]:
    """Devis envoyés ou en négociation qui expirent dans 3 jours ou moins, jamais relancés.

    Marqués relancés dans la même transaction que l'alerte : une seule relance par devis,
    même si la nuit passe deux fois (ou rattrape une nuit manquée).
    """
    reference = on or today(session, ctx)
    candidates = QuoteRepository(session, ctx).to_remind(
        reference, reference + timedelta(days=REMINDER_DAYS)
    )
    # En cours de vente : inutile de relancer le client.
    drafting = sales_service.quotes_with_live_draft(
        session, ctx, [quote.id for quote in candidates]
    )
    quotes = [quote for quote in candidates if quote.id not in drafting]
    now = datetime.now(UTC)
    for quote in quotes:
        quote.reminded_at = now
    _flush(session, details={})
    return [
        ExpiringQuote(quote.id, quote.quote_no, (quote.valid_until - reference).days)
        for quote in quotes
    ]


# ------------------------------------------------------------------- PDF


def shop_header(session: Session, ctx: TenantContext) -> pdf_a4.A4Shop:
    """L'en-tête de la boutique du gabarit A4 (le même que la facture).

    Sans le message de bas de ticket : il reste au ticket et à la facture, pas au devis.
    """
    company = companies_service.get_current_company(session, ctx)
    return pdf_a4.A4Shop(
        name=company.name,
        currency=company.currency,
        address=company.address,
        phone=company.phone,
        ninea=company.ninea,
        rc=company.rc,
        receipt_footer=None,
        email=company.email,
    )


def quote_pdf(session: Session, ctx: TenantContext, quote_id: UUID) -> sales_service.PdfDocument:
    """Le devis en PDF A4 (D9), depuis la même lecture que l'écran."""
    detail = build_detail(session, ctx, get_quote(session, ctx, quote_id))
    shop = shop_header(session, ctx)
    summaries = products_service.get_summaries(
        session, ctx, [line.product_id for line in detail.lines]
    )
    content = documents.render_quote(
        detail,
        shop=shop,
        logo_png=companies_service.logo_png(session, ctx),
        descriptions={str(key): value.description for key, value in summaries.items()},
    )
    return sales_service.PdfDocument(
        documents.filename("Devis", detail.quote_no, shop.name), content
    )
