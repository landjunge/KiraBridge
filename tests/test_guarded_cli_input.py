"""Loopback MCP with a synthetic Terminal.app transport. No live keystrokes."""

# ruff: noqa: F401, F811
import pytest
from conftest import request
from jsonschema import Draft202012Validator
from test_codex_interim import WORKING, setup_input
from test_explicit_cli_edit import configure, frame, send
from test_mcp import http_bridge
from test_session_return import key_visible, literal_visible, visible

from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import MCPClientPool, Peer


@pytest.fixture
def chat_client(key_visible, monkeypatch):
    bridge, transport, row, _ = key_visible
    token = "chat-test-" + "c" * 40
    monkeypatch.setenv("CHAT_TEST_TOKEN", token)
    bridge.config.principals["chatgpt"].token_env = "CHAT_TEST_TOKEN"
    return token


@pytest.mark.parametrize("cli", ["claude", "codex"])
@pytest.mark.parametrize("submit", [False, True])
async def test_mcp_catalog_read_and_guarded_input(
    chat_client, http_bridge, key_visible, monkeypatch, cli, submit
):
    bridge, endpoint = http_bridge
    _, transport, row, _ = key_visible
    configure(bridge, row, cli)
    transport["text"] = frame(cli, "")
    calls = []

    async def insert(pane, text, **guards):
        assert guards["identity_guard"][901].endswith("/bin/" + cli)
        calls.append(text)
        transport["text"] = frame(cli, text, 3)

    async def enter(pane, **guards):
        assert guards["expected_screen"] == transport["text"]
        calls.append("Return")

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    async with MCPClientPool() as clients:
        await clients.connect(Peer("chatgpt", url=endpoint, token=chat_client))
        catalog = (
            await clients.call(
                "chatgpt", "operation_catalog", {"operations": ["session.input"], "compact": True}
            )
        ).structuredContent
        pane = dict(pane_id=row["pane_id"], expected_pid=900)
        view = (await clients.call("chatgpt", "session_read", pane)).structuredContent
        args = dict(
            **pane,
            expected_agent_pid=view["input_readiness"]["binding"]["agent_pid"],
            expected_cursor=view["next_cursor"],
            text="Hallo",
            submit=submit,
        )
        Draft202012Validator(catalog["operations"]["session.input"]["arguments"]).validate(args)
        transport["text"] = frame(cli, "", 2)
        task = request("session.input", args)
        result = (
            await clients.call("chatgpt", "task_request", {"request": task.model_dump()})
        ).structuredContent
        assert not result.get("error"), result.get("error")
        done = await bridge.tasks.wait("chatgpt", task.task_id, timeout=5)
        assert done["state"] == "completed", done
        assert done["result"]["submitted"] is submit
        assert calls == ["Hallo"] + (["Return"] if submit else [])


@pytest.mark.parametrize(
    "change",
    ["pid", "legacy_shell", "gone", "unknown", "foreign", "draft", "spaces", "dialog", "interim"],
)
async def test_reject_before_paste(key_visible, monkeypatch, change):
    bridge, transport, row, observed = key_visible
    screen = WORKING if change == "interim" else "› draft"
    args = await observed(screen)
    del args["key"]
    args.update(text="B", submit=False)
    if change == "pid":
        args["expected_agent_pid"] += 1
    elif change == "legacy_shell":
        from kirabridge.session_manager import SessionManager

        async def catalog(principal, *, transport):
            return {"sessions": [row], "catalog_status": "complete"}

        monkeypatch.setattr(bridge.sessions, "catalog", catalog)
        monkeypatch.setattr(
            bridge.sessions, "selected", SessionManager.selected.__get__(bridge.sessions)
        )
        row["legacy_expected_pid"] = 899
        args["expected_pid"] = 899
        args.pop("expected_cursor")
    elif change == "gone":
        monkeypatch.setattr(
            bridge.sessions, "explicit_agent_binding", lambda selected: (None, None)
        )
    elif change == "unknown":
        args["expected_cursor"] = "b" * 64
    elif change == "foreign":
        bridge.store.db.execute("UPDATE output_snapshots SET principal='other'")
    elif change == "interim":
        args.update(intent="interim", submit=True)
        transport["text"] = screen.replace("› ", "› other")
    else:
        transport["text"] = (
            screen + {"draft": "B", "spaces": " ", "dialog": "\nApproval required"}[change]
        )
    with pytest.raises(BridgeError) as error:
        await send(bridge, args)
    assert error.value.code in {
        "visible_input_changed",
        "visible_capture_unavailable",
        "visible_target_changed",
    }
    assert not transport["literal_calls"]


