"""Gabarit A4 commun : facture, devis, bon de livraison (ADR 0112, 0130, 0136).

La mise en page de la facture claire (lot A, ADR 0130), tirée de `render_invoice` pour que
le devis et le bon de livraison la **réutilisent** au lieu de la recopier : en-tête à logo
et pastilles, « De » et grand titre, cadre du destinataire, tableau à en-tête répété,
totaux, mentions, bas de page avec cadres de signature. Fonction pure : des données
entrent, des octets sortent. Aucune règle métier ici, seulement de la mise en page.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, KeepTogether, Spacer, Table, TableStyle

from app.core import pdf
from app.core.display import amount, document_qty, qty_with_unit


@dataclass(frozen=True, slots=True)
class A4Shop:
    name: str
    currency: str
    address: str | None
    phone: str | None
    ninea: str | None
    rc: str | None
    receipt_footer: str | None
    #: Adresse e-mail de la boutique (ADR 0139) : en tête quand elle est remplie.
    email: str | None = None


@dataclass(frozen=True, slots=True)
class A4Line:
    name: str
    description: str | None
    unit: str
    qty: Decimal
    #: `None` : le document ne montre pas les prix (bon de livraison par défaut).
    unit_price: Decimal | None = None
    discount: Decimal = Decimal("0")
    line_total: Decimal | None = None


@dataclass(frozen=True, slots=True)
class A4Row:
    """Une ligne « libellé — valeur » d'un bloc de totaux."""

    label: str
    value: str
    strong: bool = False


@dataclass(frozen=True, slots=True)
class A4Box:
    """Cadre d'une partie : « FACTURÉ À », « DEVIS POUR », « LIVRER À »."""

    label: str
    name: str
    lines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class A4Section:
    """Bloc titré de lignes à montant, comme « RETOURS SUR CETTE VENTE »."""

    label: str
    rows: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class A4Statement:
    """Une mention sous les totaux. `markup` : texte déjà échappé, gras compris."""

    markup: str
    tone: Literal["base", "grey", "strong"] = "base"


@dataclass(frozen=True, slots=True)
class A4Signature:
    label: str
    hint: str | None = None


@dataclass(frozen=True, slots=True)
class A4DeliveryLine:
    """Une ligne du bordereau de livraison (ADR 0139) : commandé, livré, reste."""

    name: str
    description: str | None
    unit: str
    ordered: Decimal
    delivered: Decimal
    remaining: Decimal
    observation: str | None = None
    #: `None` : le bon ne montre pas les prix.
    unit_price: Decimal | None = None
    amount: Decimal | None = None


@dataclass(frozen=True, slots=True)
class A4Visa:
    """Cadre de visa du bordereau : « Visa du client », « Visa du fournisseur ».

    `fields` : (libellé, valeur) ; une valeur absente laisse des pointillés à remplir.
    `notes` : un bloc libre (« Réserves ») ; vide, des lignes en pointillé."""

    label: str
    fields: tuple[tuple[str, str | None], ...] = ()
    notes: tuple[str, str | None] | None = None


