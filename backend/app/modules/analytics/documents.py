"""Mise en page des exports PDF pour le comptable (prompt 35, bloc X, ADR 0114).

Fonctions **pures** : un rapport de `reports.py` entre, des octets sortent. Chaque document
porte le même en-tête (logo, boutique, adresse, NINEA, titre, période, « Édité le … par
… »), des totaux, « Page n/N » et le pied « Document généré par CoGes ».
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from decimal import Decimal
from itertools import islice
from typing import Any

from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus import Flowable, KeepTogether, Spacer, Table, TableStyle

from app.core import pdf
from app.core.display import PAYMENT_METHODS, amount, dmy, qty_with_unit
from app.modules.analytics import purchases
from app.modules.analytics.reports import (
    AGING_BUCKETS,
    STOCK_PLACE_TITLES,
    ZERO,
    CashReport,
    DebtsReport,
    ExpensesReport,
    Masthead,
    SalesReport,
    StockReport,
    StockReportLine,
    TransfersReport,
    cash_line_label,
)

FOOTER = "Document généré par CoGes"
WIDTH = pdf.A4_CONTENT_WIDTH


def _minus(value: Decimal, currency: str) -> str:
    """Un montant retranché : « -1 500 F », mais « 0 F » quand il n'y a rien."""
    return f"-{amount(value, currency)}" if value else amount(value, currency)


def _short(document_no: str) -> str:
    digits = document_no.rsplit("-", 1)[-1]
    return str(int(digits)) if digits.isdigit() else document_no


def _period(head: Masthead) -> str:
    if head.period_from is None or head.period_to is None:
        return f"À la date du {dmy(head.edited_at.date())}"
    if head.period_from == head.period_to:
        return f"Le {dmy(head.period_from)}"
    return f"Du {dmy(head.period_from)} au {dmy(head.period_to)}"


def _header(head: Masthead, title: str) -> list[Flowable]:
    base = pdf.style("x-base", size=9)
    grey = pdf.style("x-grey", size=8.5, color=pdf.GREY)
    right = pdf.style("x-right", size=9, align="right")
    shop: list[Flowable] = [
        pdf.para(pdf.text(head.company_name), pdf.style("x-shop", size=13, bold=True))
    ]
    if head.address:
        shop.append(pdf.para(pdf.text(head.address), pdf.style("x-address", size=9.5, bold=True)))
    if head.phone:
        shop.append(pdf.para(pdf.text(f"Tél. {head.phone}"), base))
    ids = " · ".join(
        p for p in (head.ninea and f"NINEA {head.ninea}", head.rc and f"RC {head.rc}") if p
    )
    if ids:
        shop.append(pdf.para(pdf.text(ids), grey))
    meta: list[Flowable] = [
        pdf.para(pdf.text(title), pdf.style("x-title", size=14, bold=True, align="right")),
        pdf.para(pdf.text(_period(head)), pdf.style("x-period", size=10, bold=True, align="right")),
        pdf.para(
            pdf.text(f"Édité le {head.edited_at:%d/%m/%Y à %H:%M}"),
            right,
        ),
    ]
    if head.edited_by:
        meta.append(pdf.para(pdf.text(f"par {head.edited_by}"), right))
    image = pdf.logo(head.logo_png, max_width=20 * mm, max_height=20 * mm)
    logo_width = 23 * mm if image else 0
    cells: list[object] = ([image] if image else []) + [shop, meta]
    widths = ([logo_width] if image else []) + [WIDTH - logo_width - 72 * mm, 72 * mm]
    return [
        Table(
            [cells],
            colWidths=widths,
            style=TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("LINEBELOW", (0, 0), (-1, 0), 1.5, pdf.INK),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]
            ),
        ),
        Spacer(1, 5 * mm),
    ]


def _heading(text: str) -> Flowable:
    return pdf.para(
        pdf.text(text.upper()), pdf.style("x-heading", size=8.5, bold=True, color=pdf.GREY)
    )


