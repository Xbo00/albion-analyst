"""Casos de oro calculados a mano, sin red ni datos del jugador."""
import json

import pandas as pd
import pytest

from albion_analyst.analytics.backtest import Costs, signal, simulate

FREE = Costs(0, 0, 0, 0)
COSTS = Costs(buy_rate=0.10, sell_rate=0.05, fee=2, spread=0.04)
BUY = (0.30, 0.80, 0.20)
SELL = (-0.25, 0.25, 0.75)
WAIT = (0.0, 0.50, 0.50)


def _series(values: list[float]) -> pd.Series:
    return pd.Series(values, index=pd.date_range("2026-01-01", periods=len(values), tz="UTC"))


def _signals(prices: pd.Series, entries: dict[int, tuple]) -> pd.DataFrame:
    return pd.DataFrame(list(entries.values()), index=prices.index[list(entries)], columns=["mean", "up", "down"])


def test_direction_costs_and_unused_silver():
    buy = signal(100, 230, *BUY, COSTS, 0.03, 0.7)
    sell = signal(100, 230, *SELL, COSTS, 0.03, 0.7)
    # Comprar dos unidades a 112,20 y vender a 121,03. Se pagan dos tarifas de 2.
    assert buy["action"] == "COMPRAR" and buy["confidence"] == 0.80
    assert buy["net"] == pytest.approx((2 * (121.03 - 112.20) - 4) / 230)
    # Si ya tengo oro, vender a 93,10 y recomprar a 84,15.
    assert sell["action"] == "VENDER" and sell["confidence"] == 0.75
    assert sell["net"] == pytest.approx((2 * (93.10 - 84.15) - 4) / 230)
    assert "ya tienes oro" in sell["reason"]


def test_decimal_budget_boundary_and_strict_edge():
    costs = Costs(0.10, 0, 0, 0)
    assert costs.quantity(100, 110) == 1
    assert costs.quantity(100, 109.99) == 0
    assert signal(100, 110, *BUY, costs, 0.05, 0.8)["action"] == "COMPRAR"
    assert signal(100, 110, *BUY, costs, 0.05, 0.81)["action"] == "ESPERAR"
    assert signal(100, 100, *BUY, FREE, 0.30, 0.8)["action"] == "ESPERAR"
    assert signal(100, 99, *BUY, FREE, 0, 0)["action"] == "ESPERAR"
    assert signal(100, 0, *SELL, COSTS, 0, 0)["action"] == "ESPERAR"
    assert signal(100, 100, *WAIT, FREE, 0, 0)["action"] == "ESPERAR"
    expensive = signal(100, 230, 0.10, 0.99, 0.01, COSTS, 0, 0.7)
    assert expensive["net"] < 0 and expensive["action"] == "ESPERAR"


def test_execution_lag_horizon_liquidation_and_paired_intervals():
    p = _series([80, 100, 75, 130, 140, 110, 90])
    # La señal del día 1 queda entre revisiones. A la del día 4 le falta el cierre del día 7.
    f = _signals(p, {0: BUY, 1: SELL, 2: SELL, 4: BUY})
    result = simulate(p, f, 2, 230, COSTS, 0.03, 0.70, samples=1024)
    json.dumps(result, allow_nan=False)
    assert result["periods"] == 2
    assert [r["date"] for r in result["curve"]] == [t.isoformat() for t in p.index[:6]]
    # Compra al día siguiente a 100 y venta diferida a 130. Se conservan 3,60 en plata.
    assert [r["strategy"] for r in result["curve"]] == pytest.approx(
        [230, 187.8, 141.25, 243.66, 243.66, 243.66]
    )
    assert [r["hold"] for r in result["curve"]] == pytest.approx(
        [230, 187.8, 141.25, 243.66, 262.28, 206.42]
    )
    assert all(r["cash"] == 230 for r in result["curve"])
    assert result["strategy"]["trades"] == result["hold"]["trades"] == 2
    assert result["strategy"]["drawdown"] == pytest.approx(1 - 141.25 / 230)
    assert result["strategy"]["return"] == pytest.approx(243.66 / 230 - 1)
    assert result["hold"]["return"] == pytest.approx(206.42 / 230 - 1)
    assert result["cash"] == {"return": 0.0, "drawdown": 0.0, "trades": 0, "ci": [0.0, 0.0]}
    # En dos períodos hay cuatro pares posibles. El beneficio del primero es común.
    hi = (243.66 / 230) ** 2 - 1
    lo = (206.42 / 243.66) ** 2 - 1
    assert result["strategy"]["ci"] == pytest.approx([0, hi])
    assert result["hold"]["ci"] == pytest.approx([lo, hi])
    assert result["excess_hold_ci"] == pytest.approx([0, -lo])
    assert result["excess_cash_ci"] == result["strategy"]["ci"]


