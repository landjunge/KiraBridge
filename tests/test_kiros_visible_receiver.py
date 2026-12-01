"""KirOS as a visible receiver: its prompt row, its process and its visible-only route."""

import asyncio

import pytest

from kirabridge.agent_manager import AgentManager, KirosVisibleAdapter
from kirabridge.bridge_core.models import BridgeError
from kirabridge.cli_adapters import adapter_for
from kirabridge.platform_adapters import terminal_app

READY = "KirOS · m · 3 Tokens\nkiros> "
WORKING = "⋯ KirOS arbeitet (Strg+C bricht ab)"


def test_registry_names_the_kiros_program():
    assert adapter_for("kiros").name == "kiros"


@pytest.mark.parametrize(
    ("screen", "state", "empty"),
    [
        (READY, "ready", True),
        (READY + "\n\n", "ready", True),
        (READY + "Hallo", "input_not_empty", False),
        (READY + "Hallo\n" + WORKING + "\n", "working", True),
        (READY + "Hello\n⋯ KirOS is working (Ctrl+C cancels)", "working", True),
        ("Antwort ohne Prompt", "unknown", False),
        ("kiros> \x07", "unknown", False),
    ],
)
def test_prompt_row_states(screen, state, empty):
    observed = adapter_for("kiros").observe(screen, None)
    assert observed["state"] == state
    assert observed["ready"] is (state == "ready")
    assert observed["input_empty"] is empty
    assert observed["allowed_actions"] == (["insert", "submit"] if state == "ready" else [])


def test_old_prompt_rows_in_scrollback_are_not_current_input():
    screen = "kiros> alte Frage\nalte Antwort\n" + READY
    assert adapter_for("kiros").observe(screen, None)["state"] == "ready"
    assert adapter_for("kiros").input_view(screen) == "kiros>"


def test_insertion_needs_the_exact_text_after_the_empty_prompt():
    adapter = adapter_for("kiros")
    assert adapter.insertion_observed(READY + "mach was", "mach was", READY)
    assert not adapter.insertion_observed(READY + "mach", "mach was", READY)
    assert not adapter.insertion_observed(READY + "mach was", "mach was", READY + "alt")
    assert not adapter.insertion_observed(READY + "mach was\n" + WORKING, "mach was", READY)


def test_insertion_joins_soft_wrapped_rows():
    text = "x" * 73 + "y" * 10
    after = "KirOS · m · 3 Tokens\nkiros> " + "x" * 73 + "\n" + "y" * 10
    assert adapter_for("kiros").insertion_observed(after, text, READY)


def test_insertion_refuses_a_changed_row_above_the_prompt():
    after = "fremd\nkiros> mach was"
    assert not adapter_for("kiros").insertion_observed(after, "mach was", READY)


@pytest.mark.parametrize(
    "text", ["", "/quit", "a\nb", "a\tb", " links", "rechts ", "a\u2028b", "x" * 2001]
)
def test_only_one_plain_line_is_pasted(text):
    adapter = adapter_for("kiros")
    assert not adapter.allows_text(text, True)
    with pytest.raises(BridgeError) as refused:
        asyncio.run(adapter.preflight_input(None, None, text, READY))
    assert refused.value.code == "visible_input_single_line"


def test_plain_line_passes_preflight():
    adapter = adapter_for("kiros")
    assert adapter.allows_text("Bitte fasse README.md zusammen.", True)
    assert asyncio.run(adapter.preflight_input(None, None, "ok", READY)) is None


def test_paste_observation_ignores_soft_wrap_breaks():
    source = adapter_for("kiros").paste_source("ab cd")
    assert "replace(/\\n/g,'')" in source
    assert '"ab cd"' in source


@pytest.mark.parametrize(
    ("args", "kiros"),
    [
        (
            "/usr/local/Cellar/python@3.11/3.11.15_1/Frameworks/Python.framework/Versions/3.11"
            "/Resources/Python.app/Contents/MacOS/Python /Users/u/.local/share/kirabridge"
            "/install/releases/r/source/.venv/bin/kiros",
            True,
        ),
        ("/opt/venv/bin/python3.12 /opt/venv/bin/kiros --model x", True),
        ("/opt/venv/bin/python3 /opt/venv/bin/kirabridge serve", False),
        ("/opt/venv/bin/python3 /tmp/bin/kiros.py", False),
        ("/opt/venv/bin/python3 -c print('/bin/kiros')", False),
    ],
)
def test_kiros_is_recognized_from_the_interpreter_arguments(args, kiros):
    assert bool(terminal_app._KIROS_ARGS.fullmatch(args)) is kiros


def test_kiros_pids_reads_only_the_requested_processes(monkeypatch):
    class Child:
        returncode = 0

        async def communicate(self):
            return (
                b" 11 /x/bin/python3 /x/bin/kiros\n"
                b" 12 /x/bin/python3 /x/bin/kirabridge serve\n"
                b" 99 /x/bin/python3 /x/bin/kiros\n",
                b"",
            )

    seen = {}

    async def spawn(*argv, **options):
        seen["argv"] = argv
        return Child()

    async def reap(child, **options):
        return None

    monkeypatch.setattr(terminal_app.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(terminal_app, "reap_process", reap)
    assert asyncio.run(terminal_app._kiros_pids({11, 12})) == {11}
    assert seen["argv"][-1] == "11,12"
    assert asyncio.run(terminal_app._kiros_pids(set())) == frozenset()


def test_kiros_agent_has_no_background_run():
    with pytest.raises(BridgeError) as refused:
        asyncio.run(KirosVisibleAdapter().execute({}, None, None, [], None, None))
    assert refused.value.code == "visible_route_required"
    assert "kiros" not in AgentManager.VISIBLE_EXCEPTIONS
