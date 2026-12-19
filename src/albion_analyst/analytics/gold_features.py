"""Serie de oro europea. Las variables de cada cierre usan solo horas ya observadas."""
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from albion_analyst.config import SETTINGS

RULES = SETTINGS["gold"]


@dataclass(frozen=True)
class GoldSeries:
    """Precios horarios filtrados y cortes de 24 horas anclados al último dato."""

    hourly: pd.Series
    daily: pd.DataFrame
    rejected: int
    age_hours: float
    coverage: float
    last_rejected: bool


def read_gold(conn: sqlite3.Connection, now: datetime | None = None) -> pd.Series:
    """Lee la serie observada hasta el instante indicado, sin inventar precios."""
    cut = pd.Timestamp(now or datetime.now(UTC))
    cut = cut.tz_localize("UTC") if cut.tzinfo is None else cut.tz_convert("UTC")
    rows = conn.execute(
        "SELECT timestamp,price FROM gold_history WHERE timestamp<=? ORDER BY timestamp",
        (cut.isoformat(),),
    ).fetchall()
    return pd.Series([r[1] for r in rows], index=pd.to_datetime([r[0] for r in rows], utc=True),
                     dtype=float, name="price")


def prepare(raw: pd.Series, now: datetime | None = None) -> GoldSeries:
    """Rechaza saltos extremos contra la mediana anterior y conserva las lagunas."""
    cut = pd.Timestamp(now or datetime.now(UTC))
    cut = cut.tz_localize("UTC") if cut.tzinfo is None else cut.tz_convert("UTC")
    if raw.empty:
        raise ValueError("Aún no hay oro en la base. Descarga el historial de Europa.")
    series = raw.astype(float).copy()
    series.index = pd.to_datetime(series.index, utc=True)
    series = series.loc[series.index <= cut].sort_index()
    if series.empty or not series.index.is_unique or not series.index.equals(series.index.floor("h")):
        raise ValueError("Se necesita una serie de horas UTC únicas y ya transcurridas.")
    series = series.asfreq("h")
    valid = series.where((series > 0) & np.isfinite(series))
    rule = RULES["quality"]
    prior = valid.shift(1).rolling(24, min_periods=6).median()
    factor = rule["max_hourly_factor"]
    clean = valid.where(prior.isna() | valid.between(prior / factor, prior * factor))
    rejected = int(series.notna().sum() - clean.notna().sum())
    last_rejected = bool(pd.isna(clean.iloc[-1]))
    clean = clean.loc[:clean.last_valid_index()]
    if clean.dropna().empty:
        raise ValueError("No hay precios de oro válidos en la selección.")
    stamp = clean.index[-1]
    # Se utiliza el último precio observado de cada intervalo, sin transportar
    # precios de intervalos previos. La edad máxima admitida del cierre es explícita.
    block = clean.resample("24h", origin=stamp, closed="right", label="right")
    observed = pd.Series(clean.index, index=clean.index).where(clean.notna())
    last = observed.resample("24h", origin=stamp, closed="right", label="right").last()
    age = (last.index.to_series() - last).dt.total_seconds() / 3600
    count = block.count()
    accepted = (count >= rule["min_hours_day"]) & (age <= rule["close_age_hours"])
    daily = pd.DataFrame({
        "price": block.last().where(accepted), "age": age, "coverage": count / 24,
        "range": (block.max() / block.min() - 1).where(accepted),
    })
    coverage = float(clean.tail(24 * 30).count() / (24 * 30))
    return GoldSeries(clean, daily, rejected, (cut - stamp).total_seconds() / 3600,
                      coverage, last_rejected)


