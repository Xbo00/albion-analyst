"""Pruebas del esquema de arranque."""
from contextlib import closing

from albion_analyst.data.db import connect


def test_new_and_existing_database(tmp_path):
    path = tmp_path / "local" / "test.sqlite3"
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO gold_history VALUES ('2026-01-01T00:00:00+00:00', 123)")
    with closing(connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("SELECT price FROM gold_history").fetchone()[0] == 123
