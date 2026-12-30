"""Offline tests using only synthetic attempts and disposable private directories."""

import os
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from kirabridge.appcards import experience_store as store

OWNER, OTHER = "a" * 64, "b" * 64
A, B, C = "1" * 64, "2" * 64, "3" * 64
BINDING = "4" * 64
RECORD = {
    "format": "kb-card-attempt/1",
    "attempt": A,
    "task": "5" * 64,
    "binding": BINDING,
    "subject": "6" * 64,
    "environment": "7" * 64,
    "platform": "macos",
    "state": "blocked",
    "category": "mask_miss",
    "elapsed_ms": 70,
}
NOTE = {
    "issue": "mask_miss",
    "steps": [A, B],
    "alternative": B,
    "completed": True,
    "elapsed_ms": 300,
}
SOLO = {"issue": "ok", "steps": [], "alternative": None, "completed": None, "elapsed_ms": None}


@pytest.fixture
def root(tmp_path):
    return tmp_path.resolve() / "private #ä"


def test_absent_store_and_reads_create_nothing(root):
    assert store.counts(root, OWNER, [BINDING]) == {}
    assert store.lookup(root, OWNER, []) == []
    assert store.export(root, OWNER, after=8) == {"records": [], "next": 8, "more": False}
    with pytest.raises(LookupError):
        store.lookup(root, OWNER, [A])
    with pytest.raises(LookupError):
        store.annotate(root, OWNER, A, SOLO)
    assert not root.exists()


def test_replay_conflict_order_and_delta_after_annotation(root):
    second = {**RECORD, "attempt": B, "binding": "8" * 64, "platform": "web"}
    assert store.save(root, OWNER, RECORD) == RECORD
    store.save(root, OTHER, {**RECORD, "attempt": C})
    store.save(root, OWNER, second)
    assert store.export(root, OWNER, limit=1) == {"records": [RECORD], "next": 1, "more": True}
    assert store.export(root, OWNER, after=1) == {"records": [second], "next": 2, "more": False}
    annotated = {**RECORD, "note": NOTE}
    assert store.annotate(root, OWNER, A, NOTE) == annotated
    assert store.lookup(root, OWNER, [B, A, B]) == [second, annotated, second]
    assert store.export(root, OWNER)["records"] == [second, annotated]
    assert store.export(root, OWNER, after=2) == {"records": [annotated], "next": 3, "more": False}
    assert store.save(root, OWNER, dict(reversed(RECORD.items()))) == annotated
    assert store.annotate(root, OWNER, A, dict(reversed(NOTE.items()))) == annotated
    with pytest.raises(ValueError):
        store.save(root, OWNER, {**RECORD, "elapsed_ms": 71})
    with pytest.raises(ValueError):
        store.annotate(root, OWNER, A, {**NOTE, "completed": False})
    assert store.export(root, OWNER, after=3) == {"records": [], "next": 3, "more": False}
    assert store.lookup(root, OWNER, [A]) == [annotated]


def test_notes_cannot_bridge_owners_or_environments(root):
    store.save(root, OWNER, RECORD)
    store.save(root, OTHER, {**RECORD, "attempt": B})
    store.save(root, OWNER, {**RECORD, "attempt": C, "environment": "9" * 64})
    with pytest.raises(LookupError):
        store.lookup(root, OWNER, [A, B])
    with pytest.raises(LookupError):
        store.annotate(root, OTHER, A, SOLO)
    for note in (NOTE, {**NOTE, "steps": []}, {**SOLO, "steps": [B, A]}):
        with pytest.raises(LookupError):
            store.annotate(root, OWNER, A, note)
    for note in ({**SOLO, "steps": [A, C]}, {**SOLO, "alternative": C}):
        with pytest.raises(ValueError):
            store.annotate(root, OWNER, A, note)
    assert store.export(root, OWNER)["next"] == 2
    assert store.annotate(root, OWNER, A, SOLO) == {**RECORD, "note": SOLO}


def test_annotation_does_not_change_completion_order(root):
    store.save(root, OWNER, RECORD)
    store.save(root, OWNER, {**RECORD, "attempt": B})
    store.annotate(root, OWNER, A, SOLO)
    for data in ({"steps": [B, A]}, {"alternative": A}):
        with pytest.raises(ValueError):
            store.annotate(root, OWNER, B, {**SOLO, **data})
    store.annotate(root, OWNER, B, {**SOLO, "steps": [A, B]})


