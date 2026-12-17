"""Readiness must use the current widget and separately trusted turn evidence."""

from types import SimpleNamespace

import pytest

from kirabridge.visible_readiness import assess

FOOTER = "\n  GPT-6.1-Sol high · ~\n  ← for agents · ? for shortcuts\n"
EMPTY = "› Ask Codex to do anything"
WORKING = "◦ Working (14m 26s • esc to interrupt)"


@pytest.fixture
def binding():
    return SimpleNamespace(
        ready_pattern=r"(?m)^\s*›(?: Ask Codex to do anything)?\s*$",
        busy_pattern=(
            r"\[stop\]|esc to interrupt|Thinking…|Working…|Back to bottom|enter/esc latest"
        ),
    )


def checked(text, binding, protocol=None):
    value = assess("codex", text, binding, protocol)
    assert value["state"] in {"ready", "working", "input_not_empty", "scrolled", "unknown"}
    assert value["ready"] == (value["state"] == "ready")
    assert isinstance(value["input_empty"], bool)
    assert value["reason"]
    return value


@pytest.mark.parametrize("protocol", [None, {"state": "idle"}])
async def test_clean_finished_screen_and_known_current_footer_are_ready(binding, protocol):
    text = "• Die Antwort ist fertig.\n\n" + EMPTY + FOOTER
    result = checked(text, binding, protocol)
    assert result["state"] == "ready" and result["input_empty"]


@pytest.mark.parametrize("badge", ["1 warning", "2 warnings"])
@pytest.mark.parametrize("state", ["idle", "working", "unknown"])
def test_standalone_warning_footer_does_not_override_bound_turn(binding, badge, state):
    from kirabridge.session_return import return_readiness

    screen = (
        "› [Pasted Content 1014 chars]\n \n  GPT-6.1-Sol xhigh · ~\n"
        + " " * 106
        + f"⚠ {badge} · f2 to view\n"
    )
    result = return_readiness("codex", screen, binding, {"state": state})
    assert result["state"] == ("ready" if state == "idle" else state)
    assert result["ready"] is (state == "idle")


@pytest.mark.parametrize(
    "footer",
    [
        "  ⚠ 1 warning · f2 to view\n",
        "  GPT-6.1-Sol xhigh · ~\n  ⚠ 1 warning · f2 to view EXTRA\n",
        "  GPT-6.1-Sol xhigh · ~\n  ⚠ 1 warning · f2 to view\n  More text\n",
        "  GPT-6.1-Sol xhigh · ~\n  ⚠ 1 warning · f2 to view\n  ⚠ 1 warning · f2 to view\n",
        "  GPT-6.1-Sol xhigh · ~\n  ⚠ ١ warning · f2 to view\n",
    ],
)
def test_standalone_warning_shape_does_not_hide_other_footer_content(binding, footer):
    assert checked(EMPTY + "\n" + footer, binding, {"state": "idle"})["state"] == "unknown"


@pytest.mark.parametrize(
    "history",
    [
        "• Working (2s • esc to interrupt)\n\n• Fertige Antwort.",
        "• Working…\n\n• Die Arbeit ist abgeschlossen.",
        '• Dokumentation: "esc to interrupt" ist ein Hinweis, kein Arbeitsauftrag.',
        "> ◦ Working (2s • esc to interrupt)\n\n• Dieses Zitat gehört zur Erklärung.",
        "• Der alte Test hieß Thinking… und [stop].\n\n• Fertig.",
    ],
)
def test_bound_idle_ignores_work_words_in_history_or_quotations(binding, history):
    result = checked(history + "\n\n" + EMPTY + FOOTER, binding, {"state": "idle"})
    assert result["state"] == "ready" and result["protocol_state"] == "idle"


def test_unknown_protocol_does_not_prove_ready_from_history(binding):
    text = "• Working (2s • esc to interrupt)\n\n• Angeblich fertig.\n\n" + EMPTY + FOOTER
    assert checked(text, binding, {"state": "unknown"})["state"] == "unknown"


def test_unbound_old_work_words_above_the_current_block_do_not_block(binding):
    # Only the block directly above the input counts without a bound protocol.
    text = "• Working (2s • esc to interrupt)\n\n• Angeblich fertig.\n\n" + EMPTY + FOOTER
    assert checked(text, binding, None)["state"] == "ready"


