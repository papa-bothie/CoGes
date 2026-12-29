"""Documents d'un inventaire (ADR 0157) : feuille de comptage et rapport.

Fonctions **pures**, sur le gabarit commun des exports (`analytics.documents`, ADR 0114).
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from itertools import groupby
from zoneinfo import ZoneInfo

from reportlab.lib.units import mm
from reportlab.platypus import CondPageBreak, Flowable, KeepTogether, Spacer, Table, TableStyle

from app.core import pdf
from app.core.display import amount, qty_with_unit
from app.core.units import unit_word
from app.modules.analytics import documents as base
from app.modules.analytics.reports import Masthead
from app.modules.importexport import tabular
from app.modules.stockcounts.schemas import (
    StockCountLineRead,
    StockCountRead,
    StockCountTotals,
)

PLACE_LABELS = {"store": "En boutique", "reserve": "Au dépôt", "both": "Boutique et dépôt"}
NO_CATEGORY = "Sans catégorie"

#: En-têtes de la feuille Excel. `import_file` relit « Compté », « Remarque » et
#: « Identifiant » ; le reste aide celui qui compte.
COUNTED_HEADER = "Compté"
REMARK_HEADER = "Remarque"
ID_HEADER = "Identifiant"


def short_no(count: StockCountRead) -> str:
    return str(int(count.count_no.rsplit("-", 1)[-1]))


def _gap(value: Decimal, unit: str) -> str:
    text = qty_with_unit(abs(value), unit)
    return f"+{text}" if value > 0 else f"-{text}" if value < 0 else text


def _facts(count: StockCountRead, head: Masthead) -> list[Flowable]:
    zone = ZoneInfo(head.timezone)
    scope = ", ".join(count.category_names) if count.category_ids else "Tout le stock"
    text = pdf.style("inv-facts", size=9.5)
    bold = pdf.style("inv-facts-b", size=11, bold=True)
    facts: list[Flowable] = [
        pdf.para(pdf.text(f"Inventaire n° {short_no(count)} · {PLACE_LABELS[count.place]}"), bold),
        pdf.para(
            pdf.text(
                f"Ouvert le {count.opened_at.astimezone(zone):%d/%m/%Y à %H:%M} "
                f"par {count.opened_by_name}"
            ),
            text,
        ),
        pdf.para(pdf.text(f"Étendue : {scope}"), text),
    ]
    if count.status == "validated" and count.closed_at is not None:
        facts.append(
            pdf.para(
                pdf.text(
                    f"Validé le {count.closed_at.astimezone(zone):%d/%m/%Y à %H:%M} "
                    f"par {count.closed_by_name}"
                ),
                text,
            )
        )
    return [*facts, Spacer(1, 4 * mm)]


def _signatures() -> Flowable:
    label = pdf.style("inv-sign", size=9.5, bold=True)
    line = pdf.style("inv-sign-line", size=9.5, color=pdf.GREY)
    dots = "." * 48
    cells = [
        [
            [pdf.para(name, label), Spacer(1, 9 * mm), pdf.para(dots, line)]
            for name in ("Compté par", "Vérifié par")
        ]
    ]
    return KeepTogether(
        [
            Spacer(1, 8 * mm),
            Table(
                cells,
                colWidths=[base.WIDTH / 2] * 2,
                style=TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0)]),
            ),
        ]
    )


def _by_category(
    lines: Sequence[StockCountLineRead],
) -> list[tuple[str, list[StockCountLineRead]]]:
    return [
        (name, list(group))
        for name, group in groupby(lines, key=lambda line: line.category_name or NO_CATEGORY)
    ]


def _by_place(
    count: StockCountRead, lines: Sequence[StockCountLineRead]
) -> list[tuple[str | None, list[StockCountLineRead]]]:
    """Une partie par lieu, titrée seulement quand l'inventaire porte sur les deux."""
    if count.place != "both":
        return [(None, list(lines))]
    return [
        (PLACE_LABELS[place], [line for line in lines if line.place == place])
        for place in ("store", "reserve")
    ]


def sheet_pdf(count: StockCountRead, lines: Sequence[StockCountLineRead], head: Masthead) -> bytes:
    """Feuille à remplir : par catégorie puis par nom ; « Compté » et « Remarque » vides."""
    headers = ["Article", "Référence", "Code-barres", "Unité"]
    widths = [0.0, 24 * mm, 30 * mm, 17 * mm]
    if count.print_expected:
        headers.append("Attendu")
        widths.append(18 * mm)
    headers += [COUNTED_HEADER, REMARK_HEADER]
    widths += [20 * mm, 30 * mm]
    widths[0] = base.WIDTH - sum(widths)

    def row(line: StockCountLineRead) -> list[str]:
        expected = [qty_with_unit(line.expected_qty, "")] if count.print_expected else []
        return [
            line.product_name,
            line.sku,
            line.barcode or "",
            unit_word(line.unit),
            *expected,
            "",
            "",
        ]

    story = _facts(count, head)
    if not lines:
        story.append(base.empty("Aucun article à compter."))
    for place, placed in _by_place(count, lines):
        if place is not None:
            story += [
                CondPageBreak(40 * mm),
                pdf.para(pdf.text(place), pdf.style("inv-place", size=12, bold=True)),
                Spacer(1, 2 * mm),
            ]
        for category, group in _by_category(placed):
            story += [CondPageBreak(30 * mm), base.heading(category), Spacer(1, 1 * mm)]
            story += base.table(
                headers,
                [row(line) for line in group],
                widths,
                numeric_from=4,
                padding=5,
                boxed_from=len(headers) - 2,
            )
            story.append(Spacer(1, 4 * mm))
    story.append(_signatures())
    return base.build(head, "Feuille de comptage", story)


