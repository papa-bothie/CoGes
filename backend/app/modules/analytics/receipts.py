"""Reçus de règlement (prompt 47, bloc R ; ADR 0142) : lecture composée et PDF.

Finance donne le règlement, ses parts et ses lignes figées ; Sales le numéro et la date de
chaque vente (immuables une fois confirmée) et l'en-tête de la boutique ; Customers le
client ; Users le prénom de qui a encaissé. Restitution assemble, comme les fiches des
personnes (ADR 0072) : Finance ne lit jamais les ventes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.core.tenancy import TenantContext
from app.modules.analytics import receipt_documents
from app.modules.analytics.schemas import (
    ReceiptPage,
    ReceiptRow,
    ReceiptSupplier,
    SettlementReceipt,
    SettlementReceiptLine,
    SettlementReceiptPart,
    SupplierPaymentSlip,
    SupplierSlipLine,
)
from app.modules.analytics.service import delivery_names
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.finance import service as finance_service
from app.modules.finance.schemas import SettlementRead
from app.modules.sales import service as sales_service
from app.modules.sales.schemas import ReceiptCustomer
from app.modules.suppliers import service as suppliers_service
from app.modules.users import service as users_service


def _not_found(settlement_id: UUID) -> NotFoundError:
    return NotFoundError("Reçu introuvable.", details={"settlement_id": str(settlement_id)})


def _cancelled(settlement: SettlementRead) -> bool:
    return bool(settlement.payments) and all(payment.cancelled for payment in settlement.payments)


def _first_name(session: Session, ctx: TenantContext, settlement: SettlementRead) -> str | None:
    """Prénom de qui a encaissé ou payé ; `None` si le compte n'existe plus."""
    if settlement.created_by is None:
        return None
    full_name = users_service.names_by_id(session, ctx, [settlement.created_by]).get(
        settlement.created_by
    )
    return full_name.split()[0] if full_name else None


def build_receipt(session: Session, ctx: TenantContext, settlement_id: UUID) -> SettlementReceipt:
    """Le reçu d'un encaissement client ; 404 pour un paiement fournisseur ou un autre
    tenant."""
    settlement = finance_service.get_settlement(session, ctx, settlement_id)
    if (
        settlement.receipt_no is None
        or settlement.customer_id is None
        or settlement.balance_after is None
    ):
        raise _not_found(settlement_id)
    customer_id = settlement.customer_id
    live = customers_service.get_many(session, ctx, [customer_id])
    customer = (
        ReceiptCustomer(id=live[0].id, code=live[0].code, name=live[0].name, phone=live[0].phone)
        if live
        else ReceiptCustomer(id=customer_id, code=None, name="Client supprimé", phone=None)
    )
    heads = sales_service.invoice_heads(
        session, ctx, [line.sale_id for line in settlement.lines if line.sale_id is not None]
    )
    return SettlementReceipt(
        settlement_id=settlement.id,
        receipt_no=settlement.receipt_no,
        received_at=settlement.created_at,
        cancelled=_cancelled(settlement),
        company=sales_service.receipt_company(session, ctx),
        customer=customer,
        received_by=_first_name(session, ctx, settlement),
        parts=[
            SettlementReceiptPart(
                method=payment.method, amount=payment.amount, cancelled=payment.cancelled
            )
            for payment in settlement.payments
        ],
        amount=settlement.amount,
        lines=[
            SettlementReceiptLine(
                debt_id=line.debt_id,
                sale_id=line.sale_id,
                sale_no=heads[line.sale_id].sale_no if line.sale_id in heads else None,
                invoice_date=heads[line.sale_id].sold_at if line.sale_id in heads else None,
                principal=line.principal,
                paid_before=line.paid_before,
                paid_now=line.paid_now,
                balance_after=line.balance_after,
            )
            for line in settlement.lines
        ],
        balance_after=settlement.balance_after,
    )


@dataclass(frozen=True, slots=True)
class ReceiptPdf:
    filename: str
    content: bytes


def receipt_pdf(
    session: Session, ctx: TenantContext, settlement_id: UUID, fmt: Literal["ticket", "a4"]
) -> ReceiptPdf:
    """Ticket 80 mm (noir et blanc) ou A4 (vert), depuis la même lecture que l'écran."""
    receipt = build_receipt(session, ctx, settlement_id)
    logo = companies_service.logo_png(session, ctx)
    tz = companies_service.get_timezone(session, ctx)
    render = receipt_documents.render_receipt_a4 if fmt == "a4" else receipt_documents.render_ticket
    return ReceiptPdf(
        receipt_documents.filename(receipt.receipt_no, receipt.company.name),
        render(receipt, logo_png=logo, tz=tz),
    )


