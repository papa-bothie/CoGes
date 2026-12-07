"""Bon de livraison en PDF A4 (prompt 45, L4, ADR 0136). Fonctions pures.

Même gabarit que la facture (`app.core.pdf_a4`) : en-tête de la boutique, numéro, vente et
facture liées, client, adresse, quartier, point de repère, récepteur et téléphone. Le tableau
suit le bordereau papier (ADR 0139) : Description, Qté commandée, Qté livrée, Reste à livrer,
Observations ; les lignes à 0 ne s'impriment pas ; prix **masqués** par défaut. En bas,
« Visa du client » (Reçu le, Signature, Réserves : écrites, ou des pointillés à remplir) et
« Visa du fournisseur » (Livré le, Signature).
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.core import pdf, pdf_a4
from app.core.display import amount
from app.modules.deliveries.schemas import DeliveryNoteDetail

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

STATUS_WORDS = {
    "to_deliver": "À livrer",
    "in_transit": "En cours de livraison",
    "delivered": "Livré",
    "cancelled": "Annulé",
}


def short_no(document_no: str) -> str:
    digits = document_no.rsplit("-", 1)[-1]
    return str(int(digits)) if digits.isdigit() else document_no


def date_long(moment: datetime, tz: str) -> str:
    local = moment.astimezone(ZoneInfo(tz))
    return f"{local.day} {MONTHS[local.month - 1]} {local.year}"


def filename(document_no: str, shop: str) -> str:
    """« Bon-de-livraison-0078-Boutique-Keur-Fatou.pdf »."""
    digits = document_no.rsplit("-", 1)[-1]
    number = f"{int(digits):04d}" if digits.isdigit() else pdf.slug(document_no)
    return f"Bon-de-livraison-{number}-{pdf.slug(shop)}.pdf"


def render_delivery_note(
    note: DeliveryNoteDetail,
    *,
    shop: pdf_a4.A4Shop,
    logo_png: bytes | None,
    tz: str,
) -> bytes:
    sale_no = short_no(note.sale.sale_no)
    customer_lines: list[str] = []
    if note.customer_phone:
        customer_lines.append(f"Tél. {note.customer_phone}")
    place: list[str] = [
        line
        for line in (
            note.address,
            note.district and f"Quartier : {note.district}",
            note.landmark and f"Point de repère : {note.landmark}",
            note.recipient_phone and f"Tél. {note.recipient_phone}",
        )
        if line
    ]
    facts: list[tuple[str, str]] = [
        ("Bon n°", f"BL-{short_no(note.delivery_no)}"),
        ("Date", date_long(note.created_at, tz)),
        ("Vente n°", sale_no),
        ("Facture n°", f"F-{sale_no}"),
        ("État", STATUS_WORDS.get(note.status, note.status)),
    ]
    if note.delivered_at is not None:
        facts.append(("Livré le", date_long(note.delivered_at, tz)))
    delivered_on = date_long(note.delivered_at, tz) if note.delivered_at is not None else None
    statements: list[pdf_a4.A4Statement] = []
    if note.courier:
        statements.append(pdf_a4.A4Statement(pdf.text(f"Livreur : {note.courier}")))
    if note.note:
        statements.append(pdf_a4.A4Statement(pdf.text(note.note), tone="grey"))
    statements.append(
        pdf_a4.A4Statement(
            "Merci de vérifier la marchandise à la réception avant de signer.", tone="grey"
        )
    )
    return pdf_a4.render_a4(
        pdf_a4.A4Document(
            shop=shop,
            logo_png=logo_png,
            title="BON DE LIVRAISON",
            facts=tuple(facts),
            pdf_title=f"Bon de livraison n° {short_no(note.delivery_no)}",
            banner="BON ANNULÉ" if note.status == "cancelled" else None,
            boxes=(
                pdf_a4.A4Box(
                    "CLIENT", note.customer_name or "Client de passage", tuple(customer_lines)
                ),
                pdf_a4.A4Box(
                    "LIVRER À", note.recipient_name or note.customer_name or "—", tuple(place)
                ),
            ),
            lines=(),
            delivery_lines=tuple(
                pdf_a4.A4DeliveryLine(
                    name=line.name,
                    description=line.description,
                    unit=line.unit,
                    ordered=line.qty_ordered,
                    delivered=line.qty_delivered,
                    remaining=line.qty_remaining,
                    observation=line.observation,
                    unit_price=line.unit_price if note.show_prices else None,
                    amount=line.amount if note.show_prices else None,
                )
                for line in note.lines
                if line.qty_delivered > 0
            ),
            show_prices=note.show_prices,
            total=pdf_a4.A4Row("Total livré", amount(note.total, shop.currency))
            if note.show_prices
            else None,
            statements=tuple(statements),
            closing_title="Merci pour votre confiance",
            edited_with="Bon de livraison édité avec CoGes",
            signatures=(),
            visas=(
                pdf_a4.A4Visa(
                    "Visa du client",
                    fields=(("Reçu le", delivered_on), ("Signature", None)),
                    notes=("Réserves", note.reservations),
                ),
                pdf_a4.A4Visa(
                    "Visa du fournisseur",
                    fields=(("Livré le", delivered_on), ("Signature", None)),
                ),
            ),
        )
    )
