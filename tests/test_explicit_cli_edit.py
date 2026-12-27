"""One real session.input dispatch per simulated native interaction."""

import pytest
from test_cli_dynamic_readiness import RULE, widget
from test_session_return import key_visible, literal_visible, visible  # noqa: F401
from test_visible_handoff import callback

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.cli_adapters.rendering import replaced_suggestion


def frame(cli, text, n=1):
    if cli == "kiros":
        return f"Warning: {n}\nkiros> {text}"
    if cli == "gemini":
        body = f" > {text}\n ~/work no sandbox gemini-2.5-pro"
    elif cli == "copilot":
        body = f"{RULE}\n❯ {text}\n{RULE}\n shift+tab switch mode · ctrl+q enqueue"
    else:
        body = widget(cli, text)
    return f"⠋ Working ({n}s · esc to interrupt)\nWarning: {n}\n{body}\nError: {n}"


def configure(bridge, row, cli):
    row.update(window_id=202, process_owner_verified=True)
    row["processes"][1].update(name=cli, image="/bin/" + cli)
    bridge.config.agents[cli] = bridge.config.agents["codex"]
    bridge.config.principals["chatgpt"].agents.append(cli)
    bridge.config.visible_handoffs.bindings.pop(cli, None)


async def send(bridge, args):
    return await bridge.execute(
        {"principal": "chatgpt", "id": "edit", "operation": "session.input", "args": args},
        callback,
        callback,
    )


@pytest.mark.parametrize(
    "cli", ["claude", "codex", "grok", "qwen", "gemini", "copilot", "opencode", "kiros"]
)
@pytest.mark.parametrize("draft", ["", "AC"])
async def test_exact_native_input_without_configured_template(key_visible, monkeypatch, cli, draft):  # noqa: F811
    bridge, transport, row, observed = key_visible
    configure(bridge, row, cli)
    transport["text"] = frame(cli, draft)
    combined = "ABC" if draft else "B"
    calls = []

    async def insert(pane, text, **guards):
        assert guards["identity_guard"][901].endswith("/bin/" + cli)
        assert guards["composer_only"] == cli
        calls.append(text)
        transport["text"] = frame(cli, combined, 2)

    async def enter(pane, **guards):
        assert guards["expected_screen"] == frame(
            cli, combined, 3 if draft and cli == "claude" else 2
        )
        assert guards["composer_only"] == cli
        calls.append("Return")

    async def press_key(pane, key, **guards):
        assert key == "right" and guards["composer_only"] == "claude"
        calls.append(key)

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_key", press_key)
    result = await send(bridge, dict(pane_id=row["pane_id"], expected_pid=900, text="B"))
    assert result["submitted"] is (not draft)
    assert result["insertion_verified"]
    assert cli not in bridge.config.visible_handoffs.bindings
    if draft:
        assert calls == ["B"] and result["requires_explicit_return"]
        args = await observed(transport["text"])
        transport["text"] = frame(cli, combined, 3)
        await send(bridge, args)
    assert calls == (["B", "right", "Return"] if draft and cli == "claude" else ["B", "Return"])


@pytest.mark.parametrize(
    "change", ["overwritten", "dialog", "other", "wrong_pid", "disabled", "denied"]
)
async def test_no_return_for_failed_proof(key_visible, monkeypatch, change):  # noqa: F811
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    transport["text"] = frame("claude", "AC")
    args = dict(pane_id=row["pane_id"], expected_pid=900, text="B")
    if change in {"other", "dialog"}:
        args = await observed(transport["text"])
        transport["text"] = (
            frame("claude", "AD")
            if change == "other"
            else transport["text"] + "\nApproval required"
        )
    if change == "denied":
        bridge.config.principals["chatgpt"].agents = []
    if change == "disabled":
        bridge.config.visible_handoffs.allow_interim_messages = False
        transport["text"] = "✻ Thinking… (2s · esc to interrupt)\n" + widget("claude", "AC")
    if change == "wrong_pid":
        args.update(intent="interim", expected_agent_pid=999)
    calls = []

    async def insert(*a, **kwargs):
        calls.append("paste")
        transport["text"] = frame("claude", "XB")

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    with pytest.raises((BridgeError, UncertainExecution)):
        await send(bridge, args)
    assert calls == (["paste"] if change == "overwritten" else [])
    assert not transport["literal_calls"]


def test_gemini_interpreter_requires_an_installed_entry_point():
    from kirabridge.platform_adapters.terminal_app import _GEMINI_ARGS

    assert _GEMINI_ARGS.fullmatch("node --no-warnings=DEP0040 /usr/local/bin/gemini")
    assert not _GEMINI_ARGS.fullmatch("node /tmp/gemini /usr/local/bin/gemini")
    assert not _GEMINI_ARGS.fullmatch("node /tmp/bin/gemini")