def customer_receipts(
    session: Session, ctx: TenantContext, customer_id: UUID, *, page: int, page_size: int
) -> ReceiptPage:
    """Les reçus d'un client, du plus récent au plus ancien ; 404 pour un autre tenant."""
    customers_service.get_customer(session, ctx, customer_id)
    rows, total = finance_service.customer_receipts(
        session, ctx, customer_id, page=page, page_size=page_size
    )
    return ReceiptPage(
        items=[
            ReceiptRow(
                settlement_id=row.id,
                receipt_no=row.receipt_no or "",
                received_at=row.created_at,
                amount=row.amount,
                cancelled=_cancelled(row),
                methods=[payment.method for payment in row.payments],
            )
            for row in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


# ------------------------------------------------- pièce de paiement fournisseur (ADR 0144)


def _slip_not_found(settlement_id: UUID) -> NotFoundError:
    return NotFoundError(
        "Pièce de paiement introuvable.", details={"settlement_id": str(settlement_id)}
    )


def _supplier(session: Session, ctx: TenantContext, supplier_id: UUID) -> ReceiptSupplier:
    try:
        live = suppliers_service.get_supplier(session, ctx, supplier_id)
    except NotFoundError:
        return ReceiptSupplier(id=supplier_id, code=None, name="Fournisseur supprimé", phone=None)
    return ReceiptSupplier(id=live.id, code=live.code, name=live.name, phone=live.phone)


def build_payment_slip(
    session: Session, ctx: TenantContext, settlement_id: UUID
) -> SupplierPaymentSlip:
    """La pièce `PF-…` d'un paiement fournisseur ; 404 pour un encaissement client, un
    paiement sans pièce ou un autre tenant."""
    settlement = finance_service.get_settlement(session, ctx, settlement_id)
    if (
        settlement.receipt_no is None
        or settlement.supplier_id is None
        or settlement.balance_after is None
    ):
        raise _slip_not_found(settlement_id)
    debts = finance_service.debts_by_ids(session, ctx, [line.debt_id for line in settlement.lines])
    names = delivery_names(session, ctx, [line.debt_id for line in settlement.lines])
    return SupplierPaymentSlip(
        settlement_id=settlement.id,
        payment_no=settlement.receipt_no,
        paid_at=settlement.created_at,
        cancelled=_cancelled(settlement),
        company=sales_service.receipt_company(session, ctx),
        supplier=_supplier(session, ctx, settlement.supplier_id),
        paid_by=_first_name(session, ctx, settlement),
        parts=[
            SettlementReceiptPart(
                method=payment.method, amount=payment.amount, cancelled=payment.cancelled
            )
            for payment in settlement.payments
        ],
        amount=settlement.amount,
        lines=[
            SupplierSlipLine(
                debt_id=line.debt_id,
                delivered_at=debts[line.debt_id].created_at,
                product_names=names.get(line.debt_id, ([], 0))[0],
                principal=line.principal,
                paid_before=line.paid_before,
                paid_now=line.paid_now,
                balance_after=line.balance_after,
            )
            for line in settlement.lines
        ],
        balance_after=settlement.balance_after,
    )


def payment_slip_pdf(
    session: Session, ctx: TenantContext, settlement_id: UUID, fmt: Literal["ticket", "a4"]
) -> ReceiptPdf:
    """Ticket 80 mm ou A4 vert, depuis la même lecture que l'écran."""
    slip = build_payment_slip(session, ctx, settlement_id)
    logo = companies_service.logo_png(session, ctx)
    tz = companies_service.get_timezone(session, ctx)
    render = (
        receipt_documents.render_slip_a4 if fmt == "a4" else receipt_documents.render_slip_ticket
    )
    return ReceiptPdf(
        receipt_documents.slip_filename(slip.payment_no, slip.company.name),
        render(slip, logo_png=logo, tz=tz),
    )


def supplier_payment_slips(
    session: Session, ctx: TenantContext, supplier_id: UUID, *, page: int, page_size: int
) -> ReceiptPage:
    """« Ses paiements » à pièce d'un fournisseur, du plus récent au plus ancien."""
    suppliers_service.get_supplier(session, ctx, supplier_id)
    rows, total = finance_service.supplier_payment_slips(
        session, ctx, supplier_id, page=page, page_size=page_size
    )
    return ReceiptPage(
        items=[
            ReceiptRow(
                settlement_id=row.id,
                receipt_no=row.receipt_no or "",
                received_at=row.created_at,
                amount=row.amount,
                cancelled=_cancelled(row),
                methods=[payment.method for payment in row.payments],
            )
            for row in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )
