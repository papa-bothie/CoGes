"""Ticket, facture et bon de retour en PDF (prompt 35, bloc T, ADR 0113).

Fonctions **pures** : la lecture du reçu (`build_receipt`, la même que l'écran et
l'impression, ADR 0112) entre, des octets sortent. Même mise en page que l'impression du
navigateur : facture A4 à tableau, ticket 80 mm en chasse fixe, bon de retour au gabarit du
ticket. Aucune requête ici ; le service assemble les données.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    Image,
    Spacer,
    Table,
    TableStyle,
)

from app.core import pdf, pdf_a4, receipt_qr, vat
from app.core.display import (
    PAYMENT_METHODS,
    amount,
    amount_in_words,
    document_qty,
    figure,
    qty,
)
from app.modules.sales.schemas import ReceiptCompany, ReceiptRead, SaleReturnDetail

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


@dataclass(frozen=True, slots=True)
class SlipLine:
    """Ligne d'un bon de retour : ce qui est revenu, au prix de la vente."""

    name: str
    qty: Decimal
    unit_price: Decimal
    refund_amount: Decimal


def document_number(document_no: str) -> str:
    """« V-001044 » → « 1044 », « R-000007 » → « 0007 » : quatre chiffres au moins."""
    digits = document_no.rsplit("-", 1)[-1]
    return f"{int(digits):04d}" if digits.isdigit() else pdf.slug(document_no)


def filename(kind: str, document_no: str, shop: str) -> str:
    """« Facture-1044-Boutique-Keur-Fatou.pdf »."""
    return f"{kind}-{document_number(document_no)}-{pdf.slug(shop)}.pdf"


def _short_no(document_no: str) -> str:
    digits = document_no.rsplit("-", 1)[-1]
    return str(int(digits)) if digits.isdigit() else document_no


def _local(moment: datetime, tz: str) -> datetime:
    return moment.astimezone(ZoneInfo(tz))


def _date_time(moment: datetime, tz: str) -> str:
    return _local(moment, tz).strftime("%d/%m/%Y %H:%M")


def _date_long(moment: datetime, tz: str) -> str:
    local = _local(moment, tz)
    return f"{local.day} {MONTHS[local.month - 1]} {local.year}"


def cancelled_label(receipt: ReceiptRead) -> str:
    """Le bandeau d'une vente annulée : une correction le dit (ADR 0119)."""
    return "VENTE ANNULÉE — corrigée" if receipt.corrected else "VENTE ANNULÉE"


def _paid_by_method(receipt: ReceiptRead) -> list[tuple[str, Decimal]]:
    """Paiements vivants additionnés par moyen, dans l'ordre d'arrivée (comme l'écran)."""
    totals: dict[str, Decimal] = {}
    for payment in receipt.payments:
        if payment.cancelled or payment.reversal_of_payment_id:
            continue
        totals[payment.method] = totals.get(payment.method, Decimal(0)) + payment.amount
    return [(PAYMENT_METHODS.get(method, method), total) for method, total in totals.items()]


def total_rows(receipt: ReceiptRead) -> list[tuple[str, Decimal]]:
    """Le bas d'un ticket ou d'une facture, toujours dans cet ordre (ADR 0151) :
    « Sous-total » (hors taxe, avant remise), « Remise » s'il y en a une, la TVA (« TVA »
    à 0 F quand il n'y en a pas, sinon une ligne par taux), puis le total (à part).

    Une vente « Avec TVA » (ADR 0147) garde en plus son « Total HT » avant les taux.
    Lu sur le reçu, donc sur les lignes figées : rien n'est recalculé.
    """
    rows = [("Sous-total", receipt.subtotal)]
    if receipt.discount_total > 0:
        rows.append(("Remise", -receipt.discount_total))
    if receipt.with_vat:
        rows.append(("Total HT", receipt.subtotal - receipt.discount_total))
    if receipt.tax_total <= 0:
        rows.append(("TVA", Decimal("0")))
    elif receipt.tax_breakdown:
        rows += [(vat.rate_label(line.rate), line.tax) for line in receipt.tax_breakdown]
    else:
        rows.append(("TVA", receipt.tax_total))
    return rows


def _signed(value: Decimal, cur: str) -> str:
    return f"-{amount(-value, cur)}" if value < 0 else amount(value, cur)


def customer_numbers(receipt: ReceiptRead) -> tuple[str, ...]:
    """NINEA et RC du client entreprise, s'ils sont renseignés."""
    if receipt.customer is None:
        return ()
    numbers = []
    if receipt.customer.ninea:
        numbers.append(f"NINEA {receipt.customer.ninea}")
    if receipt.customer.trade_register:
        numbers.append(f"RC {receipt.customer.trade_register}")
    return tuple(numbers)


def _seller(receipt: ReceiptRead) -> str:
    """Nom du vendeur sans espaces autour ; vide s'il n'y en a pas."""
    return (receipt.seller_name or "").strip()


# --------------------------------------------------------------------- facture A4


def a4_shop(company: ReceiptCompany) -> pdf_a4.A4Shop:
    """L'en-tête de la boutique pour le gabarit A4 commun (facture, devis, livraison)."""
    return pdf_a4.A4Shop(
        name=company.name,
        currency=company.currency,
        address=company.address,
        phone=company.phone,
        ninea=company.ninea,
        rc=company.rc,
        receipt_footer=company.receipt_footer,
        email=company.email,
    )


def render_invoice(receipt: ReceiptRead, *, logo_png: bytes | None, tz: str) -> bytes:
    """Facture A4, même mise en page que l'écran (ADR 0112 amendé) : en-tête à logo et
    pastilles, filet ; « De » et titre ; « Facturé à » ; tableau à en-tête répété sur
    chaque page et lignes alternées ; totaux ; bas de page avec les moyens de paiement et
    le cadre de signature. Le gabarit est commun au devis et au bon de livraison
    (`app.core.pdf_a4`, ADR 0136)."""
    company = receipt.company
    cur = company.currency
    sold = receipt.confirmed_at or receipt.sold_at
    cancelled = receipt.status == "cancelled"

    customer_lines: tuple[str, ...] = ()
    if receipt.customer and receipt.customer.phone:
        customer_lines = (f"Tél. {receipt.customer.phone}",)
    customer_lines += customer_numbers(receipt)
    with_vat = bool(receipt.with_vat)
    before = [pdf_a4.A4Row(label, _signed(value, cur)) for label, value in total_rows(receipt)]
    after: list[pdf_a4.A4Row] = []
    # Une vente annulée ne réclame rien : ni payé, ni reste, ni somme arrêtée.
    if not cancelled:
        after.append(pdf_a4.A4Row("Déjà payé", amount(receipt.paid_total, cur)))
        if receipt.balance > 0:
            after.append(pdf_a4.A4Row("Reste à payer", amount(receipt.balance, cur), strong=True))
    sections: tuple[pdf_a4.A4Section, ...] = ()
    if receipt.returns:
        sections = (
            pdf_a4.A4Section(
                "RETOURS SUR CETTE VENTE",
                tuple(
                    (
                        f"Retour n° {_short_no(item.return_no)} du "
                        f"{_date_long(item.returned_at, tz)}",
                        f"-{amount(item.total_refund, cur)}",
                    )
                    for item in receipt.returns
                ),
            ),
        )
    statements: list[pdf_a4.A4Statement] = []
    if not cancelled:
        statements.append(
            pdf_a4.A4Statement(
                "Arrêtée la présente facture à la somme de : "
                f"<b>{pdf.text(amount_in_words(receipt.total))}</b>."
            )
        )
    methods = _paid_by_method(receipt)
    closing: tuple[tuple[str, tuple[str, ...]], ...] = ()
    if methods:
        closing = (
            (
                "MOYENS DE PAIEMENT",
                tuple(f"{method} : {amount(paid, cur)}" for method, paid in methods),
            ),
        )
    return pdf_a4.render_a4(
        pdf_a4.A4Document(
            shop=a4_shop(company),
            logo_png=logo_png,
            title="FACTURE",
            facts=(
                ("Facture n°", f"F-{_short_no(receipt.sale_no)}"),
                ("Date", _date_long(sold, tz)),
            ),
            pdf_title=f"Facture n° {_short_no(receipt.sale_no)}",
            seller=_seller(receipt) or None,
            banner=cancelled_label(receipt) if cancelled else None,
            boxes=(
                pdf_a4.A4Box(
                    "FACTURÉ À",
                    receipt.customer.name if receipt.customer else "Client de passage",
                    customer_lines,
                ),
            ),
            lines=tuple(
                pdf_a4.A4Line(
                    name=line.name,
                    description=line.description,
                    unit=line.unit,
                    qty=line.qty,
                    unit_price=line.unit_price,
                    discount=line.discount,
                    # « Avec TVA » : la colonne est hors taxe, la TVA vient au récapitulatif.
                    line_total=line.line_total - line.tax_amount if with_vat else line.line_total,
                )
                for line in receipt.lines
            ),
            before_total=tuple(before),
            total=pdf_a4.A4Row("Total TTC" if with_vat else "Total", amount(receipt.total, cur)),
            after_total=tuple(after),
            sections=sections,
            statements=tuple(statements),
            closing_sections=closing,
            edited_with="Facture éditée avec CoGes",
        )
    )