#: Lignes par tableau : un seul tableau de 10 000 lignes coûte à ReportLab un temps qui
#: croît plus vite que le nombre de lignes (chaque coupure de page le redécoupe). Des
#: paquets de 500 lignes, à l'en-tête répété, gardent un coût proportionnel.
TABLE_CHUNK = 500
#: Corps des cellules d'un tableau, et ce que leurs marges gauche et droite retirent à la
#: largeur de la colonne (6 points de chaque côté par défaut chez ReportLab).
CELL_SIZE = 8.5
CELL_PADDING = 12


def _table(
    header: Sequence[str],
    rows: Sequence[Sequence[str]],
    widths: Sequence[float],
    *,
    numeric_from: int,
    total: Sequence[str] | None = None,
    padding: float = 3,
    boxed_from: int | None = None,
    groups: Collection[int] = (),
) -> list[Flowable]:
    """Tableau à en-tête répété ; colonnes numériques alignées à droite ; ligne de total.

    Découpé en tableaux de `TABLE_CHUNK` lignes au plus, collés l'un à l'autre : même
    rendu, en-tête en tête de chaque page, total sous le dernier paquet seulement.
    `padding` et `boxed_from` laissent des cases où écrire à la main (feuille de comptage).
    `groups` : rangs des lignes qui titrent un groupe, en gras sur fond.
    """
    cell = pdf.style("x-cell", size=CELL_SIZE)
    cell_right = pdf.style("x-cell-right", size=CELL_SIZE, align="right")
    head_left = pdf.style("x-head", size=7.5, bold=True, color=pdf.GREY)
    head_right = pdf.style("x-head-right", size=7.5, bold=True, color=pdf.GREY, align="right")
    bold = pdf.style("x-total", size=8.5, bold=True)
    bold_right = pdf.style("x-total-right", size=8.5, bold=True, align="right")

    def line(values: Sequence[str], left: object, right: object) -> list[object]:
        return [
            pdf.para(pdf.text(value), right if index >= numeric_from else left)  # type: ignore[arg-type]
            for index, value in enumerate(values)
        ]

    def body(values: Sequence[str]) -> list[object]:
        # Une cellule qui tient sur une ligne est dessinée telle quelle (texte brut, jamais
        # lu comme balise) ; seules les autres passent par un `Paragraph`, qui coupe les
        # lignes mais coûte cher : 10 000 ventes en 37 s au lieu de quelques secondes.
        return [
            value
            if "\n" not in value
            and pdfmetrics.stringWidth(value, pdf.SANS, CELL_SIZE) <= widths[index] - CELL_PADDING
            else pdf.para(pdf.text(value), cell_right if index >= numeric_from else cell)
            for index, value in enumerate(values)
        ]

    heading = line([h.upper() for h in header], head_left, head_right)
    chunks = [rows[start : start + TABLE_CHUNK] for start in range(0, len(rows), TABLE_CHUNK)]
    tables: list[Flowable] = []
    for index, chunk in enumerate(chunks or [rows]):
        first = index * TABLE_CHUNK
        titles = [rank for rank in range(len(chunk)) if first + rank in groups]
        data = [heading] + [
            line(row, bold, bold_right) if rank in titles else body(row)
            for rank, row in enumerate(chunk)
        ]
        styles: list[tuple[Any, ...]] = [
            ("FONT", (0, 1), (-1, -1), pdf.SANS, CELL_SIZE, CELL_SIZE * 1.3),
            ("TEXTCOLOR", (0, 1), (-1, -1), pdf.INK),
            ("ALIGN", (numeric_from, 1), (-1, -1), "RIGHT"),
            ("BACKGROUND", (0, 0), (-1, 0), pdf.HEAD_FILL),
            ("LINEBELOW", (0, 0), (-1, 0), 1.2, pdf.INK),
            ("LINEBELOW", (0, 1), (-1, -1), 0.4, pdf.RULE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), padding),
            ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
        ]
        styles += [("BACKGROUND", (0, rank + 1), (-1, rank + 1), pdf.HEAD_FILL) for rank in titles]
        # Un titre de groupe ne reste jamais seul au pied d'une page.
        last = len(chunk)
        styles += [("NOSPLIT", (0, r + 1), (-1, min(r + 2, last))) for r in titles]
        if boxed_from is not None:
            styles.append(("LINEBEFORE", (boxed_from, 0), (-1, -1), 0.4, pdf.RULE))
            styles.append(("LINEAFTER", (-1, 0), (-1, -1), 0.4, pdf.RULE))
        if total is not None and index == max(len(chunks), 1) - 1:
            data.append(line(total, bold, bold_right))
            styles.append(("LINEABOVE", (0, -1), (-1, -1), 1.2, pdf.INK))
        tables.append(Table(data, colWidths=list(widths), repeatRows=1, style=TableStyle(styles)))
    return tables


