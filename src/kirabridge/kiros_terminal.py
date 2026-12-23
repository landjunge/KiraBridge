"""KiraBridge terminal operations for PTYs owned by the native KirOS workspace."""

import asyncio
import os
import stat

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.kiros_workspace import _host_registry
from kirabridge.process_lifecycle import process_generation
from kirabridge.session_identity import SESSION_ID

PREFIX = "kiros:"


def _registry():
    registry = _host_registry()
    if not registry or not hasattr(registry, "client_request"):
        raise BridgeError("session_unavailable", "KirOS session registry is unavailable")
    return registry


def _live(record):
    session = record.get("id")
    pid = record.get("pid")
    if (
        record.get("state") != "running"
        or record.get("owner") != "swift"
        or record.get("owner_confirmed") is not True
        or not isinstance(session, str)
        or not SESSION_ID.fullmatch(session)
        or record.get("bridge_session") != session
        or type(pid) is not int
        or pid <= 1
    ):
        return None
    generation = process_generation(pid)
    if not generation or record.get("generation") != (
        f"{generation['boot']}:{pid}:{generation['birth']}"
    ):
        return None
    return generation


def _list_records(registry):
    try:
        return registry.read_registry()
    except Exception as cause:
        raise BridgeError(
            "session_unavailable", "KirOS session registry could not be read"
        ) from cause


def _socket_available(registry, session):
    try:
        info = registry.socket_path(session).lstat()
    except OSError:
        return False
    return stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077


def catalog():
    registry = _registry()
    return [
        {
            "pane_id": PREFIX + row["id"],
            "session_id": row["id"],
            "expected_pid": row["pid"],
            "agent_pid": row["pid"],
            "generation": row["generation"],
            "cli": row["cli"],
            "workspace_id": row["team_id"],
            "member_id": row["member_id"],
            "transport": "kiros",
            "control_available": _socket_available(registry, row["id"]),
        }
        for row in _list_records(registry)
        if _live(row)
    ]


def _select(pane, pid):
    registry = _registry()
    session = pane.removeprefix(PREFIX)
    matches = [
        row
        for row in _list_records(registry)
        if row.get("id") == session and row.get("pid") == pid and _live(row)
    ]
    if len(matches) != 1:
        raise BridgeError(
            "session_selection_changed", "Current KirOS session could not be verified"
        )
    if not _socket_available(registry, session):
        raise BridgeError("session_unavailable", "KirOS terminal control is unavailable")
    return registry, matches[0]


def _request(registry, row, action, values, *, write=False):
    request = {
        "action": action,
        "session": row["id"],
        "expected_pid": row["pid"],
        "generation": row["generation"],
        **values,
    }
    try:
        response = registry.client_request(row["id"], request)
        if not isinstance(response, dict) or any(
            response.get(key) != request[key] for key in ("session", "expected_pid", "generation")
        ):
            raise ValueError("Unexpected KirOS response identity")
    except Exception as cause:
        if write:
            raise UncertainExecution(
                "kiros_input_unknown", "KirOS input outcome is unknown"
            ) from cause
        raise BridgeError("session_unavailable", "KirOS terminal could not be read") from cause
    if response.get("error"):
        code = response["error"]
        if code == "kiros_input_unknown":
            raise UncertainExecution(code, "KirOS input outcome is unknown")
        if code not in {
            "session_selection_changed",
            "session_busy",
            "visible_input_changed",
            "invalid_arguments",
            "session_unavailable",
        }:
            code = "session_unavailable"
        raise BridgeError(code, "KirOS terminal rejected the request")
    return response


async def read(pane, pid, max_bytes):
    registry, row = await asyncio.to_thread(_select, pane, pid)
    response = await asyncio.to_thread(_request, registry, row, "bridge.read", {"tail": max_bytes})
    if not isinstance(response.get("text"), str) or not isinstance(
        response.get("next_cursor"), str
    ):
        raise BridgeError("session_unavailable", "KirOS terminal returned an invalid read")
    return {
        **response,
        "pane_id": pane,
        "agent_pid": pid,
        "scope": "owned KirOS terminal output",
    }


