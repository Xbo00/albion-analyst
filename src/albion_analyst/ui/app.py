"""Punto de entrada para Streamlit en Windows."""
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from albion_analyst.data.db import connect
from albion_analyst.profile.storage import get_active
from albion_analyst.ui import market_page, optimizer_page, profile_page, status_page


def main() -> None:
    st.set_page_config(page_title="Albion · Europa", layout="wide")
    with closing(connect()) as db:
        st.sidebar.title("Albion · Europa")
        st.sidebar.caption("Mercado colaborativo en plata")
        p = get_active(db)
        sections = ["Mi perfil", "Panel de oro", "Mercado por ciudad y objeto", "Optimizador de producción",
                    "Transporte entre ciudades", "Estado y calidad de los datos"]
        section = st.sidebar.radio("Secciones", sections)
        st.sidebar.divider()
        st.sidebar.text(f"Perfil activo · {p.name}")
        st.sidebar.caption("Precios en plata · Horarios UTC · Solo lectura del mercado")
        if section == "Mi perfil":
            profile_page.render(db)
        elif section == "Panel de oro":
            from albion_analyst.ui import gold_page
            gold_page.render(db, p)
        elif section == "Mercado por ciudad y objeto":
            market_page.render(db, p)
        elif section == "Estado y calidad de los datos":
            status_page.render(db, p.max_age_hours)
        else:
            optimizer_page.render(db, p, transport=section == "Transporte entre ciudades")


if __name__ == "__main__":
    try:
        main()
    except (sqlite3.Error, OSError, ValueError, RuntimeError) as exc:
        st.error(f"No se pudo abrir la aplicación ({type(exc).__name__}). "
                 "Revisa los permisos de data, el perfil y la configuración.")
