"""La règle du taux de TVA d'une ligne de vente ou de devis (ADR 0022, 0147).

Fonctions pures, partagées par Sales et Quotes : le mode de la boutique, la case « Avec TVA »
de la vente et la fiche de l'article décident du taux, et de l'arrondi.

- `none` — « Pas de TVA » : 0 partout ;
- `all` — « TVA ajoutée aux prix, pour tous les clients » : le taux de l'article, tel quel,
  arrondi au centime (le comportement d'avant l'ADR 0147, inchangé) ;
- `business` — « TVA ajoutée seulement pour les clients entreprises » : 0 sans la case
  « Avec TVA » ; avec elle, l'article exonéré reste à 0, un taux renseigné (> 0) s'applique,
  un article à 0 % non exonéré prend le taux par défaut de la boutique. TVA arrondie **au
  franc** sur chaque ligne (choix du propriétaire), calculée sur le hors-taxe après remise.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Final, Literal, get_args

type TaxMode = Literal["none", "all", "business"]

TAX_MODES: Final[tuple[str, ...]] = get_args(TaxMode.__value__)
ZERO: Final = Decimal("0")


def mode_of(settings: dict[str, object]) -> TaxMode:
    """Le mode d'une boutique ; sans `tax_mode`, d'après `tax_enabled` (absent = activé)."""
    mode = settings.get("tax_mode")
    if mode == "none":
        return "none"
    if mode == "all":
        return "all"
    if mode == "business":
        return "business"
    return "all" if bool(settings.get("tax_enabled", True)) else "none"


def applies(mode: TaxMode, with_vat: bool | None) -> bool:
    """La vente porte-t-elle une TVA ? (« pour tous », ou case cochée en mode entreprises)."""
    return mode == "all" or (mode == "business" and bool(with_vat))


def whole_franc(mode: TaxMode, with_vat: bool | None) -> bool:
    """Arrondi au franc : seulement les lignes « Avec TVA » du mode entreprises."""
    return mode == "business" and bool(with_vat)


def line_rate(
    mode: TaxMode,
    *,
    with_vat: bool | None,
    product_rate: Decimal,
    tax_exempt: bool,
    default_rate: Decimal,
) -> Decimal:
    """Le taux à poser sur la ligne."""
    if not applies(mode, with_vat):
        return ZERO
    if mode == "all":
        return product_rate
    if tax_exempt:
        return ZERO
    return product_rate if product_rate > 0 else default_rate


def tax_of(net: Decimal, rate: Decimal, *, franc: bool) -> Decimal:
    """TVA d'un hors-taxe, comme les colonnes calculées : `round(net × taux, 0 ou 2)`.

    PostgreSQL arrondit `numeric` à la moitié loin de zéro : `ROUND_HALF_UP` sur des
    montants positifs.
    """
    step = Decimal("1") if franc else Decimal("0.01")
    return (net * rate).quantize(step, rounding=ROUND_HALF_UP).quantize(Decimal("0.01"))


def rate_label(rate: Decimal) -> str:
    """« TVA (18 %) », « TVA (5,5 %) » : une ligne du récapitulatif (factures, devis)."""
    percent = (rate * 100).normalize()
    return f"TVA ({format(percent, 'f').replace('.', ',')}\u00a0%)"