def test_no_trade_outside_test_and_single_period_has_no_inferred_interval():
    p = _series([800, 100, 100, 100, 100, 300, 10, 1000])
    f = _signals(p, {1: BUY})
    costs = Costs(0, 0, 1, 0.02)
    result = simulate(p, f, 2, 103, costs, 0, 0.6)
    assert result == simulate(p.iloc[:5], f, 2, 103, costs, 0, 0.6)
    assert [r["strategy"] for r in result["curve"]] == [103, 99, 99, 99]
    assert result["periods"] == 1 and result["strategy"]["trades"] == 2
    assert result["strategy"]["ci"] == result["excess_hold_ci"] == [None, None]
    assert result["strategy"] == result["hold"]


def test_missing_forecast_and_wait_keep_existing_position_without_extra_fees():
    p = _series([100, 100, 95, 120, 110, 135, 125, 150, 140, 160])
    f = _signals(p, {0: BUY, 2: WAIT, 5: BUY, 7: WAIT})
    result = simulate(p, f, 1, 105, Costs(0, 0, 2, 0), 0.03, 0.6, seed=10)
    assert result["periods"] == 8 and result["strategy"]["trades"] == 2
    assert result["strategy"] == result["hold"]
    assert result["curve"][-1]["strategy"] == 105 - 100 - 2 + 160 - 2
    assert result["excess_hold_ci"] == [0, 0]
    assert result["strategy"]["ci"][0] < result["strategy"]["ci"][1]
    assert result == simulate(p, f, 1, 105, Costs(0, 0, 2, 0), 0.03, 0.6, seed=10)


def test_never_short_and_do_not_spend_beyond_initial_limit():
    p = _series([100, 100, 200, 100, 200])
    fall = _signals(p, {0: SELL, 1: SELL, 2: SELL})
    result = simulate(p, fall, 1, 100, FREE, 0.01, 0.7)
    assert result["strategy"] == result["cash"] and result["hold"]["return"] == 1
    # Tras ganar 100 en la primera venta, la segunda compra sigue limitada a 100.
    p = _series([100, 100, 200, 100, 100, 200])
    trades = _signals(p, {0: BUY, 1: SELL, 2: WAIT, 3: BUY})
    result = simulate(p, trades, 1, 100, FREE, 0.01, 0.7)
    assert result["strategy"]["trades"] == 4
    assert result["curve"][-1]["strategy"] == 300


def test_execution_price_can_make_a_trade_unaffordable():
    p = _series([80, 120, 130])
    f = _signals(p, {0: BUY})
    result = simulate(p, f, 1, 100, FREE, 0, 0.6)
    assert result["strategy"]["trades"] == result["hold"]["trades"] == 0
    assert result["strategy"]["return"] == result["hold"]["return"] == 0


def test_insufficient_data_and_validation():
    p = _series([100, 120, 90])
    f = _signals(p, {0: BUY})
    for forecasts in (f, f.iloc[:0]):
        result = simulate(p, forecasts, 2, 100, FREE, 0, 0.6)
        assert not result["curve"] and not result["periods"]
        assert result["excess_cash_ci"] == [None, None]
    with pytest.raises(ValueError, match="huecos"):
        simulate(p.drop(p.index[1]), f, 1, 100, FREE, 0, 0.6)
    with pytest.raises(ValueError, match="tasas"):
        Costs(0.2, -0.5, 0, 0)
    with pytest.raises(ValueError, match="diferencial"):
        Costs(0, 0, 0, float("nan"))
    with pytest.raises(ValueError, match="probabilidades"):
        signal(100, 500, 0.2, float("nan"), 0, FREE, 0, 0.6)
