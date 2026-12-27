"""OpenCode 1.4.4 composer semantics; captured text only, no native UI."""

from types import SimpleNamespace

import pytest

from kirabridge.cli_adapters import adapter_for
from kirabridge.cli_adapters.opencode import OpenCodeAdapter, composer

BINDING = SimpleNamespace(busy_pattern=r"\[stop\]|esc to interrupt|Thinking…|Working…")
PROMPT = 'Ask anything... "What is the tech stack of this project?"'


def frame(content):
    """The left-bordered composer captured from OpenCode 1.4.4 on 12.11.2026."""
    return (
        "previous conversation\n"
        "                       ┃\n"
        "                       ┃  " + content + "\n"
        "                       ┃\n"
        "                       ┃  Build  Big Pickle OpenCode\n"
        "                       ╹" + "▀" * 76 + "\n"
        "                                          tab agents  ctrl+p commands\n"
    )


EMPTY = frame(PROMPT)
TYPED = frame("hello probe")


def observe(raw, binding=BINDING):
    return adapter_for("opencode").observe(raw, binding)


def test_registry_contains_opencode_program_semantics():
    adapter = adapter_for("opencode")
    assert isinstance(adapter, OpenCodeAdapter)
    assert adapter.capabilities.text


def test_captured_empty_placeholder_is_ready_and_typed_text_blocks():
    empty = observe(EMPTY)
    assert empty["state"] == "ready" and empty["input_empty"] and empty["ready"]
    typed = observe(TYPED)
    assert typed["state"] == "input_not_empty" and not typed["input_empty"]
    assert typed["reason"] == "existing_input_must_not_be_overwritten"


@pytest.mark.parametrize(
    "placeholder",
    [
        "Ask anything...",
        'Ask anything… "Fix a TODO in the codebase"',
        'Ask anything... "Fix broken tests"',
        'Ask anything... "Explain how authentication works"',
        'Ask anything... "How do environment variables work here?"',
    ],
)
def test_documented_empty_placeholders_are_recognized(placeholder):
    result = observe(frame(placeholder))
    assert result["state"] == "ready" and result["input_empty"]


@pytest.mark.parametrize(
    "typed",
    [
        'Ask anything... "a user typed this exact sentence"',
        "Ask anything... trailing",
        'Ask anything… "keep this draft"',
        "hello probe",
    ],
)
def test_unknown_or_real_text_is_never_accepted_as_empty(typed):
    result = observe(frame(typed))
    assert result["state"] == "input_not_empty"
    assert not result["input_empty"]


@pytest.mark.parametrize("dots", ["...", "…"])
def test_shell_mode_is_unknown_not_an_empty_prompt_composer(dots):
    result = observe(frame(f'Run a command{dots} "ls -la"'))
    assert result["state"] == "unknown" and not result["input_empty"]
    assert result["reason"] == "opencode_shell_mode"


def test_incomplete_or_ambiguous_frame_stays_unknown():
    for raw in (
        "no composer here",
        '┃  Ask anything... "Fix broken tests"\n',
        '┃\n┃  Ask anything... "Fix broken tests"\n┃\n',
    ):
        result = observe(raw)
        assert result["state"] == "unknown" and not result["input_empty"]
        assert result["reason"] == "prompt_not_found"


def test_input_view_is_only_the_last_composer():
    view = adapter_for("opencode").input_view(EMPTY)
    assert view.lstrip().startswith("┃")
    assert PROMPT in view and "previous conversation" not in view
    assert composer(EMPTY) is not None


def test_exact_insertion_is_observed_and_a_changed_draft_is_not():
    adapter = adapter_for("opencode")
    assert adapter.insertion_observed(TYPED, "hello probe", EMPTY)
    assert not adapter.insertion_observed(TYPED, "hello probe!", EMPTY)
    assert not adapter.insertion_observed(frame("hello probe"), "hello probe", TYPED)


def test_return_is_ready_only_for_a_current_nonempty_composer():
    adapter = adapter_for("opencode")
    ready = adapter.return_readiness(TYPED, BINDING)
    assert ready["ready"] and ready["reason"] == "current_nonempty_composer"
    assert not adapter.return_readiness(EMPTY, BINDING)["ready"]
    assert adapter.return_readiness("no composer", BINDING)["reason"] == "prompt_not_found"