def test_real_working_turn_is_blocked_even_with_empty_visible_widget(binding):
    text = WORKING + "\n  └ Tip: Press ⌃t to open the full transcript.\n\n" + EMPTY + FOOTER
    result = checked(text, binding, {"state": "working"})
    assert result["state"] == "working" and result["input_empty"]
    assert result["protocol_state"] == "working"


def test_actual_progress_row_without_protocol_blocks_before_empty_widget(binding):
    result = checked(WORKING + "\n\n" + EMPTY + FOOTER, binding)
    assert result["state"] == "working"


def test_idle_record_cannot_override_a_current_rendered_progress_row(binding):
    # A fresh visible renderer and a recorded lifecycle disagree: fail closed.
    result = checked(WORKING + "\n\n" + EMPTY + FOOTER, binding, {"state": "idle"})
    assert result["state"] in {"working", "unknown"}


@pytest.mark.parametrize("protocol", [{"state": "idle"}, {"state": "working"}])
def test_existing_q_input_is_never_ready_or_overwritten(binding, protocol):
    result = checked(WORKING + "\n\n› q\n\n  tab to queue message\n", binding, protocol)
    assert result["state"] == "input_not_empty" and not result["input_empty"]


@pytest.mark.parametrize("protocol", [None, {"state": "idle"}])
def test_empty_field_with_current_queue_hint_remains_busy(binding, protocol):
    result = checked(EMPTY + "\n  tab to queue message\n", binding, protocol)
    assert result["state"] == "working"


def test_unknown_bound_turn_cannot_be_promoted_by_empty_prompt(binding):
    result = checked(EMPTY + FOOTER, binding, {"state": "unknown"})
    assert result["state"] == "unknown" and result["protocol_state"] == "unknown"


@pytest.mark.parametrize("hint", ["Back to bottom", "enter/esc latest"])
@pytest.mark.parametrize("protocol", [None, {"state": "working"}, {"state": "unknown"}])
def test_scroll_controls_block_without_idle_proof(binding, hint, protocol):
    assert not checked(hint + "\n\n" + EMPTY + FOOTER, binding, protocol)["ready"]


def test_idle_protocol_allows_empty_prompt_with_current_new_activity_footer(binding):
    text = (
        "New activity · ↓ Back to bottom · esc\n\n"
        + EMPTY
        + "\nNew activity · enter/esc latest    ⚠ 3 warnings · f2 to view\n"
    )
    result = checked(text, binding, {"state": "idle"})
    assert result["state"] == "ready" and result["input_empty"]


@pytest.mark.parametrize(
    "navigation",
    [
        "New activity · ↓ Back to bottom · esc",
        "New activity · enter/esc latest",
        "New activity · enter/esc latest    ⚠ 1 warning · f2 to view",
        "New activity · enter/esc latest    ⚠ 3 warnings · f2 to view",
    ],
)
def test_transcript_navigation_does_not_hide_a_current_empty_composer(binding, navigation):
    text = navigation + "\n\n" + EMPTY + FOOTER
    result = checked(text, binding)
    assert result["state"] == "ready" and result["input_empty"]


@pytest.mark.parametrize(
    "warnings", ["", "    ⚠ 1 warning · f2 to view", "    ⚠ 3 warnings · f2 to view"]
)
def test_current_new_activity_footer_does_not_require_a_rollout_binding(binding, warnings):
    text = (
        "New activity · ↓ Back to bottom · esc\n\n"
        + EMPTY
        + FOOTER
        + "New activity · enter/esc latest"
        + warnings
        + "\n"
    )
    assert checked(text, binding)["state"] == "ready"


@pytest.mark.parametrize("protocol", [None, {"state": "idle"}, {"state": "working"}])
def test_transcript_navigation_cannot_override_current_activity_or_a_dialog(binding, protocol):
    navigation = "New activity · ↓ Back to bottom · esc\n"
    for text in (
        WORKING + "\n" + navigation + "\n" + EMPTY + FOOTER,
        navigation + "\n» Ask Codex to do anything" + FOOTER,
        navigation + "\n› existing draft" + FOOTER,
        navigation + "\n" + EMPTY + "\nApproval required\n" + FOOTER,
        navigation + "\n" + EMPTY + "\n  tab to queue message\n",
    ):
        assert not checked(text, binding, protocol)["ready"]


