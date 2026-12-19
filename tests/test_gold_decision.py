"""Decisión de oro con históricos sintéticos y evidencia controlada."""
import json
import math

import pandas as pd
import pytest

from albion_analyst.analytics import gold_model
from albion_analyst.analytics.backtest import Costs
from albion_analyst.analytics.gold_validation import Evidence
from albion_analyst.profile.model import Profile


def _hours(days: int) -> pd.Series:
    dates = pd.date_range("2025-01-01", periods=24 * days, freq="h", tz="UTC")
    return pd.Series(100.0, index=dates, name="price")


def _analyze(monkeypatch: pytest.MonkeyPatch, *, raw: pd.Series | None = None,
             mean: float = 0.1, probability: float = 0.8, verified: bool = True,
             wins: bool = True, simulation: dict | None = None, delay: float = 0,
             **preferences) -> dict:
    """Aísla los vetos de la decisión sin entrenar ni sustituir la señal económica."""
    raw = _hours(120) if raw is None else raw
    settings = dict(name="Cuenta privada", mount="Montura privada", horizon_days=3,
                    max_risk=10_000, capital=50_000, min_margin_pct=1.0)
    profile = Profile(**(settings | preferences))
    costs = Costs(buy_rate=0, sell_rate=0, fee=1, spread=0.02)
    latest = {
        "p": 0.45 if mean > 0 else 0.15, "mean": mean,
        "up": probability if mean > 0 else 1 - probability,
        "down": probability if mean < 0 else 1 - probability,
        "q10": math.log1p(-0.15), "q50": math.log1p(0.01 if mean > 0 else -0.01),
        "q90": math.log1p(0.15),
    }

    def validator(frame: pd.DataFrame, horizon: int, target: float) -> Evidence:
        assert horizon == profile.horizon_days and target == 0.03
        # La prueba final termina en el último origen con etiqueta observable.
        holdout = frame.index[-(72 + horizon):-horizon]
        predictions = pd.DataFrame(latest, index=holdout)
        return Evidence({"wins": wins}, predictions, latest)

    def simulate(prices: pd.Series, forecast: pd.DataFrame, horizon: int, budget: float,
                 scenario: Costs, edge: float, confidence: float, **kwargs) -> dict:
        assert prices.index[0] == forecast.index[0]
        assert prices.index[-1] == forecast.index[-1] + pd.Timedelta(days=horizon)
        assert horizon == profile.horizon_days and budget == profile.max_risk
        assert scenario == costs and confidence == gold_model.RULES["confidence"]
        assert edge == max(profile.min_margin_pct / 100, gold_model.RULES["min_edge"])
        return {
            "periods": 23, "strategy": {"trades": 8},
            "excess_cash_ci": [0.01, 0.05], "excess_hold_ci": [0.02, 0.04],
        } | (simulation or {})

    monkeypatch.setattr(gold_model, "simulate", simulate)
    report = gold_model.analyze(
        raw, profile, target=0.03, verified_costs=verified, costs=costs,
        now=raw.index[-1] + pd.Timedelta(hours=delay), validator=validator,
    )
    serialized = json.dumps(report, allow_nan=False)
    assert profile.name not in serialized and profile.mount not in serialized
    assert report["reasons"] and report["target"] == 0.03
    return report


@pytest.mark.parametrize(("mean", "action", "net"), [
    # 99 unidades. Compra a 101 y venta a 108,90 o venta a 99 y recompra a 90,90.
    (0.10, "COMPRAR", (99 * 7.90 - 2) / 10_000),
    (-0.10, "VENDER", (99 * 8.10 - 2) / 10_000),
])
def test_senal_neta_con_evidencia_y_costes_confirmados(
    monkeypatch: pytest.MonkeyPatch, mean: float, action: str, net: float,
) -> None:
    report = _analyze(monkeypatch, mean=mean)
    assert report["quality"]["reliable"] and report["action"] == action
    assert report["budget"] == 10_000 and report["horizon"] == 3
    assert report["net"] == pytest.approx(net)
    # La confianza direccional es distinta de la probabilidad de superar el objetivo.
    assert report["confidence"] == 0.8
    assert report["forecast"]["p"] == (0.45 if mean > 0 else 0.15)
    assert report["forecast"]["quantiles"] == pytest.approx(
        [-0.15, 0.01 if mean > 0 else -0.01, 0.15]
    )
    summary = gold_model.commentary(report)
    assert f"{net:.2%}" in summary
    if action == "VENDER":
        assert "ya tienes oro" in summary