async def model_status(
    bridge,
    principal,
    pane,
    pid,
    *,
    cli,
    expected_generation=None,
    expected_model=None,
):
    """Read priced choices from the exact live session picker."""
    from uuid import UUID

    from kirabridge.kiros_terminal_frame import inspect_worker_input
    from kirabridge.kiros_workspace import MODEL, member_models

    if not pane.startswith(PREFIX):
        raise BridgeError("invalid_arguments", "A KirOS pane is required")
    if expected_model is not None and (
        expected_generation is None or MODEL.fullmatch(expected_model) is None
    ):
        raise BridgeError(
            "invalid_arguments", "Model comparison requires a generation and exact model"
        )
    policy = bridge.security.principal(principal, "agent.inspect")
    if cli not in policy.agents:
        raise BridgeError("forbidden", "This CLI is not granted to this principal")
    bridge.security.principal(principal, "session.inspect")
    if bridge.security.authorize(principal, "session.read")["approval_required"]:
        raise BridgeError("approval_required", "Reading this terminal requires approval")
    _, row = await asyncio.to_thread(_select, pane, pid)
    if expected_generation is not None and row["generation"] != expected_generation:
        raise BridgeError("session_selection_changed", "Expected KirOS session generation changed")
    if row["cli"] != cli:
        return {"status": "unavailable"}
    try:
        team, member = UUID(row["team_id"]), UUID(row["member_id"])
    except (ValueError, TypeError):
        return {"status": "unavailable"}
    options = await member_models(
        cli,
        bridge.config,
        workspace_id=team,
        member_id=member,
        **({"live_picker": True} if cli == "opencode" else {}),
    )
    labels = options.get("native_model_labels")
    if not labels:
        return {"status": "unavailable"}
    frame = await bridge.terminal_queries.execute(
        principal,
        "session.read",
        {"pane_id": pane, "expected_pid": pid},
    )
    if frame.get("generation") != row["generation"]:
        raise BridgeError(
            "session_selection_changed", "Current KirOS session could not be verified"
        )
    observation = inspect_worker_input(
        cli,
        {
            "before": frame["text"],
            "observe_model_menu": "true",
            "opencode_model_highlight": frame.get("opencode_model_highlight"),
        },
    )
    priced = options.get("pricing", {})
    if not observation["confirmed"]:
        reasoning = observation.get("reasoning_menu", {})
        pending_model = labels.get(reasoning.get("model_label"))
        if pending_model is not None:
            return {
                "status": "reasoning_selection_required",
                "session": row["id"],
                "generation": row["generation"],
                "pending_model": pending_model,
                **(
                    {
                        "session_effort": reasoning["session_effort"],
                        "selection_cursor": frame["next_cursor"],
                    }
                    if reasoning.get("session_effort")
                    and priced.get(pending_model, {}).get("free") is True
                    else {}
                ),
            }
        footer = observation.get("current_model_footer", {})
        label = footer.get("label")
        model = labels.get(label, label)
        if model in priced:
            return {
                "status": "observed",
                "session": row["id"],
                "generation": row["generation"],
                "current_model": model,
                **(
                    {"credential_status": options.get("credential_status", "unverified")}
                    if cli == "claude"
                    else {}
                ),
                **({"current_effort": footer["effort"]} if footer.get("effort") else {}),
                **(
                    {"current_model_matches": model == expected_model}
                    if expected_model is not None
                    else {}
                ),
            }
        return {"status": "unavailable"}
    menu = observation["menu"]
    if cli == "opencode":
        choices = [
            {"row": index, "model": labels[label], "pricing": priced[labels[label]]}
            for index, label in enumerate(menu["labels"], 1)
            if label in labels and labels[label] in priced
        ]
        if not choices:
            return {"status": "unavailable"}
        current = labels.get(menu["current"])
        highlighted = labels.get(menu.get("highlighted"))
        return {
            "status": "observed",
            "session": row["id"],
            "generation": row["generation"],
            "current_model": current,
            "highlighted_model": highlighted,
            "choices": choices,
            **(
                {
                    "highlighted_row": menu["labels"].index(menu["highlighted"]) + 1,
                    "selection_cursor": frame["next_cursor"],
                }
                if menu.get("highlighted") and frame.get("model_picker_keys_available") is True
                else {}
            ),
            **(
                {
                    "current_model_matches": current == expected_model
                    if current is not None
                    else None
                }
                if expected_model is not None
                else {}
            ),
        }
    choices = [
        {"row": index, "model": labels[label], "pricing": priced[labels[label]]}
        for index, label in enumerate(menu["labels"], menu.get("first_row", 1))
        if label in labels and labels[label] in priced
    ]
    if not choices:
        return {"status": "unavailable"}
    current = next(
        (choice["model"] for choice in choices if choice["row"] == menu["current"]), None
    )
    return {
        "status": "observed",
        "session": row["id"],
        "generation": row["generation"],
        "current_model": current,
        "choices": choices,
        "highlighted_row": menu["highlighted"],
        **(
            {"credential_status": options.get("credential_status", "unverified")}
            if cli == "claude"
            else {"selection_cursor": frame["next_cursor"]}
        ),
        **(
            {"current_model_matches": current == expected_model if current is not None else None}
            if expected_model is not None
            else {}
        ),
    }