def test_counts_only_requested_bindings_for_owner_across_chunks(root):
    store.save(root, OWNER, RECORD)
    store.save(root, OWNER, {**RECORD, "attempt": B, "state": "returned"})
    store.save(root, OWNER, {**RECORD, "attempt": C})
    store.save(root, OWNER, {**RECORD, "attempt": "d" * 64, "binding": "c" * 64})
    store.save(root, OTHER, RECORD)
    store.annotate(root, OWNER, A, NOTE)
    store.annotate(root, OWNER, B, SOLO)
    bindings = [BINDING, *(f"{i:064x}" for i in range(1100)), BINDING]
    assert store.counts(root, OWNER, bindings) == {
        BINDING: {"states": {"blocked": 2, "returned": 1}, "issues": {"mask_miss": 1, "ok": 1}}
    }
    assert store.counts(root, OTHER, bindings) == {
        BINDING: {"states": {"blocked": 1}, "issues": {}}
    }


@pytest.mark.parametrize(
    "change",
    [
        {"format": "kb-card-attempt/2"},
        {"platform": "desktop"},
        {"subject": "A" * 64},
        {"environment": "7" * 63},
        {"binding": None},
        {"attempt": "../path"},
        {"category": "detail"},
        {"state": ["checked"]},
        {"elapsed_ms": True},
        {"elapsed_ms": -1},
        {"elapsed_ms": 86_400_001},
        {"note": SOLO},
        {"text": "never store free text"},
    ],
)
def test_no_free_text_unknown_fields_or_invalid_records(root, change):
    with pytest.raises(ValueError):
        store.save(root, OWNER, {**RECORD, **change})
    assert not root.exists()


@pytest.mark.parametrize(
    "change",
    [
        {"issue": "free text"},
        {"completed": 1},
        {"elapsed_ms": False},
        {"steps": [B]},
        {"steps": [B, A]},
        {"steps": [A]},
        {"steps": [A, B, B]},
        {"steps": [A, B, *(f"{i:064x}" for i in range(15))]},
        {"steps": [A, B, "text"]},
        {"steps": "a"},
        {"alternative": A},
        {"alternative": "text"},
        {"text": "never store free text"},
    ],
)
def test_invalid_annotations_do_not_touch_storage(root, change):
    with pytest.raises(ValueError):
        store.annotate(root, OWNER, A, {**NOTE, **change})
    assert not root.exists()


def test_invalid_owner_ids_and_cursors_fail_before_lookup(root):
    with pytest.raises(ValueError):
        store.save(root, "username", RECORD)
    with pytest.raises(ValueError):
        store.lookup(root, OWNER, ["comment"])
    with pytest.raises(ValueError):
        store.counts(root, OWNER, BINDING)
    for after, limit in [(True, 1), (-1, 200), (0, 0), (0, False)]:
        with pytest.raises(ValueError):
            store.export(root, OWNER, after, limit)
    assert not root.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX links and modes")
@pytest.mark.parametrize("suffix", ["", "-shm", "-wal", "-journal"])
def test_database_and_sqlite_sidecars_cannot_be_links(root, suffix):
    root.mkdir(mode=0o700)
    target = root.parent / "other"
    target.write_bytes(b"untouched")
    (root / ("experience.sqlite3" + suffix)).symlink_to(target)
    with pytest.raises(PermissionError):
        store.save(root, OWNER, RECORD)
    with pytest.raises(PermissionError):
        store.export(root, OWNER)
    assert target.read_bytes() == b"untouched"


@pytest.mark.skipif(os.name == "nt", reason="POSIX links and modes")
def test_owner_only_no_unsafe_ancestors_or_hard_links(root):
    link = root.parent / "alias"
    link.symlink_to(root.parent, target_is_directory=True)
    with pytest.raises(PermissionError):
        store.save(link / root.name, OWNER, RECORD)
    assert not root.exists()
    store.save(root, OWNER, RECORD)
    path = root / "experience.sqlite3"
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    os.link(path, root.parent / "another")
    with pytest.raises(PermissionError):
        store.lookup(root, OWNER, [A])
    (root.parent / "another").unlink()
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        store.save(root, OWNER, RECORD)
    assert stat.S_IMODE(path.stat().st_mode) == 0o644


def test_replayed_writes_are_serialized_and_contention_is_bounded(root):
    with ThreadPoolExecutor(max_workers=4) as workers:
        records = list(workers.map(lambda _: store.save(root, OWNER, RECORD), range(4)))
        assert records == [RECORD] * 4
        list(workers.map(lambda _: store.annotate(root, OWNER, A, SOLO), range(4)))
    assert store.export(root, OWNER)["next"] == 2
    with closing(sqlite3.connect(root / "experience.sqlite3")) as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError):
            store.save(root, OWNER, {**RECORD, "attempt": B})
    assert store.export(root, OWNER)["records"] == [{**RECORD, "note": SOLO}]
