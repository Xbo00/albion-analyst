"""Conexiones independientes por hilo y migraciones transaccionales."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from albion_analyst.config import DATA


def utc_now() -> str:
    """Fecha canónica ordenable como texto en SQLite."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path | None = None) -> sqlite3.Connection:
    """El llamador cierra la conexión. Un bloque with solo confirma la transacción."""
    target = path or DATA / "albion.sqlite3"
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            raise RuntimeError("Esquema más reciente que esta aplicación.")
        if version == 0:
            sql = Path(__file__).with_name("001_initial.sql").read_text(encoding="utf-8")
            conn.executescript(sql)
        return conn
    except Exception:
        conn.close()
        raise
