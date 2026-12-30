"""Private local attempt register. No prompts, paths, app contents or executable actions."""

import json
import os
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

_NAME = "experience.sqlite3"
_SIDECARS = ("-journal", "-wal", "-shm")
_ID = re.compile("[0-9a-f]{64}")
_IDS = ("attempt", "task", "binding", "subject", "environment")
_FIELDS = {*_IDS, "format", "platform", "state", "category", "elapsed_ms"}
_NOTE = {"issue", "steps", "alternative", "completed", "elapsed_ms"}
_PLATFORMS = {"macos", "windows", "linux", "web", "unknown"}
_STATES = set("checked returned partial blocked unclear aborted failed pending".split())
_CATEGORIES = {
    "none",
    "unavailable",
    "uncertain",
    "mismatch",
    "wrong_target",
    "mask_miss",
    "ambiguous",
    "interrupted",
    "failed",
    "unbound",
}
_ISSUES = {
    "ok",
    "mask_miss",
    "wrong_hit",
    "miss",
    "mismatch",
    "wrong_target",
    "slow",
    "ambiguous",
    "uncertain",
    "unavailable",
    "partial",
}


def _require(condition):
    if not condition:
        raise ValueError("Invalid card experience")


def _id(value):
    _require(type(value) is str and _ID.fullmatch(value))


def _choice(value, choices):
    _require(type(value) is str and value in choices)


def _duration(value):
    _require(type(value) is int and 0 <= value <= 86_400_000)


def _record(record):
    _require(type(record) is dict and record.keys() == _FIELDS)
    _require(record["format"] == "kb-card-attempt/1")
    for key in _IDS:
        _id(record[key])
    _choice(record["platform"], _PLATFORMS)
    _choice(record["state"], _STATES)
    _choice(record["category"], _CATEGORIES)
    _duration(record["elapsed_ms"])


def _annotation(attempt, note):
    _require(type(note) is dict and note.keys() == _NOTE)
    _choice(note["issue"], _ISSUES)
    _require(note["completed"] is None or type(note["completed"]) is bool)
    if note["elapsed_ms"] is not None:
        _duration(note["elapsed_ms"])
    steps = note["steps"]
    _require(type(steps) is list and len(steps) <= 16)
    for step in steps:
        _id(step)
    _require(len(set(steps)) == len(steps) and (not steps or attempt in steps))
    alternative = note["alternative"]
    if alternative is not None:
        _id(alternative)
        _require(alternative != attempt)
        _require(not steps or alternative in steps[steps.index(attempt) + 1 :])


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _posix_path(root, create):
    # Check ancestors before any mkdir. Never re-permission an existing user's directory.
    for folder in (*reversed(root.parents), root):
        try:
            info = folder.lstat()
        except FileNotFoundError:
            if not create:
                return None
            try:
                folder.mkdir(mode=0o700)
            except FileExistsError:  # concurrent first writer
                pass
            info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise PermissionError("Unsafe card experience directory")
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("Card experience directory must be private")
    path = root / _NAME
    for suffix in (*_SIDECARS, ""):
        entry = root / (_NAME + suffix)
        try:
            info = entry.lstat()
        except FileNotFoundError:
            if suffix:
                continue
            if not create:
                return None
            # Opening and closing an existing SQLite file can drop this process's locks.
            try:
                os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
            except FileExistsError:
                pass
            info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise PermissionError("Unsafe card experience file")
    return path


def _windows_path(root, create):
    from kirabridge.bridge_core.models import BridgeError
    from kirabridge.platform_adapters.windows.filesystem_security import WindowsFiles

    try:
        files = WindowsFiles()
        if create:
            files.ensure_directory(root)
        else:
            files.close(files.open(root, directory=True))
        for suffix in _SIDECARS:
            try:
                files.close(files.open(root / (_NAME + suffix)))
            except FileNotFoundError:
                pass
        path = root / _NAME
        files.close(files.open(path, write=create, create=create))
        return path
    except FileNotFoundError:
        if not create:
            return None
        raise
    except BridgeError as exc:
        raise PermissionError("Unsafe card experience storage") from exc


@contextmanager
def _connection(root, *, write=False, create=False):
    root = Path(root).absolute()
    _require(".." not in root.parts)
    path = (_windows_path if os.name == "nt" else _posix_path)(root, create)
    if path is None:
        yield None
        return
    uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25, isolation_level=None)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            if not create:
                yield None
                return
            db.execute(
                "CREATE TABLE attempts (owner TEXT NOT NULL, attempt TEXT NOT NULL, "
                "binding TEXT NOT NULL, subject TEXT NOT NULL, state TEXT NOT NULL, "
                "issue TEXT, record BLOB NOT NULL, "
                "note BLOB, created INTEGER NOT NULL, changed INTEGER NOT NULL, "
                "PRIMARY KEY(owner,attempt), "
                "UNIQUE(owner,changed)) WITHOUT ROWID"
            )
            db.execute("CREATE INDEX summaries ON attempts(owner,binding,subject,state,issue)")
            db.execute("PRAGMA user_version=1")
        elif version != 1:
            raise ValueError("Unsupported card experience database")
        yield db


