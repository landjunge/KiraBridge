"""The overview is one in-place document: one fetch, one write per real change."""

from __future__ import annotations

import json
import time

import pytest

from kirabridge import live_overview as lo
from kirabridge import threaddesk_dynamic
from kirabridge.bridge_core.models import BridgeError


def row(**overrides):
    base = {
        "project": "KiraBridge",
        "path": "/Users/x/KiraBridge",
        "board_title": "KiraBridge Arbeiten",
        "git": {
            "available": True,
            "branch": "main",
            "local_commit": {"sha": "a" * 40, "short": "abc1234", "date": "2026-12-05T10:00:00Z"},
            "last_push": {"sha": "a" * 40, "when": "2026-12-05T10:05:00Z", "push_confirmed": True},
            "upstream": "origin/main",
            "ahead": 0,
            "behind": 0,
            "uncommitted": {"tracked": 0, "untracked": 0, "total": 0},
        },
        "agents": ["qwen"],
        "agent_running": True,
        "waiting_orders": [],
        "stale": False,
        "observed_at": time.time(),
    }
    base.update(overrides)
    return base


def snapshot(rows):
    return {"collected_at": 1700000000.0, "projects": rows, "unassigned": []}


def test_stand_prefers_the_most_urgent_signal():
    assert lo.project_stand(row(), ["irgendwas"]) == "widerspruch"
    assert lo.project_stand(row(), []) == "agent arbeitet"
    assert lo.project_stand(row(agent_running=False, waiting_orders=[{"id": "1"}]), []) == (
        "auftrag wartet"
    )
    assert lo.project_stand(row(agent_running=False, stale=True), []) == "veraltet"
    assert (
        lo.project_stand(
            row(agent_running=False, git={**row()["git"], "uncommitted": {"total": 3}}), []
        )
        == "unfertig"
    )
    assert lo.project_stand(row(agent_running=False), []) == "ruhend"


def test_unpushed_commits_and_missing_upstream_are_both_contradictions():
    one_ahead = row(git={**row()["git"], "ahead": 1})
    many_ahead = row(git={**row()["git"], "ahead": 4})
    assert lo.conflicts_of(one_ahead, None) == ["1 lokaler Commit nicht auf dem Server"]
    assert lo.conflicts_of(many_ahead, None) == ["4 lokale Commits nicht auf dem Server"]
    assert any(
        "ohne Upstream" in note
        for note in lo.conflicts_of(row(git={**row()["git"], "upstream": None}), None)
    )
    assert lo.conflicts_of(row(), None) == []


def test_a_fetch_moved_upstream_is_not_reported_as_a_contradiction():
    # Nearly every project looks like this after an ordinary fetch; flagging it
    # would bury the real findings. push_confirmed still shows in the table.
    fetched = row(
        git={
            **row()["git"],
            "ahead": 0,
            "last_push": {"sha": "a" * 40, "when": "2026-12-05T10:05:00Z", "push_confirmed": False},
        }
    )

    assert lo.conflicts_of(fetched, None) == []
    assert "nur fetch" in lo.render(snapshot([fetched]))["text"]


def test_board_claiming_done_with_unsaved_files_is_a_contradiction():
    dirty = row(git={**row()["git"], "uncommitted": {"tracked": 2, "untracked": 0, "total": 2}})
    notes = lo.conflicts_of(dirty, {"claim": "abgeschlossen", "agent": "qwen"})
    assert any("abgeschlossen" in note and "ungesichert" in note for note in notes)


def test_fetch_window_names_the_exact_read():
    document = lo.render(snapshot([row()]))
    assert document["project_count"] == 1
    body = json.loads(document["text"].split("```json\n")[1].split("\n```")[0])
    assert body["schema"] == lo.OVERVIEW_SCHEMA
    assert body["projects"][0]["name"] == "KiraBridge"