def sheet_xlsx(count: StockCountRead, lines: Sequence[StockCountLineRead]) -> bytes:
    """La même feuille en Excel ; l'identifiant de ligne, masqué, sert à la relire."""
    both = count.place == "both"
    headers = ["Catégorie", "Article", "Référence", "Code-barres", "Unité"]
    widths = [20.0, 36.0, 14.0, 18.0, 10.0]
    if both:
        headers.append("Lieu")
        widths.append(14.0)
    if count.print_expected:
        headers.append("Attendu")
        widths.append(10.0)
    headers += [COUNTED_HEADER, REMARK_HEADER, ID_HEADER]
    widths += [10.0, 30.0, 38.0]
    rows = [
        [
            line.category_name or NO_CATEGORY,
            line.product_name,
            line.sku,
            line.barcode or "",
            unit_word(line.unit),
            *([PLACE_LABELS[line.place]] if both else []),
            *([line.expected_qty] if count.print_expected else []),
            None,
            None,
            str(line.id),
        ]
        for line in lines
    ]
    return tabular.write_xlsx(
        headers,
        rows,
        title=f"Inventaire {short_no(count)}",
        widths=widths,
        hidden=[len(headers) - 1],
    )


def _quantities(lines: Sequence[StockCountLineRead], *, surplus: bool) -> str:
    """« 3 sacs, 2,5 kg » : les écarts s'additionnent unité par unité, jamais mélangés."""
    totals: dict[str, Decimal] = {}
    for line in lines:
        if line.gap is not None and (line.gap > 0) is surplus and line.gap != 0:
            totals[line.unit] = totals.get(line.unit, Decimal("0")) + abs(line.gap)
    return ", ".join(qty_with_unit(value, unit) for unit, value in sorted(totals.items())) or "0"


def report_pdf(
    count: StockCountRead,
    lines: Sequence[StockCountLineRead],
    totals: StockCountTotals,
    head: Masthead,
    *,
    costs: bool,
) -> bytes:
    """Rapport d'un inventaire validé : les écarts, leurs totaux, qui a compté. La valeur
    seulement avec `costs` (ADR 0137)."""
    cur = head.currency
    both = count.place == "both"
    gaps = [line for line in lines if line.gap]
    story = _facts(count, head)

    headers = ["Article", *(["Lieu"] if both else []), "Compté par"]
    widths = [0.0, *([22 * mm] if both else []), 28 * mm]
    numeric_from = len(headers)
    headers += ["Attendu", "Compté", "Écart", *(["Valeur"] if costs else [])]
    widths += [24 * mm, 24 * mm, 24 * mm, *([26 * mm] if costs else [])]
    widths[0] = base.WIDTH - sum(widths)

    def value(line: StockCountLineRead) -> str:
        if line.gap_value is None:
            return "inconnue"
        return f"{'-' if line.gap_value < 0 else ''}{amount(abs(line.gap_value), cur)}"

    if not gaps:
        story.append(base.empty("Aucun écart : le stock compté est celui du registre."))
    else:
        story += base.table(
            headers,
            [
                [
                    line.product_name + (f"\n{line.remark}" if line.remark else ""),
                    *([PLACE_LABELS[line.place]] if both else []),
                    "non compté, mis à 0" if line.zeroed else line.counted_by_name or "",
                    qty_with_unit(line.expected_qty, line.unit),
                    qty_with_unit(line.counted_qty or Decimal("0"), line.unit),
                    _gap(line.gap or Decimal("0"), line.unit),
                    *([value(line)] if costs else []),
                ]
                for line in gaps
            ],
            widths,
            numeric_from=numeric_from,
        )

    counters = sorted(
        {line.counted_by_name for line in lines if line.counted_by_name and not line.zeroed}
    )
    uncounted = sum(1 for line in lines if line.counted_qty is None)
    zeroed = sum(1 for line in lines if line.zeroed)
    notes = [
        f"Lignes comptées : {len(lines) - uncounted - zeroed} sur {len(lines)}. "
        f"Compté par : {', '.join(counters) or '—'}.",
        f"Manque : {totals.missing_count} ({_quantities(gaps, surplus=False)}). "
        f"En trop : {totals.surplus_count} ({_quantities(gaps, surplus=True)}).",
    ]
    if costs and totals.missing_value is not None and totals.surplus_value is not None:
        notes.append(
            f"Valeur des manques : {amount(totals.missing_value, cur)}. "
            f"Valeur des surplus : {amount(totals.surplus_value, cur)}."
        )
        if totals.unvalued_count:
            notes.append(f"Écarts sans prix d'achat connu : {totals.unvalued_count}.")
    if zeroed:
        notes.append(f"Non comptés, mis à 0 : {zeroed}.")
    if uncounted:
        notes.append(f"Non comptés, laissés tels quels : {uncounted}.")
    text = pdf.style("inv-note", size=9.5)
    story += [Spacer(1, 4 * mm), *(pdf.para(pdf.text(note), text) for note in notes)]
    return base.build(head, "Rapport d'inventaire", story)


def filename(kind: str, count: StockCountRead, head: Masthead, ext: str) -> str:
    """« Feuille-de-comptage-1-2026-12-29-Boutique-Keur-Fatou.pdf »."""
    day = count.opened_at.astimezone(ZoneInfo(head.timezone)).date().isoformat()
    return f"{kind}-{short_no(count)}-{day}-{pdf.slug(head.company_name)}.{ext}"