def test_busy_status_row_blocks_an_empty_composer():
    raw = frame(PROMPT).replace(
        "previous conversation\n",
        "previous conversation\n⠋ Working… esc to interrupt\n",
    )
    result = observe(raw)
    assert result["state"] == "working" and not result["ready"]


def test_opencode_model_picker_ignores_composer_outside_modal():
    from kirabridge.cli_adapters.opencode import model_picker

    before = "\n".join(
        [
            "           Select model                                     esc",
            "           Search",
            "┃        ● Big Pickle                                      Free",
            "┃  Ask     MiniMax M2.5 Free                               Free",
            "┃          Nemotron 3 Super Free                           Free",
            "┃  Buil",
            "╹▀▀▀▀▀▀    Popular providers                                       ▀▀▀▀",
            "             View all providers ctrl+a",
        ]
    )
    assert model_picker(before) == {
        "labels": ["Big Pickle", "MiniMax M2.5 Free", "Nemotron 3 Super Free"],
        "current": "Big Pickle",
    }
    assert model_picker(before.replace("Free\n┃  Buil", "$1\n┃  Buil")) is None


def test_opencode_model_picker_reports_visible_labels_without_authorizing_input():
    from kirabridge.kiros_terminal_frame import inspect_worker_input

    before = (
        "             Select model                    esc\n"
        "             Search\n"
        "           ● Big Pickle                           Free\n"
        "             MiniMax M2.5 Free                    Free\n"
        "             Nemotron 3 Super Free                Free\n"
        "             Popular providers\n"
        "           ✓ OpenCode Zen (Recommended)\n"
        "             OpenCode Go Low cost subscription for everyone\n"
        "             View all providers ctrl+a\n"
    )
    frame = {"before": before, "observe_model_menu": "true"}
    assert inspect_worker_input("opencode", frame) == {
        "confirmed": True,
        "menu": {
            "current": "Big Pickle",
            "labels": ["Big Pickle", "MiniMax M2.5 Free", "Nemotron 3 Super Free"],
        },
    }
    highlighted = inspect_worker_input(
        "opencode",
        {
            **frame,
            "opencode_model_highlight": "MiniMax M2.5 Free",
        },
    )
    assert highlighted["menu"]["current"] == "Big Pickle"
    assert highlighted["menu"]["highlighted"] == "MiniMax M2.5 Free"
    unknown = inspect_worker_input(
        "opencode",
        {
            **frame,
            "opencode_model_highlight": "OpenCode Go",
        },
    )
    assert "highlighted" not in unknown["menu"]
    for key, label, expected in (
        ("enter", "MiniMax M2.5 Free", True),
        ("enter", "Big Pickle", False),
        ("up", "Big Pickle", True),
        ("down", "Nemotron 3 Super Free", True),
        ("session", "MiniMax M2.5 Free", False),
    ):
        assert inspect_worker_input(
            "opencode",
            {
                "before": before,
                "confirm_model_label": label,
                "model_key": key,
                "opencode_model_highlight": "MiniMax M2.5 Free",
            },
        ) == {"confirmed": expected}
    assert inspect_worker_input("opencode", {"before": before, "return": "true"}) == {
        "confirmed": False,
    }
    assert inspect_worker_input(
        "opencode",
        {
            "before": before,
            "confirm_model_label": "Big Pickle",
            "model_key": "enter",
        },
    ) == {"confirmed": False}
    for unexpected in (
        before.replace("Search\n", "Search MiniMax\n"),
        before.replace("  Free\n", "  Paid\n"),
        before.replace("MiniMax M2.5 Free", "Big Pickle"),
    ):
        assert inspect_worker_input("opencode", {**frame, "before": unexpected}) == {
            "confirmed": False,
        }


