"""Remise globale d'un devis : répartition au franc, sans ligne sous zéro (ADR 0136)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import pytest

from app.modules.quotes.discount import (
    GlobalDiscountTooLargeError,
    PricedLine,
    allocate,
    compute,
)

D = Decimal


def _line(qty: str, price: str, discount: str = "0", rate: str = "0") -> PricedLine:
    return PricedLine(qty=D(qty), unit_price=D(price), discount=D(discount), tax_rate=D(rate))


def _sale_total(lines: list[PricedLine], shares: tuple[Decimal, ...]) -> Decimal:
    """Le total d'une vente, calculé comme les colonnes générées de `sale_items`."""
    cent = D("0.01")
    total = D("0")
    for line, share in zip(lines, shares, strict=True):
        raw = line.qty * line.unit_price - line.discount - share
        total += raw.quantize(cent, ROUND_HALF_UP) + (raw * line.tax_rate).quantize(
            cent, ROUND_HALF_UP
        )
    return total


def test_no_global_discount_keeps_todays_totals() -> None:
    lines = [_line("2", "1400", "100"), _line("5", "1500")]
    totals = compute(lines, amount=None, rate=None)
    assert totals.subtotal == D("10300")
    assert totals.discount_total == D("100")
    assert totals.global_discount == D("0")
    assert totals.total == D("10200")
    assert totals.shares == (D("0"), D("0"))


def test_an_amount_is_spread_prorata_after_line_discounts() -> None:
    # Hors-taxe : 2 700 et 7 500 ; 1 020 de remise ⇒ 270 et 750.
    lines = [_line("2", "1400", "100"), _line("5", "1500")]
    totals = compute(lines, amount=D("1020"), rate=None)
    assert totals.shares == (D("270"), D("750"))
    assert totals.global_discount == D("1020")
    assert totals.total == D("9180")


def test_francs_lost_to_rounding_go_on_the_last_line() -> None:
    # Trois lignes égales, 100 F : 33 + 33 + 34.
    lines = [_line("1", "1000"), _line("1", "1000"), _line("1", "1000")]
    totals = compute(lines, amount=D("100"), rate=None)
    assert totals.shares == (D("33"), D("33"), D("34"))
    assert sum(totals.shares) == D("100")
    assert totals.total == D("2900")


def test_a_single_line_takes_the_whole_discount() -> None:
    totals = compute([_line("3", "2500", "500", "0.18")], amount=D("1000"), rate=None)
    assert totals.shares == (D("1000"),)
    # 7 000 - 1 000 = 6 000 HT, TVA 1 080.
    assert totals.tax_total == D("1080")
    assert totals.total == D("7080")


def test_a_percentage_is_rounded_to_the_franc() -> None:
    # 10 % de 3 335 = 333,5 ⇒ 334.
    totals = compute([_line("1", "3335")], amount=None, rate=D("0.1"))
    assert totals.global_discount == D("334")
    assert totals.total == D("3001")


def test_a_full_percentage_never_exceeds_the_lines() -> None:
    totals = compute([_line("1", "10.50")], amount=None, rate=D("1"))
    assert totals.global_discount == D("10.50")
    assert totals.total == D("0")


def test_vat_is_recomputed_per_line_and_matches_the_sale() -> None:
    lines = [
        _line("3", "1333", rate="0.18"),
        _line("1.5", "999", "17", "0.10"),
        _line("7", "251", rate="0"),
    ]
    totals = compute(lines, amount=None, rate=D("0.0725"))
    assert totals.total == _sale_total(lines, totals.shares)
    assert totals.subtotal - totals.discount_total - totals.global_discount + totals.tax_total == (
        totals.total
    )


def test_a_discount_larger_than_the_lines_is_refused() -> None:
    with pytest.raises(GlobalDiscountTooLargeError):
        compute([_line("1", "1000", "200")], amount=D("801"), rate=None)
    # Égal au hors-taxe : permis, le devis vaut 0.
    assert compute([_line("1", "1000", "200")], amount=D("800"), rate=None).total == D("0")


def test_a_line_never_goes_below_zero() -> None:
    # La dernière ligne (offerte) n'a aucune place : le reste remonte sur la précédente.
    nets = [D("1000"), D("1000"), D("0")]
    shares = allocate(nets, D("1999"))
    assert shares == (D("999"), D("1000"), D("0"))
    assert all(share <= net for share, net in zip(shares, nets, strict=True))


@pytest.mark.parametrize("discount", ["1", "7", "333", "1000", "4999", "5000"])
def test_every_split_sums_exactly_and_stays_within_each_line(discount: str) -> None:
    nets = [D("1234.50"), D("17"), D("0"), D("3748.50")]
    shares = allocate(nets, D(discount))
    assert sum(shares) == D(discount)
    assert all(D("0") <= share <= net for share, net in zip(shares, nets, strict=True))


def test_vat_is_taken_on_the_exact_net_like_the_database() -> None:
    # 1,235 × 10,01 = 12,36235 : TVA 18 % = 2,2252… ⇒ 2,23 (sur 12,36 arrondi : 2,22).
    totals = compute([_line("1.235", "10.01", rate="0.18")], amount=None, rate=None)
    assert totals.tax_total == D("2.23")
    assert totals.total == D("14.59")


def test_a_fractional_line_never_gets_more_than_its_exact_amount() -> None:
    # 0,5 × 24,73 = 12,365 : la ligne prend 12,36 au plus, jamais 12,37 (> qty × prix en base).
    line = _line("0.5", "24.73")
    totals = compute([line], amount=D("12.36"), rate=None)
    assert totals.shares == (D("12.36"),)
    assert totals.shares[0] <= line.qty * line.unit_price
    # Un taux de 100 % s'arrondit au franc, sous le montant de la ligne.
    assert compute([line], amount=None, rate=D("1")).shares == (D("12"),)
    with pytest.raises(GlobalDiscountTooLargeError):
        compute([line], amount=D("12.37"), rate=None)
