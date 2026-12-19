"""Panel del mercado de oro de Europa y auditoría de las decisiones."""
import sqlite3
from datetime import UTC, datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from albion_analyst.analytics.backtest import Costs
from albion_analyst.analytics.gold_features import prepare, read_gold
from albion_analyst.analytics.gold_model import GOLD, analyze, commentary
from albion_analyst.analytics.gold_validation import Evidence, validate
from albion_analyst.data.api_client import APIError
from albion_analyst.data.gold import backfill_gold
from albion_analyst.profile.model import Profile
from albion_analyst.ui.status_page import _lock


@st.cache_data(show_spinner=False, ttl=1800, max_entries=6)
def _fit(frame: pd.DataFrame, horizon: int, target: float) -> Evidence:
    """Reutiliza el ajuste al variar costes. Edad, perfil y decisión se recalculan."""
    return validate(frame, horizon, target)


def _download(db: sqlite3.Connection) -> None:
    days = GOLD["download_days"]
    a, b = st.columns(2)
    full = a.button(f"Descargar {days} días de oro")
    refresh = b.button("Actualizar oro", help="Actualiza desde el último registro con dos días de solape.")
    if not (full or refresh):
        return
    lock = _lock()
    if not lock.acquire(blocking=False):
        st.warning("Ya hay una actualización en curso.")
        return
    try:
        last = db.execute("SELECT MAX(timestamp) FROM gold_history").fetchone()[0]
        if refresh and last:
            elapsed = datetime.now(UTC).date() - datetime.fromisoformat(last).date()
            days = min(days, max(3, elapsed.days + 3))
        with st.spinner("Descargando el historial de oro de Europa…"):
            count = backfill_gold(db, days)
        if count:
            st.success(f"Se procesaron {count} horas, incluidas las ya guardadas.")
        else:
            st.warning("La fuente no devolvió horas utilizables. Se conserva el historial local.")
    except (APIError, OSError, sqlite3.Error, ValueError, RuntimeError, TypeError, KeyError) as exc:
        st.error(f"Descarga incompleta ({type(exc).__name__}). Revisa la red y data/collector.log.")
    finally:
        lock.release()


def _scenario(profile: Profile) -> tuple[int, float, Costs, bool]:
    a, b = st.columns(2)
    horizon = a.number_input("Horizonte en días", 1, 365, profile.horizon_days,
                             key=f"oro_h_{profile.name}_{profile.horizon_days}")
    target = b.number_input("Subida objetivo (%)", 0.01, 100.0, float(GOLD["target_pct"]), step=0.25)
    with st.expander("Costes del oro y confirmación de tarifas"):
        st.write("Comprueba las tasas y la diferencia entre compra y venta en el juego. "
                 "La fuente pública aporta un precio por hora. Estos costes son supuestos editables.")
        base = GOLD["costs"]
        a, b, c, d = st.columns(4)
        buy = a.number_input("Tasa de compra (%)", 0.0, 99.99, base["buy_rate"] * 100.0)
        sell = b.number_input("Tasa de venta (%)", 0.0, 99.99, base["sell_rate"] * 100.0)
        spread = c.number_input("Diferencial total (%)", 0.0, 199.99, base["spread"] * 100.0)
        fee = d.number_input("Plata por orden", 0.0, value=float(base["fee"]), step=1.0)
        costs = Costs(buy / 100, sell / 100, fee, spread / 100)
        verified = st.checkbox("He comprobado estos costes en el mercado europeo",
                               key=f"oro_costes_{profile.name}_{costs}")
    return horizon, target / 100, costs, verified


def _overview(report: dict) -> None:
    quality = report["quality"]
    a, b, c, d = st.columns(4)
    a.metric("Decisión", report["action"])
    b.metric("Plata por oro", f"{report['price']:,.0f}".replace(",", " "))
    confidence = report["confidence"]
    c.metric("Confianza en la dirección", f"{confidence:.1%}" if confidence is not None else "Sin validar")
    d.metric("Calidad reciente", "Suficiente" if quality["reliable"] else "Limitada")
    dt = datetime.fromisoformat(report["as_of"])
    st.caption(f"Último dato válido · {dt:%d/%m/%Y %H:%M} UTC · hace {quality['age']:.1f} h "
               f"(máximo {quality['limit']:g} h) · cobertura de 30 días {quality['coverage']:.1%} · "
               f"{report['hours']} horas aceptadas · {report['daily_count']} cierres · "
               f"{quality['rejected']} precios locales descartados")
    if not quality["reliable"]:
        st.warning(" ".join(quality["issues"]))
    st.write(commentary(report))
    extra = [s for s in report["reasons"][1:] if s not in quality["issues"]]
    if extra:
        st.markdown("\n".join(f"- {reason}" for reason in extra))
    st.caption(f"Presupuesto según Mi perfil · {report['budget']} de plata · "
               f"margen neto exigido superior al {report['edge']:.2%} · "
               f"confianza mínima {report['confidence_threshold']:.0%}. "
               "La confianza mide la dirección del precio, no la probabilidad de ganar tras costes.")
    if report["forecast"]:
        f = report["forecast"]
        st.subheader(f"Estimación del modelo a {report['horizon']} días")
        st.write(f"Probabilidad de cerrar por encima de +{report['target']:.2%} · {f['p']:.1%}. "
                 f"Retorno medio estimado antes de costes · {f['mean']:+.2%}.")
        _quantiles(f["quantiles"])


