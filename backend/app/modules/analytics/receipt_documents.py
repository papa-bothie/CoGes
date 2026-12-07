"""Reçu de règlement en PDF (prompt 47, bloc R ; ADR 0142). Fonctions pures.

A4 vert : gabarit commun de la facture (`app.core.pdf_a4`), tableau des factures réglées
(numéro, date, montant, déjà payé avant, payé ce jour, reste), moyens de paiement, reste dû
total du client après ce règlement, reçu par. Ticket 80 mm en noir et blanc : en-tête du
ticket de vente, mêmes chiffres en lignes courtes. Le moyen est écrit en texte, jamais en
icône (impression en noir et blanc).
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from reportlab.lib.units import mm

from app.core import pdf, pdf_a4
from app.core.display import PAYMENT_METHODS, amount, figure
from app.modules.analytics.schemas import SettlementReceipt
from app.modules.sales import documents as sale_documents

CANCELLED = "REÇU ANNULÉ"


def short_no(document_no: str) -> str:
    """« RG-000012 » → « 12 »."""
    digits = document_no.rsplit("-", 1)[-1]
    return str(int(digits)) if digits.isdigit() else document_no


def filename(receipt_no: str, shop: str) -> str:
    """« Recu-RG-000012-Boutique-Keur-Fatou.pdf »."""
    return f"Recu-{pdf.slug(receipt_no)}-{pdf.slug(shop)}.pdf"


def _local(moment: datetime, tz: str) -> datetime:
    return moment.astimezone(ZoneInfo(tz))


def _method(method: str) -> str:
    return PAYMENT_METHODS.get(method, method)


def _invoice(receipt_line_sale_no: str | None) -> str:
    return f"Facture n° {short_no(receipt_line_sale_no)}" if receipt_line_sale_no else "Dette"


def render_receipt_a4(receipt: SettlementReceipt, *, logo_png: bytes | None, tz: str) -> bytes:
    cur = receipt.company.currency
    received = _local(receipt.received_at, tz)
    facts: list[tuple[str, str]] = [
        ("Reçu n°", receipt.receipt_no),
        ("Date", f"{received:%d/%m/%Y}"),
        ("Heure", f"{received:%H:%M}"),
    ]
    customer_lines = (f"Tél. {receipt.customer.phone}",) if receipt.customer.phone else ()
    grid = pdf_a4.A4Grid(
        columns=(
            ("FACTURE", 0.0, False),
            ("DATE", 22 * mm, False),
            ("MONTANT", 24 * mm, True),
            ("DÉJÀ PAYÉ", 24 * mm, True),
            ("PAYÉ CE JOUR", 26 * mm, True),
            ("RESTE", 24 * mm, True),
        ),
        rows=tuple(
            (
                _invoice(line.sale_no),
                f"{_local(line.invoice_date, tz):%d/%m/%Y}" if line.invoice_date else "—",
                amount(line.principal, cur),
                amount(line.paid_before, cur),
                amount(line.paid_now, cur),
                amount(line.balance_after, cur),
            )
            for line in receipt.lines
        ),
        strong=(4,),
    )
    parts = tuple(
        pdf_a4.A4Row(
            f"{_method(part.method)}{' (annulé)' if part.cancelled else ''}",
            amount(part.amount, cur),
        )
        for part in receipt.parts
    )
    statements: list[pdf_a4.A4Statement] = []
    if receipt.received_by:
        statements.append(pdf_a4.A4Statement(pdf.text(f"Reçu par : {receipt.received_by}")))
    return pdf_a4.render_a4(
        pdf_a4.A4Document(
            shop=sale_documents.a4_shop(receipt.company),
            logo_png=logo_png,
            title="REÇU",
            facts=tuple(facts),
            pdf_title=f"Reçu n° {receipt.receipt_no}",
            banner=CANCELLED if receipt.cancelled else None,
            boxes=(pdf_a4.A4Box("REÇU DE", receipt.customer.name, customer_lines),),
            lines=(),
            grid=grid,
            before_total=parts,
            total=pdf_a4.A4Row("Montant reçu", amount(receipt.amount, cur), strong=True),
            after_total=(
                pdf_a4.A4Row(
                    "Reste dû après ce règlement", amount(receipt.balance_after, cur), strong=True
                ),
            ),
            statements=tuple(statements),
            closing_title="Merci pour votre règlement",
            edited_with="Reçu édité avec CoGes",
        )
    )


def render_ticket(receipt: SettlementReceipt, *, logo_png: bytes | None, tz: str) -> bytes:
    cur = receipt.company.currency
    row = sale_documents.ticket_row
    plain = pdf.style("t-plain", size=8.5, mono=True)
    center = pdf.style("t-center", size=8.5, mono=True, align="center")
    story = sale_documents.ticket_header(receipt.company, logo_png)
    if receipt.cancelled:
        story.append(
            pdf.para(
                CANCELLED, pdf.style("t-cancel", size=11, mono=True, bold=True, align="center")
            )
        )
    received = _local(receipt.received_at, tz)
    story += [
        sale_documents.ticket_dash(),
        pdf.para(
            pdf.text(f"REÇU N° {receipt.receipt_no}"),
            pdf.style("t-title", size=9.5, mono=True, bold=True, align="center"),
        ),
        row("Date", f"{received:%d/%m/%Y %H:%M}", right_width=34 * mm),
        pdf.para(pdf.text(f"Client : {receipt.customer.name}"), plain),
    ]
    if receipt.received_by:
        story.append(pdf.para(pdf.text(f"Reçu par : {receipt.received_by}"), plain))
    story.append(sale_documents.ticket_dash())
    for line in receipt.lines:
        title = _invoice(line.sale_no)
        if line.invoice_date:
            title += f" du {_local(line.invoice_date, tz):%d/%m/%y}"
        story += [
            pdf.para(pdf.text(title), plain),
            row("Montant", figure(line.principal), indent=True),
            row("Déjà payé", figure(line.paid_before), indent=True),
            row("Payé ce jour", figure(line.paid_now), indent=True, strong=True),
            row("Reste", figure(line.balance_after), indent=True),
        ]
    story.append(sale_documents.ticket_dash())
    for part in receipt.parts:
        label = _method(part.method) + (" (annulé)" if part.cancelled else "")
        story.append(row(label, amount(part.amount, cur)))
    story += [
        row("MONTANT REÇU", amount(receipt.amount, cur), strong=True),
        row("RESTE DÛ", amount(receipt.balance_after, cur), strong=True),
        sale_documents.ticket_dash(),
    ]
    if receipt.company.receipt_footer:
        story.append(pdf.para(pdf.text(receipt.company.receipt_footer), center))
    story.append(
        pdf.para("Reçu édité avec CoGes", pdf.style("t-small", size=7, mono=True, align="center"))
    )
    return pdf.build_band(story, title=f"Reçu n° {receipt.receipt_no}", author=receipt.company.name)
