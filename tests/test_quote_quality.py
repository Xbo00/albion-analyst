"""Casos de calidad del panel y del optimizador con reloj fijo y SQLite aislada."""
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from albion_analyst.config import SETTINGS
from albion_analyst.data.db import connect
from albion_analyst.game.optimizer import Options, optimize
from albion_analyst.game.quotes import market_rows, read_book
from albion_analyst.profile.model import Profile

NOW = datetime(2026, 12, 16, 12, tzinfo=UTC)
ITEM = "T4_HIDE"
CITY = "Martlock"


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    with closing(connect(tmp_path / "precios.db")) as conn:
        yield conn


def history(db, days=range(1, 6), *, city=CITY, quality=1, price=100, volume=10):
    db.executemany(
        "INSERT INTO history_daily VALUES(?,?,?,?,?,?)",
        [(ITEM, city, quality, (NOW.replace(hour=0) - timedelta(days=d)).isoformat(), price, volume)
         for d in days],
    )


def capture(db, ask=110, bid=90, *, city=CITY, quality=1, item=ITEM, stamp=NOW,
            ask_at=NOW.isoformat(), bid_at=NOW.isoformat()):
    db.execute(
        """INSERT INTO price_snapshots
           (item_id,city,quality,captured_at,sell_price_min,sell_price_min_date,
            buy_price_max,buy_price_max_date) VALUES(?,?,?,?,?,?,?,?)""",
        (item, city, quality, stamp.isoformat(), ask, ask_at, bid, bid_at),
    )


def test_last_capture_as_of_never_restores_absent_offer(db):
    history(db)
    history(db, quality=2, price=500, volume=120)
    capture(db, stamp=NOW - timedelta(hours=1), ask_at=(NOW - timedelta(hours=2)).isoformat())
    capture(db, ask=None, ask_at=None)
    capture(db, ask=130, stamp=NOW + timedelta(seconds=1))
    capture(db, city="Thetford", stamp=NOW + timedelta(seconds=1))
    capture(db, quality=2, ask=550, bid=490)
    capture(db, item="T5_HIDE")
    local_time = NOW.astimezone(timezone(timedelta(hours=2)))
    row, = market_rows(db, ITEM, 1, 12, now=local_time)
    assert row.city == CITY and row.captured_at == NOW.isoformat()
    assert row.ask.price is None and not row.ask.usable
    assert row.bid.reliable and row.bid.price == 90
    assert (row.median_price, row.daily_volume) == (100, 10)
    special, = market_rows(db, ITEM, 2, 12, now=NOW)
    assert special.ask.reliable and (special.median_price, special.daily_volume) == (500, 120)
    assert market_rows(db, ITEM, 3, 12, now=NOW) == []
    assert len(market_rows(db, None, 1, 12, now=NOW)) == 2
    book, _ = read_book(db, 12, now=NOW)
    assert (ITEM, CITY, "sell_price_min") not in book
    assert book[ITEM, CITY, "buy_price_max"].price == 90


def test_only_closed_days_and_warmup_for_first_outlier(db):
    history(db, range(15, 20), volume=500)
    history(db, [14], price=10_000)
    history(db, range(1, 14))
    history(db, [0, -1], price=3000, volume=3000)
    capture(db)
    before = db.total_changes
    row, = market_rows(db, ITEM, 1, 24, now=NOW)
    assert row.days == 13 and row.last_day == "2026-12-15"
    assert row.median_price == 100 and row.daily_volume == 10
    assert row.ask.reliable and row.bid.reliable
    assert db.total_changes == before


def test_reference_restarts_only_after_confirmed_level_shift(db):
    history(db, range(7, 15), price=100, volume=300)
    history(db, range(1, 7), price=500, volume=50)
    capture(db, ask=510, bid=400)
    row, = market_rows(db, ITEM, 1, 24, now=NOW)
    assert row.days == 4 and row.ask.reliable and row.bid.reliable
    assert (row.median_price, row.daily_volume) == (500, 50)


