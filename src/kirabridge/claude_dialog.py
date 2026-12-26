"""One explicitly selected key on the captured Claude access or folder menu.

This never chooses an approval. Navigation and confirmation are separate requests,
scoped to the current native tab, agent, title, selected option and full observation.
"""

import asyncio
import re
from dataclasses import dataclass

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.cli_adapters._legacy_readiness import display_text

_FOOTER = "enter to confirm · esc to cancel"
_DENY = "Deny, and tell Claude what to do differently"
_ALLOW = re.compile(r"Allow for this session \([1-9][0-9]* apps?\)")
_FOLDER = "Trust this folder?"
_FOLDER_OPTIONS = ("No, exit", "Yes, I trust this folder")
_FOLDER_DETAILS = (
    "Files here can run code without asking.",
    "Learn more: https://code.claude.com/docs/en/permissions",
)
_TITLE = re.compile(r"Claude wants to use [^\n]{1,120}")


@dataclass(frozen=True)
class Dialog:
    title: str
    body: tuple[str, ...]
    options: tuple[str, ...]
    selected: int


def parse(raw: str) -> Dialog | None:
    text, unknown = display_text(raw)
    rows = [line.strip() for line in text.splitlines() if line.strip()]
    if unknown or len(rows) < 7 or rows[-1] != _FOOTER:
        return None
    headings = [i for i, row in enumerate(rows[:-3]) if row == _FOLDER or _TITLE.fullmatch(row)]
    if not headings:
        return None
    h = headings[-1]
    # The current prompt must be a complete trailing menu, not a quoted example.
    if h == 0 or not re.fullmatch(r"─{3,}", rows[h - 1]):
        return None
    body = tuple(rows[h + 1 : -3])
    choices = rows[-3:-1]
    selected = [i for i, row in enumerate(choices) if row.startswith("❯ ")]
    options = tuple(row.removeprefix("❯ ") for row in choices)
    if len(selected) != 1:
        return None
    if rows[h] == _FOLDER:
        # Keep the entire folder in the identity checked after navigation.
        if (
            len(body) != 3
            or not body[0].startswith("/")
            or body[1:] != _FOLDER_DETAILS
            or options != _FOLDER_OPTIONS
        ):
            return None
    elif not any(row.startswith("◉ ") for row in body) or not any(
        row.startswith("Claude works in these apps in the background") for row in body
    ):
        return None
    elif options[0] != _DENY or not _ALLOW.fullmatch(options[1]):
        return None
    return Dialog(rows[h], body, options, selected[0])


async def execute_dialog(bridge, task, args, binding, expected, running, progress):
    principal = task["principal"]
    dialog = parse(expected)
    if (
        dialog is None
        or dialog.title != args.expected_dialog_title
        or dialog.options[dialog.selected] != args.expected_dialog_option
    ):
        raise BridgeError(
            "visible_dialog_changed", "Exact visible Claude dialog and option required"
        )
    destination = dialog.selected + {"up": -1, "down": 1, "enter": 0}[args.key]
    if not 0 <= destination < len(dialog.options):
        raise BridgeError("visible_dialog_boundary", "No option in that direction")
    approved = bridge.tasks.input_policy.dispatch(principal, args, task["id"])
    await bridge.visible_handoffs.reconcile_target_reservations(
        principal, "claude", binding, explicit_return_task_id=task["id"], explicit_edit=False
    )
    evidence = {
        "evidence_type": "claude_dialog_key",
        "pane_id": args.pane_id,
        "agent_pid": args.expected_agent_pid,
        "key": args.key,
        "selected_option": args.expected_dialog_option,
        "terminal_input_attempted": True,
        "automatic_retry": False,
        "paste_event_sent": False,
    }
    result = await bridge.sessions.return_key(
        principal,
        approved,
        expected_screen=expected,
        before_transport=lambda: running(
            {**evidence, "return_sent": False, "navigation_key_sent": False}
        ),
    )
    await progress({**evidence, **result})
    bridge.tasks.input_policy.sent(principal, task["id"])
    if args.key == "enter":
        # A sent Return is not a permission grant, accepted task, or execution proof.
        return {
            **result,
            **evidence,
            "input_kind": "menu_confirmation",
            "execution_confirmed": False,
            "submitted": True,
            "scope": "explicit confirmation key only",
        }
    for _ in range(5):
        await asyncio.sleep(0.15)
        after = await bridge.visible_handoffs.check_target(principal, "claude", binding)
        current = parse(after["text"])
        if current == Dialog(dialog.title, dialog.body, dialog.options, destination):
            return {
                **result,
                **evidence,
                "input_kind": "navigation",
                "navigation_observed": True,
                "selected_option": current.options[destination],
                "submitted": False,
                "execution_confirmed": False,
            }
        if current != dialog:
            break
    raise UncertainExecution(
        "visible_navigation_unknown", "Dialog selection not verified; read again, do not repeat"
    )
