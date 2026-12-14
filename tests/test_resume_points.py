"""Resume points: what the next agent needs, written into the project's own board."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from kirabridge import resume_points as rp

PROJECT = "/Users/x/KiraBridge"
FINISHED = {"completed", "failed", "blocked", "unknown", "cancelled"}
_SEQ = [0]


class Store:
    """The three tables the join needs, without building a whole bridge."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE tasks (id TEXT PRIMARY KEY, args TEXT, error TEXT);
            CREATE TABLE team_work (id TEXT PRIMARY KEY, title TEXT, state TEXT,
                assignee TEXT, core_task_id TEXT, evidence TEXT, error TEXT,
                created REAL, started REAL, finished REAL, seq INTEGER,
                team_id TEXT DEFAULT 'team');
            CREATE TABLE team_sessions (work_id TEXT, cwd TEXT,
                team_id TEXT DEFAULT 'team', principal TEXT DEFAULT 'qwen');
            """
        )

    def work(self, work_id, *, title, state, cwd=None, error=None, age=0.0, task_id=None):
        created = time.time() - age
        _SEQ[0] += 1
        self.db.execute(
            "INSERT INTO team_work(id,title,state,assignee,core_task_id,evidence,error,"
            "created,started,finished,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                work_id,
                title,
                state,
                "qwen",
                task_id,
                "{}",
                None,
                created,
                created,
                created if state in FINISHED else None,
                _SEQ[0],
            ),
        )
        if task_id:
            self.db.execute(
                "INSERT INTO tasks(id,args,error) VALUES(?,?,?)",
                (task_id, json.dumps({"cwd": cwd} if cwd else {}), error),
            )
        elif cwd:
            self.db.execute("INSERT INTO team_sessions(work_id,cwd) VALUES(?,?)", (work_id, cwd))

    def flush(self):
        self.db.commit()


def orders(store):
    grouped = rp.orders_for_project(store, {"KiraBridge": [PROJECT]}, stale_seconds=3600)
    return grouped.get("KiraBridge", [])


def base_row(**overrides):
    row = {
        "project": "KiraBridge",
        "agents": ["qwen"],
        "agent_running": True,
        "observed_at": time.time(),
        "git": {
            "branch": "main",
            "uncommitted": {"tracked": 2, "untracked": 1, "total": 3},
        },
    }
    row.update(overrides)
    return row


def test_orders_join_through_the_task_cwd_and_the_session_cwd():
    store = Store()
    orders_before = orders(store)
    store.work("w1", title="über Task-cwd", state="running", cwd=PROJECT, task_id="t1")
    store.work("w2", title="über Session-cwd", state="queued_manual", cwd=PROJECT)
    store.work(
        "w3", title="anderes Projekt", state="running", cwd="/Users/x/TollGate", task_id="t3"
    )
    store.flush()

    titles = {item["title"] for item in orders(store)}

    assert orders_before == []
    assert titles == {"über Task-cwd", "über Session-cwd"}


def test_old_open_orders_are_marked_stale_and_carry_their_age():
    store = Store()
    store.work("w1", title="vergessen", state="queued_manual", cwd=PROJECT, age=7200)
    store.flush()

    item = orders(store)[0]

    assert item["stale"] is True and 1.9 < item["age_hours"] < 2.1


def test_order_without_any_time_never_crashes_the_join():
    # Live data has 45 team_work rows with started IS NULL, 4 of them still open.
    # Subtracting None from now raised TypeError, which would end the daemon's
    # refresh loop permanently.
    store = Store()
    store.db.execute(
        "INSERT INTO team_work(id,title,state,assignee,core_task_id,evidence,error,"
        "created,started,finished,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        ("wnull", "ohne Zeit", "queued_manual", "qwen", "tnull", "{}", None, None, None, None, 99),
    )
    store.db.execute(
        "INSERT INTO tasks(id,args,error) VALUES(?,?,?)",
        ("tnull", json.dumps({"cwd": PROJECT}), None),
    )
    store.flush()

    item = orders(store)[0]

    assert item["since"] is None and item["age_hours"] is None
    assert item["stale"] is False


def test_resume_for_survives_an_order_without_a_time():
    store = Store()
    store.db.execute(
        "INSERT INTO team_work(id,title,state,assignee,core_task_id,evidence,error,"
        "created,started,finished,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        ("wnull2", "zeitlos", "queued", "qwen", None, "{}", None, None, None, None, 98),
    )
    store.db.execute("INSERT INTO team_sessions(work_id,cwd) VALUES(?,?)", ("wnull2", PROJECT))
    store.flush()

    resume = rp.resume_for("KiraBridge", base_row(agents=[]), orders(store))

    assert resume["next_step"] == "zeitlos" and resume["open_orders"] == 1


def test_resume_names_the_last_done_step_and_the_next_open_one():
    store = Store()
    store.work("w1", title="Plan geschrieben", state="completed", cwd=PROJECT, task_id="t1")
    store.work("w2", title="Tests ergänzen", state="accepted_manual", cwd=PROJECT)
    store.flush()

    resume = rp.resume_for("KiraBridge", base_row(), orders(store), take_over=["codex"])

    assert resume["last_step"] == "Plan geschrieben"
    assert resume["next_step"] == "Tests ergänzen"
    assert resume["agent"] == "qwen" and resume["agent_running"] is True
    assert resume["claim"] == "offen" and resume["open_orders"] == 1
    assert resume["taking_over"] == ["codex"]
    assert resume["interrupted"] is None


def test_budget_stop_becomes_a_readable_interruption():
    store = Store()
    store.work(
        "w1",
        title="Übersicht bauen",
        state="failed",
        cwd=PROJECT,
        task_id="t1",
        error=json.dumps({"code": "quota_exhausted"}),
    )
    store.flush()

    resume = rp.resume_for("KiraBridge", base_row(agent_running=False, agents=[]), orders(store))

    assert resume["interrupted"] == "Budget aufgebraucht"
    assert resume["next_step"] is None and resume["claim"] == "offen"


def test_finished_work_without_open_orders_claims_done():
    store = Store()
    store.work("w1", title="Fertig", state="completed", cwd=PROJECT, task_id="t1")
    store.flush()

    resume = rp.resume_for("KiraBridge", base_row(), orders(store))

    assert resume["claim"] == "abgeschlossen" and resume["open_orders"] == 0


def test_phase_hash_moves_only_when_the_picture_moves():
    store = Store()
    store.work("w1", title="A", state="running", cwd=PROJECT, task_id="t1")
    store.flush()
    first = rp.resume_for("KiraBridge", base_row(), orders(store))
    same = rp.resume_for(
        "KiraBridge", dict(base_row(), observed_at=time.time() + 500), orders(store)
    )
    moved = rp.resume_for(
        "KiraBridge",
        base_row(),
        orders(store)
        + [
            {
                "id": "w2",
                "title": "B",
                "state": "queued",
                "assignee": "qwen",
                "since": time.time(),
                "age_hours": 0.0,
                "stale": False,
                "error": None,
                "evidence": {},
            }
        ],
    )

    assert first["phase_sha256"] == same["phase_sha256"]
    assert first["phase_sha256"] != moved["phase_sha256"]


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "desk"
    (root / "whiteboard" / "board-1").mkdir(parents=True)
    (root / "threads").mkdir()
    (root / "threads" / "board-1.json").write_text(
        json.dumps({"id": "board-1", "title": "KiraBridge Arbeiten", "status": "active"}),
        encoding="utf-8",
    )
    (root / "state.json").write_text(json.dumps({"current_id": "board-1"}), encoding="utf-8")
    return root


def test_resume_point_is_written_once_per_changed_phase(tmp_path):
    root = _workspace(tmp_path)
    board = root / "whiteboard" / "board-1"
    store = Store()
    store.work("w1", title="A", state="running", cwd=PROJECT, task_id="t1")
    store.flush()
    resume = rp.resume_for("KiraBridge", base_row(), orders(store))

    first = rp.write_resume_point(str(root), "board-1", resume, actor="KiraBridge")
    again = rp.write_resume_point(str(root), "board-1", resume, actor="KiraBridge")

    assert first["written"] is True and first["entry_id"]
    assert again["written"] is False  # same phase, so the board stays quiet
    assert len(list(board.glob("*.json"))) == 1

    store.work("w2", title="B", state="queued_manual", cwd=PROJECT)
    store.flush()
    moved = rp.resume_for("KiraBridge", base_row(), orders(store))
    third = rp.write_resume_point(str(root), "board-1", moved, actor="KiraBridge")

    assert third["written"] is True and len(list(board.glob("*.json"))) == 2
    stored = [json.loads(path.read_text(encoding="utf-8")) for path in board.glob("*.json")]
    keys = {item["external_key"] for item in stored}

    assert keys == {rp.external_key(resume), rp.external_key(moved)}
    assert {item["entry_type"] for item in stored} == {"progress"}
    assert all("[LIVE-RESUME] KiraBridge" in item["content"] for item in stored)
    assert (
        next(item for item in stored if item["external_key"] == rp.external_key(moved))[
            "content"
        ].count("B")
        >= 1
    )


def test_entry_text_carries_every_field_the_next_agent_asked_for(tmp_path):
    store = Store()
    store.work("w1", title="Weitermachen", state="queued_manual", cwd=PROJECT, age=8000)
    store.flush()
    resume = rp.resume_for(
        "KiraBridge",
        base_row(agent_running=False, agents=["codex"]),
        orders(store),
        take_over=["qwen"],
    )

    text = rp.render_entry(resume)

    for marker in (
        "Letzter Schritt:",
        "Nächster Schritt:",
        "Agent:",
        "Lokaler Stand:",
        "Unterbrechung:",
        "Offene Aufträge:",
        "übernehmen könnte:",
        "Zeitstempel:",
    ):
        assert marker in text
    assert "[LIVE-RESUME] KiraBridge" in text
    assert "codex" in text and "Weitermachen" in text


def test_targeted_work_age_uses_the_public_manual_state():
    store = Store()
    for phase in ("queued", "accepted"):
        for age in (60, 7200):
            store.work(
                f"{phase}-{age}", title=phase, state=phase + "_targeted", cwd=PROJECT, age=age
            )
    store.work("done", title="done", state="completed", cwd=PROJECT, age=7200)
    store.flush()
    before = store.db.total_changes
    found = {row["id"]: (row["state"], row["stale"]) for row in orders(store)}
    assert found == {
        "queued-60": ("queued_manual", False),
        "queued-7200": ("queued_manual", True),
        "accepted-60": ("accepted_manual", False),
        "accepted-7200": ("accepted_manual", True),
        "done": ("completed", False),
    }
    assert store.db.total_changes == before


def test_manual_claim_changes_phase_without_using_session_or_elapsed_time():
    store = Store()
    for work_id in ("a", "b"):
        store.work(work_id, title="Same", state="queued_targeted", cwd=PROJECT)
    store.flush()

    def phase():
        return rp.resume_for("KiraBridge", base_row(), orders(store))["phase_sha256"]

    queued = phase()
    store.db.execute("UPDATE team_work SET state='accepted_targeted' WHERE id='a'")
    accepted = phase()
    assert accepted != queued
    store.db.execute(
        "UPDATE team_work SET started=1, evidence=? WHERE id='a'",
        (json.dumps({"worker_session": "codex#2"}),),
    )
    assert phase() == accepted
    store.db.execute("UPDATE team_work SET state='accepted_targeted' WHERE id='b'")
    assert phase() not in {queued, accepted}


def test_project_session_requires_exact_work_team_and_assignee():
    store = Store()
    store.work("target", title="Same", state="queued_targeted")
    store.db.executemany(
        "INSERT INTO team_sessions(work_id,cwd,team_id,principal) VALUES(?,?,?,?)",
        [
            ("other", PROJECT, "team", "qwen"),
            ("target", PROJECT, "foreign", "qwen"),
            ("target", PROJECT, "team", "other"),
        ],
    )
    assert orders(store) == []
    store.db.execute("INSERT INTO team_sessions(work_id,cwd) VALUES(?,?)", ("target", PROJECT))
    assert [item["id"] for item in orders(store)] == ["target"]
