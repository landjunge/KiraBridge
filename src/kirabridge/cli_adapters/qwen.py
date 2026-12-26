"""Qwen Code 0.28.6 Ink composer and visible literal-text verification."""

import json
import re
from typing import NamedTuple

from . import UnsupportedAdapter
from ._legacy_readiness import _DIALOG, STATUS_ROW, display_text, status_row
from .contract import Capabilities

_PLACEHOLDERS = {"  Type your request, or /usage", "  Type your message or @path/to/file"}
_TOP_RULE = re.compile(r"─{10,}(?: [^─\n]{1,140} ──)?")
_BOTTOM_RULE = re.compile(r"─{10,}")
_MODEL = re.compile(r"➜[ \t]+[^·\n]+·[ \t]+\S[^\n]*")
# Qwen Code 0.28.6 uses Enter to steer and Ctrl+Q for its separate queue.
_STEER = r"Enter to steer · Ctrl\+Q to queue"
_MODE = re.compile(
    rf"(?:{_STEER}|(?:{_STEER} +· +)?"
    r"(?:Auto[- ]mode|plan mode|auto-accept edits|⏸ ?(?:Ask permissions|Berechtigung anfragen)"
    r"|Planungsmodus|Änderungen automatisch akzeptieren|Auto-Modus)"
    r" *(?:\((?:Shift \+ )?Tab (?:to cycle|zum Wechseln)\)))",
    re.I,
)
# 0.29 embeds the mode in the bottom rule. Terminal.app can report
# different left margins for each row. Keep every character after "> ".
_INLINE_MODE = re.compile(r"─{10,} (" + _MODE.pattern + r") ──", re.I)
_BUSY = re.compile(r"\b(?:esc(?:ape)? to cancel|esc(?:ape)? zum abbrechen)\b|[⠀-⣿]", re.I)
_FOLDED = re.compile(r"\[Pasted Content \d+ chars\](?: #\d+)?")
_SINGLE_CELL_TEXT = re.compile(r"[ -~À-ÖØ-öø-ÿ\n]+")
_END_CURSOR = " \u200b"
_VIEWPORT_ROWS = 10


class Composer(NamedTuple):
    previous: list[str]
    field: tuple[str, ...]
    chrome: tuple[str, ...]
    view: str


def composer(text):
    lines = text.rstrip().split("\n")
    if len(lines) >= 4 and _MODEL.fullmatch(lines[-1].strip()):
        top, prompt, bottom, model = (line.lstrip(" ") for line in lines[-4:])
        mode = _INLINE_MODE.fullmatch(bottom)
        if (
            mode
            and len(top) == len(bottom)
            and _BOTTOM_RULE.fullmatch(top)
            and prompt.startswith("> ")
            and not _DIALOG.search(model)
        ):
            return Composer(
                lines[:-4], (prompt[2:],), (top, bottom, model, mode[1]), "\n".join(lines[-4:])
            )
    # Only skip diagnostics outside the bottom border. Identical indented
    # lines inside the field are literal continuations and must survive.
    chrome = []
    for pattern in (_MODE, _MODEL):
        while lines and (not lines[-1].strip() or status_row(lines[-1])):
            lines.pop()
        if not lines or not pattern.fullmatch(lines[-1].strip()):
            return None
        chrome.append(lines.pop())
    while lines and (not lines[-1].strip() or status_row(lines[-1])):
        lines.pop()
    if len(lines) < 3:
        return None
    lines.extend(reversed(chrome))
    end = len(lines) - 3
    if not _BOTTOM_RULE.fullmatch(lines[end].rstrip()):
        return None
    start = end - 1
    while start > 0 and (not lines[start] or lines[start].startswith("  ")):
        start -= 1
    if not lines[start].startswith("> ") or not _TOP_RULE.fullmatch(lines[start - 1].rstrip()):
        return None
    field = tuple(line[2:] for line in lines[start:end])
    chrome = (lines[start - 1], *lines[end:])
    return Composer(lines[: start - 1], field, chrome, "\n".join(lines[start - 1 :]))


def _empty(frame):
    # BaseTextInput prepends two placeholder spaces in addition to the "> " prefix.
    return len(frame.field) == 1 and frame.field[0].rstrip() in _PLACEHOLDERS


def _busy(frame, binding=None):
    # Only the live rows adjacent to the composer count. Transcript output
    # from an older turn is separated from the live area by viewport padding.
    end = len(frame.previous)
    while end and not frame.previous[end - 1].strip():
        end -= 1
    start = end
    while start and frame.previous[start - 1].strip():
        start -= 1
    block = "\n".join(frame.previous[start:end])
    configured = getattr(binding, "busy_pattern", "")
    return bool(
        re.match(_STEER, frame.chrome[-1].strip(), re.I)
        or _BUSY.search(block)
        or (configured and re.search(configured, block, re.I))
    )


def _wrappable_lines(text):
    """Use only input rows whose cell widths are known in Qwen's Ink text buffer."""
    if len(text) > 1000 or not _SINGLE_CELL_TEXT.fullmatch(text):
        return None
    lines = text.split("\n")
    if any(line != line.strip(" ") or "  " in line for line in lines):
        return None
    return lines


def _wrapped_rows(text, columns):
    if type(columns) is not int or not 20 <= columns <= 4096:
        return ()
    lines = _wrappable_lines(text)
    if lines is None:
        return ()
    # calculatePromptWidths in Qwen Code 0.28.6 reserves the frame and > prefix.
    width = columns * 9 // 10 - 6
    rows = []
    for line in lines:
        while len(line) > width:
            space = line.rfind(" ", 0, width)
            cut = space if space > 0 else width
            rows.append(line[:cut])
            line = line[cut:].removeprefix(" ")
        rows.append(line)
    # Only the last ten visual rows may be drawn. Never compare a visible suffix.
    return tuple(rows) if len(rows) <= _VIEWPORT_ROWS else ()


