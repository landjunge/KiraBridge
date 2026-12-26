"""Actual coordinator paths with simulated Terminal only; never native input."""

import pytest
from conftest import request
from test_literal_session_input import literal_visible  # noqa: F401
from test_session_return import key_visible as key_visible

from kirabridge.bridge_core.models import BridgeError

pytest_plugins = ("test_visible_handoff",)

FOOTER = "\n\n  GPT-6.1-Sol xhigh · ~\n"
COPY = "› " + FOOTER + "  ⌃c copy · enter copy & follow · esc clear\n"
SCROLL = (
    "↓ Back to bottom · esc\n\n› Existing draft\n  continues here"
    + FOOTER
    + "  esc latest             ⚠ 1 warning · f2 to view\n"
)
DRAFT = "› Existing draft\n  continues here" + FOOTER + "  ⚠ 1 warning · f2 to view\n"


async def install_escape(bridge, transport, after):
    async def press(pane, key, **guards):
        assert key == "escape" and guards["expected_screen"] == transport["text"]
        assert guards["identity_guard"]
        transport["literal_calls"].append(("escape", None))
        transport["text"] = after

    bridge.sessions.terminal_app.press_key = press


async def test_copy_return_is_not_misreported_as_prompt_submission(key_visible):
    bridge, transport, _, observed = key_visible
    args = await observed(COPY)
    with pytest.raises(BridgeError) as failure:
        await bridge.execute(
            {
                "id": "copy-is-not-submit",
                "principal": "chatgpt",
                "operation": "session.input",
                "args": args,
            },
            noop,
            noop,
        )
    assert failure.value.code == "visible_navigation_required"
    assert transport["literal_calls"] == []


async def noop(*args):
    pass


async def test_explicit_copy_exit_posts_one_escape_no_return_and_replay_posts_nothing(key_visible):
    bridge, transport, _, observed = key_visible
    args = await observed(COPY)
    args["key"] = "escape"
    await install_escape(bridge, transport, "› " + FOOTER)
    value = request("session.input", args, task_id="copy-exit-once")
    async with bridge:
        bridge.prepare("chatgpt", value)
        task = await bridge.tasks.wait("chatgpt", value.task_id, timeout=5)
        assert task["state"] == "completed", task
        assert task["result"]["navigation_observed"] and not task["result"]["return_sent"]
        assert bridge.submit("chatgpt", value, "")["state"] == "completed"
    assert transport["literal_calls"] == [("escape", None)]


async def test_scroll_enter_retains_draft_then_sends_one_return(key_visible):
    bridge, transport, _, observed = key_visible
    args = await observed(SCROLL)
    await install_escape(bridge, transport, DRAFT)
    result = await bridge.execute(
        {
            "id": "scroll-draft-once",
            "principal": "chatgpt",
            "operation": "session.input",
            "args": args,
        },
        noop,
        noop,
    )
    assert result["return_sent"] and not result["paste_event_sent"]
    assert transport["literal_calls"] == [("escape", None), ("return", None)]


async def test_navigation_losing_draft_never_pastes_or_returns(key_visible):
    bridge, transport, _, observed = key_visible
    args = await observed(SCROLL)
    await install_escape(bridge, transport, "› changed draft" + FOOTER)
    with pytest.raises(BridgeError) as failure:
        await bridge.execute(
            {
                "id": "lost-draft",
                "principal": "chatgpt",
                "operation": "session.input",
                "args": args,
            },
            noop,
            noop,
        )
    assert failure.value.code == "visible_navigation_unknown"
    assert transport["literal_calls"] == [("escape", None)]


@pytest.mark.parametrize("failure", ["cursor", "agent", "working", "dialog", "foreign_draft"])
async def test_unsafe_navigation_sends_no_key(key_visible, failure):
    bridge, transport, _, observed = key_visible
    screen = COPY
    if failure == "working":
        screen = "• Working (2s • esc to interrupt)\n" + screen
    if failure == "dialog":
        screen = "Approval required\n" + screen
    if failure == "foreign_draft":
        screen = COPY.replace("› ", "› foreign draft", 1)
    args = await observed(screen)
    args["key"] = "escape"
    if failure == "cursor":
        transport["text"] += "changed"
    if failure == "agent":
        args["expected_agent_pid"] += 1
    await install_escape(bridge, transport, "› " + FOOTER)
    with pytest.raises(BridgeError):
        await bridge.execute(
            {
                "id": "unsafe-nav",
                "principal": "chatgpt",
                "operation": "session.input",
                "args": args,
            },
            noop,
            noop,
        )
    assert transport["literal_calls"] == []


