"""Prueba las páginas contra un directorio aislado sin llamadas de red."""
from contextlib import closing
from pathlib import Path

from streamlit.testing.v1 import AppTest

from albion_analyst.config import ROOT
from albion_analyst.data import db
from albion_analyst.profile import storage


def test_app_navigation(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(storage, "ENV_FILE", tmp_path / ".env")
    app = ROOT / "src" / "albion_analyst" / "ui" / "app.py"
    page = AppTest.from_file(str(app), default_timeout=20).run()
    assert not page.exception and len(page.sidebar.radio[0].options) == 6
    for name in page.sidebar.radio[0].options[1:]:
        page.sidebar.radio[0].set_value(name).run()
        assert not page.exception and not page.error
    enable = next(btn for btn in page.button if btn.label == "Activar recolección")
    enable.click().run()
    next(btn for btn in page.button if btn.label == "Detener recolección").click().run()
    assert not page.exception
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM collector_runs").fetchone()[0] == 0
