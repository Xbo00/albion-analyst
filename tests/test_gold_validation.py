"""Comprobaciones temporales independientes del entrenamiento de los árboles."""

import numpy as np
import pandas as pd
import pytest

from albion_analyst.analytics import gold_validation as validation
from albion_analyst.analytics.gold_models import BASELINES, MODELS


@pytest.fixture(autouse=True)
def short_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validation, "RULES", {
        "min_train": 12, "min_selection": 8, "min_test": 10,
        "test_fraction": 0.25, "fold_days": 7,
    })


def _data(horizon: int, n: int = 128) -> pd.DataFrame:
    """Genera n fechas con etiqueta y los H últimos orígenes aún sin cierre."""
    dates = pd.date_range("2024-01-01 15:00", periods=n + horizon, freq="D", tz="UTC")
    frame = pd.DataFrame({"sma": 0.0, "season": 0.0, "paso": np.arange(len(dates)), "y": 0.0},
                         index=dates)
    frame.loc[dates[-horizon:], "y"] = np.nan
    return frame


@pytest.mark.parametrize("horizon", [1, 3, 7, 14])
def test_purga_de_h_dias_entre_pliegues_y_entre_etapas(horizon: int) -> None:
    frame = _data(horizon)
    folds = validation.splits(frame, horizon)
    tested = {"selección": [], "prueba": []}
    previous = set()
    gap = pd.Timedelta(days=horizon)
    for fold in folds:
        # Ninguna etiqueta de entrenamiento conoce el cierre del primer día evaluado.
        assert fold.train[-1] + gap == fold.test[0] - pd.Timedelta(days=1)
        assert previous < set(fold.train)
        previous = set(fold.train)
        assert 1 <= len(fold.test) <= 7
        tested[fold.stage].extend(fold.test)

    assert len(folds[0].train) == 12
    assert tested["selección"] == list(frame.index[12 + horizon:96 - horizon])
    assert tested["prueba"] == list(frame.index[96:128])
    assert tested["selección"][-1] + gap < tested["prueba"][0]


def test_un_hueco_no_cuenta_como_una_fila_ni_desplaza_el_embargo() -> None:
    data = _data(3)
    empty = data.index[[16, 20, 35, 44]]
    data.loc[empty, "sma"] = np.nan
    for fold in validation.splits(data, 3):
        assert not fold.test.intersection(empty).size
        end = fold.test[0] - pd.Timedelta(days=4)
        expected = data.loc[:end].dropna().index
        assert fold.train.equals(expected)


@pytest.mark.parametrize("winner", MODELS)
def test_seleccion_congelada_antes_de_prueba_y_ajustes_sin_futuro(
    winner: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = _data(3)
    # El modelo elegido acierta durante selección y falla todos los casos finales.
    # Elegir retrospectivamente con los datos finales invertiría el resultado.
    data.loc[data.index[96:128], "y"] = 0.10
    calls = []

    def fake_fit(train: pd.DataFrame, test: pd.DataFrame, target: float) -> dict[str, pd.DataFrame]:
        assert target == 0.02 and "y" not in test
        expected = data.loc[:test.index[0] - pd.Timedelta(days=4)].dropna()
        pd.testing.assert_frame_equal(train, expected, check_freq=False)
        pd.testing.assert_frame_equal(test, data.loc[test.index].drop(columns="y"), check_freq=False)
        calls.append(test.index)
        result = {}
        for method in BASELINES + MODELS:
            p = 0.5 if method in BASELINES else float(method != winner)
            q = p * 0.1
            result[method] = pd.DataFrame({
                "p": p, "up": p, "down": 0.0, "mean": np.expm1(q),
                "q10": q, "q50": q, "q90": q,
            }, index=test.index)
        return result

    monkeypatch.setattr(validation, "predict_fold", fake_fit)
    evidence = validation.validate(data, 3, 0.02)
    report = evidence.report
    assert report["candidate"] == winner
    assert report["comparison"]["selección"]["wins"]
    assert not report["comparison"]["prueba"]["wins"]
    assert not report["wins"]
    assert report["metrics"]["prueba"][winner]["brier"] == 1
    assert evidence.predictions.index.equals(data.index[96:128])
    assert (evidence.predictions["p"] == 0).all()
    assert len(calls) == len(report["folds"]) + 1
    assert calls[-1].equals(data.index[-1:])  # Reajuste solo para la última predicción.
    assert report["refit_count"] == 127
    assert evidence.latest["p"] == 0
    for audit in report["folds"]:
        assert pd.Timestamp(audit["last_label"]) < pd.Timestamp(audit["start"])


def test_la_eleccion_exige_mejora_frente_a_la_mejor_referencia_de_cada_metrica() -> None:
    losses = {
        BASELINES[0]: {"brier": 0.10, "pinball": 0.03},
        BASELINES[1]: {"brier": 0.20, "pinball": 0.01},
        BASELINES[2]: {"brier": 0.15, "pinball": 0.02},
        MODELS[0]: {"brier": 0.03, "pinball": 0.011},
        MODELS[1]: {"brier": 0.09, "pinball": 0.009},
    }
    assert validation.choose(losses) == MODELS[1]


def test_abstencion_si_faltan_datos_antes_o_despues_de_la_purga() -> None:
    with pytest.raises(validation.TooShort, match="ejemplos completos"):
        validation.splits(_data(3, 29), 3)
    # Hay 30 etiquetas para un mínimo teórico de 12+8+10, pero dos purgas de 3 días.
    with pytest.raises(validation.TooShort, match="separación"):
        validation.splits(_data(3, 30), 3)


def test_abstencion_si_falla_el_ultimo_cierre_o_la_continuidad_en_prueba() -> None:
    data = _data(3)
    data.loc[data.index[127], "y"] = np.nan
    with pytest.raises(validation.TooShort, match="cierre"):
        validation.splits(data, 3)
    data = _data(3)
    data.loc[data.index[119], "sma"] = np.nan
    with pytest.raises(validation.TooShort, match="consecutivos"):
        validation.splits(data, 3)


def test_rechaza_fechas_duplicadas_desorden_y_horizonte_nulo() -> None:
    data = _data(3)
    for frame, horizon in ((pd.concat([data.iloc[:1], data]), 3), (data.iloc[::-1], 3), (data, 0)):
        with pytest.raises(ValueError, match="Fechas"):
            validation.splits(frame, horizon)
