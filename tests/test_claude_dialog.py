"""Captured Claude Mail access menu; simulated transport, no application grant."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.claude_dialog import execute_dialog, parse
from kirabridge.session_manager import SessionInput

DENY = "Deny, and tell Claude what to do differently"
ALLOW = "Allow for this session (1 app)"
TITLE = "Claude wants to use Mail"
BASE = (
    "─" * 100 + "\n  " + TITLE + "\n\n"
    "   Das leere eigene Testpostfach in Mail löschen.\n\n"
    "     ◉ Mail (full access)\n\n"
    "   Claude works in these apps in the background while you use your Mac.\n\n"
    "   With full access, Claude can change or delete files on your computer "
    "without asking first.\n"
    "   This approval lasts up to 24 hours.\n\n"
    "   ❯ " + DENY + "\n     " + ALLOW + "\n\n"
    "  enter to confirm · esc to cancel\n"
)
AFTER = BASE.replace("❯ " + DENY, "  " + DENY).replace("     " + ALLOW, "   ❯ " + ALLOW)


def args(**kw):
    fields = dict(
        pane_id="terminal:100:ttys003",
        expected_pid=5,
        expected_agent_pid=6,
        expected_cursor="a" * 64,
        intent="claude_dialog",
        key="down",
        submit=False,
        expected_dialog_title=TITLE,
        expected_dialog_option=DENY,
    )
    fields.update(kw)
    return SessionInput(**fields)


def test_exact_dialog_and_schema():
    assert parse(BASE).options == (DENY, ALLOW)
    assert parse(BASE).selected == 0
    assert parse(AFTER).selected == 1
    assert parse(BASE + "\n❯ prompt") is None
    assert parse(BASE.replace(ALLOW, "Allow always")) is None
    assert parse(BASE.replace("❯ " + DENY, DENY)) is None
    assert parse(BASE.replace("◉ Mail (full access)", "unrelated")) is None
    schema = Draft202012Validator(SessionInput.model_json_schema(mode="validation"))
    schema.validate(args().model_dump())
    schema.validate(args(key="enter", submit=True, expected_dialog_option=ALLOW).model_dump())
    for wrong in [
        {"submit": True},
        {"expected_dialog_option": None},
        {"expected_agent_pid": None},
        {"expected_dialog_title": None},
        {"pane_id": "%1"},
        {"intent": "literal"},
        {"key": "right"},
        {"require_idle": True},
    ]:
        with pytest.raises(ValidationError):
            args(**wrong)


def fake(after):
    policy = SimpleNamespace(dispatch=Mock(side_effect=lambda p, a, i: a), sent=Mock())
    transport = SimpleNamespace(
        return_key=AsyncMock(return_value={"return_sent": False, "navigation_key_sent": True})
    )
    handoff = SimpleNamespace(
        reconcile_target_reservations=AsyncMock(),
        check_target=AsyncMock(return_value={"text": after}),
    )
    return SimpleNamespace(
        tasks=SimpleNamespace(input_policy=policy), sessions=transport, visible_handoffs=handoff
    )


@pytest.mark.asyncio
async def test_navigation_then_explicit_confirmation():
    bridge = fake(AFTER)
    result = await execute_dialog(
        bridge, {"principal": "chatgpt", "id": "nav"}, args(), None, BASE, AsyncMock(), AsyncMock()
    )
    assert (
        result["navigation_observed"]
        and result["selected_option"] == ALLOW
        and not result["submitted"]
    )
    assert bridge.sessions.return_key.await_count == 1
    assert bridge.sessions.return_key.call_args.kwargs["expected_screen"] == BASE
    bridge = fake(AFTER)
    result = await execute_dialog(
        bridge,
        {"principal": "chatgpt", "id": "confirm"},
        args(key="enter", submit=True, expected_dialog_option=ALLOW),
        None,
        AFTER,
        AsyncMock(),
        AsyncMock(),
    )
    assert result["submitted"] and not result["execution_confirmed"]
    assert bridge.sessions.return_key.await_count == 1
    assert not bridge.visible_handoffs.check_target.called


@pytest.mark.asyncio
async def test_wrong_option_or_changed_menu_never_confirms():
    bridge = fake(BASE)
    with pytest.raises(BridgeError):
        await execute_dialog(
            bridge,
            {"principal": "chatgpt", "id": "wrong"},
            args(key="enter", submit=True, expected_dialog_option=ALLOW),
            None,
            BASE,
            AsyncMock(),
            AsyncMock(),
        )
    assert not bridge.sessions.return_key.called
    bridge = fake(AFTER.replace("Mail (full access)", "Photos (full access)"))
    with pytest.raises(UncertainExecution):
        await execute_dialog(
            bridge,
            {"principal": "chatgpt", "id": "changed"},
            args(),
            None,
            BASE,
            AsyncMock(),
            AsyncMock(),
        )
    assert bridge.sessions.return_key.await_count == 1


# The existing native-transport fixture exercises bridge ownership and view binding.
from test_explicit_cli_edit import configure, send  # noqa: E402
from test_session_return import key_visible, literal_visible, visible  # noqa: E402,F401


@pytest.mark.asyncio
async def test_real_dispatch_bound_to_claude_dialog(key_visible, monkeypatch):  # noqa: F811
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    fields = await observed(BASE)
    fields.update(
        intent="claude_dialog",
        key="down",
        submit=False,
        expected_dialog_title=TITLE,
        expected_dialog_option=DENY,
    )
    calls = []

    async def press(pane, key, **guards):
        assert guards["expected_screen"] == BASE
        assert guards["dialog_only"] is True
        assert guards["identity_guard"][901].endswith("/bin/claude")
        calls.append(key)
        transport["text"] = AFTER

    monkeypatch.setattr(bridge.sessions.terminal_app, "press_key", press)
    result = await send(bridge, fields)
    assert calls == ["down"]
    assert result["navigation_observed"] and result["selected_option"] == ALLOW
    assert not result["return_sent"]


FOLDER = (
    "─" * 80 + "\n Trust this folder?\n\n /Users/test/Project 1\n\n"
    " Files here can run code without asking.\n"
    " Learn more: https://code.claude.com/docs/en/permissions\n\n"
    " ❯ No, exit\n   Yes, I trust this folder\n\n enter to confirm · esc to cancel\n"
)
TRUST_SELECTED = FOLDER.replace("❯ No", "  No").replace("   Yes", " ❯ Yes")


def test_complete_folder_menu_only():
    assert parse(FOLDER).selected == 0
    assert parse(TRUST_SELECTED).selected == 1
    for changed in (
        FOLDER.replace("/Users/test", "relative"),
        FOLDER.replace("without asking", "later"),
        FOLDER.replace("No, exit", "No"),
        FOLDER.replace("   Yes", " ❯ Yes"),
        FOLDER + "❯ new draft",
    ):
        assert parse(changed) is None


@pytest.mark.asyncio
async def test_folder_navigation_binds_path_and_never_grants_trust():
    request = args(expected_dialog_title="Trust this folder?", expected_dialog_option="No, exit")
    for changed in (False, True):
        bridge = fake(TRUST_SELECTED.replace("Project 1", "Other") if changed else TRUST_SELECTED)
        call = execute_dialog(
            bridge,
            {"principal": "chatgpt", "id": "folder"},
            request,
            None,
            FOLDER,
            AsyncMock(),
            AsyncMock(),
        )
        if changed:
            with pytest.raises(UncertainExecution):
                await call
        else:
            result = await call
            assert result["navigation_observed"] and not result["submitted"]
            assert not result["return_sent"]
        bridge.sessions.return_key.assert_awaited_once()
        assert bridge.sessions.return_key.await_args.kwargs["expected_screen"] == FOLDER