def _read(row):
    if row is None:
        raise LookupError("Card attempt not found")
    record = json.loads(row[0])
    _record(record)
    if row[1] is not None:
        note = json.loads(row[1])
        _annotation(record["attempt"], note)
        record["note"] = note
    return record


def _row(db, owner, attempt):
    if db is None:
        return None
    return db.execute(
        "SELECT record,note,created FROM attempts WHERE owner=? AND attempt=?", (owner, attempt)
    ).fetchone()


def _next(db, owner):
    # The write lock covers allocation and mutation. No gaps from other owners or replays.
    return db.execute(
        "SELECT COALESCE(MAX(changed),0)+1 FROM attempts WHERE owner=?", (owner,)
    ).fetchone()[0]


def save(root: Path, owner: str, record: dict) -> dict:
    _id(owner)
    _record(record)
    raw = _encode(record)
    attempt = record["attempt"]
    with _connection(root, write=True, create=True) as db:
        row = _row(db, owner, attempt)
        if row is not None:
            if row[0] != raw:
                raise ValueError("Card attempt conflict")
            return _read(row)
        seq = _next(db, owner)
        db.execute(
            "INSERT INTO attempts(owner,attempt,binding,subject,state,record,created,changed) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (owner, attempt, record["binding"], record["subject"], record["state"], raw, seq, seq),
        )
    return json.loads(raw)


def annotate(root: Path, owner: str, attempt: str, note: dict) -> dict:
    _id(owner)
    _id(attempt)
    _annotation(attempt, note)
    raw = _encode(note)
    with _connection(root, write=True) as db:
        row = _row(db, owner, attempt)
        record = _read(row)
        if row[1] is not None:
            if row[1] != raw:
                raise ValueError("Card annotation conflict")
            return record
        references = note["steps"]
        if not references and note["alternative"] is not None:
            references = [attempt, note["alternative"]]
        previous = 0
        for ref in references:
            step = _row(db, owner, ref)
            other = _read(step)
            _require(other["environment"] == record["environment"])
            _require(step[2] > previous)
            previous = step[2]
        db.execute(
            "UPDATE attempts SET note=?,issue=?,changed=? WHERE owner=? AND attempt=?",
            (raw, note["issue"], _next(db, owner), owner, attempt),
        )
    return {**record, "note": json.loads(raw)}


def lookup(root: Path, owner: str, attempts: list[str]) -> list[dict]:
    _id(owner)
    _require(type(attempts) is list)
    for attempt in attempts:
        _id(attempt)
    with _connection(root) as db:
        return [_read(_row(db, owner, attempt)) for attempt in attempts]


def counts(root: Path, owner: str, bindings: list[str], *, by_step=False) -> dict[str, dict]:
    _id(owner)
    _require(type(bindings) is list)
    for binding in bindings:
        _id(binding)
    unique = list(dict.fromkeys(bindings))
    result = {}
    with _connection(root) as db:
        if db is None:
            return {}
        for start in range(0, len(unique), 500):
            chunk = unique[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            for binding, subject, state, issue, n in db.execute(
                "SELECT binding,subject,state,issue,count(*) FROM attempts WHERE owner=? "
                f"AND binding IN ({marks}) GROUP BY binding,subject,state,issue",
                (owner, *chunk),
            ):
                summary = result.setdefault(binding, {"states": {}, "issues": {}})
                if by_step:
                    summary = (
                        result[binding]
                        .setdefault("steps", {})
                        .setdefault(subject, {"states": {}, "issues": {}})
                    )
                _choice(state, _STATES)
                states = summary["states"]
                states[state] = states.get(state, 0) + n
                if issue is not None:
                    _choice(issue, _ISSUES)
                    issues = summary["issues"]
                    issues[issue] = issues.get(issue, 0) + n
    return result


def export(root: Path, owner: str, after: int = 0, limit: int = 200) -> dict:
    _id(owner)
    _require(type(after) is int and 0 <= after < 2**63)
    _require(type(limit) is int and 0 < limit < 2**63 - 1)
    with _connection(root) as db:
        if db is None:
            return {"records": [], "next": after, "more": False}
        rows = db.execute(
            "SELECT record,note,changed FROM attempts "
            "WHERE owner=? AND changed>? ORDER BY changed LIMIT ?",
            (owner, after, limit + 1),
        ).fetchall()
    page = rows[:limit]
    return {
        "records": [_read(row) for row in page],
        "next": page[-1][2] if page else after,
        "more": len(rows) > limit,
    }