def _totals(rows: Sequence[tuple[str, str, bool]]) -> Flowable:
    """Bloc de totaux aligné à droite : (libellé, montant, en gras)."""
    data = [
        [
            pdf.para(
                pdf.text(label), pdf.style("x-tl-b" if strong else "x-tl", size=9, bold=strong)
            ),
            pdf.para(
                pdf.text(value),
                pdf.style("x-tr-b" if strong else "x-tr", size=9, bold=strong, align="right"),
            ),
        ]
        for label, value, strong in rows
    ]
    return KeepTogether([Table(data, colWidths=[60 * mm, 35 * mm], hAlign="RIGHT")])


def _empty(text: str) -> Flowable:
    return pdf.para(pdf.text(text), pdf.style("x-empty", size=9.5, color=pdf.GREY))


def _build(head: Masthead, title: str, story: list[Flowable]) -> bytes:
    return pdf.build_a4(
        [*_header(head, title), *story],
        title=f"{title} — {_period(head)}",
        author=head.company_name,
        footer_left=FOOTER,
    )


# --------------------------------------------------------------------------- ventes


def render_sales(report: SalesReport) -> bytes:
    cur = report.masthead.currency
    story: list[Flowable] = []
    if not report.lines:
        story.append(_empty("Aucune vente sur la période."))
    else:
        story += [
            _heading("Ventes"),
            Spacer(1, 1.5 * mm),
            *_table(
                ["N°", "Date", "Client", "Total", "Payé", "Reste", "Moyen"],
                [
                    [
                        _short(line.sale_no),
                        f"{line.sold_at:%d/%m/%y %H:%M}",
                        line.customer or "—",
                        amount(line.total, cur),
                        amount(line.paid, cur),
                        amount(line.remaining, cur),
                        line.methods,
                    ]
                    for line in report.lines
                ],
                [11 * mm, 25 * mm, WIDTH - 133 * mm, 23 * mm, 23 * mm, 21 * mm, 30 * mm],
                numeric_from=3,
                total=[
                    "",
                    f"{len(report.lines)} ventes",
                    "",
                    amount(report.total, cur),
                    amount(report.paid, cur),
                    amount(report.remaining, cur),
                    "",
                ],
            ),
            Spacer(1, 5 * mm),
            _heading("Par jour"),
            Spacer(1, 1.5 * mm),
            *_table(
                ["Jour", "Ventes", "Total"],
                [[dmy(day), str(count), amount(total, cur)] for day, count, total in report.by_day],
                [WIDTH - 70 * mm, 30 * mm, 40 * mm],
                numeric_from=1,
            ),
            Spacer(1, 5 * mm),
            _heading("Encaissé à la vente, par moyen"),
            Spacer(1, 1.5 * mm),
            *_table(
                ["Moyen", "Montant"],
                [[method, amount(total, cur)] for method, total in report.by_method]
                + (
                    [["Réglé ensuite sur la dette", amount(report.settled_later, cur)]]
                    if report.settled_later
                    else []
                ),
                [WIDTH - 40 * mm, 40 * mm],
                numeric_from=1,
            ),
        ]
    story += [
        Spacer(1, 5 * mm),
        _totals(
            [
                ("Sous-total", amount(report.subtotal, cur), False),
                ("Remises", _minus(report.discounts, cur), False),
                ("TVA", amount(report.taxes, cur), False),
                ("Total des ventes", amount(report.total, cur), True),
                ("Retours", _minus(report.returned, cur), False),
                ("Total net", amount(report.net, cur), True),
                ("Payé", amount(report.paid, cur), False),
                ("Reste dû", amount(report.remaining, cur), False),
            ]
        ),
    ]
    if report.cancelled_count:
        story.append(
            _empty(f"Ventes annulées sur la période (non comptées) : {report.cancelled_count}.")
        )
    return _build(report.masthead, "Ventes", story)


