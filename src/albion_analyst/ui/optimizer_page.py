"""Comparación y auditoría de cada propuesta con los precios observados."""
import sqlite3

import plotly.graph_objects as go
import streamlit as st

from albion_analyst.game.catalog import resolve
from albion_analyst.game.crafting_math import RULES, return_rate
from albion_analyst.game.optimizer import Comparison, Options, Plan, optimize
from albion_analyst.profile.model import Profile

PROCESSES = {
    "craft": "Fabricar", "refine": "Refinar", "upgrade": "Mejorar", "transport": "Transportar",
}
FAMILIES = {
    "leather": "Cuero y piel", "cloth": "Tela y fibra", "metalbar": "Metal y mineral",
    "planks": "Madera y tablones", "stoneblock": "Piedra y bloques",
}


def _number(value: float | None) -> str:
    if value is None:
        return "No aplica"
    return f"{value:,.2f}".replace(",", " ").replace(".", ",")


def _process(plan: Plan) -> str:
    base, dot, variant = plan.recipe.kind.partition(".")
    return PROCESSES[base] + (" roca ." + variant if dot else "")


def _route(plan: Plan) -> str:
    return " → ".join(c for c in (plan.origin, plan.factory, plan.destination) if c)


def _label(plan: Plan) -> str:
    return f"{_process(plan)} · {plan.recipe.item} · {_route(plan)}"


def _details(plan: Plan, profile: Profile) -> None:
    st.subheader(plan.name)
    st.write(f"{plan.quantity} unidades · {_label(plan)}")
    if plan.issues:
        st.warning("Descartada. " + ". ".join(plan.issues) + ".")
    if plan.danger:
        st.warning("Trayecto potencialmente peligroso o de acceso variable. Puedes perder la carga entera.")
    if plan.age_hours > profile.max_age_hours / 2:
        st.warning("Alguna oferta ya supera la mitad de la antigüedad admitida. Verifica los precios.")
    cols = st.columns(3)
    cols[0].metric("Desembolso", _number(plan.upfront))
    cols[1].metric("Beneficio neto esperado", _number(plan.net))
    cols[2].metric("Beneficio ajustado", _number(plan.adjusted))
    st.caption("El desembolso incluye la compra completa, la estación y la publicación. "
               "El retorno se valora como inventario a precio de compra, no como plata cobrada.")
    if plan.cash_change < 0:
        st.warning(f"Tras vender el producto tendrás {_number(-plan.cash_change)} menos de plata. "
                   "Para recuperar el valor de los materiales devueltos tendrás que reutilizarlos "
                   "o venderlos con posibles costes adicionales.")
    st.markdown("#### Precios de referencia · calidad normal")
    rows = []
    for ident, quote in [*plan.inputs.items(), (plan.recipe.item, plan.output)]:
        is_sale = len(rows) == len(plan.inputs)
        count = plan.quantity if is_sale else plan.batches * plan.recipe.ingredients[ident]
        rows.append({
            "Uso": "Salida" if is_sale else "Entrada", "Objeto": ident,
            "Ciudad": plan.destination if is_sale else plan.origin,
            "Referencia": "Compra máxima" if is_sale and not plan.listed else "Venta mínima",
            "Unidades": count, "Precio": quote.price, "Importe": count * quote.price,
            "Observación UTC": quote.observed, "Edad (h)": round(quote.age_hours, 2),
            "Mediana de precios medios": quote.median_price, "Días observados": quote.days,
            "Último día UTC": quote.last_day,
        })
    st.dataframe(rows, hide_index=True, width="stretch")
    if plan.recipe.kind not in {"upgrade", "transport"}:
        st.write(
            f"{plan.batches} ejecuciones de {plan.recipe.units} unidades. "
            f"Bono de producción {plan.bonus:.1%} y retorno esperado {return_rate(plan.bonus):.2%}. "
            f"Valor interno unitario {_number(plan.item_value)}. "
            f"Tarifa {_number(plan.station_rate)} por 100 de nutrición."
        )
        st.caption(
            f"Foco base por ejecución · {plan.recipe.base_focus:g}. Eficiencia aplicada · {plan.efficiency}. "
            f"Foco usado · {plan.focus}. El valor por categoría es aproximado. Compruébalo en la estación."
        )
    else:
        st.caption("Esta operación no usa foco ni genera retorno de recursos.")
    breakdown = [
        ("Ingreso bruto", plan.revenue.gross),
        ("Impuesto de venta", -plan.revenue.tax), ("Publicación de la orden", -plan.revenue.listing),
        ("Ingreso neto de venta", plan.revenue.net), ("Compra completa", -plan.materials),
        ("Estación", -plan.station), ("Variación de plata al vender", plan.cash_change),
        ("Retorno esperado en materiales", plan.returned), ("Beneficio neto esperado", plan.net),
        ("Descuento por liquidez", -max(0, plan.net) * (1 - (plan.liquidity or 0))),
        ("Reserva por riesgo de ruta", -plan.risk_reserve),
        ("Descuento por antigüedad", -plan.age_reserve), ("Beneficio ajustado", plan.adjusted),
    ]
    left, right = st.columns(2)
    left.dataframe([{"Concepto": k, "Plata": round(v, 2)} for k, v in breakdown],
                   hide_index=True, width="stretch", height=495)
    with right:
        st.markdown("#### Si baja el precio de venta")
        values = [round(x, 2) for x in (plan.net, plan.down5, plan.down10)]
        fig = go.Figure(go.Bar(
            x=["Observado", "−5 %", "−10 %"], y=values,
            marker_color=["#126a5c" if x >= 0 else "#b54431" for x in values],
            text=values, textposition="auto", hovertemplate="%{y:,.2f} de plata<extra></extra>",
        ))
        fig.update_layout(height=250, margin=dict(t=10, b=10, l=0, r=0), yaxis_title="Beneficio neto")
        st.plotly_chart(fig, width="stretch", key=f"sensibilidad-{bool(plan.issues)}")
        st.caption("Mismo lote con impuestos recalculados. Estos escenarios no predicen el precio.")
        st.write(f"Margen sobre coste · {plan.margin_pct:.2f} %")
        st.write(f"Volumen típico diario · {_number(plan.output.daily_volume)} unidades")
        st.write(f"Índice de liquidez · {_number(plan.liquidity)}")
    st.write(
        f"Carga máxima {_number(plan.peak_kg)} kg de {_number(profile.capacity_kg)} kg. "
        f"Peso sumado en trayectos {_number(plan.kg)} kg. Tiempo activo supuesto {_number(plan.minutes)} min."
    )
    st.caption(
        f"Beneficio por hora activa · {_number(plan.per_hour)} | "
        f"Por foco gastado · {_number(plan.per_focus)} | Por kg transportado · {_number(plan.per_kg)}"
    )


