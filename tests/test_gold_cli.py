"""Comandos de oro sin red, datos ni credenciales del jugador."""
import json
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from albion_analyst.analytics import gold_cli
from albion_analyst.profile.model import Profile


@pytest.fixture
def local(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Reemplaza la lectura de la base y deja una serie corta para comprobar la abstención."""
    profile = Profile(name="Perfil privado", horizon_days=3)
    raw = pd.Series(5000.0, index=pd.date_range("2024-01-01", periods=48, freq="h", tz="UTC"))
    monkeypatch.setattr(gold_cli, "DATA", tmp_path)
    monkeypatch.setattr(gold_cli, "connect", Mock())
    monkeypatch.setattr(gold_cli, "get_active", Mock(return_value=profile))
    monkeypatch.setattr(gold_cli, "read_gold", Mock(return_value=raw))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "credencial-de-prueba")
    return tmp_path / "gold_report.json"


def test_short_history_defaults(local: Path, capsys: pytest.CaptureFixture) -> None:
    assert gold_cli.cli(backtest=False, argv=[]) == 0
    content = local.read_text(encoding="utf-8")
    report = json.loads(content)
    assert report["horizon"] == 3
    assert report["target"] == gold_cli.SETTINGS["gold"]["target_pct"] / 100
    assert report["validation"] is report["simulation"] is None
    assert report["action"] == "ESPERAR" and report["reasons"]
    output = capsys.readouterr().out
    assert output.isascii() and "ESPERAR" in output and "Calidad limitada" in output
    assert "2024-01-02" in output and "UTC" in output
    assert "Perfil privado" not in content + output
    assert "credencial-de-prueba" not in content + output


def test_train_and_backtest_recompute(local: Path, monkeypatch: pytest.MonkeyPatch,
                                      capsys: pytest.CaptureFixture) -> None:
    metric = {"brier": 0.25, "pinball": 0.1, "calibration": [{"count": 10}]}
    account = {"return": 0.0, "drawdown": 0.0, "trades": 0, "ci": [None, None]}
    analysis = Mock(return_value={
        "as_of": "2025-01-02T10:00:00+00:00", "price": 5100, "target": 0.025, "horizon": 14,
        "quality": {"age": 1.0, "coverage": 0.99, "reliable": True},
        "action": "ESPERAR", "reasons": ["Muestra mínima."],
        "validation": {"wins": False, "candidate": "Regresión", "folds": [{"test_count": 10}],
                       "metrics": {"prueba": {"Regresión": metric}}},
        "simulation": {"strategy": account, "hold": account, "cash": account,
                       "excess_hold_ci": [None, None], "periods": 1},
    })
    monkeypatch.setattr(gold_cli, "analyze", analysis)
    for mode, line in ((False, "Brier 0.250000"), (True, "Mantener oro")):
        local.write_text("Informe obsoleto", encoding="utf-8")
        assert gold_cli.cli(backtest=mode, argv=["--horizon", "14", "--target-pct", "2.5"]) == 0
        args, kwargs = analysis.call_args
        assert args[1].name == "Perfil privado"
        assert kwargs["horizon"] == 14 and kwargs["target"] == 0.025
        assert kwargs["now"] == gold_cli.read_gold.call_args.args[1]
        content = local.read_text(encoding="utf-8")
        assert "Regresión" in content
        report = json.loads(content)
        assert report["validation"]["metrics"]["prueba"]["Regresión"] == metric
        assert report["validation"]["folds"] == [{"test_count": 10}]
        assert report["simulation"]["strategy"] == account
        assert report["generated_at"].endswith("+00:00")
        output = capsys.readouterr().out
        assert output.isascii() and line in output and "Muestra minima." in output
    assert analysis.call_count == 2
    assert gold_cli.connect.return_value.close.call_count == 2


@pytest.mark.parametrize("flag,value", [
    ("--horizon", "0"), ("--horizon", "366"), ("--target-pct", "nan"),
    ("--target-pct", "0"), ("--target-pct", "101"),
])
def test_invalid_arguments(local: Path, flag: str, value: str) -> None:
    with pytest.raises(SystemExit) as exc:
        gold_cli.cli(backtest=False, argv=[flag, value])
    assert exc.value.code == 2 and not local.exists()
    gold_cli.connect.assert_not_called()


def test_no_data_and_invalid_profile(local: Path, capsys: pytest.CaptureFixture) -> None:
    gold_cli.read_gold.return_value = pd.Series(dtype=float)
    assert gold_cli.cli(backtest=True, argv=[]) == 1
    assert "backfill.py --gold-only" in capsys.readouterr().err
    gold_cli.get_active.side_effect = ValueError("campo privado")
    assert gold_cli.cli(backtest=False, argv=[]) == 1
    assert "campo privado" not in capsys.readouterr().err
    assert not local.exists()


def test_invalid_json_preserves_previous_report(local: Path) -> None:
    local.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        gold_cli._save({"price": float("nan")}, local)
    assert local.read_text(encoding="utf-8") == "{}"
    assert list(local.parent.iterdir()) == [local]