def test_bad_dates_and_age_are_assessed_per_side(db):
    history(db)
    boundary = NOW - timedelta(hours=12)
    capture(db, ask=90, bid=100, ask_at=(boundary - timedelta(seconds=1)).isoformat(),
            bid_at=boundary.isoformat())
    capture(db, city="Thetford", stamp=NOW - timedelta(minutes=5), bid_at="ilegible")
    capture(db, city="Lymhurst", ask_at=None, bid=0)
    rows = {r.city: r for r in market_rows(db, ITEM, 1, 12, now=NOW)}
    assert rows[CITY].ask.status == "Antigua" and not rows[CITY].ask.usable
    assert rows[CITY].bid.age_hours == 12 and rows[CITY].bid.reliable
    assert rows["Thetford"].ask.status == rows["Thetford"].bid.status == "Fecha dudosa"
    assert rows["Lymhurst"].ask.status == rows["Lymhurst"].bid.status == "Sin dato"
    book, _ = read_book(db, 12, now=NOW)
    assert list(book) == [(ITEM, CITY, "buy_price_max")]


@pytest.mark.parametrize("bid", [100, 105])
def test_recent_crossed_prices_are_not_actionable(db, bid):
    history(db)
    capture(db, ask=100, bid=bid)
    row, = market_rows(db, ITEM, 1, 24, now=NOW)
    assert row.ask.status == row.bid.status == "Cruce"
    assert row.ask.price == 100 and row.bid.price == bid
    assert not row.ask.usable and not row.bid.usable
    book, stats = read_book(db, 24, now=NOW)
    assert not book and stats["Compra y venta cruzadas"] == 2


def test_robust_boundaries_and_original_prices(db):
    for city, ask, bid in [(CITY, 150, 67), ("Thetford", 151, 66)]:
        history(db, city=city)
        capture(db, city=city, ask=ask, bid=bid)
    good, bad = market_rows(db, ITEM, 1, 24, now=NOW)
    assert good.ask.reliable and good.bid.reliable
    assert bad.ask.status == bad.bid.status == "Atípica"
    assert bad.ask.price == 151 and bad.bid.price == 66
    book, stats = read_book(db, 24, now=NOW)
    assert len(book) == 2 and stats["Fuera del rango histórico"] == 2


def test_global_factor_still_limits_a_wide_mad_band(db, monkeypatch):
    for day, price in enumerate([70, 100, 130, 80, 120], start=1):
        history(db, [day], price=price)
    capture(db, ask=170)
    row, = market_rows(db, ITEM, 1, 24, now=NOW)
    assert row.ask.reliable
    monkeypatch.setitem(SETTINGS["economy"]["risk"], "median_factor", 1.6)
    row, = market_rows(db, ITEM, 1, 24, now=NOW)
    assert row.ask.status == "Atípica" and row.bid.reliable


@pytest.mark.parametrize(("days", "reason"), [
    ([1, 2, 3], "Se necesitan"),
    ([4, 5, 6, 7], "antiguo"),
    ([1, 6, 7, 8], "hueco"),
])
def test_no_reference_only_allows_an_example_never_a_recommendation(db, days, reason):
    db.execute("INSERT INTO items VALUES(?, 'Piel', 4, 0, 'hide', 0.51, 4)", (ITEM,))
    history(db)
    capture(db)
    history(db, days, city="Thetford", price=210)
    capture(db, ask=None, ask_at=None, bid=200, city="Thetford")
    _, row = market_rows(db, ITEM, 1, 12, now=NOW)
    assert row.days == len(days) and row.median_price is None and row.daily_volume is None
    assert row.bid.usable and not row.bid.reliable and reason in row.bid.reason
    book, _ = read_book(db, 12, now=NOW)
    profile = Profile(buy_cities=[CITY], sell_cities=["Thetford"])
    result = optimize(db, profile, Options(mode="transport"), book=book)
    assert not result.top and result.alternatives[0].net > 0
    assert result.alternatives[0].liquidity is None