def test_old_transcript_navigation_is_not_current_activity(binding):
    text = "New activity · enter/esc latest\n\n• Finished reply.\n\n" + EMPTY + FOOTER
    assert checked(text, binding)["state"] == "ready"


@pytest.mark.parametrize(
    "navigation",
    [
        "Back to bottom",
        "enter/esc latest",
        "New activity · Back to bottom · unknown dialog",
        "New activity · enter/esc latest    Approval required",
    ],
)
def test_unrecognized_navigation_is_not_an_idle_proof(binding, navigation):
    assert not checked(navigation + "\n\n" + EMPTY + FOOTER, binding)["ready"]


def test_old_scroll_quotation_does_not_poison_current_idle_widget(binding):
    text = '• Früher stand hier "Back to bottom".\n\n• Fertige Antwort.\n\n' + EMPTY + FOOTER
    assert checked(text, binding, {"state": "idle"})["state"] == "ready"


@pytest.mark.parametrize(
    "dialog", ["Unrecognized dialog", "Approval required", "A different CLI is active"]
)
def test_unrecognized_dialog_after_prompt_is_unknown_not_ready(binding, dialog):
    assert checked("›\n" + dialog, binding, {"state": "idle"})["state"] == "unknown"


@pytest.mark.parametrize("text", ["›", "›\n", "› Ask Codex to do anything\n"])
def test_minimal_explicit_test_transport_widget_is_supported(binding, text):
    assert checked(text, binding)["state"] == "ready"


def test_sgr_osc_hyperlink_and_crlf_are_presentation_only(binding):
    text = (
        "\x1b]8;;https://example.invalid\x1b\\\x1b[90m›\x1b[0m"
        "\x1b]8;;\x07 Ask Codex to do anything" + FOOTER
    ).replace("\n", "\r\n")
    result = checked(text, binding, {"state": "idle"})
    assert result["state"] == "ready"


@pytest.mark.parametrize("control", ["\x1b[2J", "\x1b[1A", "\r", "\x00", "\x08", "\x7f"])
def test_unsupported_controls_fail_closed_instead_of_erasing_evidence(binding, control):
    result = checked(control + EMPTY + FOOTER, binding, {"state": "idle"})
    assert result["state"] == "unknown"


@pytest.mark.parametrize("text", ["\u200b›", "›\u200b", "\uff1e", "❯", "\u00a0›"])
def test_unicode_changes_do_not_create_a_supported_codex_prompt(binding, text):
    result = checked(text + FOOTER, binding, {"state": "idle"})
    assert result["state"] in {"unknown", "input_not_empty"}


def test_an_old_empty_prompt_does_not_override_the_last_nonempty_widget(binding):
    text = "›\n\n• Alte Ausgabe.\n\n› noch nicht abgeschickter Auftrag" + FOOTER
    assert checked(text, binding, {"state": "idle"})["state"] == "input_not_empty"


def test_completed_subagent_is_not_a_completed_main_turn(binding):
    text = "• Completed `/root/readiness_audit`\n\n" + WORKING + "\n\n" + EMPTY + FOOTER
    assert checked(text, binding, {"state": "working"})["state"] == "working"


@pytest.mark.parametrize("protocol", [None, {"state": "working"}])
def test_current_empty_queue_composer_does_not_reuse_submitted_prompt(binding, protocol):
    # The live working TUI uses U+00BB, while submitted history uses U+203A.
    text = (
        "› earlier submitted request\n\n• Completed part of the answer.\n\n"
        + WORKING
        + "\n  └ Tip: Press control-t to open the full transcript.\n\n"
        + "» Ask Codex to do anything"
        + FOOTER
    )
    result = checked(text, binding, protocol)
    assert result["state"] == "working" and result["input_empty"]
    assert result["reason"] == "current_queue_composer"


def test_bound_idle_cannot_promote_current_queue_composer(binding):
    result = checked("» Ask Codex to do anything" + FOOTER, binding, {"state": "idle"})
    assert result["state"] == "unknown" and result["input_empty"]
    assert result["reason"] == "protocol_display_disagree"


@pytest.mark.parametrize("protocol", [None, {"state": "working"}, {"state": "idle"}])
def test_existing_queued_text_remains_nonempty(binding, protocol):
    result = checked("› old submitted request\n\n» do not overwrite me" + FOOTER, binding, protocol)
    assert result["state"] == "input_not_empty" and not result["input_empty"]


