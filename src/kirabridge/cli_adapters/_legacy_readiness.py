"""Current input widget plus a separately bound Codex turn observation.

Quoted output is not agent activity. Unknown frames/control sequences fail closed.
No input, process operations or identity inference takes place here.
"""

import re


def _codex_transcript_navigation(line):
    """Known transcript controls coexist with Codex's live input widget."""
    return bool(
        re.fullmatch(
            r"New activity · (?:"
            r"(?:↓ )?Back to bottom · esc|"
            r"enter/esc latest(?: · \? shortcuts)?(?:[ \t]+⚠ \d+ warnings? · f2 to view)?"
            r")",
            line.strip(),
        )
    )


def codex_model_footer(line):
    # Codex 0.177 can display the lowercase model slug instead of a GPT label.
    # Require the known effort and workspace columns for this additional form.
    return bool(
        re.fullmatch(r"GPT-\S+[^\n]*", line)
        or re.fullmatch(
            r"gpt-[0-9][a-z0-9.-]* (?:minimal|low|medium|high|xhigh) · [~/][^\n]*", line
        )
    )


def codex_input_footer(line):
    """Recognize only supported rows below the Codex composer."""
    line = line.strip()
    return bool(
        codex_model_footer(line)
        or ("for agents" in line and "? for shortcuts" in line)
        or _codex_transcript_navigation(line)
    )


def _codex_standalone_warning_footer(lines):
    """The captured populated composer has exactly a model and warning row.

    Do not recognize warning-looking rows individually: their placement and
    the complete two-row footer distinguish this layout from extra content.
    """
    return bool(
        len(lines) == 2
        and re.fullmatch(r"GPT-\S+ [^·\n]+ · [^\n]+", lines[0])
        and re.fullmatch(r"⚠ [1-9][0-9]* warnings? · f2 to view", lines[1])
    )


def stalled_goal_footer(lines, *, hint=False):
    """Match the right-aligned Codex badge against the actual blank divider."""
    rows = [line.rstrip("\r\n") for line in lines]
    while rows and not rows[-1].strip():
        rows.pop()
    if len(rows) != 3:
        return False
    divider, model, status = rows
    left = "  ← for agents · ? for shortcuts" if hint else ""
    # Status badges may coexist on the same row. The count is decoration;
    # neither badge (alone or together) indicates an interaction or dialog.
    badges = re.fullmatch(
        re.escape(left)
        + r" +(Goal stalled \(/goal resume\)(?: · ⚠ [1-9][0-9]* warnings? · f2 to view)?)",
        status,
    )
    if badges is None:
        return False
    badge = badges[1]
    gap = len(divider) - 1 - len(left) - len(badge)
    return (
        gap > 0
        and divider == " " * len(divider)
        and bool(re.fullmatch(r"  GPT-\S+ [^·\n]+ · [^\n]+", model))
        and status == left + " " * gap + badge
    )


def streaming_footer(lines):
    rows = [line.rstrip("\r\n") for line in lines]
    while rows and not rows[-1].strip():
        rows.pop()
    if len(rows) != 3 or not re.fullmatch(" {20,4096}", rows[0]):
        return False
    hint = "  ← for agents · esc to interrupt"
    badge = "Goal stalled (/goal resume)"
    return bool(re.fullmatch(r"  GPT-\S+ [^·\n]+ · [^\n]+", rows[1])) and (
        rows[2] == hint
        or (
            len(rows[0]) > len(hint) + len(badge) + 1
            and rows[2] == hint.ljust(len(rows[0]) - 1 - len(badge)) + badge
        )
    )


def codex_input_footer_group(lines):
    """Validate the complete composer footer; warning rows never stand alone."""
    if stalled_goal_footer(lines) or streaming_footer(lines):
        return True
    footer = [line.strip() for line in lines if line.strip()]
    return all(codex_input_footer(line) for line in footer) or _codex_standalone_warning_footer(
        footer
    )


