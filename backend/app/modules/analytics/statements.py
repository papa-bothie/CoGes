"""Relevé de compte d'un client (prompt 47, bloc A ; ADR 0143) et d'un fournisseur
(bloc E ; ADR 0144) : lecture composée et PDF.

Finance donne les mouvements des dettes (factures, règlements, retours déduits,
annulations, abandons) ; Sales le numéro de chaque vente et si elle est annulée ;
Customers le client. Restitution découpe la période dans le fuseau de la boutique et
cumule : aucun montant n'est recalculé autrement que par les dettes.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core import clock
from app.core.display import PAYMENT_METHODS
from app.core.tenancy import TenantContext
from app.modules.analytics import statement_documents
from app.modules.analytics.receipt_documents import short_no
from app.modules.analytics.schemas import (
    CustomerStatement,
    ReceiptSupplier,
    StatementKind,
    StatementLine,
    SupplierStatement,
)
from app.modules.analytics.service import PeriodInvertedError
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.finance import service as finance_service
from app.modules.finance.schemas import StoredPaymentMethod
from app.modules.finance.service import StatementMovement
from app.modules.inventory import service as inventory_service
from app.modules.sales import service as sales_service
from app.modules.sales.schemas import ReceiptCustomer
from app.modules.suppliers import service as suppliers_service

ZERO = Decimal("0.00")


def _invoice(sale_no: str | None) -> str:
    return f"facture n° {short_no(sale_no)}" if sale_no else "dette notée"


def label(
    kind: StatementKind, *, sale_no: str | None, receipt_no: str | None, method: str | None
) -> str:
    """La ligne en mots simples (ADR 0069), la même à l'écran et dans le PDF."""
    how = PAYMENT_METHODS.get(method, method) if method else None
    receipt = f", reçu n° {short_no(receipt_no)}" if receipt_no else ""
    invoice = _invoice(sale_no)
    match kind:
        case "invoice" | "delivery":
            return f"Facture n° {short_no(sale_no)}" if sale_no else "Dette notée"
        case "payment":
            return f"Règlement {how or ''}".rstrip() + f" ({invoice}{receipt})"
        case "offset":
            return f"Retour déduit ({invoice})"
        case "payment_cancelled":
            if method == "offset":
                return f"Retour déduit annulé ({invoice})"
            return f"Règlement annulé ({invoice}{receipt})"
        case "write_off":
            return f"Dette abandonnée ({invoice})"
        case "sale_cancelled":
            return f"Vente annulée ({invoice})"


def supplier_label(
    kind: StatementKind, *, delivered: str | None, receipt_no: str | None, method: str | None
) -> str:
    """La ligne d'un relevé fournisseur en mots simples : « Livraison du 12/11/2026 »,
    « Paiement Espèces (livraison du 12/11/2026, pièce n° 3) » (ADR 0144)."""
    how = PAYMENT_METHODS.get(method, method) if method else None
    slip = f", pièce n° {short_no(receipt_no)}" if receipt_no else ""
    what = f"livraison du {delivered}" if delivered else "dette notée"
    match kind:
        case "invoice" | "delivery":
            return f"Livraison du {delivered}" if delivered else "Dette notée"
        case "payment":
            return f"Paiement {how or ''}".rstrip() + f" ({what}{slip})"
        case "offset":
            return f"Retour déduit ({what})"
        case "payment_cancelled":
            return f"Paiement annulé ({what}{slip})"
        case "write_off" | "sale_cancelled":
            return f"Dette abandonnée ({what})"


def default_start(
    session: Session,
    ctx: TenantContext,
    customer_id: UUID | None,
    tz: str,
    *,
    supplier_id: UUID | None = None,
) -> date:
    """Le jour de la plus ancienne facture (ou livraison) non soldée ; sinon le 1er du
    mois."""
    debts = finance_service.open_debts_of_party(
        session, ctx, customer_id=customer_id, supplier_id=supplier_id
    )
    today = clock.today_in(tz)
    if not debts:
        return today.replace(day=1)
    return min(debt.created_at for debt in debts).astimezone(ZoneInfo(tz)).date()


def build_statement(
    session: Session,
    ctx: TenantContext,
    customer_id: UUID,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
) -> CustomerStatement:
    """Relevé d'un client ; 404 pour un client d'une autre entreprise."""
    customer = customers_service.get_customer(session, ctx, customer_id)
    tz = companies_service.get_timezone(session, ctx)
    zone = ZoneInfo(tz)
    start, end = _period(session, ctx, tz, period_from, period_to, customer_id=customer_id)
    moves = finance_service.customer_statement_movements(session, ctx, customer_id)
    heads = sales_service.invoice_heads(
        session, ctx, list({move.sale_id for move in moves if move.sale_id is not None})
    )

    def describe(move: StatementMovement) -> tuple[StatementKind, str, str | None]:
        head = heads.get(move.sale_id) if move.sale_id is not None else None
        kind = (
            "sale_cancelled"
            if move.kind == "write_off" and head and head.cancelled
            else cast(StatementKind, move.kind)
        )
        sale_no = head.sale_no if head else None
        text = label(kind, sale_no=sale_no, receipt_no=move.receipt_no, method=move.method)
        return kind, text, sale_no

    opening, lines = _cumulate(moves, start, end, zone, describe)
    debit_total = sum((line.debit for line in lines), ZERO)
    credit_total = sum((line.credit for line in lines), ZERO)
    return CustomerStatement(
        company=sales_service.receipt_company(session, ctx),
        customer=ReceiptCustomer(
            id=customer.id, code=customer.code, name=customer.name, phone=customer.phone
        ),
        period_from=start,
        period_to=end,
        opening_balance=opening,
        total_debit=debit_total,
        total_credit=credit_total,
        closing_balance=opening + debit_total - credit_total,
        lines=lines,
    )