def _quantiles(values: list[float]) -> None:
    for label, column, value in zip(("P10", "Mediana", "P90"), st.columns(3), values):
        column.metric(f"Retorno · {label}", f"{value:+.2%}")


def _history(report: dict) -> None:
    st.subheader("Frecuencias históricas")
    st.caption("Las ventanas se solapan y pueden compartir días. Estas frecuencias describen "
               "el pasado y no garantizan la evolución del oro.")
    end = report["history"]["terminal"]
    st.markdown(f"**Cerrar por encima de +{report['target']:.2%} a {report['horizon']} días**")
    if end:
        st.write(f"Se superó en el {end['p']:.1%} de {end['n']} ventanas · {end['group']}.")
        _quantiles(end["quantiles"])
    else:
        st.info("Faltan cierres comparables para estimar la distribución de retornos.")
    hit = report["history"]["passage"]
    st.markdown(f"**Tocar al menos +{report['target']:.2%} en una observación horaria**")
    if not hit:
        st.info("Faltan trayectorias completas de 14 días para estimar el tiempo hasta el objetivo.")
        return
    st.write(f"{hit['hits']} de {hit['n']} ventanas sin huecos tocaron el objetivo · {hit['group']}.")
    for col, (days, value) in zip(st.columns(4), hit["probabilities"].items()):
        col.metric("En 1 día" if days == "1" else f"En {days} días", f"{value:.1%}")
    values = [f"{v:.2f} días" if v is not None else "Sin estimar en 14 días" for v in hit["days"]]
    st.dataframe([dict(zip(("P25 del tiempo", "Mediana", "P75 del tiempo"), values))],
                 hide_index=True, width="stretch")
    st.caption("Si menos de la mitad alcanza la subida, la mediana queda fuera del seguimiento. "
               "La muestra del cierre puede incluir días sin las 24 horas necesarias para estudiar el primer toque.")


def _validation(info: dict | None) -> None:
    if info is None:
        st.info("Se necesita más historial válido para separar entrenamiento, selección y prueba.")
        return
    name = info["candidate"]
    st.subheader(f"Candidato elegido en selección · {name}")
    st.write(f"La prueba final incluye {info['test_count']} fechas. Brier mide el error de la "
             "probabilidad de superar el objetivo y pinball el de los tres cuantiles. "
             "En ambas métricas es mejor un valor menor.")
    rows = []
    for stage, table in info["metrics"].items():
        for method, result in table.items():
            rows.append({"Etapa": stage.capitalize(), "Método": method,
                         "Brier": f"{result['brier']:.7f}", "Pinball": f"{result['pinball']:.7f}"})
    st.dataframe(rows, hide_index=True, width="stretch")
    for metric in ("brier", "pinball"):
        item = info["comparison"]["prueba"][metric]
        gain = item["gain"]
        change = f"{gain:+.2%}" if gain is not None else "indefinida por referencia cero"
        st.write(f"Reducción del error {metric} en prueba frente a {item['baseline']} · {change}.")
    fig = go.Figure()
    fig.add_scatter(x=[0, 1], y=[0, 1], mode="lines", name="Calibración ideal",
                    line=dict(dash="dot", color="gray"))
    for method, result in info["metrics"]["prueba"].items():
        cal = result["calibration"]
        fig.add_scatter(x=[g["predicted"] for g in cal], y=[g["observed"] for g in cal],
                        customdata=[g["count"] for g in cal], name=method, mode="lines+markers",
                        hovertemplate="Estimación %{x:.1%}<br>Frecuencia %{y:.1%}<br>%{customdata} fechas",
                        visible=True if method == name else "legendonly")
    fig.update_xaxes(title_text="Probabilidad estimada", tickformat=".0%", range=[-0.02, 1.02])
    fig.update_yaxes(title_text="Frecuencia observada", tickformat=".0%", range=[-0.02, 1.02])
    fig.update_layout(title="Calibración en prueba", legend=dict(orientation="h", y=-0.25))
    st.plotly_chart(fig, width="stretch")
    with st.expander("Fechas y separación de cada bloque en UTC"):
        st.dataframe([{"Etapa": f["stage"], "Ejemplos de ajuste": f["train_count"],
                       "Último origen": f["last_origin"], "Último resultado conocido": f["last_label"],
                       "Primer pronóstico": f["start"], "Último pronóstico": f["end"],
                       "Evaluados": f["test_count"]} for f in info["folds"]], hide_index=True, width="stretch")