@pytest.mark.parametrize("cli", ["claude", "opencode", "grok", "codex"])
@pytest.mark.parametrize(
    "dialog", ["Approval required", "Allow access?\n  1. Allow once\n  2. Deny"]
)
async def test_permission_dialog_cannot_use_legacy_return(key_visible, cli, dialog):  # noqa: F811
    bridge, transport, row, observed = key_visible
    configure(bridge, row, cli)
    args = await observed(widget(cli, "draft") + "\n" + dialog)
    with pytest.raises(BridgeError):
        await send(bridge, args)
    assert not transport["literal_calls"]


@pytest.mark.parametrize("cli", ["qwen", "gemini", "copilot", "opencode", "grok", "claude"])
async def test_active_turn_uses_native_enter(key_visible, monkeypatch, cli):  # noqa: F811
    bridge, transport, row, _ = key_visible
    configure(bridge, row, cli)

    def live(text):
        if cli == "qwen":
            return widget(cli, text).replace(
                "Auto-Modus", "Enter to steer · Ctrl+Q to queue · Auto-Modus"
            )
        if cli == "claude":
            return "✳ Thinking… (9s · ↓ 2 tokens)\n" + widget(cli, text)
        return "Working… (esc to interrupt)\n" + frame(cli, text)

    transport["text"] = live("")
    calls = []

    async def insert(pane, text, **guards):
        calls.append(text)
        transport["text"] = live(text)

    async def enter(pane, **guards):
        calls.append("Return")

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    result = await send(
        bridge,
        dict(
            pane_id=row["pane_id"],
            expected_pid=900,
            text="B",
            intent="interim",
            expected_agent_pid=901,
        ),
    )
    assert result["submitted"] and calls == ["B", "Return"]


def test_group_focus_is_distinct_from_the_explicit_window_and_tty(visible):  # noqa: F811
    from test_visible_selection import new_row

    bridge, _ = visible
    row = new_row()
    configure(bridge, row, "claude")
    row.update(
        transport="terminal_app", tab_count=7, selection_ambiguous=True, identity_ambiguous=False
    )
    target, binding = bridge.sessions.explicit_agent_binding(row)
    assert target == "claude" and binding.pane_id == row["pane_id"] and binding.agent_pid == 901
    for conflict in (
        {"identity_ambiguous": True},
        {"window_id": 203},
        {"tty": "/dev/ttys002"},
        {"process_owner_verified": False},
    ):
        with pytest.raises(BridgeError):
            bridge.sessions.explicit_agent_binding({**row, **conflict})


# Frames as Claude Code 2.x drew them on 2026-12-24: the predicted next prompt is plain
# text in the composer, and background agents tick below it every second.
def claude_frame(text, seconds=6):
    return (
        f"⏺ Fertig.\n{RULE}\n❯ {text}\n{RULE}\n"
        "  ⏵⏵ auto mode on (shift+tab to cycle) · 5 background tasks · ← 2 agents · ↓ to manage\n"
        "  ⏺ main\n"
        "  ◯ general-purpose  Retesting Calendar card      "
        f"1h 6m {seconds}s · ↓ 163.7k tokens"
    )


@pytest.mark.parametrize(
    "old,submits",
    [
        ("Führe die Tests aus", True),
        ("[Pasted text #1 +4 lines]", False),
        ("erste Zeile\n  zweite Zeile", False),
    ],
)
async def test_suggestion_vanishes_on_paste_and_return_is_sent_once(
    key_visible,  # noqa: F811
    monkeypatch,
    old,
    submits,
):
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    transport["text"] = claude_frame(old)
    calls = []

    async def insert(pane, text, **guards):
        calls.append(text)
        transport["text"] = claude_frame(text, 7)

    async def enter(pane, **guards):
        assert guards["expected_screen"] == claude_frame("Bitte weiter", 7)
        calls.append("Return")

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    args = dict(pane_id=row["pane_id"], expected_pid=900, text="Bitte weiter")
    if submits:
        result = await send(bridge, args)
        assert result["submitted"] and result["return_sent"] and not result["draft_preserved"]
        assert calls == ["Bitte weiter", "Return"]
    else:
        with pytest.raises(UncertainExecution):
            await send(bridge, args)
        assert calls == ["Bitte weiter"]


def test_a_real_draft_that_survives_the_paste_is_not_a_suggestion():
    before = claude_frame("mein Entwurf")
    assert not replaced_suggestion("claude", before, claude_frame("mein EntwurfB"), "B")
    assert replaced_suggestion("claude", before, claude_frame("B", 9), "B")
    assert not replaced_suggestion("codex", "› alt", "› B", "B")


