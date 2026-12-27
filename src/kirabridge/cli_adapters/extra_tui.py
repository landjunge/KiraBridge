"""Gemini CLI Ink and GitHub Copilot CLI interactive text prompts.

Gemini 0.37.2 InputPrompt/handleFinalSubmit uses normal Enter for steering or
CLI-managed submission, depending on configuration. Copilot Enter steers;
Ctrl+Q queues. Do not select either CLI's explicit queue key or shell mode.
https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/steer-agents
https://github.com/github/copilot-cli/issues/2087
"""

import json
import re

from . import UnsupportedAdapter
from ._legacy_readiness import _DIALOG, STATUS_ROW, display_text
from .contract import Capabilities

# Shared Python/JXA grammar. A bare shell prompt never suffices. Require
# program-specific footer evidence and reject a newer unidentified interaction.
_RULE = r"[ ]*─{10,}[ ]*"
_FOOTER = {
    "gemini": r"[^\n]*(?:\bno sandbox\b|\bmacOS Seatbelt\b|\bgemini-\d)[^\n]*",
    "copilot": r"[ \t]*shift\+tab switch mode +· +ctrl\+q enqueue\b[^\n]*",
}
_PLACEHOLDER = {
    "gemini": "  Type your message or @path/to/file",
    "copilot": " Type @ to mention files, # for issues/PRs, / for commands, or ? for shortcuts",
}
_BUSY = re.compile(r"esc to (?:cancel|interrupt)|[⠀-⣿] ", re.I)


def _pattern(target):
    # Never match a prefix of a clipped multiline field. In the background
    # layout Gemini omits rules; require its characteristic indented prompt.
    footer = _FOOTER[target]
    if target == "copilot":
        frame = rf"{_RULE}\n[ ]*❯ ([^\n]*)\n{_RULE}"
    else:
        frame = (
            rf"(?:{_RULE}\n[ ]*│ > ([^\n]*) │ *\n{_RULE}"
            rf"|(?:{_RULE}\n)? +> ([^\n]*)(?:\n{_RULE})?)"
        )
    noise = rf"(?:[ \t]*(?:{STATUS_ROW})?\n)*"
    return rf"(?:^|\n)({frame})\n{noise}{footer}\n{noise}$"


def match_composer(target, text):
    tail = "\n".join(text.rstrip().split("\n")[-32:]) + "\n"
    return re.search(_pattern(target), tail, re.I)


def composer_field(target, raw):
    text, controls = display_text(raw)
    if controls:
        return None
    match = match_composer(target, text)
    if not match:
        return None
    block = re.split(r"\n[ \t]*\n", match.string[: match.start()].rstrip())[-1]
    if _DIALOG.search(block) or _DIALOG.search(match[0]):
        return None
    field = next(g for g in match.groups()[1:] if g is not None).rstrip(" ")
    return "" if field == _PLACEHOLDER[target] else field


def field_source(target):
    """Use the same anchored field, placeholder and modal rules before native input."""
    return (
        "function extraField(raw){"
        r"const clean=raw.replace(/\r\n/g,'\n').replace(/\x1b\[[0-9;:]*m/g,'')"
        r".replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g,'');"
        r"if(/[\x00-\x08\x0b-\x1f\x7f]/.test(clean))return null;"
        r"const tail=clean.trimEnd().split('\n').slice(-32).join('\n')+'\n';"
        f"const m=new RegExp({json.dumps(_pattern(target))},'i').exec(tail);"
        f"const modal=new RegExp({json.dumps(_DIALOG.pattern)},'im');"
        r"if(!m||modal.test(tail.slice(0,m.index).trimEnd().split(/\n[ \t]*\n/).pop())"
        r"||modal.test(m[0]))return null;"
        r"const value=m.slice(2).find(v=>v!==undefined).replace(/ +$/,'');"
        f"return value==={json.dumps(_PLACEHOLDER[target])}?'':value;}}"
    )


class ExtraTuiAdapter(UnsupportedAdapter):
    capabilities = Capabilities(text=True, separate_return=True, single_line=True)

    def input_view(self, raw):
        return composer_field(self.name, raw) or ""

    def observe(self, raw, binding, protocol=None):
        field = composer_field(self.name, raw)
        if field is None:
            # A login or trust dialog is not a request for another paste.
            # Only classify otherwise unrecognized frames, never authorize a key.
            tail = "\n".join(raw.rstrip().splitlines()[-24:])
            reason = "prompt_not_found"
            if "Do you trust the files in this folder?" in tail:
                reason = "cli_folder_trust_required"
            elif (
                self.name == "gemini"
                and "No authentication method selected." in tail
                and "Sign in with Google" in tail
            ) or (
                self.name == "copilot" and "Please use /login to sign in to use Copilot" in tail
            ):
                reason = "cli_sign_in_required"
            return {**super().observe(raw, binding), "reason": reason}
        busy = bool(_BUSY.search(raw.rstrip().split("\n\n")[-1]))
        state = "input_not_empty" if field else "working" if busy else "ready"
        return {
            "target": self.name,
            "state": state,
            "ready": state == "ready",
            "reason": {
                "input_not_empty": "existing_input_must_not_be_overwritten",
                "working": f"visible_{self.name}_activity",
                "ready": "current_empty_widget",
            }[state],
            "input_empty": not field,
            "ui_state": "composer",
            "work_state": "working" if busy else "unknown",
            "allowed_actions": ["insert", "return" if field else "submit"],
            "protocol_state": "not_bound",
        }

    def return_readiness(self, raw, binding, protocol=None):
        state = self.observe(raw, binding)
        return {**state, "ready": "return" in state["allowed_actions"]}

    def allows_text(self, text, submit):
        return (
            bool(text.strip())
            and not text.lstrip().startswith(("/", "!"))
            and all(c.isprintable() for c in text)
        )

    def insertion_observed(self, raw, text, before, **options):
        return (
            self.allows_text(text, True)
            and composer_field(self.name, before) == ""
            and composer_field(self.name, raw) == text
        )