# --------------------------------------------------------------------- ticket 80 mm


def ticket_dash() -> HRFlowable:
    return HRFlowable(
        width="100%", thickness=0.6, color=pdf.INK, dash=(2, 2), spaceBefore=4, spaceAfter=4
    )


def ticket_row(
    left: str,
    right: str,
    *,
    strong: bool = False,
    indent: bool = False,
    right_width: float = 22 * mm,
) -> Table:
    """Ligne gauche / droite du ticket ; `indent` décale d'un retrait (quantité × prix)."""
    left_style = pdf.style("t-left-b" if strong else "t-left", size=8.5, mono=True, bold=strong)
    if indent:
        left_style.leftIndent = 8
    right_style = pdf.style(
        "t-right-b" if strong else "t-right", size=8.5, mono=True, bold=strong, align="right"
    )
    frame = pdf.TICKET_CONTENT_WIDTH
    return Table(
        [[pdf.para(pdf.text(left), left_style), pdf.para(pdf.text(right), right_style)]],
        colWidths=[frame - right_width, right_width],
        style=TableStyle(
            [
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        ),
    )


#: Logo du ticket (ADR 0151) : environ 60 % de la largeur du ticket, 25 mm de haut au plus.
TICKET_LOGO_WIDTH = 48 * mm
TICKET_LOGO_HEIGHT = 25 * mm


def ticket_header(
    receipt_company: ReceiptCompany, logo_png: bytes | None, *, large_logo: bool = False
) -> list[Flowable]:
    """En-tête des pièces au format ticket. `large_logo` pour le ticket de vente seul
    (ADR 0151) : le bon de retour et le reçu de règlement gardent leur petit logo."""
    center = pdf.style("t-center", size=8.5, mono=True, align="center")
    center_bold = pdf.style("t-center-b", size=8.5, mono=True, bold=True, align="center")
    story: list[Flowable] = []
    if large_logo:
        # 60 % des 80 mm du ticket, 25 mm de haut au plus, jamais agrandi au-delà de la
        # résolution de l'imprimante thermique.
        image = pdf.logo(
            logo_png,
            max_width=TICKET_LOGO_WIDTH,
            max_height=TICKET_LOGO_HEIGHT,
            grayscale=True,
            min_dpi=pdf.THERMAL_DPI,
        )
    else:
        image = pdf.logo(logo_png, max_width=40 * mm, max_height=16 * mm, grayscale=True)
    if image is not None:
        story += [image, Spacer(1, 2 * mm)]
    story.append(
        pdf.para(
            pdf.text(receipt_company.name.upper()),
            pdf.style("t-shop", size=10, mono=True, bold=True, align="center"),
        )
    )
    if receipt_company.address:
        story.append(pdf.para(pdf.text(receipt_company.address), center_bold))
    if receipt_company.phone:
        story.append(pdf.para(pdf.text(f"Tél. {receipt_company.phone}"), center))
    return story


def ticket_qr(company: ReceiptCompany) -> list[Flowable]:
    """Le QR code du ticket et sa phrase (ADR 0151), au-dessus du message de bas de
    ticket ; rien sans réglage. Environ 25 mm de côté, à modules entiers."""
    if not company.qr_url:
        return []
    png, dots = receipt_qr.ticket_png(company.qr_url, dpi=pdf.THERMAL_DPI)
    side = dots * 72 / pdf.THERMAL_DPI
    story: list[Flowable] = [Image(io.BytesIO(png), width=side, height=side)]
    if company.qr_caption:
        story.append(
            pdf.para(
                pdf.text(company.qr_caption),
                pdf.style("t-qr", size=8.5, mono=True, bold=True, align="center"),
            )
        )
    story.append(Spacer(1, 2 * mm))
    return story


def render_ticket(receipt: ReceiptRead, *, logo_png: bytes | None, tz: str) -> bytes:
    """Petit ticket 80 mm (ADR 0112) : lignes courtes, mêmes totaux, pied de reçu."""
    cur = receipt.company.currency
    plain = pdf.style("t-plain", size=8.5, mono=True)
    center = pdf.style("t-center", size=8.5, mono=True, align="center")
    story = ticket_header(receipt.company, logo_png, large_logo=True)
    if receipt.status == "cancelled":
        story.append(
            pdf.para(
                cancelled_label(receipt),
                pdf.style("t-cancel", size=11, mono=True, bold=True, align="center"),
            )
        )
    story += [
        ticket_dash(),
        ticket_row(
            f"Vente n° {_short_no(receipt.sale_no)}",
            _date_time(receipt.confirmed_at or receipt.sold_at, tz),
            right_width=34 * mm,
        ),
    ]
    if receipt.customer:
        story.append(pdf.para(pdf.text(f"Client : {receipt.customer.name}"), plain))
        story += [pdf.para(pdf.text(number), plain) for number in customer_numbers(receipt)]
    if seller := _seller(receipt):
        story.append(pdf.para(pdf.text(f"Servi par : {seller.split()[0]}"), plain))
    story.append(ticket_dash())
    for line in receipt.lines:
        story.append(pdf.para(pdf.text(line.name), plain))
        story.append(
            ticket_row(
                f"{document_qty(line.qty, line.unit)} x {figure(line.unit_price)}",
                figure(line.line_total),
                indent=True,
            )
        )
        if line.discount > 0:
            story.append(ticket_row("remise", f"-{figure(line.discount)}", indent=True))
    story.append(ticket_dash())
    story += [ticket_row(label, _signed(value, cur)) for label, value in total_rows(receipt)]
    story.append(
        ticket_row(
            "Total TTC" if receipt.with_vat else "TOTAL", amount(receipt.total, cur), strong=True
        )
    )
    methods = _paid_by_method(receipt)
    if methods:
        story += [
            ticket_row(f"Payé ({method.lower()})", amount(paid, cur)) for method, paid in methods
        ]
    else:
        story.append(ticket_row("Payé", amount(receipt.paid_total, cur)))
    if receipt.balance > 0 and receipt.status != "cancelled":
        story.append(ticket_row("RESTE À PAYER", amount(receipt.balance, cur), strong=True))
    if receipt.returns:
        story.append(ticket_dash())
        story += [
            ticket_row(
                f"Retour n° {_short_no(item.return_no)} du {_local(item.returned_at, tz):%d/%m/%y}",
                f"-{figure(item.total_refund)}",
                right_width=16 * mm,
            )
            for item in receipt.returns
        ]
    story.append(ticket_dash())
    story += ticket_qr(receipt.company)
    if receipt.company.receipt_footer:
        story.append(pdf.para(pdf.text(receipt.company.receipt_footer), center))
    story.append(
        pdf.para("Reçu édité avec CoGes", pdf.style("t-small", size=7, mono=True, align="center"))
    )
    return pdf.build_band(
        story,
        title=f"Reçu de la vente n° {_short_no(receipt.sale_no)}",
        author=receipt.company.name,
    )


# ------------------------------------------------------------------ bon de retour


def render_return_slip(
    detail: SaleReturnDetail,
    receipt: ReceiptRead,
    lines: list[SlipLine],
    *,
    logo_png: bytes | None,
    tz: str,
) -> bytes:
    """Bon de retour, au gabarit du ticket (écran 10) : même en-tête, logo et adresse."""
    cur = receipt.company.currency
    plain = pdf.style("t-plain", size=8.5, mono=True)
    story = ticket_header(receipt.company, logo_png)
    story += [
        ticket_dash(),
        pdf.para(
            "BON DE RETOUR", pdf.style("t-heading", size=9, mono=True, bold=True, align="center")
        ),
        ticket_row(
            f"Retour n° {_short_no(detail.return_no)}",
            _date_time(detail.returned_at, tz),
            right_width=34 * mm,
        ),
        pdf.para(pdf.text(f"Sur la vente n° {_short_no(receipt.sale_no)}"), plain),
    ]
    if receipt.customer:
        story.append(pdf.para(pdf.text(f"Client : {receipt.customer.name}"), plain))
    if detail.reason:
        story.append(pdf.para(pdf.text(f"Pourquoi : {detail.reason}"), plain))
    story.append(ticket_dash())
    for line in lines:
        story.append(pdf.para(pdf.text(line.name), plain))
        story.append(
            ticket_row(
                f"{qty(line.qty)} x {figure(line.unit_price)}",
                figure(line.refund_amount),
                indent=True,
            )
        )
    story += [
        ticket_dash(),
        ticket_row("VALEUR RENDUE", amount(detail.total_refund, cur), strong=True),
    ]
    for payment in detail.payments:
        if payment.cancelled or payment.reversal_of_payment_id:
            continue
        method = PAYMENT_METHODS.get(payment.method, payment.method)
        story.append(ticket_row(f"Réglé ({method.lower()})", amount(payment.amount, cur)))
    if detail.refund_due > 0:
        story.append(ticket_row("RESTE À RENDRE", amount(detail.refund_due, cur), strong=True))
    story += [
        ticket_dash(),
        pdf.para("Reçu édité avec CoGes", pdf.style("t-small", size=7, mono=True, align="center")),
    ]
    return pdf.build_band(
        story, title=f"Bon de retour n° {_short_no(detail.return_no)}", author=receipt.company.name
    )
