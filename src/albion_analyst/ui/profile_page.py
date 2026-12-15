"""Edición de cuentas locales, preferencias y credencial opcional."""
from sqlite3 import Connection

import streamlit as st
from pydantic import ValidationError

from albion_analyst.profile import storage
from albion_analyst.profile.model import CATEGORIES, CITIES, MAX_SILVER, Profile, Skill

_LABELS = {
    "name": "nombre", "premium": "Premium", "skills": "niveles", "mastery": "maestría",
    "specialization": "especialización", "extra_efficiency": "eficiencia adicional",
    "daily_focus": "foco diario", "session_focus": "foco de sesión", "capital": "capital",
    "max_risk": "máximo por operación", "buy_cities": "ciudades de compra",
    "craft_cities": "ciudades de fabricación", "sell_cities": "ciudades de venta",
    "black_market": "Black Market", "brecilien": "Brecilien", "mount": "montura",
    "capacity_kg": "carga disponible", "dangerous_routes": "rutas peligrosas",
    "risk_tolerance": "nivel de riesgo", "horizon_days": "horizonte",
    "min_margin_pct": "margen mínimo", "min_liquidity": "liquidez mínima",
    "max_age_hours": "antigüedad máxima", "model": "modelo de Anthropic", **CATEGORIES,
}


def _refresh(message: str) -> None:
    """Recrea los formularios para que un perfil no herede los cambios de otro."""
    st.session_state["perfil_revision"] = st.session_state.get("perfil_revision", 0) + 1
    st.session_state["perfil_aviso"] = message
    st.rerun()


def _validation(exc: ValidationError) -> None:
    """Muestra el campo que falló sin imprimir su contenido ni el JSON."""
    for error in exc.errors(include_input=False, include_url=False):
        if error["type"] == "value_error":
            st.error(str(error["ctx"]["error"]))
        elif error["type"] == "json_invalid":
            st.error("El archivo no contiene un JSON válido.")
        elif error["type"] == "extra_forbidden":
            st.error("El JSON contiene un campo no admitido. Usa el formato de Exportar perfil.")
        else:
            path = " / ".join(_LABELS[p] for p in error["loc"] if p in _LABELS)
            st.error(f"Revisa el tipo, el rango y el formato de {path or 'los campos del perfil'}.")


def _accounts(conn: Connection, p: Profile, rev: int) -> None:
    names = storage.list_profiles(conn)
    left, right = st.columns(2)
    with left.form(f"seleccion-{rev}"):
        choice = st.selectbox("Perfil activo", names, index=names.index(p.name))
        if st.form_submit_button("Cambiar de perfil"):
            storage.activate_profile(conn, choice)
            _refresh("Se ha cambiado el perfil activo.")
    with right.form(f"nuevo-{rev}"):
        name = st.text_input("Nombre del nuevo perfil", max_chars=60)
        if st.form_submit_button("Crear perfil"):
            storage.save_profile(conn, Profile(name=name), create_only=True)
            _refresh("Perfil creado con valores iniciales. Revisa el capital y la carga.")


def _skills(p: Profile, rev: int) -> dict[str, dict[str, int]]:
    st.subheader("Maestría y especialización")
    st.caption(
        "Edita las celdas según el tablero de destino. Cada categoría resume varias ramas, "
        "así que el coste de foco es aproximado. Comprueba el coste del lote en la estación."
    )
    st.caption(
        "Desde T4, la fabricación usa maestría y especialización. Para refinar, indica en "
        "Especialización el nivel del tier que vas a producir. No se suma la maestría en refinado. "
        "Usa Eficiencia adicional para los puntos de otros tiers o ramas."
    )
    rows = st.data_editor(
        [{"id": key, "Categoría": label, **p.skills[key].model_dump()}
         for key, label in CATEGORIES.items()],
        key=f"niveles-{p.name}-{rev}", hide_index=True, height=330,
        disabled=["id", "Categoría"],
        column_config={
            "id": None,
            "mastery": st.column_config.NumberColumn(
                "Maestría", min_value=0, max_value=100, step=1, required=True,
                help="Nivel de la rama de fabricación, entre 0 y 100.",
            ),
            "specialization": st.column_config.NumberColumn(
                "Especialización", min_value=0, max_value=100, step=1, required=True,
                help="Nivel de la pieza o del tier de refinado que quieres evaluar.",
            ),
            "extra_efficiency": st.column_config.NumberColumn(
                "Eficiencia adicional", min_value=0, max_value=40_000, step=1, required=True,
                help="Puntos de eficiencia de foco de otras ramas o tiers. Excluye los niveles ya indicados.",
            ),
        },
    )
    return {row["id"]: {key: row[key] for key in Skill.model_fields} for row in rows}