async def test_submit_true_exits_empty_copy_before_paste_and_returns_once(key_visible):
    bridge, transport, row, observed = key_visible
    await observed(COPY)
    await install_escape(bridge, transport, "› " + FOOTER)
    transport["footer"] = FOOTER
    args = {
        "pane_id": row["pane_id"],
        "expected_pid": 900,
        "text": "new harmless payload",
        "submit": True,
    }
    result = await bridge.execute(
        {
            "id": "copy-to-message",
            "principal": "chatgpt",
            "operation": "session.input",
            "args": args,
        },
        noop,
        noop,
    )
    assert result["submitted"] and result["return_sent"]
    assert transport["literal_calls"] == [
        ("escape", None),
        ("paste", "new harmless payload"),
        ("return", None),
    ]


async def test_changed_post_navigation_identity_never_claims_observed_success(key_visible):
    bridge, transport, _, observed = key_visible
    args = await observed(COPY)
    args["key"] = "escape"
    await install_escape(bridge, transport, "› " + FOOTER)
    original = bridge.visible_handoffs.binding_readiness

    async def state(*a, **kw):
        if transport["literal_calls"]:
            return {
                "state": "target_changed",
                "ready": False,
                "reason": "bound_agent_pid_not_present",
            }
        return await original(*a, **kw)

    bridge.visible_handoffs.binding_readiness = state
    with pytest.raises(BridgeError) as failure:
        await bridge.execute(
            {
                "id": "changed-nav-agent",
                "principal": "chatgpt",
                "operation": "session.input",
                "args": args,
            },
            noop,
            noop,
        )
    assert failure.value.code == "visible_navigation_unknown"
    assert transport["literal_calls"] == [("escape", None)]


MODEL_MENU = (
    "Select Model and Effort\n\n"
    "› 1. GPT-6.1-Sol (current)  Latest workhorse model for coding and everyday work.\n"
    "  2. GPT-6-Astra            Frontier intelligence for the most demanding work.\n\n"
    "  enter select · esc back\n"
)


def test_kiros_reads_visible_codex_model_choices_without_authorizing_selection():
    from kirabridge.kiros_terminal_frame import inspect_worker_input

    frame = {"observe_model_menu": "true", "before": MODEL_MENU}
    observed = inspect_worker_input("codex", frame)
    assert observed == {
        "confirmed": True,
        "menu": {"labels": ["GPT-6.1-Sol", "GPT-6-Astra"], "highlighted": 1, "current": 1},
    }
    shifted = MODEL_MENU.replace("› 1.", "  1.").replace("  2.", "› 2.")
    assert inspect_worker_input("codex", {**frame, "before": shifted})["menu"] == {
        **observed["menu"],
        "highlighted": 2,
    }
    for ambiguous in (
        MODEL_MENU.replace("GPT-6-Astra", "GPT-6.1-Sol"),
        MODEL_MENU + "Approval required",
        "• Working (esc to interrupt)\n\n" + MODEL_MENU,
        MODEL_MENU.replace("enter select · esc back", "enter select"),
    ):
        assert inspect_worker_input("codex", {**frame, "before": ambiguous}) == {"confirmed": False}
    for direction, label, expected in (
        ("down", "GPT-6-Astra", True),
        ("down", "GPT-6.1-Sol", False),
        ("up", "GPT-6.1-Sol", False),
    ):
        assert inspect_worker_input(
            "codex",
            {
                "confirm_model_label": label,
                "before": MODEL_MENU,
                "model_key": direction,
            },
        ) == {"confirmed": expected}
    assert inspect_worker_input("claude", frame) == {"confirmed": False}
    assert inspect_worker_input(
        "codex",
        {
            "confirm_model_label": "GPT-6.1-Sol",
            "before": MODEL_MENU,
        },
    ) == {"confirmed": True}
    assert inspect_worker_input(
        "codex",
        {
            "confirm_model_label": "GPT-6-Astra",
            "before": MODEL_MENU,
        },
    ) == {"confirmed": False}