@dataclass(frozen=True, slots=True)
class A4Grid:
    """Un tableau libre à la place des lignes d'articles (reçu de règlement, ADR 0142).

    `columns` : (en-tête, largeur — 0 pour la colonne qui prend le reste, à droite ?).
    `strong` : index des colonnes écrites en gras.
    """

    columns: tuple[tuple[str, float, bool], ...]
    rows: tuple[tuple[str, ...], ...]
    strong: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class A4Document:
    shop: A4Shop
    logo_png: bytes | None
    #: Grand titre à droite : « FACTURE », « DEVIS », « BON DE LIVRAISON ».
    title: str
    #: Numéro, dates… à droite sous le titre.
    facts: tuple[tuple[str, str], ...]
    #: Titre du PDF (métadonnées).
    pdf_title: str
    boxes: tuple[A4Box, ...]
    lines: tuple[A4Line, ...]
    show_prices: bool = True
    seller: str | None = None
    #: Bandeau en tête de la première page (« VENTE ANNULÉE »).
    banner: str | None = None
    #: Détail au-dessus du total, le total (clair entre deux filets), puis ce qui suit.
    before_total: tuple[A4Row, ...] = ()
    total: A4Row | None = None
    after_total: tuple[A4Row, ...] = ()
    sections: tuple[A4Section, ...] = ()
    statements: tuple[A4Statement, ...] = ()
    closing_title: str = "Merci pour votre confiance"
    closing_sections: tuple[tuple[str, tuple[str, ...]], ...] = ()
    edited_with: str = "Document édité avec CoGes"
    signatures: tuple[A4Signature, ...] = field(
        default_factory=lambda: (A4Signature("Signature et cachet"),)
    )
    #: Bordereau de livraison (ADR 0139) : remplace `lines` par le tableau commandé /
    #: livré / reste / observations, et les signatures par des cadres de visa.
    delivery_lines: tuple[A4DeliveryLine, ...] | None = None
    visas: tuple[A4Visa, ...] = ()
    #: Tableau libre (reçu de règlement) : remplace `lines`.
    grid: A4Grid | None = None


def initials(name: str) -> str:
    """Premières lettres des deux derniers mots, signes ignorés : « Diop & Fils <Keur> »
    → « FK ». Le résultat passe encore par `pdf.text` avant ReportLab."""
    letters = [
        next(c for c in word if c.isalnum())
        for word in name.split()
        if any(c.isalnum() for c in word)
    ]
    return "".join(letters[-2:]).upper()


def _line_no(index: int) -> str:
    """« 01 », « 02 »… : le numéro d'une ligne du tableau."""
    return f"{index + 1:02d}"


def _ids(shop: A4Shop) -> str:
    return " · ".join(
        part for part in (shop.ninea and f"NINEA {shop.ninea}", shop.rc and f"RC {shop.rc}") if part
    )


_FLAT = [
    ("LEFTPADDING", (0, 0), (-1, -1), 0),
    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ("TOPPADDING", (0, 0), (-1, -1), 0),
    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
]