async def send(args, before_transport, *, config=None):
    registry, row = await asyncio.to_thread(_select, args.pane_id, args.expected_pid)
    if (
        args.intent not in {"literal", "codex_model", "opencode_model"}
        or args.key == "escape"
        or args.expected_agent_pid not in (None, args.expected_pid)
        or (args.text and any((ord(c) < 32 and c != "\n") or ord(c) == 127 for c in args.text))
    ):
        raise BridgeError("invalid_arguments", "KirOS terminal accepts text or a bound Return")
    model_label = None
    if args.intent in {"codex_model", "opencode_model"}:
        from uuid import UUID

        from kirabridge.kiros_workspace import member_models

        cli = args.intent.removesuffix("_model")
        if row["cli"] != cli or config is None:
            raise BridgeError(
                "invalid_arguments", "A live owned session of the selected CLI is required"
            )
        try:
            team, member = UUID(row["team_id"]), UUID(row["member_id"])
        except (ValueError, TypeError):
            raise BridgeError(
                "session_selection_changed", "Invalid KirOS session binding"
            ) from None
        options = await member_models(
            cli,
            config,
            workspace_id=team,
            member_id=member,
            **({"live_picker": True} if cli == "opencode" else {}),
        )
        price = options.get("pricing", {}).get(args.expected_model)
        labels = [
            label
            for label, model in options.get("native_model_labels", {}).items()
            if model == args.expected_model
        ]
        if len(labels) != 1 or not price or price.get("free") is not True:
            raise BridgeError("model_unavailable", "The exact free model could not be verified")
        if cli == "opencode":
            capability = await asyncio.to_thread(
                _request, registry, row, "bridge.model_capabilities", {}
            )
            if capability.get("model_picker_keys_available") is not True:
                raise BridgeError(
                    "model_unavailable", "This OpenCode session has no isolated model controls"
                )
        model_label = labels[0]
    args = await before_transport(row["cli"])
    values = {
        "text": args.text,
        "submit": args.submit,
        "key": args.key,
        "cursor": args.expected_cursor,
    }
    if model_label is not None:
        values["model_label"] = model_label
    if args.expected_effort is not None:
        values["model_effort"] = args.expected_effort
    # The native endpoint checks its PID and generation again at the actual write.
    response = await asyncio.to_thread(
        _request,
        registry,
        row,
        "bridge.input",
        values,
        write=True,
    )
    if (
        response.get("paste_event_sent") is not (args.key is None)
        or response.get("return_sent") is not args.submit
        or (args.key in {"up", "down"} and response.get("navigation_key_sent") != args.key)
        or (args.key == "session" and response.get("session_key_sent") is not True)
    ):
        raise UncertainExecution("kiros_input_unknown", "KirOS input receipt is incomplete")
    return {
        **response,
        "input_handed_to_transport": True,
        "submitted": args.submit,
        "agent_processed": False,
        "execution_confirmed": False,
    }