# --------------------------------------------------------------------------- caisse


def render_cash(report: CashReport) -> bytes:
    cur = report.masthead.currency
    story: list[Flowable] = [
        _totals(
            [
                ("Solde de début", amount(report.opening, cur), True),
                ("Entrées", amount(report.cash_in, cur), False),
                ("Sorties", _minus(report.cash_out, cur), False),
                ("Solde de fin", amount(report.closing, cur), True),
            ]
        ),
        Spacer(1, 2 * mm),
        _empty("Les compensations de dette, qui ne touchent pas la caisse, sont exclues."),
        Spacer(1, 4 * mm),
    ]
    if report.by_method:
        story += [
            _heading("Par moyen de paiement (entré moins sorti)"),
            Spacer(1, 1.5 * mm),
            *_table(
                ["Moyen", "Net"],
                [[method, amount(net, cur)] for method, net in report.by_method],
                [WIDTH - 40 * mm, 40 * mm],
                numeric_from=1,
            ),
            Spacer(1, 5 * mm),
            _heading("Par jour"),
            Spacer(1, 1.5 * mm),
            *_table(
                ["Jour", "Entrées", "Sorties", "Net"],
                [
                    [
                        dmy(day),
                        amount(cash_in, cur),
                        amount(cash_out, cur),
                        amount(cash_in - cash_out, cur),
                    ]
                    for day, cash_in, cash_out in report.by_day
                ],
                [WIDTH - 105 * mm, 35 * mm, 35 * mm, 35 * mm],
                numeric_from=1,
                total=[
                    "Total",
                    amount(report.cash_in, cur),
                    amount(report.cash_out, cur),
                    amount(report.cash_in - report.cash_out, cur),
                ],
            ),
            Spacer(1, 5 * mm),
        ]
    if not report.lines:
        story.append(_empty("Aucune entrée ni sortie d'argent sur la période."))
    else:
        zone = report.masthead.edited_at.tzinfo
        story += [
            _heading("Détail"),
            Spacer(1, 1.5 * mm),
            *_table(
                ["Date", "Opération", "Moyen", "Montant"],
                [
                    [
                        f"{line.paid_at.astimezone(zone):%d/%m/%y %H:%M}",
                        cash_line_label(line),
                        PAYMENT_METHODS.get(line.method, line.method),
                        amount(line.signed_amount, cur),
                    ]
                    for line in report.lines
                ],
                [27 * mm, WIDTH - 92 * mm, 33 * mm, 32 * mm],
                numeric_from=3,
            ),
            Spacer(1, 1.5 * mm),
            _empty("Une ligne annulée et son annulation sont listées sans être comptées."),
        ]
    return _build(report.masthead, "Journal de caisse", story)


# ---------------------------------------------------------------------------- stock


def _qty(line: StockReportLine, qty: Decimal | None) -> str:
    if not line.tracked:
        return "non suivi"
    return qty_with_unit(qty if qty is not None else Decimal("0"), line.unit)


def _articles(count: int) -> str:
    return f"{count} article{'s' if count > 1 else ''}"


def render_stock(report: StockReport) -> bytes:
    """Une seule table, rangée par catégorie : chaque catégorie titre ses articles avec
    leur nombre et, au gérant, leur valeur ; le total général ferme la table (ADR 0160)."""
    cur = report.masthead.currency
    title = STOCK_PLACE_TITLES.get(report.place or "", "État du stock")
    story: list[Flowable] = []
    if report.choices:
        chosen = pdf.style("x-choices", size=9.5, bold=True)
        story += [pdf.para(pdf.text(" · ".join(report.choices)), chosen), Spacer(1, 3 * mm)]
    if not report.lines:
        nothing = "Aucun article au dépôt." if report.place == "reserve" else "Aucun article."
        filtered = "Aucun article ne correspond à ces choix."
        story.append(_empty(filtered if report.choices else nothing))
    else:
        story.extend(_stock_table(report, cur))
    notes: list[str] = []
    if report.total_value is not None:
        notes.append("Valeur au coût moyen pondéré (CMP), à la date et à l'heure d'édition.")
        if report.place in ("store", "reserve"):
            notes.append("Valeur du lieu = quantité du lieu × coût moyen de l'article.")
    if report.incomplete_count:
        count = report.incomplete_count
        notes.append(
            f"{_articles(count)} sans prix d'achat : "
            + ("leur valeur n'est" if count > 1 else "sa valeur n'est")
            + " pas dans le total."
        )
    story += [Spacer(1, 3 * mm), *(_empty(note) for note in notes)]
    return _build(report.masthead, title, story)