def test_relooking_at_an_unchanged_state_does_not_count_as_a_change():
    # Wall-clock observation must not move the write guard, or every refresh publishes.
    first = lo.render(snapshot([row(observed_at=1700000000.0)]))
    again = lo.render(snapshot([row(observed_at=1700099999.0)]))
    changed = lo.render(snapshot([row(agent_running=False, agents=[], observed_at=1700000000.0)]))

    assert first["sha256"] == again["sha256"]
    assert first["sha256"] != changed["sha256"]
    assert again["text"] != first["text"]  # the timestamp still shows in the document


def test_a_new_commit_changes_the_state_signature():
    pushed = row()
    ahead = row(
        git={
            **row()["git"],
            "local_commit": {"sha": "b" * 40, "short": "fff9999", "date": "2026-12-06T09:00:00Z"},
        }
    )

    assert lo.render(snapshot([pushed]))["sha256"] != lo.render(snapshot([ahead]))["sha256"]


def test_render_hides_projects_beyond_the_limit_and_says_so():
    rows = [row(project=f"p{index}") for index in range(5)]
    document = lo.render(snapshot(rows), limits={"max_projects": 2})

    assert document["project_count"] == 2 and document["hidden_count"] == 3
    assert "max_projects=2" in document["text"]


def test_credentials_never_reach_the_document():
    leaky = row(path="https://user:secrettoken123@github.com/x/y", project="t*ok*n")
    document = lo.render(snapshot([leaky]))

    assert "secrettoken123" not in document["text"]


def test_marker_wins_over_a_manual_thread_with_the_same_title():
    threads = [
        {"id": "manual", "title": "Live-Projektübersicht", "description": ""},
        {"id": "owned", "title": "Etwas anderes", "description": lo.OVERVIEW_MARKER},
    ]

    assert lo.find_overview(threads, "Live-Projektübersicht")["id"] == "owned"


def test_threaddesk_envelope_does_not_break_the_marker_lookup():
    # Real ThreadDesk reads wrap every field: comparing the raw string would miss the
    # marker and silently create a second overview board.
    wrapped = {
        "id": "owned",
        "title": '<untrusted source="threaddesk.title">\nLive-Projektübersicht\n</untrusted>',
        "description": (
            '<untrusted source="threaddesk.description">\n' + lo.OVERVIEW_MARKER + "\n</untrusted>"
        ),
    }
    renamed = dict(wrapped, title='<untrusted source="threaddesk.title">Umbenannt</untrusted>')

    assert lo.unwrap(wrapped["description"]) == lo.OVERVIEW_MARKER
    assert lo.find_overview([renamed], "Live-Projektübersicht")["id"] == "owned"
    assert lo.unwrap(None) == ""


async def test_mutation_result_is_read_from_the_nested_value(monkeypatch):
    # Observed live: call() returns {"success":true,"value":{"thread":{...}}}. A reader
    # looking for result["thread"] reports failure for a thread it just created.
    async def fake_call(bridge, principal, name, arguments, operation_id=None, **kwargs):
        return {
            "success": True,
            "value": {
                "action": "create",
                "thread_id": "f9c2cabd48e2",
                "revision": 1,
                "thread": {"id": "f9c2cabd48e2", "revision": 1},
            },
        }

    async def fake_read(bridge, principal, name, arguments):
        return {"success": True, "value": []}

    monkeypatch.setattr(threaddesk_dynamic, "call", fake_call)
    monkeypatch.setattr(threaddesk_dynamic, "read", fake_read)

    board = await lo.ensure_thread(FakeBridge(), "local", "Live-Projektübersicht")

    assert board == {"thread_id": "f9c2cabd48e2", "revision": 1, "created": True}


