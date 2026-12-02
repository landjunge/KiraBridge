"""P0 10.11.: lossless diagnostic FIFO, bounded task results, stale/capped queues."""

import asyncio
import json
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import request, submit

from kirabridge import diagnostic_retention, legacy_diagnostic_archive
from kirabridge.audit_manager import verify
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.models import BridgeError, canonical, digest
from kirabridge.diagnostics import AuditObserver, export_audit
from kirabridge.storage_compaction import compact, restore
from kirabridge.task_manager.store import MESSAGE_SCHEMA, SCHEMA, SCHEMA_VERSION, Store


def hot_diagnostics(store):
    return store.db.execute("SELECT count(*) FROM audit WHERE kind LIKE 'diagnostic.%'").fetchone()[
        0
    ]


def _legacy_store(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)
    db = sqlite3.connect(path, isolation_level=None)
    db.executescript(SCHEMA + MESSAGE_SCHEMA)
    store = Store.__new__(Store)
    store.db = db
    return store


def test_20000_diagnostics_migrate_fifo_with_original_audit_rows(config, monkeypatch):
    config.diagnostics.max_records = 20000  # accepted legacy setting
    path = config.state_path / "bridge.sqlite3"
    legacy = _legacy_store(path)
    monkeypatch.setattr(time, "time", lambda: 1700000000.0)  # all timestamps equal
    with legacy.transaction():
        for index in range(20000):
            legacy.audit("diagnostic.connection", "local", None, {"index": index})
            if index % 1000 == 0:
                legacy.audit("control.window_authorized", "local", None, {"index": index})
    original = legacy.db.execute("SELECT * FROM audit ORDER BY seq").fetchall()
    legacy.close()

    reopened = Bridge(config)
    try:
        db = reopened.store.db
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 3
        assert (
            reopened.diagnostics.status()["max_records"] == hot_diagnostics(reopened.store) == 5000
        )
        assert [
            tuple(row) for row in db.execute("SELECT * FROM audit_retained ORDER BY seq")
        ] == original
        assert [
            row[0] for row in db.execute("SELECT seq FROM diagnostic_archive ORDER BY seq")
        ] == [row[0] for row in original if row[2] == "diagnostic.connection"][:15000]
        assert (
            db.execute(
                "SELECT count(*) FROM audit WHERE kind='control.window_authorized'"
            ).fetchone()[0]
            == 20
        )
        assert verify(reopened.store) == {
            "valid": True,
            "records": len(original),
            "head": original[-1][-1],
        }
    finally:
        reopened.store.close()


def test_failed_v2_archive_copy_rolls_back_schema_and_data(config, monkeypatch):
    path = config.state_path / "bridge.sqlite3"
    legacy = _legacy_store(path)
    with legacy.transaction():
        for index in range(15):
            legacy.audit("diagnostic.connection", "local", None, {"index": index})
    original = legacy.db.execute("SELECT * FROM audit").fetchall()
    legacy.close()
    monkeypatch.setattr("kirabridge.task_manager.store.ACTIVE_LIMIT", 10)

    def fail_copy(db, limit, now):
        diagnostic_retention.archive_overflow(db, limit, now)
        raise OSError("simulated migration interruption")

    monkeypatch.setattr("kirabridge.task_manager.store.archive_overflow", fail_copy)
    with pytest.raises(OSError, match="migration interruption"):
        Store(path)
    with sqlite3.connect(path) as old_reader:
        assert old_reader.execute("PRAGMA user_version").fetchone()[0] == 2
        assert old_reader.execute("SELECT * FROM audit").fetchall() == original
        assert (
            old_reader.execute(
                "SELECT 1 FROM sqlite_master WHERE name='diagnostic_archive'"
            ).fetchone()
            is None
        )


def test_unconfirmed_archive_copy_never_removes_active_rows(bridge, config):
    config.diagnostics.max_records = 10
    observer = AuditObserver(config, "local", bridge.runtime, bridge.store)
    for index in range(10):
        assert observer("connection", {"connection_id": str(index)})
    with bridge.store.transaction():
        bridge.store.db.execute(
            "CREATE TRIGGER fail_archive BEFORE INSERT ON diagnostic_archive "
            "BEGIN SELECT RAISE(IGNORE); END"
        )
    before = verify(bridge.store)
    assert not observer("connection", {"connection_id": "10"})
    assert observer.dropped == 1 and observer.archived == 0
    assert verify(bridge.store) == before
    assert hot_diagnostics(bridge.store) == 10
    assert not bridge.store.db.execute("SELECT 1 FROM diagnostic_archive").fetchall()
    bridge.store.db.execute("DROP TRIGGER fail_archive")
    assert observer("connection", {"connection_id": "10"})
    assert observer.archived == 1 and verify(bridge.store)["records"] == 11
    assert bridge.store.db.execute("SELECT seq FROM diagnostic_archive").fetchone()[0] == 1