@pytest.mark.parametrize("key,changed", [("right", False), ("enter", False), ("enter", True)])
async def test_idle_claude_suggestion_right_then_optional_return(
    key_visible,  # noqa: F811
    monkeypatch,
    key,
    changed,
):
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    screen = widget("claude", "Prepare the cards")
    args = await observed(screen)
    args.update(key=key, submit=key == "enter")
    calls = []

    async def press_key(pane, value, **guards):
        assert guards["identity_guard"][901].endswith("/bin/claude")
        assert guards["composer_only"] == "claude"
        assert guards["expected_screen"] == screen
        calls.append(value)
        if changed:
            transport["text"] = widget("claude", "Different draft")

    async def enter(pane, **guards):
        assert guards["expected_screen"] == screen
        calls.append("Return")

    monkeypatch.setattr(bridge.sessions.terminal_app, "press_key", press_key)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    if changed:
        with pytest.raises(UncertainExecution):
            await send(bridge, args)
        assert calls == ["right"]
    else:
        result = await send(bridge, args)
        assert result["submitted"] is (key == "enter")
        assert result["navigation_key_sent"] is True
        assert result["navigation_observed"] is True
        assert calls == (["right", "Return"] if key == "enter" else ["right"])


@pytest.mark.parametrize("screen", ["", "Other"])
async def test_right_refuses_empty_or_changed_claude_field(key_visible, monkeypatch, screen):  # noqa: F811
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    args = await observed(widget("claude", "Prepare the cards"))
    args.update(key="right", submit=False)
    transport["text"] = widget("claude", screen)
    calls = []

    async def press_key(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(bridge.sessions.terminal_app, "press_key", press_key)
    with pytest.raises(BridgeError):
        await send(bridge, args)
    assert not calls


@pytest.mark.parametrize("valid", [False, True])
async def test_literal_clipped_never_returns_without_full_native_proof(
    key_visible,  # noqa: F811
    monkeypatch,
    valid,
):
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    screen = widget("claude", "")
    transport["text"] = screen
    payload = "Full prompt with a longer prefix and exact tail"
    clipped = "─── ↑ 1 more ───\n  and exact tail\n─────────────\n  ⏵⏵ auto mode on"
    calls = []

    async def insert(pane, text, **guards):
        assert text == payload
        calls.append("paste")
        transport["text"] = clipped
        return {"clipped_candidate": True}

    async def verify(pane, text, **guards):
        assert text == payload and guards["expected_screen"] == clipped
        assert guards["identity_guard"][901].endswith("/bin/claude")
        calls.append("verify")
        if not valid:
            raise UncertainExecution("visible_insert_unknown", "prefix changed")
        calls.append("Return")
        return {"full_clipped_payload_verified": True, "return_sent": True}

    async def forbidden(*args, **kwargs):
        raise AssertionError("Never submit clipped draft via ordinary Return")

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_verified_clipped_return", verify)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", forbidden)
    args = dict(pane_id=row["pane_id"], expected_pid=900, expected_agent_pid=901, text=payload)
    if valid:
        result = await send(bridge, args)
        assert result["submitted"] is True and result["insertion_verified"] is True
        assert result["execution_confirmed"] is False
        assert calls == ["paste", "verify", "Return"]
    else:
        with pytest.raises(UncertainExecution):
            await send(bridge, args)
        assert calls == ["paste", "verify"]


@pytest.mark.parametrize("change", ["clock", "draft", "mode", "busy"])
async def test_guarded_claude_escape(key_visible, monkeypatch, change):  # noqa: F811
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    args = await observed("old history" + "\n" * 36 + claude_frame("Example"))
    args["key"] = "escape"
    screen = "history" + "\n" * 36 + claude_frame("Other" if change == "draft" else "Example", 7)
    if change == "mode":
        screen = screen.replace("auto mode on", "plan mode on")
    if change == "busy":
        screen = screen.replace("⏺ Fertig.", "✳ Thinking… (9s · ↓ 2 tokens)")
    transport["text"] = screen
    calls = []

    async def press(pane, key, **guards):
        calls.append(key)
        assert guards["expected_screen"] == screen
        transport["text"] = claude_frame("", 8)

    monkeypatch.setattr(bridge.sessions.terminal_app, "press_key", press)
    if change == "clock":
        result = await send(bridge, args)
        assert result["navigation_observed"] and not result["submitted"] and calls == ["escape"]
    else:
        with pytest.raises(BridgeError):
            await send(bridge, args)
        assert not calls