def _edit(conn: Connection, p: Profile, rev: int) -> None:
    with st.form(f"editar-{p.name}-{rev}"):
        st.subheader("Recursos")
        a, b = st.columns(2)
        name = a.text_input("Nombre del perfil", value=p.name, max_chars=60)
        premium = b.checkbox("Tengo Premium", value=p.premium, help="Aplica el impuesto reducido de venta.")
        capital = a.number_input("Capital disponible en plata", 0, MAX_SILVER, p.capital)
        risk = b.number_input("Máximo por operación en plata", 0, MAX_SILVER, p.max_risk)
        daily = a.number_input("Foco diario disponible", 0, 10_000, p.daily_focus)
        session = b.number_input("Foco máximo por sesión", 0, 30_000, p.session_focus)
        st.caption("El cálculo usa el menor de los dos límites de foco. No suma reservas de días anteriores.")
        skills = _skills(p, rev)

        st.subheader("Ciudades y transporte")
        buy = st.multiselect("Comprar materiales", CITIES, p.buy_cities)
        craft = st.multiselect("Refinar o fabricar", CITIES, p.craft_cities)
        sell = st.multiselect("Vender", CITIES, p.sell_cities)
        a, b = st.columns(2)
        bm = a.checkbox("Vender también en Black Market", p.black_market, help="Está en Caerleon.")
        brecilien = b.checkbox("Incluir Brecilien", p.brecilien, help="Se añade a las tres listas.")
        mount = a.text_input("Montura (opcional)", p.mount, max_chars=80)
        capacity = b.number_input(
            "Carga disponible en kg", 0.01, 1_000_000.0, p.capacity_kg,
            help="Carga libre real tras equiparte. El nombre de la montura es solo informativo.",
        )
        dangerous = a.checkbox(
            "Acepto rutas peligrosas", p.dangerous_routes,
            help="Al atravesar zonas rojas o negras puedes perder toda la carga.",
        )
        levels = ["bajo", "medio", "alto"]
        tolerance = b.selectbox(
            "Nivel de riesgo aceptado", levels, index=levels.index(p.risk_tolerance),
            help="Una tolerancia menor reserva más margen ante posibles pérdidas.",
        )
        st.subheader("Preferencias del analista")
        a, b = st.columns(2)
        horizon = a.number_input("Horizonte en días", 1, 365, p.horizon_days)
        margin = b.number_input("Margen mínimo (%)", 0.0, 10_000.0, p.min_margin_pct)
        liquidity = a.number_input(
            "Liquidez mínima (0 a 1)", 0.0, 1.0, p.min_liquidity, step=0.05,
            help="1 exige que el volumen diario típico cubra el lote entero.",
        )
        age = b.number_input("Antigüedad máxima en horas", 0.01, 8760.0, p.max_age_hours)
        model = st.text_input(
            "Modelo de Anthropic (opcional)", p.model, max_chars=128,
            help="Solo el identificador del modelo. El chat se incorporará en la fase 6.",
        )
        if st.form_submit_button("Guardar", type="primary"):
            edited = Profile(
                name=name, premium=premium, skills=skills, capital=capital, max_risk=risk,
                daily_focus=daily, session_focus=session, buy_cities=buy, craft_cities=craft,
                sell_cities=sell, black_market=bm, brecilien=brecilien, mount=mount,
                capacity_kg=capacity, dangerous_routes=dangerous, risk_tolerance=tolerance,
                horizon_days=horizon, min_margin_pct=margin, min_liquidity=liquidity,
                max_age_hours=age, model=model,
            )
            storage.save_profile(conn, edited, previous_name=p.name)
            _refresh("Cambios guardados en el perfil activo.")


