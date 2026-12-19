"""Simulación de oro contra plata. Solo utiliza pronósticos ya generados fuera de muestra."""
import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd


def _decimal(value: float | Decimal) -> Decimal:
    """Conserva el importe decimal al calcular cuántas unidades caben justo en el presupuesto."""
    return value if isinstance(value, Decimal) else Decimal(str(value))


@dataclass(frozen=True)
class Costs:
    """Escenario del mercado de oro. Tasas en fracciones y tarifa fija por orden en plata."""

    buy_rate: float
    sell_rate: float
    fee: float
    spread: float

    def __post_init__(self) -> None:
        if not (0 <= self.buy_rate < 1 and 0 <= self.sell_rate < 1):
            raise ValueError("Las tasas de oro deben estar entre 0 y 1, sin llegar a 1.")
        if not 0 <= self.spread < 2 or not math.isfinite(self.fee) or self.fee < 0:
            raise ValueError("Revisa el diferencial completo y la tarifa fija del oro.")

    @property
    def fixed(self) -> Decimal:
        return _decimal(self.fee)

    def ask(self, price: float | Decimal) -> Decimal:
        """Coste unitario de compra antes de la tarifa fija."""
        return _decimal(price) * (1 + _decimal(self.spread) / 2) * (1 + _decimal(self.buy_rate))

    def bid(self, price: float | Decimal) -> Decimal:
        """Ingreso unitario de venta antes de la tarifa fija."""
        return _decimal(price) * (1 - _decimal(self.spread) / 2) * (1 - _decimal(self.sell_rate))

    def quantity(self, price: float, budget: float | Decimal) -> int:
        """Oro entero financiable, reservando una tarifa para la compra."""
        return max(0, int((_decimal(budget) - self.fixed) // self.ask(price)))


def _validate(capital: float | Decimal, edge: float, confidence: float) -> None:
    if not math.isfinite(capital) or capital < 0:
        raise ValueError("Se necesita un presupuesto finito y no negativo.")
    if not math.isfinite(edge) or edge < 0 or not 0 <= confidence <= 1:
        raise ValueError("El margen mínimo debe ser no negativo y la confianza debe estar entre 0 y 1.")


def signal(price: float, capital: float | Decimal, mean: float, up: float, down: float,
           costs: Costs, edge: float, confidence: float) -> dict[str, Any]:
    """Evalúa la dirección de la media. El llamador aplica los filtros de evidencia y calidad.

    Para vender se estima el ahorro de vender ahora y recomprar el mismo oro
    al horizonte. Esta comparación requiere disponer ya de ese oro.
    """
    _validate(capital, edge, confidence)
    if not math.isfinite(price) or price <= 0 or not math.isfinite(mean) or mean < -1:
        raise ValueError("Precio o retorno simple esperado no válido.")
    if not 0 <= up <= 1 or not 0 <= down <= 1:
        raise ValueError("Las probabilidades deben estar entre 0 y 1.")
    amount = costs.quantity(price, capital)
    probability = float(up if mean > 0 else down if mean < 0 else 0)
    action, net = "ESPERAR", 0.0
    if not amount:
        reason = "El presupuesto no alcanza para una unidad de oro con sus costes."
    elif mean == 0:
        reason = "La media estimada no indica una dirección."
    else:
        future = _decimal(price) * (1 + _decimal(mean))
        buy, sell = (price, future) if mean > 0 else (future, price)
        # La plata sobrante permanece inmóvil y forma parte del presupuesto inicial.
        net = float((amount * (costs.bid(sell) - costs.ask(buy)) - 2 * costs.fixed) / _decimal(capital))
        if net <= edge:
            reason = "La ventaja esperada tras el diferencial, las tasas y dos órdenes no supera el mínimo."
        elif probability < confidence:
            reason = "La probabilidad de la dirección estimada no alcanza la confianza mínima."
        elif mean > 0:
            action = "COMPRAR"
            reason = "La ganancia neta esperada y la probabilidad de subida cumplen los umbrales."
        else:
            action = "VENDER"
            reason = "El ahorro neto y la probabilidad de caída cumplen los umbrales. Solo si ya tienes oro."
    return {"action": action, "net": net, "confidence": probability, "reason": reason}


@dataclass
class _Account:
    silver: Decimal
    gold: int = 0
    trades: int = 0

    def equity(self, price: float, costs: Costs) -> Decimal:
        """Valor liquidable. Valorar con la tarifa de salida no la carga cada día."""
        if not self.gold:
            return self.silver
        return max(Decimal(0), self.silver + self.gold * costs.bid(price) - costs.fixed)

    def transact(self, action: str, price: float, limit: Decimal, costs: Costs) -> None:
        """Cambia entre plata y oro sin ventas en corto, crédito ni compras adicionales."""
        if action == "COMPRAR" and not self.gold:
            self.gold = costs.quantity(price, min(limit, self.silver))
            if self.gold:
                self.silver -= self.gold * costs.ask(price) + costs.fixed
                self.trades += 1
        elif action == "VENDER" and self.gold:
            self.silver = self.equity(price, costs)
            self.gold = 0
            self.trades += 1


def _intervals(levels: list[tuple[float, float]], samples: int, seed: int) -> dict[str, list]:
    """IC percentiles del 95 % con bloques circulares de períodos completos.

    Se usan los mismos índices para ambas trayectorias y se restan resultados
    dentro de cada réplica. La plata inmóvil tiene rentabilidad cero.
    """
    n = len(levels) - 1
    missing = [None, None]
    if n < 2 or levels[0][0] == 0:
        return {"strategy": missing, "hold": missing, "excess": missing}
    values = np.asarray(levels, dtype=float)
    ratios = np.divide(values[1:], values[:-1], out=np.ones_like(values[1:]), where=values[:-1] > 0)
    block = min(math.ceil(n ** (1 / 3)), n // 2)
    rng = np.random.default_rng(seed)
    results = np.empty((samples, 2))
    # Acotar la memoria temporal también cuando el horizonte es de un día.
    for offset in range(0, samples, 256):
        size = min(256, samples - offset)
        starts = rng.integers(n, size=(size, math.ceil(n / block)))
        indices = ((starts[:, :, None] + np.arange(block)) % n).reshape(size, -1)[:, :n]
        results[offset:offset + size] = ratios[indices].prod(axis=1) - 1

    def ci(series: np.ndarray) -> list[float]:
        return np.quantile(series, [0.025, 0.975]).tolist()

    return {"strategy": ci(results[:, 0]), "hold": ci(results[:, 1]),
            "excess": ci(results[:, 0] - results[:, 1])}


def _report(curve: list[dict], levels: list[tuple[float, float]], strategy: _Account,
            hold: _Account, samples: int, seed: int) -> dict[str, Any]:
    capital = levels[0][0]
    intervals = _intervals(levels, samples, seed)

    def metrics(key: str, account: _Account) -> dict:
        # La caída máxima es una magnitud positiva sobre el máximo anterior.
        wealth = np.asarray([point[key] for point in curve])
        if wealth.size and capital:
            peak = np.maximum.accumulate(wealth)
            drawdown = float(np.max((peak - wealth) / peak))
        else:
            drawdown = 0.0
        return {
            "return": float(account.silver) / capital - 1 if capital else 0.0,
            "drawdown": drawdown, "trades": account.trades, "ci": intervals[key],
        }

    return {
        "strategy": metrics("strategy", strategy), "hold": metrics("hold", hold),
        "cash": {"return": 0.0, "drawdown": 0.0, "trades": 0, "ci": [0.0, 0.0]},
        "excess_hold_ci": intervals["excess"], "excess_cash_ci": intervals["strategy"],
        "periods": len(levels) - 1, "curve": curve,
    }


def _dates(index: pd.Index) -> pd.DatetimeIndex:
    if not isinstance(index, pd.DatetimeIndex) or not index.is_unique or not index.is_monotonic_increasing:
        raise ValueError("Se requieren fechas ordenadas y sin duplicados.")
    return index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")


def simulate(prices: pd.Series, forecast: pd.DataFrame, horizon: int, capital: float,
             costs: Costs, edge: float, confidence: float, *, samples: int = 1000,
             seed: int = 42) -> dict[str, Any]:
    """Decide al cierre, ejecuta al día siguiente y revisa cada H días.

    La primera posición se abre como pronto en t+1. Se incluye un período
    solo si hay precio de cierre en t+1+H. Faltar una señal intermedia equivale
    a esperar. Las observaciones posteriores al último ciclo se dejan fuera.
    """
    _validate(capital, edge, confidence)
    if horizon < 1 or samples < 2:
        raise ValueError("Se exige un horizonte positivo y al menos dos réplicas.")
    capital = float(capital)
    limit = _decimal(capital)
    strategy, hold = _Account(limit), _Account(limit)
    levels = [(capital, capital)]
    curve: list[dict] = []
    if forecast.empty:
        return _report(curve, levels, strategy, hold, samples, seed)
    dates, dates_test = _dates(prices.index), _dates(forecast.index)
    if not ((dates[1:] - dates[:-1]) == pd.Timedelta(days=1)).all():
        raise ValueError("El tramo de precios debe ser diario y sin huecos.")
    positions = dates.get_indexer(dates_test)
    if (positions < 0).any() or not {"mean", "up", "down"} <= set(forecast.columns):
        raise ValueError("Faltan precios o columnas de pronóstico para la simulación.")
    predictions = dict(zip(positions, forecast[["mean", "up", "down"]].itertuples(index=False, name=None)))
    first = int(positions[0])
    last_decision = min(int(positions[-1]), len(dates) - horizon - 2)
    if last_decision < first:
        return _report(curve, levels, strategy, hold, samples, seed)
    values = prices.to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError("Los precios deben ser positivos y finitos.")

    def mark(day: int) -> None:
        price = float(values[day])
        curve.append({"date": dates[day].isoformat(), "strategy": float(strategy.equity(price, costs)),
                      "hold": float(hold.equity(price, costs)), "cash": capital})

    mark(first)
    for decision in range(first, last_decision + 1, horizon):
        action = "ESPERAR"
        if decision in predictions:
            price = float(values[decision])
            # Al vender se contrasta el oro ya adquirido, incluso si se ha apreciado.
            budget = (strategy.gold * costs.ask(price) + costs.fixed
                      if strategy.gold else min(limit, strategy.silver))
            action = signal(price, budget, *predictions[decision], costs, edge, confidence)["action"]

        entry = decision + 1
        exit_day = entry + horizon
        if decision == first:
            hold.transact("COMPRAR", float(values[entry]), limit, costs)
        strategy.transact(action, float(values[entry]), limit, costs)
        for day in range(entry, exit_day):
            mark(day)
        # El coste de abrir el siguiente ciclo corresponde a ese ciclo.
        end_price = float(values[exit_day])
        levels.append((float(strategy.equity(end_price, costs)), float(hold.equity(end_price, costs))))
    strategy.transact("VENDER", end_price, limit, costs)
    hold.transact("VENDER", end_price, limit, costs)
    mark(exit_day)
    return _report(curve, levels, strategy, hold, samples, seed)
