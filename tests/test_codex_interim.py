"""Current-turn input uses exact existing sessions, no model or work resubmission."""

# ruff: noqa: F811

import copy
import json
import os
import subprocess

import pytest
from conftest import request
from test_direct_delivery import delivery, settled  # noqa: F401
from test_literal_session_input import literal_visible  # noqa: F401
from test_visible_handoff import callback, visible  # noqa: F401
from test_visible_selection import new_native_selection, new_row

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.cli_adapters.codex import CodexAdapter
from kirabridge.message_manager import MessageSend
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

FOOTER = "\n\nGPT-6.1-Sol medium · ~\n← for agents · ? for shortcuts\n"
WORKING = "◦ Working (12m • esc to interrupt)\n\n› " + FOOTER


async def setup_input(bridge, transport, monkeypatch, row=None):
    row = row or new_row()
    await new_native_selection(bridge, monkeypatch, row)
    transport.update(text=WORKING, literal_calls=[], turn="original", turn_starts=1)

    async def read(pane):
        assert pane == row["pane_id"]
        return transport["text"]

    async def insert(pane, text, **guards):
        assert guards["composer_only"]
        assert guards["identity_guard"][901].endswith("/bin/codex")
        transport["literal_calls"].append(("paste", text))
        # Simulate ongoing model output and a different foreground tab.
        row["selected"] = False
        transport["text"] = "◦ Working (13m • esc to interrupt)\n\n› " + text + FOOTER

    async def press_return(pane, **guards):
        assert guards["composer_only"] and guards["expected_screen"] == transport["text"]
        transport["literal_calls"].append(("return", None))
        transport["text"] = "◦ Working (14m • esc to interrupt)\n\n› " + FOOTER

    monkeypatch.setattr(bridge.sessions.terminal_app, "read", read)
    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", press_return)
    return row


def arguments(row):
    return {
        "pane_id": row["pane_id"],
        "expected_pid": 900,
        "expected_agent_pid": 901,
        "text": "Kurzer Zwischenstand?",
        "intent": "interim",
    }


async def test_working_exact_session_one_question_and_original_turn_continues(
    literal_visible,
    monkeypatch,  # noqa: F811
):
    bridge, transport, row = literal_visible
    await setup_input(bridge, transport, monkeypatch, row)
    value = request("session.input", arguments(row), task_id="interim-once")
    before = bridge.config.visible_handoffs.bindings["codex"].model_dump()
    async with bridge:
        bridge.prepare("chatgpt", value)
        result = await bridge.tasks.wait("chatgpt", value.task_id, timeout=5)
        assert result["state"] == "completed", result
        assert bridge.submit("chatgpt", value, "")["state"] == "completed"
        assert not bridge.store.db.execute("SELECT 1 FROM messages").fetchone()
        assert not bridge.store.db.execute("SELECT 1 FROM visible_handoffs").fetchone()
    assert transport["literal_calls"] == [("paste", "Kurzer Zwischenstand?"), ("return", None)]
    assert transport["turn_starts"] == 1 and transport["turn"] == "original"
    assert "Working" in transport["text"]
    assert bridge.config.visible_handoffs.bindings["codex"].model_dump() == before


@pytest.mark.parametrize("before_return", [False, True], ids=["paste", "return"])
async def test_interim_stops_when_catalog_downgrades_before_native_effect(
    literal_visible, monkeypatch, before_return
):
    bridge, transport, row = literal_visible
    await setup_input(bridge, transport, monkeypatch, row)
    calls = []

    def require_current(pane):
        calls.append(pane)
        if not before_return or transport["literal_calls"]:
            raise BridgeError("session_catalog_stale", "New observation is not complete")

    monkeypatch.setattr(bridge.sessions, "require_current_catalog", require_current, raising=False)
    with pytest.raises(BridgeError) as failure:
        await bridge.execute(
            {
                "id": "interim-catalog-downgrade",
                "principal": "chatgpt",
                "operation": "session.input",
                "args": arguments(row),
            },
            callback,
            callback,
        )

    assert calls == [row["pane_id"]] * (3 if before_return else 1)
    if before_return:
        assert transport["literal_calls"] == [("paste", "Kurzer Zwischenstand?")]
        assert isinstance(failure.value, UncertainExecution)
        assert failure.value.provider_error == {
            "cause_code": "session_catalog_stale",
            "paste_observed": True,
            "return_sent": False,
            "automatic_retry": False,
        }
    else:
        assert transport["literal_calls"] == []
        assert failure.value.code == "session_catalog_stale"


