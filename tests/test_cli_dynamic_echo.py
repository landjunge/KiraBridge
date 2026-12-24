"""Run generated JXA guards against synthetic CLI widgets, without a desktop."""

import json
import shutil
import subprocess

import pytest

from kirabridge.cli_adapters.rendering import (
    insertion_matches,
    native_composer_guard,
    native_paste_source,
)


@pytest.mark.parametrize(
    "target,frame",
    [
        ("claude", "───\n❯ {}\n───"),
        ("codex", "» {}\n\n  GPT-6 high · ~/test\n  tab to queue message"),
        ("qwen", "────────────\n> {}\n────────────\n➜ ~/test · model\nAuto-mode (Tab to cycle)"),
        ("opencode", "┃\n┃ {}\n┃\n┃ Build OpenRouter\n╹▀▀▀▀▀▀▀▀▀▀"),
        ("grok", "╭────────────╮\n│ ❯ {} │\n╰────────────╯"),
        ("kiros", "kiros> {}"),
    ],
)
def test_preserve_draft_across_dynamic_chrome(target, frame):
    suffix = "" if target == "kiros" else "\n⚠ warning"
    old = "Warning: noisy\n" + frame.format("draft") + suffix
    moving = (
        "\x1b]0;title\x07Working…\x1b]0;title\x1b\\\n"
        + frame.format("draft")
        + suffix.replace("⚠ warning", "Error: provider")
    )
    new = moving.replace("draft", "draNEWft")
    assert insertion_matches(target, old, new, "NEW")
    assert not insertion_matches(target, old, moving.replace("draft", "NEW"), "NEW")
    assert not insertion_matches(target, old, "NEW\n" + moving, "NEW")
    assert insertion_matches(target, old, old.replace("draft", "drdraft"), "dr")
    assert insertion_matches(target, old, old.replace("draft", "draftedraft"), "drafte")
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    empty = old.replace("draft", "")
    empty_echo = native_paste_source(target, empty, "NEW")
    guard = native_composer_guard(target, old, "frame")
    echo = native_paste_source(target, old, "NEW")
    program = (
        "const [old, moving, edited]="
        + json.dumps([old, moving, new])
        + ";"
        + "function emptyCheck() {"
        + empty_echo
        + "return observedPaste(old.replace('draft',''), moving.replace('draft','NEW'),100);}"
        + echo
        + "function accepts(frame){try{"
        + guard
        + "return true;}catch(e){return false;}}"
        + "console.log(JSON.stringify([emptyCheck(), accepts(moving), accepts(edited),"
        "accepts(moving+'\\nApproval required'),observedPaste(old,edited,100),"
        "observedPaste(old,moving.replace('draft','NEW'),100)]));"
    )
    result = subprocess.run([node, "-"], input=program, text=True, capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr
    # Claude alone: a one-line field that becomes exactly the pasted text was a predicted
    # prompt, not a draft. Everywhere else a vanished draft stays a failed insertion.
    assert json.loads(result.stdout) == [True, True, False, False, True, target == "claude"]


@pytest.mark.parametrize("model", ["GPT-6", "gpt-6"])
def test_dynamic_codex_guard_keeps_queue_hint_and_rejects_ambiguous_continuation(model):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    old = f"» draft\n\n  {model} high · ~/test ⚠ 2 warnings · f2 to view\n  tab to queue message"
    old += "\nNew activity · enter/esc latest   ⚠ 2 warnings · f2 to view"
    guard = native_composer_guard("codex", old, "frame")
    script = (
        "const old="
        + json.dumps(old)
        + ";function accepts(frame){try{"
        + guard
        + "return true;}catch(e){return false;}}"
        + "console.log(JSON.stringify([accepts(old.replace(/2 warnings/g,'3 warnings')),"
        "accepts(old.replace('tab to queue message','enter to steer')),"
        "accepts(old.replace('draft','draft\\n  Error: extra text')),"
        "accepts('Permission required\\n'+old)]));"
    )
    result = subprocess.run([node, "-"], input=script, text=True, capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [True, False, False, False]


def test_claude_guard_ignores_background_agents_but_not_mode_draft_or_dialog():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    rule = "─" * 20

    def frame(text, tasks=5, seconds=6, mode="auto mode on"):
        return (
            f"⏺ Fertig.\n{rule}\n❯ {text}\n{rule}\n"
            f"  ⏵⏵ {mode} (shift+tab to cycle) · {tasks} background tasks · ← 2 agents\n"
            f"  ⏺ main\n  ◯ general-purpose  Retesting   1h 6m {seconds}s · ↓ 163.7k tokens"
        )

    old = frame("Führe die Tests aus")
    ticked = frame("Führe die Tests aus", tasks=4, seconds=7)
    program = (
        "function accepts(frame){try{"
        + native_composer_guard("claude", old, "frame")
        + "return true;}catch(e){return false;}}"
        + native_paste_source("claude", old, "Bitte weiter")
        + "console.log(JSON.stringify(["
        + ",".join(
            f"accepts({json.dumps(value)})"
            for value in (
                ticked,
                frame("Führe die Tests aus", mode="bypass permissions on"),
                frame("Führe die Tests nicht aus"),
                ticked + "\nApproval required",
            )
        )
        + f",observedPaste({json.dumps(old)},{json.dumps(frame('Bitte weiter', 4, 8))},100)"
        + f",observedPaste({json.dumps(old)},{json.dumps(frame('X Bitte weiter'))},100)"
        + "]));"
    )
    result = subprocess.run([node, "-"], input=program, text=True, capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [True, False, False, False, True, False]
