"""Comprobaciones sobre las series y el contenido de los gráficos, sin navegador."""

from datetime import UTC, datetime, timedelta

import plotly.graph_objects as go
import pytest

from albion_analyst.analytics.data_quality import HistoryPoint
from albion_analyst.ui.market_charts import history_chart, snapshots_chart

START = datetime(2026, 12, 1, tzinfo=UTC)


def _point(hour: int, *args, **kwargs) -> tuple[datetime, HistoryPoint]:
    instant = START + timedelta(hours=hour)
    return instant, HistoryPoint(instant.isoformat(), *args, **kwargs)


def _traces(fig: go.Figure) -> dict:
    return {trace.name: trace for trace in fig.data}


def test_sin_datos() -> None:
    assert not history_chart([], 24).data
    assert not history_chart([(START, None)], 1).data
    assert not snapshots_chart([]).data
    assert not snapshots_chart([{
        "captured_at": START.isoformat(), "sell_price_min": 0, "buy_price_max": 15,
        "sell_price_min_date": START.isoformat(), "buy_price_max_date": "0001-01-01T00:00:00",
    }]).data
    with pytest.raises(ValueError):
        history_chart([], 6)


def test_solo_periodo_parcial_y_fechas_no_fiables() -> None:
    slots = [_point(0, 100, 4, None, None, True, False, "Período en curso")]
    assert not history_chart(slots, 24).data
    assert history_chart(slots, 24, True).data
    partial = snapshots_chart([{
        "captured_at": START.isoformat(),
        "buy_price_max": 10, "buy_price_max_date": "desconocida",
        "sell_price_min": 20, "sell_price_min_date": (START + timedelta(hours=1)).isoformat(),
        "sell_price_max": 40, "sell_price_max_date": START.isoformat(),
    }])
    assert len(partial.data) == 1
    assert partial.data[0].visible and partial.data[0].y == (40,)


@pytest.mark.parametrize("hours", [1, 24])
def test_los_huecos_cortan_la_linea_y_no_se_rellenan_con_ceros(hours: int) -> None:
    slots = [
        _point(0, 100, 4, 100, 4, False, False, ""),
        (START + timedelta(hours=hours), None),
        _point(2 * hours, 104, 8, 104, 8, False, False, ""),
    ]
    fig = history_chart(slots, hours)
    assert fig.layout.xaxis.matches == "x2"
    assert fig.layout.xaxis.range == fig.layout.xaxis2.range
    price, volume = fig.data
    assert price.x == volume.x == tuple(t for t, _ in slots)
    assert price.connectgaps is False
    assert price.y == (100, None, 104)
    assert volume.y == (4, None, 8)
    assert volume.yaxis == "y2"
    assert "UTC" in price.hovertemplate


def test_distingue_parciales_y_anomalias_sin_alterar_la_escala_limpia() -> None:
    slots = [
        _point(0, 100, 6, 100, 6, False, False, ""),
        _point(1, 1e9, 9000000, 121, 24, False, True, "Precio y volumen acotados"),
        _point(2, 130, 9, 130, 9, False, False, "Cambio de nivel confirmado", True),
        _point(3, 34000, 50, None, None, True, False, "Período en curso"),
    ]
    clean = history_chart(slots, 1)
    traces = _traces(clean)
    assert traces["Precio medio"].y == (100, None, None, None)
    assert traces["Precio acotado"].y == (121,)
    assert traces["Cambio de nivel"].y == (130,)
    assert traces["Volumen"].y == (6, 24, 9, None)
    assert max(y for trace in clean.data for y in trace.y if y is not None) == 130
    assert clean.layout.annotations[0].text == "En curso"
    assert "Precio y volumen acotados" in traces["Precio acotado"].text[0]
    raw = _traces(history_chart(slots, 1, show_raw=True))
    assert raw["Precio atípico"].y == (1e9,)
    assert raw["Volumen"].y == (6, 9000000, 9, 50)
    assert raw["En curso"].y == (34000,)
    assert raw["En curso"].mode == "markers"


def test_separacion_de_fechas_y_deduplicacion_por_extremo() -> None:
    rows = [{
        "captured_at": f"2026-12-01T{hour:02d}:30:00+00:00",
        "sell_price_min": 100,
        "sell_price_min_date": "2026-12-01T03:00:00+01:00",
        "buy_price_max": 90,
        "buy_price_max_date": f"2026-12-01T{hour:02d}:00:00",
        "sell_price_max": 900000,
        "sell_price_max_date": "2026-12-01T02:00:00",
    } for hour in (3, 3, 4)]
    fig = snapshots_chart(rows)
    traces = _traces(fig)
    assert all(trace.mode == "markers" for trace in fig.data)
    sell = traces["Venta mínima"]
    assert sell.x == (START + timedelta(hours=2),)
    assert sell.y == (100,)
    assert list(sell.customdata[0]) == ["01/12/2026 03:30:00", "01/12/2026 04:30:00", 2]
    assert traces["Compra máxima"].x == (START + timedelta(hours=3), START + timedelta(hours=4))
    assert traces["Venta máxima"].visible == "legendonly"
    assert "Observación" in sell.hovertemplate and "captura" in sell.hovertemplate
    assert "brutos" in fig.layout.title.text
    assert fig.to_json()