def features(daily: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Genera variables adimensionales. Solo la etiqueta y mira H días adelante."""
    if type(horizon) is not int or not 1 <= horizon <= 365:
        raise ValueError("El horizonte debe estar entre 1 y 365 días.")
    price = daily["price"]
    log = np.log(price)
    returns = log.diff()
    avg = log.rolling(14)
    scale = avg.std(ddof=0).clip(lower=1e-10)
    dates = price.index
    x = pd.DataFrame(index=dates)
    for lag in (1, 3, 7, 14):
        x[f"ret{lag}"] = log.diff(lag)
    for window in (7, 21):
        x[f"vol{window}"] = returns.rolling(window).std(ddof=0)
    x["z14"] = (log - avg.mean()) / scale
    weights = np.arange(14, dtype=float) - 6.5
    x["slope"] = avg.apply(lambda a: a @ weights / (weights @ weights), raw=True)
    x["range"] = daily["range"]
    x["age"] = daily["age"] / 24
    x["coverage"] = daily["coverage"]
    x["dow_sin"] = np.sin(2 * np.pi * dates.day_of_week / 7)
    x["dow_cos"] = np.cos(2 * np.pi * dates.day_of_week / 7)
    x["sma"] = np.log(price.rolling(7).mean() / price)
    # Repetir la última semana observada hasta la fecha objetivo.
    x["season"] = log.shift((-horizon) % 7) - log
    complete = price.rolling(horizon + 1).count().shift(-horizon) == horizon + 1
    x["y"] = (log.shift(-horizon) - log).where(complete)
    return x.replace([np.inf, -np.inf], np.nan)


def regimes(x: pd.DataFrame) -> pd.Series:
    """Cada clase de volatilidad se establece respecto a la experiencia anterior."""
    median = x["vol7"].shift(1).rolling(90, min_periods=21).median()
    threshold = x["vol21"] * np.sqrt(7) * 0.5
    trend = np.select([x["ret7"] > threshold, x["ret7"] < -threshold],
                      ["alcista", "bajista"], default="lateral")
    vol = np.where(x["vol7"] > median, "alta", "baja")
    labels = pd.Series([f"{t} · volatilidad {v}" for t, v in zip(trend, vol)], index=x.index)
    return labels.where(median.notna() & x["vol21"].notna() & x["vol7"].notna())


def _analogues(values: pd.Series, labels: pd.Series) -> tuple[pd.Series, str]:
    """Usa el mismo régimen cuando hay suficientes observaciones comparables."""
    limit = RULES["quality"]["min_analogs"]
    close = values[labels.reindex(values.index) == labels.iloc[-1]]
    if pd.notna(labels.iloc[-1]) and len(close) >= limit:
        return close, "mismo régimen"
    if len(values) >= limit:
        return values, "todos los regímenes por falta de casos similares"
    return values.iloc[:0], "muestra insuficiente"


def historical_outlook(series: GoldSeries, x: pd.DataFrame, horizon: int, target: float) -> dict:
    """Distingue cierre > X y primer toque >= X. Los no alcanzados quedan censurados."""
    labels = regimes(x)
    result = {"regime": labels.iloc[-1] if pd.notna(labels.iloc[-1]) else "sin clasificar",
              "terminal": None, "passage": None}
    if pd.isna(series.daily.price.iloc[-1]):
        return result
    y, group = _analogues(x["y"].dropna(), labels)
    if not y.empty:
        result["terminal"] = {
            "group": group, "n": len(y), "horizon": horizon,
            "p": float((y > np.log1p(target) + 8 * np.finfo(float).eps).mean()),
            "quantiles": [float(q) for q in np.expm1(y.quantile([0.1, 0.5, 0.9]))],
        }

    # Ventana común de 14 días. Los inicios no observables se excluyen y los
    # casos que nunca tocan el umbral permanecen en el denominador.
    prices = series.daily["price"]
    hours = series.hourly.to_numpy()
    offsets = series.hourly.index.get_indexer(prices.index)
    hit = {}
    for i in range(len(prices) - 14):
        start = offsets[i]
        if start < 0 or not np.isfinite(hours[start]) or prices.iloc[i:i + 15].isna().any():
            continue
        path = hours[start + 1:start + 1 + 14 * 24]
        if len(path) != 14 * 24 or not np.isfinite(path).all():
            continue
        reached = np.flatnonzero(path / prices.iloc[i] >= 1 + target - 1e-12)
        hit[prices.index[i]] = (reached[0] + 1) / 24 if reached.size else np.inf
    times, group = _analogues(pd.Series(hit, dtype=float), labels)
    if not times.empty:
        observed = times[np.isfinite(times)]
        # Percentiles incondicionales de la distribución empírica. Si la curva
        # no llega al percentil, se informa que no es identificable en 14 días.
        ordered = np.sort(times.to_numpy())
        quantiles = [ordered[int(np.ceil(q * len(ordered))) - 1] for q in (0.25, 0.5, 0.75)]
        result["passage"] = {
            "n": len(times), "hits": len(observed), "group": group,
            "probabilities": {str(d): float((times <= d).mean()) for d in (1, 3, 7, 14)},
            "days": [float(q) if np.isfinite(q) else None for q in quantiles],
        }
    return result
