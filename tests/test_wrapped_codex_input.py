"""Wrapped single logical lines keep exact words, geometry and Return ownership."""

# ruff: noqa: F811
import json
import shutil
import subprocess

import pytest
from conftest import request
from test_literal_session_input import literal_visible  # noqa: F401
from test_session_return import key_visible  # noqa: F401
from test_visible_handoff import callback, visible  # noqa: F401

from kirabridge.literal_session_input import (
    codex_wrapped_renderings,
    insertion_observed,
    single_line_renderings,
)
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

PAYLOAD = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
WRAPPED = "alpha beta gamma delta\n  epsilon zeta eta theta iota\n  kappa lambda mu"
FOOTER = "\n \n  GPT-6.1-Sol high · ~\n"
BEFORE = "› Ask Codex to do anything" + FOOTER + "  ← for agents · ? for shortcuts\n"
AFTER = "› " + WRAPPED + FOOTER


def test_whole_current_wrapped_widget_requires_bound_columns():
    assert not insertion_observed("codex", AFTER, PAYLOAD, BEFORE)
    assert insertion_observed("codex", AFTER, PAYLOAD, BEFORE, columns=31)
    assert not insertion_observed("codex", AFTER, PAYLOAD, BEFORE, columns=80)


def test_exact_blank_payload_row_uses_only_the_known_terminal_padding_cell():
    payload = "first\n\nlastword"
    after = "› first\n \n  lastword" + FOOTER
    assert insertion_observed("codex", after, payload, BEFORE)
    assert not insertion_observed("codex", after, "first\n \nlastword", BEFORE)
    assert not insertion_observed("codex", after.replace("\n \n", "\n \n \n", 1), payload, BEFORE)


@pytest.mark.parametrize(
    "altered",
    [
        AFTER.replace("lambda", "LAMbda"),
        AFTER.replace("beta gamma", "beta  gamma"),
        AFTER.replace("delta\n  epsilon", "del\n  ta epsilon"),
        AFTER.replace("lambda mu", "lambda"),
        AFTER.replace("lambda mu", "lambda mu EXTRA"),
        AFTER + "Approval required\n",
        AFTER.replace("GPT-6.1-Sol", "GPT-other"),
        "› " + PAYLOAD + "\n› unrelated" + FOOTER,
    ],
)
def test_changed_payload_chrome_or_history_never_passes(altered):
    assert not insertion_observed("codex", altered, PAYLOAD, BEFORE, columns=31)


@pytest.mark.parametrize(
    "payload",
    [
        "a\nb",
        "a\tb",
        "a  b",
        " a b",
        "a b ",
        "a 😀 b",
        "a e\u0301 b",
        "a\u200bb",
        "x" * 80,
        "a " * 501,
    ],
)
def test_ambiguous_or_unsupported_text_is_not_whitespace_normalized(payload):
    assert single_line_renderings(payload, 31) == []


