"""Modelos para un pliegue temporal del oro y métricas de sus pronósticos."""

import math
from typing import Any

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from albion_analyst.config import SETTINGS

BASELINES = ("Precio constante", "Media móvil de 7 días", "Estacional semanal")
MODELS = ("Regresión Ridge", "Gradiente de árboles")
_QUANTILES = np.array([0.10, 0.50, 0.90])
_QCOLS = ["q10", "q50", "q90"]
# log(1.02) y log1p(0.02) difieren en el último decimal. Un empate no es superar el objetivo.
_EPS = 8 * np.finfo(float).eps


def _threshold(target: float) -> float:
    if not math.isfinite(target) or target <= 0:
        raise ValueError("El objetivo de subida debe ser positivo y finito.")
    return math.log1p(target) + _EPS


def _forecast(
    index: pd.Index, p: np.ndarray, up: np.ndarray, down: np.ndarray,
    q: np.ndarray, mean: np.ndarray,
) -> pd.DataFrame:
    """Los cuantiles están en log-retornos. La media es el retorno simple esperado."""
    result = pd.DataFrame({
        "p": p, "up": up, "down": down,
        "q10": q[:, 0], "q50": q[:, 1], "q90": q[:, 2], "mean": mean,
    }, index=index)
    if not np.isfinite(result.to_numpy()).all():
        raise ValueError("El modelo ha producido un pronóstico no finito.")
    return result


def _empirical(
    index: pd.Index, center: np.ndarray, errors: np.ndarray, threshold: float,
    *, fixed_median: bool,
) -> pd.DataFrame:
    """Desplaza la distribución de errores del entrenamiento a cada nuevo origen."""
    if fixed_median:
        # La mediana debe seguir siendo el precio ingenuo, incluso si hubo deriva histórica.
        errors = errors - np.median(errors)
    errors = np.sort(errors)
    size = len(errors)
    p = (size - np.searchsorted(errors, threshold - center, side="right")) / size
    up = (size - np.searchsorted(errors, _EPS - center, side="right")) / size
    down = np.searchsorted(errors, -_EPS - center, side="left") / size
    q = center[:, None] + np.quantile(errors, _QUANTILES)
    # Corrección de retransformación de Duan. Solo para la esperanza se acotan las
    # dos colas al 1 % y 99 %, evitando que la exponencial amplifique un error aislado.
    lo, hi = np.quantile(errors, (0.01, 0.99))
    correction = np.log1p(np.expm1(np.clip(errors, lo, hi)).mean())
    return _forecast(index, p, up, down, q, np.expm1(center + correction))


def _trees(
    x: np.ndarray, y: np.ndarray, new: np.ndarray, index: pd.Index, threshold: float,
) -> pd.DataFrame:
    """Gradiente por histogramas con cuantiles, media y probabilidades de cierre."""
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

    cfg = SETTINGS["gold"]["models"]
    options = dict(
        max_iter=cfg["iterations"], learning_rate=cfg["learning_rate"],
        max_leaf_nodes=cfg["max_leaves"], min_samples_leaf=cfg["min_leaf"],
        random_state=cfg["seed"], early_stopping=False,
    )
    q = np.column_stack([
        HistGradientBoostingRegressor(loss="quantile", quantile=float(tau), **options)
        .fit(x, y).predict(new)
        for tau in _QUANTILES
    ])
    # Ajustar los cuantiles por separado permite cruces. Reordenarlos conserva sus valores.
    q = np.sort(np.clip(q, y.min(), y.max()), axis=1)
    simple = np.expm1(y)
    mean = HistGradientBoostingRegressor(**options).fit(x, simple).predict(new)
    mean = np.clip(mean, simple.min(), simple.max())

    def probabilities(samples: np.ndarray, labels: np.ndarray, classes: int) -> np.ndarray:
        # Si falta una clase en el entrenamiento, no se inventan casos para entrenarla.
        weights = np.zeros((len(index), classes))
        if labels.min() == labels.max():
            weights[:, labels[0]] = 1.0
        else:
            classifier = HistGradientBoostingClassifier(**options).fit(samples, labels)
            weights[:, classifier.classes_] = classifier.predict_proba(new)
        return weights

    # La clasificación cae/empata/sube no depende del objetivo elegido por el usuario.
    # Para X > 0, P(R > X) = P(R > 0) * P(R > X | R > 0).
    labels = np.select([y < -_EPS, y <= _EPS], [0, 1], default=2)
    direction = probabilities(x, labels, 3)
    down, up = direction[:, 0], direction[:, 2]
    positive = labels == 2
    exceed = np.zeros(len(index))
    if positive.any():
        event = (y[positive] > threshold).astype(int)
        exceed = up * probabilities(x[positive], event, 2)[:, 1]

    # F(0-), F(0) y F(objetivo) deben respetar los tres cuantiles estimados.
    # Por ejemplo, si q90 <= objetivo, como máximo el 10 % puede superarlo.
    cdf = np.column_stack([down, 1 - up, 1 - exceed])
    cdf = np.maximum.accumulate(cdf, axis=1)  # Absorbe diferencias de redondeo.
    limits = np.r_[0.0, _QUANTILES, 1.0]
    positions = np.column_stack([
        (q < -_EPS).sum(axis=1), (q <= _EPS).sum(axis=1), (q <= threshold).sum(axis=1),
    ])
    cdf = np.clip(cdf, limits[positions], limits[positions + 1])
    return _forecast(index, 1 - cdf[:, 2], 1 - cdf[:, 1], cdf[:, 0], q, mean)


