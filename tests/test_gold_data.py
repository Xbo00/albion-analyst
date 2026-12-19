"""Importación auditada de oro con respuestas simuladas, sin consultar AODP."""

import json
from contextlib import closing
from unittest.mock import Mock, call

import pytest

from albion_analyst.data import backfill
from albion_analyst.data.api_client import APIError, MarketClient, Page
from albion_analyst.data.db import connect
from albion_analyst.data.gold import backfill_gold

NOW = "2026-12-18T12:30:00+00:00"


@pytest.fixture
def source(tmp_path, monkeypatch):
    client = Mock(spec=MarketClient)
    monkeypatch.setattr(backfill, "MarketClient", lambda: client)
    monkeypatch.setattr(backfill, "utc_now", lambda: NOW)
    monkeypatch.setattr(backfill, "DATA", tmp_path)
    with closing(connect(tmp_path / "test.sqlite3")) as conn:
        yield conn, client


def page(*pairs):
    return Page(NOW, [{"timestamp": stamp, "price": price} for stamp, price in pairs])


def test_only_gold_utc_boundaries_and_idempotence(source):
    conn, client = source
    before = page(("2026-11-18T00:00:00", 9500), ("2026-12-18T00:00:00", 9000))
    today = page(
        ("2026-12-18T01:00:00+01:00", 10121), ("2026-12-18T00:00:00Z", 10121),
        ("2026-12-18T12:00:00", 10138), ("2026-12-18T13:00:00", 500),
        ("2026-12-18T08:03:00", 500), ("2026-12-18T09:00:00.123", 500),
        ("2026-12-18T10:00:00", 0), ("0001-01-01T00:00:00", 10),
    )
    client.gold.side_effect = [before, today, before, today]
    for _ in range(2):
        assert backfill_gold(conn, days=31) == 3
    assert client.gold.call_args_list == [
        call("2026-11-18", "2026-12-17"), call("2026-12-18", "2026-12-18"),
    ] * 2
    client.market_pages.assert_not_called()
    assert dict(conn.execute("SELECT timestamp,price FROM gold_history")) == {
        "2026-11-18T00:00:00+00:00": 9500, "2026-12-18T00:00:00+00:00": 10121,
        "2026-12-18T12:00:00+00:00": 10138,
    }
    runs = conn.execute("SELECT * FROM collector_runs").fetchall()
    assert len(runs) == 2 and all(r["kind"] == "backfill_gold" and r["status"] == "ok" for r in runs)
    details = json.loads(runs[-1]["details"])
    assert details["rows"]["gold_history"] == 3 and details["received"] == 10
    assert details["gold"] == dict(windows=2, received=10, invalid=2, outside=2, off_hour=2,
                                   duplicates=1, conflict_hours=0, conflict_rows=0)


@pytest.mark.parametrize("only_gold", [True, False])
def test_conflicting_duplicates_preserve_previous_in_both_collectors(source, only_gold):
    conn, client = source
    conn.execute("INSERT INTO gold_history VALUES('2026-12-18T01:00:00+00:00', 8123)")
    conn.execute("INSERT INTO gold_history VALUES('2026-12-18T03:00:00+00:00', 8200)")
    client.gold.return_value = page(
        ("2026-12-18T01:00:00", 99999), ("2026-12-18T01:00:00", 8100),
        ("2026-12-18T02:00:00", 8100), ("2026-12-18T02:00:00", 99999),
        ("2026-12-18T03:00:00", 8210),
    )
    client.market_pages.return_value = []
    count = backfill_gold(conn, 1) if only_gold else backfill.backfill(conn, 1)["gold_history"]
    assert count == 1
    assert dict(conn.execute("SELECT timestamp,price FROM gold_history")) == {
        "2026-12-18T01:00:00+00:00": 8123, "2026-12-18T03:00:00+00:00": 8210,
    }
    stats = json.loads(conn.execute("SELECT details FROM collector_runs").fetchone()[0])["gold"]
    assert stats["conflict_hours"] == 2 and stats["conflict_rows"] == 4


def test_failed_window_leaves_audited_partial_history(source):
    conn, client = source
    client.gold.side_effect = [page(("2026-12-01T00:00:00", 8000)), APIError("Error simulado")]
    with pytest.raises(APIError):
        backfill_gold(conn, 31)
    record = conn.execute("SELECT * FROM collector_runs").fetchone()
    assert record["status"] == "error" and record["finished_at"] == NOW
    assert json.loads(record["details"])["gold"]["windows"] == 1
    assert conn.execute("SELECT price FROM gold_history").fetchone()[0] == 8000


def test_bad_request_never_reaches_network_and_unexpected_schema_is_audited(source):
    conn, client = source
    for days in (0, 3651, 2.5, True, None):
        with pytest.raises(ValueError):
            backfill_gold(conn, days)
    client.gold.assert_not_called()
    client.gold.return_value = Page(NOW, [{"avg_price": 123}])
    with pytest.raises(APIError):
        backfill_gold(conn, 1)
    assert conn.execute("SELECT status FROM collector_runs").fetchone()[0] == "error"
