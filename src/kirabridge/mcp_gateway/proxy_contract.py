"""SDK-independent contract for the daemon's dynamic tool aliases."""

from copy import deepcopy

from kirabridge.bridge_core.models import BridgeError, digest

CARD_INSTRUCTIONS = (
    "For app cards first use appcard_select for the relevant card and functions. "
    "Send ONE appcard_batch with all steps, bind results and mark independent reads. "
    "Stop on uncertainty. "
)

PROXY_INSTRUCTIONS = (
    CARD_INSTRUCTIONS
    + "Find operations with tool_search. ChatGPT shell: terminal_control (terminal.visible) "
    "on an idle confirmed visible Mac shell or new owned Linux PTY. Never type in a "
    "busy/unconfirmed window or use a hidden fallback. Internal Codex/Grok and ThreadDesk "
    "are separate. Refresh tools/list and operation_catalog on connection, version or "
    "session changes, compare discovery.revision. Check permission_decision. Request local "
    "approval only if approval_required. Call known schemas directly. Batch independent "
    "reads via read_queries or read_query tool.batch, prefer structured results. Write once, "
    "observe pending task_id, never replay an uncertain request. No poll after completion. "
    "Terminal input: exact pane_id and expected_pid. session.input sends literal text. "
    "session_prompt needs expected_agent_pid. Read prompt_delivery. Use one keyboard_sequence "
    "for physical keys. Input and receipts do not prove execution. Keep completion_receive "
    "active, ack only after processing. No automatic chat wakeup. Use team tools for roles. "
    "Agent/CLI handoffs require assigned existing visible windows. No background fallback. "
    "Historical buffers never auto-release. Eve relays Daniel's dictation unchanged."
)


def dynamic_tool_name(name):
    """One "td_" namespace: ThreadDesk command tools already carry it (no td_td_*)."""
    # The original dashboard and the registry command take different envelopes.
    # Keep their routes stable even if a peer lists just one of the two.
    if name == "td_dashboard":
        return "td_command_dashboard"
    return name if name.startswith("td_") else "td_" + name


def dynamic_input_schema(item):
    """Mutation envelopes keep the peer schema intact and cannot collide with its fields."""
    if not item.get("requires_operation_id", False):
        return item["inputSchema"]
    schema = item["inputSchema"]
    if schema.get("$id") in (None, "", "#"):
        # Keep peer-root pointers rooted at the peer, not this host envelope.
        schema = deepcopy(schema)
        schema["$id"] = "urn:kirabridge:threaddesk-input:" + digest(schema)
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,128}$"},
            "arguments": schema,
        },
        "required": ["operation_id", "arguments"],
    }


def dynamic_call_arguments(item, arguments):
    if not item.get("requires_operation_id", False):
        return {"name": item["name"], "arguments": arguments}
    if (
        not isinstance(arguments, dict)
        or set(arguments) != {"operation_id", "arguments"}
        or not isinstance(arguments.get("arguments"), dict)
    ):
        raise BridgeError("invalid_arguments", "Use the advertised mutation envelope")
    return {"name": item["name"], **arguments}


async def read_dynamic_catalog(call_tool, *, alias=None):
    """Read the peer's optional aliases without holding any stale metadata."""
    try:
        result = await call_tool(
            "threaddesk_dynamic_catalog", {"alias": alias} if alias is not None else {}
        )
        if isinstance(result, dict):
            data, is_error = result.get("structuredContent"), result.get("isError", False)
        else:
            data, is_error = result.structuredContent, result.isError
    except Exception as exc:
        return {}, {
            "code": "threaddesk_catalog_failed",
            "message": f"ThreadDesk catalog read failed: {type(exc).__name__}",
        }
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        error = data["error"]
        return {}, {
            "code": str(error.get("code") or "threaddesk_catalog_failed"),
            "message": str(error.get("message") or "ThreadDesk catalog could not be read"),
            "diagnostic": data.get("diagnostic"),
        }
    if is_error or not isinstance(data, dict):
        return {}, {
            "code": "threaddesk_catalog_failed",
            "message": "ThreadDesk catalog could not be read",
        }
    entries = data.get("tools")
    if not isinstance(entries, list) or len(entries) > 256:
        return {}, {
            "code": "threaddesk_catalog_failed",
            "message": "ThreadDesk catalog was not usable",
        }
    names = {}
    conflicts = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        name, schema = item.get("name"), item.get("inputSchema")
        if (
            isinstance(name, str)
            and name.startswith(tuple("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"))
            and name.replace("_", "").replace("-", "").isalnum()
            and len(name) <= 64
            and isinstance(schema, dict)
        ):
            public = dynamic_tool_name(name)
            if public in names or public in conflicts:
                names.pop(public, None)
                conflicts.add(public)
                continue
            names[public] = item
    if conflicts and (alias is None or alias in conflicts):
        return names, {
            "code": "threaddesk_tool_conflict",
            "message": "Ambiguous ThreadDesk aliases: " + ", ".join(sorted(conflicts)),
        }
    return names, None


def dynamic_tool_definition(name, item):
    return {
        "name": name,
        "description": "ThreadDesk: " + (item.get("description") or ""),
        "inputSchema": dynamic_input_schema(item),
        "annotations": item.get(
            "annotations",
            {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        ),
    }


async def require_dynamic_tool(call_tool, name):
    discovered, problem = await read_dynamic_catalog(call_tool, alias=name)
    if problem:
        failure = BridgeError("threaddesk_catalog_unavailable", problem["message"])
        failure.diagnostic = {
            **(problem.get("diagnostic") or {}),
            "cause_code": problem["code"],
            "cause": problem["message"],
            "automatic_retry": False,
        }
        raise failure
    item = discovered.get(name)
    if item is None:
        raise BridgeError("threaddesk_tool_denied", "Dynamic tool is unavailable")
    return item


def is_order(name, arguments):
    return name == "appcard_batch" or (
        name == "action_request"
        and isinstance(arguments, dict)
        and arguments.get("finder_reads") is not None
    )
