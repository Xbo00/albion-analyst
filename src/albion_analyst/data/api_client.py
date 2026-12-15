"""Cliente de solo lectura de AODP con caché y límite compartidos en el equipo."""

import json
import logging
import re
import sqlite3
import time
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import requests

from albion_analyst.config import DATA, SETTINGS

LOG = logging.getLogger(__name__)


class APIError(RuntimeError):
    """Error de red o formato que impide completar la captura."""


@dataclass(frozen=True)
class Page:
    """Una lectura conserva su hora de recepción incluso al reutilizar la caché."""

    captured_at: str
    rows: list[dict[str, Any]]


class MarketClient:
    """Lotes acotados por la URL codificada y por el tamaño de la respuesta."""

    def __init__(self, cache_path: Path | None = None) -> None:
        self.cfg = SETTINGS["api"]
        path = cache_path or DATA / "aodp_cache.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=15)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS cache(url TEXT PRIMARY KEY, ts REAL, body BLOB);
            CREATE TABLE IF NOT EXISTS limite(id INTEGER PRIMARY KEY, proxima REAL);
            INSERT OR IGNORE INTO limite VALUES(1, 0);
        """)
        with self.db:
            self.db.execute("DELETE FROM cache WHERE ts < ?", (time.time() - self.cfg["cache_seconds"],))
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": self.cfg["user_agent"],
            "Accept-Encoding": "gzip, deflate",
            "Accept": "application/json",
        })

    def close(self) -> None:
        self.db.close()
        self.session.close()

    def _wait(self) -> None:
        # La aplicación y la tarea programada pueden coincidir. Solo se bloquea
        # la caché para reservar turno, nunca durante la espera ni durante la red.
        interval = max(1.05, self.cfg["interval_seconds"])
        while True:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                now = time.time()
                delay = self.db.execute("SELECT proxima FROM limite WHERE id=1").fetchone()[0] - now
                if delay <= 0:
                    self.db.execute("UPDATE limite SET proxima=? WHERE id=1", (now + interval,))
                    return
            time.sleep(delay)

    def _throttle(self, response: requests.Response) -> None:
        now = time.time()
        reset = response.headers.get("RateLimit-Reset", "")
        retry = response.headers.get("Retry-After", "")
        deadlines = []
        if reset.isdigit():
            deadlines.append(int(reset))
        if retry.isdigit():
            deadlines.append(now + int(retry))
        until = max(deadlines, default=now + 300) + 1
        with self.db:
            self.db.execute("UPDATE limite SET proxima=max(proxima, ?) WHERE id=1", (until,))

    @staticmethod
    def _page(ts: float, body: bytes) -> Page:
        rows = json.loads(body)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise APIError("AODP no devolvio una lista de registros.")
        return Page(datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds"), rows)

    def _get(self, url: str) -> Page:
        hit = self.db.execute(
            "SELECT ts, body FROM cache WHERE url=? AND ts>?",
            (url, time.time() - self.cfg["cache_seconds"]),
        ).fetchone()
        if hit:
            return self._page(hit[0], zlib.decompress(hit[1]))

        attempts = self.cfg["attempts"]
        reason = "sin intentos configurados"
        for attempt in range(attempts):
            self._wait()
            try:
                response = self.session.get(url, timeout=self.cfg["timeout"])
                status = response.status_code
                if status == 200:
                    ts = time.time()
                    page = self._page(ts, response.content)
                    compressed = zlib.compress(response.content, level=1)
                    with self.db:
                        self.db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (url, ts, compressed))
                    return page
                if status == 429:
                    self._throttle(response)
                elif status < 500 and status != 408:
                    raise APIError(f"AODP HTTP {status}. Revisa la consulta y la configuracion.")
                reason = f"HTTP {status}"
            except (requests.RequestException, ValueError) as exc:
                # Evitar volcar cabeceras, credenciales de proxy o el cuerpo en los logs.
                reason = type(exc).__name__
            if attempt + 1 < attempts:
                LOG.warning("AODP %s. Reintento %d de %d.", reason, attempt + 1, attempts - 1)
                time.sleep(2**attempt)
        raise APIError(f"AODP no disponible tras {attempts} intentos ({reason}).")

    def _url(self, path: str, params: dict[str, Any]) -> str:
        query = urlencode(params, quote_via=quote, safe=",")
        return f"{self.cfg['base_url'].rstrip('/')}/{path}.json?{query}"

    def gold(self, start: str, end: str) -> Page:
        """Pide una ventana temporal de oro, con fechas AAAA-MM-DD."""
        return self._get(self._url("gold", {"date": start, "end_date": end}))

    def market_pages(
        self,
        endpoint: str,
        items: list[str],
        cities: list[str],
        qualities: list[int],
        **params: Any,
    ) -> Iterator[Page]:
        """Las comas y las arrobas son literales. Los espacios cuentan como %20."""
        if endpoint not in {"prices", "history"}:
            raise ValueError("Consulta de mercado desconocida.")
        query = {"locations": ",".join(cities), "qualities": ",".join(map(str, qualities)), **params}
        limit = min(4095, self.cfg["max_url"])
        batch: list[str] = []

        def url(ids: list[str]) -> str:
            return self._url(endpoint + "/" + ",".join(ids), query)

        for item in dict.fromkeys(items):
            if not re.fullmatch(r"[A-Z0-9_@-]+", item) or len(url([item])) > limit:
                raise ValueError(f"ID no valido o URL demasiado larga para {item!r}.")
            if batch and (len(batch) >= self.cfg["batch_size"] or len(url(batch + [item])) > limit):
                yield self._get(url(batch))
                batch = []
            batch.append(item)
        if batch:
            yield self._get(url(batch))