def _stock_table(report: StockReport, cur: str) -> list[Flowable]:
    every = report.place == "all"
    header = ["Article", *(["En boutique", "Au dépôt", "Total"] if every else ["Quantité"])]
    widths = [24 * mm] * 3 if every else [32 * mm]
    if report.detailed:
        header += ["Coût moyen", "Valeur"]
        widths += [32 * mm, 36 * mm]
    widths = [WIDTH - sum(widths), *widths]
    #: Rang de la quantité totale, où se lit aussi le nombre d'articles d'un groupe.
    counted = 3 if every else 1

    def summed(label: str, count: int, value: Decimal | None) -> list[str]:
        row = [label, *[""] * (len(header) - 1)]
        row[counted] = _articles(count)
        if value is not None:
            row[-1] = amount(value, cur)
        return row

    rows: list[list[str]] = []
    titles: set[int] = set()
    lines = iter(report.lines)
    for group in report.groups:
        titles.add(len(rows))
        rows.append(summed(group.name, group.count, group.value))
        for line in islice(lines, group.count):
            row = [line.name]
            if every:
                row += [_qty(line, line.store_qty), _qty(line, line.reserve_qty)]
            row.append(_qty(line, line.qty))
            if report.detailed:
                row += (
                    ["—", "—"]
                    if line.cost_pending
                    else [amount(line.avg_cost or ZERO, cur), amount(line.value or ZERO, cur)]
                )
            rows.append(row)
    label = "Total général" if report.total_value is None else "Valeur totale du stock"
    total = summed(label, len(report.lines), report.total_value)
    return _table(header, rows, widths, numeric_from=1, total=total, groups=titles)


# ----------------------------------------------------------------------- transferts


def render_transfers(report: TransfersReport) -> bytes:
    """Historique des transferts : quand, sens, article, quantité, qui (ADR 0149)."""
    story: list[Flowable] = []
    if not report.lines:
        story.append(_empty("Aucun transfert sur la période."))
    else:
        story.extend(
            _table(
                ["Date", "Sens", "Article", "Par", "Quantité"],
                [
                    [
                        f"{line.done_at:%d/%m/%Y %H:%M}",
                        line.direction + (f" ({line.note})" if line.note else ""),
                        line.product,
                        line.by,
                        qty_with_unit(line.qty, line.unit),
                    ]
                    for line in report.lines
                ],
                [28 * mm, 50 * mm, WIDTH - 136 * mm, 30 * mm, 28 * mm],
                numeric_from=4,
            )
        )
        count = report.transfer_count
        story += [
            Spacer(1, 3 * mm),
            _empty(
                f"{count} transfert{'s' if count > 1 else ''}. Un transfert ne change ni le "
                "total, ni le coût moyen, ni la valeur du stock."
            ),
        ]
    return _build(report.masthead, "Transferts entre la boutique et le dépôt", story)


# ------------------------------------------------------------------------- dépenses


def render_expenses(report: ExpensesReport) -> bytes:
    cur = report.masthead.currency
    story: list[Flowable] = []
    if not report.lines:
        story.append(_empty("Aucune dépense sur la période."))
    else:
        story += [
            _heading("Par type"),
            Spacer(1, 1.5 * mm),
            *_table(
                ["Type de dépense", "Total"],
                [[name, amount(total, cur)] for name, total in report.by_category],
                [WIDTH - 40 * mm, 40 * mm],
                numeric_from=1,
                total=["Total général", amount(report.total, cur)],
            ),
            Spacer(1, 5 * mm),
            _heading("Détail"),
            Spacer(1, 1.5 * mm),
            *_table(
                ["N°", "Date", "Type", "Libellé", "Montant"],
                [
                    [
                        _short(line.expense_no),
                        dmy(line.spent_at),
                        line.category,
                        f"{line.label} · {line.note}" if line.note else line.label,
                        amount(line.amount, cur),
                    ]
                    for line in report.lines
                ],
                [14 * mm, 22 * mm, 40 * mm, WIDTH - 108 * mm, 32 * mm],
                numeric_from=4,
                total=["", "", "", "Total général", amount(report.total, cur)],
            ),
        ]
    return _build(report.masthead, "Dépenses par type", story)


