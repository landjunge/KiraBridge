"""Recognize the current editor separately from its activity and panel chrome."""

import json
import shutil
import subprocess

import pytest

from kirabridge.cli_adapters import adapter_for
from kirabridge.cli_adapters._legacy_readiness import composer_field, composer_working

RULE = "─" * 80


def qwen(field):
    return (
        f"{RULE}\n> {field}\n{RULE}\n"
        "  ➜ openrouter · qwen3.8-flash medium\n  Auto-Modus (Shift + Tab zum Wechseln)"
    )


def widget(target, field):
    if target in {"claude", "local"}:
        return f"{RULE}\n❯ {field}\n{RULE}"
    if target == "codex":
        return (
            f"» {field or 'Ask Codex to do anything'}\n\n  GPT-6 high · ~\n  tab to queue message"
        )
    if target == "qwen":
        return qwen(field or "  Type your request, or /usage")
    if target == "opencode":
        return f" ┃\n ┃  {field}\n ┃\n ┃  Build  OpenRouter\n ╹" + "▀" * 76
    if target == "grok":
        return f"╭──────╮\n│ ❯ {field or 'Build anything'}   │\n╰───── Grok Build ─╯"
    raise AssertionError(target)


@pytest.mark.parametrize("target", ["claude", "local", "codex", "qwen", "opencode", "grok"])
@pytest.mark.parametrize("field", ["", "Entwurf", "Warning: my draft"])
def test_activity_and_diagnostics_are_not_input(target, field):
    frame = widget(target, field)
    for chrome in ("⚠ 2 warnings", "Error: connection lost", "Status: retrying"):
        screen = "⠋ Working (1s)\n" + chrome + "\n" + frame + "\n" + chrome
        assert composer_field(target, screen) == field
    for dialog in ("Approval required", "Continue? (y/N)", "⚠ permission required"):
        assert composer_field(target, frame + "\n" + dialog) is None
        assert composer_field(target, dialog + "\n" + frame) is None
    assert composer_field(target, "\x1b[2J" + frame) is None


def test_repl_requires_a_current_prompt_and_no_shell_or_menu_substitute():
    assert composer_field("kiros", "Warning: old\nkiros> draft") == "draft"
    assert composer_field("kiros", "kiros> previous\n⋯ KirOS arbeitet (Strg+C bricht ab)") is None
    assert composer_field("opencode", widget("opencode", "Run a command...")) is None
    assert composer_field("codex", "› 1. Yes\n  2. No") is None
    assert composer_field("unknown", "› ") is None


def test_qwen_busy_echo_survives_status_changes_without_accepting_dialogs():
    adapter = adapter_for("qwen")
    before = "⠋ Working (1s)\n" + widget("qwen", "") + "\n⚠ Warning"
    after = "⠋ Working (3s)\n" + widget("qwen", "probe") + "\nStatus: active"
    before = before.replace("  ➜", "  Error: network\n  ➜")
    after = after.replace("  Auto-Modus", "Status: retrying\n  Auto-Modus")
    assert composer_field("qwen", before) == ""
    assert composer_field("qwen", after) == "probe"
    assert composer_field("qwen", after.replace("probe", "a\n  Error: b")) == "a\nError: b"
    modal = after.replace("Status: retrying", "Error: Approval required")
    assert composer_field("qwen", modal) is None
    assert adapter.insertion_observed(after, "probe", before)
    assert not adapter.insertion_observed(after + "\nProceed? (y/N)", "probe", before)
    node = shutil.which("node")
    if node:
        frames = json.dumps([after, modal, after + "\nProceed? (y/N)"])
        source = adapter.paste_source("probe")
        old = json.dumps(before)
        source += f"console.log(JSON.stringify({frames}.map(a=>observedPaste({old},a,80))))"
        result = subprocess.run([node, "-e", source], capture_output=True, text=True, check=True)
        assert json.loads(result.stdout) == [True, False, False]


def test_claude_standing_hint_does_not_signal_work_but_spinner_does():
    hint = "\n  ⏵⏵ auto mode on · esc to interrupt"
    idle = widget("claude", "") + hint
    assert composer_field("claude", idle) == ""
    assert not composer_working("claude", idle, None)
    busy = "✳ Thinking… (9s · ↓ 2 tokens)\n" + widget("claude", "draft") + hint
    assert composer_field("claude", busy) == "draft"
    assert composer_working("claude", busy, None)


def test_codex_busy_draft_with_queue_status_spinner_or_protocol():
    assert composer_working("codex", "» draft", None)
    assert composer_working("codex", "◦ Working (4s • esc to interrupt)\n\n› draft", None)
    assert composer_working("codex", "› draft", None, {"state": "working"})
    assert not composer_working("codex", "› draft", None, {"state": "idle"})
    for footer in ("  ⚠ this could be typed", "  Error: text", "↓ Back to bottom · esc"):
        assert composer_field("codex", "› \n" + footer) is None
