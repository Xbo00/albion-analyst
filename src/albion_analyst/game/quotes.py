"""Valoración común para el panel y el optimizador, sin alterar los datos originales."""
import math
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from statistics import median

from albion_analyst.analytics.data_quality import clean_history, price_bounds, reference_points
from albion_analyst.config import SETTINGS

_RISK = SETTINGS["economy"]["risk"]
_QUALITY = SETTINGS["quality"]
# Los días extra sirven para detectar anomalías al principio de la ventana.
DAILY_LOOKBACK = _RISK["history_days"] + _QUALITY["window_daily"]


@dataclass(frozen=True)
class Side:
    """Precio original y estado de una sola oferta de la última captura."""

    price: int | None
    observed: str | None
    age_hours: float | None
    status: str
    reason: str
    reliable: bool = False
    usable: bool = False


@dataclass(frozen=True)
class MarketRow:
    """Venta mínima y compra máxima de una ciudad, un objeto y una calidad."""

    item_id: str
    city: str
    quality: int
    captured_at: str | None
    ask: Side
    bid: Side
    days: int
    last_day: str | None
    median_price: float | None
    daily_volume: float | None


@dataclass(frozen=True)
class _Reference:
    days: int
    last_day: str | None
    reason: str
    median_price: float | None = None
    daily_volume: float | None = None
    limits: tuple[float, float] | None = None


def _reference(history: list[sqlite3.Row], now: datetime) -> _Reference:
    """Contrasta solo con días cerrados y con el nivel de precios vigente."""
    today = now.date()
    start = (today - timedelta(days=_RISK["history_days"])).isoformat()
    cleaned = clean_history(history, hours=24, now=now)
    points = reference_points(cleaned, include_price_outliers=True)
    # Un precio extremo no invalida el volumen de ese día si era razonable.
    by_day = {p.timestamp[:10]: p for p in points if p.timestamp >= start}
    prices = {d: p.clean_price for d, p in by_day.items() if not p.outlier and p.clean_price is not None}
    dates = sorted(prices)
    days, last = len(dates), dates[-1] if dates else None
    required = max(_RISK["min_days"], _QUALITY["min_samples"])
    if not last or days < required:
        return _Reference(days, last, f"Solo hay {days} días válidos. Se necesitan {required}.")
    if (today - date.fromisoformat(last)).days > _RISK["max_gap_days"]:
        return _Reference(days, last, f"El último día válido del historial es demasiado antiguo ({last}).")
    parsed = [date.fromisoformat(d) for d in dates]
    gap = max(((b - a).days - 1 for a, b in zip(parsed, parsed[1:])), default=0)
    if gap > _QUALITY["max_inner_gap_days"]:
        return _Reference(days, last, f"Hay un hueco de {gap} días entre precios válidos.")

    volumes = [p.clean_volume for p in by_day.values() if p.clean_volume is not None]
    bounds = price_bounds(prices.values())
    if bounds is None or len(volumes) < required:
        return _Reference(days, last, "Faltan precios o volúmenes válidos para el contraste.")
    center = median(prices.values())
    factor = _RISK["median_factor"]
    # Se mantiene el límite global del optimizador incluso en períodos muy volátiles.
    limits = max(bounds[0], center / factor), min(bounds[1], center * factor)
    return _Reference(days, last, "", center, median(volumes), limits)


def _utc(value: datetime) -> datetime:
    """El proveedor usa UTC también en fechas sin zona explícita."""
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _assess(price: int | None, observed: str | None, capture: datetime,
            now: datetime, max_hours: float, ref: _Reference) -> Side:
    if not observed or observed.startswith("0001-"):
        reason = "Sin fecha de observación." if price else "Sin oferta en la última captura."
        return Side(price, observed, None, "Sin dato", reason)
    try:
        timestamp = _utc(datetime.fromisoformat(observed))
    except ValueError:
        return Side(price, observed, None, "Fecha dudosa", "Fecha de observación ilegible.")
    age = (now - timestamp).total_seconds() / 3600
    if price is None or price <= 0:
        return Side(price, observed, age, "Sin dato", "No consta un precio positivo.")
    if timestamp > capture:
        return Side(price, observed, age, "Fecha dudosa", "Observación posterior a la captura.")
    if age > max_hours:
        return Side(price, observed, age, "Antigua", f"Supera el límite de {max_hours:g} horas.")
    if ref.limits is None:
        return Side(price, observed, age, "Sin contraste", ref.reason, usable=True)
    lo, hi = ref.limits
    # Admite la frontera exacta aunque exp(log(precio)) introduzca un error de redondeo.
    bounded = min(hi, max(lo, price))
    if not math.isclose(price, bounded, rel_tol=1e-12):
        return Side(price, observed, age, "Atípica", f"Fuera del intervalo histórico de {lo:.2f} a {hi:.2f}.")
    return Side(price, observed, age, "Fiable", "Reciente y dentro del intervalo histórico.",
                reliable=True, usable=True)


