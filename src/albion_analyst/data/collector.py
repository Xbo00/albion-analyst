"""Capturas, informe de frescura y actualización incremental del mercado europeo."""

import argparse
import csv
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from itertools import product
from pathlib import Path
from typing import Any

from albion_analyst.config import DATA, SETTINGS
from albion_analyst.data.api_client import APIError
from albion_analyst.data.backfill import LOG, Scope, backfill, ingestion, load_history, timestamp
from albion_analyst.data.db import connect, utc_now
from albion_analyst.data.gold import backfill_gold


def _quote(row: dict[str, Any], field: str) -> tuple[int | None, str | None]:
    price, observed = row[field], timestamp(row[field + "_date"])
    return (price, observed) if price and price > 0 and observed else (None, None)


def freshness(
    conn: sqlite3.Connection,
    items: list[str] | None = None,
    cities: list[str] | None = None,
    qualities: list[int] | None = None,
    max_age_hours: float | None = None,
) -> list[dict[str, Any]]:
    """Evalúa por separado la oferta de venta mínima y la de compra máxima."""
    scope = Scope.create(items, cities, qualities)
    if max_age_hours is None:
        max_age_hours = SETTINGS["collection"]["fresh_hours"]
    now = datetime.fromisoformat(utc_now())

    def status(ts: str | None) -> str:
        if not ts:
            return "sin dato"
        age = (now - datetime.fromisoformat(ts)).total_seconds()
        if age < 0:
            return "fecha futura"
        return "fresco" if age <= 3600 * max_age_hours else "antiguo"

    result = []
    for item, city, quality in product(scope.items, scope.cities, scope.qualities):
        row = conn.execute("""
            SELECT sell_price_min_date,buy_price_max_date FROM price_snapshots
            WHERE item_id=? AND city=? AND quality=? ORDER BY captured_at DESC LIMIT 1
        """, (item, city, quality)).fetchone()
        sell, buy = row or (None, None)
        result.append({
            "item_id": item, "city": city, "quality": quality,
            "sell_status": status(sell), "sell_date": sell,
            "buy_status": status(buy), "buy_date": buy,
        })
    return result


def _report(path: Path, rows: list[dict[str, Any]]) -> None:
    headers = ("Objeto", "Ciudad", "Calidad", "Venta minima", "Fecha venta UTC", "Compra maxima", "Fecha compra UTC")
    try:
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, delimiter=";")
            writer.writerow(headers)
            writer.writerows(row.values() for row in rows)
    except OSError:
        LOG.warning("No se pudo escribir frescura.csv. Comprueba si esta abierto en Excel.")


def collect(
    conn: sqlite3.Connection,
    items: list[str] | None = None,
    cities: list[str] | None = None,
    qualities: list[int] | None = None,
) -> dict[str, int]:
    """Conserva las dos fechas de cada extremo y los huecos sin interpolar."""
    scope = Scope.create(items, cities, qualities)
    with ingestion(conn, scope, None) as run:
        for page in run.client.market_pages("prices", scope.items, scope.cities, scope.qualities):
            quotes = []
            for row in page.rows:
                quotes.append((
                    *scope.key(row, "city"), page.captured_at,
                    *_quote(row, "sell_price_min"), *_quote(row, "sell_price_max"),
                    *_quote(row, "buy_price_min"), *_quote(row, "buy_price_max"),
                ))
            with conn:
                conn.executemany("""
                    INSERT INTO price_snapshots(
                        item_id, city, quality, captured_at, sell_price_min, sell_price_min_date,
                        sell_price_max, sell_price_max_date, buy_price_min, buy_price_min_date,
                        buy_price_max, buy_price_max_date
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(item_id,city,quality,captured_at) DO NOTHING
                """, quotes)
            run.counts["price_snapshots"] += len(quotes)
        _report(DATA / "frescura.csv", freshness(conn, scope.items, scope.cities, scope.qualities))
        load_history(conn, run)
        return run.counts


def cli(*, historical: bool = False) -> int:
    """Punto de entrada común. Devuelve un código utilizable por el Programador de tareas."""
    parser = argparse.ArgumentParser(description="Mercado de Albion Online Europa. Solo lectura.")
    parser.add_argument("--items", nargs="+", help="IDs separados por espacios.")
    parser.add_argument("--cities", nargs="+", choices=SETTINGS["cities"], help="Ciudades a consultar.")
    parser.add_argument("--qualities", nargs="+", type=int, choices=range(1, 6), help="Calidades.")
    if historical:
        parser.add_argument("--days", type=int, help="Dias naturales UTC, incluido hoy.")
        parser.add_argument("--gold-only", action="store_true", help="Descargar solo el historial del oro.")
    args = vars(parser.parse_args())
    gold_only = args.pop("gold_only", False)
    if gold_only and any(args[key] for key in ("items", "cities", "qualities")):
        parser.error("--gold-only no admite filtros de objetos, ciudades o calidades.")
    try:
        with closing(connect()) as conn:
            if gold_only:
                days = args["days"] if args["days"] is not None else SETTINGS["gold"]["download_days"]
                counts = {"gold_history": backfill_gold(conn, days)}
            else:
                if historical and args["days"] is None:
                    args["days"] = 30
                counts = backfill(conn, **args) if historical else collect(conn, **args)
        print("Filas procesadas (incluye actualizaciones y duplicados):")
        for key, n in counts.items():
            print(f"  {key}: {n}")
        if not historical:
            print("Informe de frescura: data/frescura.csv")
        print("Registro: data/collector.log")
    except (APIError, OSError, sqlite3.Error, ValueError, RuntimeError, KeyError, TypeError) as exc:
        message = str(exc).encode("ascii", "replace").decode("ascii")
        print(f"Error del recolector: {message}. Revisa la configuracion y data/collector.log.", file=sys.stderr)
        return 1
    return 0
