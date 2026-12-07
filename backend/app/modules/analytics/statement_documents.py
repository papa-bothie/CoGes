"""Relevé de compte en PDF (prompt 47, bloc A ; ADR 0143). Fonctions pures.

A4 vert, gabarit commun (`app.core.pdf_a4`) : la période, le client, puis un tableau
(date, opération, facturé, réglé, reste) qui commence par le solde au début ; sous le
tableau, les totaux et le solde à la fin. Les libellés sont ceux de l'écran.
"""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

from reportlab.lib.units import mm

from app.core import pdf, pdf_a4
from app.core.display import amount
from app.modules.analytics.schemas import CustomerStatement
from app.modules.sales import documents as sale_documents


def _day(value: date) -> str:
    return f"{value:%d/%m/%Y}"


def filename(statement: CustomerStatement) -> str:
    """« Releve-Moussa-Fall-2026-12-07.pdf »."""
    return f"Releve-{pdf.slug(statement.customer.name)}-{statement.period_to.isoformat()}.pdf"


def render_statement(statement: CustomerStatement, *, logo_png: bytes | None, tz: str) -> bytes:
    cur = statement.company.currency
    zone = ZoneInfo(tz)
    rows: list[tuple[str, ...]] = [
        (
            _day(statement.period_from),
            "Solde au début",
            "",
            "",
            amount(statement.opening_balance, cur),
        )
    ]
    for line in statement.lines:
        rows.append(
            (
                _day(line.at.astimezone(zone).date()),
                line.label,
                amount(line.debit, cur) if line.debit else "",
                amount(line.credit, cur) if line.credit else "",
                amount(line.balance, cur),
            )
        )
    customer_lines = (f"Tél. {statement.customer.phone}",) if statement.customer.phone else ()
    return pdf_a4.render_a4(
        pdf_a4.A4Document(
            shop=sale_documents.a4_shop(statement.company),
            logo_png=logo_png,
            title="RELEVÉ DE COMPTE",
            facts=(("Du", _day(statement.period_from)), ("Au", _day(statement.period_to))),
            pdf_title=f"Relevé de compte de {statement.customer.name}",
            boxes=(pdf_a4.A4Box("CLIENT", statement.customer.name, customer_lines),),
            lines=(),
            grid=pdf_a4.A4Grid(
                columns=(
                    ("DATE", 22 * mm, False),
                    ("OPÉRATION", 0.0, False),
                    ("FACTURÉ", 26 * mm, True),
                    ("RÉGLÉ", 26 * mm, True),
                    ("RESTE", 26 * mm, True),
                ),
                rows=tuple(rows),
                strong=(4,),
            ),
            before_total=(
                pdf_a4.A4Row("Solde au début", amount(statement.opening_balance, cur)),
                pdf_a4.A4Row("Total facturé", amount(statement.total_debit, cur)),
                pdf_a4.A4Row("Total réglé", amount(statement.total_credit, cur)),
            ),
            total=pdf_a4.A4Row(
                f"Reste dû au {_day(statement.period_to)}",
                amount(statement.closing_balance, cur),
                strong=True,
            ),
            closing_title="Merci pour votre confiance",
            edited_with="Relevé édité avec CoGes",
            signatures=(),
        )
    )