def render_a4(document: A4Document) -> bytes:
    """Document A4 clair (ADR 0130) : aucun aplat foncé, l'accent n'écrit que du texte,
    l'en-tête du tableau et le total sont en accent clair entre deux filets, en gras,
    repérables imprimés en gris. Couleurs : les `pdf.INVOICE_*` et `recu-*`."""
    shop = document.shop
    width = pdf.A4_CONTENT_WIDTH
    grey_hex = pdf.PALETTE["coges-recu-gris"]
    base = pdf.style("base", size=10)
    grey = pdf.style("grey", size=9, color=pdf.GREY)
    bold = pdf.style("bold", size=10, bold=True)
    right = pdf.style("right", size=10, align="right")
    right_bold = pdf.style("right-bold", size=10, bold=True, align="right")
    label = pdf.style("label", size=8, bold=True, color=pdf.INVOICE_ACCENT)
    band = pdf.style("band", size=8, bold=True)
    band_right = pdf.style("band-right", size=8, bold=True, align="right")

    # En-tête : logo (ou initiales) et nom à gauche, coordonnées à pastilles à droite.
    image = pdf.logo(document.logo_png, max_width=34 * mm, max_height=16 * mm)
    mark: Flowable = image or pdf.Initials(initials(shop.name))
    name = pdf.para(
        pdf.text(shop.name), pdf.style("shop", size=14, bold=True, color=pdf.INVOICE_ACCENT)
    )
    brand = Table(
        [[mark, name]],
        colWidths=[(image.drawWidth if image else 15 * mm) + 4 * mm, None],
        style=TableStyle(_FLAT),
        hAlign="LEFT",
    )
    contacts: list[Flowable] = []
    widths: list[float] = []
    coordinates: list[tuple[Literal["phone", "pin"], str | None, float]] = [
        ("phone", shop.phone, 30 * mm),
        ("pin", shop.address, 52 * mm),
    ]
    for icon, value, room in coordinates:
        if value:
            contacts += [
                pdf.Pastille(icon),
                pdf.para(pdf.text(value), pdf.style("contact", size=8.5)),
            ]
            widths += [7.5 * mm, room]
    right_room = sum(widths)
    blocks: list[Flowable] = []
    if contacts:
        blocks.append(Table([contacts], colWidths=widths, style=TableStyle(_FLAT), hAlign="LEFT"))
    if shop.email:
        # L'e-mail sous le téléphone et l'adresse (ADR 0139) : la ligne resterait trop large.
        right_room = max(right_room, 60 * mm)
        if blocks:
            blocks.append(Spacer(1, 1.5 * mm))
        blocks.append(
            Table(
                [
                    [
                        pdf.Pastille("mail"),
                        pdf.para(pdf.text(shop.email), pdf.style("contact", size=8.5)),
                    ]
                ],
                colWidths=[7.5 * mm, right_room - 7.5 * mm],
                style=TableStyle(_FLAT),
                hAlign="LEFT",
            )
        )
    header = Table(
        [[brand, blocks or ""]],
        colWidths=[width - right_room, right_room],
        style=TableStyle(
            [
                *_FLAT,
                ("LINEBELOW", (0, 0), (-1, 0), 1.5, pdf.INVOICE_RULE),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4 * mm),
            ]
        ),
    )

    # « De » à gauche, grand titre, numéro, dates et vendeur à droite.
    sender: list[Flowable] = [
        pdf.para("DE", label),
        pdf.para(pdf.text(shop.name), pdf.style("from", size=12, bold=True)),
    ]
    if shop.address:
        sender.append(pdf.para(pdf.text(shop.address), base))
    if shop.phone:
        sender.append(pdf.para(pdf.text(f"Tél. {shop.phone}"), base))
    if shop.email:
        sender.append(pdf.para(pdf.text(shop.email), base))
    if ids := _ids(shop):
        sender.append(pdf.para(pdf.text(ids), grey))
    facts = Table(
        [
            [pdf.para(pdf.text(key), right_bold), pdf.para(pdf.text(value), right)]
            for key, value in document.facts
        ],
        colWidths=[32 * mm, 34 * mm],
        hAlign="RIGHT",
        style=TableStyle([*_FLAT, ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]),
    )
    title_size = 30 if len(document.title) <= 10 else 22
    title: list[Flowable] = [
        pdf.para(
            pdf.text(document.title),
            pdf.style(
                f"title-{title_size}",
                size=title_size,
                bold=True,
                color=pdf.INVOICE_ACCENT,
                align="right",
            ),
        ),
        Spacer(1, 2.5 * mm),
        facts,
    ]
    if document.seller:
        title.append(
            pdf.para(
                pdf.text(f"Servi par : {document.seller}"),
                pdf.style("seller", size=9, color=pdf.GREY, align="right"),
            )
        )
    parties = Table(
        [[sender, title]],
        colWidths=[width - 74 * mm, 74 * mm],
        style=TableStyle([*_FLAT, ("VALIGN", (0, 0), (-1, -1), "TOP")]),
    )

    # Cadres des parties : le client, puis la livraison s'il y en a une.
    cells: list[Table] = []
    for box in document.boxes:
        content: list[Flowable] = [
            pdf.para(pdf.text(box.label), label),
            pdf.para(pdf.text(box.name), pdf.style("client", size=11, bold=True)),
        ]
        content += [pdf.para(pdf.text(line), base) for line in box.lines if line]
        cells.append(
            Table(
                [[content]],
                colWidths=[86 * mm],
                hAlign="LEFT",
                style=TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), pdf.INVOICE_ACCENT_LIGHT),
                        ("ROUNDEDCORNERS", [6, 6, 6, 6]),
                        ("LEFTPADDING", (0, 0), (-1, -1), 10),
                        ("TOPPADDING", (0, 0), (-1, -1), 7),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]
                ),
            )
        )

    story: list[Flowable] = []
    if document.banner:
        story.append(
            pdf.para(
                pdf.text(document.banner),
                pdf.style("cancelled", size=16, bold=True, align="center"),
            )
        )
    story += [header, Spacer(1, 6 * mm), parties, Spacer(1, 4 * mm)]
    if len(cells) == 1:
        story.append(cells[0])
    elif cells:
        story.append(
            Table(
                [cells[:2]],
                colWidths=[width / 2, width / 2],
                style=TableStyle([*_FLAT, ("VALIGN", (0, 0), (-1, -1), "TOP")]),
            )
        )
    story.append(Spacer(1, 5 * mm))
    story.append(
        _grid_table(document.grid, base=base, band=band, band_right=band_right, width=width)
        if document.grid is not None
        else _delivery_table(
            document,
            document.delivery_lines,
            base=base,
            grey=grey,
            right=right,
            band=band,
            band_right=band_right,
            grey_hex=grey_hex,
            width=width,
        )
        if document.delivery_lines is not None
        else _lines_table(
            document,
            base=base,
            grey=grey,
            right=right,
            band=band,
            band_right=band_right,
            grey_hex=grey_hex,
            width=width,
        )
    )

    # Totaux à droite : détail, « Total » clair entre deux filets, puis ce qui suit.
    totals: list[list[Flowable]] = []

    def total_row(row: A4Row) -> None:
        totals.append(
            [
                pdf.para(pdf.text(row.label), bold if row.strong else base),
                pdf.para(pdf.text(row.value), right_bold if row.strong else right),
            ]
        )

    for row in document.before_total:
        total_row(row)
    total_index = len(totals)
    if document.total is not None:
        totals.append(
            [
                pdf.para(pdf.text(document.total.label), pdf.style("total", size=12, bold=True)),
                pdf.para(
                    pdf.text(document.total.value),
                    pdf.style("total-right", size=12, bold=True, align="right"),
                ),
            ]
        )
    for row in document.after_total:
        total_row(row)
    if totals:
        highlight: list[Any] = (
            [
                ("BACKGROUND", (0, total_index), (-1, total_index), pdf.INVOICE_ACCENT_LIGHT),
                ("LINEABOVE", (0, total_index), (-1, total_index), 1, pdf.INVOICE_RULE),
                ("LINEBELOW", (0, total_index), (-1, total_index), 1, pdf.INVOICE_RULE),
                ("TOPPADDING", (0, total_index), (-1, total_index), 7),
                ("BOTTOMPADDING", (0, total_index), (-1, total_index), 7),
            ]
            if document.total is not None
            else []
        )
        story += [
            Spacer(1, 4 * mm),
            Table(
                totals, colWidths=[50 * mm, 35 * mm], hAlign="RIGHT", style=TableStyle(highlight)
            ),
        ]

    for section in document.sections:
        block: list[Flowable] = [pdf.para(pdf.text(section.label), label)]
        for text_value, value in section.rows:
            block.append(
                Table(
                    [[pdf.para(pdf.text(text_value), base), pdf.para(pdf.text(value), right)]],
                    colWidths=[width - 35 * mm, 35 * mm],
                )
            )
        story += [Spacer(1, 5 * mm), KeepTogether(block)]

    if document.statements:
        story.append(Spacer(1, 5 * mm))
        tones = {"base": base, "grey": grey, "strong": bold}
        story += [
            pdf.para(statement.markup, tones[statement.tone]) for statement in document.statements
        ]
    story.append(Spacer(1, 6 * mm))
    story.append(_closing(document, base=base, grey=grey, label=label, width=width))
    return pdf.build_a4(story, title=document.pdf_title, author=shop.name)