@pytest.mark.parametrize("case", ["user_block", "wrong_pid", "dialog", "idle"])
async def test_interim_refusals_send_no_input(literal_visible, monkeypatch, case):  # noqa: F811
    bridge, transport, row = literal_visible
    await setup_input(bridge, transport, monkeypatch, row)
    args = arguments(row)
    if case == "user_block":
        bridge.config.visible_handoffs.allow_interim_messages = False
    elif case == "wrong_pid":
        args["expected_agent_pid"] = 999
    elif case == "idle":
        transport["text"] = "› " + FOOTER
    else:
        transport["text"] = WORKING + "\nApproval required"
    with pytest.raises(BridgeError):
        await bridge.execute(
            {"id": "refused", "principal": "chatgpt", "operation": "session.input", "args": args},
            callback,
            callback,
        )
    assert not transport["literal_calls"]


async def test_message_uses_explicit_session_during_existing_turn_without_new_work(
    delivery,
    monkeypatch,  # noqa: F811
):
    bridge, transport, direct, _, _ = delivery
    bridge.config.session_input_policy.enabled = False
    row = await setup_input(bridge, transport, monkeypatch)
    # Existing recipient ownership must not block a separately addressed question.
    direct.targets.add(("recipient", "codex"))
    direct.targets.add(("pane", row["pane_id"]))
    before = copy.deepcopy(direct.targets)
    original = bridge.messages._send(
        "chatgpt",
        MessageSend(
            recipient="codex",
            conversation_id="original-running",
            idempotency_key="original-work",
            kind="work",
            body="Continue work",
            dispatch=False,
        ),
        visible_internal=True,
    )
    _, binding = bridge.sessions.explicit_agent_binding(row)
    bridge.store.db.execute(
        "INSERT INTO visible_handoffs VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            "original-turn",
            "chatgpt",
            "codex",
            "original-request-hash",
            json.dumps(binding.model_dump()),
            original["id"],
            "sent",
            1,
            1,
            json.dumps({"return_sent": True}),
        ),
    )
    original_handoff = tuple(
        bridge.store.db.execute(
            "SELECT * FROM visible_handoffs WHERE id='original-turn'"
        ).fetchone()
    )

    async def no_agent(*args, **kwargs):
        raise AssertionError("Interim messages must never call agent.execute")

    monkeypatch.setattr(bridge.agents, "execute", no_agent)
    msg = MessageSend(
        recipient="codex",
        conversation_id="interim",
        idempotency_key="once",
        body="Kurzer Zwischenstand?",
        kind="question",
        request_reply=False,
        interim_session={
            k: v
            for k, v in arguments(row).items()
            if k in {"pane_id", "expected_pid", "expected_agent_pid"}
        },
    )
    sent = bridge.messages.send("chatgpt", msg)
    direct.submit("chatgpt", sent["id"])
    await settled(direct)
    current = bridge.messages.get("chatgpt", sent["id"])
    assert current["processing"]["state"] == "completed", current
    assert current["processing"]["evidence"]["new_agent_turn"] is False
    assert not current["acknowledged"]  # Delivery is not invented agent processing/ACK.
    assert bridge.messages.send("chatgpt", msg)["id"] == sent["id"]
    assert not direct.submit("chatgpt", sent["id"])
    assert transport["literal_calls"] == [("paste", msg.body), ("return", None)]
    assert direct.targets == before and transport["turn_starts"] == 1
    assert (
        tuple(
            bridge.store.db.execute(
                "SELECT * FROM visible_handoffs WHERE id='original-turn'"
            ).fetchone()
        )
        == original_handoff
    )
    assert bridge.store.db.execute("SELECT count(*) FROM visible_handoffs").fetchone()[0] == 1


