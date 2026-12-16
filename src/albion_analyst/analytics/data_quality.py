"""Limpieza causal de una serie de ventas de un único objeto, mercado y calidad."""

import math
import sqlite3
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from albion_analyst.config import SETTINGS


@dataclass(frozen=True)
class HistoryPoint:
    """Conserva los originales para auditoría. Solo se acotan los períodos cerrados."""

    timestamp: str
    price: float
    volume: int
    clean_price: float | None
    clean_volume: float | None
    partial: bool
    outlier: bool
    reason: str
    regime_change: bool = False


def price_bounds(prices: Iterable[float]) -> tuple[float, float] | None:
    """Banda multiplicativa robusta sobre los precios de referencia disponibles."""
    rules = SETTINGS["quality"]
    logs = [math.log(p) for p in prices if p > 0 and math.isfinite(p)]
    if len(logs) < rules["min_samples"]:
        return None
    center = median(logs)
    mad = median(abs(x - center) for x in logs)
    # 1,4826 convierte la MAD a una escala comparable a la desviación típica
    # bajo normalidad. El suelo admite variaciones incluso cuando la MAD es cero.
    radius = rules["mad_multiplier"] * 1.4826 * mad
    radius = min(math.log(rules["price_max_factor"]), max(math.log(rules["price_min_factor"]), radius))
    return math.exp(center - radius), math.exp(center + radius)


def reference_points(
    points: Iterable[HistoryPoint], *, include_price_outliers: bool = False,
) -> list[HistoryPoint]:
    """Selecciona períodos cerrados del último régimen, en el orden de clean_history.

    Para contrastar volumen se pueden conservar ventas con un precio atípico.
    """
    result = []
    for point in points:
        if point.regime_change:
            result.clear()
        if point.partial or point.clean_price is None or point.clean_volume is None:
            continue
        if include_price_outliers or not point.outlier:
            result.append(point)
    return result


def _utc(value: datetime) -> datetime:
    """Las fechas sin zona de la API expresan UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def clean_history(
    rows: Iterable[sqlite3.Row | Mapping[str, Any]], hours: int, now: datetime,
) -> list[HistoryPoint]:
    """Ordena, recorta en UTC y compara solo con intervalos anteriores completos.

    Los huecos consumen ventana de calendario, sin imputar ventas. Cada punto
    se calcula una sola vez. Un cambio sostenido puede iniciar otra referencia
    sin alterar la clasificación de las primeras rupturas.
    """
    if hours not in (1, 24):
        raise ValueError("La periodicidad debe ser de 1 o 24 horas.")
    rules = SETTINGS["quality"]
    period = timedelta(hours=hours)
    window = period * rules["window_hourly" if hours == 1 else "window_daily"]
    now = _utc(now)
    dated = [(_utc(datetime.fromisoformat(r["timestamp"])), r) for r in rows]
    prices: deque[tuple[datetime, float]] = deque()
    volumes: deque[tuple[datetime, int]] = deque()
    candidates: deque[tuple[datetime, float]] = deque(maxlen=rules["regime_points"])
    result = []
    for start, row in sorted(dated, key=lambda pair: pair[0]):
        if start > now:
            break
        if row["avg_price"] is None or row["item_count"] is None:
            continue
        stamp = start.isoformat()
        price, volume = float(row["avg_price"]), int(row["item_count"])
        partial = start + period > now
        if partial or not math.isfinite(price) or price <= 0 or volume <= 0:
            reason = "Período en curso" if partial else "Precio o volumen no válido"
            result.append(HistoryPoint(stamp, price, volume, None, None, partial, False, reason))
            candidates.clear()
            continue

        while prices and prices[0][0] < start - window:
            prices.popleft()
        while volumes and volumes[0][0] < start - window:
            volumes.popleft()
        bounds = price_bounds(p for t, p in prices if t + period <= start)
        prior_volumes = [v for t, v in volumes if t + period <= start]
        clean_price, clean_volume = price, float(volume)
        changed = outlier = False
        reasons = []
        if bounds is None:
            reasons.append("Historial insuficiente para el contraste")
        else:
            lower, upper = bounds
            bounded = min(upper, max(lower, price))
            # Evita marcar un precio justo en la frontera por redondeo de exp(log(x)).
            if not math.isclose(price, bounded, rel_tol=1e-12):
                if candidates and candidates[-1][0] + period != start:
                    candidates.clear()
                candidates.append((start, price))
                cluster = [p for _, p in candidates]
                if len(cluster) == rules["regime_points"] and max(cluster) <= min(cluster) * rules["regime_factor"]:
                    # A partir de ahora los saltos coherentes sirven de contexto.
                    # Los puntos devueltos en los períodos previos siguen marcados.
                    prices = deque(candidates)
                    changed = True
                    reasons.append("Cambio de nivel confirmado")
                else:
                    clean_price, outlier = bounded, True
                    reasons.append("Precio atípico acotado")
        if not outlier:
            candidates.clear()
            if not changed:
                prices.append((start, price))

        # La mediana de volumen usa originales para adaptarse a cambios sostenidos.
        # No se elevan los volúmenes bajos, pues se sobrestimaría la liquidez.
        if len(prior_volumes) >= rules["min_samples"]:
            ceiling = median(prior_volumes) * rules["volume_factor"]
            if volume > ceiling:
                clean_volume = float(ceiling)
                reasons.append("Volumen acotado")
        volumes.append((start, volume))
        result.append(HistoryPoint(
            stamp, price, volume, clean_price, clean_volume, False, outlier, ". ".join(reasons), changed,
        ))
    return result