def _lines_table(
    document: A4Document,
    *,
    base: ParagraphStyle,
    grey: ParagraphStyle,
    right: ParagraphStyle,
    band: ParagraphStyle,
    band_right: ParagraphStyle,
    grey_hex: str,
    width: float,
) -> Table:
    """Tableau : en-tête clair entre deux filets, répété ; N°, désignation (description et
    remise en petit), puis prix, quantité, total — ou la quantité seule sans les prix."""
    cur = document.shop.currency
    head: list[Flowable | str] = [pdf.para("N°", band), pdf.para("DÉSIGNATION", band)]
    if document.show_prices:
        head += [
            pdf.para("PRIX UNITAIRE", band_right),
            pdf.para("QTÉ", band_right),
            pdf.para("TOTAL", band_right),
        ]
        widths = [12 * mm, width - 12 * mm - 3 * 28 * mm, 28 * mm, 28 * mm, 28 * mm]
    else:
        head.append(pdf.para("QUANTITÉ", band_right))
        widths = [12 * mm, width - 12 * mm - 36 * mm, 36 * mm]
    rows: list[list[Flowable | str]] = [head]
    for index, line in enumerate(document.lines):
        designation = f"<b>{pdf.text(line.name)}</b>"
        smalls = [line.description]
        if document.show_prices and line.discount > 0:
            smalls.append(f"Remise : -{amount(line.discount, cur)}")
        for small in smalls:
            if small:
                designation += f'<br/><font size="8" color="{grey_hex}">{pdf.text(small)}</font>'
        row: list[Flowable | str] = [
            pdf.para(_line_no(index), grey),
            pdf.para(designation, base),
        ]
        if document.show_prices:
            row += [
                pdf.para(pdf.text(amount(line.unit_price or Decimal(0), cur)), right),
                pdf.para(pdf.text(document_qty(line.qty, line.unit)), right),
                pdf.para(pdf.text(amount(line.line_total or Decimal(0), cur)), right),
            ]
        else:
            row.append(pdf.para(pdf.text(document_qty(line.qty, line.unit)), right))
        rows.append(row)
    return Table(
        rows,
        colWidths=widths,
        repeatRows=1,
        style=TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), pdf.INVOICE_ACCENT_LIGHT),
                ("LINEABOVE", (0, 0), (-1, 0), 1, pdf.INVOICE_RULE),
                ("LINEBELOW", (0, 0), (-1, 0), 1, pdf.INVOICE_RULE),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [pdf.PAPER, pdf.HEAD_FILL]),
                ("LINEBELOW", (0, 1), (-1, -1), 0.5, pdf.RULE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
            ]
        ),
    )


