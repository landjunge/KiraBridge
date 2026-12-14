"""Private desktop reader. No Bridge startup, session registration or input lane."""

import asyncio
import json
import os
import stat
import sys
from pathlib import Path
from uuid import UUID

from kirabridge import paths
from kirabridge.bridge_core.config import NativeCodexBinding
from kirabridge.bridge_core.models import digest
from kirabridge.platform_adapters.codex_host import CodexHost, refused


def _private_json(path, limit):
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
        return json.loads(data)


def _selection(team):
    directory = paths.config_dir()
    saved = _private_json(directory / "kiros-workspace.json", 2**20)
    workspace = saved["workspace"]
    (selected,) = [t for t in workspace["teams"] if UUID(t["id"]) == team]
    if (
        saved["version"] != 1
        or UUID(workspace["selectedTeamID"]) != team
        or selected["layout"]["mode"] != "grid"
    ):
        raise refused()
    grant = _private_json(directory / f"kiros-original-{team}.json", 16384)
    if set(grant) != {"team_id", "cwd", "binding"} or UUID(grant["team_id"]) != team:
        raise refused()
    binding = NativeCodexBinding.model_validate(grant["binding"])
    cwd = Path(grant["cwd"])
    if (
        str(UUID(binding.thread_id)) != binding.thread_id
        or str(UUID(binding.session_id)) != binding.session_id
        or not cwd.is_absolute()
        or not cwd.is_dir()
        or cwd.resolve(strict=True) != cwd
    ):
        raise refused()
    return binding, str(cwd), digest([str(directory), grant])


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
            or set(item)
            - {
                "type",
                "id",
                "phase",
                "text",
                "role",
                "visibility",
                "private",
                "channel",
                "recipient",
                "memoryCitation",
            }
            or item.get("phase") not in ("commentary", "final_answer")
            or item.get("role", "assistant") != "assistant"
            or item.get("visibility", "public") != "public"
            or item.get("private", False) is not False
            or item.get("channel", "public") not in ("public", "commentary", "final")
            or item.get("recipient") is not None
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


async def original_frame(team, selection=None, *, host=None):
    """Offer one exact root first. Only the chosen generation can disclose a frame."""
    try:
        team = UUID(team)
        before = _selection(team)
        binding, cwd, token = before
        host = host or CodexHost()

        async def verify(rpc):
            thread = await host.read_bound_thread(rpc, binding, cwd=cwd)
            state = thread["status"]["type"]
            if state not in ("active", "idle"):
                raise refused()
            return state

        async with asyncio.timeout(10):
            async with host.connection(binding) as (rpc, generation):
                if not generation:
                    raise refused()
                key = digest([token, generation])
                if selection is not None and selection != key:
                    raise refused()
                state = await verify(rpc)
                if selection is not None:
                    if _selection(team) != before:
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
                if current != generation or await verify(rpc) != state:
                    raise refused()
        if _selection(team) != before:
            raise refused()
        return {
            "selection": key,
            "thread": binding.thread_id,
            "session": binding.session_id,
            "state": state,
            "lines": [] if selection is None else _public_lines(page, state),
        }
    except Exception:
        # Never pass a host error, file contents or unfiltered RPC data to the app.
        return {"state": "unknown"}


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit(2)
    print(json.dumps(asyncio.run(original_frame(*sys.argv[1:])), ensure_ascii=False))
