"""KirOS REPL: one ``kiros> `` row read by Python's input(); no composer widget.

KirOS prints a fixed working row after Return and a new empty prompt when the turn
ends. Input is one line: a pasted newline would submit early, so it is refused.
"""

import json
import re

from . import UnsupportedAdapter
from ._legacy_readiness import display_text
from .contract import Capabilities

PROMPT = "kiros>"
PROMPT_ROW = PROMPT + " "
# Printed by KirOS right after it reads a line (kiros.i18n "repl.working").
_WORKING = re.compile(
    r"⋯ (?:KirOS arbeitet|KirOS is working) \((?:Strg\+C bricht ab|Ctrl\+C cancels)\)"
)
MAX_TEXT = 2000
_PLAIN = re.compile(r"[^\x00-\x1f\x7f\u2028\u2029]+")


def _rows(raw):
    text, controls = display_text(raw)
    if controls:
        return None
    return [row.rstrip() for row in text.rstrip().split("\n")]


def _last_prompt(rows):
    """Index of the last row that starts a KirOS input line, or None."""
    for index in range(len(rows) - 1, -1, -1):
        if rows[index] == PROMPT or rows[index].startswith(PROMPT_ROW):
            return index
    return None


def _state(rows):
    if rows is None:
        return "unknown", "unsupported_control_sequence"
    if rows[-1] == PROMPT:
        return "ready", "current_empty_prompt"
    if _WORKING.fullmatch(rows[-1].strip()):
        return "working", "visible_kiros_activity"
    if _last_prompt(rows) is not None:
        return "input_not_empty", "existing_input_must_not_be_overwritten"
    return "unknown", "prompt_not_found"


def _typed(rows):
    """The text after the last prompt, soft-wrapped rows joined; None without a prompt."""
    start = _last_prompt(rows)
    if start is None:
        return None
    return "".join(rows[start:])[len(PROMPT_ROW) :]


class KirosAdapter(UnsupportedAdapter):
    capabilities = Capabilities(text=True, softwrap=True, single_line=True)

    def __init__(self):
        super().__init__("kiros")

    def input_view(self, raw):
        rows = _rows(raw)
        start = None if rows is None else _last_prompt(rows)
        return "" if start is None else "\n".join(rows[start:])

    def observe(self, raw, binding, protocol=None):
        state, reason = _state(_rows(raw))
        return {
            "target": self.name,
            "ready": state == "ready",
            "state": state,
            "reason": reason,
            # After Return the working row replaces the prompt: the line was taken.
            "input_empty": state in {"ready", "working"},
            "ui_state": "prompt" if state != "unknown" else "unknown",
            "work_state": "working" if state == "working" else "unknown",
            "allowed_actions": ["insert", "submit"] if state == "ready" else [],
            "protocol_state": "not_bound",
        }

    def insertion_observed(self, raw, text, before, **options):
        old, new = _rows(before), _rows(raw)
        if old is None or new is None or not text or old[-1] != PROMPT:
            return False
        start = _last_prompt(new)
        if start is None or _WORKING.fullmatch(new[-1].strip()):
            return False
        # The row above the prompt is unchanged unless the screen scrolled.
        above = old[-2] if len(old) > 1 else None
        if above is not None and start > 0 and new[start - 1] != above:
            return False
        # Preserve internal spaces even when the last cell of a row is a space.
        screen, _ = display_text(raw)
        return "".join(screen.rstrip().split("\n")[start:]) == PROMPT_ROW + text

    def paste_source(self, text):
        # Match only the latest prompt. A substring in unrelated output
        # or a partial line followed by a working indicator is not an echo.
        return (
            "\nfunction observedPaste(before, after, columns) {"
            r"if(!/(?:^|\n)kiros>\s*$/.test(before))return false;"
            r"const rows=after.replace(/\r\n/g,'\n').trimEnd().split('\n');"
            r"let i=rows.length-1;while(i>=0&&!/^kiros>(?: |$)/.test(rows[i]))i--;"
            "if(i<0)return false;"
            "const tail=rows.slice(i);"
            "if(tail.length>1&&(!Number.isInteger(columns)||columns<20||columns>4096"
            r"||tail.slice(0,-1).some(row=>/^[ -~]*$/.test(row)&&row.length!==columns)))"
            "return false;"
            r"const line=tail.join('\n').replace(/\n/g,'');"
            f"return line==='kiros> '+{json.dumps(text)};"
            "}\n"
        )

    def allows_text(self, text, submit):
        return _plain_line(text)

    async def preflight_input(self, sessions, binding, text, before):
        if not _plain_line(text):
            from kirabridge.bridge_core.models import BridgeError

            raise BridgeError(
                "visible_input_single_line",
                "KirOS reads one plain line without a leading slash; no text was pasted",
            )


def _plain_line(text):
    # A leading slash would run a KirOS command, a newline would submit early.
    return bool(
        isinstance(text, str)
        and 0 < len(text) <= MAX_TEXT
        and _PLAIN.fullmatch(text)
        and text == text.strip()
        and not text.startswith("/")
    )