def _ci(interval: list) -> str:
    lo, hi = interval
    return "Sin estimar" if lo is None or hi is None else f"{lo:+.2%} a {hi:+.2%}"


def _backtest(report: dict) -> None:
    sim = report["simulation"]
    if not sim or not sim["periods"] or not report["budget"]:
        st.info("La simulación necesita un presupuesto positivo y períodos completos de prueba.")
        return
    st.subheader(f"Simulación experimental · {sim['periods']} períodos completos")
    st.caption("El candidato se simula aunque no haya superado las referencias. La ejecución se "
               "retrasa un día. Cada compra o venta cuenta como una operación, incluida la liquidación final.")
    if not report["verified_costs"]:
        st.warning("Los costes de esta simulación están sin confirmar.")
    strategies = {"strategy": "Candidato", "hold": "Mantener oro", "cash": "No operar"}
    rows = []
    fig = go.Figure()
    for key, label in strategies.items():
        stats = sim[key]
        rows.append({"Estrategia": label, "Retorno": f"{stats['return']:+.2%}",
                     "Caída máxima": f"{stats['drawdown']:.2%}", "Operaciones": stats["trades"],
                     "Intervalo del 95 %": _ci(stats["ci"])})
        fig.add_scatter(x=[d["date"] for d in sim["curve"]], y=[d[key] for d in sim["curve"]],
                        name=label, mode="lines")
    st.dataframe(rows, hide_index=True, width="stretch")
    st.write(f"Intervalo del 95 % de la diferencia frente a mantener oro · {_ci(sim['excess_hold_ci'])}. "
             f"Frente a no operar · {_ci(sim['excess_cash_ci'])}.")
    st.caption("Se remuestrean bloques de períodos emparejados. Si el intervalo incluye cero, "
               "los resultados son compatibles con una diferencia nula. Pocas operaciones reducen la fiabilidad.")
    fig.update_layout(yaxis_title="Valor liquidable en plata", xaxis_title="Fecha UTC",
                      hovermode="x unified", legend=dict(orientation="h"))
    st.plotly_chart(fig, width="stretch")


def render(db: sqlite3.Connection, profile: Profile) -> None:
    """Permite actualizar la serie de forma explícita y revisar todas las pruebas."""
    st.header("Panel de oro")
    st.caption("Europa · Albion Online Data Project · Horas UTC · Sin ejecución de órdenes")
    _download(db)
    now = datetime.now(UTC)
    raw = read_gold(db, now)
    if raw.empty:
        st.info("Aún no hay oro en esta base. Descarga el historial para iniciar el análisis.")
        return
    horizon, target, costs, verified = _scenario(profile)
    try:
        with st.spinner("Contrastando el oro con las referencias y simulando los costes…"):
            report = analyze(raw, profile, horizon=horizon, target=target, costs=costs,
                             verified_costs=verified, now=now, validator=_fit)
    except (ValueError, ArithmeticError) as exc:
        st.warning(f"Análisis de oro incompleto. {exc}")
        return
    _overview(report)
    trend, history, validation, backtest = st.tabs(
        ["Precio", "Objetivo y plazos", "Validación", "Simulación con costes"])
    with trend:
        price = prepare(raw, now).daily.price
        fig = go.Figure(go.Scatter(x=price.index, y=price, mode="lines", connectgaps=False,
                                   name="Precio por oro", line=dict(color="#c48b22")))
        fig.update_layout(yaxis_title="Plata por oro", xaxis_title="Cierre UTC",
                          xaxis_rangeslider_visible=True)
        st.plotly_chart(fig, width="stretch")
        st.caption("Cierres de 24 horas anclados al último dato válido. Los huecos indican días "
                   "sin suficiente cobertura o con un precio de cierre demasiado antiguo.")
    with history:
        _history(report)
    with validation:
        _validation(report["validation"])
    with backtest:
        _backtest(report)
