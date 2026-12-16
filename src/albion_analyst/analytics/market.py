"""Consultas auditables del panel de mercado. Todos los cortes se expresan en UTC."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from albion_analyst.analytics.data_quality import HistoryPoint, clean_history
from albion_analyst.config import SETTINGS
from albion_analyst.game.quotes import MarketRow
from albion_analyst.profile.model import Profile


@dataclass(frozen=True)
class HistorySeries:
    """Intervalos cerrados solicitados más la casilla del intervalo en curso."""

    slots: list[tuple[datetime, HistoryPoint | None]]
    hours: int

    @property
    def closed(self) -> int:
        return len(self.slots) - 1

    @property
    def observed(self) -> int:
        return sum(point is not None for _, point in self.slots[:-1])

    @property
    def outliers(self) -> int:
        return sum(bool(point and point.outlier) for _, point in self.slots[:-1])

    @property
    def last_complete(self) -> datetime | None:
        return next((ts for ts, point in reversed(self.slots[:-1]) if point is not None), None)


def _utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)


def history_series(db: sqlite3.Connection, item: str, city: str, quality: int,
                   hours: int, days: int, *, now: datetime | None = None) -> HistorySeries:
    """Separa frecuencias y huecos. El cálculo incluye contexto anterior al rango visible."""
    if hours not in (1, 24) or not 1 <= days <= 3650 or quality not in range(1, 6):
        raise ValueError("Periodicidad, duración o calidad incorrectas.")
    now = _utc(now)
    period = timedelta(hours=hours)
    last = now.replace(hour=now.hour if hours == 1 else 0, minute=0, second=0, microsecond=0)
    first = last - timedelta(days=days)
    rules = SETTINGS["quality"]
    warmup = rules["window_hourly"] if hours == 1 else rules["window_daily"]
    table = "history_hourly" if hours == 1 else "history_daily"
    rows = db.execute(
        f"""SELECT timestamp, avg_price, item_count FROM {table}
            WHERE item_id=? AND city=? AND quality=? AND timestamp BETWEEN ? AND ?
            ORDER BY timestamp""",
        (item, city, quality, (first - warmup * period).isoformat(), now.isoformat()),
    )
    points = {datetime.fromisoformat(p.timestamp): p for p in clean_history(rows, hours, now)}
    grid = (first + i * period for i in range(days * 24 // hours + 1))
    return HistorySeries([(ts, points.get(ts)) for ts in grid], hours)


def price_captures(db: sqlite3.Connection, item: str, city: str, quality: int,
                   days: int, *, now: datetime | None = None) -> list[dict]:
    """La ventana se aplica a la captura. La fecha real de una orden puede ser anterior."""
    now = _utc(now)
    return [dict(row) for row in db.execute(
        """SELECT * FROM price_snapshots
           WHERE item_id=? AND city=? AND quality=? AND captured_at BETWEEN ? AND ?
           ORDER BY captured_at""",
        (item, city, quality, (now - timedelta(days=days)).isoformat(), now.isoformat()),
    )]


def watched_items(db: sqlite3.Connection) -> dict[str, str]:
    """Incluye consultas manuales, incluso con solo historial o sin traducción local."""
    ids = dict.fromkeys(SETTINGS["collection"]["items"])
    for table in ("price_snapshots", "history_daily", "history_hourly"):
        ids.update(dict.fromkeys(r[0] for r in db.execute(f"SELECT DISTINCT item_id FROM {table}")))
    names = {row[0]: row[1] for row in db.execute("SELECT item_id,name_es FROM items")}
    return {i: names.get(i, "") for i in ids}


def profile_markets(profile: Profile) -> tuple[set[str], set[str]]:
    """Mercados de compra y venta habilitados. El mercado negro solo recibe equipo."""
    buying, selling = set(profile.buy_cities), set(profile.sell_cities)
    if profile.brecilien:
        buying.add("Brecilien")
        selling.add("Brecilien")
    if profile.black_market:
        selling.add("Black Market")
    return buying, selling


def best_prices(rows: list[MarketRow], profile: Profile | None = None) -> tuple[
    MarketRow | None, MarketRow | None
]:
    """Mejor precio bruto fiable de cada lado. En empates se usa la observación más reciente."""
    if profile is not None:
        buying, selling = profile_markets(profile)
    else:
        buying = selling = set(SETTINGS["cities"])
    ask = min((r for r in rows if r.city in buying and r.city != "Black Market" and r.ask.reliable),
              key=lambda r: (r.ask.price, r.ask.age_hours, r.city), default=None)
    bid = min((r for r in rows if r.city in selling and r.bid.reliable),
              key=lambda r: (-r.bid.price, r.bid.age_hours, r.city), default=None)
    return ask, bid


def relative_spread(row: MarketRow) -> float | None:
    """Diferencia entre venta y compra como porcentaje del precio de venta."""
    if row.city == "Black Market" or not row.ask.reliable or not row.bid.reliable:
        return None
    return 100 * (row.ask.price - row.bid.price) / row.ask.price


def liquidity(row: MarketRow, units: int) -> float | None:
    """Misma relación entre volumen diario típico y tamaño del lote que en producción."""
    if units <= 0:
        raise ValueError("El lote debe contener al menos una unidad.")
    return min(1.0, row.daily_volume / units) if row.daily_volume is not None else None