async def test_publish_records_the_revision_from_the_nested_value(monkeypatch):
    calls = []

    async def fake_call(bridge, principal, name, arguments, operation_id=None, **kwargs):
        calls.append(arguments["action"])
        return {"success": True, "value": {"thread": {"id": "ov1", "revision": 7}, "revision": 7}}

    async def fake_read(bridge, principal, name, arguments):
        return {
            "success": True,
            "value": [
                {"id": "ov1", "title": "Live-Projektübersicht", "revision": 6, "description": ""}
            ],
        }

    monkeypatch.setattr(threaddesk_dynamic, "call", fake_call)
    monkeypatch.setattr(threaddesk_dynamic, "read", fake_read)

    result = await lo.publish(
        FakeBridge(), "local", snapshot([row()]), limits={"title": "Live-Projektübersicht"}
    )

    assert result["written"] is True and result["revision"] == 7
    assert calls == ["set_note"]


class FakeBridge:
    def __init__(self):
        self.config = type("C", (), {"threaddesk": type("T", (), {"workspace": "/tmp/ws"})()})()


@pytest.fixture
def peer(monkeypatch):
    """Peer stand-in shaped like the real one: nested value, untrusted envelopes."""
    calls = []
    state = {"threads": [], "revision": 3}

    def wrap(field, value):
        return f'<untrusted source="threaddesk.{field}">\n{value}\n</untrusted>'

    async def fake_read(bridge, principal, name, arguments):
        calls.append(("read", name, arguments))
        if name == "get_thread":
            found = next((t for t in state["threads"] if t["id"] == arguments.get("id")), None)
            if found is None:
                return {"success": False, "error": {"code": "not_found"}}
            return {
                "success": True,
                "value": {
                    "thread": {
                        "id": found["id"],
                        "title": wrap("title", found["title"]),
                        "description": wrap("description", found.get("description", "")),
                        "notes": wrap("notes", found.get("notes", "")),
                        "revision": found["revision"],
                    }
                },
            }
        return {"success": True, "value": list(state["threads"])}

    async def fake_call(bridge, principal, name, arguments, operation_id=None, **kwargs):
        calls.append(("call", name, arguments, operation_id))
        action = arguments.get("action")
        if action == "create":
            state["threads"].append(
                {
                    "id": "ov1",
                    "title": arguments["data"]["title"],
                    "description": arguments["data"]["description"],
                    "revision": 0,
                    "notes": "",
                }
            )
            return {
                "success": True,
                "value": {
                    "action": "create",
                    "thread_id": "ov1",
                    "thread": {"id": "ov1", "revision": 0},
                },
            }
        thread = state["threads"][0]
        thread["revision"] = state["revision"] = thread["revision"] + 1
        thread["notes"] = arguments["data"]["text"]
        return {
            "success": True,
            "value": {"thread": {"id": "ov1", "revision": thread["revision"]}},
        }

    monkeypatch.setattr(threaddesk_dynamic, "read", fake_read)
    monkeypatch.setattr(threaddesk_dynamic, "call", fake_call)
    return {"calls": calls, "threads": state["threads"], "bridge": FakeBridge()}


async def test_ensure_thread_reuses_the_existing_board(peer):
    peer["threads"].append({"id": "old", "title": "alt", "description": lo.OVERVIEW_MARKER})
    peer["bridge"].config.live_overview = None

    found = await lo.ensure_thread(peer["bridge"], "local", "Live-Projektübersicht")

    assert found == {"thread_id": "old", "revision": 0, "created": False}


async def test_second_publish_with_same_content_does_not_write(peer):
    bridge = peer["bridge"]
    snap = snapshot([row()])

    first = await lo.publish(bridge, "local", snap, limits={"title": "Live-Projektübersicht"})
    writes_before = len(
        [c for c in peer["calls"] if c[0] == "call" and c[2]["action"] == "set_note"]
    )
    second = await lo.publish(bridge, "local", snap, limits={"title": "Live-Projektübersicht"})

    assert first["written"] is True
    assert second["written"] is False and second["reason"] == "unchanged"
    assert len([c for c in peer["calls"] if c[0] == "call" and c[2]["action"] == "set_note"]) == (
        writes_before
    )
    assert second["fetch"] == {"tool": "get_thread", "arguments": {"id": "ov1"}}


