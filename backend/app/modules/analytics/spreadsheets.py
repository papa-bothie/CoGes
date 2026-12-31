"""Les états en Excel (prompt 49 F3, ADR 0149) : mêmes chiffres que les PDF.

Fonctions **pures** : un rapport de `reports.py` entre, les octets d'un classeur sortent.
Les quantités et les montants restent des nombres ; les textes passent par
`tabular.write_xlsx`, qui neutralise toute formule (ADR 0045).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.errors import BusinessRuleError
from app.core.units import unit_word
from app.modules.analytics import purchases
from app.modules.analytics.reports import (
    STOCK_PLACE_TITLES,
    StockReport,
    StockReportLine,
    TransfersReport,
)
from app.modules.importexport import tabular

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

#: Comme l'export des référentiels (ADR 0041) : au-delà, 409.
MAX_ROWS = 10_000

#: Seconde feuille de l'état du stock (ADR 0160).
TOTALS_SHEET = "Par catégorie"


class SpreadsheetTooLargeError(BusinessRuleError):
    code = "report_too_large"
    default_message = "Plus de 10 000 lignes : ce classeur ne peut pas être fait tout de suite."


def _qty(line: StockReportLine, qty: Decimal | None) -> Decimal | str:
    if not line.tracked:
        return "non suivi"
    return qty if qty is not None else Decimal("0")


def stock_xlsx(report: StockReport) -> bytes:
    """Une ligne par article ; « Tout » a les colonnes En boutique, Au dépôt, Total.

    Sans `costs:read`, ni coût moyen ni valeur par article (ADR 0137) : la valeur totale
    reste à qui la voit à l'écran, sur une dernière ligne. Les totaux par catégorie ont
    leur feuille (ADR 0160) : la liste des articles reste triable, sans sous-total dedans.
    """
    title = STOCK_PLACE_TITLES.get(report.place or "", "État du stock")
    all_places = report.place == "all"
    headers = ["Article", "Catégorie", "Unité"]
    headers += ["En boutique", "Au dépôt", "Total"] if all_places else ["Quantité"]
    if report.detailed:
        headers += ["Coût moyen", "Valeur"]
    rows: list[list[Any]] = []
    for line in report.lines:
        row: list[Any] = [line.name, line.category, unit_word(line.unit)]
        if all_places:
            row += [_qty(line, line.store_qty), _qty(line, line.reserve_qty), _qty(line, line.qty)]
        else:
            row.append(_qty(line, line.qty))
        if report.detailed:
            row += [None, None] if line.cost_pending else [line.avg_cost, line.value]
        rows.append(row)
    if report.total_value is not None:
        rows.append(["Valeur totale du stock", *[None] * (len(headers) - 2), report.total_value])
    return tabular.write_workbook(
        [
            tabular.Sheet(title, headers, rows),
            tabular.Sheet(TOTALS_SHEET, *_totals(report)),
        ]
    )


def _totals(report: StockReport) -> tuple[list[str], list[list[Any]]]:
    """« Par catégorie » : nombre d'articles, valeur au gérant, puis les choix faits."""
    headers = ["Catégorie", "Articles", *(["Valeur"] if report.detailed else [])]
    rows: list[list[Any]] = [
        [group.name, group.count, *([group.value] if report.detailed else [])]
        for group in report.groups
    ]
    total: list[Any] = ["Total général", len(report.lines)]
    rows.append([*total, *([report.total_value] if report.detailed else [])])
    notes = [f"Édité le {report.masthead.edited_at:%d/%m/%Y à %H:%M}", *report.choices]
    if report.incomplete_count:
        notes.append(f"Articles sans prix d'achat, hors de la valeur : {report.incomplete_count}")
    return headers, [*rows, [None], *([note] for note in notes)]


def transfers_xlsx(report: TransfersReport) -> bytes:
    """Une ligne par article transféré : date, heure, sens, article, quantité, qui, note."""
    headers = ["Date", "Heure", "Sens", "Article", "Quantité", "Unité", "Par", "Note"]
    rows = [
        [
            f"{line.done_at:%d/%m/%Y}",
            f"{line.done_at:%H:%M}",
            line.direction,
            line.product,
            line.qty,
            unit_word(line.unit),
            line.by,
            line.note,
        ]
        for line in report.lines
    ]
    return tabular.write_xlsx(headers, rows, title="Transferts")


def purchases_xlsx(report: purchases.PurchasesReport) -> bytes:
    """Une ligne par article acheté, puis les totaux par fournisseur sur leur feuille.

    Total, payé et reste d'une livraison ne sont que sur sa première ligne : la somme d'une
    colonne reste juste. Sans `costs:read`, ni prix d'achat ni total de ligne (ADR 0161).
    """
    headers = ["Date", "Heure", "Livraison", "Fournisseur"]
    headers += ["Lieu"] if report.with_places else []
    headers += ["Article", "Quantité", "Unité"]
    headers += ["Prix d'achat", "Total de ligne"] if report.detailed else []
    headers += ["Total de la livraison", "Payé", "Reste", "Statut"]

    def article(line: purchases.PurchaseLine | None) -> list[Any]:
        if line is None:
            return ["Articles annulés", None, None, *([None, None] if report.detailed else [])]
        priced = [line.unit_cost, line.total] if report.detailed else []
        return [line.product, line.qty, unit_word(line.unit), *priced]

    rows: list[list[Any]] = []
    for _, deliveries in report.suppliers:
        for delivery in deliveries:
            start: list[Any] = [
                f"{delivery.received_at:%d/%m/%Y}",
                f"{delivery.received_at:%H:%M}",
                delivery.delivery_no or "Sans numéro",
                delivery.supplier,
                *([delivery.place] if report.with_places else []),
            ]
            status = purchases.STATUS_LABELS.get(delivery.status, delivery.status)
            money: list[Any] = [delivery.total, delivery.paid, delivery.remaining]
            lines: list[purchases.PurchaseLine | None] = [*delivery.lines] or [None]
            for line in lines:
                rows.append([*start, *article(line), *money, status])
                money = [None, None, None]
    for entry in report.loose:
        rows.append(
            [
                f"{entry.received_at:%d/%m/%Y}",
                f"{entry.received_at:%H:%M}",
                "Sans livraison à payer",
                entry.supplier,
                *([entry.place] if report.with_places else []),
                *article(entry.line),
                None,
                None,
                None,
                None,
            ]
        )
    return tabular.write_workbook(
        [
            tabular.Sheet("Achats", headers, rows),
            tabular.Sheet("Par fournisseur", *_supplier_totals(report)),
        ]
    )


def _supplier_totals(report: purchases.PurchasesReport) -> tuple[list[str], list[list[Any]]]:
    headers = ["Fournisseur", "Livraisons", "Total", "Payé", "Reste", "Abandonné"]
    every = [*(totals for totals, _ in report.suppliers), report.grand_total]
    rows: list[list[Any]] = [
        [t.name, t.count, t.total, t.paid, t.remaining, t.abandoned] for t in every
    ]
    if report.detailed and report.loose:
        rows += [[None], ["Entrées sans livraison à payer", len(report.loose), report.loose_total]]
    late = sum((d.late_value for _, group in report.suppliers for d in group), Decimal("0"))
    if late:
        rows += [[None], ["Prix renseignés après, hors du total", None, late]]
    head = report.masthead
    said = [
        f"Du {head.period_from:%d/%m/%Y} au {head.period_to:%d/%m/%Y}",
        f"Édité le {head.edited_at:%d/%m/%Y à %H:%M}",
        *report.choices,
        *purchases.notes(report),
    ]
    return headers, [*rows, [None], *([line] for line in said)]
