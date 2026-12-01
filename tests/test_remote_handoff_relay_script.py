"""Home relay script (scripts/remote_handoff_relay.py): the opt-in team route.

The relay is installed outside the package, so these tests load the versioned script
by path and replace ThreadDesk and KiraBridge with in-memory fakes. Nothing here
connects to a server or starts an agent.
"""

from __future__ import annotations

import builtins
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "remote_handoff_relay.py"
PROJECT = "d0c0cb9edc3d"
TEAM = {"team_id": "kirabridge-team", "cwd": "/work/claude"}
PROGRESS_KEY = "remote-accepted-83d6b38e97ea"
BOARD_PATH = f"/api/projects/{PROJECT}/whiteboard"
WHITEBOARD_CONFLICT = (400, {"error": "invalid", "detail": "whiteboard_conflict"})
OWNER_SESSION = ("/api/session", 200, {"user": "relay-owner"})


@pytest.fixture(scope="module")
def relay_module():
    spec = importlib.util.spec_from_file_location("remote_handoff_relay_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


def test_legacy_entrypoint_starts_without_kirabridge_and_keeps_default_state(
    relay_module, tmp_path, monkeypatch
):
    config = tmp_path / "relay.json"
    config.write_text('{"log_file":null}')
    calls = []

    class LocalRelay:
        def __init__(self, value, state):
            calls.append((value, state))

        async def run(self, once):
            calls.append(once)

    original_import = builtins.__import__

    def relay_venv_import(name, *args, **kwargs):
        assert name.split(".", 1)[0] != "kirabridge", name
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(relay_module, "Relay", LocalRelay)
    monkeypatch.setattr(relay_module, "setup_logging", lambda path: calls.append(path))
    arguments = ["relay", "--config", str(config), "--once"]
    monkeypatch.setattr(sys, "argv", arguments)
    with monkeypatch.context() as legacy_venv:
        legacy_venv.setattr(builtins, "__import__", relay_venv_import)
        assert relay_module.main() == 0
    default_dir = Path.home() / ".local/state/kirabridge-remote-relay"
    assert calls == [None, ({"log_file": None}, default_dir / "state.json"), True]

    def opt_in(value, state, team, message):
        assert (value, state, team, message) == (
            config,
            default_dir / "team-forward.json",
            "t",
            "m",
        )
        return 0

    monkeypatch.setattr(relay_module, "forward_once", opt_in)
    monkeypatch.setattr(sys, "argv", [*arguments, "--team-message", "t", "m"])
    assert relay_module.main() == 0


class FakeThreadDesk:
    def __init__(self, issued: dict):
        self.issued = issued
        self.calls: list[tuple[str, dict]] = []
        self.board: list[tuple[str, str, str]] = []

    async def handoff(self, project, tool, arguments):
        assert project == PROJECT
        self.calls.append((tool, arguments))
        if tool == "get_issued_handoff":
            return {"found": True, "issued": self.issued}
        if tool == "reserve_handoff_delivery":
            self.issued["remote_delivery"] = arguments
            return {"reserved": True}
        raise AssertionError(tool)

    async def whiteboard(self, project, entry_type, key, content, *, legacy_content=None):
        self.board.append((entry_type, key, content))


class FakeKiraBridge:
    def __init__(self, work: dict | None = None, *, initial_state: str = "queued"):
        self.work = work or {}
        self.initial_state = initial_state
        self.calls: list[tuple[str, dict]] = []

    async def call(self, tool, arguments):
        self.calls.append((tool, arguments))
        if tool == "team_work_create":
            key = arguments["request"]["idempotency_key"]
            # Same idempotency key -> same work, like TeamManager.delegate.
            return self.work.setdefault(key, {"id": "tw-" + "a" * 32, "state": self.initial_state})
        if tool == "team_work_get":
            return self.work.get("get", {"error": {"code": "not_found"}})
        raise AssertionError(f"unexpected tool {tool}")

    async def task(self, task_id):
        raise AssertionError("team handoffs must not use task_get")


def make_relay(module, tmp_path, td, kb, *, team=True):
    relay = object.__new__(module.Relay)
    project = {"cwd": "/work/project", "agent": "codex"}
    if team:
        project["team_agents"] = {"claude": dict(TEAM)}
    relay.config = {
        "server": "https://td.example",
        "device_ref": "mac-relay",
        "principal": "remote",
        "projects": {PROJECT: project},
    }
    relay.state_path = tmp_path / "state.json"
    relay.state = {}
    relay.td, relay.kb = td, kb
    return relay


def issued(target="claude"):
    return {
        "content_hash": "c" * 64,
        "handoff": {
            "target_system": target,
            "task": "Datei anlegen",
            "context": {"description": "Nur im Testordner."},
            "acceptance_criteria": ["Datei existiert"],
        },
    }


def item(remote_delivery=None):
    return {
        "handoff_id": "83d6b38e97ea",
        "content_hash": "c" * 64,
        "remote_delivery": remote_delivery,
    }


def legacy_progress_entry(**overrides):
    return {
        "id": "previous-progress",
        "thread_id": PROJECT,
        "external_key": PROGRESS_KEY,
        "entry_type": "progress",
        "actor": "relay-owner",
        "actor_type": "human",
        "content": (
            "Auftrag „Datei anlegen“ ist auf dem Mac angekommen (claude) und läuft als "
            f"Team-Arbeit tw-{'a' * 32} in /work/claude."
        ),
        "metadata": {},
        **overrides,
    }


def board_read(*entries):
    return BOARD_PATH, 200, {"entries": list(entries)}


@pytest.mark.parametrize(
    ("post_reply", "reads", "success"),
    [
        pytest.param((200, {"duplicate": False}), [], True, id="fresh"),
        pytest.param((200, {"duplicate": True}), [], True, id="new-text-replay"),
        pytest.param(
            WHITEBOARD_CONFLICT,
            [board_read(legacy_progress_entry()), OWNER_SESSION],
            True,
            id="verified-legacy-replay",
        ),
        pytest.param((400, {"error": "invalid"}), [], False, id="unrelated-http-error"),
        pytest.param(WHITEBOARD_CONFLICT, [board_read()], False, id="missing"),
        pytest.param(
            WHITEBOARD_CONFLICT,
            [board_read(legacy_progress_entry(), legacy_progress_entry(id="another-entry"))],
            False,
            id="multiple-same-key",
        ),
        pytest.param(
            WHITEBOARD_CONFLICT,
            [board_read(legacy_progress_entry(content="Anderer Auftrag"))],
            False,
            id="different-content",
        ),
        pytest.param(
            WHITEBOARD_CONFLICT,
            [board_read(legacy_progress_entry(thread_id="another-project"))],
            False,
            id="different-project",
        ),
        pytest.param(
            WHITEBOARD_CONFLICT,
            [board_read(legacy_progress_entry(entry_type="result"))],
            False,
            id="different-entry-type",
        ),
        pytest.param(
            WHITEBOARD_CONFLICT,
            [board_read(legacy_progress_entry(actor="another-owner")), OWNER_SESSION],
            False,
            id="different-actor",
        ),
        pytest.param(
            WHITEBOARD_CONFLICT,
            [board_read(legacy_progress_entry(metadata={"sync_origin": "remote"}))],
            False,
            id="different-provenance",
        ),
        pytest.param(
            WHITEBOARD_CONFLICT,
            [(BOARD_PATH, 403, {"error": "forbidden"})],
            False,
            id="readback-forbidden",
        ),
    ],
)
async def test_team_route_reconciles_only_exact_legacy_progress(
    relay_module, tmp_path, post_reply, reads, success
):
    expected_reads = iter(reads)
    posted = []

    def handle(request):
        if request.method == "POST":
            assert request.url.path == BOARD_PATH
            posted.append(json.loads(request.content))
            status, body = post_reply
        else:
            assert request.method == "GET"
            path, status, body = next(expected_reads)
            assert request.url.path == path
        return httpx.Response(status, json=body)

    td = object.__new__(relay_module.ThreadDesk)
    td.handoff = FakeThreadDesk(issued()).handoff
    kb = FakeKiraBridge()
    relay = make_relay(relay_module, tmp_path, td, kb)
    async with httpx.AsyncClient(
        base_url="https://td.example", transport=httpx.MockTransport(handle)
    ) as client:
        td.client = client
        if success:
            await relay.deliver(PROJECT, item())
        else:
            with pytest.raises(httpx.HTTPStatusError) as error:
                await relay.deliver(PROJECT, item())
            assert error.value.response.json() == post_reply[1]

    assert next(expected_reads, None) is None
    assert [tool for tool, _ in kb.calls] == ["team_work_create"]
    work_id = relay.state["83d6b38e97ea"]["task_id"]
    assert posted == [
        {
            "content": (
                f"Auftrag „Datei anlegen“ wurde auf dem Mac (claude) als Team-Arbeit "
                f"{work_id} in /work/claude eingereiht."
            ),
            "external_key": PROGRESS_KEY,
            "entry_type": "progress",
        }
    ]


@pytest.mark.parametrize("initial_state", ["queued", "queued_manual"])
async def test_team_route_reserves_creates_one_work_and_reports_progress(
    relay_module, tmp_path, initial_state
):
    td, kb = FakeThreadDesk(issued()), FakeKiraBridge(initial_state=initial_state)
    relay = make_relay(relay_module, tmp_path, td, kb)

    await relay.deliver(PROJECT, item())

    assert [tool for tool, _ in td.calls] == [
        "get_issued_handoff",
        "reserve_handoff_delivery",
        "get_issued_handoff",
    ]
    ((tool, arguments),) = kb.calls
    request = arguments["request"]
    assert tool == "team_work_create"
    assert request["team_id"] == "kirabridge-team"
    assert request["assignee"] == "claude"
    assert request["idempotency_key"] == "remote-83d6b38e97ea"
    # The worker's own folder is used, never the project folder.
    assert "/work/claude" in request["body"] and "/work/project" not in request["body"]
    entry = json.loads(relay.state_path.read_text())["83d6b38e97ea"]
    assert entry["kind"] == "team" and entry["task_id"].startswith("tw-")
    assert entry["status"] == "submitted"
    ((kind, key, content),) = td.board
    assert (kind, key) == ("progress", "remote-accepted-83d6b38e97ea")
    assert content == (
        f"Auftrag „Datei anlegen“ wurde auf dem Mac (claude) als Team-Arbeit "
        f"{entry['task_id']} in /work/claude eingereiht."
    )


async def test_team_route_retry_after_own_reservation_does_not_reserve_again(
    relay_module, tmp_path
):
    td, kb = FakeThreadDesk(issued()), FakeKiraBridge()
    first = make_relay(relay_module, tmp_path, td, kb)
    await first.deliver(PROJECT, item())
    marker = td.issued["remote_delivery"]
    first_progress = td.board[0]

    # Local state was lost, but the reservation and the work survived and work has advanced.
    kb.work["remote-83d6b38e97ea"]["state"] = "completed"
    td.calls.clear()
    again = make_relay(relay_module, tmp_path / "second", td, kb)
    await again.deliver(PROJECT, item(remote_delivery=marker))

    assert [tool for tool, _ in td.calls] == ["get_issued_handoff"]
    assert len({call[1]["request"]["idempotency_key"] for call in kb.calls}) == 1
    assert again.state["83d6b38e97ea"]["task_id"] == first.state["83d6b38e97ea"]["task_id"]
    assert td.board == [first_progress, first_progress]


async def test_team_route_skips_handoff_reserved_by_another_device(relay_module, tmp_path):
    td, kb = FakeThreadDesk(issued()), FakeKiraBridge()
    relay = make_relay(relay_module, tmp_path, td, kb)

    await relay.deliver(PROJECT, item(remote_delivery={"device_ref": "other"}))

    assert kb.calls == [] and relay.state == {} and td.board == []


async def test_projects_without_team_route_keep_the_approval_task(
    relay_module, tmp_path, monkeypatch
):
    td = FakeThreadDesk(issued(target="claude"))

    class ApprovalKiraBridge(FakeKiraBridge):
        async def task(self, task_id):
            return None

        async def call(self, tool, arguments):
            self.calls.append((tool, arguments))
            assert tool == "task_request"
            return {"id": arguments["request"]["task_id"]}

    kb = ApprovalKiraBridge()
    relay = make_relay(relay_module, tmp_path, td, kb, team=False)
    monkeypatch.setattr(relay_module, "notify", lambda *args: None)

    await relay.deliver(PROJECT, item())

    ((tool, arguments),) = kb.calls
    assert arguments["request"]["operation"] == "agent.execute"
    assert "kind" not in relay.state["83d6b38e97ea"]


@pytest.mark.parametrize(
    ("work", "state", "text"),
    [
        (
            {"id": "tw-1", "state": "completed", "result": "Datei angelegt."},
            "completed",
            "Datei angelegt.",
        ),
        (
            {
                "id": "tw-1",
                "state": "failed",
                "result": None,
                "evidence": {"core_state": "failed", "core_task_id": "t-9"},
            },
            "failed",
            "core_task_failed",
        ),
        ({"error": {"code": "not_found"}}, "unknown", "missing_local_team_work"),
    ],
)
async def test_team_result_is_reported_once_to_the_whiteboard(
    relay_module, tmp_path, work, state, text
):
    td, kb = FakeThreadDesk(issued()), FakeKiraBridge({"get": work})
    relay = make_relay(relay_module, tmp_path, td, kb)
    entry = {
        "project": PROJECT,
        "kind": "team",
        "team_id": "kirabridge-team",
        "task_id": "tw-1",
        "agent": "claude",
        "status": "submitted",
    }
    relay.state["83d6b38e97ea"] = entry

    await relay.report("83d6b38e97ea", entry)

    ((kind, key, content),) = td.board
    assert key == "remote-result-83d6b38e97ea"
    assert kind == ("result" if state == "completed" else "problem")
    assert text in content
    assert entry["status"] == "reported" and entry["final_state"] == state
    assert kb.calls == [("team_work_get", {"team_id": "kirabridge-team", "work_id": "tw-1"})]


async def test_running_team_work_is_not_reported_yet(relay_module, tmp_path):
    td = FakeThreadDesk(issued())
    kb = FakeKiraBridge({"get": {"id": "tw-1", "state": "running", "result": None}})
    relay = make_relay(relay_module, tmp_path, td, kb)
    entry = {
        "project": PROJECT,
        "kind": "team",
        "team_id": "kirabridge-team",
        "task_id": "tw-1",
        "agent": "claude",
        "status": "submitted",
    }

    await relay.report("83d6b38e97ea", entry)

    assert td.board == [] and entry["status"] == "submitted"


def test_unauthorized_backoff_doubles_to_cap_and_resets(relay_module):
    seq, value = [], 0
    for _ in range(8):
        value = relay_module.next_backoff(value)
        seq.append(value)
    assert seq == [60, 120, 240, 480, 960, 1800, 1800, 1800]


def test_is_unauthorized_sees_401_in_exception_groups(relay_module):
    import httpx

    request = httpx.Request("POST", "https://x")
    error = httpx.HTTPStatusError(
        "boom", request=request, response=httpx.Response(401, request=request)
    )
    assert relay_module.is_unauthorized(error)
    assert relay_module.is_unauthorized(ExceptionGroup("g", [RuntimeError("a"), error]))
    assert not relay_module.is_unauthorized(RuntimeError("offline"))


def test_run_backs_off_on_401_and_resets_on_success(relay_module, monkeypatch):
    import asyncio

    import httpx

    request = httpx.Request("POST", "https://x")
    unauthorized = httpx.HTTPStatusError(
        "401 Unauthorized", request=request, response=httpx.Response(401, request=request)
    )
    outcomes = [unauthorized, unauthorized, unauthorized, None, unauthorized]
    sleeps = []

    class Td:
        async def close(self):
            pass

    relay = relay_module.Relay.__new__(relay_module.Relay)
    relay.config, relay.td = {"poll_seconds": 60}, Td()

    async def tick():
        outcome = outcomes.pop(0)
        if outcome:
            raise outcome

    async def sleep(seconds):
        sleeps.append(seconds)
        if not outcomes:
            raise asyncio.CancelledError

    relay.tick = tick
    monkeypatch.setattr(relay_module.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(relay.run(False))
    assert sleeps == [60, 120, 240, 60, 60]


def test_log_rotation_is_configured(relay_module, tmp_path):
    import logging

    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        for handler in root.handlers[:]:
            root.removeHandler(handler)
        relay_module.setup_logging(str(tmp_path / "relay.log"))
        rotating = [h for h in root.handlers if hasattr(h, "maxBytes")]
        assert rotating and rotating[0].maxBytes == 5 * 1024 * 1024
        assert rotating[0].backupCount == 3
    finally:
        for handler in root.handlers[:]:
            root.removeHandler(handler)
            handler.close()
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])