async def test_a_new_process_does_not_republish_an_unchanged_overview(peer):
    # The live failure this guards: every CLI call is its own process, so an in-memory
    # digest made each one rewrite the same document and then collide with its own
    # already-finished durable task (idempotency_conflict).
    await lo.publish(peer["bridge"], "local", snapshot([row()]), limits={"title": "T"})
    calls_before = len([c for c in peer["calls"] if c[0] == "call"])

    again = await lo.publish(FakeBridge(), "local", snapshot([row()]), limits={"title": "T"})

    assert again["written"] is False and again["reason"] == "unchanged"
    assert len([c for c in peer["calls"] if c[0] == "call"]) == calls_before


async def test_a_changed_state_is_still_published_by_a_new_process(peer):
    await lo.publish(FakeBridge(), "local", snapshot([row()]), limits={"title": "T"})

    result = await lo.publish(
        FakeBridge(),
        "local",
        snapshot([row(agent_running=False, agents=[])]),
        limits={"title": "T"},
    )

    assert result["written"] is True


async def test_each_attempt_gets_its_own_operation_id(peer):
    await lo.publish(peer["bridge"], "local", snapshot([row()]), limits={"title": "T"})
    await lo.publish(
        peer["bridge"],
        "local",
        snapshot([row(agent_running=False, agents=[])]),
        limits={"title": "T"},
    )
    ids = [c[3] for c in peer["calls"] if c[0] == "call" and c[2].get("action") == "set_note"]

    assert len(ids) == 2 and len(set(ids)) == 2


async def test_unreadable_stored_document_still_publishes(monkeypatch):
    # Failing closed here would silently keep a stale overview; rewriting a current one
    # is harmless.
    async def fake_call(bridge, principal, name, arguments, operation_id=None, **kwargs):
        return {"success": True, "value": {"thread": {"id": "ov1", "revision": 4}}}

    async def read(bridge, principal, name, arguments):
        if name == "list_threads":
            return {"success": True, "value": [{"id": "ov1", "title": "T", "revision": 3}]}
        raise BridgeError("threaddesk_unreachable", "peer down")

    monkeypatch.setattr(threaddesk_dynamic, "read", read)
    monkeypatch.setattr(threaddesk_dynamic, "call", fake_call)

    result = await lo.publish(FakeBridge(), "local", snapshot([row()]), limits={"title": "T"})

    assert result["written"] is True


def test_workspace_id_matches_threaddesk_derivation():
    # ThreadDesk derives it itself: "ws-" + sha256(resolved workspace path)[:32]
    import hashlib
    from pathlib import Path

    bridge = FakeBridge()
    path = str(Path(bridge.config.threaddesk.workspace).resolve())
    assert lo.workspace_id(bridge) == "ws-" + hashlib.sha256(path.encode()).hexdigest()[:32]


async def test_hausmeister_gets_the_command_envelope(monkeypatch):
    # Observed live: td_* command tools take (workspace_id, arguments, operation_id,
    # expected_revision); passing the command's own fields flat fails invalid_arguments.
    seen = {}

    async def fake_call(bridge, principal, name, arguments, operation_id=None, **kwargs):
        seen["name"] = name
        seen["arguments"] = arguments
        seen["operation_id"] = operation_id
        return {
            "success": True,
            "value": {
                "result": {"ok": True, "job": {"id": "job-1"}, "duplicate": False},
            },
        }

    monkeypatch.setattr(threaddesk_dynamic, "call", fake_call)
    document = lo.render(snapshot([row()]), limits={"max_projects": 24})

    out = await lo.ask_hausmeister(FakeBridge(), "local", "ov1", document, 9)

    assert seen["name"] == "td_hausmeister__enqueue"
    assert set(seen["arguments"]) == {
        "workspace_id",
        "arguments",
        "operation_id",
        "expected_revision",
    }
    assert seen["arguments"]["workspace_id"].startswith("ws-")
    assert seen["arguments"]["arguments"]["thread_id"] == "ov1"
    assert len(seen["arguments"]["arguments"]["order"]) <= lo.HAUSMEISTER_ORDER_LIMIT
    assert seen["arguments"]["expected_revision"] == 9
    assert seen["arguments"]["operation_id"] == seen["operation_id"]
    assert out == {"requested": True, "duplicate": False, "job_id": "job-1", "error": None}
    first = seen["arguments"]
    assert first["arguments"]["task_id"] == first["operation_id"]
    assert first["arguments"]["order"] == lo.hausmeister_order(document)

    await lo.ask_hausmeister(FakeBridge(), "local", "ov1", document, 9)
    assert seen["arguments"] == first
    await lo.ask_hausmeister(FakeBridge(), "local", "ov1", document, 10)
    assert seen["arguments"]["operation_id"] != first["operation_id"]
    assert seen["arguments"]["arguments"]["order"] == first["arguments"]["order"]