def test_native_guard_allows_output_and_tab_change_but_not_composer_change():
    guard = TerminalAppTransport.native_screen_guard(WORKING, composer_only=True)

    def run(screen):
        script = "const tab={history:()=>" + json.dumps(screen) + "};" + guard
        return subprocess.run(["node", "-e", script], capture_output=True).returncode

    assert run(WORKING.replace("12m", "13m")) == 0
    assert run(WORKING.replace("› ", "› foreign draft")) != 0
    assert run("Finished response\n\n› " + FOOTER) != 0
    assert run("Approval required\n◦ Working (13m • esc to interrupt)\n\n› " + FOOTER) != 0
    assert run("Approval required\n\n" + WORKING) == 0


def test_working_observation_separates_new_work_and_interim_action(literal_visible):  # noqa: F811
    bridge, _, _ = literal_visible
    binding = bridge.config.visible_handoffs.bindings["codex"]
    state = CodexAdapter().observe(WORKING, binding)
    assert state["ready"] is False and state["interim_ready"] is True
    assert state["allowed_actions"] == ["interim_message"]


def test_old_message_hash_shape_is_unchanged():
    msg = MessageSend(
        recipient="codex", conversation_id="existing", idempotency_key="old", body="Hi"
    )
    assert "interim_session" not in msg.model_dump()


async def test_unknown_paste_is_not_replayed_or_submitted(delivery, monkeypatch):
    bridge, transport, direct, _, _ = delivery
    bridge.config.session_input_policy.enabled = False
    row = await setup_input(bridge, transport, monkeypatch)

    async def ambiguous_insert(pane, text, **guards):
        transport["literal_calls"].append(("paste", text))
        transport["text"] = "◦ Working (13m • esc to interrupt)\n\n› foreign draft" + FOOTER

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", ambiguous_insert)
    msg = MessageSend(
        recipient="codex",
        conversation_id="uncertain",
        idempotency_key="unknown-once",
        body="Kurzer Zwischenstand?",
        kind="question",
        request_reply=False,
        interim_session={
            k: v
            for k, v in arguments(row).items()
            if k in {"pane_id", "expected_pid", "expected_agent_pid"}
        },
    )
    sent = bridge.messages.send("chatgpt", msg)
    direct.submit("chatgpt", sent["id"])
    await settled(direct)
    assert bridge.messages.get("chatgpt", sent["id"])["processing"]["state"] == "unknown"
    assert bridge.messages.send("chatgpt", msg)["id"] == sent["id"]
    assert not direct.submit("chatgpt", sent["id"])
    assert transport["literal_calls"] == [("paste", msg.body)]


def test_busy_composer_native_echo_and_verifier(literal_visible):
    bridge, _, _ = literal_visible
    binding = bridge.config.visible_handoffs.bindings["codex"]
    before = WORKING.replace("›", "»")
    after = before.replace("» ", "» Frage?")
    adapter = CodexAdapter()
    assert adapter.interim_readiness(before, binding)["ready"]
    script = (
        adapter.paste_source("Frage?")
        + "console.log(observedPaste("
        + json.dumps(before)
        + ","
        + json.dumps(after)
        + ",100));"
    )
    # console.log(true) is yellow when Node honors FORCE_COLOR, including over NO_COLOR.
    node_env = os.environ.copy()
    node_env.update(FORCE_COLOR="0", NO_COLOR="1", CLICOLOR_FORCE="0", TERM="dumb")
    result = subprocess.run(
        ["node", "-e", script],
        capture_output=True,
        text=True,
        check=True,
        env=node_env,
    )
    assert result.stdout.strip() == "true"
    from kirabridge.interim_message import normalized_composer

    assert adapter.insertion_observed(
        normalized_composer(after), "Frage?", normalized_composer(before)
    )