def test_codex_model_viewport_exposes_only_visible_rows():
    from kirabridge.kiros_terminal_frame import inspect_worker_input

    first_viewport = MODEL_MENU.replace("enter select", "↓\nenter select")
    first = inspect_worker_input(
        "codex",
        {
            "before": first_viewport,
            "observe_model_menu": "true",
        },
    )
    assert first["confirmed"] and first["menu"]["current"] == 1
    scrolled = (
        "Select Model and Effort\n"
        "↑\n"
        "› 6. GPT-6-Astra  Model visible.\n"
        "  7. GPT-6-Sol    Model visible.\n"
        "↓\n"
        "enter select · esc back\n"
    )
    visible = inspect_worker_input(
        "codex",
        {
            "before": scrolled,
            "observe_model_menu": "true",
        },
    )
    assert visible["menu"] == {
        "first_row": 6,
        "highlighted": 6,
        "current": None,
        "labels": ["GPT-6-Astra", "GPT-6-Sol"],
    }
    for key, label, expected in (
        ("up", "GPT-5.5", False),
        ("down", "GPT-6-Sol", True),
        ("enter", "GPT-6-Astra", True),
    ):
        assert inspect_worker_input(
            "codex",
            {
                "before": scrolled,
                "confirm_model_label": label,
                "model_key": key,
            },
        ) == {"confirmed": expected}


def test_model_picker_accepts_only_description_aligned_continuations():
    from kirabridge.kiros_terminal_frame import inspect_worker_input

    row = "  2. GPT-6-Astra            Frontier intelligence"
    wrapped = MODEL_MENU.replace(
        "  2. GPT-6-Astra            Frontier intelligence for the most demanding work.",
        row + "\n" + " " * row.index("Frontier") + "for the most demanding work.",
    )
    frame = {"before": wrapped, "observe_model_menu": "true"}
    assert inspect_worker_input("codex", frame)["menu"]["labels"] == ["GPT-6.1-Sol", "GPT-6-Astra"]
    assert inspect_worker_input(
        "codex",
        {
            **frame,
            "before": wrapped.replace(
                " for the most demanding work.", "for the most demanding work."
            ),
        },
    ) == {"confirmed": False}


def test_live_codex_startup_queue_cannot_confirm_or_repeat_a_model_command():
    from kirabridge.kiros_terminal_frame import inspect_worker_input

    waiting = (
        "   >_ OpenAI Codex (v0.177.4)\n"
        "──────────────────────────────\n"
        "› /model\n"
        "──────────────────────────────\n"
        "  Waiting for startup  · esc cancel\n"
    )
    for mode in (
        {"return": "true"},
        {"prompt": "/model"},
        {"observe_model_menu": "true"},
        {"confirm_model_label": "GPT-6-Astra"},
    ):
        assert inspect_worker_input("codex", {"before": waiting, **mode}) == {"confirmed": False}


REASONING_MENU = (
    "Select Reasoning Level for GPT-6-Astra\n\n"
    "› 1. Medium  Synthetic default.\n"
    "  2. High    Synthetic alternative.\n\n"
    "enter select · esc back\n"
)


def test_native_codex_reasoning_dialog_never_confirms_model_or_return():
    from kirabridge.kiros_terminal_frame import inspect_worker_input

    assert inspect_worker_input(
        "codex",
        {
            "before": REASONING_MENU,
            "observe_model_menu": "true",
        },
    ) == {
        "confirmed": False,
        "reasoning_menu": {"model_label": "GPT-6-Astra", "session_effort": None},
    }
    for mode in (
        {"return": "true"},
        {"confirm_model_label": "GPT-6-Astra", "model_key": "enter"},
        {"confirm_model_label": "GPT-6-Astra", "model_key": "down"},
    ):
        assert inspect_worker_input("codex", {"before": REASONING_MENU, **mode}) == {
            "confirmed": False
        }
    assert inspect_worker_input(
        "codex",
        {
            "before": REASONING_MENU + "Approval required",
            "observe_model_menu": "true",
        },
    ) == {"confirmed": False}
    observed_0177 = (
        "Select Reasoning Level for GPT-6.2-Sol\n"
        "› 1. Low (default)    Fast responses with lighter reasoning\n"
        "  2. Medium           Balances speed and reasoning depth for everyday tasks\n"
        "  3. High             Greater reasoning depth for complex problems\n"
        "  4. Extra high       Extra high reasoning depth for complex problems\n"
        "  5. More reasoning…  Max and Ultra consume usage limits faster\n"
        "enter default · s session · esc back\n"
    )
    assert inspect_worker_input(
        "codex",
        {
            "before": observed_0177,
            "observe_model_menu": "true",
        },
    ) == {
        "confirmed": False,
        "reasoning_menu": {"model_label": "GPT-6.2-Sol", "session_effort": "low"},
    }
    assert inspect_worker_input(
        "codex",
        {
            "before": observed_0177,
            "return": "true",
        },
    ) == {"confirmed": False}
    for effort, key, expected in (
        ("low", "session", True),
        ("high", "session", False),
        ("low", "enter", False),
    ):
        assert inspect_worker_input(
            "codex",
            {
                "before": observed_0177,
                "confirm_model_label": "GPT-6.2-Sol",
                "model_key": key,
                "confirm_model_effort": effort,
            },
        ) == {"confirmed": expected}