async def test_interim_cursor_allows_activity_update(key_visible, monkeypatch):
    bridge, transport, row, observed = key_visible
    await setup_input(bridge, transport, monkeypatch, row)
    args = await observed(WORKING)
    del args["key"]
    transport["text"] = WORKING.replace("12m", "13m")
    await send(bridge, dict(args, intent="interim", text="B"))
    assert transport["literal_calls"] == [("paste", "B"), ("return", None)]


@pytest.mark.parametrize(
    "cli", ["codex", "claude", "grok", "qwen", "opencode", "kiros", "gemini", "copilot"]
)
async def test_guarded_draft_with_repainting_status(key_visible, monkeypatch, cli):
    bridge, transport, row, observed = key_visible
    configure(bridge, row, cli)
    args = await observed(frame(cli, "AC"))
    del args["key"]
    transport["text"] = frame(cli, "AC", 2)
    inserted = "/resume" if cli in {"claude", "codex"} else "B"

    async def insert(pane, text, **guards):
        assert guards["expected_screen"] == transport["text"]
        transport["literal_calls"].append(text)
        transport["text"] = frame(cli, "A" + text + "C", 3)

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    result = await send(bridge, dict(args, text=inserted))
    assert result["draft_preserved"] and result["requires_explicit_return"]
    assert not result["submitted"] and transport["literal_calls"] == [inserted]


@pytest.mark.parametrize("new_field", ["› ", "› changed"])
async def test_work_ends_between_preflight_and_paste(key_visible, monkeypatch, new_field):
    bridge, transport, row, observed = key_visible
    args = await observed(WORKING)
    del args["key"]
    reconcile = bridge.visible_handoffs.reconcile_target_reservations

    async def finish(*a, **kw):
        await reconcile(*a, **kw)
        transport["text"] = new_field

    monkeypatch.setattr(bridge.visible_handoffs, "reconcile_target_reservations", finish)
    if new_field == "› ":
        result = await send(bridge, dict(args, text="B"))
        assert result["submitted"]
        assert transport["literal_calls"] == [("paste", "B"), ("return", None)]
    else:
        with pytest.raises(BridgeError) as error:
            await send(bridge, dict(args, text="B"))
        assert error.value.code == "visible_input_changed"
        assert not transport["literal_calls"]


def test_disagreement_about_activity_uses_active_policy():
    from kirabridge.cli_adapters.editing import describe_edit

    for permitted in (True, False):
        state = dict(
            reason="protocol_display_disagree", protocol={"state": "idle"}, state="unknown"
        )
        describe_edit("codex", "» Ask Codex to do anything", None, state, permitted)
        assert state["input_active_turn"]
        assert ("insert" in state["allowed_actions"]) is permitted
        assert state["state"] == "unknown"


async def test_claude_slash_echo_requires_exact_field(key_visible, monkeypatch):
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    args = await observed(frame("claude", ""))
    del args["key"]

    async def insert(pane, text, **guards):
        transport["literal_calls"].append(text)
        transport["text"] = frame("claude", text, 2)

    async def enter(pane, **guards):
        transport["literal_calls"].append("Return")

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    result = await send(bridge, dict(args, text="/help"))
    assert result["submitted"] and not result["acceptance_observed"]
    assert transport["literal_calls"] == ["/help", "Return"]


@pytest.mark.parametrize("key", [None, "enter"])
async def test_permission_revoked_at_attempt_boundary_prevents_native_input(key_visible, key):
    from test_visible_handoff import callback

    bridge, transport, _, observed = key_visible
    args = await observed("› existing draft" if key else "› ")
    if not key:
        args.pop("key")
        args["text"] = "B"
    policy = bridge.config.principals["chatgpt"]
    attempts = []

    async def revoke(*args, **kwargs):
        attempts.append(True)
        policy.capabilities = [c for c in policy.capabilities if c != "session.input"]

    with pytest.raises(BridgeError):
        await bridge.execute(
            {"principal": "chatgpt", "id": "revoke", "operation": "session.input", "args": args},
            revoke,
            callback,
        )
    assert attempts == [True]
    assert not transport["literal_calls"]
