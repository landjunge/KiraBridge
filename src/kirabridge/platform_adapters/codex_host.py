"""Bounded RPC to an assigned root on the existing pinned Codex Unix WebSocket.

No host start, discovery by title/CWD, terminal input or input retry. Assignment
is configuration authority; host responses prove its current local continuity.
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import socket
import stat
import struct
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from threading import Lock

from kirabridge import __version__
from kirabridge.bridge_core.models import BridgeError, UncertainExecution, digest

MAX_RESPONSE = 1048576
MAX_ANSWER_BYTES = 262144
_INPUT_GUARD = Lock()
_INPUT_TARGETS = set()
_PERSISTED_ROOT_RESUME_PROTOCOLS = frozenset({"0.171.0", "0.177.4", "0.178.0", "0.179.0"})
_INPUT_RECONNECT_RESUME_PROTOCOLS = frozenset({"0.178.0", "0.179.0"})


def refused(code="native_codex_binding_changed"):
    return BridgeError(code, "Assigned native Codex root could not be freshly verified")


def _private(path, kind, *, readable=False):
    before = path.lstat()
    if (
        not kind(before.st_mode)
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) & (0o022 if readable else 0o077)
    ):
        raise refused("native_codex_host_unverified")
    return before


def _socket(binding):
    """Verify the connected peer, not just a private-looking socket pathname."""
    if sys.platform != "darwin":
        raise refused("native_codex_host_unsupported")
    home = Path(binding.codex_home)
    if home != home.resolve(strict=True):
        raise refused("native_codex_host_unverified")
    _private(home, stat.S_ISDIR)
    registry = home / "app-server-daemon" / "daemon.pid"
    _private(registry.parent, stat.S_ISDIR)
    # Codex writes daemon.pid as 0644 inside its 0700 directory.
    record = _private(registry, stat.S_ISREG, readable=True)
    fd = os.open(registry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (
            record.st_dev,
            record.st_ino,
        ) or opened.st_size > 16384:
            raise refused("native_codex_host_unverified")
        saved = json.loads(stream.read(16385))
    pid = saved.get("pid")
    identity = saved.get("processIdentity", {})
    if type(pid) is not int or pid <= 0 or type(identity.get("startSeconds")) is not int:
        raise refused("native_codex_host_unverified")
    path = _host_socket_path(pid)
    before = _private(path, stat.S_ISSOCK)
    raw = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        raw.settimeout(3)
        raw.connect(str(path))
        # Darwin SOL_LOCAL / LOCAL_PEERPID. No user-controlled PID is trusted.
        peer_pid = struct.unpack("i", raw.getsockopt(0, 2, 4))[0]
        if peer_pid != pid:
            raise refused("native_codex_host_unverified")
        result = subprocess.run(
            ["/bin/ps", "-ww", "-p", str(pid), "-o", "uid=,lstart=,args="],
            capture_output=True,
            text=True,
            timeout=2,
            env={**os.environ, "LC_ALL": "C"},
            check=True,
        )
        fields = result.stdout.strip().split(None, 6)
        if len(fields) != 7:
            raise refused("native_codex_host_unverified")
        started = int(datetime.strptime(" ".join(fields[1:6]), "%a %b %d %H:%M:%S %Y").timestamp())
        if (
            int(fields[0]) != os.getuid()
            or started != identity["startSeconds"]
            or not _same_host_line(binding, _process_path(pid))
            or not fields[6].startswith(_process_path(pid) + " app-server ")
            or "--managed-daemon" not in fields[6].split()
            or "--listen unix://" not in fields[6]
        ):
            raise refused("native_codex_host_unverified")
        after = _private(path, stat.S_ISSOCK)
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
            raise refused("native_codex_host_unverified")
        raw.setblocking(False)
        generation = digest(
            {"process": identity, "socket_device": after.st_dev, "socket_inode": after.st_ino}
        )
        return raw, generation
    except BaseException:
        raw.close()
        raise


_RELEASE = re.compile(r"^(\d+)\.(\d+)\.(\d+)-([a-z0-9_]+-apple-darwin)$")


def _same_host_line(binding, actual):
    """Verify the pinned managed install with its version-specific compatibility rule.

    Never trusts a path outside CODEX_HOME/packages/app-server-daemon/releases/<v>/bin/codex.
    Only the established 0.169 line accepts patch updates. All other pins are exact.
    """
    if not binding.protocol_version.startswith("0.169."):
        return actual == binding.host_executable and _is_exact_pinned_release(
            binding, actual, binding.protocol_version
        )
    if actual == binding.host_executable:
        return True
    releases = Path(binding.codex_home) / "packages" / "app-server-daemon" / "releases"
    found, pinned = Path(actual), Path(binding.host_executable)
    try:
        if (
            found != found.resolve(strict=True)
            or found.name != "codex"
            or found.parent.name != "bin"
        ):
            return False
        a, b = found.parent.parent, pinned.parent.parent
        if a.parent != releases or b.parent != releases:
            return False
        left, right = _RELEASE.match(a.name), _RELEASE.match(b.name)
    except OSError:
        return False
    return bool(left and right and left.group(1, 2, 4) == right.group(1, 2, 4))


def _is_exact_pinned_release(binding, path, version):
    candidate = Path(path)
    releases = Path(binding.codex_home) / "packages" / "app-server-daemon" / "releases"
    try:
        if (
            candidate != candidate.resolve(strict=True)
            or candidate.name != "codex"
            or candidate.parent.name != "bin"
            or candidate.parent.parent.parent != releases
        ):
            return False
        match = _RELEASE.match(candidate.parent.parent.name)
    except OSError:
        return False
    expected = tuple(version.split("."))
    return bool(match and match.group(1, 2, 3) == expected)


def _process_path(pid):
    # BSD ps truncates nonfinal comm columns; proc_pidpath is the OS image path.
    libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    buffer = ctypes.create_string_buffer(4096)
    count = libproc.proc_pidpath(pid, buffer, len(buffer))
    if count <= 0:
        raise refused("native_codex_host_unverified")
    return os.fsdecode(buffer.value)


def _host_socket_path(pid):
    """The current registered host's unique private socket, including after moves.

    Never scan other Codex processes or choose a thread by a terminal's readiness.
    Connected descriptors can repeat the listener pathname, so dedupe paths first.
    """
    result = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-U", "-Fpn"],
        capture_output=True,
        text=True,
        timeout=2,
        check=True,
    )
    if len(result.stdout.encode()) > 16384:
        raise refused("native_codex_host_unverified")
    lines = result.stdout.splitlines()
    if not lines or lines[0] != f"p{pid}" or any(line.startswith("p") for line in lines[1:]):
        raise refused("native_codex_host_unverified")
    candidates = set()
    for line in lines[1:]:
        if not line.startswith("n/") or len(line) > 4097:
            continue
        path = Path(line[1:])
        try:
            if path != path.resolve(strict=True):
                continue
            _private(path.parent, stat.S_ISDIR)
            _private(path, stat.S_ISSOCK)
        except (OSError, BridgeError):
            continue
        candidates.add(path)
    if len(candidates) != 1:
        raise refused("native_codex_host_unverified")
    return candidates.pop()


class CodexHost:
    def __init__(self, *, socket_factory=None, connector=None):
        self.socket_factory = socket_factory or _socket
        self.connector = connector

    @asynccontextmanager
    async def connection(self, binding):
        # A timeout of the metadata observation cannot turn into an input retry.
        raw = None
        observation = asyncio.create_task(asyncio.to_thread(self.socket_factory, binding))
        try:
            try:
                raw, generation = await asyncio.shield(observation)
            except asyncio.CancelledError:
                # Metadata IO may still finish in its worker thread; close only
                # that observation's socket when it does, without opening RPC.
                observation.add_done_callback(_close_observed_socket)
                raise
            from websockets.asyncio.client import connect

            connector = self.connector or connect
            async with connector(
                "ws://localhost/",
                sock=raw,
                open_timeout=3,
                close_timeout=1,
                max_size=MAX_RESPONSE,
                ping_interval=None,
            ) as ws:
                rpc = _RPC(ws)
                initialized = await rpc.call(
                    "initialize",
                    {
                        "clientInfo": {"name": "kirabridge", "version": __version__},
                        "capabilities": {"experimentalApi": True},
                    },
                )
                agent = re.match(
                    r"^codex-tui/(\d+)\.(\d+)\.(\d+) ", initialized.get("userAgent", "")
                )
                wanted = binding.protocol_version.split(".")[:2]
                if (
                    initialized.get("codexHome") != binding.codex_home
                    or agent is None
                    or list(agent.groups()[:2]) != wanted
                    or not binding.protocol_version.startswith("0.169.")
                    and ".".join(agent.groups()) != binding.protocol_version
                ):
                    raise refused("native_codex_host_unverified")
                await ws.send(json.dumps({"method": "initialized", "params": {}}))
                yield rpc, generation
        except BridgeError:
            raise
        except Exception as error:
            raise refused("native_codex_host_unavailable") from error
        finally:
            if raw is not None:
                raw.close()

    @asynccontextmanager
    async def input_connection(self, binding):
        target = (binding.codex_home, binding.thread_id, binding.session_id)
        with _INPUT_GUARD:
            if target in _INPUT_TARGETS:
                raise refused("native_codex_target_busy")
            _INPUT_TARGETS.add(target)
        try:
            async with self.connection(binding) as connection:
                yield connection
        finally:
            with _INPUT_GUARD:
                _INPUT_TARGETS.remove(target)

    async def read_bound_thread(self, rpc, binding, *, cwd=None):
        result = await rpc.call(
            "thread/read", {"threadId": binding.thread_id, "includeTurns": False}
        )
        thread = result.get("thread", {})
        self._verify_thread(thread, binding, cwd)
        return thread

    @staticmethod
    def _verify_thread(thread, binding, cwd):
        thread_cwd = thread.get("cwd") if isinstance(thread, dict) else None
        if (
            not isinstance(thread, dict)
            or thread.get("id") != binding.thread_id
            or thread.get("sessionId") != binding.session_id
            or thread.get("source") != binding.source
            or "parentThreadId" not in thread
            or "attachedToThreadId" not in thread
            or thread.get("parentThreadId") is not None
            or thread.get("attachedToThreadId") is not None
            or (
                not isinstance(thread_cwd, str)
                or not Path(thread_cwd).is_absolute()
                or cwd is not None
                and Path(thread_cwd).resolve() != Path(cwd)
            )
        ):
            raise refused()

    async def observe(
        self, rpc, generation, binding, *, cwd=None, resume=False, after_turn_id=None
    ):
        thread = await self.read_bound_thread(rpc, binding, cwd=cwd)
        thread_cwd = str(Path(thread["cwd"]).resolve())
        status = thread.get("status", {})
        if not isinstance(status, dict):
            raise refused("native_codex_target_not_ready")
        if (
            resume
            and binding.protocol_version in _PERSISTED_ROOT_RESUME_PROTOCOLS
            and status.get("type") == "notLoaded"
            and thread.get("ephemeral") is False
        ):
            # Restore from Codex's own persisted history. Do not supply a path,
            # alternate history, or overrides that could change the resumed thread.
            restored = await rpc.call(
                "thread/resume", {"threadId": binding.thread_id, "excludeTurns": True}
            )
            restored_thread = restored.get("thread")
            self._verify_thread(restored_thread, binding, thread_cwd)
            if restored_thread.get("ephemeral") is not False:
                raise refused("native_codex_target_not_ready")
            thread = await self.read_bound_thread(rpc, binding, cwd=thread_cwd)
            if thread.get("ephemeral") is not False:
                raise refused("native_codex_target_not_ready")
            status = thread.get("status", {})
        if thread.get("canAcceptDirectInput") is not True:
            raise refused("native_codex_target_not_ready")
        if not isinstance(status, dict):
            raise refused("native_codex_target_not_ready")
        if status.get("type") not in {"active", "idle"} or status.get("activeFlags"):
            raise refused("native_codex_target_not_ready")
        if status["type"] == "active" and status.get("activeFlags") != []:
            raise refused("native_codex_target_not_ready")
        turns = await rpc.call(
            "thread/turns/list",
            {
                "threadId": binding.thread_id,
                "limit": 1,
                "sortDirection": "desc",
                "itemsView": "summary",
            },
        )
        rows = turns.get("data")
        if not isinstance(rows, list) or len(rows) > 1:
            raise refused("native_codex_target_not_ready")
        if rows and not isinstance(rows[0], dict):
            raise refused("native_codex_target_not_ready")
        if after_turn_id is not None and (
            status["type"] != "idle"
            or not rows
            or rows[0].get("id") != after_turn_id
            or rows[0].get("status") != "completed"
        ):
            raise refused("native_codex_target_changed")
        active = rows[0] if rows and rows[0].get("status") == "inProgress" else None
        if (status["type"] == "active") != bool(active):
            raise refused("native_codex_target_not_ready")
        if active is not None and (not isinstance(active.get("id"), str) or not active["id"]):
            raise refused("native_codex_target_not_ready")
        return {
            "binding_sha256": digest(binding.model_dump()),
            "host_generation": generation,
            "thread_id": binding.thread_id,
            "session_id": binding.session_id,
            "thread_cwd": thread_cwd,
            "expected_turn_id": active["id"] if active else None,
            "operation": "turn/steer" if active else "turn/start",
        }

    async def prepare(self, binding):
        async with self.connection(binding) as (rpc, generation):
            return await self.observe(rpc, generation, binding, resume=True)

    async def deliver(
        self,
        binding,
        prepared,
        message_id,
        body,
        before_send,
        *,
        output_schema=None,
        after_turn_id=None,
        before_observe=None,
    ):
        async with self.input_connection(binding) as (rpc, generation):
            if after_turn_id is not None and generation != prepared.get("host_generation"):
                raise refused("native_codex_target_changed")
            if before_observe is not None:
                await before_observe()
            # A root can unload after the separate prepare socket closes.
            # Reopen only the exact persisted binding on this fresh, identity-
            # verified input connection, then compare the full prepared state
            # before any turn input. This never starts a thread or replays input.
            current = await self.observe(
                rpc,
                generation,
                binding,
                resume=binding.protocol_version in _INPUT_RECONNECT_RESUME_PROTOCOLS,
                after_turn_id=after_turn_id,
            )
            # A host restart may refresh physical generation; a different turn
            # never changes a claimed steering attempt into another operation.
            for key in (
                "binding_sha256",
                "thread_id",
                "session_id",
                "thread_cwd",
                "operation",
                "expected_turn_id",
            ):
                if current[key] != prepared[key]:
                    raise refused("native_codex_target_changed")
            params = {
                "threadId": binding.thread_id,
                "clientUserMessageId": (
                    f"{message_id}:{prepared['work_event_seq']}"
                    if "work_event_seq" in prepared
                    else message_id
                ),
                "input": [{"type": "text", "text": body, "text_elements": []}],
            }
            if current["expected_turn_id"] is not None:
                params["expectedTurnId"] = current["expected_turn_id"]
            if output_schema is not None and current["operation"] == "turn/start":
                params["outputSchema"] = output_schema
            await before_send(current)
            try:
                result = await rpc.call(current["operation"], params)
                turn_id = (
                    result.get("turnId")
                    if current["operation"] == "turn/steer"
                    else result.get("turn", {}).get("id")
                )
                if (
                    not isinstance(turn_id, str)
                    or not turn_id
                    or current["expected_turn_id"] is not None
                    and turn_id != current["expected_turn_id"]
                    or after_turn_id is not None
                    and turn_id == after_turn_id
                ):
                    raise ValueError("native turn response mismatch")
            except BaseException as error:
                # Includes cancellation and explicit rejection. Reconciliation
                # owns the original attempt; a new key never permits a replay.
                raise UncertainExecution(
                    "native_codex_delivery_unknown", "Reconcile the original native Codex attempt"
                ) from error
            return {
                **current,
                "turn_id": turn_id,
                "accepted_at": time.time(),
                "native_input_attempted": True,
                "terminal_input_attempted": False,
                "completion_scope": "native_input_delivery",
                "agent_confirmed": False,
                "agent_work_completion_verified": False,
                "request_reply_satisfied": False,
                "automatic_retry": False,
            }

    async def wait_reply(
        self,
        binding,
        turn_id,
        body,
        timeout,
        *,
        cwd=None,
        host_generation=None,
        return_generation=False,
    ):
        """Observe the exact submitted turn and return its unambiguous final text."""
        async with asyncio.timeout(timeout):
            async with self.connection(binding) as (rpc, generation):
                if host_generation is not None and generation != host_generation:
                    raise refused("native_codex_target_changed")
                await self.read_bound_thread(rpc, binding, cwd=cwd)
                while True:
                    turn = await _reply_turn(rpc, binding.thread_id, turn_id)
                    if turn is not None and turn.get("status") != "inProgress":
                        text = _verified_answer(turn, body)
                        return (text, generation) if return_generation else text
                    await asyncio.sleep(1)

    async def wait_armed_reply(self, rpc, binding, turn_id, check_authority):
        """Observe only the newest armed turn on the connection that verified it."""
        while True:
            check_authority()
            turns = await rpc.call(
                "thread/turns/list",
                {
                    "threadId": binding.thread_id,
                    "limit": 1,
                    "sortDirection": "desc",
                    "itemsView": "full",
                },
            )
            rows = turns.get("data")
            if (
                not isinstance(rows, list)
                or len(rows) != 1
                or not isinstance(rows[0], dict)
                or rows[0].get("id") != turn_id
            ):
                raise refused("native_codex_target_changed")
            if rows[0].get("status") != "inProgress":
                return _verified_answer(rows[0], None)
            await asyncio.sleep(1)


async def _reply_turn(rpc, thread_id, turn_id):
    """Keep the eight-turn search bound without aggregating large transcripts."""
    params = {"threadId": thread_id, "limit": 1, "sortDirection": "desc", "itemsView": "full"}
    seen = set()
    for _ in range(8):
        page = await rpc.call("thread/turns/list", params.copy())
        rows = page.get("data")
        if not isinstance(rows, list) or len(rows) > 1 or (rows and not isinstance(rows[0], dict)):
            raise refused("native_codex_turn_unverified")
        if not rows:
            return None
        if rows[0].get("id") == turn_id:
            return rows[0]
        cursor = page.get("nextCursor")
        if not cursor:
            return None
        if not isinstance(cursor, str) or cursor in seen:
            raise refused("native_codex_turn_unverified")
        seen.add(cursor)
        params["cursor"] = cursor
    return None


def _verified_answer(turn, body):
    items = turn.get("items", [])
    if isinstance(items, list) and all(isinstance(item, dict) for item in items):
        users = [index for index, item in enumerate(items) if item.get("type") == "userMessage"]
        finals = [
            index
            for index, item in enumerate(items)
            if item.get("type") == "agentMessage" and item.get("phase") == "final_answer"
        ]
        if turn.get("status") == "completed" and len(users) == len(finals) == 1:
            content = items[users[0]].get("content")
            text = items[finals[0]].get("text")
            if (
                users[0] < finals[0]
                and isinstance(content, list)
                and len(content) == 1
                and isinstance(content[0], dict)
                and content[0].get("type") == "text"
                and (
                    content[0].get("text") == body
                    if body is not None
                    else isinstance(content[0].get("text"), str) and content[0]["text"].strip()
                )
                and not content[0].get("text_elements")
                and isinstance(text, str)
                and text.strip()
                and len(text.encode("utf-8")) <= MAX_ANSWER_BYTES
            ):
                return text
    raise UncertainExecution(
        "native_codex_turn_unverified", "The native turn has no exact verified answer"
    )


class _RPC:
    def __init__(self, ws):
        self.ws, self.counter = ws, 0

    async def call(self, method, params):
        self.counter += 1
        identifier = self.counter
        # Loading persisted history on a cold host can exceed the normal RPC
        # budget. Wait on this single resume, leaving input deadlines unchanged.
        async with asyncio.timeout(15 if method == "thread/resume" else 3):
            await self.ws.send(json.dumps({"id": identifier, "method": method, "params": params}))
            for _ in range(64):
                response = json.loads(await self.ws.recv())
                if not isinstance(response, dict) or "method" in response:
                    continue  # Never answer approvals or invoke server-requested tools.
                if response.get("id") != identifier:
                    continue
                if response.get("error") or not isinstance(response.get("result"), dict):
                    raise refused("native_codex_rpc_rejected")
                return response["result"]
        raise refused("native_codex_host_unavailable")


def _close_observed_socket(task):
    try:
        raw, _ = task.result()
    except BaseException:
        return
    raw.close()