_DOTS = "." * 60


def _grid_table(
    grid: A4Grid,
    *,
    base: ParagraphStyle,
    band: ParagraphStyle,
    band_right: ParagraphStyle,
    width: float,
) -> Table:
    """Tableau libre, même habillage que les lignes d'une facture (ADR 0130)."""
    cell = pdf.style("grid-cell", size=9)
    cell_right = pdf.style("grid-cell-right", size=9, align="right")
    widths = [column_width for _, column_width, _ in grid.columns]
    flexible = width - sum(widths)
    widths = [column_width or flexible for column_width in widths]
    rows: list[list[Flowable | str]] = [
        [
            pdf.para(pdf.text(title), band_right if right else band)
            for title, _, right in grid.columns
        ]
    ]
    for values in grid.rows:
        row: list[Flowable | str] = []
        for index, value in enumerate(values):
            markup = pdf.text(value)
            if index in grid.strong:
                markup = f"<b>{markup}</b>"
            row.append(pdf.para(markup, cell_right if grid.columns[index][2] else cell))
        rows.append(row)
    return Table(
        rows,
        colWidths=widths,
        repeatRows=1,
        style=TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), pdf.INVOICE_ACCENT_LIGHT),
                ("LINEABOVE", (0, 0), (-1, 0), 1, pdf.INVOICE_RULE),
                ("LINEBELOW", (0, 0), (-1, 0), 1, pdf.INVOICE_RULE),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [pdf.PAPER, pdf.HEAD_FILL]),
                ("LINEBELOW", (0, 1), (-1, -1), 0.5, pdf.RULE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
            ]
        ),
    )