@pytest.mark.parametrize("target,expected", [(None, False), ("codex", True)])
def test_native_echo_can_observe_codex_wrap_but_shell_stays_strict(target, expected):
    node = shutil.which("node")
    if not node:
        pytest.skip("JavaScript runtime unavailable")
    source = TerminalAppTransport.native_paste_observation(PAYLOAD, target=target)
    source += "process.stdout.write(JSON.stringify([observedPaste(" + json.dumps(BEFORE)
    source += "," + json.dumps(AFTER) + ",31),observedPaste(" + json.dumps(AFTER)
    source += "," + json.dumps(AFTER) + ",31)]));"
    result = subprocess.run([node, "-e", source], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [expected, False]


def test_native_echo_keeps_a_final_word_shared_with_the_old_placeholder():
    node = shutil.which("node")
    if not node:
        pytest.skip("JavaScript runtime unavailable")
    source = TerminalAppTransport.native_paste_observation(
        "Please explain anything", target="codex"
    )
    before = "› Ask Codex to do anything\n\nGPT-model"
    after = "› Please explain anything\n\nGPT-model"
    historical = "› Please explain anything\n\nold output\n› wrong\n\nGPT-model"
    source += "process.stdout.write(JSON.stringify([observedPaste(" + json.dumps(before)
    source += "," + json.dumps(after) + "),observedPaste(" + json.dumps(before)
    source += "," + json.dumps(historical) + ")]));"
    result = subprocess.run([node, "-e", source], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [True, False]


def test_native_echo_preserves_blank_payload_lines_and_ignores_model_footer():
    node = shutil.which("node")
    if not node:
        pytest.skip("JavaScript runtime unavailable")
    source = TerminalAppTransport.native_paste_observation("first\n\nlastword", target="codex")
    before = "› \n\nGPT-model"
    after = "› first\n  \n  lastword\n\nGPT-model"
    wrong = "› wrong\n\nGPT-model · lastword"
    source += "process.stdout.write(JSON.stringify([observedPaste(" + json.dumps(before)
    source += "," + json.dumps(after) + "),observedPaste(" + json.dumps(before)
    source += "," + json.dumps(wrong) + ")]));"
    result = subprocess.run([node, "-e", source], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [True, False]


# The logical/painted rows are from the retained native-e2e-04 failed paste.
# Only its local CWD footer is replaced by FOOTER. A live columns observation
# was not recorded there: 129 is a compatible geometry, not a historical claim.
MULTILINE = (
    "KB_MACOS_E2E_27B4F89CC0B1842E_SETUP\n"
    "Isolierter Oberflächentest: Starte genau einen nativen Unteragenten. Sein einziger Auftrag "
    "lautet: antworte nur mit KB_MACOS_E2E_27B4F89CC0B1842E_SETUP_CHILD. Keine Datei-, Shell-, "
    "Browser- oder externen Werkzeuge verwenden. Warte auf sein Ergebnis und schließe nur "
    "diesen eigenen Unteragenten, falls unterstützt. Antworte danach ausschließlich mit "
    "KB_MACOS_E2E_27B4F89CC0B1842E_SETUP."
)
MULTILINE_RENDERED = (
    "KB_MACOS_E2E_27B4F89CC0B1842E_SETUP\n"
    "  Isolierter Oberflächentest: Starte genau einen nativen Unteragenten. Sein einziger Auftrag "
    "lautet: antworte nur mit\n"
    "  KB_MACOS_E2E_27B4F89CC0B1842E_SETUP_CHILD. Keine Datei-, Shell-, Browser- oder externen "
    "Werkzeuge verwenden. Warte auf sein\n"
    "  Ergebnis und schließe nur diesen eigenen Unteragenten, falls unterstützt. Antworte danach "
    "ausschließlich mit\n"
    "  KB_MACOS_E2E_27B4F89CC0B1842E_SETUP."
)


def test_captured_mixed_logical_newline_and_softwrap_requires_current_geometry():
    after = "› " + MULTILINE_RENDERED + FOOTER
    assert not insertion_observed("codex", after, MULTILINE, BEFORE)
    assert not insertion_observed("codex", after, MULTILINE, BEFORE, columns=80)
    assert insertion_observed("codex", after, MULTILINE, BEFORE, columns=129)


@pytest.mark.parametrize(
    "change",
    [
        lambda text: text.replace("Unteragenten.", "Unteragenten!", 1),
        lambda text: text.replace("nur mit\n", "nur  mit\n", 1),
        lambda text: text.replace("\n  Ergebnis", "\n Ergebnis", 1),
        lambda text: text.replace("\n  Ergebnis", "\n\n  Ergebnis", 1),
        lambda text: text + "\n  unrequested",
        lambda text: text.replace("_SETUP\n", "_SETUP ", 1),
    ],
)
def test_mixed_wrap_preserves_every_payload_character_and_logical_row(change):
    assert not insertion_observed(
        "codex", "› " + change(MULTILINE_RENDERED) + FOOTER, MULTILINE, BEFORE, columns=129
    )


def test_mixed_wrap_keeps_only_requested_empty_rows():
    payload = "head\n\n" + PAYLOAD + "\nlast"
    painted = "head\n \n  " + WRAPPED + "\n  last"
    assert insertion_observed("codex", "› " + painted + FOOTER, payload, BEFORE, columns=31)
    assert not insertion_observed(
        "codex", "› " + painted + FOOTER, payload.replace("\n\n", "\n \n"), BEFORE, columns=31
    )
    assert not codex_wrapped_renderings("head\n" + PAYLOAD + "  extra", 31)


def test_native_multiline_echo_uses_exact_forward_forms_not_last_word_or_footer():
    node = shutil.which("node")
    if not node:
        pytest.skip("JavaScript runtime unavailable")
    source = TerminalAppTransport.native_paste_observation(MULTILINE, target="codex")
    good = "› " + MULTILINE_RENDERED + FOOTER
    wrong = "› wrong\n\nGPT-model · KB_MACOS_E2E_27B4F89CC0B1842E_SETUP."
    source += "process.stdout.write(JSON.stringify(["
    source += ",".join(
        f"observedPaste({json.dumps(BEFORE)},{json.dumps(after)},{columns})"
        for after, columns in [(good, 129), (good, 80), (wrong, 129), (BEFORE, 129)]
    )
    source += "]));"
    result = subprocess.run([node, "-e", source], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [True, False, False, False]


@pytest.mark.parametrize("wrong", [False, True])
@pytest.mark.parametrize(
    "payload,painted,geometry",
    [(PAYLOAD, AFTER, 31), (MULTILINE, "› " + MULTILINE_RENDERED + FOOTER, 129)],
)
async def test_literal_wrapped_input_sends_exactly_one_return_only_for_full_match(
    literal_visible, monkeypatch, wrong, payload, painted, geometry
):
    bridge, transport, row = literal_visible
    transport["text"] = "› " + FOOTER + "  ← for agents · ? for shortcuts\n"

    async def insert(pane, text, **guards):
        assert text == payload and guards["agent_target"] == "codex"
        transport["literal_calls"].append(("paste", text))
        transport["text"] = painted.replace("a", "Z", 1) if wrong else painted

    async def columns(pane, **guards):
        assert guards["expected_screen"] == transport["text"]
        assert guards["identity_guard"][901].endswith("/bin/codex")
        return geometry

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "input_columns", columns)
    value = request(
        "session.input",
        {"pane_id": row["pane_id"], "expected_pid": 900, "text": payload},
        task_id="wrapped-literal",
    )
    async with bridge:
        bridge.prepare("chatgpt", value)
        task = await bridge.tasks.wait("chatgpt", value.task_id, timeout=5)
        if wrong:
            assert task["state"] == "unknown"
            assert transport["literal_calls"] == [("paste", payload)]
        else:
            assert task["state"] == "completed", task
            assert task["result"]["return_sent"] is True
            assert transport["literal_calls"] == [("paste", payload), ("return", None)]
            assert bridge.submit("chatgpt", value, "")["result"] == task["result"]
        assert not bridge.store.db.execute("SELECT 1 FROM messages").fetchone()


@pytest.mark.parametrize(
    "screen,safe",
    [
        (AFTER, True),
        ("› first\n \n  lastword" + FOOTER, True),
        ("› draft\n  Approval required\n \n  detail" + FOOTER, False),
        ("› draft\n  • Working (2s • esc to interrupt)\n \n  detail" + FOOTER, False),
        ("› draft\n  tab to queue message\n \n  detail" + FOOTER, False),
        (AFTER.replace("  epsilon", "epsilon"), False),
        (AFTER.replace(" \n  GPT", "\nUnknown dialog\n  GPT"), False),
        (AFTER.replace("  kappa lambda mu", "  Approval required"), False),
        ("• Working (12s • esc to interrupt)\n" + AFTER, True),
    ],
)
async def test_explicit_return_for_observed_wrapped_draft_keeps_busy_and_dialog_guards(
    key_visible, screen, safe
):
    bridge, transport, _, observed = key_visible
    args = await observed(screen)
    if safe:
        result = await bridge.execute(
            {
                "id": "wrapped-enter",
                "principal": "chatgpt",
                "operation": "session.input",
                "args": args,
            },
            callback,
            callback,
        )
        assert result["return_sent"] and not result["paste_event_sent"]
        assert transport["literal_calls"] == [("return", None)]
    else:
        from kirabridge.bridge_core.models import BridgeError

        with pytest.raises(BridgeError):
            await bridge.execute(
                {
                    "id": "unsafe-wrapped-enter",
                    "principal": "chatgpt",
                    "operation": "session.input",
                    "args": args,
                },
                callback,
                callback,
            )
        assert not transport["literal_calls"]


def test_native_codex_echo_checks_fixed_width_padding_without_relaxing_payload():
    node = shutil.which("node")
    if not node:
        pytest.skip("JavaScript runtime unavailable")
    columns = 31
    rows = ("› " + WRAPPED).splitlines()
    padded = "\n".join(row.ljust(columns) for row in rows) + FOOTER
    screens = [
        padded,
        padded.replace("beta gamma", "beta  gamma"),
        padded.replace("lambda mu", "lambda XX"),
        padded.replace("epsilon zeta", "epsilon  zeta"),
        padded.replace("kappa lambda mu", "kappa lambda mu!"),
        "\n".join(row.ljust(columns + 1) for row in rows) + FOOTER,
    ]
    source = TerminalAppTransport.native_paste_observation(PAYLOAD, target="codex")
    source += (
        "process.stdout.write(JSON.stringify("
        + json.dumps(screens)
        + ".map(screen=>observedPaste("
        + json.dumps(BEFORE)
        + ",screen,31))));"
    )
    result = subprocess.run([node, "-e", source], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [True, False, False, False, False, False]

    assert [
        insertion_observed("codex", screen, PAYLOAD, BEFORE, columns=columns) for screen in screens
    ] == json.loads(result.stdout)
    assert not insertion_observed("codex", padded, PAYLOAD, BEFORE)
    for altered in (
        padded + "Approval required\n",
        padded.replace("GPT-", "other-"),
        padded.replace(FOOTER, "\n  additional text" + FOOTER),
    ):
        assert not insertion_observed("codex", altered, PAYLOAD, BEFORE, columns=columns)


def test_codex_177_lowercase_model_footer_preserves_exact_payload_and_dialog_checks():
    from types import SimpleNamespace

    from kirabridge.cli_adapters._legacy_readiness import assess

    binding = SimpleNamespace(ready_pattern=r"› Ask Codex to do anything", busy_pattern=None)
    footer = "\n" + " " * 147 + "\n  gpt-6.3-astra medium · /private/tmp/work · Startup\n"
    before = "› Ask Codex to do anything".ljust(147) + footer + "  ← for agents · ? for shortcuts"
    text = "Reply only ACK123"
    after = ("› " + text).ljust(147) + footer
    assert assess("codex", before, binding)["ready"]
    assert insertion_observed("codex", after, text, before, columns=147)
    for changed in ("gpt-not-a-footer", "gpt-6.3-astra Approval required", "gpt-6.3-astra"):
        assert not assess("codex", before.replace(footer.strip(), changed), binding)["ready"]
    assert not assess("codex", before + "\nApproval required", binding)["ready"]
    for altered in (
        after.replace("ACK123", "ACK124"),
        after.replace("medium", "high"),
        after + "Approval required",
    ):
        assert not insertion_observed("codex", altered, text, before, columns=147)


def test_hyphen_break_in_90_column_interim_message():
    from kirabridge.cli_adapters.rendering import native_paste_source

    def line(sizes):
        return " ".join("a" * size for size in sizes)

    lines = [
        line([17, 7, 14, 5, 8, 10, 3, 4, 11]),
        line([7, 3, 15, 23, 5, 8, 10]),
        line([15, 2, 4, 7, 9, 3, 17]) + " abcdef-abcdefg-",
        "abcdefghi.",
    ]
    text = " ".join(lines[:3]) + lines[3]
    assert len(text) == 255
    body = "\n".join(("› " if not i else "  ") + row.ljust(88) for i, row in enumerate(lines))
    before = "› " + FOOTER
    after = body + FOOTER
    cases = [
        after,
        after.replace("abcdefg-", "abcdefg "),
        after.replace("abcdefghi.", "abcdefghi!"),
        after.replace("abcdef-", "abcde-"),
        after.replace("abcdefghi.", "abcdefghi. EXTRA"),
    ]
    script = native_paste_source("codex", before, text)
    script += (
        "console.log(JSON.stringify("
        + json.dumps(cases)
        + ".map(frame=>observedPaste("
        + json.dumps(before)
        + ",frame,90))));"
    )
    result = subprocess.run(["node", "-"], input=script, text=True, capture_output=True, check=True)
    expected = [True, False, False, False, False]
    assert json.loads(result.stdout) == expected
    assert [insertion_observed("codex", f, text, before, columns=90) for f in cases] == expected
    assert not insertion_observed("codex", after, text, before, columns=120)
    assert not insertion_observed("codex", after + "another line", text, before, columns=90)


def test_paired_compound_wrap_requires_both_marks_and_exact_padded_rows():
    payload = "alpha beta Terminal-Lese-/Zustellprobleme"
    rows = ["› alpha beta Terminal-Lese-/", "  Zustellprobleme"]
    screen = "\n".join(row.ljust(31) for row in rows) + FOOTER
    altered = [
        screen.replace("-/", "- "),
        screen.replace("Zustell", "zustell"),
        screen.replace("-/", "/-"),
        screen.replace("  Zustell", "   Zustell"),
    ]
    assert insertion_observed("codex", screen, payload, BEFORE, columns=31)
    assert not insertion_observed("codex", screen, payload, BEFORE, columns=80)
    for wrong in altered:
        assert not insertion_observed("codex", wrong, payload, BEFORE, columns=31)
    node = shutil.which("node")
    if not node:
        pytest.skip("JavaScript runtime unavailable")
    source = TerminalAppTransport.native_paste_observation(payload, target="codex")
    source += "const before=" + json.dumps(BEFORE) + ";"
    source += "console.log(JSON.stringify(" + json.dumps([screen, *altered])
    source += ".map(s=>observedPaste(before,s,31))));"
    result = subprocess.run([node, "-"], input=source, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [True, False, False, False, False]
