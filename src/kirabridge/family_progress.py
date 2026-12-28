"""Desktop order receipts. A remote task ID must never resolve against the Mac's audit."""

import asyncio
import os
import re
import stat
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError, State, digest
from kirabridge.filesystem_manager import PathScope
from kirabridge.observation_export import TASK_ID, export_configured_observations
from kirabridge.permissions import decision
from kirabridge.threaddesk_manager import ThreadDeskManager
from kirabridge.whiteboard_read import append_whiteboard, read_workplan_status


def _target(config):
    root = config.state_path
    folder = root / "family-link"
    with PathScope([str(root)]).directory(str(folder)) as parent:
        info = os.fstat(parent)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise BridgeError("unsafe_binding", "Private family directory required")
        fd = os.open("progress-thread", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise BridgeError("unsafe_binding", "Private thread binding required")
            raw = stream.read(15)
    if not re.fullmatch(rb"[a-f0-9]{12}\n?", raw):
        raise BridgeError("invalid_binding", "Expected one ThreadDesk thread ID")
    return raw.decode().strip()


def _board(config, host, member_id, cli, model, task_id, state, result):
    desk = config.threaddesk
    if not desk.enabled or desk.storage != "json":
        return {"status": "disabled"}
    try:
        thread = _target(config)
    except FileNotFoundError:
        return {"status": "unbound"}
    except BridgeError as exc:
        if exc.code == "not_found":
            return {"status": "unbound"}
        raise
    if not decision(config, "local", "threaddesk.manage")["automatic"]:
        return {"status": "not_permitted"}
    ThreadDeskManager(config).check_configuration()
    root = Path(desk.workspace)
    scope = PathScope([desk.workspace])
    # The OS account owning the private audit must also own the complete destination.
    for path in (root, root / "threads", root / "whiteboard", root / "whiteboard" / thread):
        with scope.directory(str(path)) as fd:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & (0o077 if path == root else 0o022):
                raise BridgeError("unsafe_workspace", "Private user workspace required")
    # Existing open board only. Never select the active thread or create a plan.
    read_workplan_status(desk.workspace, thread)
    text = f"{host} · {cli} · {model} · {member_id}\n{task_id} · {state}"
    has_result = state == "completed" and bool(result)
    if has_result:
        text += "\n" + result[:6000] + ("\n[gekürzt]" if len(result) > 6000 else "")
    receipt = append_whiteboard(
        desk.workspace,
        thread,
        actor="KiraBridge",
        actor_type="system",
        entry_type="result" if has_result else "system",
        content=text,
        # Completion can precede retrieval of the actual answer.
        external_key="family-" + digest([host, task_id, state, has_result]),
    )
    return {"status": "stored", **receipt}


def _observe(config, host, task_id):
    page = export_configured_observations(config, "local", task_ids=[task_id])
    return {
        "host": host,
        "status": "observed" if page["events"] else "no_events",
        "source_id": page["source_id"],
        "event_schema": page["event_schema"],
        "events": page["events"],
        "coverage": page["coverage"],
        "has_more": page["has_more"],
        "next_cursor": page["next_cursor"],
        "through_seq": page["through_seq"],
    }


async def publish(
    config,
    *,
    host: str,
    member_id: str,
    cli: str,
    model: str,
    task_id: str,
    state: str,
    result: str | None,
) -> dict:
    """Best effort, one attempt per sink. A reporting error never resubmits the order."""
    if (
        host not in ("mac", "server")
        or not isinstance(task_id, str)
        or not TASK_ID.fullmatch(task_id)
        or not isinstance(state, str)
        or state not in set(State)
        or not member_id
        or not cli
        or any(
            not isinstance(field, str) or len(field) > 256 or not field.isprintable()
            for field in (member_id, cli, model)
        )
        or (result is not None and not isinstance(result, str))
    ):
        return {"status": "invalid_order"}
    # RC91 cannot prove the remote user's binding. A matching local task ID, a
    # configured host or an owner-only file cannot provide that remote proof.
    blocked = {"status": "user_binding_required", "host": host}
    if host != "mac":
        return {"agent_authority": blocked, "threaddesk": blocked}
    try:
        # Validates the private database owner, task.read and the exact local principal.
        observation = await asyncio.to_thread(_observe, config, host, task_id)
    except BridgeError as exc:
        return {
            "agent_authority": {"status": "unavailable", "reason": exc.code},
            "threaddesk": blocked,
        }
    except Exception:
        return {"agent_authority": {"status": "unavailable"}, "threaddesk": blocked}
    try:
        desk = await asyncio.to_thread(
            _board, config, host, member_id, cli, model, task_id, state, result
        )
    except BridgeError as exc:
        desk = {"status": "unavailable", "reason": exc.code}
    except Exception:
        desk = {"status": "unavailable"}
    return {"agent_authority": observation, "threaddesk": desk}