# ---------------------------------------------------------------------------- achats


def render_purchases(report: purchases.PurchasesReport) -> bytes:
    """Une table par fournisseur : chaque livraison titre ses articles, puis dit son total,
    son payé et son reste ; ensuite les entrées sans dette et les totaux (ADR 0161)."""
    cur = report.masthead.currency
    story: list[Flowable] = []
    if report.choices:
        chosen = pdf.style("x-choices", size=9.5, bold=True)
        story += [pdf.para(pdf.text(" · ".join(report.choices)), chosen), Spacer(1, 3 * mm)]
    if not report.suppliers and not report.loose:
        story.append(
            _empty(
                "Aucun achat ne correspond à ces choix."
                if report.choices
                else "Aucun achat sur la période."
            )
        )
    for totals, deliveries in report.suppliers:
        story += [_heading(totals.name or "—"), Spacer(1, 1.5 * mm)]
        story += _deliveries_table(report, deliveries, cur)
        story.append(Spacer(1, 5 * mm))
    if report.loose:
        story += [_heading("Entrées sans livraison à payer"), Spacer(1, 1.5 * mm)]
        story += _loose_table(report, cur)
        story.append(Spacer(1, 5 * mm))
    if report.suppliers:
        story += [_heading("Total des livraisons par fournisseur"), Spacer(1, 1.5 * mm)]
        story += _suppliers_table(report, cur)
    story.append(Spacer(1, 3 * mm))
    if report.suppliers or report.loose or report.loose_left_out:
        story += [_empty(note) for note in purchases.notes(report)]
    return _build(report.masthead, "Achats", story)


def _priced(line: purchases.PurchaseLine, detailed: bool, cur: str) -> list[str]:
    if not detailed:
        return []
    if line.unit_cost is None or line.total is None:
        return ["—", "—"]
    return [amount(line.unit_cost, cur), amount(line.total, cur)]


def _price_columns(detailed: bool) -> tuple[list[str], list[float]]:
    return (["Prix d'achat", "Total"], [28 * mm, 32 * mm]) if detailed else ([], [])


def _deliveries_table(
    report: purchases.PurchasesReport, deliveries: Sequence[purchases.Delivery], cur: str
) -> list[Flowable]:
    priced, widths = _price_columns(report.detailed)
    header = ["Article", "Quantité", *priced]
    blank = [""] * (len(header) - 1)
    rows: list[list[str]] = []
    titles: set[int] = set()
    for delivery in deliveries:
        titles.add(len(rows))
        said = [
            delivery.delivery_no or "Sans numéro",
            f"{delivery.received_at:%d/%m/%Y %H:%M}",
            delivery.place,
            purchases.STATUS_LABELS.get(delivery.status, delivery.status),
        ]
        rows.append([" · ".join(part for part in said if part), *blank])
        for line in delivery.lines:
            rows.append(
                [
                    line.product,
                    qty_with_unit(line.qty, line.unit),
                    *_priced(line, report.detailed, cur),
                ]
            )
        if not delivery.lines:
            rows.append(["Articles annulés", *blank])
        money = [
            f"Total {amount(delivery.total, cur)}",
            f"Payé {amount(delivery.paid, cur)}",
            f"Reste {amount(delivery.remaining, cur)}",
        ]
        if delivery.abandoned:
            money.append(f"Abandonné {amount(delivery.abandoned, cur)}")
        rows.append([" · ".join(money), *blank])
        if delivery.late_value:
            late = amount(delivery.late_value, cur)
            rows.append([f"dont {late} de prix renseignés après, hors du total", *blank])
    first = WIDTH - 30 * mm - sum(widths)
    return _table(header, rows, [first, 30 * mm, *widths], numeric_from=1, groups=titles)