def test_model_readback_uses_the_current_codex_footer_without_reopening_menu():
    from kirabridge.kiros_terminal_frame import inspect_worker_input

    before = (
        "› Previous prompt\n  GPT-6.3-Astra default · ~\n\n"
        "──────────────────────────────\n"
        "› Ask Codex to do anything\n"
        "──────────────────────────────\n"
        "  GPT-6.2-Sol low · ~/private-directory\n"
        "  ← for agents · ? for shortcuts\n"
    )
    frame = {"before": before, "observe_model_menu": "true"}
    assert inspect_worker_input("codex", frame) == {
        "confirmed": False,
        "current_model_footer": {"label": "GPT-6.2-Sol", "effort": "low"},
    }
    for replacement in ("» Ask Codex to do anything", "› unfinished draft"):
        assert inspect_worker_input(
            "codex",
            {
                **frame,
                "before": before.replace("› Ask Codex to do anything", replacement),
            },
        ) == {"confirmed": False}
    assert inspect_worker_input(
        "codex",
        {
            **frame,
            "before": before + "Waiting for startup  · esc cancel",
        },
    ) == {"confirmed": False}


async def test_model_menu_enter_is_never_a_prompt_submission(key_visible):
    bridge, transport, _, observed = key_visible
    args = await observed(MODEL_MENU)
    with pytest.raises(BridgeError) as failure:
        await bridge.execute(
            {
                "id": "model-no-select",
                "principal": "chatgpt",
                "operation": "session.input",
                "args": args,
            },
            noop,
            noop,
        )
    assert failure.value.code == "visible_navigation_required"
    assert transport["literal_calls"] == []


async def test_model_menu_escape_then_normal_text_uses_same_guarded_path(key_visible):
    bridge, transport, row, observed = key_visible
    args = await observed(MODEL_MENU)
    args["key"] = "escape"
    await install_escape(bridge, transport, "› " + FOOTER)
    result = await bridge.execute(
        {"id": "model-exit", "principal": "chatgpt", "operation": "session.input", "args": args},
        noop,
        noop,
    )
    assert result["navigation_observed"] and not result["return_sent"]
    transport["footer"] = FOOTER
    result = await bridge.execute(
        {
            "id": "after-model",
            "principal": "chatgpt",
            "operation": "session.input",
            "args": {
                "pane_id": row["pane_id"],
                "expected_pid": 900,
                "text": "normal text after menu",
                "submit": True,
            },
        },
        noop,
        noop,
    )
    assert result["return_sent"] and result["insertion_verified"]
    assert not result["acceptance_observed"] and not result["response_observed"]
    assert transport["literal_calls"] == [
        ("escape", None),
        ("paste", "normal text after menu"),
        ("return", None),
    ]


@pytest.mark.parametrize("text", ["/permissions", "/model GPT-6-Astra", "/status --unexpected"])
async def test_unsupported_slash_never_sends_return(key_visible, text):
    bridge, transport, _, observed = key_visible
    args = await observed("› " + text + FOOTER)
    with pytest.raises(BridgeError):
        await bridge.execute(
            {
                "id": "no-other-slash",
                "principal": "chatgpt",
                "operation": "session.input",
                "args": args,
            },
            noop,
            noop,
        )
    assert transport["literal_calls"] == []


