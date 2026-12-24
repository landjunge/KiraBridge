"""Claude Code's visible composer between two horizontal rules; literal text only.

Claude wraps long input over continuation rows, so insertion is compared without
whitespace. A collapsed paste ("[Pasted text #1 +k lines]") counts as the text only
when the field was empty before and k matches the text's line count: no Return otherwise.
The shared composer advertises literal text only. KirOS verifies its model picker separately.
"""

import json
import re

from . import _legacy_readiness as legacy
from .contract import Capabilities

_RULE = re.compile(r"[ \t]*─{3,}(?: [^─\n]{1,120} ─+)?[ \t]*")
_PROMPT = "❯"
_LIVE_SPINNER = re.compile(r"^[ \t]*[✻✽✶✳✢·*] \S+… \(", re.M)
_OUTPUT = "⏺"


_MODEL_KEYS = "↑/↓ to navigate · s to use this session only · enter to save · esc to cancel"
_MODEL_HINT = "Your pick is the default for new sessions. For other models, use --model."
_MODEL_ROW = re.compile(
    r"(?:(❯) )?(\d{1,2})\. (Default \(recommended\)|Opus|Fable|Sonnet|Haiku)"
    r"( ✔)? {2,}(.+)"
)
_MODEL_PRICE_CONTINUATION = re.compile(
    r"\$[0-9.]+/\$[0-9.]+ per Mtok(?: \(\$[0-9.]+/\$[0-9.]+ for prompts(?: over [0-9]+k\))?)?"
    r"|\(\$[0-9.]+/\$[0-9.]+ for prompts over [0-9]+k\)"
    r"|over [0-9]+k\)"
)


def model_picker(raw):
    """Read Claude Code's numbered model menu and its independent selection markers."""
    text, unknown = legacy.display_text(raw)
    rows = [line.strip() for line in text.splitlines() if line.strip()]
    if unknown or not rows or rows[-1] != _MODEL_KEYS or "Select model" not in rows:
        return None
    heading = len(rows) - 1 - rows[::-1].index("Select model")
    if rows[heading + 1] != _MODEL_HINT:
        return None
    labels = []
    current = highlighted = None
    for row in rows[heading + 2 : -1]:
        if _MODEL_PRICE_CONTINUATION.fullmatch(row):
            if not labels:
                return None
            continue
        if re.fullmatch(r"[◐○●] .+ effort(?: \(default\))? ←/→ to adjust", row):
            continue
        match = _MODEL_ROW.fullmatch(row)
        if not match:
            return None
        cursor, number, family, active, description = match.groups()
        index = len(labels) + 1
        if int(number) != index or bool(family.startswith("Default")) != (index == 1):
            return None
        if index == 1:
            if not description.startswith("Use the default model (currently "):
                return None
            label = None  # The mutable Default alias is never a selectable target.
        else:
            version = re.match(rf"{family} [0-9]+\.[0-9]+(?= · )", description)
            if version is None or version[0] in labels:
                return None
            label = version[0]
        if (cursor and highlighted is not None) or (active and current is not None):
            return None
        if cursor:
            highlighted = index
        if active:
            current = index
        labels.append(label)
    if len(labels) < 2 or current is None or highlighted is None:
        return None
    return {"labels": labels, "current": current, "highlighted": highlighted}


def live_block(above):
    """Rows between the last output block and the input separator.

    A todo list (``⎿ ☐ …``), queued messages or hints may sit between the spinner and
    the input, so the whole block counts, not only the two nearest rows.
    """
    for index in range(len(above) - 1, -1, -1):
        if above[index].lstrip().startswith(_OUTPUT):
            return above[index + 1 :]
    return above[-30:]


def _compact(text):
    return re.sub(r"\s+", "", text)


# Below the composer only the permission mode says something about the input. The
# background agent list and its counters tick every second and are not part of it.
AGENT_ROW = r"^\s*[⏺◯●]\s"
VOLATILE_HINT = r"^(?:esc to interrupt|\? for shortcuts|↓ to manage|← .*agents?|\d+ .*tasks?)$"
MODE_ROW = r"^\s*(?:⏵⏵|⏸)"


def stable_footer(rows):
    """The footer rows that must not change between reading and typing."""
    kept = []
    for row in rows:
        if not row.strip() or re.match(AGENT_ROW, row):
            continue
        first = row.strip().split(" · ")[0].replace(" (shift+tab to cycle)", "")
        if re.match(VOLATILE_HINT, first):
            continue
        kept.append(first if re.match(MODE_ROW, row) else row.rstrip())
    return kept


