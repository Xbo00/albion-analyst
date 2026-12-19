"""Validación walk-forward con elección de candidato anterior a la prueba final."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from albion_analyst.analytics.gold_models import BASELINES, MODELS, predict_fold, scores
from albion_analyst.config import SETTINGS

RULES = SETTINGS["gold"]["validation"]


class TooShort(ValueError):
    """El análisis debe abstenerse por falta de ejemplos o de continuidad."""


@dataclass(frozen=True)
class Fold:
    train: pd.DatetimeIndex
    test: pd.DatetimeIndex
    stage: str


@dataclass(frozen=True)
class Evidence:
    report: dict
    predictions: pd.DataFrame
    latest: dict


def splits(data: pd.DataFrame, horizon: int) -> list[Fold]:
    """Reserva la cola continua. Purga H orígenes antes de cada bloque y entre etapas."""
    if horizon < 1 or not data.index.is_monotonic_increasing or not data.index.is_unique:
        raise ValueError("Fechas u horizonte incorrectos en la validación.")
    dates = data.dropna().index
    gap = pd.Timedelta(days=horizon)
    n_train = RULES["min_train"]
    if len(dates) < n_train + RULES["min_selection"] + RULES["min_test"]:
        raise TooShort(f"Solo hay {len(dates)} ejemplos completos. Faltan datos para validar y probar.")
    if dates[-1] + gap != data.index[-1]:
        raise TooShort("Falta algún cierre en el tramo más reciente del horizonte.")
    discontinuities = np.flatnonzero((dates[1:] - dates[:-1]) != pd.Timedelta(days=1))
    continuous = len(dates) - (int(discontinuities[-1]) + 1 if len(discontinuities) else 0)
    n_test = min(continuous, max(RULES["min_test"], int(len(dates) * RULES["test_fraction"])))
    if n_test < RULES["min_test"]:
        raise TooShort("No hay suficientes días consecutivos al final para una simulación sin huecos.")
    final = dates[-n_test:]
    selection = dates[(dates > dates[n_train - 1] + gap) & (dates + gap < final[0])]
    if len(selection) < RULES["min_selection"]:
        raise TooShort("La separación temporal deja pocos ejemplos para elegir un modelo.")
    folds = []
    step = RULES["fold_days"]
    for stage, group in (("selección", selection), ("prueba", final)):
        for start in range(0, len(group), step):
            test = group[start:start + step]
            train = dates[dates + gap < test[0]]
            folds.append(Fold(train, test, stage))
    return folds


def _comparison(metrics: dict, method: str) -> dict:
    """Reducción positiva de pérdida frente a la mejor referencia de cada métrica."""
    result = {}
    for key in ("pinball", "brier"):
        name = min(BASELINES, key=lambda base: metrics[base][key])
        reference = metrics[name][key]
        diff = reference - metrics[method][key]
        result[key] = {"baseline": name, "difference": diff,
                       "gain": diff / reference if reference > 0 else None}
    result["wins"] = all(result[key]["difference"] > 0 for key in ("pinball", "brier"))
    return result


def choose(metrics: dict) -> str:
    """Maximiza la peor mejora relativa en selección. No recibe métricas finales."""
    def criterion(method: str) -> float:
        compared = _comparison(metrics, method)
        return min(compared[k]["gain"] if compared[k]["gain"] is not None
                   else compared[k]["difference"] for k in ("brier", "pinball"))
    return max(MODELS, key=criterion)


def validate(data: pd.DataFrame, horizon: int, target: float) -> Evidence:
    """Obtiene predicciones fuera de muestra y reentrena para la última fecha."""
    folds = splits(data, horizon)
    audit = []
    metrics = {}
    candidate = None
    for stage in ("selección", "prueba"):
        collected = {name: [] for name in (*BASELINES, *MODELS)}
        for fold in (part for part in folds if part.stage == stage):
            train = data.loc[fold.train]
            test = data.loc[fold.test].drop(columns="y")
            prediction = predict_fold(train, test, target)
            for name in collected:
                collected[name].append(prediction[name])
            audit.append({"stage": stage, "train_count": len(train), "test_count": len(test),
                          "last_origin": train.index[-1].isoformat(),
                          "last_label": (train.index[-1] + pd.Timedelta(days=horizon)).isoformat(),
                          "start": test.index[0].isoformat(), "end": test.index[-1].isoformat()})
        predictions = {name: pd.concat(frames) for name, frames in collected.items()}
        metrics[stage] = {
            name: scores(data.loc[forecasts.index, "y"], forecasts, target)
            for name, forecasts in predictions.items()
        }
        if stage == "selección":
            candidate = choose(metrics[stage])

    comparison = {stage: _comparison(values, candidate) for stage, values in metrics.items()}
    last = data.iloc[[-1]].drop(columns="y")
    if last.isna().any().any():
        raise TooShort("Hay huecos recientes. No se puede calcular una previsión actual.")
    eligible = data.loc[data.index + pd.Timedelta(days=horizon) < last.index[0]].dropna()
    latest = predict_fold(eligible, last, target)[candidate].iloc[0].to_dict()
    report = {"metrics": metrics, "comparison": comparison, "folds": audit,
              "candidate": candidate, "wins": all(x["wins"] for x in comparison.values()),
              "test_count": len(predictions[candidate]), "refit_count": len(eligible)}
    return Evidence(report, predictions[candidate], latest)