def predict_fold(
    train: pd.DataFrame, test: pd.DataFrame, target: float,
) -> dict[str, pd.DataFrame]:
    """Ajusta únicamente con train. El llamador aplica la purga según el horizonte.

    Las columnas sma y season son log-cocientes calculados en cada fecha. Las
    predicciones no usan etiquetas ni estadísticas del bloque de prueba.
    """
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    threshold = _threshold(target)
    if train.empty or test.empty or train.index.max() >= test.index.min():
        raise ValueError("Se necesita un entrenamiento anterior al bloque de prueba.")
    if not train.index.is_unique or not test.index.is_unique:
        raise ValueError("Hay fechas duplicadas en el pliegue.")
    if not {"sma", "season", "y"} <= set(train.columns):
        raise ValueError("Faltan las referencias de precio o el retorno de entrenamiento.")
    features = train.columns.drop("y")
    if not set(features) <= set(test.columns):
        raise ValueError("Faltan variables en el bloque de prueba.")
    x = train[features].to_numpy(dtype=float)
    new = test[features].to_numpy(dtype=float)
    y = train["y"].to_numpy(dtype=float)
    if not all(np.isfinite(a).all() for a in (x, y, new)):
        raise ValueError("El pliegue contiene precios o variables no finitos.")

    result = {}
    for name, column in zip(BASELINES, (None, "sma", "season")):
        center = test[column].to_numpy(dtype=float) if column else np.zeros(len(test))
        errors = y - train[column].to_numpy(dtype=float) if column else y
        result[name] = _empirical(test.index, center, errors, threshold, fixed_median=True)

    # Desactivar la parada temprana aleatoria y limitar OpenMP/BLAS evita particiones
    # temporales inadvertidas y sobrecarga en pliegues de pocos cientos de días.
    with threadpool_limits(limits=1):
        scaler = StandardScaler().fit(x)
        design = scaler.transform(x)
        ridge = Ridge(alpha=SETTINGS["gold"]["models"]["ridge_alpha"]).fit(design, y)
        result[MODELS[0]] = _empirical(
            test.index, ridge.predict(scaler.transform(new)), y - ridge.predict(design),
            threshold, fixed_median=False,
        )
        result[MODELS[1]] = _trees(x, y, new, test.index, threshold)
    return result


def scores(y: pd.Series, forecast: pd.DataFrame, target: float) -> dict[str, Any]:
    """Evalúa por fecha. La calibración solo incluye grupos con observaciones."""
    threshold = _threshold(target)
    if y.empty or not y.index.is_unique or not forecast.index.is_unique:
        raise ValueError("Las métricas necesitan fechas únicas y observaciones.")
    if len(y) != len(forecast) or not y.index.isin(forecast.index).all():
        raise ValueError("Las fechas de evaluación y pronóstico no coinciden.")
    ordered = forecast.reindex(y.index)
    actual = y.to_numpy(dtype=float)
    p = ordered["p"].to_numpy(dtype=float)
    q = ordered[_QCOLS].to_numpy(dtype=float)
    if not all(np.isfinite(a).all() for a in (actual, p, q)):
        raise ValueError("Las métricas requieren valores finitos.")
    if (p < 0).any() or (p > 1).any() or (np.diff(q, axis=1) < 0).any():
        raise ValueError("Probabilidades fuera de rango o cuantiles cruzados.")

    event = actual > threshold
    error = actual[:, None] - q
    pinball = np.maximum(_QUANTILES * error, (_QUANTILES - 1) * error)
    bins = SETTINGS["gold"]["models"]["calibration_bins"]
    if type(bins) is not int or bins < 1:
        raise ValueError("El número de grupos de calibración debe ser un entero positivo.")
    groups = np.minimum((p * bins).astype(int), bins - 1)  # p = 1 pertenece al último.
    calibration = []
    for group in np.unique(groups):
        selected = groups == group
        calibration.append({
            "count": int(selected.sum()),
            "predicted": float(p[selected].mean()),
            "observed": float(event[selected].mean()),
        })
    return {
        "brier": float(np.mean((p - event) ** 2)),
        "pinball": float(pinball.mean()),
        "calibration": calibration,
    }