def test_sin_ventaja_no_publica_la_prevision_del_candidato(monkeypatch: pytest.MonkeyPatch) -> None:
    report = _analyze(monkeypatch, wins=False)
    assert report["action"] == "ESPERAR"
    assert report["forecast"] is report["confidence"] is report["net"] is None
    assert "Sin ventaja demostrada" in gold_model.commentary(report)


@pytest.mark.parametrize(("changes", "reason"), [
    ({"verified": False}, "costes"),
    ({"simulation": {"periods": 19}}, "períodos"),
    ({"simulation": {"strategy": {"trades": 5}}}, "operaciones"),
    ({"simulation": {"excess_cash_ci": [0, 0.2]}}, "no operar"),
    ({"simulation": {"excess_hold_ci": [-0.01, 0.2]}}, "mantener oro"),
    ({"simulation": {"excess_hold_ci": [None, None]}}, "mantener oro"),
    ({"probability": 0.5}, "confianza"),
    ({"min_margin_pct": 8}, "mínimo"),
    ({"max_risk": 100}, "presupuesto"),
])
def test_cada_veto_basta_para_esperar(
    monkeypatch: pytest.MonkeyPatch, changes: dict, reason: str,
) -> None:
    report = _analyze(monkeypatch, **changes)
    assert report["quality"]["reliable"] and report["validation"]["wins"]
    assert report["action"] == "ESPERAR"
    assert len(report["reasons"]) == 1 and reason in report["reasons"][0]


def test_perfil_y_minimos_del_sistema(monkeypatch: pytest.MonkeyPatch) -> None:
    report = _analyze(monkeypatch, max_age_hours=1, delay=1.5, min_margin_pct=0)
    assert report["action"] == "ESPERAR" and report["forecast"] is None
    assert report["quality"]["age"] == 1.5 and report["quality"]["limit"] == 1
    assert report["edge"] == gold_model.RULES["min_edge"]
    assert _analyze(monkeypatch, delay=1.5)["action"] == "COMPRAR"
    assert _analyze(monkeypatch, max_age_hours=24, delay=7)["action"] == "ESPERAR"


def test_baja_cobertura_o_ultimo_precio_rechazado_impiden_operar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _hours(120)
    # Cada día tiene un cierre utilizable, pero solo se observan 21 de las 24 horas.
    sparse = raw[raw.index.hour >= 3]
    report = _analyze(monkeypatch, raw=sparse)
    assert report["quality"]["coverage"] == 21 / 24
    assert report["action"] == "ESPERAR" and report["forecast"] is None
    raw.iloc[-1] = 100_000
    report = _analyze(monkeypatch, raw=raw)
    assert report["quality"]["rejected"] == 1 and report["price"] == 100
    assert report["as_of"] == raw.index[-2].isoformat()
    assert report["action"] == "ESPERAR" and report["forecast"] is None


def test_historial_corto_con_validador_real_se_abstiene_y_admite_json() -> None:
    raw = _hours(4)
    report = gold_model.analyze(raw, Profile(), now=raw.index[-1], verified_costs=True)
    assert report["action"] == "ESPERAR"
    assert report["validation"] is report["simulation"] is report["forecast"] is None
    assert report["vol7"] is report["return7"] is None
    assert any("ejemplos completos" in reason for reason in report["reasons"])
    assert "esperar" in gold_model.commentary(report)
    assert json.loads(json.dumps(report, allow_nan=False)) == report


@pytest.mark.parametrize("bad_ci", [[math.nan, 0.1], [0.02, math.inf], [0.01, None], [0.03, 0.01]])
def test_intervalo_invalido_no_acredita_una_ventaja(bad_ci: list) -> None:
    sim = {"periods": 30, "strategy": {"trades": 10},
           "excess_cash_ci": bad_ci, "excess_hold_ci": [0.01, 0.02]}
    reasons = gold_model.blocking_reasons({"wins": True}, sim, True)
    assert len(reasons) == 1 and "no operar" in reasons[0]
