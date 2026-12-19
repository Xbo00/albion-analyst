"""Comprobaciones con precios horarios de oro sintéticos y cortes UTC fijos."""
import sqlite3
from contextlib import closing
from datetime import timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from albion_analyst.analytics.gold_features import (
    features, historical_outlook, prepare, read_gold, regimes,
)


def _hours(days: int, price: float = 100.0) -> pd.Series:
    dates = pd.date_range("2025-01-01", periods=24 * days, freq="h", tz="UTC")
    return pd.Series(price, index=dates, name="price")


def _history(raw: pd.Series) -> dict:
    series = prepare(raw, now=raw.index[-1])
    return historical_outlook(series, features(series.daily, 7), 7, 0.02)


def test_lectura_utc_respeta_corte_y_no_rellena_huecos():
    raw = _hours(2)
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE gold_history(timestamp TEXT, price INTEGER)")
        conn.executemany("INSERT INTO gold_history VALUES(?, ?)",
                         [(raw.index[i].isoformat(), 100 + i) for i in [3, 0, 2]])
        cut = raw.index[2].tz_convert(timezone(timedelta(hours=2)))
        result = read_gold(conn, cut)
        assert result.index.tolist() == [raw.index[0], raw.index[2]]
        assert result.tolist() == [100, 102]
        assert pd.isna(prepare(result, now=cut).hourly.iloc[1])


def test_rechaza_horas_ambiguas_o_sin_precios_validos():
    raw = _hours(2)
    cut = raw.index[-1]
    with pytest.raises(ValueError, match="únicas"):
        prepare(pd.concat([raw, raw.iloc[:1]]), now=cut)
    with pytest.raises(ValueError, match="horas UTC"):
        prepare(raw.shift(freq="30min"), now=cut)
    with pytest.raises(ValueError, match="precios de oro válidos"):
        prepare(raw * 0, now=cut)


def test_ventanas_diarias_cobertura_y_ultimo_precio_observado():
    raw = _hours(6)
    raw.iloc[24:30] = np.nan  # 18 horas, justo en el límite.
    raw.iloc[48:55] = np.nan
    raw.iloc[92] = 110
    raw.iloc[93:96] = np.nan  # Último cierre válido hace tres horas.
    raw.iloc[116:120] = np.nan
    raw.iloc[120] = 90
    data = prepare(raw.dropna(), now=raw.index[-1])
    assert data.daily.index.equals(raw.index[23::24])
    assert data.daily.coverage.iloc[1] == 18 / 24
    assert data.daily.price.iloc[1] == 100
    assert pd.isna(data.daily.price.iloc[2])
    assert data.daily.price.iloc[3] == 110 and data.daily.age.iloc[3] == 3
    assert data.daily.age.iloc[4] == 4 and pd.isna(data.daily.price.iloc[4])
    assert data.daily["range"].iloc[5] == pytest.approx(100 / 90 - 1)
    assert data.rejected == 0


def test_picos_y_cotizacion_final_no_valida():
    raw = _hours(31)
    raw.iloc[100:104] = [999_999, 300, 1, 0]
    raw.iloc[-1] = 1_000_000
    original = raw.copy()
    data = prepare(raw, now=raw.index[-1] + pd.Timedelta(minutes=30))
    pd.testing.assert_series_equal(raw, original)
    assert data.hourly.iloc[100:104].isna().all()
    assert data.rejected == 5 and data.last_rejected
    assert data.hourly.index[-1] == raw.index[-2]
    assert data.age_hours == 1.5
    assert data.coverage == pytest.approx(716 / 720)