def test_concurrent_diagnostics_keep_one_fifo(bridge, config):
    config.diagnostics.max_records = 10

    def write(principal):
        observer = AuditObserver(config, principal, bridge.runtime)
        try:
            for index in range(20):
                assert observer("connection", {"connection_id": str(index)})
        finally:
            observer.close()

    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(write, ("local", "other")))
    assert hot_diagnostics(bridge.store) == 10
    assert [
        r[0] for r in bridge.store.db.execute("SELECT seq FROM diagnostic_archive ORDER BY seq")
    ] == list(range(1, 31))
    assert verify(bridge.store)["records"] == 40


async def test_large_result_is_stored_bounded_and_resolved_transparently(bridge, config):
    root = config.principals["local"].roots[0]
    text = "x" * 60000
    path = f"{root}/large.txt"
    Path(path).write_text(text)
    value = request("file.read", {"path": path}, task_id="large-read")
    submit(bridge, value)
    async with bridge:
        task = await bridge.tasks.wait("local", value.task_id, 5)
        assert task["state"] == "completed" and task["result"]["text"] == text
        assert task["result"]["output_status"] == "available"
        stored = bridge.store.db.execute("SELECT result FROM tasks WHERE id=?", ("large-read",))
        assert len(stored.fetchone()[0]) < 4096
        kinds = bridge.store.db.execute("SELECT DISTINCT kind FROM output_snapshots").fetchall()
        assert {k[0] for k in kinds} == {"task_result"}
        assert verify(bridge.store)["valid"]


def age(bridge, task_id, seconds):
    db = bridge.store.db
    db.execute("UPDATE tasks SET created=created-? WHERE id=?", (seconds, task_id))
    db.execute("UPDATE events SET at=at-? WHERE task_id=?", (seconds, task_id))


def started(bridge, task_id):
    return bridge.store.db.execute(
        "SELECT count(*) FROM events WHERE task_id=? AND state IN ('accepted','running')",
        (task_id,),
    ).fetchone()[0]


async def test_undelivered_task_done_directly_is_never_executed_late(bridge, config):
    root = config.principals["local"].roots[0]
    target = f"{root}/result.txt"
    value = request("file.write", {"path": target, "text": "from queue A"}, task_id="a")
    submit(bridge, value)
    # Delivery did not happen; the same work was then done in the visible terminal.
    Path(target).write_text("done directly")
    age(bridge, "a", config.queue_stale_seconds + 60)
    async with bridge:
        task = await bridge.tasks.wait("local", "a", 3)
        assert task["state"] == "blocked"
        assert task["evidence"]["reason"] == "stale_queue_expired"
        assert task["evidence"]["automatic_retry"] is False and started(bridge, "a") == 0
    assert Path(target).read_text() == "done directly"


async def test_waiting_cap_rejects_new_task_and_never_cancels_existing(bridge, config):
    config.max_queued = 3
    for index in range(3):
        submit(
            bridge,
            request(
                "file.list", {"path": config.principals["local"].roots[0]}, task_id=f"q{index}"
            ),
        )
    with pytest.raises(BridgeError) as refused:
        submit(
            bridge,
            request("file.list", {"path": config.principals["local"].roots[0]}, task_id="q-new"),
        )
    assert refused.value.code == "queue_full"
    for index in range(3):
        assert bridge.store.get(f"q{index}")["state"] == "queued"
    assert (
        bridge.store.db.execute("SELECT count(*) FROM tasks WHERE state='cancelled'").fetchone()[0]
        == 0
    )
    assert (
        bridge.store.db.execute(
            "SELECT count(*) FROM audit WHERE kind='task.superseded_by_queue_cap'"
        ).fetchone()[0]
        == 0
    )
    assert bridge.store.db.execute("SELECT count(*) FROM tasks WHERE id='q-new'").fetchone()[0] == 0
    async with bridge:
        for index in range(3):
            assert (await bridge.tasks.wait("local", f"q{index}", 5))["state"] == "completed"
        assert all(started(bridge, f"q{index}") for index in range(3))
    again = Bridge(config)  # restart: completed work is retained, not revived
    try:
        async with again:
            await asyncio.sleep(0.5)
            for index in range(3):
                assert again.store.get(f"q{index}")["state"] == "completed"
            assert verify(again.store)["valid"]
    finally:
        again.store.close()