class QwenCodeAdapter(UnsupportedAdapter):
    capabilities = Capabilities(text=True, softwrap=True)

    def __init__(self):
        super().__init__("qwen")

    def input_view(self, raw):
        text, controls = display_text(raw)
        found = None if controls else composer(text)
        return found.view if found else ""

    def observe(self, raw, binding, protocol=None):
        text, controls = display_text(raw)
        found = None if controls else composer(text)
        empty = bool(found and _empty(found))
        if found is None:
            state = "unknown"
            reason = "unsupported_control_sequence" if controls else "prompt_not_found"
        elif _busy(found, binding):
            state, reason = "working", "visible_qwen_activity"
        elif not empty:
            state, reason = "input_not_empty", "existing_input_must_not_be_overwritten"
        else:
            state, reason = "ready", "current_empty_widget"
        return {
            "target": self.name,
            "ready": state == "ready",
            "state": state,
            "reason": reason,
            "input_empty": empty,
            "ui_state": "composer" if found else "unknown",
            "work_state": "working" if state == "working" else "unknown",
            "allowed_actions": ["insert", "submit"] if state == "ready" else [],
            "protocol_state": "not_bound",
        }

    def insertion_observed(self, raw, text, before, *, columns=None, **options):
        old, old_controls = display_text(before)
        new, new_controls = display_text(raw)
        if old_controls or new_controls or not text or _FOLDED.fullmatch(text):
            return False
        previous, current = composer(old), composer(new)
        if not (
            previous
            and current
            and _empty(previous)
            and current.chrome == previous.chrome
            and _busy(previous) == _busy(current)
            and not _empty(current)
        ):
            return False
        if "\n".join(current.field) == text:
            return True
        rows = (*current.field[:-1], current.field[-1].removesuffix(_END_CURSOR))
        if "\n".join(rows) == text:
            return True
        return len(current.chrome[1].rstrip()) == columns and rows == _wrapped_rows(text, columns)

    def paste_source(self, text):
        lines = _wrappable_lines(text)
        if lines is None:
            return None  # Retain the existing transport observation for exact-only payloads.
        return (
            "\nfunction observedPaste(before, after, columns) {"
            "if(before===after || !Number.isInteger(columns) || columns<20 || columns>4096)"
            " return false;"
            f"const logical={json.dumps(lines)}, cursor={json.dumps(_END_CURSOR)};"
            "const width=Math.floor(columns*9/10)-6, rows=[];"
            "for(let line of logical) {"
            " while(line.length>width) {"
            "  const space=line.lastIndexOf(' ',width-1), cut=space>0?space:width;"
            "  rows.push(line.slice(0,cut)); line=line.slice(cut).replace(/^ /,'');"
            " } rows.push(line);"
            "}"
            f"if(rows.length>{_VIEWPORT_ROWS}) return false;"
            r"const frame=after.replace(/[\r\n \t]+$/,'').split('\n');"
            r"const prior=before.replace(/[\r\n \t]+$/,'').split('\n');"
            f"const status=new RegExp({json.dumps('^' + STATUS_ROW + '$')},'i');"
            f"const modal=new RegExp({json.dumps(_DIALOG.pattern)},'im');"
            "for(const f of [prior,frame]) {"
            " const chrome=[];"
            " for(let i=0;i<3;i++){"
            "  while(f.length && (!f[f.length-1].trim() ||"
            "   (status.test(f[f.length-1].trim())&&!modal.test(f[f.length-1])))) f.pop();"
            "  if(!f.length)return false;"
            "  if(i<2)chrome.unshift(f.pop());"
            " } f.push(...chrome);"
            "}"
            "const end=frame.length-3, start=end-rows.length;"
            f"const top=new RegExp({json.dumps('^' + _TOP_RULE.pattern + '$')});"
            f"const model=new RegExp({json.dumps('^' + _MODEL.pattern + '$')});"
            f"const mode=new RegExp({json.dumps('^' + _MODE.pattern + '$')},'i');"
            "if(start<1 || !top.test(frame[start-1].trimEnd()) ||"
            " frame[end].trimEnd()!=='─'.repeat(columns) || !model.test(frame[end+1].trim()) ||"
            " !mode.test(frame[end+2].trim())) return false;"
            "if(frame[start-1]!==prior[prior.length-5] ||"
            r" frame.slice(end).join('\n')!==prior.slice(-3).join('\n')) return false;"
            "return rows.every((expected,index)=>{"
            " const prefix=index?'  ':'> ', row=frame[start+index];"
            " if(index && !expected && !row) return true;"
            " if(!row.startsWith(prefix)) return false;"
            " const literal=row.slice(2);"
            " return literal===expected || (index===rows.length-1 && literal===expected+cursor);"
            "});}\n"
        )

    def allows_text(self, text, submit):
        return True

    async def preflight_input(self, sessions, binding, text, before):
        # The Ink editor hides large pastes behind a character-count badge.
        # This representation does not establish the exact submitted payload.
        if len(text) > 1000 or text.count("\n") >= 10 or _FOLDED.fullmatch(text):
            from kirabridge.bridge_core.models import BridgeError

            raise BridgeError(
                "visible_input_geometry_ambiguous",
                "Qwen's paste badge cannot verify the exact payload; no text was pasted",
            )
