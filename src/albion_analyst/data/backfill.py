"""Ingesta histórica por ventanas. Cada lote válido se confirma por separado."""

import json
import logging
import sqlite3
import time
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from albion_analyst.config import DATA, SETTINGS
from albion_analyst.data.api_client import APIError, MarketClient
from albion_analyst.data.db import utc_now

DAY = timedelta(days=1)
LOG = logging.getLogger(__package__)


def _observed(raw: str | None) -> datetime | None:
    """AODP emite UTC sin zona y usa el año 1 para observaciones inexistentes."""
    if not raw or raw.startswith("0001-"):
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise APIError("Fecha de AODP no reconocida.") from exc
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def timestamp(raw: str | None) -> str | None:
    """Convierte una observación al formato canónico de SQLite."""
    value = _observed(raw)
    return value.isoformat(timespec="seconds") if value is not None else None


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


def _gold_stats() -> dict[str, int]:
    return dict.fromkeys(("windows", "received", "invalid", "outside", "off_hour",
                          "duplicates", "conflict_hours", "conflict_rows"), 0)


@dataclass
class Run:
    client: MarketClient
    scope: Scope | None
    start: date
    stop: date
    counts: dict[str, int]
    gold_stats: dict[str, int] = field(default_factory=_gold_stats)

    def windows(self) -> Iterator[tuple[date, date]]:
        """Pares de fechas UTC con final exclusivo, sin solapar los lotes."""
        start = self.start
        while start < self.stop:
            stop = min(start + DAY * 30, self.stop)
            yield start, stop
            start = stop


@contextmanager
def ingestion(conn: sqlite3.Connection, scope: Scope | None, days: int | None) -> Iterator[Run]:
    """Auditoría común. Un fallo parcial no adelanta el cursor de la selección."""
    if days is not None and (type(days) is not int or not 1 <= days <= 3650):
        raise ValueError("El intervalo debe estar entre 1 y 3650 dias.")
    if scope is None and days is None:
        raise ValueError("La carga exclusiva de oro requiere un intervalo.")
    DATA.mkdir(parents=True, exist_ok=True)
    kind = "collect" if days is None else ("backfill_gold" if scope is None else "backfill")
    started = utc_now()
    today = date.fromisoformat(started[:10])
    start = today - DAY * ((days or 3) - 1)
    selection = json.dumps([scope.items, scope.cities, scope.qualities]) if scope else "gold"
    if days is None:
        last = conn.execute("""
            SELECT started_at FROM collector_runs
            WHERE kind='collect' AND status='ok' AND json_extract(details,'$.selection')=?
            ORDER BY id DESC LIMIT 1
        """, (selection,)).fetchone()
        if last:
            start = min(start, date.fromisoformat(last[0][:10]) - 2 * DAY)

    counts = dict.fromkeys(("price_snapshots", "gold_history", "history_daily", "history_hourly"), 0)
    gold_stats = _gold_stats()
    details = {"selection": selection, "from": start.isoformat(), "to": today.isoformat(),
               "rows": counts, "gold": gold_stats}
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
                yield Run(client, scope, start, today + DAY, counts, gold_stats)
            status = "ok"
        except BaseException as exc:
            details["error"] = str(exc) if isinstance(exc, APIError) else type(exc).__name__
            LOG.error("Fallo en %s %s: %s.", kind, run_id, details["error"])
            raise
        finally:
            if scope is None:
                details["received"] = gold_stats["received"]
            with conn:
                conn.execute(
                    "UPDATE collector_runs SET finished_at=?,status=?,details=? WHERE id=?",
                    (utc_now(), status, json.dumps(details), run_id),
                )
            LOG.info("Fin %s %s (%s). Filas procesadas: %s.", kind, run_id, status, counts)
    finally:
        LOG.removeHandler(handler)
        handler.close()


def load_gold_window(conn: sqlite3.Connection, run: Run, start: date, stop: date) -> None:
    """Conserva una cotización por hora. Si la fuente se contradice, respeta la BD."""
    page = run.client.gold(start.isoformat(), (stop - DAY).isoformat())
    stats = run.gold_stats
    stats["received"] += len(page.rows)
    candidates: dict[str, list[int]] = defaultdict(list)
    for row in page.rows:
        if "timestamp" not in row or "price" not in row:
            raise APIError("La respuesta de oro de AODP no contiene los campos esperados.")
        observed, price = _observed(row["timestamp"]), row["price"]
        if observed is None or type(price) is not int or not 0 < price < 2**63:
            stats["invalid"] += 1
            continue
        ts = observed.isoformat()
        # AODP puede incluir la medianoche posterior al último día solicitado.
        if not start <= observed.date() < stop or ts > page.captured_at:
            stats["outside"] += 1
            continue
        if observed.minute or observed.second or observed.microsecond:
            stats["off_hour"] += 1
            continue
        candidates[ts].append(price)

    prices = []
    for ts, values in candidates.items():
        if len(set(values)) > 1:
            # Seleccionar el primero o el último daría resultados distintos según
            # el orden de la respuesta. Tampoco se fabrica un precio intermedio.
            stats["conflict_hours"] += 1
            stats["conflict_rows"] += len(values)
            continue
        stats["duplicates"] += len(values) - 1
        prices.append((ts, values[0]))
    with conn:
        conn.executemany("""
            INSERT INTO gold_history(timestamp,price) VALUES(?,?)
            ON CONFLICT(timestamp) DO UPDATE SET price=excluded.price
            WHERE gold_history.price != excluded.price
        """, prices)
    run.counts["gold_history"] += len(prices)
    stats["windows"] += 1


def load_history(conn: sqlite3.Connection, run: Run) -> None:
    """Recorta los días de borde parciales, que AODP incluye en algunas respuestas."""
    scope = run.scope
    if scope is None:
        raise ValueError("Falta la seleccion de objetos del mercado.")
    for start, stop in run.windows():
        load_gold_window(conn, run, start, stop)
        lo, hi = start.isoformat(), stop.isoformat()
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