GROK_PLACEHOLDERS = ("Build anything",)

# Rotating hint texts Codex shows in an EMPTY input. Only these exact, known strings count
# as empty; an unknown text is treated as typed input.
CODEX_PLACEHOLDERS = (
    "Explain this codebase",
    "Find and fix a bug in @filename",
    "Write tests for @filename",
    "Summarize recent commits",
    "Implement {feature}",
)


def codex_placeholder(row):
    """Whether this composer row is the prompt marker plus exactly one known placeholder."""
    match = re.fullmatch(r"\s*›[ \u00a0]+(.*?)\s*", row)
    return bool(match) and match.group(1) in CODEX_PLACEHOLDERS


def grok_input_state(view):
    """Whether the last complete Grok box holds an empty composer.

    Return True for an empty/known-placeholder composer, False for a proven
    nonempty draft, and None when this is not a recognizable box. Grok renders
    its empty composer with the placeholder "Build anything"; requiring the
    complete bordered box keeps that decoration distinct from typed text.
    """
    lines = view.splitlines()
    if not lines or not re.fullmatch(r" *╭[^\n]*", lines[0]):
        return None
    end = next(
        (index for index, line in enumerate(lines) if index and re.fullmatch(r" *╰[^\n]*", line)),
        None,
    )
    if end is None or end < 2:
        return None
    rows = []
    for line in lines[1:end]:
        stripped = line.strip()
        if not stripped.startswith(("│", "┃")) or not stripped.endswith(("│", "┃")):
            return None
        rows.append(stripped[1:-1])
    if not rows:
        return None
    prompt = re.fullmatch(r"\s*❯ ?(.*?)\s*", rows[0])
    if prompt is None:
        return None
    if any(row.strip() for row in rows[1:]):
        return False
    content = prompt.group(1)
    return not content or content in GROK_PLACEHOLDERS


def display_text(text):
    text = text.replace("\r\n", "\n")
    text = re.sub(r"\x1b\[[0-9;:]*m", "", text)
    text = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", text)
    unknown = bool(re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text))
    return text, unknown


def input_view(target, text):
    text, unknown = display_text(text)
    if unknown:
        return ""
    if target == "grok" and "╭" in text:
        return text[text.rfind("╭") :]
    if target == "codex":
        # The busy Codex composer uses U+00BB; submitted history retains
        # U+203A. Ignoring the busy marker selects a previous submitted prompt
        # and misreports that old text as current pending input.
        prompts = list(re.finditer(r"(?m)^[ \t]*[›»][^\n]*", text))
        return text[prompts[-1].start() :] if prompts else ""
    return text if target not in {"grok", "codex"} else ""