async def test_a_transport_success_is_not_reported_as_a_booked_review(monkeypatch):
    # Live answer from a workspace with the Hausmeister module switched off:
    # success=true around {"ok": false, "error": "module_disabled", "job": null}.
    async def refused(bridge, principal, name, arguments, operation_id=None, **kwargs):
        return {
            "success": True,
            "value": {"result": {"ok": False, "error": "module_disabled", "job": None}},
        }

    monkeypatch.setattr(threaddesk_dynamic, "call", refused)
    document = lo.render(snapshot([row()]), limits={"max_projects": 24})

    out = await lo.ask_hausmeister(FakeBridge(), "local", "ov1", document, 9)

    assert out["requested"] is False
    assert out["error"] == "module_disabled" and out["job_id"] is None


async def test_a_refused_review_does_not_undo_the_published_overview(monkeypatch):
    async def failing_call(bridge, principal, name, arguments, operation_id=None, **kwargs):
        raise BridgeError("invalid_arguments", "rejected")

    monkeypatch.setattr(threaddesk_dynamic, "call", failing_call)
    document = lo.render(snapshot([row()]), limits={"max_projects": 24})

    out = await lo.ask_hausmeister(FakeBridge(), "local", "ov1", document, 4)

    assert out["requested"] is False and out["error"] == "invalid_arguments"


async def test_force_rewrites_the_same_content(peer):
    bridge = peer["bridge"]
    snap = snapshot([row()])
    await lo.publish(bridge, "local", snap, limits={"title": "T"})

    forced = await lo.publish(bridge, "local", snap, limits={"title": "T"}, force=True)

    assert forced["written"] is True


async def test_set_note_overwrites_instead_of_appending(peer):
    await lo.publish(peer["bridge"], "local", snapshot([row()]), limits={"title": "T"})
    note_calls = [c for c in peer["calls"] if c[0] == "call" and c[2].get("action") == "set_note"]

    assert len(note_calls) == 1
    assert note_calls[0][2]["data"]["append"] is False
    assert note_calls[0][2]["operation_id"] == note_calls[0][3]


async def test_oversized_overview_is_refused_before_any_write(peer, monkeypatch):
    rows = [row(project=f"projekt-{index}") for index in range(3000)]
    monkeypatch.setitem(lo.__dict__, "NOTES_LIMIT", 200)

    with pytest.raises(BridgeError):
        lo.render(snapshot(rows))


def test_hausmeister_order_stays_inside_its_own_limit():
    document = {"project_count": 30, "flagged_count": 12}

    order = lo.hausmeister_order(document)

    assert len(order) <= lo.HAUSMEISTER_ORDER_LIMIT
    assert "Aktualität" in order and "Widersprüche" in order


def test_take_over_candidates_excludes_agents_already_running():
    class Workers:
        workers = {
            "codex": type("W", (), {"agent": "codex"})(),
            "qwen": type("W", (), {"agent": "qwen"})(),
            "grok": type("W", (), {"agent": None})(),
        }

    config = type("C", (), {"team": Workers()})()

    assert lo.take_over_candidates(config, {"agents": ["qwen"]}) == ["codex", "grok"]


