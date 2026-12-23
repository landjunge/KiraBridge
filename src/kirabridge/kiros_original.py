"""Private desktop reader. No Bridge startup, session registration or input lane."""

import asyncio
import json
import os
import stat
import sys
import tomllib
from pathlib import Path
from uuid import UUID

from kirabridge import paths
from kirabridge.bridge_core.config import NativeCodexBinding
from kirabridge.bridge_core.models import digest
from kirabridge.platform_adapters.codex_host import CodexHost, refused


def _private_bytes(path, limit):
    parent = path.parent
    info = parent.stat()
    if parent != parent.resolve(strict=True) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise refused()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > limit
        ):
            raise refused()
        data = stream.read(limit + 1)
        after = os.fstat(fd)
        if len(data) != info.st_size or info.st_ctime_ns != after.st_ctime_ns:
            raise refused()
        return data


def _selection(team):
    directory = paths.config_dir()
    saved = json.loads(_private_bytes(directory / "kiros-workspace.json", 2**20))
    workspace = saved["workspace"]
    (selected,) = [t for t in workspace["teams"] if UUID(t["id"]) == team]
    if (
        saved["version"] != 1
        or UUID(workspace["selectedTeamID"]) != team
        or selected["layout"]["mode"] not in ("grid", "horizontal")
    ):
        raise refused()
    # Existing optional team pins take precedence. Never fall through an invalid
    # or inaccessible pin, including a dangling symlink, to a different root.
    pin = directory / f"kiros-original-{team}.json"
    try:
        pin.lstat()
    except FileNotFoundError:
        config = tomllib.loads(_private_bytes(directory / "config.toml", 2**20).decode())
        candidate = config["visible_handoffs"]["native_codex"]
        cwd = None
    else:
        grant = json.loads(_private_bytes(pin, 16384))
        if set(grant) != {"team_id", "cwd", "binding"} or UUID(grant["team_id"]) != team:
            raise refused()
        candidate = grant["binding"]
        path = Path(grant["cwd"])
        if not path.is_absolute() or not path.is_dir() or path.resolve(strict=True) != path:
            raise refused()
        cwd = str(path)
    binding = NativeCodexBinding.model_validate(candidate)
    if (
        str(UUID(binding.thread_id)) != binding.thread_id
        or str(UUID(binding.session_id)) != binding.session_id
    ):
        raise refused()
    token = digest([str(directory), str(team), selected["layout"]["mode"], candidate, cwd])
    return binding, cwd, token


# Codex 0.177.4 also sends lifecycle timestamps and nullable metadata.
# Recognize the envelope only. None of these fields belong in the public frame.
_NULL_ONLY = {"delivery", "moderation", "memoryCitation", "questions", "recipient"}
_TIMESTAMPS = {"startedAtMs", "completedAtMs"}
_MESSAGE_KEYS = (
    {
        "type",
        "id",
        "phase",
        "text",
        "role",
        "visibility",
        "private",
        "channel",
    }
    | _NULL_ONLY
    | _TIMESTAMPS
)


def _public_lines(page, state):
    turns = page["data"]
    if not isinstance(turns, list) or len(turns) != 1:
        raise refused()
    turn = turns[0]
    if (
        not isinstance(turn["id"], str)
        or not turn["id"].strip()
        or turn["status"] != {"active": "inProgress", "idle": "completed"}[state]
        or not isinstance(turn["items"], list)
    ):
        raise refused()
    lines = []
    for item in turn["items"]:
        if (
            item.get("type") != "agentMessage"
            or not _MESSAGE_KEYS.issuperset(item)
            or any(item.get(key) is not None for key in _NULL_ONLY)
            or any(
                type(item[key]) is not int or item[key] < 0
                for key in _TIMESTAMPS
                if item.get(key) is not None
            )
            or item.get("phase") not in ("commentary", "final_answer")
            or item.get("role", "assistant") != "assistant"
            or item.get("visibility", "public") != "public"
            or item.get("private", False) is not False
            or item.get("channel", "public") not in ("public", "commentary", "final")
        ):
            continue
        text = item["text"]
        if not isinstance(text, str) or any(
            not c.isprintable() and c not in "\n\r\t" for c in text
        ):
            raise refused()
        if text.strip():
            lines.append({"phase": item["phase"], "text": text[:2048]})
    return lines[-12:]


def _view_connector(uri, **options):
    # The latest turn includes tool output even though the view discards it.
    # Bound this reader separately from the input and delivery connections.
    from websockets.asyncio.client import connect

    return connect(uri, **{**options, "max_size": 8 * 1024 * 1024, "max_queue": 1})


async def original_frame(team, selection=None, cwd_hash=None, *, host=None):
    """Offer configured IDs without querying a thread. Only read an explicit choice."""
    try:
        team = UUID(team)
        before = _selection(team)
        binding, cwd, token = before
        host = host or CodexHost(connector=_view_connector)

        async def verify(rpc):
            thread = await host.read_bound_thread(rpc, binding, cwd=cwd)
            state = thread["status"]["type"]
            if state not in ("active", "idle"):
                raise refused()
            return state, digest(thread["cwd"])

        async with asyncio.timeout(10):
            async with host.connection(binding) as (rpc, generation):
                if not generation:
                    raise refused()
                key = digest([token, generation])
                frame = {
                    "selection": key,
                    "thread": binding.thread_id,
                    "session": binding.session_id,
                    "state": "candidate",
                    "lines": [],
                }
                if _selection(team) != before:
                    raise refused()
                if selection is None:
                    return frame
                if selection != key:
                    raise refused()
                state, directory = await verify(rpc)
                if (cwd_hash is not None and cwd_hash != directory) or _selection(team) != before:
                    raise refused()
                page = await rpc.call(
                    "thread/turns/list",
                    {
                        "threadId": binding.thread_id,
                        "itemsView": "full",
                        "limit": 1,
                        "sortDirection": "desc",
                    },
                )
            # Reopen through the peer verifier: the old socket can outlive a daemon swap.
            async with host.connection(binding) as (rpc, current):
                if current != generation or await verify(rpc) != (state, directory):
                    raise refused()
        if _selection(team) != before:
            raise refused()
        return {
            **frame,
            "state": state,
            "directory": directory,
            "lines": _public_lines(page, state),
        }
    except Exception:
        # Never pass a host error, file contents or unfiltered RPC data to the app.
        return {"state": "unknown"}


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3, 4):
        raise SystemExit(2)
    print(json.dumps(asyncio.run(original_frame(*sys.argv[1:])), ensure_ascii=False))
