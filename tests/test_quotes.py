"""No rejuvenecer una orden por haberla leído de nuevo."""
from contextlib import closing
from datetime import datetime, timedelta, timezone

from albion_analyst.data.db import connect
from albion_analyst.game.quotes import read_book


def test_side_age_median_and_absent_values(tmp_path):
    now = datetime(2026, 12, 14, 21, tzinfo=timezone.utc)
    with closing(connect(tmp_path / "test.db")) as db:
        for i, price in enumerate([20_000, 98, 102, 100, 100], start=1):
            db.execute("INSERT INTO history_daily VALUES('T4_HIDE','Martlock',1,?,?,?)",
                       ((now - timedelta(days=i)).isoformat(), price, i * 10))
        for city, price, old, date in [
            ("Martlock", 99999, 2, now),
            ("Thetford", 101, 30, now),
            ("Lymhurst", None, 2, now + timedelta(hours=1)),
        ]:
            db.execute(
                """INSERT INTO price_snapshots
                    (item_id,city,quality,captured_at,sell_price_min,sell_price_min_date,
                     buy_price_max,buy_price_max_date) VALUES ('T4_HIDE',?,1,?,?,?,90,?)""",
                (city, now.isoformat(), price, (now - timedelta(hours=old)).isoformat(), date.isoformat()),
            )
        db.execute("""INSERT INTO price_snapshots
                      (item_id,city,quality,captured_at,sell_price_min,sell_price_min_date)
                      VALUES ('T4_HIDE','Martlock',1,?,100,?)""",
                   ((now - timedelta(minutes=5)).isoformat(), now.isoformat()))
        book, diagnostics = read_book(db, 12, now=now)
        assert len(book) == 2
        assert diagnostics["Fuera del rango histórico"] == 1
        assert diagnostics["Caducadas o futuras"] == 2
        quote = book["T4_HIDE", "Martlock", "buy_price_max"]
        assert quote.median_price == 100 and quote.daily_volume == 30
        assert book["T4_HIDE", "Thetford", "buy_price_max"].daily_volume is None