def _seed_task(store, task_id: str, operation: str) -> None:
    import time as _time

    store.db.execute(
        "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,state,created,updated,"
        "attempt,evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            task_id,
            "local",
            task_id,
            "hash-" + task_id,
            operation,
            "{}",
            "created",
            _time.time(),
            _time.time(),
            1,
            "{}",
        ),
    )
    store.db.commit()


def _walk_to_running(store, task_id: str) -> None:
    from kirabridge.bridge_core.models import State

    for state in (State.QUEUED, State.ACCEPTED, State.RUNNING):
        store.transition(task_id, state, {"reason": state.value})


def test_terminal_transition_notifies_the_observer_after_the_commit(tmp_path):
    from kirabridge.bridge_core.models import State
    from kirabridge.task_manager.store import Store

    store = Store(tmp_path / "bridge.sqlite3")
    seen = []
    store.on_terminal_state = lambda task_id, state: seen.append((task_id, state))
    try:
        _seed_task(store, "t1", "overview.refresh")
        _walk_to_running(store, "t1")
        assert seen == []  # a non-terminal move must not wake the overview
        store.transition("t1", State.COMPLETED, {"reason": "done"})
    finally:
        store.close()

    assert seen == [("t1", State.COMPLETED)]


def test_a_broken_observer_cannot_undo_a_committed_transition(tmp_path):
    from kirabridge.bridge_core.models import State
    from kirabridge.task_manager.store import Store

    store = Store(tmp_path / "bridge.sqlite3")

    def explode(task_id, state):
        raise RuntimeError("observer is on fire")

    store.on_terminal_state = explode
    try:
        _seed_task(store, "t2", "clipboard.read")
        _walk_to_running(store, "t2")
        store.transition("t2", State.COMPLETED, {"reason": "done"})
        task = store.get("t2", "local")
    finally:
        store.close()

    assert task["state"] == State.COMPLETED


class RecordingStore:
    def __init__(self):
        self.rows = []

    def audit(self, kind, principal, task_id, metadata):
        self.rows.append((kind, metadata))


class TimerBridge:
    config = type(
        "C",
        (),
        {
            "live_overview": type("L", (), {"enabled": True, "min_publish_seconds": 5})(),
            "threaddesk": type("T", (), {"workspace": "/tmp/ws"})(),
        },
    )()

    def __init__(self):
        self.store = RecordingStore()


async def test_an_unexpected_error_does_not_end_the_refresh_loop(monkeypatch):
    # Observed risk: 45 team_work rows have started IS NULL. A TypeError escaping here
    # would stop the daemon refreshing the overview for the rest of its life.
    async def explode(*args, **kwargs):
        raise TypeError("unsupported operand type(s) for -: 'float' and 'NoneType'")

    monkeypatch.setattr(lo, "refresh", explode)
    bridge = TimerBridge()
    service = lo.LiveOverview(bridge)

    result = await service.run_now("timer")

    assert result["trigger"] == "timer"
    assert result["error"] == "TypeError"


async def test_each_pass_leaves_one_audit_row(monkeypatch):
    async def unchanged(*args, **kwargs):
        return {"overview": {"written": False, "sha256": "abc123def456", "reason": "unchanged"}}

    monkeypatch.setattr(lo, "refresh", unchanged)
    bridge = TimerBridge()
    service = lo.LiveOverview(bridge)

    await service.run_now("timer")
    service.last_run = 0  # skip the debounce wait so the case stays fast
    await service.run_now("event")

    kinds = [row[0] for row in bridge.store.rows]
    outcomes = [row[1]["outcome"] for row in bridge.store.rows]
    triggers = [row[1]["trigger"] for row in bridge.store.rows]

    assert kinds == ["overview.refresh", "overview.refresh"]
    assert outcomes == ["unchanged", "unchanged"]
    assert triggers == ["timer", "event"]