def _cumulate(
    moves: Sequence[StatementMovement],
    start: date,
    end: date,
    zone: ZoneInfo,
    describe: Callable[[StatementMovement], tuple[StatementKind, str, str | None]],
) -> tuple[Decimal, list[StatementLine]]:
    """Solde au début (tout ce qui précède `start`) et lignes de la période, chacune avec
    le reste dû juste après elle. Les jours se lisent dans le fuseau de la boutique."""
    opening = ZERO
    balance = ZERO
    lines: list[StatementLine] = []
    for move in moves:
        day = move.at.astimezone(zone).date()
        signed = move.amount if move.debit else -move.amount
        if day < start:
            opening += signed
            balance = opening
            continue
        if day > end:
            break
        balance += signed
        kind, text, sale_no = describe(move)
        lines.append(
            StatementLine(
                at=move.at,
                kind=kind,
                label=text,
                debt_id=move.debt_id,
                sale_id=move.sale_id,
                sale_no=sale_no,
                settlement_id=move.settlement_id,
                receipt_no=move.receipt_no,
                method=cast(StoredPaymentMethod | None, move.method),
                debit=move.amount if move.debit else ZERO,
                credit=ZERO if move.debit else move.amount,
                balance=balance,
            )
        )
    return opening, lines


def _period(
    session: Session,
    ctx: TenantContext,
    tz: str,
    period_from: date | None,
    period_to: date | None,
    *,
    customer_id: UUID | None = None,
    supplier_id: UUID | None = None,
) -> tuple[date, date]:
    end = period_to or clock.today_in(tz)
    start = period_from or min(
        default_start(session, ctx, customer_id, tz, supplier_id=supplier_id), end
    )
    if start > end:
        raise PeriodInvertedError(details={"from": start.isoformat(), "to": end.isoformat()})
    return start, end


def supplier_party(session: Session, ctx: TenantContext, supplier_id: UUID) -> ReceiptSupplier:
    """Le fournisseur vivant (404 sinon, autre entreprise comprise)."""
    supplier = suppliers_service.get_supplier(session, ctx, supplier_id)
    return ReceiptSupplier(
        id=supplier.id, code=supplier.code, name=supplier.name, phone=supplier.phone
    )


def build_supplier_statement(
    session: Session,
    ctx: TenantContext,
    supplier_id: UUID,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
) -> SupplierStatement:
    """Relevé d'un fournisseur : ce que la boutique lui doit (ADR 0144) ; 404 pour un
    fournisseur d'une autre entreprise."""
    supplier = supplier_party(session, ctx, supplier_id)
    tz = companies_service.get_timezone(session, ctx)
    zone = ZoneInfo(tz)
    start, end = _period(session, ctx, tz, period_from, period_to, supplier_id=supplier_id)
    moves = finance_service.statement_movements(session, ctx, supplier_id=supplier_id)
    debt_ids = list({move.debt_id for move in moves})
    delivered = inventory_service.delivery_lines(session, ctx, debt_ids)
    opened: dict[UUID, datetime] = {
        move.debt_id: move.at for move in moves if move.kind == "invoice"
    }

    def describe(move: StatementMovement) -> tuple[StatementKind, str, str | None]:
        kind: StatementKind = (
            "delivery" if move.kind == "invoice" else cast(StatementKind, move.kind)
        )
        day = (
            f"{opened[move.debt_id].astimezone(zone):%d/%m/%Y}"
            if move.debt_id in delivered and move.debt_id in opened
            else None
        )
        text = supplier_label(kind, delivered=day, receipt_no=move.receipt_no, method=move.method)
        return kind, text, None

    opening, lines = _cumulate(moves, start, end, zone, describe)
    debit_total = sum((line.debit for line in lines), ZERO)
    credit_total = sum((line.credit for line in lines), ZERO)
    return SupplierStatement(
        company=sales_service.receipt_company(session, ctx),
        supplier=supplier,
        period_from=start,
        period_to=end,
        opening_balance=opening,
        total_debit=debit_total,
        total_credit=credit_total,
        closing_balance=opening + debit_total - credit_total,
        lines=lines,
    )


@dataclass(frozen=True, slots=True)
class StatementPdf:
    filename: str
    content: bytes


def statement_pdf(
    session: Session,
    ctx: TenantContext,
    customer_id: UUID,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
) -> StatementPdf:
    """Le relevé en A4 vert, depuis la même lecture que l'écran."""
    statement = build_statement(
        session, ctx, customer_id, period_from=period_from, period_to=period_to
    )
    tz = companies_service.get_timezone(session, ctx)
    return StatementPdf(
        statement_documents.filename(statement),
        statement_documents.render_statement(
            statement, logo_png=companies_service.logo_png(session, ctx), tz=tz
        ),
    )


def supplier_statement_pdf(
    session: Session,
    ctx: TenantContext,
    supplier_id: UUID,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
) -> StatementPdf:
    """Le relevé fournisseur en A4 vert, depuis la même lecture que l'écran."""
    statement = build_supplier_statement(
        session, ctx, supplier_id, period_from=period_from, period_to=period_to
    )
    tz = companies_service.get_timezone(session, ctx)
    return StatementPdf(
        statement_documents.supplier_filename(statement),
        statement_documents.render_supplier_statement(
            statement, logo_png=companies_service.logo_png(session, ctx), tz=tz
        ),
    )