def market_rows(conn: sqlite3.Connection, item_id: str | None, quality: int, max_hours: float,
                *, now: datetime | None = None) -> list[MarketRow]:
    """Selecciona la captura antes de validar los lados. Un hueco nunca recupera una oferta anterior."""
    if not math.isfinite(max_hours) or max_hours <= 0:
        raise ValueError("La antigüedad máxima debe ser positiva y finita.")
    if type(quality) is not int or quality not in SETTINGS["economy"]["qualities"]:
        raise ValueError("Calidad de objeto no válida.")
    now = _utc(now or datetime.now(UTC))
    condition = "quality=?" if item_id is None else "quality=? AND item_id=?"
    args = (quality,) if item_id is None else (quality, item_id)
    snapshots = conn.execute(f"""
        WITH latest AS (
            SELECT item_id, city, quality, MAX(captured_at) AS captured_at
            FROM price_snapshots WHERE {condition} AND captured_at<=?
            GROUP BY item_id, city, quality
        )
        SELECT p.* FROM latest JOIN price_snapshots p USING(item_id,city,quality,captured_at)
        ORDER BY p.item_id, p.city
    """, (*args, now.isoformat())).fetchall()
    if not snapshots:
        return []
    start = now.date() - timedelta(days=DAILY_LOOKBACK)
    grouped = defaultdict(list)
    for row in conn.execute(f"""
        SELECT item_id, city, timestamp, item_count, avg_price FROM history_daily
        WHERE {condition} AND timestamp>=? AND timestamp<? ORDER BY timestamp
    """, (*args, start.isoformat(), now.date().isoformat())):
        grouped[row["item_id"], row["city"]].append(row)

    result = []
    for row in snapshots:
        item, city = row["item_id"], row["city"]
        ref = _reference(grouped[item, city], now)
        capture = _utc(datetime.fromisoformat(row["captured_at"]))
        ask = _assess(row["sell_price_min"], row["sell_price_min_date"], capture, now, max_hours, ref)
        bid = _assess(row["buy_price_max"], row["buy_price_max_date"], capture, now, max_hours, ref)
        if ask.usable and bid.usable and ask.price is not None and bid.price is not None and bid.price >= ask.price:
            reason = "La compra iguala o supera la venta. Verifica los dos precios en el juego."
            ask = replace(ask, status="Cruce", reason=reason, reliable=False, usable=False)
            bid = replace(bid, status="Cruce", reason=reason, reliable=False, usable=False)
        result.append(MarketRow(item, city, quality, row["captured_at"], ask, bid,
                                ref.days, ref.last_day, ref.median_price, ref.daily_volume))
    return result


@dataclass(frozen=True)
class Quote:
    price: int
    observed: str
    age_hours: float
    daily_volume: float | None
    median_price: float | None
    days: int
    last_day: str | None


Book = dict[tuple[str, str, str], Quote]


def read_book(conn: sqlite3.Connection, max_hours: float, *,
              now: datetime | None = None) -> tuple[Book, dict[str, int]]:
    """El optimizador usa calidad normal y solo muestra los casos sin contraste en descartes."""
    labels = {
        "Sin dato": "Sin oferta válida", "Fecha dudosa": "Caducadas o futuras",
        "Antigua": "Caducadas o futuras", "Atípica": "Fuera del rango histórico",
        "Sin contraste": "Sin contraste histórico", "Cruce": "Compra y venta cruzadas",
    }
    stats = Counter()
    book: Book = {}
    for row in market_rows(conn, None, 1, max_hours, now=now):
        for field, side in (("sell_price_min", row.ask), ("buy_price_max", row.bid)):
            if not side.reliable:
                stats[labels[side.status]] += 1
            if side.usable:
                assert side.price is not None and side.observed is not None and side.age_hours is not None
                book[row.item_id, row.city, field] = Quote(
                    side.price, side.observed, side.age_hours, row.daily_volume,
                    row.median_price, row.days, row.last_day,
                )
    return book, dict(stats)