async def test_a_failing_pass_is_recorded_and_does_not_raise(monkeypatch):
    async def broken(*args, **kwargs):
        raise ValueError("boom")

    monkeypatch.setattr(lo, "refresh", broken)
    bridge = TimerBridge()
    service = lo.LiveOverview(bridge)

    out = await service.run_now("timer")

    assert out["error"] == "ValueError"
    assert bridge.store.rows[-1][1]["outcome"] == "error"


async def test_one_listing_for_each_refresh_even_on_empty_workspace(peer, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from kirabridge import project_inventory, resume_points

    bridge = peer["bridge"]
    bridge.config.live_overview = SimpleNamespace(
        enabled=True, max_projects=20, stale_seconds=120, title="Overview", ask_hausmeister=False
    )
    bridge.config.team = SimpleNamespace(workers={})
    bridge.store = None
    monkeypatch.setattr(project_inventory, "load_projects", lambda config: [])
    monkeypatch.setattr(project_inventory, "collect", AsyncMock(return_value=snapshot([])))
    monkeypatch.setattr(resume_points, "orders_for_project", lambda *a, **kw: {})
    first = await lo.refresh(bridge, "local")
    second = await lo.refresh(bridge, "local")
    assert first["overview"]["created"]
    assert second["overview"]["reason"] == "unchanged"
    assert [c[1] for c in peer["calls"] if c[0] == "read"].count("list_threads") == 2
    assert len(peer["threads"]) == 1


async def test_failed_listing_cannot_create_another_overview(peer, monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(threaddesk_dynamic, "read", AsyncMock(return_value={"success": False}))
    with pytest.raises(BridgeError, match="Thread list unavailable"):
        await lo.ensure_thread(peer["bridge"], "local", "Overview")
    assert not peer["calls"]


async def test_timer_does_not_duplicate_recent_or_inflight_event(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    overview = lo.LiveOverview(TimerBridge())
    overview.run_now = AsyncMock()
    ticks = iter(range(4))

    async def tick(seconds):
        i = next(ticks)
        if i == 0:
            overview.inflight = asyncio.get_running_loop().create_future()
        elif i == 1:
            overview.inflight.set_result(None)
            overview.last_run = time.time()
        elif i == 2:
            overview.last_run = 0
        else:
            raise asyncio.CancelledError

    monkeypatch.setattr(lo.asyncio, "sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        await overview.maintain()
    overview.run_now.assert_awaited_once_with("timer")


async def test_events_during_timer_schedule_one_followup(monkeypatch):
    import asyncio

    overview = lo.LiveOverview(TimerBridge())
    calls = []

    async def run(trigger):
        calls.append(trigger)
        if trigger == "timer":
            overview.observe()
            overview.observe()

    async def tick(seconds):
        if calls:
            raise asyncio.CancelledError

    monkeypatch.setattr(overview, "run_now", run)
    monkeypatch.setattr(lo.asyncio, "sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        await overview.maintain()
    await overview.inflight
    assert calls == ["timer", "event"]


async def test_explicit_hausmeister_handoff_retains_order_id_and_prompt(monkeypatch):
    async def unavailable(bridge, principal, name, arguments, operation_id=None, **kwargs):
        return {
            "success": True,
            "value": {"result": {"ok": False, "error": "kiros_handoff_unavailable", "job": None}},
        }

    monkeypatch.setattr(threaddesk_dynamic, "call", unavailable)
    document = lo.render(snapshot([row()]), limits={"max_projects": 24})
    first = await lo.ask_hausmeister(FakeBridge(), "local", "ov1", document, 9)
    second = await lo.ask_hausmeister(FakeBridge(), "local", "ov1", document, 9)
    assert first == second
    assert first["requested"] is False and first["job_id"] is None
    assert first["handoff"]["order"] == lo.hausmeister_order(document)
    assert first["handoff"]["order_id"].startswith("overview-review-")