async def test_kiros_opencode_status_returns_only_priced_choices(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from uuid import uuid4

    from kirabridge import kiros_terminal

    generation = "boot:55:100"
    row = {
        "id": "opencode#1",
        "generation": generation,
        "cli": "opencode",
        "team_id": str(uuid4()),
        "member_id": str(uuid4()),
    }
    monkeypatch.setattr(kiros_terminal, "_select", lambda *args: (object(), row))
    options = AsyncMock(
        return_value={
            "native_model_labels": {"Big Pickle": "opencode/big-pickle"},
            "pricing": {"opencode/big-pickle": {"free": True, "input": "0", "output": "0"}},
        }
    )
    monkeypatch.setattr("kirabridge.kiros_workspace.member_models", options)
    frame = (
        "             Select model                    esc\n"
        "             Search\n"
        "           ● Big Pickle                           Free\n"
        "             MiniMax M2.5 Free                    Free\n"
        "             Nemotron 3 Super Free                Free\n"
        "             Popular providers\n"
        "           ✓ OpenCode Zen (Recommended)\n"
        "             View all providers ctrl+a\n"
    )
    bridge = SimpleNamespace(
        config=object(),
        security=SimpleNamespace(
            principal=lambda *_: SimpleNamespace(agents=["opencode"]),
            authorize=lambda *_: {"approval_required": False},
        ),
        terminal_queries=SimpleNamespace(
            execute=AsyncMock(
                return_value={
                    "text": frame,
                    "generation": generation,
                    "opencode_model_highlight": "MiniMax M2.5 Free",
                    "next_cursor": "a" * 64,
                    "model_picker_keys_available": True,
                }
            )
        ),
    )
    result = await kiros_terminal.model_status(
        bridge,
        "local",
        "kiros:opencode#1",
        55,
        cli="opencode",
        expected_generation=generation,
        expected_model="opencode/big-pickle",
    )
    assert result == {
        "status": "observed",
        "session": "opencode#1",
        "generation": generation,
        "current_model": "opencode/big-pickle",
        "highlighted_model": None,
        "current_model_matches": True,
        "highlighted_row": 2,
        "selection_cursor": "a" * 64,
        "choices": [
            {
                "row": 1,
                "model": "opencode/big-pickle",
                "pricing": {"free": True, "input": "0", "output": "0"},
            }
        ],
    }
    assert options.await_args.kwargs["live_picker"] is True
    idle_screen = (
        "             ┃\n"
        '             ┃  Ask anything... "Fix broken tests"\n'
        "             ┃\n"
        "             ┃  Build  Big Pickle OpenCode Zen\n"
        "             ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀\n"
    )
    bridge.terminal_queries.execute.return_value["text"] = idle_screen
    confirmed = await kiros_terminal.model_status(
        bridge,
        "local",
        "kiros:opencode#1",
        55,
        cli="opencode",
        expected_generation=generation,
        expected_model="opencode/big-pickle",
    )
    assert confirmed == {
        "status": "observed",
        "session": "opencode#1",
        "generation": generation,
        "current_model": "opencode/big-pickle",
        "current_model_matches": True,
    }

    from kirabridge.bridge_core.models import BridgeError
    from kirabridge.session_manager import SessionInput

    args = SessionInput(
        pane_id="kiros:opencode#1",
        expected_pid=55,
        expected_agent_pid=55,
        intent="opencode_model",
        expected_model="opencode/big-pickle",
        key="up",
        submit=False,
        expected_cursor="a" * 64,
    )
    release = AsyncMock(return_value=args)
    transport = Mock(
        side_effect=[
            {"model_picker_keys_available": True},
            {"paste_event_sent": False, "return_sent": False, "navigation_key_sent": "up"},
        ]
    )
    monkeypatch.setattr(kiros_terminal, "_request", transport)
    receipt = await kiros_terminal.send(args, release, config=bridge.config)
    assert receipt["navigation_key_sent"] == "up" and not receipt["submitted"]
    release.assert_awaited_once_with("opencode")
    assert transport.call_args.args[3]["model_label"] == "Big Pickle"
    assert transport.call_args.args[3]["submit"] is False
    release.reset_mock()
    transport.reset_mock()
    paid = args.model_copy(update={"expected_model": "opencode/minimax-m2.5-free"})
    with pytest.raises(BridgeError, match="exact free model"):
        await kiros_terminal.send(paid, release, config=bridge.config)
    release.assert_not_awaited()
    transport.assert_not_called()
    transport.side_effect = [{"model_picker_keys_available": False}]
    with pytest.raises(BridgeError, match="isolated model controls"):
        await kiros_terminal.send(args, release, config=bridge.config)
    release.assert_not_awaited()
    assert transport.call_args.args[2] == "bridge.model_capabilities"