def _loose_table(report: purchases.PurchasesReport, cur: str) -> list[Flowable]:
    priced, widths = _price_columns(report.detailed)
    rows = [
        [
            f"{entry.received_at:%d/%m/%y %H:%M}",
            " · ".join(p for p in (entry.supplier or "Sans fournisseur", entry.place) if p),
            entry.line.product,
            qty_with_unit(entry.line.qty, entry.line.unit),
            *_priced(entry.line, report.detailed, cur),
        ]
        for entry in report.loose
    ]
    rest = WIDTH - 52 * mm - sum(widths)
    return _table(
        ["Date", "Fournisseur", "Article", "Quantité", *priced],
        rows,
        [26 * mm, rest * 0.42, rest * 0.58, 26 * mm, *widths],
        numeric_from=3,
        total=["Total", "", "", "", "", amount(report.loose_total, cur)]
        if report.detailed
        else None,
    )


def _suppliers_table(report: purchases.PurchasesReport, cur: str) -> list[Flowable]:
    given_up = bool(report.grand_total.abandoned)

    def row(totals: purchases.SupplierTotals) -> list[str]:
        values = [totals.total, totals.paid, totals.remaining]
        values += [totals.abandoned] if given_up else []
        return [totals.name or "—", str(totals.count), *(amount(value, cur) for value in values)]

    columns = ["Total", "Payé", "Reste", *(["Abandonné"] if given_up else [])]
    widths = [28 * mm] * len(columns)
    return _table(
        ["Fournisseur", "Livraisons", *columns],
        [row(totals) for totals, _ in report.suppliers],
        [WIDTH - 22 * mm - sum(widths), 22 * mm, *widths],
        numeric_from=1,
        total=row(report.grand_total),
    )


# ---------------------------------------------------------------------------- dettes


def render_debts(report: DebtsReport) -> bytes:
    cur = report.masthead.currency
    labels = [label for label, _ in AGING_BUCKETS]
    story: list[Flowable] = []
    for section in report.sections:
        story += [_heading(section.title), Spacer(1, 1.5 * mm)]
        if not section.parties:
            story += [_empty("Personne."), Spacer(1, 5 * mm)]
            continue
        story += [
            *_table(
                ["Nom", "Depuis le", *labels, "Total"],
                [
                    [
                        party.name or "—",
                        dmy(party.since),
                        *[amount(value, cur) if value else "" for value in party.buckets],
                        amount(party.total, cur),
                    ]
                    for party in section.parties
                ],
                [WIDTH - 134 * mm, 21 * mm, 22 * mm, 22 * mm, 22 * mm, 22 * mm, 25 * mm],
                numeric_from=2,
                total=[
                    "Total",
                    "",
                    *[amount(v, cur) for v in section.buckets],
                    amount(section.total, cur),
                ],
            ),
            Spacer(1, 6 * mm),
        ]
    story.append(
        _empty(
            "Ancienneté comptée depuis la naissance de chaque dette, au "
            f"{dmy(report.today)} ; dettes ouvertes ou en partie payées seulement."
        )
    )
    return _build(report.masthead, "Dettes clients et fournisseurs", story)


#: Le lieu dans le nom du fichier : « Stock-depot-2026-12-17-… » (ADR 0149).
_PLACE_FILE_NAMES = {"store": "-boutique", "reserve": "-depot", "all": "-boutique-et-depot"}


def filename(kind: str, head: Masthead, *, place: str | None = None, ext: str = "pdf") -> str:
    """« Ventes-2026-11-01-au-2026-11-30-Boutique-Keur-Fatou.pdf »."""
    names = {
        "sales": "Ventes",
        "cash": "Caisse",
        "stock": "Stock" + _PLACE_FILE_NAMES.get(place or "", ""),
        "expenses": "Depenses",
        "debts": "Dettes",
        "transfers": "Transferts",
        "purchases": "Achats",
    }
    if head.period_from and head.period_to:
        when = f"{head.period_from.isoformat()}-au-{head.period_to.isoformat()}"
    else:
        when = head.edited_at.date().isoformat()
    return f"{names[kind]}-{when}-{pdf.slug(head.company_name)}.{ext}"


# Le gabarit commun, pour les documents d'un autre module (inventaire, ADR 0157).
table = _table
heading = _heading
empty = _empty
build = _build