def test_compaction_is_backed_up_reversible_and_keeps_unknown(bridge, tmp_path):
    db = bridge.store.db
    big = {"text": "y" * 50000, "content_sha256": "abc", "scope": "file"}
    now = time.time()
    for task_id, state in (("done", "completed"), ("open", "unknown")):
        db.execute(
            "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,state,created,"
            "updated,result) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (task_id, "local", task_id, "h", "file.read", "{}", state, now, now, canonical(big)),
        )
    with bridge.store.transaction():
        bridge.store.audit("test.seed", "local", None, {})
    original = {r[0]: r[1] for r in db.execute("SELECT id,result FROM tasks")}
    path = bridge.config.state_path / "bridge.sqlite3"
    bridge.store.close()
    report = compact(path, tmp_path / "backup", apply=True)
    assert report["tasks"] == 1 and report["audit_after"]["valid"]
    assert (
        len(report["backup_sha256"]) == 64 and report["db_bytes_after"] < report["db_bytes_before"]
    )
    reopened = Bridge(bridge.config)
    try:
        rows = {r[0]: r[1] for r in reopened.store.db.execute("SELECT id,result FROM tasks")}
        assert rows["open"] == original["open"]  # UNKNOWN stays byte-identical
        assert json.loads(rows["done"])["output_archived"]["fields"] == ["text"]
    finally:
        reopened.store.close()
    assert restore(path, report["manifest"])["audit"]["valid"]
    reopened = Bridge(bridge.config)
    try:
        rows = {r[0]: r[1] for r in reopened.store.db.execute("SELECT id,result FROM tasks")}
        assert rows == original
    finally:
        reopened.store.close()


async def test_audit_cli_keeps_expired_archive_until_dispatcher_starts(bridge, config, tmp_path):
    db = bridge.store.db
    with bridge.store.transaction():
        for index in range(13):
            bridge.store.audit("diagnostic.connection", "local", None, {"index": index})
        assert (
            diagnostic_retention.archive_overflow(
                db, 10, time.time() - diagnostic_retention.ARCHIVE_MAX_AGE - 1
            )
            == 3
        )

    config_path = tmp_path / "audit.toml"
    config_path.write_text("data_dir = " + json.dumps(str(config.state_path)) + "\n")
    output = tmp_path / "audit.json"
    result = await asyncio.to_thread(
        subprocess.check_output,
        [
            sys.executable,
            "-m",
            "kirabridge.cli",
            "--config",
            str(config_path),
            "audit",
            "--export",
            str(output),
            "--limit",
            "3",
        ],
        text=True,
        timeout=15,
    )
    assert json.loads(result)["database_pruned"] is False
    exported = json.loads(output.read_text())
    assert [entry["seq"] for entry in exported["records"]] == [1, 2, 3]
    assert exported["expired_ranges"] == []
    assert db.execute("SELECT count(*) FROM diagnostic_archive").fetchone()[0] == 3

    async with bridge, asyncio.timeout(5):
        while db.execute("SELECT 1 FROM diagnostic_archive LIMIT 1").fetchone():
            await asyncio.sleep(0.01)
        checked = verify(bridge.store)
        assert checked["valid"] and checked["expired_diagnostics"] == 3


