"""Unités de vente d'un article et la règle de leurs décimales (ADR 0150).

Une seule règle, partagée par le serveur et l'écran (`frontend/lib/units.ts`, comparé
par un test) :

* kg, litre, mètre, m², m³ se mesurent : trois décimales au plus, comme toute quantité
  `numeric(14, 3)` ;
* pièce, carton, paquet, sac, bouteille, seau se comptent : entiers seulement.

Le serveur refuse une quantité décimale pour une unité entière, à chaque saisie (vente,
devis, livraison, correction, retour, transfert, bon de livraison). Une quantité déjà en
base n'est jamais réécrite : le seul écart permis est celui qui **solde** un ancien reste
décimal (une correction qui ramène le stock à un entier, le retour ou la livraison de tout
ce qui reste d'une ancienne ligne, un transfert qui vide le reste d'un lieu).
"""

from __future__ import annotations

from decimal import Decimal

from app.core.errors import ValidationFailedError

#: Unités au singulier et au pluriel, dans l'ordre de la liste « Vendu par ». Les codes
#: sont ceux du `CHECK` `products_unit_check` (révisions 0015 et 0060).
UNIT_WORDS: dict[str, tuple[str, str]] = {
    "piece": ("pièce", "pièces"),
    "kg": ("kg", "kg"),
    "litre": ("litre", "litres"),
    "carton": ("carton", "cartons"),
    "metre": ("mètre", "mètres"),
    "m2": ("m²", "m²"),
    "m3": ("m³", "m³"),
    "paquet": ("paquet", "paquets"),
    "sac": ("sac", "sacs"),
    "bouteille": ("bouteille", "bouteilles"),
    "seau": ("seau", "seaux"),
}

#: Ce qui se mesure : décimales permises.
DECIMAL_UNITS: frozenset[str] = frozenset({"kg", "litre", "metre", "m2", "m3"})
#: Ce qui se compte : entiers seulement.
WHOLE_UNITS: frozenset[str] = frozenset(UNIT_WORDS) - DECIMAL_UNITS


def unit_word(unit: str) -> str:
    """« seau », « m² » : le nom d'une unité dans un tableau (Excel, PDF). Inconnue : le code."""
    return UNIT_WORDS.get(unit, (unit, unit))[0]


def is_whole(value: Decimal) -> bool:
    """Vrai pour 3, 3.000 ou -2 ; faux pour 2.5."""
    return value == value.to_integral_value()


def accepts(unit: str, value: Decimal) -> bool:
    """La quantité convient-elle à l'unité ? Une unité inconnue n'impose rien."""
    return unit not in WHOLE_UNITS or is_whole(value)


class WholeQuantityRequiredError(ValidationFailedError):
    """Quantité décimale pour une unité qui se compte (« 2,5 seaux »).

    422 : la demande elle-même est fausse, quel que soit l'état du stock (ADR 0031).
    """

    code = "whole_quantity_required"
    default_message = "Cet article se compte à l'unité : la quantité doit être un nombre entier."


def whole_message(unit: str) -> str:
    """« Cet article se vend par seau : la quantité doit être un nombre entier. »"""
    singular, _ = UNIT_WORDS.get(unit, ("", ""))
    if not singular:
        return WholeQuantityRequiredError.default_message
    return f"Cet article se compte par {singular} : la quantité doit être un nombre entier."


def assert_fits(
    unit: str,
    value: Decimal,
    *,
    product_id: object | None = None,
    settles: bool = False,
) -> None:
    """Refuse une quantité décimale pour une unité entière.

    `settles` : la quantité solde un ancien reste décimal déjà en base (voir le module) ;
    elle passe alors, puisque la refuser laisserait ce reste à jamais.
    """
    if settles or accepts(unit, value):
        return
    details: dict[str, object] = {"unit": unit, "qty": str(value)}
    if product_id is not None:
        details["product_id"] = str(product_id)
    raise WholeQuantityRequiredError(whole_message(unit), details=details)
