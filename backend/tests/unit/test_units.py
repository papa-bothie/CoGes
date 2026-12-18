"""Règle des unités (ADR 0150) : décimales selon l'unité, accords, écritures de l'import."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core import units
from app.core.display import qty_with_unit
from app.modules.importexport.importers import _UNITS
from app.modules.importexport.tabular import plain
from app.modules.products.schemas import ProductUnit


def test_every_unit_is_either_measured_or_counted() -> None:
    assert set(ProductUnit.__value__.__args__) == set(units.UNIT_WORDS)
    assert {"kg", "litre", "metre", "m2", "m3"} == units.DECIMAL_UNITS
    assert {"piece", "carton", "paquet", "sac", "bouteille", "seau"} == units.WHOLE_UNITS


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        ("12.5", "m2", "12,5 m²"),
        ("3.25", "m3", "3,25 m³"),
        ("1", "seau", "1 seau"),
        ("3", "seau", "3 seaux"),
    ],
)
def test_the_new_units_agree(value: str, unit: str, expected: str) -> None:
    assert qty_with_unit(Decimal(value), unit) == expected


def test_a_counted_unit_refuses_a_decimal_unless_it_settles() -> None:
    units.assert_fits("seau", Decimal("3"))
    units.assert_fits("m2", Decimal("2.5"))
    units.assert_fits("seau", Decimal("2.5"), settles=True)
    with pytest.raises(units.WholeQuantityRequiredError) as refused:
        units.assert_fits("seau", Decimal("2.5"))
    assert refused.value.message == (
        "Cet article se compte par seau : la quantité doit être un nombre entier."
    )
    assert refused.value.status_code == 422


@pytest.mark.parametrize(
    ("typed", "unit"),
    [
        ("m²", "m2"),
        ("M2", "m2"),
        ("Mètre carré", "m2"),
        ("m³", "m3"),
        ("mètres cubes", "m3"),
        ("Seau", "seau"),
        ("seaux", "seau"),
    ],
)
def test_the_import_reads_the_new_units(typed: str, unit: str) -> None:
    assert _UNITS[plain(typed)] == unit