_FOLDED = re.compile(r"\[Pastedtext#\d+(?:\+(\d+)lines?)?\]")


def _folded_counts(text):
    """Line counts Claude Code may show in "[Pasted text #N +k lines]" for this text."""
    counts = set()
    for variant in (text, text.rstrip("\r\n")):
        newlines = len(re.findall(r"\r\n|\r|\n", variant))
        counts.update({newlines, newlines + 1} if newlines else {0})
    return counts


def folded_paste(field, text):
    """The whole input field is exactly one folded-paste marker for this text."""
    match = _FOLDED.fullmatch(_compact(field))
    return bool(match) and int(match.group(1) or 0) in _folded_counts(text)


def composer(text):
    """(status rows above, input rows, footer rows) of the LAST composer, or None."""
    lines = text.split("\n")
    for index in range(len(lines) - 1, 0, -1):
        if lines[index].lstrip().startswith(_PROMPT) and _RULE.fullmatch(lines[index - 1]):
            for end in range(index + 1, len(lines)):
                if _RULE.fullmatch(lines[end]):
                    return lines[: index - 1], lines[index:end], lines[end + 1 :]
            return None
    return None


def current_model_after_selection(raw, binding):
    """Confirm a session-only model receipt against the live Claude banner."""
    text, unknown = legacy.display_text(raw)
    found = None if unknown else composer(text)
    if found is None:
        return None
    above, input_rows, _ = found
    if len(input_rows) != 1 or not re.fullmatch(binding.ready_pattern, input_rows[0].strip()):
        return None
    output = [row.strip() for row in above if row.strip()]
    if len(output) < 4 or output[-2] != "❯ /model":
        return None
    receipt = re.fullmatch(
        r"⎿\s+Set model to ((?:Opus|Fable|Sonnet|Haiku) [0-9]+\.[0-9]+) for this session only",
        output[-1],
    )
    if receipt is None:
        return None
    label = receipt[1]
    banners = [
        output[index + 1]
        for index, row in enumerate(output[:-1])
        if re.fullmatch(r"▐[▛▂]███[▛▂]█ +Claude Code v[0-9]+\.[0-9]+\.[0-9]+", row)
    ]
    if len(banners) != 1 or not re.fullmatch(
        rf"▝▜██████▀ +{re.escape(label)} · "
        r"(?:API Usage Billing|Claude (?:Pro|Max|Team|Enterprise))",
        banners[0],
    ):
        return None
    return label


def typed(rows):
    """Input text without the prompt marker and continuation indentation."""
    first = rows[0].lstrip()[len(_PROMPT) :].lstrip("  ")
    return "\n".join([first, *(row.strip() for row in rows[1:])]).strip()


