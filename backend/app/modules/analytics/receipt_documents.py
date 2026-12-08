"""Reçu de règlement en PDF (prompt 47, bloc R ; ADR 0142). Fonctions pures.

A4 vert : gabarit commun de la facture (`app.core.pdf_a4`), tableau des factures réglées
(numéro, date, montant, déjà payé avant, payé ce jour, reste), moyens de paiement, reste dû
total du client après ce règlement, reçu par. Ticket 80 mm en noir et blanc : en-tête du
ticket de vente, mêmes chiffres en lignes courtes. Le moyen est écrit en texte, jamais en
icône (impression en noir et blanc).

La pièce de paiement fournisseur `PF-…` (bloc E ; ADR 0144) suit le même gabarit, avec
les livraisons concernées au lieu des factures et ses propres mots.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from reportlab.lib.units import mm

from app.core import pdf, pdf_a4
from app.core.display import PAYMENT_METHODS, amount, figure
from app.modules.analytics.schemas import (
    SettlementReceipt,
    SettlementReceiptPart,
    SupplierPaymentSlip,
)
from app.modules.sales import documents as sale_documents
from app.modules.sales.schemas import ReceiptCompany

CANCELLED = "REÇU ANNULÉ"
SLIP_CANCELLED = "PAIEMENT ANNULÉ"


def short_no(document_no: str) -> str:
    """« RG-000012 » → « 12 »."""
    digits = document_no.rsplit("-", 1)[-1]
    return str(int(digits)) if digits.isdigit() else document_no


def filename(receipt_no: str, shop: str) -> str:
    """« Recu-RG-000012-Boutique-Keur-Fatou.pdf »."""
    return f"Recu-{pdf.slug(receipt_no)}-{pdf.slug(shop)}.pdf"


def slip_filename(payment_no: str, shop: str) -> str:
    """« Paiement-PF-000003-Boutique-Keur-Fatou.pdf » (ADR 0144)."""
    return f"Paiement-{pdf.slug(payment_no)}-{pdf.slug(shop)}.pdf"


def _local(moment: datetime, tz: str) -> datetime:
    return moment.astimezone(ZoneInfo(tz))


def _method(method: str) -> str:
    return PAYMENT_METHODS.get(method, method)


def _invoice(receipt_line_sale_no: str | None) -> str:
    return f"Facture n° {short_no(receipt_line_sale_no)}" if receipt_line_sale_no else "Dette"


@dataclass(frozen=True, slots=True)
class _Line:
    title: str
    detail: str | None
    day: datetime | None
    principal: Decimal
    paid_before: Decimal
    paid_now: Decimal
    balance_after: Decimal


@dataclass(frozen=True, slots=True)
class _Doc:
    """Ce que le reçu d'un client et la pièce d'un fournisseur ont en commun, avec leurs
    mots : un seul gabarit pour les deux (ADR 0142, ADR 0144)."""

    company: ReceiptCompany
    number: str
    at: datetime
    cancelled: bool
    banner: str
    title: str
    number_label: str
    party_box: str
    party_ticket: str
    party_name: str
    party_phone: str | None
    by: str | None
    by_label: str
    first_column: str
    parts: list[SettlementReceiptPart]
    amount: Decimal
    amount_label: str
    balance_after: Decimal
    balance_label: str
    ticket_amount: str
    ticket_balance: str
    lines: list[_Line]
    closing_title: str
    edited_with: str


def _from_receipt(receipt: SettlementReceipt) -> _Doc:
    return _Doc(
        company=receipt.company,
        number=receipt.receipt_no,
        at=receipt.received_at,
        cancelled=receipt.cancelled,
        banner=CANCELLED,
        title="REÇU",
        number_label="Reçu n°",
        party_box="REÇU DE",
        party_ticket="Client",
        party_name=receipt.customer.name,
        party_phone=receipt.customer.phone,
        by=receipt.received_by,
        by_label="Reçu par",
        first_column="FACTURE",
        parts=receipt.parts,
        amount=receipt.amount,
        amount_label="Montant reçu",
        balance_after=receipt.balance_after,
        balance_label="Reste dû après ce règlement",
        ticket_amount="MONTANT REÇU",
        ticket_balance="RESTE DÛ",
        lines=[
            _Line(
                _invoice(line.sale_no),
                None,
                line.invoice_date,
                line.principal,
                line.paid_before,
                line.paid_now,
                line.balance_after,
            )
            for line in receipt.lines
        ],
        closing_title="Merci pour votre règlement",
        edited_with="Reçu édité avec CoGes",
    )


def _from_slip(slip: SupplierPaymentSlip) -> _Doc:
    return _Doc(
        company=slip.company,
        number=slip.payment_no,
        at=slip.paid_at,
        cancelled=slip.cancelled,
        banner=SLIP_CANCELLED,
        title="PAIEMENT FOURNISSEUR",
        number_label="Paiement n°",
        party_box="PAYÉ À",
        party_ticket="Fournisseur",
        party_name=slip.supplier.name,
        party_phone=slip.supplier.phone,
        by=slip.paid_by,
        by_label="Payé par",
        first_column="LIVRAISON",
        parts=slip.parts,
        amount=slip.amount,
        amount_label="Montant payé",
        balance_after=slip.balance_after,
        balance_label="Reste à payer après ce paiement",
        ticket_amount="MONTANT PAYÉ",
        ticket_balance="RESTE À PAYER",
        lines=[
            _Line(
                "Livraison" if line.product_names else "Dette notée",
                ", ".join(line.product_names) or None,
                line.delivered_at,
                line.principal,
                line.paid_before,
                line.paid_now,
                line.balance_after,
            )
            for line in slip.lines
        ],
        closing_title="Document interne",
        edited_with="Pièce éditée avec CoGes",
    )


def render_receipt_a4(receipt: SettlementReceipt, *, logo_png: bytes | None, tz: str) -> bytes:
    return _render_a4(_from_receipt(receipt), logo_png=logo_png, tz=tz)


def render_ticket(receipt: SettlementReceipt, *, logo_png: bytes | None, tz: str) -> bytes:
    return _render_ticket(_from_receipt(receipt), logo_png=logo_png, tz=tz)


def render_slip_a4(slip: SupplierPaymentSlip, *, logo_png: bytes | None, tz: str) -> bytes:
    """Pièce de paiement fournisseur en A4 vert (ADR 0144)."""
    return _render_a4(_from_slip(slip), logo_png=logo_png, tz=tz)


def render_slip_ticket(slip: SupplierPaymentSlip, *, logo_png: bytes | None, tz: str) -> bytes:
    """Pièce de paiement fournisseur en ticket 80 mm (ADR 0144)."""
    return _render_ticket(_from_slip(slip), logo_png=logo_png, tz=tz)


def _line_title(line: _Line) -> str:
    return f"{line.title} : {line.detail}" if line.detail else line.title


def _render_a4(doc: _Doc, *, logo_png: bytes | None, tz: str) -> bytes:
    cur = doc.company.currency
    at = _local(doc.at, tz)
    facts: list[tuple[str, str]] = [
        (doc.number_label, doc.number),
        ("Date", f"{at:%d/%m/%Y}"),
        ("Heure", f"{at:%H:%M}"),
    ]
    party_lines = (f"Tél. {doc.party_phone}",) if doc.party_phone else ()
    grid = pdf_a4.A4Grid(
        columns=(
            (doc.first_column, 0.0, False),
            ("DATE", 22 * mm, False),
            ("MONTANT", 24 * mm, True),
            ("DÉJÀ PAYÉ", 24 * mm, True),
            ("PAYÉ CE JOUR", 26 * mm, True),
            ("RESTE", 24 * mm, True),
        ),
        rows=tuple(
            (
                _line_title(line),
                f"{_local(line.day, tz):%d/%m/%Y}" if line.day else "—",
                amount(line.principal, cur),
                amount(line.paid_before, cur),
                amount(line.paid_now, cur),
                amount(line.balance_after, cur),
            )
            for line in doc.lines
        ),
        strong=(4,),
    )
    parts = tuple(
        pdf_a4.A4Row(
            f"{_method(part.method)}{' (annulé)' if part.cancelled else ''}",
            amount(part.amount, cur),
        )
        for part in doc.parts
    )
    statements: list[pdf_a4.A4Statement] = []
    if doc.by:
        statements.append(pdf_a4.A4Statement(pdf.text(f"{doc.by_label} : {doc.by}")))
    return pdf_a4.render_a4(
        pdf_a4.A4Document(
            shop=sale_documents.a4_shop(doc.company),
            logo_png=logo_png,
            title=doc.title,
            facts=tuple(facts),
            pdf_title=f"{doc.number_label} {doc.number}",
            banner=doc.banner if doc.cancelled else None,
            boxes=(pdf_a4.A4Box(doc.party_box, doc.party_name, party_lines),),
            lines=(),
            grid=grid,
            before_total=parts,
            total=pdf_a4.A4Row(doc.amount_label, amount(doc.amount, cur), strong=True),
            after_total=(
                pdf_a4.A4Row(doc.balance_label, amount(doc.balance_after, cur), strong=True),
            ),
            statements=tuple(statements),
            closing_title=doc.closing_title,
            edited_with=doc.edited_with,
        )
    )


def _render_ticket(doc: _Doc, *, logo_png: bytes | None, tz: str) -> bytes:
    cur = doc.company.currency
    row = sale_documents.ticket_row
    plain = pdf.style("t-plain", size=8.5, mono=True)
    center = pdf.style("t-center", size=8.5, mono=True, align="center")
    story = sale_documents.ticket_header(doc.company, logo_png)
    if doc.cancelled:
        story.append(
            pdf.para(
                doc.banner, pdf.style("t-cancel", size=11, mono=True, bold=True, align="center")
            )
        )
    at = _local(doc.at, tz)
    story += [
        sale_documents.ticket_dash(),
        pdf.para(
            pdf.text(f"{doc.number_label.upper()} {doc.number}"),
            pdf.style("t-title", size=9.5, mono=True, bold=True, align="center"),
        ),
        row("Date", f"{at:%d/%m/%Y %H:%M}", right_width=34 * mm),
        pdf.para(pdf.text(f"{doc.party_ticket} : {doc.party_name}"), plain),
    ]
    if doc.by:
        story.append(pdf.para(pdf.text(f"{doc.by_label} : {doc.by}"), plain))
    story.append(sale_documents.ticket_dash())
    for line in doc.lines:
        title = line.title
        if line.day:
            title += f" du {_local(line.day, tz):%d/%m/%y}"
        story.append(pdf.para(pdf.text(title), plain))
        if line.detail:
            story.append(pdf.para(pdf.text(line.detail), plain))
        story += [
            row("Montant", figure(line.principal), indent=True),
            row("Déjà payé", figure(line.paid_before), indent=True),
            row("Payé ce jour", figure(line.paid_now), indent=True, strong=True),
            row("Reste", figure(line.balance_after), indent=True),
        ]
    story.append(sale_documents.ticket_dash())
    for part in doc.parts:
        label = _method(part.method) + (" (annulé)" if part.cancelled else "")
        story.append(row(label, amount(part.amount, cur)))
    story += [
        row(doc.ticket_amount, amount(doc.amount, cur), strong=True),
        row(doc.ticket_balance, amount(doc.balance_after, cur), strong=True),
        sale_documents.ticket_dash(),
    ]
    if doc.company.receipt_footer:
        story.append(pdf.para(pdf.text(doc.company.receipt_footer), center))
    story.append(pdf.para(doc.edited_with, pdf.style("t-small", size=7, mono=True, align="center")))
    return pdf.build_band(story, title=f"{doc.number_label} {doc.number}", author=doc.company.name)
