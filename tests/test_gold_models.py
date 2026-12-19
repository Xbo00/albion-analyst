"""Casos conocidos de retornos, empates y validación fuera de muestra."""

import numpy as np
import pandas as pd
import pytest

from albion_analyst.analytics.gold_models import BASELINES, MODELS, predict_fold, scores
from albion_analyst.config import SETTINGS


@pytest.fixture
def fold(monkeypatch: pytest.MonkeyPatch) -> tuple[pd.DataFrame, pd.DataFrame]:
    # Configuración reducida para que las pruebas no dependan del número de árboles de producción.
    config = SETTINGS["gold"]["models"]
    monkeypatch.setitem(config, "iterations", 8)
    monkeypatch.setitem(config, "min_leaf", 5)
    rng = np.random.default_rng(16)
    index = pd.date_range("2025-01-01", periods=135, freq="D", tz="UTC")
    frame = pd.DataFrame(rng.normal(0, 0.02, (135, 4)), index=index,
                         columns=["sma", "season", "retorno", "pendiente"])
    train = frame.iloc[:105].copy()
    train["y"] = train["retorno"] + 0.5 * train["pendiente"]
    train.loc[train.index[::10], "y"] = 0.0
    return train, frame.iloc[112:].copy()


def test_baselines_preservan_su_mediana_y_usan_solo_errores_previos(fold):
    train, test = fold
    results = predict_fold(train, test, 0.02)
    assert tuple(results) == BASELINES + MODELS
    for method, name in zip(BASELINES, (None, "sma", "season")):
        expected = test[name] if name else np.zeros(len(test))
        errors = train["y"] - (train[name] if name else 0)
        shifted = np.asarray(expected)[:, None] + (errors - errors.median()).to_numpy()
        np.testing.assert_allclose(results[method]["q50"], expected, atol=1e-14)
        np.testing.assert_allclose(results[method]["p"], (shifted > np.log1p(0.02)).mean(axis=1))
        np.testing.assert_allclose(results[method]["up"], (shifted > 0).mean(axis=1))
        np.testing.assert_allclose(results[method]["down"], (shifted < 0).mean(axis=1))


def test_probabilidades_y_cuantiles_coherentes_sin_normalizar_con_el_futuro(fold):
    train, test = fold
    original = train.copy()
    predicted = predict_fold(train, test.iloc[:4], 0.02)
    # Las filas posteriores cambian drásticamente la media y la escala de prueba.
    changed = test.copy()
    changed.iloc[4:] *= -100
    changed["y"] = 1.0  # Incluso si se incluye por error, esta columna nunca es una variable.
    again = predict_fold(train, changed[changed.columns[::-1]], 0.02)
    pd.testing.assert_frame_equal(train, original)
    for method, frame in predicted.items():
        pd.testing.assert_frame_equal(frame, again[method].iloc[:4], rtol=1e-10, atol=1e-13)
        assert frame.index.equals(test.index[:4])
        assert tuple(frame) == ("p", "up", "down", "q10", "q50", "q90", "mean")
        assert np.isfinite(frame.to_numpy()).all()
        assert (frame["q10"] <= frame["q50"]).all() and (frame["q50"] <= frame["q90"]).all()
        assert (frame["p"] <= frame["up"]).all()
        assert (frame[["p", "up", "down"]] >= 0).all().all()
        assert (frame["up"] + frame["down"] <= 1).all()


def test_cambiar_el_objetivo_no_cambia_la_direccion_ni_los_retornos(fold):
    train, test = fold
    low = predict_fold(train, test, 0.001)
    high = predict_fold(train, test, 0.5)
    for method, original in low.items():
        adjusted = high[method]
        pd.testing.assert_frame_equal(original.drop(columns="p"), adjusted.drop(columns="p"))
        assert (original["p"] >= adjusted["p"]).all()
    trees = low[MODELS[1]]
    for quantile, level in zip(("q10", "q50", "q90"), (0.1, 0.5, 0.9)):
        below = trees[quantile] <= np.log1p(0.001)
        assert (trees.loc[below, "p"] <= 1 - level).all()
        assert (trees.loc[~below, "p"] >= 1 - level).all()


@pytest.mark.parametrize(("simple", "probabilities"), [
    (-0.05, [0, 0, 1]), (0.0, [0, 0, 0]), (0.02, [0, 1, 0]), (0.03, [1, 1, 0]),
])
def test_una_sola_clase_y_el_objetivo_exacto_no_cuenta_como_superado(fold, simple, probabilities):
    train, test = fold
    target = np.log(1 + simple)
    out = predict_fold(train.assign(y=target), test.iloc[:1], 0.02)
    for name in MODELS:
        values = out[name].iloc[0]
        assert values[["p", "up", "down"]].to_list() == pytest.approx(probabilities)
        assert values["mean"] == pytest.approx(simple)
        assert values["q50"] == pytest.approx(target)


def test_brier_y_pinball_a_mano_y_alineacion_por_fecha():
    y = pd.Series([0.0, 0.2], index=pd.date_range("2025-02-01", periods=2, tz="UTC"))
    forecast = pd.DataFrame({
        "p": [0.25, 0.75], "q10": [-0.1, 0.1], "q50": [0, 0.15], "q90": [0.1, 0.3],
    }, index=y.index)
    result = scores(y, forecast.iloc[::-1], 0.1)
    assert result["brier"] == pytest.approx(0.25 ** 2)
    # Pérdidas por intervalo (0.01, 0, 0.01) y (0.01, 0.025, 0.01).
    assert result["pinball"] == pytest.approx(0.065 / 6)


def test_calibracion_con_extremos_empates_y_grupos_vacios(monkeypatch):
    monkeypatch.setitem(SETTINGS["gold"]["models"], "calibration_bins", 10)
    y = pd.Series(np.log([1.02, 0.98, 1.03, 1.0]))
    forecast = pd.DataFrame({"p": [0.0, 0.04, 1.0, 1.0], "q10": y, "q50": y, "q90": y})
    result = scores(y, forecast, 0.02)
    assert result["calibration"] == [
        {"count": 2, "predicted": 0.02, "observed": 0.0},
        {"count": 2, "predicted": 1.0, "observed": 0.5},
    ]
    assert result["pinball"] == 0
    assert result["brier"] == pytest.approx((0.04 ** 2 + 1) / 4)


def test_rechaza_fechas_solapadas_huecos_numericos_y_metricas_invalidas(fold):
    train, test = fold
    with pytest.raises(ValueError, match="anterior"):
        predict_fold(train, train.iloc[-1:], 0.02)
    with pytest.raises(ValueError, match="finitos"):
        predict_fold(train, test.assign(sma=np.nan), 0.02)
    with pytest.raises(ValueError, match="objetivo"):
        predict_fold(train, test, 0)
    y = pd.Series([0.01, -0.02])
    forecast = pd.DataFrame({"p": [0.5, 0.75], "q10": y, "q50": y, "q90": y})
    with pytest.raises(ValueError, match="coinciden"):
        scores(y, forecast.iloc[1:], 0.01)
    with pytest.raises(ValueError, match="cuantiles"):
        scores(y, forecast.assign(q10=0.1), 0.01)
    with pytest.raises(ValueError, match="Probabilidades"):
        scores(y, forecast.assign(p=-0.1), 0.01)
