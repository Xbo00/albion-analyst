"""Interacciones de la fase 3 con perfil temporal y recolector simulado."""
from contextlib import closing
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

from albion_analyst.config import ROOT
from albion_analyst.data import db
from albion_analyst.profile import storage
from albion_analyst.profile.model import Profile
from albion_analyst.ui import status_page


def _app(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(storage, "ENV_FILE", tmp_path / ".env")
    with closing(db.connect()) as conn, conn:
        storage.save_profile(conn, Profile(sell_cities=["Lymhurst", "Martlock"], max_age_hours=12))
        conn.execute("""INSERT INTO items VALUES
                     ('T4_ARMOR_LEATHER_SET1@3','Chaqueta de mercenario del iniciado',4,3,
                      'leather_armor',3.4,2048)""")
        now = datetime.now(UTC).replace(microsecond=0)
        for city, ask, bid in [("Martlock", 100, 89), ("Lymhurst", 115, 105)]:
            for day in range(1, 6):
                ts = (now - timedelta(days=day)).replace(hour=0, minute=0, second=0)
                conn.execute("INSERT INTO history_daily VALUES('T4_LEATHER',?,1,?,100,150)",
                             (city, ts.isoformat()))
            conn.execute("""INSERT INTO price_snapshots
                       (item_id,city,quality,captured_at,sell_price_min,sell_price_min_date,
                        buy_price_max,buy_price_max_date) VALUES('T4_LEATHER',?,1,?,?,?,?,?)""",
                         (city, now.isoformat(), ask, now.isoformat(), bid, now.isoformat()))
    path = ROOT / "src" / "albion_analyst" / "ui" / "app.py"
    app = AppTest.from_file(str(path), default_timeout=20).run()
    return app.sidebar.radio[0].set_value("Mercado por ciudad y objeto").run()


def test_market_tabs_disclose_costs_and_missing_rows(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    assert not app.exception and not app.error
    assert len(app.dataframe[0].value) == 8
    assert (app.dataframe[0].value["Estado venta"] == "Sin captura").sum() == 6
    assert [m.value for m in app.metric[:2]] == ["100", "105"]
    assert any("-340 de plata" in w.value for w in app.warning)
    assert app.metric[2].value == "5 / 30"
    app.radio(key="mercado-serie").set_value("Ventas horarias").run()
    assert app.metric[2].value == "0 / 720"
    app.radio(key="mercado-serie").set_value("Capturas de ofertas").run()
    assert not app.exception and len(app.get("plotly_chart")) == 1
    next(r for r in app.radio if r.label == "Consulta").set_value("Explorar una ciudad").run()
    assert "T4_LEATHER" in set(app.dataframe[0].value["ID"])
    assert not app.exception and not app.error


def test_single_item_refresh_respects_confirmed_quality(tmp_path, monkeypatch):
    fetch = Mock(return_value={"price_snapshots": 0})
    backfill = Mock(return_value={})
    monkeypatch.setattr(status_page, "collect", fetch)
    monkeypatch.setattr(status_page, "backfill", backfill)
    app = _app(tmp_path, monkeypatch)
    app.text_input(key="mercado-buscar").set_value("Chaqueta de mercenario T4.3").run()
    assert not fetch.called and not backfill.called
    key = "T4_ARMOR_LEATHER_SET1@3"
    next(s for s in app.selectbox if s.label == "Confirma el objeto").select(key).run()
    next(s for s in app.selectbox if s.label == "Calidad del objeto").select(5).run()
    assert not app.exception and not fetch.called
    next(b for b in app.button if b.label == "Actualizar este objeto").click().run()
    assert not app.exception and not app.error
    assert fetch.call_args.args[1] == [key] and fetch.call_args.kwargs["qualities"] == [5]
    assert backfill.call_args.args[1:] == (31, [key]) and backfill.call_args.kwargs["qualities"] == [5]
    assert all(m.value == "Sin oferta fiable" for m in app.metric[:2])