async def test_interim_target_is_part_of_original_idempotency(delivery):
    bridge, _, _, _, _ = delivery
    value = MessageSend(
        recipient="codex",
        conversation_id="bound",
        idempotency_key="bound-once",
        body="Frage?",
        interim_session={
            "pane_id": "terminal:202:ttys006",
            "expected_pid": 900,
            "expected_agent_pid": 901,
        },
    )
    original = bridge.messages.send("chatgpt", value)
    changed = value.model_copy(
        update={
            "interim_session": value.interim_session.model_copy(update={"expected_agent_pid": 999})
        }
    )
    with pytest.raises(BridgeError) as caught:
        bridge.messages.send("chatgpt", changed)
    assert caught.value.code == "idempotency_conflict"
    assert bridge.messages.interim_target(original["id"]).expected_agent_pid == 901


async def test_user_block_is_exposed_by_session_observation(literal_visible, monkeypatch):
    bridge, transport, row = literal_visible
    await setup_input(bridge, transport, monkeypatch, row)
    bridge.config.visible_handoffs.allow_interim_messages = False
    state = await bridge.visible_handoffs.observe_readiness(
        "chatgpt",
        {"pane_id": row["pane_id"], "expected_pid": 900, "text": WORKING},
    )
    assert not state["interim_ready"]
    assert "interim_message" not in state["allowed_actions"]


@pytest.mark.parametrize("badge", ["", "Goal stalled (/goal resume)"])
def test_tab_queue_is_a_pinned_footer_change_not_a_draft_substring(badge):
    from kirabridge.interim_message import queue_frame

    divider = "\n" + " " * 132 + "\n  GPT-6.3-Astra medium · ~\n"
    old = "  ← for agents · ? for shortcuts"
    new = "  tab to queue message"
    if badge:
        old, new = old.ljust(104) + badge, new.ljust(104) + badge
    before = "› " + divider + old
    after = "› Test" + divider + new
    assert queue_frame(before, after) == "› Test" + divider + old
    assert not queue_frame(before, after + "!")
    assert not queue_frame(before, after + "\nApproval required")
    assert not queue_frame(before, after.replace("Astra", "Another"))
    assert not queue_frame(before, "› tab to queue message" + divider + old)


def test_title_wrap_only_when_bound_to_exact_workspace_title_and_width():
    from kirabridge.cli_adapters.rendering import canonical_codex_title

    title = "Bestätige sichtbaren KiraBridge-Test"
    model = "  GPT-6.3-Astra medium · /tmp/test · "
    width = len(model) + 25
    base = "› Entwurf\n" + " " * width + "\n" + model
    clipped = base + title[:24] + "…"
    wrapped = base + "Bestätige sichtbaren\n  KiraBridge-Test"
    for footer in ("", "\n  tab to queue message", "\n  ← for agents · ? for shortcuts"):
        for frame in (clipped, wrapped):
            assert (
                canonical_codex_title(frame + footer, "/tmp/test", title) == base + title + footer
            )
            for cwd, name in (("/tmp/other", title), ("/tmp/test", "anderer Titel")):
                assert canonical_codex_title(frame + footer, cwd, name) == frame + footer
    dialog = wrapped + "\n  Approval required"
    assert canonical_codex_title(dialog, "/tmp/test", title) == dialog


async def test_tab_queue_never_submits_or_repeats_a_draft(literal_visible, monkeypatch):
    bridge, transport, row = literal_visible
    await setup_input(bridge, transport, monkeypatch, row)
    terminal = bridge.sessions.terminal_app
    paste = terminal.insert

    async def insert(*args, **kwargs):
        await paste(*args, **kwargs)
        transport["text"] = transport["text"].replace(
            "← for agents · ? for shortcuts", "tab to queue message"
        )

    async def key(pane, key, **guards):
        assert guards["composer_only"] and guards["expected_screen"] == transport["text"]
        assert guards["identity_guard"][901].endswith("/bin/codex")
        transport["literal_calls"].append((key, None))

    monkeypatch.setattr(terminal, "insert", insert)
    monkeypatch.setattr(terminal, "press_key", key)
    value = request("session.input", arguments(row), task_id="interim-tab-once")
    async with bridge:
        bridge.prepare("chatgpt", value)
        result = await bridge.tasks.wait("chatgpt", value.task_id, timeout=5)
        assert result["state"] == "unknown", result
        assert result["error"]["code"] == "visible_insert_unknown"
    assert transport["literal_calls"] == [("paste", "Kurzer Zwischenstand?")]


