"""Mercados europeos, consulta puntual por calidad e inspección de series locales."""
import sqlite3
from datetime import UTC, datetime

import streamlit as st

from albion_analyst.analytics.market import (
    HistorySeries, best_prices, history_series, liquidity, price_captures, relative_spread, watched_items,
)
from albion_analyst.config import SETTINGS
from albion_analyst.game.catalog import resolve
from albion_analyst.game.crafting_math import sale
from albion_analyst.game.quotes import MarketRow, Side, market_rows
from albion_analyst.profile.model import Profile
from albion_analyst.ui.market_charts import history_chart, snapshots_chart
from albion_analyst.ui.status_page import capture_selection

CITIES: list[str] = SETTINGS["cities"]
QUALITY: dict[int, str] = SETTINGS["economy"]["qualities"]
RISK = SETTINGS["economy"]["risk"]


def _version(db: sqlite3.Connection) -> tuple:
    """Identifica la base local y las actualizaciones terminadas, incluidas las externas."""
    filename = db.execute("PRAGMA database_list").fetchone()[2]
    run = db.execute("SELECT MAX(id) FROM collector_runs WHERE finished_at IS NOT NULL").fetchone()[0]
    return filename, run


@st.cache_data(ttl=30, max_entries=12, show_spinner=False)
def _load_rows(_db: sqlite3.Connection, version: tuple, item: str | None,
               quality: int, max_hours: float) -> tuple[datetime, list[MarketRow]]:
    now = datetime.now(UTC)
    return now, market_rows(_db, item, quality, max_hours, now=now)


def _age(side: Side) -> str:
    if side.age_hours is None or side.age_hours < 0:
        return "fecha sin validar"
    if side.age_hours < 1:
        return f"{int(side.age_hours * 60)} min"
    return f"{side.age_hours:.1f} h".replace(".", ",")


def _date(value: str | None) -> str:
    """Muestra la hora de la fuente por separado de la de descarga."""
    if not value:
        return "Sin fecha"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return "Fecha no válida"
    if dt.tzinfo:
        dt = dt.astimezone(UTC)
    return f"{dt:%d/%m/%Y %H:%M} UTC"


