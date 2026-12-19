"""Orquesta referencias, validación, simulación y abstención del analista de oro."""
import math
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from albion_analyst.analytics.backtest import Costs, signal, simulate
from albion_analyst.analytics.gold_features import GoldSeries, features, historical_outlook, prepare
from albion_analyst.analytics.gold_validation import Evidence, TooShort, validate
from albion_analyst.config import SETTINGS
from albion_analyst.profile.model import Profile

GOLD = SETTINGS["gold"]
RULES = GOLD["decision"]


def _optional(value: float) -> float | None:
    return float(value) if math.isfinite(value) else None


def _quality(series: GoldSeries, profile: Profile) -> dict:
    limit = min(profile.max_age_hours, RULES["max_age_hours"])
    issues = []
    if series.age_hours > limit:
        issues.append(f"La última cotización válida supera las {limit:g} horas admitidas.")
    if series.last_rejected:
        issues.append("Se rechazó la cotización más reciente por falta de fiabilidad.")
    if series.coverage < RULES["min_coverage"]:
        issues.append("Cobertura horaria insuficiente en los últimos 30 días.")
    if series.daily.price.tail(22).count() < 22:
        issues.append("Faltan cierres válidos para medir el régimen actual.")
    return {"limit": limit, "age": series.age_hours, "coverage": series.coverage,
            "rejected": series.rejected, "issues": issues, "reliable": not issues}


def blocking_reasons(validation: dict, simulation: dict, verified_costs: bool) -> list[str]:
    """La prueba final no se usa para escoger un modelo alternativo."""
    reasons = []
    if not validation["wins"]:
        reasons.append("Sin ventaja demostrada. El candidato no superó las referencias en ambas "
                       "métricas durante la selección y la prueba final.")
    if simulation["periods"] < RULES["min_periods"]:
        reasons.append("Hay pocos períodos completos para evaluar la estrategia.")
    if simulation["strategy"]["trades"] < RULES["min_trades"]:
        reasons.append("Se ejecutaron muy pocas operaciones para respaldar la señal.")
    for key, name in (("excess_cash_ci", "no operar"), ("excess_hold_ci", "mantener oro")):
        lower, upper = simulation[key]
        if (lower is None or upper is None or not math.isfinite(lower)
                or not math.isfinite(upper) or not 0 < lower <= upper):
            reasons.append(f"El intervalo del 95 % no acredita una mejora frente a {name}.")
    if not verified_costs:
        reasons.append("Los costes son supuestos. Comprueba las tarifas y el diferencial en el juego.")
    return reasons


def analyze(raw: pd.Series, profile: Profile, *, horizon: int | None = None,
            target: float | None = None, costs: Costs | None = None, verified_costs: bool = False,
            now: datetime | None = None, validator: Callable[..., Evidence] = validate) -> dict[str, Any]:
    """Genera un informe JSON sin nombres de cuenta ni claves. Tasas en tanto por uno."""
    horizon = profile.horizon_days if horizon is None else horizon
    target = GOLD["target_pct"] / 100 if target is None else target
    if not 0 < target <= 1:
        raise ValueError("El objetivo debe ser mayor que cero y como máximo del 100 %.")
    costs = costs or Costs(**GOLD["costs"])
    budget = min(profile.capital, profile.max_risk)
    edge = max(profile.min_margin_pct / 100, RULES["min_edge"])
    data = prepare(raw, now)
    frame = features(data.daily, horizon)
    price = float(data.hourly.iloc[-1])
    history = historical_outlook(data, frame, horizon, target)
    quality = _quality(data, profile)
    reasons = list(quality["issues"])
    report = {
        "as_of": data.hourly.index[-1].isoformat(), "first": data.hourly.index[0].isoformat(),
        "price": price, "quality": quality, "horizon": horizon, "target": target,
        "regime": history["regime"], "history": history, "daily_count": int(data.daily.price.count()),
        "hours": int(data.hourly.count()), "return7": _optional(np.expm1(frame.ret7.iloc[-1])),
        "vol7": _optional(frame.vol7.iloc[-1]), "costs": asdict(costs), "verified_costs": verified_costs,
        "budget": budget, "edge": edge, "confidence_threshold": RULES["confidence"],
        "action": "ESPERAR", "confidence": None, "reasons": reasons, "net": None,
        "forecast": None, "validation": None, "simulation": None,
    }
    try:
        evidence = validator(frame, horizon, target)
    except TooShort as exc:
        reasons.append(str(exc))
        return report
    predictions = evidence.predictions
    # El simulador recibe exclusivamente la prueba final y sus precios de liquidación.
    prices = data.daily.price.loc[predictions.index[0]:predictions.index[-1] + pd.Timedelta(days=horizon)]
    simulation = simulate(prices, predictions, horizon, budget, costs, edge, RULES["confidence"],
                          samples=GOLD["validation"]["bootstrap_samples"], seed=GOLD["models"]["seed"])
    validation = evidence.report
    report.update(validation=validation, simulation=simulation)
    reasons.extend(blocking_reasons(validation, simulation, verified_costs))
    if not validation["wins"] or not quality["reliable"]:
        return report
    estimate = evidence.latest
    direction = signal(price, budget, estimate["mean"], estimate["up"], estimate["down"],
                       costs, edge, RULES["confidence"])
    report["forecast"] = {
        "p": float(estimate["p"]), "mean": float(estimate["mean"]),
        "quantiles": [math.expm1(estimate[k]) for k in ("q10", "q50", "q90")],
    }
    report["confidence"] = direction["confidence"]
    report["net"] = direction["net"]
    if not reasons:
        report["action"] = direction["action"]
    if direction["action"] == "ESPERAR" or report["action"] != "ESPERAR":
        reasons.append(direction["reason"])
    return report


def commentary(report: dict) -> str:
    """Resumen escrito calculado con datos del informe, sin intervención de un LLM."""
    parts = [f"El oro está en {report['price']:,.0f} de plata por unidad.".replace(",", " ")]
    if report["return7"] is not None and report["vol7"] is not None:
        parts.append(f"En siete días ha variado un {report['return7']:+.2%}. "
                     f"La volatilidad diaria de esa semana ha sido del {report['vol7']:.2%}.")
    parts.append(f"Régimen observado · {report['regime']}.")
    if not report["quality"]["reliable"]:
        parts.append("La cobertura o la antigüedad limitan lo que podemos concluir.")
    if report["action"] == "ESPERAR":
        parts.append(f"Para un horizonte de {report['horizon']} días prefiero esperar. "
                     + report["reasons"][0])
    else:
        parts.append(f"A {report['horizon']} días la ventaja estimada del escenario tras costes es "
                     f"{report['net']:.2%}. " + report["reasons"][0])
    parts.append("Una horquilla mayor o un cambio brusco de precio pueden alterar el resultado.")
    return " ".join(parts)