def test_streaming_footer_only_allows_interim(literal_visible):
    from kirabridge.cli_adapters import adapter_for
    from kirabridge.interim_message import queue_frame

    bridge, _, _ = literal_visible
    binding = bridge.config.visible_handoffs.bindings["codex"]
    adapter = adapter_for("codex")
    footer = "\n" + " " * 132 + "\n  GPT-6.3-Astra medium · ~\n  ← for agents · esc to interrupt"
    raw = "› " + footer
    observed = adapter.observe(raw, binding)
    assert observed["interim_ready"] and not observed["ready"]
    assert not adapter.observe(raw, binding, {"state": "idle"})["interim_ready"]
    assert not adapter.observe(raw + "!", binding)["interim_ready"]
    assert not adapter.return_readiness("› Text" + footer, binding)["ready"]
    assert (
        queue_frame(
            raw,
            "› Text" + footer.replace("← for agents · esc to interrupt", "tab to queue message"),
        )
        == "› Text" + footer
    )


@pytest.mark.parametrize("hint", ["← for agents · esc to interrupt", "tab to queue message"])
def test_stream_guard_pins_live_footer_after_progress_row_disappears(hint):
    footer = "\n" + " " * 132 + "\n  GPT-6.3-Astra medium · ~\n  " + hint
    composer = "› " + ("Text" if hint.startswith("tab") else "") + footer
    guard = TerminalAppTransport.native_screen_guard("1. Ausgabe\n" + composer, composer_only=True)

    def run(screen):
        script = "const tab={history:()=>" + json.dumps(screen) + "};" + guard
        return subprocess.run(["node", "-e", script], capture_output=True).returncode

    assert run("2. Ausgabe\n" + composer) == 0
    assert run("Approval required\n" + composer) != 0
    assert run("Done\n" + composer.replace(hint, "← for agents · ? for shortcuts")) != 0


async def test_explicit_interim_extends_draft_without_submit(literal_visible, monkeypatch):
    bridge, transport, row = literal_visible
    await setup_input(bridge, transport, monkeypatch, row)
    transport["text"] = WORKING.replace("› ", "› user draft")

    async def insert(pane, text, **guards):
        assert guards["composer_only"] == "codex"
        transport["literal_calls"].append(("paste", text))
        transport["text"] = (
            transport["text"].replace("user draft", "user draft" + text) + "\nError: provider"
        )

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    result = await bridge.execute(
        {
            "id": "interim-draft",
            "principal": "chatgpt",
            "operation": "session.input",
            "args": arguments(row),
        },
        callback,
        callback,
    )
    assert result["draft_preserved"] and not result["submitted"]
    assert transport["literal_calls"] == [("paste", arguments(row)["text"])]


