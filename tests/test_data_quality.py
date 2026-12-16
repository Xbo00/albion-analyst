"""Casos sintéticos con reloj fijo y cortes de información reproducibles."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from albion_analyst.analytics.data_quality import clean_history, price_bounds, reference_points
from albion_analyst.config import SETTINGS

START = datetime(2026, 11, 1, tzinfo=UTC)
END = START + timedelta(days=40)


def row(i: int, price: float = 100, volume: int = 20, hours: int = 24) -> dict:
    return {
        "timestamp": (START + timedelta(hours=i * hours)).isoformat(),
        "avg_price": price, "item_count": volume,
    }


def test_log_mad_bounds_and_config(monkeypatch):
    assert price_bounds([0, float("nan"), 100, 100, 100]) is None
    assert price_bounds([100] * 4) == pytest.approx((100 / 1.5, 150))
    # Dos observaciones a cada lado de la mediana logarítmica y una en el centro.
    factor = 1.10 ** (4 * 1.4826)
    sample = [100 / 1.21, 100 / 1.1, 100, 110, 121]
    assert price_bounds(sample) == pytest.approx((100 / factor, 100 * factor))
    assert price_bounds([1, 10, 100, 1000, 10000]) == pytest.approx((100 / 3, 300))
    monkeypatch.setitem(SETTINGS["quality"], "price_min_factor", 1.2)
    assert price_bounds([100] * 4) == pytest.approx((100 / 1.2, 120))


def test_clip_both_price_tails_and_only_high_volume_without_mutation():
    rows = [row(i) for i in range(4)] + [
        row(4, 99_999, 3000), row(5, 1, 1), row(6, 150, 5000), row(7, 100, 1),
    ]
    original = [r.copy() for r in rows]
    result = clean_history(reversed(rows), 24, END)
    assert rows == original
    assert [point.timestamp for point in result] == [r["timestamp"] for r in rows]
    high, low, busy, quiet = result[-4:]
    assert high.outlier and high.price == 99_999 and high.clean_price == pytest.approx(150)
    assert high.volume == 3000 and high.clean_volume == 100
    assert low.outlier and low.clean_price == pytest.approx(100 / 1.5)
    assert low.clean_volume == 1
    assert not busy.outlier and busy.clean_price == 150 and busy.clean_volume == 100
    assert "Volumen" in busy.reason
    assert quiet.reason == "" and quiet.clean_volume == 1
    assert reference_points(result) == result[:4] + [busy, quiet]
    assert reference_points(result, include_price_outliers=True) == result


@pytest.mark.parametrize("hours", [1, 24])
def test_cutoff_closed_partial_and_future_no_lookahead(hours):
    period = timedelta(hours=hours)
    rows = [row(i, hours=hours) for i in range(4)] + [
        row(4, 1000, hours=hours), row(5, 1010, hours=hours), row(6, 980, hours=hours),
    ]
    cutoff = START + 5 * period
    result = clean_history(rows, hours, cutoff)
    assert len(result) == 6 and result[-2].outlier and not result[-2].partial
    assert result[-1].partial and result[-1].clean_price is None and result[-1].clean_volume is None
    assert result[-1].price == 1010 and result[-1] not in reference_points(result)
    assert result[:-1] == clean_history(rows[:5], hours, END)
    assert result[:-1] == clean_history(rows, hours, END)[:5]


def test_confirmed_change_starts_a_new_reference_without_relabeling():
    rows = [row(i) for i in range(6)] + [
        row(6, 500), row(7, 460), row(8, 495), row(9, 510), row(10, 490), row(11, 5000),
    ]
    points = clean_history(rows, 24, END)
    assert [p.outlier for p in points[6:]] == [True, True, False, False, False, True]
    assert points[8].regime_change and points[8].clean_price == 495
    assert reference_points(points) == points[8:11]
    assert reference_points(points, include_price_outliers=True) == points[8:]
    assert points[:8] == clean_history(rows[:8], 24, END)


def test_missing_periods_interrupt_confirmation_and_expire_the_window():
    rows = [row(i) for i in range(6)] + [
        row(6, 500), row(7, 500), row(9, 500), row(10, 2200), row(11, 510), row(30, 500),
    ]
    points = clean_history(rows, 24, END)
    assert len(points) == len(rows)
    assert all(p.outlier for p in points[6:11])
    assert not any(p.regime_change for p in points)
    assert not points[-1].outlier and points[-1].clean_price == 500
    assert "insuficiente" in points[-1].reason.lower()


def test_hourly_rows_from_sqlite_utc_without_filling_gaps():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT '2026-11-01T04:00:00+02:00' AS timestamp, 400 AS avg_price, 9 AS item_count
            UNION ALL SELECT '2026-11-01T00:00:00', 200, 3
            UNION ALL SELECT '2026-11-01T03:00:00Z', 0, 1
            UNION ALL SELECT '2026-11-01T04:00:00Z', 200, 0
        """)
        points = clean_history(rows, 1, END)
    assert len(points) == 4 and len(reference_points(points)) == 2
    assert points[0].timestamp == START.isoformat()
    assert points[1].timestamp == (START + timedelta(hours=2)).isoformat()
    assert all(p.clean_price is p.clean_volume is None for p in points[2:])
    with pytest.raises(ValueError):
        clean_history([], 6, END)