def _table(plans: list[Plan], profile: Profile, label: str) -> None:
    st.dataframe([{
        "Proceso": _process(p), "Objeto": p.recipe.item, "Cantidad": p.quantity, "Comprar": p.origin,
        "Producir": p.factory or "—", "Vender": p.destination, "Ajustado": round(p.adjusted, 2),
        "Cambio en plata": p.cash_change, "Neto con retorno": round(p.net, 2), "Margen (%)": round(p.margin_pct, 1),
        "Foco": p.focus, "Liquidez": p.liquidity, "Edad máx. (h)": round(p.age_hours, 1),
        "Ruta": "Revisar peligro" if p.danger else "Sin alerta",
        "Evaluación": " · ".join(p.issues) if p.issues else "Cumple los filtros",
    } for p in plans], hide_index=True, width="stretch")
    position = st.selectbox(label, range(len(plans)), format_func=lambda i: _label(plans[i]))
    _details(plans[position], profile)


@st.cache_data(ttl=45, max_entries=16, show_spinner=False)
def _compare(_db: sqlite3.Connection, version: tuple, payload: str, opt: Options) -> Comparison:
    return optimize(_db, Profile.model_validate_json(payload), opt)


def render(db: sqlite3.Connection, p: Profile, transport: bool = False) -> None:
    """Una misma valoración para la comparación general y para rutas concretas."""
    st.header("Transporte entre ciudades" if transport else "Optimizador de producción")
    if not db.execute("SELECT 1 FROM recipes LIMIT 1").fetchone() or not db.execute(
        "SELECT 1 FROM price_snapshots LIMIT 1"
    ).fetchone():
        st.info("En Estado y calidad de los datos pulsa Descargar historial y capturar para empezar.")
        return
    st.caption(f"Perfil {p.name} · {'Con' if p.premium else 'Sin'} Premium · "
               f"Máximo {p.max_risk} de plata · {p.capacity_kg:g} kg · Datos de hasta {p.max_age_hours:g} h")
    if p == Profile(name=p.name):
        st.warning("El capital, los niveles y la carga son de ejemplo. Puedes cambiarlos en Mi perfil.")
    st.write("Compara lotes de calidad normal. Se compran todos los materiales en una ciudad. "
             "La propuesta supone que se ejecuta todo el lote al precio observado.")
    a, b, c = st.columns(3)
    budget = a.number_input("Presupuesto de la operación", 0, p.max_risk, p.max_risk, key=f"pres-{p.name}-{p.max_risk}")
    units = b.number_input("Máximo de unidades a vender", 1, 1_000_000, 100)
    family = c.selectbox("Material", [None, *FAMILIES], format_func=lambda k: FAMILIES.get(k, "Todos"))
    a, b = st.columns(2)
    listed = a.selectbox("Forma de venta", [False, True],
                         format_func=lambda x: "Orden propia al mínimo" if x else "Directa a la compra máxima")
    process = "transport" if transport else b.selectbox(
        "Proceso", [None, *PROCESSES], format_func=lambda k: PROCESSES.get(k, "Comparar todos")
    )
    if listed:
        st.info("La venta puede tardar o no ejecutarse. Black Market solo se compara como venta directa.")
    item = None
    text = st.text_input("Filtrar por producto final o ID", placeholder="Ejemplo · cuero refinado T5")
    if text.strip():
        ids = resolve(db, text)
        if not ids:
            st.warning("No hay coincidencias. Revisa el nombre y el tier.")
            return
        item = st.selectbox("Confirma el producto", ids, index=None, placeholder="Selecciona un ID")
        if not item:
            return

    with st.expander("Ciudades, duración, foco y tarifas", expanded=transport):
        extra = ["Brecilien"] if p.brecilien else []
        end = p.sell_cities + extra + (["Black Market"] if p.black_market else [])
        a, b = st.columns(2)
        origin = a.selectbox("Origen", [None, *p.buy_cities, *extra], format_func=lambda x: x or "Todos los del perfil")
        destination = b.selectbox("Destino", [None, *end], format_func=lambda x: x or "Todos los del perfil")
        work = a.number_input("Minutos de gestión por lote", 0.1, 1440.0, float(RULES["work_minutes"]))
        trip = b.number_input("Minutos por trayecto", 0.1, 1440.0, float(RULES["trip_minutes"]))
        focus_mode, rates = "both", {}
        if not transport:
            focus_mode = st.selectbox("Foco al fabricar y refinar", ["both", "yes", "no"], format_func={
                "both": "Comparar con y sin foco", "yes": "Solo con foco", "no": "Sin foco",
            }.get)
            st.caption("Tarifa de estación en plata por 100 de nutrición. Usa la que veas en cada ciudad.")
            columns = st.columns(3)
            for i, city in enumerate(p.craft_cities + extra):
                rates[city] = columns[i % 3].number_input(city, 0.0, 100_000.0, float(RULES["station"]["default_rate"]))
    if not transport:
        st.caption(f"Foco disponible · {min(p.daily_focus, p.session_focus)}. Las categorías sin configurar "
                   "usan nivel 0. Revisa las tarifas de ejemplo y los tiempos antes de decidir.")
    opt = Options(budget=budget, max_units=units, family=family, item_id=item, process=process,
                  origin=origin, destination=destination, mode="transport" if transport else "all",
                  listed=listed, station_rates=rates, work_minutes=work, trip_minutes=trip, focus_mode=focus_mode)
    version = (db.execute("PRAGMA database_list").fetchone()[2],
               db.execute("SELECT MAX(id) FROM collector_runs WHERE finished_at IS NOT NULL").fetchone()[0],
               db.execute("SELECT COUNT(*) FROM recipes").fetchone()[0])
    result = _compare(db, version, p.model_dump_json(), opt)
    st.subheader("Mejores alternativas")
    st.caption("Hasta diez resultados por beneficio ajustado. Se conserva la mejor ruta por producto y "
               "proceso. La liquidez compara ventas observadas con el tamaño del lote. "
               "Los descuentos son criterios prudenciales, no probabilidades de pérdida.")
    if any(plan.cash_change < 0 for plan in result.top):
        st.warning("Hay lotes que consumen plata aunque aumente el valor del inventario. "
                   "Comprueba la columna Cambio en plata.")
    if result.top:
        _table(result.top, p, "Ver desglose de la alternativa")
    else:
        st.info("No hay opciones con ventaja suficiente y datos contrastados para estos filtros. "
                "Si falta el objeto, actualiza su historial y sus precios en Estado y calidad de los datos.")
    if result.alternatives:
        with st.expander("Ver ejemplos descartados y sus motivos"):
            _table(result.alternatives, p, "Examinar un descarte")
    with st.expander("Controles de calidad y descartes"):
        st.write("Referencias evaluadas en toda la base")
        for reason, count in result.observations.items():
            st.write(f"{reason} · {count}")
        st.write("Combinaciones descartadas durante la comparación")
        for reason, count in result.excluded.items():
            st.write(f"{reason} · {count}")
        st.caption("La antigüedad se mide desde la observación original. Las ofertas sin contraste "
                   "histórico solo aparecen en los ejemplos descartados. Caché máxima de 45 segundos.")