def test_mismo_corte_horario_sin_fuga_de_observaciones_posteriores():
    raw = _hours(80)
    raw += 2 * np.sin(np.arange(len(raw)) / 40)
    cut = raw.index[-1] - pd.Timedelta(days=20)
    prefix = prepare(raw, now=cut)
    changed = raw.copy()
    changed.loc[changed.index > cut] *= 1.10
    full = prepare(changed, now=raw.index[-1])
    pd.testing.assert_frame_equal(prefix.daily, full.daily.loc[:cut])
    before, after = features(prefix.daily, 3), features(full.daily, 3)
    pd.testing.assert_frame_equal(before.drop(columns="y"), after.loc[:cut].drop(columns="y"))
    pd.testing.assert_series_equal(regimes(before), regimes(after).loc[:cut])
    pd.testing.assert_series_equal(before.y.iloc[:-3], after.loc[:cut, "y"].iloc[:-3])
    assert before.y.tail(3).isna().all()
    assert after.loc[cut, "y"] == pytest.approx(np.log(changed.at[cut + pd.Timedelta(days=3)] / raw.at[cut]))


def test_escala_independiente_y_referencia_semanal_solo_con_pasado():
    raw = _hours(50)
    raw += np.sin(np.arange(len(raw)) / 53)
    daily = prepare(raw, now=raw.index[-1]).daily
    scaled = prepare(raw * 30, now=raw.index[-1]).daily
    x = features(daily, 3)
    np.testing.assert_allclose(x, features(scaled, 3), atol=1e-8, rtol=1e-8, equal_nan=True)
    assert x.season.iloc[-1] == pytest.approx(np.log(daily.price.iloc[-5] / daily.price.iloc[-1]))
    assert features(daily, 7).season.eq(0).all()
    assert x.sma.iloc[-1] == pytest.approx(np.log(daily.price.tail(7).mean() / daily.price.iloc[-1]))
    daily.loc[daily.index[30], "price"] = np.nan
    y = features(daily, 3).y
    assert y.iloc[27:31].isna().all() and y.iloc[[26, 31]].notna().all()
    with pytest.raises(ValueError):
        features(daily, 0)


def test_toque_intradiario_incluye_igualdad_aunque_retroceda_al_cierre():
    raw = _hours(90)
    raw.iloc[5::24] = 102
    report = _history(raw)
    assert report["terminal"]["group"] == report["passage"]["group"] == "mismo régimen"
    assert report["terminal"]["p"] == 0
    assert report["terminal"]["quantiles"] == [0, 0, 0]
    assert report["passage"]["probabilities"] == {"1": 1, "3": 1, "7": 1, "14": 1}
    assert report["passage"]["days"] == [0.25, 0.25, 0.25]


def test_probabilidad_al_cierre_exige_superar_el_objetivo():
    raw = _hours(37)
    raw.iloc[-1] = 102
    terminal = _history(raw)["terminal"]
    assert terminal["n"] == 30 and terminal["p"] == 0
    raw.iloc[-1] = 103
    assert _history(raw)["terminal"]["p"] == pytest.approx(1 / 30)


def test_censura_no_calcula_la_mediana_solo_entre_los_aciertos():
    raw = _hours(44)
    raw.iloc[18 * 24 + 5] = 103
    passage = _history(raw)["passage"]
    # De 30 orígenes, solo 14 ven el pico dentro de sus 336 horas posteriores.
    assert passage["n"] == 30 and passage["hits"] == 14
    assert "todos los regímenes" in passage["group"]
    assert passage["probabilities"] == {str(d): d / 30 for d in (1, 3, 7, 14)}
    assert passage["days"] == [7.25, None, None]
    assert _history(_hours(43))["passage"] is None
    assert _history(_hours(29))["terminal"] is None


@pytest.mark.parametrize(("hour", "lost"), [(5, 14), (23, 15)])
def test_no_contar_una_hora_ausente_como_objetivo_fallido(hour, lost):
    raw = _hours(62)
    raw.iloc[16 * 24 + hour] = np.nan
    # Incluso cuando el día conserva 23 precios, hay que excluir cada ventana
    # que atraviesa ese hueco y todo origen sin su propio precio exacto.
    passage = _history(raw.dropna())["passage"]
    assert passage["n"] == 48 - lost
    assert passage["hits"] == 0
    assert passage["days"] == [None, None, None]