def _amount(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _item(db: sqlite3.Connection, watched: dict[str, str]) -> str | None:
    query = st.text_input("Buscar por nombre o ID", placeholder="Chaqueta de mercenario T4.3",
                          key="mercado-buscar").strip()
    if not query:
        if not watched:
            st.info("Carga el catálogo en Estado y calidad de los datos para buscar por nombre.")
            return None
        keys = list(watched)
        initial = keys.index("T4_LEATHER") if "T4_LEATHER" in keys else 0
        return st.selectbox("Objeto en seguimiento o consulta anterior", keys, index=initial,
                            format_func=lambda key: f"{watched[key]} · {key}" if watched[key] else key)
    matches = [query.upper()] if query.upper() in watched else resolve(db, query, limit=40)
    if not matches:
        st.warning("No hay coincidencias. Comprueba el tier y el encantamiento, o descarga el catálogo "
                   "en Estado y calidad de los datos. Elige la calidad en su propio selector.")
        return None
    if len(matches) == 1 and query.upper() == matches[0]:
        return matches[0]
    names = {key: db.execute("SELECT name_es FROM items WHERE item_id=?", (key,)).fetchone()[0]
             for key in matches}
    return st.selectbox("Confirma el objeto", matches, index=None, key="mercado-confirmar-" + query,
                        format_func=lambda key: f"{names[key]} · {key}",
                        placeholder="Elige la coincidencia y comprueba el ID")


def _summary(rows: list[MarketRow], p: Profile, units: int) -> None:
    usual = st.checkbox("Limitar los destacados a mis ciudades de compra y venta", value=True)
    buy, sell = best_prices(rows, p if usual else None)
    a, b = st.columns(2)
    for col, title, row, attr in (
        (a, "Comprar al mínimo de venta", buy, "ask"),
        (b, "Vender a la compra máxima", sell, "bid"),
    ):
        if row is None:
            col.metric(title, "Sin oferta fiable")
            continue
        side = getattr(row, attr)
        col.metric(f"{title} · {row.city}", _amount(side.price))
        col.caption(f"Fiable según filtros · {_age(side)} · {_date(side.observed)}")
    st.caption("Precios brutos por unidad. Los destacados excluyen ofertas dudosas. "
               "Consulta Transporte para valorar la carga, los límites del perfil y el riesgo de la ruta.")
    if buy is not None and sell is not None and buy.city != sell.city:
        revenue = sale(sell.bid.price, units, p.premium, listed=False)
        purchase = buy.ask.price * units
        balance = revenue.net - purchase
        message = (f"Para {_amount(units)} unidades, comprar en {buy.city} costaría {_amount(purchase)} de plata. "
                   f"La venta directa en {sell.city} ingresaría {_amount(revenue.gross)} menos {_amount(revenue.tax)} "
                   f"de impuesto. Saldo antes del transporte · **{_amount(balance)} de plata**.")
        if balance <= 0:
            st.warning(message)
        else:
            st.info(message)
        if purchase > p.max_risk:
            st.warning("El importe de la compra supera el máximo por operación de tu perfil.")
        st.caption("Cálculo hipotético con una sola ejecución. El precio y la cantidad disponible "
                   "pueden haber cambiado. No se garantiza que ambas ofertas coincidan en el tiempo.")
    if sell is not None:
        index = liquidity(sell, units)
        if index is not None and index < p.min_liquidity:
            st.warning("En la ciudad que más paga, el volumen diario típico no alcanza el índice "
                       "de liquidez mínimo de tu perfil para este lote.")
    if any(r and r.city in [*RISK["dangerous"], "Black Market"] for r in (buy, sell)):
        st.warning("Algún precio destacado puede requerir una ruta peligrosa o un acceso variable.")


def _record(row: MarketRow | None, units: int) -> dict:
    """La tabla conserva las dos observaciones aunque alguna quede descartada."""
    if row is None:
        return {"Venta mínima": None, "Estado venta": "Sin captura", "Compra máxima": None,
                "Estado compra": "Sin captura"}
    spread = relative_spread(row)
    index = liquidity(row, units)
    return {
        "Venta mínima": row.ask.price, "Estado venta": row.ask.status,
        "Compra máxima": row.bid.price, "Estado compra": row.bid.status,
        "Diferencia (%)": None if spread is None else round(spread, 2),
        "Volumen diario típico": row.daily_volume, "Liquidez": None if index is None else round(index, 3),
        "Edad venta (h)": None if row.ask.age_hours is None else round(row.ask.age_hours, 2),
        "Edad compra (h)": None if row.bid.age_hours is None else round(row.bid.age_hours, 2),
        "Mediana de precio": row.median_price, "Días válidos": row.days,
        "Último día válido": row.last_day, "Venta UTC": row.ask.observed,
        "Compra UTC": row.bid.observed, "Captura UTC": row.captured_at,
    }


def _comparison(rows: list[MarketRow], item: str, units: int) -> None:
    cities = {r.city: r for r in rows if r.item_id == item}
    st.dataframe([{"Ciudad": city, **_record(cities.get(city), units)} for city in CITIES],
                 hide_index=True, width="stretch")
    st.caption("Un dato ausente se deja vacío. La diferencia es (venta mínima − compra máxima) / "
               "venta mínima si ambas son fiables. Liquidez = volumen diario típico / lote, con máximo 1. "
               "Black Market solo se considera destino de venta.")


def _overview(rows: list[MarketRow], city: str, names: dict[str, str], units: int) -> None:
    observed = {r.item_id: r for r in rows if r.city == city}
    st.subheader(f"Seguimiento en {city}")
    st.caption("Lista del recolector y consultas anteriores. Un objeto puede tener historial en otra "
               "calidad o ciudad y seguir sin captura en esta selección.")
    st.dataframe([{"Objeto": name or ident, "ID": ident, **_record(observed.get(ident), units)}
                  for ident, name in names.items()], hide_index=True, width="stretch")


def _inspection(row: MarketRow | None) -> None:
    if row is None:
        st.info("Aún no hay capturas para esta combinación. Puedes consultar el historial disponible.")
        return
    st.caption(f"Captura local · {_date(row.captured_at)} · Días válidos para contrastar precios "
               f"{row.days}/{RISK['history_days']} · Último día válido · {row.last_day or 'sin dato'}")
    for col, label, side in zip(st.columns(2), ("Venta mínima", "Compra máxima"), (row.ask, row.bid)):
        col.markdown(f"**{label} · {side.status}**")
        if side.observed:
            col.caption(f"{_date(side.observed)} · {_age(side)}")
        if side.status in {"Atípica", "Cruce", "Fecha dudosa", "Antigua"}:
            col.warning(side.reason)
        else:
            col.write(side.reason)


def _history_detail(series: HistorySeries) -> list[dict]:
    records = []
    for ts, point in reversed(series.slots):
        if point is None:
            reason = "En curso, sin dato" if ts == series.slots[-1][0] else "Sin dato"
        else:
            reason = point.reason or "Dentro de los límites"
        records.append({
            "Inicio UTC": ts.isoformat(), "Precio original": point.price if point else None,
            "Precio acotado": point.clean_price if point else None,
            "Volumen original": point.volume if point else None,
            "Volumen acotado": point.clean_volume if point else None, "Control": reason,
        })
    return records


def _charts(db: sqlite3.Connection, item: str, city: str, quality: int, days: int, now: datetime) -> None:
    view = st.radio("Serie", ["Ventas diarias", "Ventas horarias", "Capturas de ofertas"],
                    horizontal=True, key="mercado-serie")
    if view == "Capturas de ofertas":
        rows = price_captures(db, item, city, quality, days, now=now)
        fig = snapshots_chart(rows)
        st.caption("Se muestran observaciones originales de las capturas del intervalo. Una misma orden "
                   "puede reaparecer sin cambios y su fecha real puede ser anterior a la ventana.")
        if fig.data:
            st.plotly_chart(fig, width="stretch")
        else:
            st.info("Sin ofertas fechadas para esta selección.")
        if rows:
            with st.expander("Comprobar las últimas capturas"):
                st.dataframe([{"Captura UTC": r["captured_at"], "Venta mínima": r["sell_price_min"],
                               "Venta UTC": r["sell_price_min_date"], "Compra máxima": r["buy_price_max"],
                               "Compra UTC": r["buy_price_max_date"]} for r in reversed(rows[-250:])],
                             hide_index=True, width="stretch")
        return

    hours = 24 if view == "Ventas diarias" else 1
    series = history_series(db, item, city, quality, hours, days, now=now)
    a, b, c = st.columns(3)
    a.metric("Cobertura en días cerrados" if hours == 24 else "Cobertura en horas cerradas",
             f"{series.observed} / {series.closed}")
    b.metric("Intervalos sin observación", str(series.closed - series.observed))
    c.metric("Precios atípicos", str(series.outliers))
    if series.last_complete:
        st.caption(f"Último intervalo cerrado observado · {series.last_complete:%Y-%m-%d %H:%M} UTC")
    if not series.observed and series.slots[-1][1] is None:
        st.info("No hay ventas observadas en este intervalo. Prueba otra frecuencia o descarga el historial.")
        return
    if not series.observed:
        st.info("Solo se recibió el intervalo en curso. Activa los valores originales para consultarlo.")
    if series.observed < series.closed:
        st.warning("Faltan intervalos. Los huecos no equivalen a volumen cero. La cobertura horaria "
                   "y la diaria pueden ser diferentes.")
    raw = st.checkbox("Ver valores originales e intervalo en curso", key="mercado-bruto")
    figure = history_chart(series.slots, hours, raw)
    if figure.data:
        st.plotly_chart(figure, width="stretch")
    st.caption("El precio es la media de ventas del intervalo. La serie depurada limita valores extremos "
               "y omite el intervalo en curso. Los importes originales permanecen en la base.")
    with st.expander("Inspeccionar precios, volúmenes y motivos del ajuste"):
        st.dataframe(_history_detail(series), hide_index=True, width="stretch")


def render(db: sqlite3.Connection, profile: Profile) -> None:
    """Permite comparar un objeto en todos los mercados o consultar el catálogo seguido de una ciudad."""
    st.header("Mercado por ciudad y objeto")
    st.caption(f"Europa · Plata por unidad · Horarios UTC · Antigüedad admitida por "
               f"{profile.name} hasta {profile.max_age_hours:g} h")
    names = watched_items(db)
    if not db.execute("SELECT 1 FROM items LIMIT 1").fetchone():
        st.info("Puedes consultar los ID en seguimiento. Para buscar por nombre, descarga el catálogo "
                "en Estado y calidad de los datos.")
    overview = st.radio("Consulta", ["Comparar ciudades", "Explorar una ciudad"],
                        horizontal=True) == "Explorar una ciudad"
    first, second = st.columns(2)
    with first:
        item = _item(db, names)
    with second:
        default = profile.sell_cities[0]
        city = st.selectbox("Ciudad en detalle", CITIES, index=CITIES.index(default))
        quality = st.selectbox("Calidad del objeto", list(QUALITY),
                               format_func=lambda q: f"{q} · {QUALITY[q]}")
    if not item:
        return
    left, middle, right = st.columns(3)
    units = left.number_input("Unidades para medir liquidez", 1, 1_000_000, 100)
    days = middle.selectbox("Días de historial", [7, 14, 30, 90], index=2)
    right.write("Consulta puntual")
    if right.button("Actualizar este objeto", type="primary",
                    help="Descarga el intervalo y la calidad elegidos en los ocho mercados."):
        # Incluir hoy, aunque la cobertura de la gráfica cuente solo intervalos cerrados.
        capture_selection(db, [item], days + 1, [quality])
    now, rows = _load_rows(db, _version(db), None if overview else item,
                           quality, profile.max_age_hours)
    selected = [r for r in rows if r.item_id == item]
    st.caption(f"Consulta local · {now:%Y-%m-%d %H:%M:%S} UTC · La actualización puntual no cambia "
               "el seguimiento automático. La caché de la API puede reutilizar la captura anterior.")
    if overview:
        _overview(rows, city, names, units)
    else:
        _summary(selected, profile, units)
        _comparison(selected, item, units)

    st.subheader(f"{city} · {item} · {QUALITY[quality]}")
    _inspection(next((r for r in selected if r.city == city), None))
    _charts(db, item, city, quality, days, now)
    with st.expander("Cómo se comprueba la calidad"):
        q = SETTINGS["quality"]
        st.write(f"El contraste usa hasta {RISK['history_days']} días cerrados y exige "
                 f"{max(q['min_samples'], RISK['min_days'])} días válidos. El último debe estar a "
                 f"{RISK['max_gap_days']} días o menos y se admiten hasta {q['max_inner_gap_days']} "
                 "días vacíos seguidos entre precios. Cada lado conserva su fecha de observación.")
        st.write("Se comparan los precios con una banda basada en la mediana y la desviación absoluta "
                 "mediana de los logaritmos. Una oferta atípica queda fuera de los destacados y el "
                 "optimizador. Una compra igual o superior a la venta invalida ambos lados si los dos "
                 "eran utilizables. Una oferta fiable sigue sujeta a cambios y a la cantidad disponible.")
