"""Prueba del panel de oro con SQLite temporal, datos sintéticos y red simulada."""
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from albion_analyst.config import ROOT, SETTINGS
from albion_analyst.data import db
from albion_analyst.profile import storage
from albion_analyst.ui import gold_page


def test_gold_page_download_validation_and_cost_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(storage, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setitem(SETTINGS["gold"]["models"], "iterations", 3)
    calls = []

    def download(conn: sqlite3.Connection, days: int) -> int:
        calls.append(days)
        # El primer intento solo recibe una hora. En el segundo se completa la serie.
        n = 1 if len(calls) == 1 else 24 * 470
        last = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        with conn:
            conn.executemany("INSERT OR REPLACE INTO gold_history VALUES(?, ?)",
                             [((last - timedelta(hours=i)).isoformat(), 5000 + i % 215) for i in range(n)])
        return n

    monkeypatch.setattr(gold_page, "backfill_gold", download)
    app = ROOT / "src" / "albion_analyst" / "ui" / "app.py"
    page = AppTest.from_file(str(app), default_timeout=45).run()
    page.sidebar.radio[0].set_value("Panel de oro").run()
    assert not calls and not page.exception and not page.error
    assert "Aún no hay oro" in page.info[0].value
    page.button[0].click().run()
    assert not page.exception and not page.error
    assert page.metric[0].value == "ESPERAR" and page.metric[3].value == "Limitada"
    assert len(page.get("plotly_chart")) == 1
    page.button[0].click().run()
    assert not page.exception and not page.error
    assert len(page.get("plotly_chart")) == 3 and len(page.tabs) == 4
    assert page.metric[0].value == "ESPERAR" and page.metric[3].value == "Suficiente"
    page.checkbox[0].check().run()
    assert page.checkbox[0].value
    page.number_input[-1].set_value(12.0).run()
    assert not page.checkbox[0].value
    page.button[1].click().run()
    assert not page.exception and not page.error
    assert calls[:2] == [SETTINGS["gold"]["download_days"]] * 2
    assert 3 <= calls[-1] <= 4 and len(calls) == 3
    gold_page._fit.clear()
