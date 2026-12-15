"""Comprobaciones integradas con precios sintéticos y una fecha UTC fija."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from albion_analyst.data.db import connect
from albion_analyst.game.optimizer import Options, optimize
from albion_analyst.game.quotes import read_book
from albion_analyst.profile.model import Profile

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)
JACKET = "T4_ARMOR_LEATHER_SET1"
LEATHER = "T4_LEATHER"


def quote(conn, item, city, ask, bid, *, age=1, volume=500):
    observed = (NOW - timedelta(hours=age)).isoformat()
    conn.execute(
        """INSERT INTO price_snapshots
           (item_id,city,quality,captured_at,sell_price_min,sell_price_min_date,
            buy_price_max,buy_price_max_date) VALUES(?,?,1,?,?,?,?,?)""",
        (item, city, NOW.isoformat(), ask, observed, bid, observed),
    )
    if volume is not None:
        for days in range(1, 6):
            date = (NOW - timedelta(days=days)).replace(hour=0).isoformat()
            conn.execute("INSERT INTO history_daily VALUES(?,?,1,?,?,?)",
                         (item, city, date, ask or bid, volume))


@pytest.fixture
def db(tmp_path):
    with closing(connect(tmp_path / "mercado.sqlite3")) as conn:
        conn.executemany("INSERT INTO items VALUES(?,?,?,?,?,?,?)", [
            ("T4_HIDE", "Piel", 4, 0, "hide", 0.4, 8),
            ("T3_LEATHER", "Cuero T3", 3, 0, "leather", 0.5, 8),
            (LEATHER, "Cuero", 4, 0, "leather", 0.5, 16),
            (JACKET, "Chaqueta", 4, 0, "leather_armor", 3.4, 256),
        ])
        conn.executemany("INSERT INTO recipes VALUES(?,?,?,?,?,?)", [
            (LEATHER, "refine", "leather", json.dumps({"T4_HIDE": 2, "T3_LEATHER": 1}), 1, 54),
            (JACKET, "craft", "leather_armor", json.dumps({LEATHER: 16}), 1, 858),
        ])
        quote(conn, "T4_HIDE", "Bridgewatch", 40, 35)
        quote(conn, "T3_LEATHER", "Bridgewatch", 20, 15)
        quote(conn, LEATHER, "Bridgewatch", 100, 95)
        quote(conn, LEATHER, "Lymhurst", 180, 150)
        quote(conn, JACKET, "Lymhurst", 3500, 3200)
        yield conn


def player(**overrides):
    values = dict(
        buy_cities=["Bridgewatch"], craft_cities=["Thetford", "Martlock"],
        sell_cities=["Lymhurst"], max_age_hours=24,
    )
    return Profile(**(values | overrides))


def compare(conn, profile, **settings):
    book, _ = read_book(conn, profile.max_age_hours, now=NOW)
    return optimize(conn, profile, Options(**settings), book=book)


def test_comparison_costs_and_specialties(db):
    result = compare(db, player(), max_units=3, family="leather")
    plans = {p.recipe.kind: p for p in result.top}
    assert set(plans) == {"refine", "craft", "transport"}
    assert [p.adjusted for p in result.top] == sorted((p.adjusted for p in result.top), reverse=True)

    refined = plans["refine"]
    assert (refined.origin, refined.factory, refined.destination) == ("Bridgewatch", "Martlock", "Lymhurst")
    assert refined.station == 27 and refined.materials == 300 and refined.upfront == 327
    assert refined.returned == pytest.approx(300 - 300 / 1.58)
    assert refined.revenue.tax == 36 and refined.revenue.listing == 0
    cost = 300 / 1.58 + 27
    assert refined.net == pytest.approx(414 - cost)
    assert refined.cash_change == 87
    assert refined.net == pytest.approx(refined.cash_change + refined.returned)
    assert refined.down5 == pytest.approx(3 * 142 - 35 - cost)
    assert refined.down10 == pytest.approx(3 * 135 - 33 - cost)

    crafted = plans["craft"]
    assert crafted.factory == "Thetford" and crafted.quantity == 3
    assert crafted.net == pytest.approx(3 * (2944 - 1600 / 1.33 - 144))
    assert crafted.minutes == 35 and crafted.peak_kg == 24
    assert crafted.kg == pytest.approx((8 + 3.4) * 3)
    assert crafted.per_kg == pytest.approx(crafted.net / crafted.kg)
    assert crafted.per_hour == pytest.approx(crafted.net * 60 / 35)

    transport = plans["transport"]
    assert transport.factory is None and transport.recipe.item == LEATHER
    assert transport.net == 114 and transport.minutes == 20
    assert transport.returned == 0 and transport.focus == 0 and transport.per_focus is None


def test_refine_focus_and_limits(db):
    options = dict(item_id=LEATHER, mode="production", focus_mode="yes", max_units=50)
    no_focus = compare(db, player(), **options)
    assert not no_focus.top and any("foco" in reason.lower() for reason in no_focus.excluded)
    novice = player(daily_focus=100, session_focus=80)
    novice_plan = compare(db, novice, **options).top[0]
    assert novice_plan.quantity == 1 and novice_plan.focus == 54
    assert novice_plan.returned == pytest.approx(100 - 100 / 2.17)
    expert = player(daily_focus=100, session_focus=80, skills={"leather": {"specialization": 50}})
    skilled = compare(db, expert, **options).top[0]
    assert skilled.quantity == 3 and skilled.focus == 63
    assert skilled.per_focus == pytest.approx(skilled.net / 63)
    daily_cap = player(daily_focus=60, session_focus=100, skills={"leather": {"specialization": 50}})
    assert compare(db, daily_cap, **options).top[0].quantity == 2
    assert compare(db, expert, budget=326, **options).top[0].quantity == 2
    assert not compare(db, expert, budget=108, **options).top


def test_transport_profile_premium_listing_and_budget(db):
    options = dict(item_id=LEATHER, mode="transport", listed=True)
    premium = player(premium=True, max_risk=209)
    plan = compare(db, premium, budget=5000, **options).top[0]
    assert plan.quantity == 2 and plan.upfront == 209
    assert plan.revenue.gross == 360 and plan.revenue.tax == 15 and plan.revenue.listing == 9
    assert plan.net == 136
    assert compare(db, premium, budget=208, **options).top[0].quantity == 1
    assert compare(db, player(capacity_kg=0.99), **options).top[0].quantity == 1
    assert not compare(db, player(capital=0), **options).top
    assert not compare(db, player(min_margin_pct=100), **options).top


def test_risk_age_and_volume_can_favor_a_smaller_lot(db):
    quote(db, LEATHER, "Caerleon", 150, 140, age=12, volume=25)
    options = dict(item_id=LEATHER, mode="transport", max_units=100)
    route = dict(sell_cities=["Caerleon"], min_liquidity=0.25)
    blocked = compare(db, player(**route), **options)
    assert not blocked.top and "Ruta peligrosa excluida" in blocked.excluded
    cautious = player(**route, dangerous_routes=True, risk_tolerance="bajo")
    plan = compare(db, cautious, **options).top[0]
    # El lote de 100 supera el volumen típico y su reserva de riesgo absorbe el margen.
    assert plan.danger and plan.quantity == 25 and plan.liquidity == 1
    assert plan.risk_reserve == 500 and plan.age_reserve == pytest.approx(37.5)
    assert plan.net == 720 and plan.adjusted == pytest.approx(182.5)
    tolerant = player(**route, dangerous_routes=True, risk_tolerance="alto")
    assert compare(db, tolerant, **options).top[0].risk_reserve == 150


def test_black_market_is_only_an_equipment_destination(db):
    quote(db, JACKET, "Bridgewatch", 2000, 1800)
    quote(db, JACKET, "Black Market", 4200, 4000)
    quote(db, LEATHER, "Black Market", 240, 230)
    options = dict(mode="transport", max_units=2)
    profile = player(black_market=True, dangerous_routes=True)
    plans = compare(db, profile, **options).top
    assert [(p.recipe.item, p.destination) for p in plans] == [
        (JACKET, "Black Market"), (LEATHER, "Lymhurst"),
    ]
    assert all(p.destination != "Black Market" for p in compare(db, profile, listed=True, **options).top)
    assert all(p.destination != "Black Market" for p in compare(db, player(), **options).top)


def test_absent_volume_never_becomes_a_recommendation(db):
    db.execute("DELETE FROM history_daily WHERE city='Lymhurst'")
    results = compare(db, player(), mode="transport", item_id=LEATHER)
    assert not results.top and results.alternatives[0].liquidity is None
    assert results.alternatives[0].net > 0 and results.alternatives[0].adjusted <= 0


def test_top_ten_uses_adjusted_profit(db):
    for n in range(12):
        item = f"TEST_{n}"
        db.execute("INSERT INTO items VALUES(?,?,4,0,'hide',1,10)", (item, item))
        quote(db, item, "Bridgewatch", 100, 95)
        quote(db, item, "Lymhurst", 300, 200 + n * 5)
    plans = compare(db, player(), mode="transport", max_units=10).top
    assert [p.recipe.item for p in plans] == [f"TEST_{n}" for n in range(11, 1, -1)]


def test_upgrading_one_existing_jacket_has_no_production_returns(db):
    improved = JACKET + "@1"
    db.executemany("INSERT INTO items VALUES(?,?,?,?,?,?,?)", [
        ("T4_RUNE", "Runa", 4, 0, None, 0.05, 1),
        (improved, "Chaqueta .1", 4, 1, "leather_armor", 3.4, 512),
    ])
    db.execute("INSERT INTO recipes VALUES(?,?,?,?,?,?)", (
        improved, "upgrade", "leather_armor", json.dumps({JACKET: 1, "T4_RUNE": 192}), 1, 0,
    ))
    db.execute("INSERT INTO recipes VALUES(?,?,?,?,?,?)", (
        improved, "craft", "leather_armor", json.dumps({LEATHER: 16}), 1, 1500,
    ))
    quote(db, JACKET, "Bridgewatch", 2000, 1800)
    quote(db, "T4_RUNE", "Bridgewatch", 15, 14)
    quote(db, improved, "Lymhurst", 6600, 6000)
    profile = player(daily_focus=1000, session_focus=1000)
    plan = compare(db, profile, item_id=improved, family="leather", process="upgrade", max_units=1).top[0]
    assert plan.recipe.kind == "upgrade" and plan.materials == 4880
    assert plan.station == plan.returned == plan.focus == 0
    assert plan.net == 640


def test_multi_output_stone_recipe_respects_whole_batches(db):
    rock = "T4_ROCK_LEVEL2@2"
    db.executemany("INSERT INTO items VALUES(?,?,?,?,?,?,?)", [
        (rock, "Piedra .2", 4, 2, "rock", 0.4, 32),
        ("T3_STONEBLOCK", "Bloque T3", 3, 0, "stoneblock", 0.51, 8),
        ("T4_STONEBLOCK", "Bloque T4", 4, 0, "stoneblock", 0.51, 16),
    ])
    db.execute("INSERT INTO recipes VALUES(?,?,?,?,?,?)", (
        "T4_STONEBLOCK", "refine.2", "stoneblock", json.dumps({rock: 2, "T3_STONEBLOCK": 4}), 4, 54,
    ))
    quote(db, rock, "Bridgewatch", 200, 150)
    quote(db, "T3_STONEBLOCK", "Bridgewatch", 40, 35)
    quote(db, "T4_STONEBLOCK", "Lymhurst", 210, 200)
    profile = player(craft_cities=["Bridgewatch"], daily_focus=200, session_focus=200)
    plan = compare(db, profile, family="stoneblock", max_units=11, focus_mode="yes").top[0]
    assert plan.batches == 2 and plan.quantity == 8
    assert plan.focus == 108 and plan.materials == 1120
    assert plan.station == 72 and plan.returned == pytest.approx(1120 - 1120 / 2.17)
