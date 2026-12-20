"""Route explicit input intent without owning approvals, native IO or retries."""

from kirabridge.bridge_core.models import BridgeError
from kirabridge.cli_adapters.editing import same_field
from kirabridge.slash_commands import command_name


def check_input_cursor(bridge, principal, args, target, raw, edit):
    if not args.expected_cursor:
        return
    bridge.security.principal(principal, "session.inspect")
    captured = bridge.outputs.captured_input_view(
        principal, args.pane_id, args.expected_pid, args.expected_cursor
    )
    if raw != captured and not same_field(target, captured, edit):
        raise BridgeError("visible_input_changed", "CLI field changed since session.read")


def input_kind(args):
    if args.intent == "interim":
        return "interim_message"
    if args.key is not None:
        return "observed_return"
    return "slash_command" if command_name(args.text) is not None else "literal_text"


async def execute(bridge, task, args, target, binding, running, progress):
    kind = input_kind(args)
    if kind == "interim_message" and target == "codex":
        from kirabridge.interim_message import execute as interim_execute

        result = await interim_execute(
            bridge, task, args, target, binding, running, progress, explicit_edit=True
        )
    elif kind == "observed_return":
        from kirabridge.session_return import execute as return_execute

        result = await return_execute(bridge, task, args, running, progress)
    elif kind == "slash_command":
        from kirabridge.slash_commands import execute as slash_execute

        result = await slash_execute(bridge, task, args, target, binding, running, progress)
    else:
        from kirabridge.literal_session_input import execute as literal_execute

        result = await literal_execute(bridge, task, args, target, binding, running, progress)
    return {**result, "input_kind": result.get("input_kind", kind)}
