"""Descarga histórica de oro sin consultar el mercado de objetos."""

import sqlite3

from albion_analyst.config import SETTINGS
from albion_analyst.data.backfill import ingestion, load_gold_window


def backfill_gold(conn: sqlite3.Connection, days: int = SETTINGS["gold"]["download_days"]) -> int:
    """Carga días naturales UTC incluido hoy y devuelve las horas válidas recibidas.

    Cada ventana se confirma por separado. Repetir la descarga puede actualizar
    precios sin duplicar registros. La auditoría distingue las horas procesadas
    de las filas brutas, los bordes, las repeticiones y los conflictos.
    """
    with ingestion(conn, scope=None, days=days) as run:
        for start, stop in run.windows():
            load_gold_window(conn, run, start, stop)
        return run.counts["gold_history"]
