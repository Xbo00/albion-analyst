"""Referencias utilizadas para valorar lotes, sin rellenar huecos del mercado."""
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from statistics import median

from albion_analyst.game.crafting_math import RULES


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
    """Usa la última captura de calidad normal y la fecha individual de cada lado."""
    now = now or datetime.now(timezone.utc)
    rules = RULES["risk"]
    today = now.date()
    grouped = defaultdict(list)
    for row in conn.execute(
        """SELECT item_id, city, timestamp, item_count, avg_price FROM history_daily
           WHERE quality=1 AND timestamp>=? AND timestamp<? AND avg_price>0 AND item_count>=0
           ORDER BY timestamp""",
        ((today - timedelta(days=rules["history_days"])).isoformat(), today.isoformat()),
    ):
        grouped[row["item_id"], row["city"]].append(row)

    stats = defaultdict(int)
    book: Book = {}
    for row in conn.execute(
        """SELECT * FROM price_snapshots AS p WHERE quality=1 AND captured_at=(
           SELECT MAX(s.captured_at) FROM price_snapshots AS s WHERE s.quality=1
           AND s.item_id=p.item_id AND s.city=p.city)"""
    ):
        item, city = row["item_id"], row["city"]
        history = grouped[item, city]
        day = history[-1]["timestamp"][:10] if history else None
        volume = reference = None
        if len(history) >= rules["min_days"] and day and (
            today - datetime.fromisoformat(day).date()
        ).days <= rules["max_gap_days"]:
            volume = median(h["item_count"] for h in history)
            reference = median(h["avg_price"] for h in history)
        for side in ("sell_price_min", "buy_price_max"):
            price, observed = row[side], row[side + "_date"]
            if not price or price < 0 or not observed:
                stats["Sin oferta válida"] += 1
                continue
            age = (now - datetime.fromisoformat(observed)).total_seconds() / 3600
            if age < 0 or age > max_hours:
                stats["Caducadas o futuras"] += 1
                continue
            factor = rules["median_factor"]
            if reference and not reference / factor <= price <= reference * factor:
                stats["Fuera del rango histórico"] += 1
                continue
            if reference is None:
                stats["Sin contraste histórico"] += 1
            book[item, city, side] = Quote(price, observed, age, volume, reference, len(history), day)
    return book, dict(stats)