@pytest.mark.parametrize("selection", ["explicit", "automatic", "execute", "moved", "replaced"])
async def test_active_wrapper_does_not_consume_the_agent_input_slot(
    literal_visible, monkeypatch, selection
):
    import asyncio

    bridge, transport, row = literal_visible
    await setup_input(bridge, transport, monkeypatch, row)
    pane = row["pane_id"]
    terminal = bridge.sessions.terminal_app
    identity = await terminal.process_identity(900)
    command = {"argv": ["/bin/echo", "fixture"], "cwd": "/tmp"}
    if selection == "explicit":
        command.update(pane_id=pane, expected_pid=900, create_if_needed=False)
    wrapper = request(
        "terminal.execute" if selection == "execute" else "terminal.visible",
        command,
        task_id="wrapper",
    )
    posted, release, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
    real = bridge.tasks.executor

    async def executor(task, running, progress):
        if task["id"] != "wrapper":
            return await real(task, running, progress)
        await running({"execution_route": "visible_terminal", "pane_id": pane, "expected_pid": 900})
        await release.wait()
        await progress(
            {
                "evidence_type": "visible_command_posted",
                "pane_id": pane,
                "expected_pid": 900,
                "shell_identity": identity,
            }
        )
        posted.set()
        await finish.wait()
        return {"success": True}

    monkeypatch.setattr(bridge.tasks, "executor", executor)
    monkeypatch.setattr(bridge.tasks, "preflight", None)

    def submit(name, **changes):
        return bridge.prepare(
            "chatgpt", request("session.input", {**arguments(row), **changes}, task_id=name)
        )

    async with bridge:
        try:
            bridge.prepare("chatgpt", wrapper)
            await asyncio.wait_for(bridge.tasks.wait_delivery("wrapper"), 3)
            if selection in {"moved", "replaced"}:
                row["pane_id"] = "terminal:303:ttys006"
            assert submit("too-early")["error"]["code"] == "execution_busy"
            release.set()
            await asyncio.wait_for(posted.wait(), 3)
            assert submit("wrong-shell", expected_pid=899)["error"]["code"] == "execution_busy"
            if selection == "replaced":
                original = terminal.process_identity

                async def replaced(pid, **kwargs):
                    current = await original(pid, **kwargs)
                    return current.replace("12:00:00", "12:01:00") if pid == 900 else current

                monkeypatch.setattr(terminal, "process_identity", replaced)
            assert submit("follow")["state"] == "accepted"
            assert submit("collision-old", pane_id=pane)["error"]["code"] == "execution_busy"
            assert submit("collision")["error"]["code"] == "execution_busy"
            result = await bridge.tasks.wait("chatgpt", "follow", 5)
            if selection == "replaced":
                assert result["error"]["code"] == "visible_target_changed"
                assert not transport["literal_calls"]
                return
            assert result["state"] == "completed", result
            assert bridge.store.get("wrapper")["state"] == "running"
            assert transport["literal_calls"] == [
                ("paste", "Kurzer Zwischenstand?"),
                ("return", None),
            ]
        finally:
            finish.set()


@pytest.mark.parametrize("change", ["exact", "other-workspace", "dialog", "wrong-text"])
async def test_codex_0179_enter_steers_only_verified_live_composer(
    literal_visible, monkeypatch, change
):
    bridge, transport, row = literal_visible
    await setup_input(bridge, transport, monkeypatch, row)
    progress = "◦ Working (4s • esc to interrupt)\n \n" + " " * 80 + "\n"
    footer = "\n" + " " * 80 + "\n  gpt-5.4 default · /private/tmp/test · Title\n"
    hint = "  ← for agents · ? for shortcuts                       ⚠ 1 warning · f2 to view"
    transport["text"] = progress + "› Ask Codex to do anything".ljust(80) + footer + hint + "\n"
    terminal = bridge.sessions.terminal_app

    async def insert(pane, text, **guards):
        transport["literal_calls"].append(("paste", text))
        tail = footer.replace("/test", "/other") if change == "other-workspace" else footer
        if change == "wrong-text":
            text += "!"
        transport["text"] = progress + ("› " + text).ljust(80) + tail + "  tab to queue message\n"
        if change == "dialog":
            transport["text"] += "Approval required\n"

    monkeypatch.setattr(terminal, "insert", insert)

    async def columns(*args, **kwargs):
        return 80

    monkeypatch.setattr(terminal, "input_columns", columns)
    # Match the native transient Codex binding, including its empty placeholder.
    bridge.config.visible_handoffs.bindings[
        "codex"
    ].ready_pattern = r"›(?: Ask Codex to do anything)?"
    value = request("session.input", arguments(row), task_id="codex-0179")
    async with bridge:
        bridge.prepare("chatgpt", value)
        result = await bridge.tasks.wait("chatgpt", value.task_id, 5)
    assert (result["state"] == "completed") is (change == "exact"), (
        result.get("error"),
        result.get("evidence"),
    )
    calls = transport["literal_calls"]
    assert calls == [("paste", "Kurzer Zwischenstand?")] + (
        [("return", None)] if change == "exact" else []
    )
