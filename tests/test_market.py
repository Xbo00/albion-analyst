"""Separación de mercados y de frecuencias en el panel."""
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from albion_analyst.analytics.market import (
    best_prices, history_series, liquidity, price_captures, relative_spread, watched_items,
)
from albion_analyst.data.db import connect
from albion_analyst.game.quotes import market_rows
from albion_analyst.profile.model import Profile

NOW = datetime(2026, 12, 16, 15, 30, tzinfo=UTC)
TODAY = NOW.replace(hour=0, minute=0)
ITEM = "T5_LEATHER"


def _price(conn, city: str, ask: int, bid: int, quality: int = 1, age: int = 1) -> None:
    observed = (NOW - timedelta(hours=age)).isoformat()
    conn.execute(
        """INSERT INTO price_snapshots
           (item_id,city,quality,captured_at,sell_price_min,sell_price_min_date,
            buy_price_max,buy_price_max_date) VALUES(?,?,?,?,?,?,?,?)""",
        (ITEM, city, quality, NOW.isoformat(), ask, observed, bid, observed),
    )
    for n in range(1, 8):
        conn.execute("INSERT INTO history_daily VALUES(?,?,?,?,?,?)",
                     (ITEM, city, quality, (TODAY - timedelta(days=n)).isoformat(), 100, 25))


def test_quote_selection_uses_profile_quality_and_freshness(tmp_path):
    with closing(connect(tmp_path / "market.db")) as db:
        _price(db, "Martlock", 100, 90)
        _price(db, "Lymhurst", 120, 110)
        _price(db, "Caerleon", 95, 92)
        _price(db, "Thetford", 80, 77, age=50)
        _price(db, "Bridgewatch", 130, 120, quality=2)
        _price(db, "Black Market", 75, 70)
        rows = market_rows(db, ITEM, 1, 12, now=NOW)
        assert len(rows) == 5
        buy, sell = best_prices(rows)
        assert buy.city == "Caerleon" and sell.city == "Lymhurst"
        local, _ = best_prices(rows, Profile())
        assert local.city == "Martlock"
        assert relative_spread(local) == 10
        assert liquidity(local, 10) == 1
        assert liquidity(local, 100) == 0.25
        assert best_prices(rows, Profile(buy_cities=["Thetford"], sell_cities=["Bridgewatch"])) == (None, None)
        assert relative_spread(next(r for r in rows if r.city == "Thetford")) is None
        assert best_prices([]) == (None, None)


def test_periods_include_explicit_gaps_warmup_and_partial(tmp_path):
    with closing(connect(tmp_path / "series.db")) as db:
        # Cuatro días de contexto antes del tramo visible detectan el primer salto.
        for n in [7, 6, 5, 4, 3, 1, 0, -1]:
            db.execute("INSERT INTO history_daily VALUES(?,?,?,?,?,?)",
                       (ITEM, "Martlock", 1, (TODAY - timedelta(days=n)).isoformat(),
                        20000 if n == 3 else 100, 27))
        for city, quality in [("Martlock", 2), ("Thetford", 1)]:
            db.execute("INSERT INTO history_daily VALUES(?,?,?,?,?,?)",
                       (ITEM, city, quality, (TODAY - timedelta(days=2)).isoformat(), 555, 77))
        result = history_series(db, ITEM, "Martlock", 1, 24, 3, now=NOW)
        assert result.closed == 3 and result.observed == 2 and result.outliers == 1
        assert result.last_complete == TODAY - timedelta(days=1)
        assert result.slots[0][1].price == 20000
        assert result.slots[0][1].clean_price == pytest.approx(150)
        assert result.slots[1][1] is None
        assert result.slots[-1][1].partial and result.slots[-1][1].clean_price is None
        assert history_series(db, ITEM, "Martlock", 1, 1, 3, now=NOW).observed == 0
        assert db.execute("SELECT MAX(avg_price) FROM history_daily").fetchone()[0] == 20000


def test_hourly_grid_and_snapshots_have_distinct_clocks(tmp_path):
    with closing(connect(tmp_path / "series.db")) as db:
        _price(db, "Martlock", 100, 95, age=50)
        hour = NOW.replace(minute=0)
        for delta in [24, 22, 0]:
            db.execute("INSERT INTO history_hourly VALUES(?,?,?,?,?,?)",
                       ("T6_BAG", "Martlock", 3, (hour - timedelta(hours=delta)).isoformat(), 250, 9))
        assert "T6_BAG" in watched_items(db)
        hourly = history_series(db, "T6_BAG", "Martlock", 3, 1, 1, now=NOW)
        assert hourly.closed == 24 and hourly.observed == 2
        assert hourly.slots[1][1] is None and hourly.slots[-1][1].partial
        assert not price_captures(db, ITEM, "Martlock", 1, 1, now=NOW - timedelta(seconds=1))
        rows = price_captures(db, ITEM, "Martlock", 1, 1, now=NOW)
        assert rows[0]["sell_price_min_date"] == (NOW - timedelta(hours=50)).isoformat()
        with pytest.raises(ValueError):
            history_series(db, ITEM, "Martlock", 1, 6, 30)
