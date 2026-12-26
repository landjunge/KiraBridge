"""Captured Qwen Code 0.28.6 terminal shape and exact literal-input proof."""

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.cli_adapters import adapter_for
from kirabridge.literal_session_input import insertion_observed
from kirabridge.visible_readiness import assess, input_view

BINDING = SimpleNamespace(ready_pattern="Type your request", busy_pattern="esc to cancel")
DIVIDER = "─" * 118
PLACEHOLDER = "  Type your request, or /usage"


def frame(field=PLACEHOLDER, *, previous="", prompt="> "):
    visible = field.replace("\n", "\n  ")
    return (
        f"{previous}{DIVIDER}\n{prompt}{visible}\n{DIVIDER}\n"
        "  ➜ qwen · qwen3.8-flash medium\n  Auto-Modus (Shift + Tab zum Wechseln)\n\n\n"
    )


def test_real_qwen_empty_widget_is_registered_and_ready():
    visible = frame(previous="  ●︎ Qwen Code-Update verfügbar! 0.28.6 → 0.29.0\n\n")
    result = assess("qwen", visible, BINDING)
    assert result["ready"] and result["input_empty"]
    assert result["allowed_actions"] == ["insert", "submit"]
    assert adapter_for("qwen").capabilities.text
    assert input_view("qwen", visible).startswith(DIVIDER)


@pytest.mark.parametrize(
    "raw",
    [
        frame("a visible draft"),
        frame("Type your request, or /usage"),  # Typed text without placeholder indentation.
        frame(prompt="! "),
        frame(prompt="* "),
        frame() + "Restart now? (y/N)\n",
        "\x1b[H" + frame(),
        frame().replace("Auto-Modus", "Shell-Modus"),
        frame().replace(f"\n{DIVIDER}\n  ➜", "\n  ➜"),
    ],
)
def test_qwen_drafts_dialogs_and_unrecognized_frames_are_not_ready(raw):
    result = assess("qwen", raw, BINDING)
    assert not result["ready"] and not result["input_empty"]


@pytest.mark.parametrize("activity", ["⠋ Working (1s)", " (Esc zum Abbrechen)"])
def test_qwen_busy_is_distinct_from_empty_widget(activity):
    result = assess("qwen", frame(previous=activity + "\n"), BINDING)
    assert result["input_empty"] and not result["ready"]
    assert result["state"] == "working"


def test_only_exact_current_input_counts_as_qwen_paste_evidence():
    original = frame(previous="a literal probe in history\n\n")
    payload = "a literal probe\n  zweite Zeile"
    after = frame(payload)
    assert insertion_observed("qwen", after, payload, original)
    assert not insertion_observed("qwen", original, "a literal probe", original)
    assert not insertion_observed("qwen", after, payload.replace("  zwei", " zwei"), original)
    assert not insertion_observed("qwen", after.replace("medium", "high"), payload, original)
    assert not insertion_observed("qwen", after, payload, frame("other draft"))
    assert not insertion_observed("qwen", frame(PLACEHOLDER), PLACEHOLDER, original)
    assert not insertion_observed("qwen", frame(payload, previous="⠋ Working\n"), payload, original)
    literal_cursor_suffix = "probe \u200b"
    assert insertion_observed("qwen", frame(literal_cursor_suffix), literal_cursor_suffix, original)


def test_qwen_wrapped_handoff_matches_the_complete_live_frame():
    # The Intel 0.28.6 capture had a 118-column frame, seven rows of one
    # paragraph, an unindented blank row, and a ticket row with a software cursor.
    widths = (79, 93, 98, 88, 98, 99, 92)
    wrapped = [letter * width for letter, width in zip("abcdeßü", widths, strict=True)]
    ticket = "[" + "x" * 91 + "]"
    text = " ".join(wrapped) + "\n\n" + ticket
    visible = frame("\n".join([*wrapped, "", ticket + " \u200b"])).replace("\n  \n", "\n\n")
    original = frame()

    assert assess("qwen", visible, BINDING)["state"] == "input_not_empty"
    assert insertion_observed("qwen", visible, text, original, columns=118)
    assert not insertion_observed("qwen", visible, text, original)
    assert not insertion_observed("qwen", visible, text, original, columns=117)
    invalid_frames = (
        visible.replace(wrapped[1], "z" + wrapped[1][1:]),
        visible.replace("\n  " + wrapped[1], ""),
        visible.replace("\n\n  [", "\n  ["),
        visible.replace("medium", "high"),
        visible + "\nProceed? (y/N)",
        frame(f"[Pasted Content {len(text)} chars]"),
    )
    for invalid in invalid_frames:
        assert not insertion_observed("qwen", invalid, text, original, columns=118)
    assert not insertion_observed(
        "qwen",
        visible.replace("aaaa", "界aaa", 1),
        text.replace("aaaa", "界aaa", 1),
        original,
        columns=118,
    )

    node = shutil.which("node")
    if node:
        frames = [visible, *invalid_frames, original]
        source = adapter_for("qwen").paste_source(text)
        source += (
            f"console.log(JSON.stringify({json.dumps(frames)}.map("
            f"after=>observedPaste({json.dumps(original)},after,118))));"
        )
        result = subprocess.run([node, "-e", source], check=True, capture_output=True, text=True)
        assert json.loads(result.stdout) == [True] + [False] * (len(frames) - 1)


@pytest.mark.parametrize("payload", ["x" * 1001, "x\n" * 10, "[Pasted Content 1001 chars]"])
async def test_hidden_qwen_payload_is_rejected_before_input(payload):
    adapter = adapter_for("qwen")
    with pytest.raises(BridgeError, match="cannot verify the exact payload"):
        await adapter.preflight_input(None, BINDING, payload, {"text": frame()})
    folded = frame("[Pasted Content 1001 chars]")
    assert not insertion_observed("qwen", folded, payload, frame())
    assert not adapter.return_readiness(folded, BINDING)["ready"]


def inline_frame(text=PLACEHOLDER):
    return (
        " " * 40
        + "─" * 97
        + "\n"
        + " " * 38
        + "> "
        + text
        + "\n"
        + " " * 72
        + "─" * 56
        + " Auto-Modus (Shift + Tab zum Wechseln) ──"
        + "\n"
        + " " * 70
        + "➜ project · git:(main) · Qwen3.8-Flash medium\n"
    )


def test_inline_mode_ready_native_and_exact_echo():
    from kirabridge.cli_adapters.rendering import native_composer_guard, native_paste_source

    before = inline_frame()
    after = inline_frame("hello")
    assert assess("qwen", before, BINDING)["ready"]
    assert insertion_observed("qwen", after, "hello", before)
    assert not assess("qwen", after, BINDING)["ready"]
    for bad in [before.replace("Auto-Modus", "Shell Mode"), before + "Approve? (y/n)", before[41:]]:
        assert not assess("qwen", bad, BINDING)["ready"]
    source = native_composer_guard("qwen", before, json.dumps(before))
    source += native_paste_source("qwen", before, "hello")
    source += f"const old={json.dumps(before)},next={json.dumps(after)};"
    source += (
        "if(!observedPaste(old,next,101)||observedPaste(old,next+'dialog',101))process.exit(1);"
    )
    subprocess.run(["node", "-e", source], check=True)
