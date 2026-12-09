"""Devis en PDF A4 (prompt 45, D9, ADR 0136). Fonctions pures.

Même gabarit que la facture (`app.core.pdf_a4`) : numéro, dates d'émission et de validité,
lignes et remises, « Remise globale » (répartie sur les lignes avant la TVA), TVA (ou
« TVA non applicable » quand tous les taux valent 0), total, et la mention
« Ce document n'est pas une facture ».
"""

from __future__ import annotations

from datetime import date

from app.core import pdf, pdf_a4, vat
from app.core.display import amount, amount_in_words
from app.modules.quotes.schemas import QuoteDetail

MONTHS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]


def date_long(day: date) -> str:
    """« 6 octobre 2026 »."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def short_no(document_no: str) -> str:
    """« DEV-000012 » → « 12 »."""
    digits = document_no.rsplit("-", 1)[-1]
    return str(int(digits)) if digits.isdigit() else document_no


def filename(kind: str, document_no: str, shop: str) -> str:
    """« Devis-0012-Boutique-Keur-Fatou.pdf »."""
    digits = document_no.rsplit("-", 1)[-1]
    number = f"{int(digits):04d}" if digits.isdigit() else pdf.slug(document_no)
    return f"{kind}-{number}-{pdf.slug(shop)}.pdf"


def vat_statement(tax_total_is_zero: bool, rates_all_zero: bool, tax_text: str) -> str:
    """« TVA non applicable. » quand tous les taux valent 0, sinon le montant de TVA."""
    if rates_all_zero or tax_total_is_zero:
        return "TVA non applicable."
    return f"Dont TVA : {tax_text}."


def global_discount_label(quote: QuoteDetail) -> str:
    """« Remise globale », ou « Remise globale (10 %) » quand elle est en pourcentage."""
    rate = quote.global_discount.rate if quote.global_discount is not None else None
    if rate is None:
        return "Remise globale"
    percent = format((rate * 100).normalize(), "f").replace(".", ",")
    return f"Remise globale ({percent}\u00a0%)"


def render_quote(
    quote: QuoteDetail,
    *,
    shop: pdf_a4.A4Shop,
    logo_png: bytes | None,
    descriptions: dict[str, str | None],
) -> bytes:
    cur = shop.currency
    rates_all_zero = all(line.tax_rate == 0 for line in quote.lines)
    before: list[pdf_a4.A4Row] = []
    has_global = quote.global_discount_total > 0
    if quote.discount_total > 0 or quote.tax_total > 0 or has_global:
        before.append(pdf_a4.A4Row("Sous-total", amount(quote.subtotal, cur)))
        if quote.discount_total > 0:
            before.append(pdf_a4.A4Row("Remises", f"-{amount(quote.discount_total, cur)}"))
        if has_global:
            before.append(
                pdf_a4.A4Row(
                    global_discount_label(quote),
                    f"-{amount(quote.global_discount_total, cur)}",
                )
            )
        if quote.with_vat:
            # « Avec TVA » (ADR 0147) : HT après remises, TVA par taux, puis TTC.
            before.append(
                pdf_a4.A4Row(
                    "Total HT",
                    amount(quote.total - quote.tax_total, cur),
                )
            )
            before += [
                pdf_a4.A4Row(vat.rate_label(row.rate), amount(row.tax, cur))
                for row in quote.tax_breakdown
            ]
        elif quote.tax_total > 0:
            before.append(pdf_a4.A4Row("TVA", amount(quote.tax_total, cur)))
    customer_lines = (f"Tél. {quote.customer_phone}",) if quote.customer_phone else ()
    statements = [
        pdf_a4.A4Statement(f"Montant du devis : <b>{pdf.text(amount_in_words(quote.total))}</b>."),
        *(
            ()
            if quote.with_vat
            else (
                pdf_a4.A4Statement(
                    pdf.text(
                        vat_statement(
                            quote.tax_total == 0, rates_all_zero, amount(quote.tax_total, cur)
                        )
                    ),
                    tone="grey",
                ),
            )
        ),
        pdf_a4.A4Statement(
            pdf.text(f"Valable jusqu'au {date_long(quote.valid_until)}."), tone="strong"
        ),
        pdf_a4.A4Statement("Ce document n'est pas une facture.", tone="strong"),
    ]
    if quote.note:
        statements.append(pdf_a4.A4Statement(pdf.text(quote.note), tone="grey"))
    return pdf_a4.render_a4(
        pdf_a4.A4Document(
            shop=shop,
            logo_png=logo_png,
            title="DEVIS",
            facts=(
                ("Devis n°", f"DEV-{short_no(quote.quote_no)}"),
                ("Date", date_long(quote.issued_on)),
                ("Valable jusqu'au", date_long(quote.valid_until)),
            ),
            pdf_title=f"Devis n° {short_no(quote.quote_no)}",
            boxes=(pdf_a4.A4Box("DEVIS POUR", quote.customer_name or "Client", customer_lines),),
            lines=tuple(
                pdf_a4.A4Line(
                    name=line.label,
                    description=descriptions.get(str(line.product_id)),
                    unit=line.unit,
                    qty=line.qty,
                    unit_price=line.unit_price,
                    discount=line.discount,
                    line_total=line.net_amount if quote.with_vat else line.line_total,
                )
                for line in quote.lines
            ),
            before_total=tuple(before),
            total=pdf_a4.A4Row(
                "Total TTC" if quote.with_vat else "Total", amount(quote.total, cur)
            ),
            statements=tuple(statements),
            closing_title="Merci de votre intérêt",
            edited_with="Devis édité avec CoGes",
            signatures=(pdf_a4.A4Signature("Bon pour accord", "Date et signature du client"),),
        )
    )