async def test_claude_stale_reference_recovers_only_before_return(monkeypatch):
    import asyncio
    import json
    import shutil
    import subprocess

    from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

    node = shutil.which("node")
    if not node:
        pytest.skip("JS runtime unavailable")
    t = TerminalAppTransport(asyncio.Lock())
    for name in (
        "native_write_inventory",
        "native_identity_guard",
        "native_keyboard_guard",
        "native_screen_guard",
    ):
        monkeypatch.setattr(t, name, lambda *a, **k: "")
    monkeypatch.setattr(
        t,
        "native_focus",
        lambda _: (
            """
    function checkFocus(){}
    if(++reads===1 && failRead)throw {errorNumber:-1728};
    const se={keyCode(c){keys.push(c);throw {errorNumber:-1728}}};
    """
        ),
    )

    async def native(source, *, mutation):
        assert mutation
        for flag, reads in (("true", 2), ("false", 1)):
            js = (
                "function delay(){} let failRead="
                + flag
                + ",reads=0,keys=[];try{"
                + source
                + "}catch(e){} console.log(JSON.stringify([reads,keys]))"
            )
            data = await asyncio.to_thread(subprocess.check_output, [node, "-e", js], text=True)
            assert json.loads(data) == [reads, [36]]

    monkeypatch.setattr(t, "native", native)
    await t.press_key(
        "terminal:123:ttys004",
        "enter",
        composer_only="claude",
        expected_screen="draft",
        identity_guard={1: "a"},
    )


async def test_unreserved_edit_rechecks_field_without_redundant_preflight(key_visible, monkeypatch):  # noqa: F811
    bridge, transport, row, _ = key_visible
    configure(bridge, row, "codex")
    transport["text"] = frame("codex", "")
    checks = []
    original = bridge.visible_handoffs.check_target

    async def check(*args, **kwargs):
        checks.append("read")
        return await original(*args, **kwargs)

    async def insert(pane, text, **guards):
        assert checks == ["read"]
        assert guards["expected_screen"] == transport["text"]
        assert guards["composer_only"] == "codex"
        transport["text"] = frame("codex", text)

    monkeypatch.setattr(bridge.visible_handoffs, "check_target", check)
    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    result = await send(
        bridge,
        dict(
            pane_id=row["pane_id"],
            expected_pid=900,
            expected_agent_pid=901,
            text="probe",
            submit=False,
        ),
    )
    assert result["insertion_verified"] and not result["submitted"]


@pytest.mark.parametrize("key", ["left", "backspace", "delete"])
@pytest.mark.parametrize("cli", ["codex", "claude"])
async def test_draft_key_once_without_submit(key_visible, monkeypatch, key, cli):  # noqa: F811
    bridge, transport, row, observed = key_visible
    configure(bridge, row, cli)
    screen = widget(cli, "Entwurf") if cli == "claude" else "› Entwurf\n\n  GPT-6 high · ~"
    args = await observed(screen)
    args.update(key=key, submit=False)
    calls = []

    async def press(pane, value, **guards):
        assert guards["identity_guard"][901].endswith("/bin/" + cli)
        assert guards["composer_only"] == cli and guards["expected_screen"] == screen
        calls.append(value)

    monkeypatch.setattr(bridge.sessions.terminal_app, "press_key", press)
    result = await send(bridge, args)
    assert calls == [key] and result["navigation_key_sent"]
    assert not result["submitted"] and not result["return_sent"] and not result["automatic_retry"]


@pytest.mark.parametrize(
    "case", ["changed", "dialog", "working", "empty", "wrong_pid", "slash", "hidden"]
)
async def test_refuse_unproven_draft_edit(key_visible, monkeypatch, case):  # noqa: F811
    bridge, transport, row, observed = key_visible
    configure(bridge, row, "claude")
    field = {"empty": "", "slash": "/help", "hidden": "[Pasted Content 21 chars]"}.get(
        case, "Entwurf"
    )
    screen = widget("claude", field)
    if case == "dialog":
        screen += "\nApproval required"
    if case == "working":
        screen = "✻ Thinking… (2s · esc to interrupt)\n" + screen
    args = await observed(screen)
    args.update(key="delete", submit=False)
    if case == "changed":
        transport["text"] = widget("claude", "Anderer Text")
    if case == "wrong_pid":
        args["expected_agent_pid"] = 999

    async def fail(*args, **kwargs):
        pytest.fail("No input may be sent")

    monkeypatch.setattr(bridge.sessions.terminal_app, "press_key", fail)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", fail)
    with pytest.raises(BridgeError):
        await send(bridge, args)