@pytest.mark.parametrize(
    "initial,text", [(COPY, "new harmless payload go-go-go"), ("› " + FOOTER, "/status go-go-go")]
)
async def test_released_buffer_dispatches_original_intent_once_before_navigation_or_slash(
    key_visible, initial, text
):
    bridge, transport, row, observed = key_visible
    await observed(initial)
    bridge.config.session_input_policy.enabled = True
    bridge.config.session_input_policy.principals = ["chatgpt"]
    await install_escape(bridge, transport, "› " + FOOTER)
    transport["footer"] = FOOTER
    calls = []
    original = bridge.tasks.input_policy.dispatch

    def dispatch(principal, args, task_id):
        calls.append(args.model_dump())
        return original(principal, args, task_id)

    bridge.tasks.input_policy.dispatch = dispatch
    value = request(
        "session.input",
        {
            "pane_id": row["pane_id"],
            "expected_pid": 900,
            "text": text,
            "submit": True,
        },
        task_id="buffered-once",
    )
    async with bridge:
        bridge.prepare("chatgpt", value)
        task = await bridge.tasks.wait("chatgpt", value.task_id, timeout=5)
        assert task["state"] == "completed", task
        assert task["input_buffer"]["state"] == "sent"
        assert bridge.submit("chatgpt", value, "")["state"] == "completed"
    assert len(calls) == 1 and calls[0]["text"] == text and calls[0]["key"] is None
    expected = text.removesuffix(" go-go-go")
    assert transport["literal_calls"] == (
        ([("escape", None)] if initial == COPY else []) + [("paste", expected), ("return", None)]
    )


async def test_lost_escape_reply_is_unknown_and_replay_never_repeats_or_sends_text(key_visible):
    from kirabridge.bridge_core.models import UncertainExecution

    bridge, transport, _, observed = key_visible
    args = await observed(COPY)
    args["key"] = "escape"

    async def lost(pane, key, **guards):
        transport["literal_calls"].append(("escape", None))
        transport["text"] = "› " + FOOTER
        raise UncertainExecution("native_reply_lost", "simulated lost result after native key")

    bridge.sessions.terminal_app.press_key = lost
    value = request("session.input", args, task_id="lost-escape-once")
    async with bridge:
        bridge.prepare("chatgpt", value)
        task = await bridge.tasks.wait("chatgpt", value.task_id, timeout=5)
        assert task["state"] == "unknown", task
        assert bridge.submit("chatgpt", value, "")["state"] == "unknown"
    assert transport["literal_calls"] == [("escape", None)]


EDIT_HINT = "  esc again to edit previous message\n"
LATEST = "  enter/esc latest · ? shortcuts                     ⚠ 2 warnings · f2 to view\n"
CLIPPED = "last transcript line\n              ↓ Back to bottom · esc \n\n› " + FOOTER + LATEST


@pytest.mark.parametrize("scrolled", [False, True])
async def test_empty_codex_after_escape_is_submitted_once(key_visible, scrolled):
    bridge, transport, row, observed = key_visible
    empty = "› " + FOOTER + EDIT_HINT
    args = await observed(CLIPPED if scrolled else empty)
    args.pop("key")
    args.update(text="check input", submit=True, require_idle=True, expected_agent_pid=901)
    await install_escape(bridge, transport, empty)
    transport["footer"] = FOOTER
    result = await bridge.execute(
        {
            "id": "escape-then-prompt",
            "principal": "chatgpt",
            "operation": "session.input",
            "args": args,
        },
        noop,
        noop,
    )
    assert result["return_sent"] and result["insertion_verified"]
    assert transport["literal_calls"] == ([("escape", None)] if scrolled else []) + [
        ("paste", "check input"),
        ("return", None),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "› \n" + EDIT_HINT,
        "› " + FOOTER + EDIT_HINT + "Approval required\n",
        CLIPPED.replace("› ", "› draft"),
        CLIPPED.replace("2 warnings", "0 warnings"),
        "Approval required\n" + CLIPPED,
    ],
)
async def test_unknown_escape_combinations_cannot_auto_navigate(key_visible, text):
    bridge, transport, _, observed = key_visible
    await observed(text)
    state = await bridge.visible_handoffs.binding_readiness(
        "chatgpt", "codex", bridge.config.visible_handoffs.bindings["codex"], {"text": text}
    )
    assert not state["ready"] and "return_to_input" not in state["allowed_actions"]
    assert not transport["literal_calls"]