class ClaudeCodeAdapter:
    name = "claude"
    capabilities = Capabilities(text=True)
    # Process-local for a fresh owner launch only. A startup prompt suggestion renders
    # as text in the composer, which the readiness guard correctly treats as a draft
    # (input_not_empty). Disabling it yields a genuinely empty composer; it never
    # touches an existing session or weakens the draft guard (M4 live evidence).
    launch_environment = {"CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION": "false"}

    def input_view(self, raw):
        text, unknown = legacy.display_text(raw)
        found = None if unknown else composer(text)
        return "" if found is None else "\n".join(found[1] + stable_footer(found[2]))

    def observe(self, raw, binding, protocol=None):
        from kirabridge.claude_dialog import parse

        dialog = parse(raw)
        if dialog is not None:
            return {
                "target": self.name,
                "ready": False,
                "state": "dialog",
                "reason": "explicit_dialog_selection_required",
                "input_empty": False,
                "protocol_state": "not_bound",
                "ui_state": "dialog",
                "work_state": "unknown",
                "allowed_actions": ["dialog_up", "dialog_down", "dialog_confirm"],
                "dialog": {
                    "title": dialog.title,
                    "options": list(dialog.options),
                    "selected": dialog.options[dialog.selected],
                },
            }
        text, controls = legacy.display_text(raw)
        found = None if controls else composer(text)
        result = {
            "target": self.name,
            "ready": False,
            "state": "unknown",
            "reason": "unsupported_control_sequence" if controls else "prompt_not_found",
            "input_empty": False,
            "protocol_state": "not_bound",
        }
        if found is not None:
            above, rows, footer = found
            first = rows[0].replace(" ", " ").rstrip()
            empty = len(rows) == 1 and bool(re.fullmatch(binding.ready_pattern, first.strip()))
            # Only the block after the last output; quoted output never counts.
            # The footer is deliberately excluded from the busy_pattern match: current
            # Claude Code releases show a standing "esc to interrupt" keybinding hint in
            # the footer at all times, not only while a turn is running, so matching
            # binding.busy_pattern (default includes "esc to interrupt") against the
            # footer falsely classified a genuinely idle, empty composer as "working"
            # forever -- the session never got ready and never received automatic
            # input (KiraBridge message-wakeup issue, found live 2026-11-28). The live
            # spinner line (with its elapsed-time counter) is the only signal that
            # actually disappears once a turn ends, so it alone decides "busy" here.
            block = live_block(above)
            busy = _LIVE_SPINNER.search("\n".join(block))
            state, reason = (
                ("input_not_empty", "existing_input_must_not_be_overwritten")
                if not empty
                else ("working", "visible_claude_activity")
                if busy
                else ("ready", "current_empty_widget")
            )
            result.update(input_empty=empty, state=state, reason=reason, ready=state == "ready")
        return {
            **result,
            "ui_state": "composer" if result["ready"] else "unknown",
            "work_state": "working" if result["state"] == "working" else "unknown",
            "allowed_actions": ["insert", "submit"] if result["ready"] else [],
        }

    def return_readiness(self, raw, binding, protocol=None):
        return {
            "target": self.name,
            "ready": False,
            "state": "unknown",
            "reason": "unsupported_return_frame",
            "allowed_actions": [],
        }

    def insertion_observed(self, raw, text, before, **options):
        old = composer(legacy.display_text(before)[0])
        new_text, controls = legacy.display_text(raw)
        new = None if controls else composer(new_text)
        if old is None or new is None or typed(old[1]) or not _compact(text):
            return False
        field = typed(new[1])
        return _compact(field) == _compact(text) or folded_paste(field, text)

    def navigation_preserves(self, before, after, observation, after_state):
        return False

    async def protocol_state(self, binding, observer):
        return None

    def has_bound_protocol(self, binding):
        return False

    def paste_source(self, text):
        # Fresh-echo check: only the CURRENT input field, before and after. Empty before,
        # exactly the text (whitespace-free, wrapped rows) or its folded marker after.
        # __pasteDiag keeps only lengths/booleans of the LAST evaluation (never text),
        # so an unconfirmed paste can be classified without reading the terminal.
        # The verdict logic below is unchanged.
        return (
            "\nvar __pasteDiag=null;"
            "\nfunction observedPaste(before, after) {"
            "const c=s=>s.replace(/[\\s\\u00a0]+/g,''), p=c(" + json.dumps(text) + ");"
            "const counts=" + json.dumps(sorted(_folded_counts(text))) + ";"
            "const rule=/^[ \\t]*─{3,}(?: [^─\\n]{1,120} ─+)?[ \\t]*$/;"
            "const field=s=>{const l=s.split('\\n');"
            "for(let i=l.length-1;i>0;i--){"
            "if(l[i].trimStart().startsWith('" + _PROMPT + "')&&rule.test(l[i-1])){"
            "for(let e=i+1;e<l.length;e++){if(rule.test(l[e])){"
            "return [l[i].trimStart().slice(1),...l.slice(i+1,e)].join('\\n');}}"
            "return null;}}return null;};"
            "const old=field(before), now=field(after);"
            "const seen=now===null?null:c(now); let common=0;"
            "if(seen!==null){while(common<seen.length&&common<p.length"
            "&&seen[common]===p[common])common++;}"
            "__pasteDiag={before_field:old===null?-1:c(old).length,"
            "after_field:seen===null?-1:seen.length,expected:p.length,common_prefix:common,"
            "after_rows:now===null?-1:now.split('\\n').length,"
            "tail_changed:before!==after,tail_delta:after.length-before.length,"
            "marker:seen!==null&&/^\\[Pastedtext#/.test(seen)};"
            "if(!p.length||old===null||now===null||c(old).length) return false;"
            "const cur=c(now); if(cur===p) return true;"
            r"const m=/^\[Pastedtext#\d+(?:\+(\d+)lines?)?\]$/.exec(cur);"
            "return !!m && counts.includes(m[1]===undefined?0:Number(m[1]));}\n"
        )

    def slash_insertion_observed(self, sessions, binding, raw, text, before, **options):
        # Only the literal echo in a current composer proves insertion. Never
        # infer acceptance from a subsequent picker or transcript line.
        from .rendering import insertion_matches

        return insertion_matches(self.name, before, raw, text)

    def command_result(self, command, before, after, binding, protocol=None):
        return {"acceptance_observed": False, "acceptance_evidence": "unsupported"}

    def allows_text(self, text, submit):
        return True

    async def preflight_input(self, sessions, binding, text, before):
        return None
