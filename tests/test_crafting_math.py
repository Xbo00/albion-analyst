"""Cuentas de referencia independientes del acceso a la API."""
import pytest

from albion_analyst.game.crafting_math import (
    efficiency, focus_cost, production_bonus, return_rate, sale, station_fee,
)


def test_taxes():
    assert sale(1000, 100, True, True).net == 93_500
    assert sale(1000, 100, False, True).net == 89_500
    assert sale(1000, 100, True, False).net == 96_000
    assert sale(1000, 100, False, False).net == 92_000
    small = sale(41, 1, False, True)
    assert (small.tax, small.listing, small.net) == (4, 2, 35)
    with pytest.raises(ValueError):
        sale(0, -1, True, True)


def test_production():
    assert production_bonus("Thetford", "leather_armor", "craft", False) == pytest.approx(0.33)
    assert production_bonus("Martlock", "leather", "refine", True) == pytest.approx(1.17)
    assert production_bonus("Lymhurst", "leather", "refine", False) == 0.18
    assert production_bonus("Bridgewatch", "stoneblock", "refine.2", False) == pytest.approx(0.58)
    assert return_rate(0.58) == pytest.approx(0.36708860759)
    assert return_rate(1.17) == pytest.approx(0.53917050691)
    assert return_rate(production_bonus("Martlock", "axe", "upgrade", True)) == 0


def test_focus_and_station():
    assert efficiency(4, "leather", "refine", 100, 25, 300) == 7300
    assert efficiency(4, "leather_armor", "craft", 100, 25, 0) == 10000
    assert efficiency(3, "bag", "craft", 100, 100, 1000) == 0
    assert focus_cost(858, 10_000) == 429
    assert focus_cost(859, 10_000) == 430
    assert station_fee(4, 384, 500, 1) == 216
    # Redondear el total evita multiplicar el error de una pieza.
    assert station_fee(4, 384, 100, 100) == 4320
    assert station_fee(2, 384, 500, 1) == 0
