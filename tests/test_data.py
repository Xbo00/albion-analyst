"""Reproduce el contrato europeo sin tráfico, esperas reales ni archivos del usuario."""

import json
from contextlib import closing
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
import requests

from albion_analyst.data import api_client, backfill, collector
from albion_analyst.data.api_client import APIError, MarketClient
from albion_analyst.data.db import connect

SCOPE = dict(items=["T4_LEATHER"], cities=["Martlock"], qualities=[1])


class Clock:
    current = datetime(2026, 12, 14, 20, tzinfo=UTC).timestamp()

    def time(self) -> float:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.current += seconds

    def iso(self) -> str:
        return datetime.fromtimestamp(self.current, UTC).isoformat(timespec="seconds")


def response(data, status=200, **headers):
    return Mock(status_code=status, headers=headers, content=json.dumps(data).encode("utf-8"))


@pytest.fixture
def source(tmp_path, monkeypatch):
    clock = Clock()
    get = Mock()
    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(api_client, "time", clock)
    for module in (api_client, backfill, collector):
        monkeypatch.setattr(module, "DATA", tmp_path)
    for module in (backfill, collector):
        monkeypatch.setattr(module, "utc_now", clock.iso)
    with closing(connect(tmp_path / "test.sqlite3")) as conn:
        yield conn, get, clock


def market(url, **kwargs):
    if "/prices/" in url:
        return response([{
            "item_id": "T4_LEATHER", "city": "Martlock", "quality": 1,
            "sell_price_min": 417, "sell_price_min_date": "2026-12-14T19:19:00",
            "sell_price_max": 503, "sell_price_max_date": "2026-12-14T19:20:00",
            "buy_price_min": 0, "buy_price_min_date": "0001-01-01T00:00:00",
            "buy_price_max": 300, "buy_price_max_date": "2026-12-10T18:00:00",
        }])
    if "/gold." in url:
        return response([
            {"timestamp": "2026-12-14T19:00:00", "price": 10111},
            {"timestamp": "2026-12-14T18:00:00", "price": 0},
            {"timestamp": "2026-12-15T00:00:00", "price": 9000},
        ])
    assert "/history/" in url
    return response([{
        "item_id": "T4_LEATHER", "location": "Martlock", "quality": 1,
        "data": [
            {"timestamp": "2026-12-11T00:00:00", "item_count": 1, "avg_price": 99},
            {"timestamp": "2026-12-13T00:00:00", "item_count": 150, "avg_price": 400},
            {"timestamp": "2026-12-14T00:00:00", "item_count": 0, "avg_price": 0},
        ],
    }])


def test_collection_and_cache(source, tmp_path):
    conn, get, clock = source
    get.side_effect = market
    counts = collector.collect(conn, **SCOPE)
    assert counts == {key: 1 for key in ("price_snapshots", "gold_history", "history_hourly", "history_daily")}
    assert get.call_count == 4
    assert clock.time() >= Clock.current + 3
    assert collector.collect(conn, **SCOPE) == counts
    assert get.call_count == 4
    assert conn.execute("SELECT COUNT(*) FROM price_snapshots").fetchone()[0] == 1
    quote = conn.execute("SELECT * FROM price_snapshots").fetchone()
    assert quote["captured_at"] == "2026-12-14T20:00:00+00:00"
    assert quote["sell_price_min_date"] == "2026-12-14T19:19:00+00:00"
    assert quote["buy_price_min"] is None and quote["buy_price_min_date"] is None
    assert conn.execute("SELECT COUNT(*) FROM collector_runs WHERE status='ok'").fetchone()[0] == 2
    assert "Martlock" in (tmp_path / "frescura.csv").read_text(encoding="utf-8-sig")
    report = collector.freshness(conn, ["T4_LEATHER"], ["Martlock", "Thetford"], [1], 12)
    assert report[0]["sell_status"] == "fresco" and report[0]["buy_status"] == "antiguo"
    assert report[1]["buy_status"] == "sin dato"
    clock.sleep(5 * 86400)
    collector.collect(conn, **SCOPE)
    assert "date=2026-12-12" in get.call_args.args[0]
    assert "end_date=2026-12-20" in get.call_args.args[0]
    assert conn.execute("SELECT COUNT(*) FROM price_snapshots").fetchone()[0] == 2


def test_backfill_windows_preserve_history(source):
    conn, get, clock = source
    get.side_effect = market
    counts = backfill.backfill(conn, 31, **SCOPE)
    assert get.call_count == 6 and counts["price_snapshots"] == 0
    assert counts["history_daily"] == 2 and counts["gold_history"] == 1
    assert "date=2026-11-14" in get.call_args_list[0].args[0]
    assert "date=2026-12-14" in get.call_args_list[3].args[0]
    clock.sleep(120)
    get.side_effect = None
    get.return_value = response([])
    backfill.backfill(conn, 31, **SCOPE)
    assert conn.execute("SELECT SUM(item_count) FROM history_daily").fetchone()[0] == 151
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_audit_error(source):
    conn, get, _ = source
    get.return_value = response([], 404)
    with pytest.raises(APIError, match="404"):
        collector.collect(conn, **SCOPE)
    assert get.call_count == 1
    run = conn.execute("SELECT * FROM collector_runs").fetchone()
    assert run["status"] == "error" and run["finished_at"]
    assert "404" in run["details"]


def test_rate_limit_and_retry(source):
    _, get, clock = source
    reset = int(clock.time()) + 17
    get.side_effect = [
        response([], 429, **{"RateLimit-Reset": str(reset)}), response([], 503),
        requests.Timeout(), response([]),
    ]
    with closing(MarketClient()) as client:
        assert "gzip" in client.session.headers["Accept-Encoding"]
        assert client.session.headers["User-Agent"] == client.cfg["user_agent"]
        client.gold("2026-12-01", "2026-12-02")
    assert clock.time() >= reset + 2 + 4
    assert get.call_count == 4


def test_batches_and_invalid_ids(source, monkeypatch):
    _, get, _ = source
    get.return_value = response([])
    with closing(MarketClient()) as client:
        items = ["T4_HIDE", "T4_LEATHER_LEVEL3@3", "T4_BAG"]
        limit = len(client.cfg["base_url"]) + 71
        monkeypatch.setitem(client.cfg, "max_url", limit)
        list(client.market_pages("prices", items, ["Fort Sterling"], [1]))
        assert get.call_count > 1
        urls = [call.args[0] for call in get.call_args_list]
        assert all(len(url) <= limit and "Fort%20Sterling" in url for url in urls)
        assert all(any(item in url for url in urls) for item in items)
        with pytest.raises(ValueError):
            list(client.market_pages("prices", ["T4_BAG?city=a"], ["Martlock"], [1]))


def test_utc_and_validation(source):
    conn, get, _ = source
    assert backfill.timestamp("2026-12-14T18:00:00+02:00") == "2026-12-14T16:00:00+00:00"
    assert backfill.timestamp("0001-01-01T00:00:00") is None
    with pytest.raises(ValueError):
        backfill.backfill(conn, 0)
    with pytest.raises(ValueError):
        collector.collect(conn, qualities=[0])
    assert get.call_count == 0