def _files(conn: Connection, p: Profile, rev: int) -> None:
    with st.expander("Exportar, importar o restablecer"):
        st.download_button(
            "Exportar perfil", storage.export_profile(p), "perfil.json", "application/json",
            help="Descarga la última versión guardada, sin clave de API.",
        )
        with st.form(f"importar-{rev}"):
            upload = st.file_uploader("Perfil JSON en UTF-8 (máximo 256 KiB)", type=["json"])
            replace = st.checkbox("Reemplazar el perfil del mismo nombre si existe")
            if st.form_submit_button("Importar perfil"):
                if upload is None:
                    st.error("Selecciona un archivo JSON.")
                else:
                    profile = storage.import_profile(upload.getvalue())
                    storage.save_profile(conn, profile, create_only=not replace)
                    _refresh("Perfil importado y activado. Revisa los valores antes de usarlo.")
        with st.form(f"reiniciar-{rev}"):
            reset = st.checkbox("Quiero borrar los ajustes del perfil activo y conservar su nombre.")
            if st.form_submit_button("Restablecer valores por defecto"):
                if reset:
                    storage.save_profile(conn, Profile(name=p.name))
                    _refresh("Ajustes iniciales restaurados. La clave local se conserva.")
                else:
                    st.error("Marca la casilla de confirmación para restablecer.")


def _secret(rev: int) -> None:
    with st.expander("Clave de API de Anthropic (opcional)"):
        if storage.has_api_key():
            st.caption("Clave guardada y oculta. Deja el campo en blanco para conservarla.")
        st.caption("Se guarda en .env como texto local, compartido por los perfiles. No compartas ese archivo.")
        with st.form(f"credencial-{rev}", clear_on_submit=True):
            value = st.text_input("Nueva clave", type="password", max_chars=1024)
            remove = st.checkbox("Eliminar la clave local")
            if st.form_submit_button("Actualizar clave"):
                if remove and value:
                    st.error("Elige entre guardar una clave nueva o eliminar la anterior.")
                elif remove or value:
                    storage.update_api_key(None if remove else value)
                    _refresh("Clave eliminada." if remove else "Clave guardada en .env.")


def render(conn: Connection) -> None:
    """Página Mi perfil. La selección de cuenta persiste al reiniciar."""
    st.header("Mi perfil")
    if notice := st.session_state.pop("perfil_aviso", None):
        st.success(notice)
    p = storage.get_active(conn)
    rev = st.session_state.get("perfil_revision", 0)
    st.caption("Guarda los cambios antes de cambiar de perfil, importar un archivo o salir de esta página.")
    defaults = Profile()
    if p.capital == defaults.capital or p.capacity_kg == defaults.capacity_kg:
        st.warning(
            f"Hay valores que coinciden con los iniciales. Confirma tu capital de {p.capital} "
            f"de plata, el límite de {p.max_risk} por operación y los {p.capacity_kg:g} kg "
            "de carga en Recursos y Transporte. Pulsa Guardar si modificas algún dato."
        )
    if any(skill == Skill() for skill in p.skills.values()):
        st.info("Se asume nivel 0 en las categorías sin configurar. Puedes cambiarlas en la tabla de niveles.")
    try:
        _accounts(conn, p, rev)
        _edit(conn, p, rev)
        _files(conn, p, rev)
        _secret(rev)
    except ValidationError as exc:
        _validation(exc)
    except UnicodeError:
        st.error("Comprueba que el JSON y el archivo .env se guardaron en UTF-8.")
    except OSError:
        st.error("No se pudo acceder a .env. Comprueba los permisos de la carpeta.")
    except ValueError as exc:
        st.error(str(exc))