def _delivery_table(
    document: A4Document,
    lines: tuple[A4DeliveryLine, ...],
    *,
    base: ParagraphStyle,
    grey: ParagraphStyle,
    right: ParagraphStyle,
    band: ParagraphStyle,
    band_right: ParagraphStyle,
    grey_hex: str,
    width: float,
) -> Table:
    """Bordereau (ADR 0139) : N°, description, quantité commandée, livrée, reste à livrer,
    observations ; prix unitaire et montant livrés si le bon montre les prix."""
    cur = document.shop.currency
    small = pdf.style("cell-small", size=8.5)
    small_right = pdf.style("cell-small-right", size=8.5, align="right")
    head: list[Flowable | str] = [
        pdf.para("N°", band),
        pdf.para("DESCRIPTION", band),
        pdf.para("QTÉ COMMANDÉE", band_right),
        pdf.para("QTÉ LIVRÉE", band_right),
        pdf.para("RESTE À LIVRER", band_right),
    ]
    if document.show_prices:
        head += [pdf.para("PRIX UNITAIRE", band_right), pdf.para("MONTANT", band_right)]
        widths = [8 * mm, 0.0, 18 * mm, 18 * mm, 18 * mm, 22 * mm, 24 * mm, 28 * mm]
    else:
        widths = [10 * mm, 0.0, 24 * mm, 24 * mm, 24 * mm, 36 * mm]
    head.append(pdf.para("OBSERVATIONS", band))
    widths[1] = width - sum(widths)
    rows: list[list[Flowable | str]] = [head]
    for index, line in enumerate(lines):
        designation = f"<b>{pdf.text(line.name)}</b>"
        if line.description:
            designation += (
                f'<br/><font size="8" color="{grey_hex}">{pdf.text(line.description)}</font>'
            )
        row: list[Flowable | str] = [
            pdf.para(_line_no(index), grey),
            pdf.para(designation, base),
            pdf.para(pdf.text(qty_with_unit(line.ordered, line.unit)), small_right),
            pdf.para(f"<b>{pdf.text(qty_with_unit(line.delivered, line.unit))}</b>", small_right),
            pdf.para(pdf.text(qty_with_unit(line.remaining, line.unit)), small_right),
        ]
        if document.show_prices:
            row += [
                pdf.para(pdf.text(amount(line.unit_price or Decimal(0), cur)), small_right),
                pdf.para(pdf.text(amount(line.amount or Decimal(0), cur)), small_right),
            ]
        row.append(pdf.para(pdf.text(line.observation or ""), small))
        rows.append(row)
    return Table(
        rows,
        colWidths=widths,
        repeatRows=1,
        style=TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), pdf.INVOICE_ACCENT_LIGHT),
                ("LINEABOVE", (0, 0), (-1, 0), 1, pdf.INVOICE_RULE),
                ("LINEBELOW", (0, 0), (-1, 0), 1, pdf.INVOICE_RULE),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [pdf.PAPER, pdf.HEAD_FILL]),
                ("LINEBELOW", (0, 1), (-1, -1), 0.5, pdf.RULE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
            ]
        ),
    )


