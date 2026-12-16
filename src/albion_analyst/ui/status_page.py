"""Carga manual y programación opcional durante la vida del servidor local."""
import json
import logging
import sqlite3
from contextlib import closing
from datetime import timezone
from threading import Lock

import streamlit as st
from apscheduler.schedulers.background import BackgroundScheduler

from albion_analyst.config import SETTINGS
from albion_analyst.data.backfill import backfill
from albion_analyst.data.collector import collect, freshness
from albion_analyst.data.db import connect
from albion_analyst.game.catalog import load_catalog, resolve

LOG = logging.getLogger(__name__)
DEFAULTS = SETTINGS["collection"]


@st.cache_resource
def _lock() -> Lock:
    return Lock()


def _job(lock: Lock) -> None:
    if lock.acquire(blocking=False):
        try:
            with closing(connect()) as db:
                collect(db)
        except Exception as exc:
            LOG.error("Error en el recolector automatico (%s). Revisa collector.log.", type(exc).__name__)
        finally:
            lock.release()


@st.cache_resource
def _scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=timezone.utc)
    scheduler.start()
    return scheduler


def _schedule() -> None:
    scheduler = _scheduler()
    minutes = DEFAULTS["interval_minutes"]
    job = scheduler.get_job("captura")
    st.subheader("Recolección en segundo plano")
    st.caption(
        f"Cada {minutes} minutos, con la lista de settings.yaml. Solo funciona mientras el "
        "servidor de la aplicación permanece abierto. Cerrar la pestaña puede dejarlo activo. "
        "Evita activar a la vez el Programador de tareas."
    )
    if job:
        st.info(f"Próxima captura en UTC · {job.next_run_time:%Y-%m-%d %H:%M}")
        if st.button("Detener recolección"):
            scheduler.remove_job("captura")
            st.rerun()
    elif st.button("Activar recolección"):
        scheduler.add_job(_job, "interval", minutes=minutes, args=(_lock(),), id="captura",
                          max_instances=1, coalesce=True, replace_existing=True)
        st.rerun()


def _item_selection(db: sqlite3.Connection) -> list[str] | None:
    """No cambia la lista periódica al seleccionar un producto puntual."""
    text = st.text_input("Buscar por nombre o ID", placeholder="Chaqueta de mercenario T4.3")
    if not text.strip():
        return DEFAULTS["items"]
    candidates = resolve(db, text)
    if not candidates:
        st.warning("Sin coincidencias. Carga el catálogo o revisa el nombre y el tier.")
        return None
    names = {key: db.execute("SELECT name_es FROM items WHERE item_id=?", (key,)).fetchone()[0]
             for key in candidates}
    selected = st.selectbox("Confirma el objeto", candidates, index=None,
                            format_func=lambda key: f"{names[key]} · {key}",
                            placeholder="Elige una coincidencia")
    if not selected:
        return None
    ids = {selected}
    for row in db.execute("SELECT ingredients FROM recipes WHERE product_id=?", (selected,)):
        ids.update(json.loads(row[0]))
    st.caption("Se incluirán los ingredientes directos de todas sus recetas.")
    return sorted(ids)


def _actions(db: sqlite3.Connection, items: list[str] | None) -> None:
    days = st.number_input("Días de historial para la carga inicial", 1, 3650, 30)
    a, b = st.columns(2)
    full = a.button("Descargar historial y capturar", disabled=not items, type="primary")
    latest = b.button("Actualizar precios y últimos días", disabled=not items)
    if (full or latest) and items:
        capture_selection(db, items, days if full else None, install_catalog=True)


def capture_selection(db: sqlite3.Connection, items: list[str], days: int | None,
                      qualities: list[int] | None = None, *, install_catalog: bool = False) -> None:
    """Comparte el bloqueo y las actualizaciones manuales con la página de mercado."""
    lock = _lock()
    if not lock.acquire(blocking=False):
        st.warning("Ya hay una actualización en curso.")
        return
    try:
        with st.spinner("Consultando Europa y guardando en SQLite…"):
            if install_catalog and not db.execute("SELECT 1 FROM recipes LIMIT 1").fetchone():
                load_catalog(db)
            if days is not None:
                backfill(db, days, items, qualities=qualities)
            result = collect(db, items, qualities=qualities)
        st.success(f"Captura terminada. Filas de precios procesadas · {result['price_snapshots']}")
    except Exception as exc:
        st.error(f"Actualización incompleta ({type(exc).__name__}). Comprueba la red, el catálogo "
                 "y data/collector.log. Las páginas ya guardadas se conservan.")
    finally:
        st.cache_data.clear()
        lock.release()


def render(db: sqlite3.Connection, age: float | None = None) -> None:
    """Muestra cobertura real y el estado de cada lado del mercado."""
    st.header("Estado y calidad de los datos")
    st.caption("Europa · Datos colaborativos · Todas las fechas en UTC")
    st.subheader("Actualizar datos")
    st.write("Deja vacío el buscador para descargar la selección de settings.yaml. "
             "La primera carga también instala el catálogo si falta.")
    if st.button("Descargar o renovar catálogo de objetos"):
        try:
            with st.spinner("Actualizando las traducciones y recetas de ao-bin-dumps…"):
                count = load_catalog(db, refresh=True)
            st.success(f"Catálogo cargado · {count} objetos")
            st.cache_data.clear()
        except Exception as exc:
            st.error(f"No se pudo renovar el catálogo ({type(exc).__name__}). Prueba con scripts/catalog.py.")
    items = _item_selection(db)
    if items:
        with st.expander(f"Selección de esta consulta · {len(items)} objetos"):
            st.write(", ".join(items))
    _actions(db, items)
    _schedule()
    st.subheader("Cobertura local")
    coverage = []
    for table, field, label in [
        ("price_snapshots", "captured_at", "Capturas"),
        ("history_daily", "timestamp", "Historial diario"),
        ("history_hourly", "timestamp", "Historial horario"),
        ("gold_history", "timestamp", "Oro"),
    ]:
        n, first, last = db.execute(f"SELECT COUNT(*), MIN({field}), MAX({field}) FROM {table}").fetchone()
        coverage.append({"Serie": label, "Filas": n, "Desde UTC": first, "Hasta UTC": last})
    st.dataframe(coverage, hide_index=True, width="stretch")
    st.caption("Las fechas extremas no garantizan continuidad. El día actual está incompleto.")
    if items:
        hours = age if age is not None else DEFAULTS["fresh_hours"]
        rows = freshness(db, items=items, max_age_hours=hours)
        st.subheader(f"Antigüedad por oferta · máximo {hours:g} h")
        st.caption("Este informe mide solo la edad de las ofertas. Una captura nueva puede contener datos antiguos. "
                   "En Mercado por ciudad y objeto puedes ver también las anomalías y el contraste histórico.")
        labels = ["Objeto", "Ciudad", "Calidad", "Venta mínima", "Fecha venta UTC",
                  "Compra máxima", "Fecha compra UTC"]
        st.dataframe([dict(zip(labels, row.values())) for row in rows], hide_index=True, width="stretch")
    with st.expander("Últimas ejecuciones"):
        rows = db.execute("SELECT kind, started_at, finished_at, status FROM collector_runs ORDER BY id DESC LIMIT 10")
        st.dataframe([{"Tarea": r[0], "Inicio UTC": r[1], "Fin UTC": r[2], "Estado": r[3]} for r in rows],
                     hide_index=True, width="stretch")
