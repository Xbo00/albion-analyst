"""Comprobaciones del perfil, la página y el aislamiento de secretos."""
import json
from contextlib import closing
from pathlib import Path

import pytest
from dotenv import dotenv_values
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from albion_analyst.data.db import connect
from albion_analyst.profile import storage
from albion_analyst.profile.model import CATEGORIES, Profile, Skill


def test_defaults_and_partial_skills() -> None:
    p = Profile(capital=125, skills={"leather": {"specialization": 65}})
    assert p.max_risk == 125
    assert p.skills["leather"].specialization == 65
    assert p.skills["cloth"] == Skill()
    assert set(p.skills) == set(CATEGORIES)
    assert len(p.buy_cities) == 5
    assert not p.dangerous_routes and not p.black_market and not p.brecilien
    p.buy_cities.clear()
    assert len(p.sell_cities) == len(Profile().buy_cities) == 5


@pytest.mark.parametrize("data", [
    {"name": "   "}, {"capital": -1}, {"capital": 10, "max_risk": 11},
    {"skills": {"leather": {"specialization": 101}}},
    {"skills": {"cloth": {"mastery": -1}}}, {"skills": {"otra": {}}},
    {"daily_focus": 10_001}, {"session_focus": 30_001}, {"capacity_kg": float("nan")},
    {"buy_cities": []}, {"craft_cities": ["Black Market"]}, {"sell_cities": ["Madrid"]},
    {"sell_cities": ["Martlock", "Martlock"]}, {"risk_tolerance": "extremo"},
    {"min_liquidity": 1.01}, {"max_age_hours": 0}, {"horizon_days": False},
    {"premium": "sí"}, {"api_key": "prohibido"}, {"model": "sk-ant-invalida"},
])
def test_invalid_profile(data: dict) -> None:
    with pytest.raises(ValidationError):
        Profile.model_validate(data)


def test_accounts_persist_and_switch_atomically(tmp_path: Path) -> None:
    path = tmp_path / "perfiles.sqlite3"
    with closing(connect(path)) as conn:
        default = storage.get_active(conn)
        other = Profile(name="Alternativa", premium=True, mount="Buey", buy_cities=["Thetford"])
        storage.save_profile(conn, other)
        assert storage.get_active(conn) == other
        storage.save_profile(conn, Profile(name="Secundaria"), previous_name=other.name)
        assert set(storage.list_profiles(conn)) == {"Principal", "Secundaria"}
        with pytest.raises(ValueError):
            storage.save_profile(conn, default, previous_name="Secundaria")
        with pytest.raises(ValueError):
            storage.save_profile(conn, default, create_only=True)
        with pytest.raises(ValueError):
            storage.activate_profile(conn, "Ausente")
        assert storage.get_active(conn).name == "Secundaria"
        assert conn.execute("SELECT SUM(active) FROM user_profile").fetchone()[0] == 1
        storage.activate_profile(conn, default.name)
    with closing(connect(path)) as conn:
        assert storage.get_active(conn) == default
        assert storage.activate_profile(conn, "Secundaria").name == "Secundaria"


def test_json_and_invalid_imports() -> None:
    profile = Profile(name="César", model="modelo-prueba-1", skills={"bag": {"mastery": 42}})
    payload = storage.export_profile(profile)
    assert storage.import_profile(payload) == profile
    assert json.loads(payload)["name"] == "César"
    with pytest.raises(ValidationError):
        storage.import_profile(b'{"ANTHROPIC_API_KEY":"oculta"}')
    with pytest.raises(ValueError):
        storage.import_profile(b" " * (256 * 1024 + 1))
    with pytest.raises(ValueError):
        storage.import_profile(b"{}\xff")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_key_is_local_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, encoding: str
) -> None:
    dotenv = tmp_path / ".env"
    monkeypatch.setattr(storage, "ENV_FILE", dotenv)
    dotenv.write_text("ANTHROPIC_API_KEY=\nOTRA=español\n", encoding=encoding)
    assert not storage.has_api_key()
    secret = "solo-para-prueba"
    storage.update_api_key(secret)
    assert storage.has_api_key()
    assert dotenv_values(dotenv, encoding=encoding)[storage.KEY_NAME] == secret
    with closing(connect(tmp_path / "perfil.db")) as conn:
        profile = storage.get_active(conn)
        storage.save_profile(conn, profile)
        assert secret not in "\n".join(conn.iterdump())
        assert secret.encode("utf-8") not in storage.export_profile(profile)
    with pytest.raises(ValueError):
        storage.update_api_key("dato\nOTRA=cambio")
    storage.update_api_key(None)
    assert dotenv_values(dotenv, encoding=encoding) == {"OTRA": "español"}
    assert not storage.has_api_key()
    assert secret not in caplog.text


def test_profile_page_saves_and_switches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Usa la página real con base temporal y sin levantar un servidor."""
    monkeypatch.setattr(storage, "ENV_FILE", tmp_path / ".env")
    path = tmp_path / "interfaz.db"
    script = f"""
from pathlib import Path
from contextlib import closing
from albion_analyst.ui.profile_page import render
from albion_analyst.data.db import connect
with closing(connect(Path({str(path)!r}))) as conn:
    render(conn)
"""
    page = AppTest.from_string(script, default_timeout=15).run()
    assert not page.exception
    page.text_input[0].set_value("Alternativa")
    page.button[1].click().run()
    assert page.selectbox[0].value == "Alternativa"
    page.number_input[0].set_value(240_000)
    page.checkbox[0].check()
    page.button[2].click().run()
    assert not page.exception and not page.error
    with closing(connect(path)) as conn:
        active = storage.get_active(conn)
        assert active.name == "Alternativa" and active.capital == 240_000 and active.premium
    page.selectbox[0].select("Principal")
    page.button[0].click().run()
    assert not page.exception
    assert page.number_input[0].value == Profile().capital and not page.checkbox[0].value
    upload = storage.export_profile(Profile(name="Prueba", capital=1000))
    page.file_uploader[0].upload("perfil.json", upload, "application/json")
    page.button[3].click().run()
    assert page.selectbox[0].value == "Prueba" and page.number_input[0].value == 1000
    page.checkbox[5].check()
    page.button[4].click().run()
    assert page.selectbox[0].value == "Prueba" and page.number_input[0].value == Profile().capital
    page.text_input[-1].set_value("clave-de-prueba")
    page.button[5].click().run()
    assert storage.has_api_key() and not page.text_input[-1].value
    page.checkbox[-1].check()
    page.button[5].click().run()
    assert not page.exception and not storage.has_api_key()
