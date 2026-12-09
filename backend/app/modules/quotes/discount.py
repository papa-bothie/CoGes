"""Remise globale d'un devis et sa répartition sur les lignes (ADR 0136, retouches).

Fonctions pures, sans base ni session.

La remise globale porte sur le **hors-taxe des lignes après leurs remises**. Elle n'existe
que sur le devis : la vente n'a que des remises de ligne. Pour que « Transformer en vente »
donne exactement le total du devis, le devis calcule lui-même ses totaux **après**
répartition, avec les arrondis des colonnes générées de `sale_items` :

- part de chaque ligne au prorata de son hors-taxe (exact, arrondi au centime inférieur :
  une ligne à quantité décimale ne reçoit jamais plus que son montant), **arrondie au franc
  inférieur** ;
- le reste (les francs perdus à l'arrondi) va sur la **dernière** ligne, puis, si elle n'a
  plus la place, sur la précédente, et ainsi de suite : une ligne ne passe jamais sous zéro ;
- TVA recalculée par ligne sur le nouveau hors-taxe exact
  (`round((qty × prix - remise) × taux, 2)`, comme `sale_items`).

Un taux donne un montant arrondi au franc (demi au-dessus), jamais plus que le hors-taxe.
Un montant plus grand que le hors-taxe est refusé (`GlobalDiscountTooLargeError`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from app.core import vat

_CENT = Decimal("0.01")
_FRANC = Decimal("1")
_ZERO = Decimal("0")


class GlobalDiscountTooLargeError(ValueError):
    """La remise globale dépasse le hors-taxe des lignes."""

    def __init__(self, discount: Decimal, base: Decimal) -> None:
        super().__init__(f"remise globale {discount} > hors-taxe {base}")
        self.discount = discount
        self.base = base


@dataclass(frozen=True, slots=True)
class PricedLine:
    """Ce dont la répartition a besoin d'une ligne : ses montants, rien d'autre."""

    qty: Decimal
    unit_price: Decimal
    discount: Decimal
    tax_rate: Decimal
    #: TVA arrondie au franc : devis « Avec TVA » d'un client entreprise (ADR 0147).
    whole_franc: bool = False


@dataclass(frozen=True, slots=True)
class QuoteTotals:
    subtotal: Decimal
    #: Remises de ligne seulement.
    discount_total: Decimal
    #: Remise globale, en montant (0 sans remise globale).
    global_discount: Decimal
    tax_total: Decimal
    total: Decimal
    line_count: int
    #: Part de la remise globale de chaque ligne, dans l'ordre des lignes.
    shares: tuple[Decimal, ...]
    #: Hors-taxe et TVA de chaque ligne après répartition, dans l'ordre (ADR 0147).
    nets: tuple[Decimal, ...] = ()
    taxes: tuple[Decimal, ...] = ()


def _cents(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def _raw(line: PricedLine, extra: Decimal = _ZERO) -> Decimal:
    """Hors-taxe exact d'une ligne, avant tout arrondi (quantités à décimales comprises)."""
    return line.qty * line.unit_price - line.discount - extra


def net_of(line: PricedLine, extra: Decimal = _ZERO) -> Decimal:
    """Hors-taxe d'une ligne, comme `round(qty * unit_price - discount, 2)` en base."""
    return _cents(_raw(line, extra))


def room_of(line: PricedLine) -> Decimal:
    """Ce que la remise globale peut prendre sur une ligne : son hors-taxe exact, arrondi
    au centime **inférieur**. Jamais plus : `discount <= qty * unit_price` tient en base."""
    return _raw(line).quantize(_CENT, rounding=ROUND_FLOOR)


def global_amount(base: Decimal, *, amount: Decimal | None, rate: Decimal | None) -> Decimal:
    """Le montant de la remise globale. Refuse un montant au-delà du hors-taxe."""
    if amount is not None:
        if amount > base:
            raise GlobalDiscountTooLargeError(amount, base)
        return amount
    if rate is not None and base > 0:
        return min((base * rate).quantize(_FRANC, rounding=ROUND_HALF_UP), base)
    return _ZERO


def allocate(nets: Sequence[Decimal], discount: Decimal) -> tuple[Decimal, ...]:
    """Répartit `discount` au prorata de `nets`, au franc, reste sur la dernière ligne.

    `discount` ≤ somme de `nets` (vérifié par `global_amount`) : la place ne manque jamais.
    """
    base = sum(nets, _ZERO)
    if discount <= 0 or base <= 0:
        return tuple(_ZERO for _ in nets)
    shares = [(discount * net / base).quantize(_FRANC, rounding=ROUND_FLOOR) for net in nets]
    rest = discount - sum(shares, _ZERO)
    for index in range(len(nets) - 1, -1, -1):
        if rest <= 0:
            break
        room = nets[index] - shares[index]
        taken = min(room, rest)
        shares[index] += taken
        rest -= taken
    return tuple(shares)


def compute(
    lines: Sequence[PricedLine], *, amount: Decimal | None, rate: Decimal | None
) -> QuoteTotals:
    """Totaux du devis après répartition de la remise globale."""
    rooms = [room_of(line) for line in lines]
    base = sum(rooms, _ZERO)
    global_discount = global_amount(base, amount=amount, rate=rate)
    shares = allocate(rooms, global_discount)
    tax_total = _ZERO
    total = _ZERO
    nets: list[Decimal] = []
    taxes: list[Decimal] = []
    for line, share in zip(lines, shares, strict=True):
        # Les colonnes générées : le hors-taxe arrondi, la TVA sur le hors-taxe **exact**.
        net = net_of(line, share)
        tax = vat.tax_of(_raw(line, share), line.tax_rate, franc=line.whole_franc)
        tax_total += tax
        total += net + tax
        nets.append(net)
        taxes.append(tax)
    return QuoteTotals(
        subtotal=sum((_cents(line.qty * line.unit_price) for line in lines), _ZERO),
        discount_total=sum((line.discount for line in lines), _ZERO),
        global_discount=global_discount,
        tax_total=tax_total,
        total=total,
        line_count=len(lines),
        shares=shares,
        nets=tuple(nets),
        taxes=tuple(taxes),
    )