def _visa_box(visa: A4Visa, box_width: float, *, base: ParagraphStyle) -> Table:
    """Un cadre de visa : libellé, champs (valeur ou pointillés), bloc libre."""
    content: list[Flowable] = [
        pdf.para(pdf.text(visa.label), pdf.style("visa", size=10, bold=True)),
        Spacer(1, 2 * mm),
    ]
    for key, value in visa.fields:
        if key == "Signature":
            content += [pdf.para(pdf.text(f"{key} :"), base), Spacer(1, 14 * mm)]
            continue
        shown = pdf.text(value) if value else _DOTS[:30]
        content.append(pdf.para(f"{pdf.text(key)} : {shown}", base))
        content.append(Spacer(1, 1.5 * mm))
    if visa.notes is not None:
        key, value = visa.notes
        content.append(pdf.para(f"{pdf.text(key)} :", base))
        if value:
            content.append(pdf.para(pdf.text(value), base))
        else:
            content += [
                pdf.para(_DOTS, pdf.style("dots", size=10, color=pdf.GREY)) for _ in range(3)
            ]
    return Table(
        [[content]],
        colWidths=[box_width],
        style=TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 1.5, pdf.RULE),
                ("ROUNDEDCORNERS", [6, 6, 6, 6]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        ),
    )


def _signature_box(signature: A4Signature, box_width: float) -> Table:
    content: list[Flowable] = [
        pdf.para(
            pdf.text(signature.label),
            pdf.style("sign", size=9, color=pdf.GREY, align="center"),
        )
    ]
    if signature.hint:
        content.append(
            pdf.para(
                pdf.text(signature.hint),
                pdf.style("sign-hint", size=8, color=pdf.GREY, align="center"),
            )
        )
    return Table(
        [[content]],
        colWidths=[box_width],
        rowHeights=[24 * mm],
        style=TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 1.5, pdf.RULE),
                ("ROUNDEDCORNERS", [6, 6, 6, 6]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
            ]
        ),
    )


def _closing(
    document: A4Document,
    *,
    base: ParagraphStyle,
    grey: ParagraphStyle,
    label: ParagraphStyle,
    width: float,
) -> Flowable:
    """Bas de page : merci, blocs (moyens de paiement…), pied de reçu ; signatures à droite."""
    thanks: list[Flowable] = [
        pdf.para(pdf.text(document.closing_title), pdf.style("thanks", size=12, bold=True)),
    ]
    for title, lines in document.closing_sections:
        thanks += [Spacer(1, 2.5 * mm), pdf.para(pdf.text(title), label)]
        thanks += [pdf.para(pdf.text(line), base) for line in lines]
    if document.shop.receipt_footer:
        thanks += [
            Spacer(1, 2.5 * mm),
            pdf.para(pdf.text(document.shop.receipt_footer), grey),
        ]
    thanks += [
        Spacer(1, 2 * mm),
        pdf.para(pdf.text(document.edited_with), pdf.style("small", size=7.5, color=pdf.GREY)),
    ]
    if document.visas:
        # Bordereau : les cadres de visa côte à côte, le texte au-dessus (ADR 0139).
        count = len(document.visas)
        gap = 6 * mm
        box_width = (width - gap * (count - 1)) / count
        boxes = Table(
            [[_visa_box(visa, box_width, base=base) for visa in document.visas]],
            colWidths=[box_width + gap] * (count - 1) + [box_width],
            style=TableStyle([*_FLAT, ("VALIGN", (0, 0), (-1, -1), "TOP")]),
        )
        return KeepTogether([*thanks, Spacer(1, 5 * mm), boxes])
    count = len(document.signatures)
    if count >= 2:
        # Deux cadres côte à côte, sous le texte : « Livré par » et « Reçu par ».
        box_width = (width - 6 * mm) / count
        boxes = Table(
            [[_signature_box(signature, box_width) for signature in document.signatures]],
            colWidths=[box_width + 6 * mm / max(count - 1, 1)] * (count - 1) + [box_width],
            style=TableStyle(_FLAT),
        )
        return KeepTogether([*thanks, Spacer(1, 5 * mm), boxes])
    signature = _signature_box(document.signatures[0], 58 * mm) if count else ""
    return KeepTogether(
        [
            Table(
                [[thanks, signature]],
                colWidths=[width - 64 * mm, 64 * mm],
                style=TableStyle(
                    [
                        *_FLAT,
                        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                    ]
                ),
            )
        ]
    )