async def test_expiry_runs_on_idle_and_preserves_audited_hash_boundaries(
    bridge, config, monkeypatch, tmp_path
):
    async def no_cli_probe(*args, **kwargs):
        return []

    monkeypatch.setattr("kirabridge.agent_manager.cli_versions.inventory", no_cli_probe)
    config.diagnostics.max_records = 10
    time_now = 1700000000.0
    monotonic_now = time.monotonic()
    monkeypatch.setattr(time, "time", lambda: time_now)
    monkeypatch.setattr(time, "monotonic", lambda: monotonic_now)
    observer = AuditObserver(config, "local", bridge.runtime, bridge.store)
    for index in range(15):
        assert observer("connection", {"connection_id": str(index)})
        if index in {1, 3}:
            with bridge.store.transaction():
                bridge.store.audit("task.accepted", "local", f"task-{index}", {})
    db = bridge.store.db
    head = verify(bridge.store)["head"]
    time_now += diagnostic_retention.ARCHIVE_MAX_AGE - 1
    bridge.tasks.maintenance()
    assert db.execute("SELECT count(*) FROM diagnostic_archive").fetchone()[0] == 5
    time_now += 1
    original_metadata = db.execute(
        "SELECT metadata FROM diagnostic_archive WHERE seq=1"
    ).fetchone()[0]
    db.execute("UPDATE diagnostic_archive SET metadata='{}' WHERE seq=1")
    monotonic_now += 30
    bridge.tasks.maintenance()
    assert db.execute("SELECT count(*) FROM diagnostic_archive").fetchone()[0] == 5
    assert bridge.diagnostics.status()["maintenance_error"] == "diagnostic_archive_invalid"
    db.execute("UPDATE diagnostic_archive SET metadata=? WHERE seq=1", (original_metadata,))
    # The next idle maintenance pass retries with no diagnostic write.
    monotonic_now += 30
    bridge.tasks.maintenance()
    await bridge._cli_version_probe_task
    assert db.execute("SELECT count(*) FROM diagnostic_archive").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM audit WHERE kind='task.accepted'").fetchone()[0] == 2
    proofs = db.execute(
        "SELECT first_seq,last_seq FROM diagnostic_archive_expired ORDER BY first_seq"
    )
    assert [tuple(row) for row in proofs] == [(1, 2), (4, 5), (7, 7)]
    receipt = db.execute(
        "SELECT seq,previous FROM audit WHERE kind=?", (diagnostic_retention.EXPIRY_KIND,)
    ).fetchone()
    assert receipt["previous"] == head
    assert verify(bridge.store)["expired_diagnostics"] == 5

    file = tmp_path / "audit.json"
    exported = export_audit(bridge.store, file, after=1, limit=1)
    assert exported["next_cursor"] == 2 and exported["exported_expired_ranges"] == 1
    assert json.loads(file.read_text())["expired_ranges"][0]["receipt_seq"] == receipt["seq"]
    reopened = Store(config.state_path / "bridge.sqlite3")
    try:
        assert observer("connection", {"connection_id": "after-reopen"})
        assert verify(reopened)["valid"]
        time_now += diagnostic_retention.ARCHIVE_MAX_AGE
        bridge.diagnostics.maintain()
        assert verify(reopened)["expired_diagnostics"] == 6
        db.execute(
            "UPDATE diagnostic_archive_expired SET receipt_seq=? WHERE first_seq=1",
            (receipt["seq"] - 1,),
        )
        assert not verify(reopened)["valid"]
    finally:
        reopened.close()


def test_legacy_expiry_retries_after_confirmed_receipt(bridge, config, monkeypatch):
    def legacy_record(seq, previous, at):
        record = {
            "seq": seq,
            "kind": "diagnostic.connection",
            "principal": "local",
            "task_id": None,
            "metadata": {},
            "previous": previous,
            "at": at,
        }
        return {**record, "hash": digest(record)}

    old = time.time() - diagnostic_retention.ARCHIVE_MAX_AGE - 60
    first = legacy_record(1, "0" * 64, old)
    current = config.state_path / legacy_diagnostic_archive.ARCHIVE
    current.write_text(canonical(first) + "\n")
    unlink = Path.unlink

    def failed_unlink(path):
        if path == current:
            raise OSError("simulated unlink interruption")
        unlink(path)

    monkeypatch.setattr(Path, "unlink", failed_unlink)
    bridge.diagnostics.maintain()
    assert current.exists() and bridge.diagnostics.status()["maintenance_error"]
    receipts = bridge.store.db.execute(
        "SELECT count(*) FROM audit WHERE kind=?", (legacy_diagnostic_archive.EXPIRY_KIND,)
    ).fetchone()[0]
    assert receipts == 1 and verify(bridge.store)["valid"]
    monkeypatch.setattr(Path, "unlink", unlink)
    bridge.diagnostics.maintain()
    assert not current.exists() and bridge.diagnostics.status()["maintenance_error"] is None
    assert verify(bridge.store)["records"] == 1


def test_legacy_expiry_refuses_a_segment_changed_after_its_rotation_receipt(bridge, config):
    import hashlib

    path = config.state_path / "diagnostic-archive.000000000001.jsonl"
    record = {
        "seq": 1,
        "kind": "diagnostic.connection",
        "principal": "local",
        "task_id": None,
        "metadata": {"original": True},
        "previous": "0" * 64,
        "at": time.time() - diagnostic_retention.ARCHIVE_MAX_AGE - 60,
    }
    original_hash = digest(record)
    original = canonical({**record, "hash": original_hash}) + "\n"
    with bridge.store.transaction():
        bridge.store.audit(
            legacy_diagnostic_archive.ROTATED_KIND,
            "local",
            None,
            {
                "segment": path.name,
                "segment_sha256": hashlib.sha256(original.encode()).hexdigest(),
                "last_seq": 1,
                "last_hash": original_hash,
            },
        )
    altered = {**record, "metadata": {"original": False}}
    path.write_text(canonical({**altered, "hash": digest(altered)}) + "\n")
    bridge.diagnostics.maintain()
    assert path.exists() and bridge.diagnostics.status()["maintenance_error"]
    assert verify(bridge.store)["records"] == 1
    path.write_text(original)
    bridge.diagnostics.maintain()
    assert not path.exists() and verify(bridge.store)["records"] == 2