def assess(target, raw, binding, protocol=None):
    text, controls = display_text(raw)
    view = input_view(target, text)
    base = {
        "target": target,
        "ready": False,
        "state": "unknown",
        "reason": "unknown_input_frame",
        "input_empty": False,
        "protocol_state": protocol.get("state", "unknown") if protocol is not None else "not_bound",
    }

    def result(state, reason):
        return {**base, "state": state, "reason": reason, "ready": state == "ready"}

    if controls or not view:
        return result("unknown", "unsupported_control_sequence" if controls else "prompt_not_found")
    first = view.splitlines()[0].strip()
    if target == "codex":
        # The final input row, not any previous user prompt in visible output.
        queue_composer = first.startswith("»")
        candidate = "›" + first[1:] if queue_composer else first
        empty = bool(re.fullmatch(binding.ready_pattern, candidate)) or codex_placeholder(candidate)
        base["input_empty"] = empty
        prelude = text[: text.rfind(view)].rstrip()
        blocks = re.split(r"\n[ \t]*\n", prelude) if prelude else [""]
        current_block = blocks[-1]
        # Codex can put its quota notice between the live progress row and
        # composer. That notification does not make the running turn idle.
        if len(blocks) > 1 and re.fullmatch(
            r"⚠ (?:weekly|daily) limit: [0-9]{1,3}% left · resets at [^\n·]+ · /status",
            current_block.strip(),
        ):
            current_block = blocks[-2]
        current = current_block + "\n" + view
        if not empty:
            return result("input_not_empty", "existing_input_must_not_be_overwritten")
        if queue_composer:
            # Recognize the empty field without authorizing queued input into
            # a running turn. An idle protocol that disagrees also fails closed.
            return result(
                "unknown" if protocol and protocol.get("state") == "idle" else "working",
                "protocol_display_disagree"
                if protocol and protocol.get("state") == "idle"
                else "current_queue_composer",
            )
        if protocol and protocol.get("state") == "working":
            return result("working", "bound_codex_turn_active")
        if "tab to queue message" in view:
            return result("working", "current_queue_hint")
        # These exact controls navigate the transcript above the live composer;
        # they do not prove the input is hidden. Unknown scroll views still block.
        activity_text = "\n".join(
            line for line in current.splitlines() if not _codex_transcript_navigation(line)
        )
        scroll_controls = re.search(r"Back to bottom|enter/esc latest", activity_text, re.I)
        if scroll_controls and not (protocol and protocol.get("state") == "idle"):
            return result("scrolled", "current_scroll_controls")
        footer = view.splitlines()[1:]
        known_footer = codex_input_footer_group(footer)
        if not known_footer:
            return result("unknown", "unrecognized_footer_or_dialog")
        # Real progress is above the prompt. An idle protocol observation cannot
        # override a still-rendered current progress row (or vice versa).
        progress = re.search(
            r"(?m)^[ \t]*[•◦]\s+[^\n]*\([^\n]*esc to interrupt[^\n]*",
            current_block,
        )
        if progress or streaming_footer(footer):
            return result(
                "unknown" if protocol and protocol.get("state") == "idle" else "working",
                "protocol_display_disagree"
                if protocol and protocol.get("state") == "idle"
                else "current_progress_row",
            )
        if protocol is not None:
            return result(
                "ready" if protocol.get("state") == "idle" else "unknown",
                "bound_codex_turn_idle"
                if protocol.get("state") == "idle"
                else "bound_codex_state_unavailable",
            )
        # Without a bound protocol, ambiguous work words directly above the input are
        # not an idle proof. Older output further up (quotes, a past "esc to interrupt")
        # is history, not current activity.
        activity_text = "\n".join(
            line for line in current.splitlines() if not _codex_transcript_navigation(line)
        )
        if binding.busy_pattern and re.search(binding.busy_pattern, activity_text, re.I):
            return result("unknown", "unbound_ambiguous_activity_text")
        return result("ready", "current_empty_widget")

    if target == "grok":
        # A current box with a typed draft blocks even if an older row still
        # matches the ready pattern. An unrecognized frame is unknown, not
        # evidence of queued text.
        structural = grok_input_state(view)
        if structural is False:
            base["input_empty"] = False
            return result("input_not_empty", "existing_input_must_not_be_overwritten")
        empty = True if structural else bool(re.search(binding.ready_pattern, view))
        if not empty:
            return result("unknown", "unrecognized_grok_composer")
    else:
        empty = bool(re.search(binding.ready_pattern, view))
        if not empty:
            return result("input_not_empty", "existing_input_or_unknown_widget")
    base["input_empty"] = True
    # The live status row sits directly above the composer. Older quotations
    # of Thinking or [stop] stay above that row and do not mean the turn is active.
    raw_prelude = text[: text.rfind("╭")].splitlines() if "╭" in text else []
    prelude = [line for line in raw_prelude if line.strip()]
    status = prelude[-1] if prelude else ""
    current = status + "\n" + view
    if binding.busy_pattern and re.search(binding.busy_pattern, current, re.I):
        return result("working", "visible_grok_activity")
    if re.search(r"Back to bottom|enter/esc latest", current, re.I):
        return result("scrolled", "current_scroll_controls")
    return result("ready", "current_empty_widget")
