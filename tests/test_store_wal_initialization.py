"""A real, private SQLite file exposes contention during the initial WAL change."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from kirabridge.task_manager import store as module


def lock_rollback_journal(path):
    with closing(module.Store(path)) as store:
        assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    writer = sqlite3.connect(path, isolation_level=None)
    assert writer.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
    writer.execute("BEGIN IMMEDIATE")
    return writer


def controlled_clock(monkeypatch, on_sleep=lambda: None):
    clock = SimpleNamespace(now=0.0)

    def sleep(seconds):
        clock.now += seconds
        on_sleep()

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    return clock


def track_connections(monkeypatch):
    opened = []

    def connect(*args, **kwargs):
        connection = sqlite3.connect(*args, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(
        module,
        "sqlite3",
        SimpleNamespace(
            connect=connect,
            OperationalError=sqlite3.OperationalError,
            Row=sqlite3.Row,
            SQLITE_BUSY=sqlite3.SQLITE_BUSY,
        ),
    )
    return opened


def test_store_initialization_waits_for_real_sqlite_writer(tmp_path, monkeypatch):
    path = tmp_path / "state/bridge.sqlite3"
    with closing(lock_rollback_journal(path)) as writer:
        clock = controlled_clock(monkeypatch, writer.rollback)
        with closing(module.Store(path)) as store:
            assert clock.now > 0
            assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert store.db.execute("PRAGMA user_version").fetchone()[0] == module.SCHEMA_VERSION
            assert store.db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_store_closes_connection_when_wal_stays_busy(tmp_path, monkeypatch):
    path = tmp_path / "state/bridge.sqlite3"
    with closing(lock_rollback_journal(path)):
        clock = controlled_clock(monkeypatch)
        opened = track_connections(monkeypatch)
        with pytest.raises(sqlite3.OperationalError) as caught:
            module.Store(path)
        assert caught.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
        assert clock.now == pytest.approx(5)
        assert len(opened) == 1
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            opened[0].execute("SELECT 1")


def test_store_does_not_retry_non_database_file(tmp_path, monkeypatch):
    path = tmp_path / "state/bridge.sqlite3"
    with closing(module.Store(path)):
        pass
    path.write_bytes(b"invalid SQLite file\n")
    clock = controlled_clock(monkeypatch)
    opened = track_connections(monkeypatch)
    with pytest.raises(sqlite3.DatabaseError) as caught:
        module.Store(path)
    assert caught.value.sqlite_errorcode == sqlite3.SQLITE_NOTADB
    assert clock.now == 0
    assert len(opened) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        opened[0].execute("SELECT 1")
