"""Ingesta histórica por ventanas. Cada lote válido se confirma por separado."""

import json
import logging
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from albion_analyst.config import DATA, SETTINGS
from albion_analyst.data.api_client import APIError, MarketClient
from albion_analyst.data.db import utc_now

DAY = timedelta(days=1)
LOG = logging.getLogger(__package__)


def timestamp(raw: str | None) -> str | None:
    """AODP emite UTC sin zona y usa el año 1 para observaciones inexistentes."""
    if not raw or raw.startswith("0001-"):
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise APIError("Fecha de AODP no reconocida.") from exc
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Scope:
    """Selección compartida entre la línea de comandos, la interfaz y el informe."""

    items: list[str]
    cities: list[str]
    qualities: list[int]

    @classmethod
    def create(
        cls, items: list[str] | None, cities: list[str] | None, qualities: list[int] | None,
    ) -> "Scope":
        defaults = SETTINGS["collection"]
        ids = defaults["items"] if items is None else items
        locations = SETTINGS["cities"] if cities is None else cities
        levels = defaults["qualities"] if qualities is None else qualities
        if not ids or not locations or not levels:
            raise ValueError("Indica al menos un objeto, ciudad y calidad.")
        if not set(locations) <= set(SETTINGS["cities"]) or not set(levels) <= set(range(1, 6)):
            raise ValueError("Ciudad o calidad no valida.")
        return cls(sorted({item.strip().upper() for item in ids}), sorted(set(locations)), sorted(set(levels)))

    def key(self, row: dict[str, Any], location: str) -> tuple[str, str, int]:
        """Impide mezclar mercados o aceptar silenciosamente un cambio de contrato."""
        item, city, quality = row.get("item_id"), row.get(location), row.get("quality")
        if item not in self.items or city not in self.cities or quality not in self.qualities:
            raise APIError("Objeto, ciudad o calidad inesperados en AODP.")
        return item, city, quality


@dataclass
class Run:
    client: MarketClient
    scope: Scope
    start: date
    stop: date
    counts: dict[str, int]


@contextmanager
def ingestion(conn: sqlite3.Connection, scope: Scope, days: int | None) -> Iterator[Run]:
    """Auditoría común. Un fallo parcial no adelanta el cursor de la selección."""
    if days is not None and not 1 <= days <= 3650:
        raise ValueError("El intervalo debe estar entre 1 y 3650 dias.")
    DATA.mkdir(parents=True, exist_ok=True)
    kind = "collect" if days is None else "backfill"
    started = utc_now()
    today = date.fromisoformat(started[:10])
    start = today - DAY * ((days or 3) - 1)
    selection = json.dumps([scope.items, scope.cities, scope.qualities])
    if days is None:
        last = conn.execute("""
            SELECT started_at FROM collector_runs
            WHERE kind='collect' AND status='ok' AND json_extract(details,'$.selection')=?
            ORDER BY id DESC LIMIT 1
        """, (selection,)).fetchone()
        if last:
            start = min(start, date.fromisoformat(last[0][:10]) - 2 * DAY)

    counts = dict.fromkeys(("price_snapshots", "gold_history", "history_daily", "history_hourly"), 0)
    details = {"selection": selection, "from": start.isoformat(), "to": today.isoformat(), "rows": counts}
    handler = logging.FileHandler(DATA / "collector.log", encoding="utf-8")
    formatter = logging.Formatter("%(asctime)s UTC %(levelname)s %(message)s")
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)
    try:
        with conn:
            run_id = conn.execute(
                "INSERT INTO collector_runs(kind,started_at,status,details) VALUES(?,?,'running',?)",
                (kind, started, json.dumps(details)),
            ).lastrowid
        LOG.info("Inicio %s %s: %s a %s.", kind, run_id, start, today)
        status = "error"
        try:
            with closing(MarketClient()) as client:
                yield Run(client, scope, start, today + DAY, counts)
            status = "ok"
        except BaseException as exc:
            details["error"] = str(exc) if isinstance(exc, APIError) else type(exc).__name__
            LOG.error("Fallo en %s %s: %s.", kind, run_id, details["error"])
            raise
        finally:
            with conn:
                conn.execute(
                    "UPDATE collector_runs SET finished_at=?,status=?,details=? WHERE id=?",
                    (utc_now(), status, json.dumps(details), run_id),
                )
            LOG.info("Fin %s %s (%s). Filas procesadas: %s.", kind, run_id, status, counts)
    finally:
        LOG.removeHandler(handler)
        handler.close()


def load_history(conn: sqlite3.Connection, run: Run) -> None:
    """Recorta los días de borde parciales, que AODP incluye en algunas respuestas."""
    scope = run.scope
    start = run.start
    while start < run.stop:
        stop = min(start + DAY * 30, run.stop)
        lo, hi = start.isoformat(), stop.isoformat()
        gold = run.client.gold(lo, (stop - DAY).isoformat())
        prices = []
        for row in gold.rows:
            ts, price = timestamp(row["timestamp"]), row["price"]
            if ts and lo <= ts < hi and ts <= gold.captured_at and price and price > 0:
                prices.append((ts, price))
        with conn:
            conn.executemany("""
                INSERT INTO gold_history(timestamp,price) VALUES(?,?)
                ON CONFLICT(timestamp) DO UPDATE SET price=excluded.price
            """, prices)
        run.counts["gold_history"] += len(prices)
        for hours, table in ((24, "history_daily"), (1, "history_hourly")):
            query = {"date": lo, "end_date": hi, "time-scale": hours}
            for page in run.client.market_pages("history", scope.items, scope.cities, scope.qualities, **query):
                points = []
                for series in page.rows:
                    key = scope.key(series, "location")
                    for row in series["data"] or []:
                        ts = timestamp(row["timestamp"])
                        avg, count = row["avg_price"], row["item_count"]
                        if ts and lo <= ts < hi and ts <= page.captured_at and avg and avg > 0 and count and count > 0:
                            points.append((*key, ts, avg, count))
                with conn:
                    conn.executemany(f"""
                        INSERT INTO {table}(item_id,city,quality,timestamp,avg_price,item_count)
                        VALUES(?,?,?,?,?,?)
                        ON CONFLICT(item_id,city,quality,timestamp) DO UPDATE SET
                        avg_price=excluded.avg_price,item_count=excluded.item_count
                    """, points)
                run.counts[table] += len(points)
        start = stop


def backfill(
    conn: sqlite3.Connection,
    days: int = 30,
    items: list[str] | None = None,
    cities: list[str] | None = None,
    qualities: list[int] | None = None,
) -> dict[str, int]:
    """Importa días naturales UTC incluido el actual, sin simular capturas antiguas."""
    scope = Scope.create(items, cities, qualities)
    with ingestion(conn, scope, days) as run:
        load_history(conn, run)
        return run.counts