def test_old_queue_composer_does_not_override_later_idle_widget(binding):
    text = "» old queued text\n\n• Completed reply.\n\n" + EMPTY + FOOTER
    result = checked(text, binding, {"state": "idle"})
    assert result["state"] == "ready" and result["input_empty"]


@pytest.mark.parametrize("protocol", [None, {"state": "idle"}])
@pytest.mark.parametrize("badge", ["1 warning", "2 warnings"])
def test_wrapped_return_accepts_only_complete_standalone_warning_group(binding, protocol, badge):
    from kirabridge.session_return import return_readiness
    from kirabridge.visible_readiness import codex_input_footer

    warning = f"⚠ {badge} · f2 to view"
    footer = "\n  GPT-6.1-Sol xhigh · ~\n" + " " * 106 + warning + "\n"
    screen = "› Existing wrapped draft\n  continues on the next row\n" + footer
    # The warning remains unsupported on its own. Placement and the whole
    # footer group authorize the existing cursor-bound Return parser branch.
    assert not codex_input_footer(warning)
    observed = return_readiness("codex", screen, binding, protocol)
    assert observed["ready"] and not observed["input_empty"]


@pytest.mark.parametrize(
    "suffix",
    [
        "  ⚠ 1 warning · f2 to view\n",
        "  GPT-6.1-Sol xhigh · ~\n  ⚠ 1 warning · f2 to view EXECUTE\n",
        "  GPT-6.1-Sol xhigh · ~\n  ⚠ 1 warning · f2 to view\n  Approval required\n",
        "  ⚠ 1 warning · f2 to view\n  GPT-6.1-Sol xhigh · ~\n",
        "  GPT-6.1-Sol xhigh · ~\n  ⚠ 1 warning · f2 to view\n  ⚠ 1 warning · f2 to view\n",
    ],
)
def test_wrapped_return_warning_never_masks_unknown_footer(binding, suffix):
    from kirabridge.session_return import return_readiness

    screen = "› Existing wrapped draft\n  continues on the next row\n\n" + suffix
    assert not return_readiness("codex", screen, binding, {"state": "idle"})["ready"]


@pytest.mark.parametrize("state", ["working", "unknown"])
def test_wrapped_warning_return_preserves_bound_turn_guard(binding, state):
    from kirabridge.session_return import return_readiness

    screen = (
        "› Existing wrapped draft\n  continues on the next row\n\n"
        "  GPT-6.1-Sol xhigh · ~\n  ⚠ 1 warning · f2 to view\n"
    )
    assert return_readiness("codex", screen, binding, {"state": state})["state"] == state


@pytest.mark.parametrize("warning_badge", ["", " · ⚠ 1 warning · f2 to view", " · ⚠ 2 warnings · f2 to view"])
def test_stalled_goal_paste_and_separate_return_share_the_same_footer(binding, warning_badge):
    from kirabridge.cli_adapters.rendering import insertion_observed
    from kirabridge.session_return import return_readiness

    badge = "Goal stalled (/goal resume)" + warning_badge
    padding = 131 - len(badge)
    divider = "\n" + " " * 132 + "\n  GPT-6.3-Astra medium · ~ · Check status · Main [default]\n"
    hint = "  ← for agents · ? for shortcuts"
    before = EMPTY.ljust(132) + divider + hint.ljust(padding) + badge
    payload = " ".join(["probe"] * 145)
    rows = ["  " + " ".join(["probe"] * n) for n in [21] * 6 + [19]]
    widget = "\n".join(row.ljust(132) for row in rows)
    after = "›" + widget[1:] + divider + " " * padding + badge
    idle = {"state": "idle"}
    assert len(payload) == 869
    assert insertion_observed("codex", after, payload, before, columns=132)
    assert not insertion_observed("codex", after, payload + "!", before, columns=132)
    assert not checked(after, binding, idle)["ready"]
    assert return_readiness("codex", after, binding, idle)["ready"]
    assert not return_readiness("codex", after, binding, {"state": "working"})["ready"]
    for bad in [
        after + "!",
        after + "\nApproval required",
        after.replace(badge, " " + badge),
        after.replace("Goal stalled", "Goal running"),
        after.replace(badge, badge + " · Confirm action?"),
    ]:
        assert not insertion_observed("codex", bad, payload, before, columns=132)
        assert not return_readiness("codex", bad, binding, idle)["ready"]
