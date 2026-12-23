"""Reliability layer for ETC Eos OSC: one connection, own user, ordered replies.

Behaviour verified live against ETCnomad 3.3.11.29 (2026-12-17):

* A new connection first receives a burst of current state, including the *previous*
  command line of every user. Replies are only trusted after a ping barrier.
* ``/eos/user`` with int argument ``N`` switches the user of this connection only and
  is acknowledged by ``/eos/out/user [N]``; other connections and the operator's user
  are unaffected.
* Get replies arrive in send order, so a ping after a get is a complete barrier.
* Command-line feedback ``/eos/out/user/<N>/cmd = <text>, <error>`` arrives
  asynchronously, *after* a directly following ping echo. A command is complete when
  that feedback ends with ``#`` (executed) or carries ``error = 1``.
* ``/list/<offset>/<count>`` in a reply address splits one record's arguments: the
  offset of the first argument in this packet and the total argument count.
"""

from __future__ import annotations

import asyncio
import itertools
import os
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

from kirabridge.etc_control import OSCMessage, SlipStreamDecoder, encode

HOST, PORT = "127.0.0.1", 3037
DEFAULT_USER = 90
_LIST_SUFFIX = re.compile(r"^(?P<base>.+)/list/(?P<offset>\d+)/(?P<count>\d+)$")
_tokens = itertools.count(1)

Connector = Callable[[], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]


def configured_user() -> int:
    """KiraBridge's own Eos user; never the background user 0."""
    raw = os.environ.get("KIRABRIDGE_ETC_USER", "").strip()
    if not raw:
        return DEFAULT_USER
    if not raw.isdigit() or not 1 <= int(raw) <= 999:
        raise ValueError("KIRABRIDGE_ETC_USER must be an Eos user number from 1 to 999")
    return int(raw)


async def _open_local() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection(HOST, PORT)


@dataclass(frozen=True)
class CommandFeedback:
    text: str
    error: bool


@dataclass(frozen=True)
class ListRecord:
    address: str
    arguments: tuple[object, ...]
    complete: bool


def assemble_lists(messages: Iterable[OSCMessage]) -> dict[str, ListRecord]:
    """Join ``…/list/<offset>/<count>`` packets into one record per base address.

    A record is complete only when its packets cover argument offsets 0..count-1
    contiguously, without gaps, overlaps or disagreeing counts.
    """
    parts: dict[str, list[tuple[int, int, tuple[object, ...]]]] = {}
    for message in messages:
        match = _LIST_SUFFIX.match(message.address)
        if match:
            parts.setdefault(match["base"], []).append(
                (int(match["offset"]), int(match["count"]), message.arguments)
            )
    records = {}
    for base, chunks in parts.items():
        chunks.sort(key=lambda chunk: chunk[0])
        counts = {chunk[1] for chunk in chunks}
        arguments: list[object] = []
        complete = len(counts) == 1
        for offset, _count, args in chunks:
            if offset != len(arguments):
                complete = False
                break
            arguments.extend(args)
        complete = complete and len(arguments) == counts.pop()
        records[base] = ListRecord(base, tuple(arguments), complete)
    return records


class EosSession:
    """One OSC connection to local Eos acting as KiraBridge's own user.

    Every exchange ends with a ping barrier, so replies cannot come from an earlier
    connection state. A show-name push that differs from ``expected_show`` or a
    console lock aborts every later step.
    """

    def __init__(
        self,
        expected_show: str,
        *,
        user: int | None = None,
        timeout: float = 2.0,
        connect: Connector | None = None,
    ) -> None:
        if not expected_show or len(expected_show) > 160:
            raise ValueError("provide the exact current show name")
        if not 0.1 <= timeout <= 10:
            raise ValueError("invalid OSC timeout")
        self.expected_show = expected_show
        self.user = configured_user() if user is None else user
        if isinstance(self.user, bool) or not 1 <= self.user <= 999:
            raise ValueError("Eos user must be between 1 and 999")
        self.timeout = timeout
        self._connect = connect or _open_local
        self._log: list[OSCMessage] = []
        self._arrived = asyncio.Event()
        self._reader_task: asyncio.Task | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader_error: BaseException | None = None
        self.show: str | None = None
        self.locked: bool | None = None
        self.console_user: int | None = None
        self.notifications: list[OSCMessage] = []

    async def __aenter__(self) -> EosSession:
        reader, self._writer = await asyncio.wait_for(self._connect(), self.timeout)
        self._reader_task = asyncio.create_task(self._read_loop(reader))
        try:
            await self.barrier()
            self.console_user = self._last_int("/eos/out/user")
            if self.console_user == self.user:
                raise ValueError(
                    f"Eos user {self.user} is the console's own OSC user; "
                    "set KIRABRIDGE_ETC_USER to a separate user"
                )
            self._guard()
            start = len(self._log)
            await self._send(OSCMessage("/eos/user", (self.user,)))
            await self.barrier()
            if not any(
                m.address == "/eos/out/user" and m.arguments == (self.user,)
                for m in self._log[start:]
            ):
                raise ConnectionError(f"Eos did not confirm OSC user {self.user}")
            await self._send(OSCMessage("/eos/subscribe", (1,)))
            await self.barrier()
            self._guard()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._reader_task is not None:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except (asyncio.CancelledError, Exception):
                pass
            self._reader_task = None
        if self._writer is not None:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except (OSError, ConnectionError):
                pass
            self._writer = None

    async def _read_loop(self, reader: asyncio.StreamReader) -> None:
        decoder = SlipStreamDecoder()
        try:
            while chunk := await reader.read(8192):
                for message in decoder.feed(chunk):
                    self._observe(message)
                    self._log.append(message)
                self._arrived.set()
        except (OSError, ValueError) as exc:
            self._reader_error = exc
        finally:
            self._reader_error = self._reader_error or ConnectionError("Eos closed the connection")
            self._arrived.set()

    def _observe(self, message: OSCMessage) -> None:
        if message.address == "/eos/out/show/name" and message.arguments:
            self.show = str(message.arguments[0])
        elif message.address == "/eos/out/event/locked" and message.arguments:
            self.locked = message.arguments[0] not in (0, 0.0, False)
        elif message.address.startswith("/eos/out/notify/"):
            self.notifications.append(message)

    def _last_int(self, address: str) -> int | None:
        for message in reversed(self._log):
            if message.address == address and message.arguments:
                value = message.arguments[0]
                if isinstance(value, int) and not isinstance(value, bool):
                    return value
        return None

    def _guard(self) -> None:
        if self.show != self.expected_show:
            raise ValueError("ETC show changed; inspect etc_status and retry deliberately")
        if self.locked:
            raise ValueError("Eos is locked; refusing to send commands")

    async def _send(self, *messages: OSCMessage) -> None:
        if self._writer is None:
            raise ConnectionError("Eos session is closed")
        self._writer.write(b"".join(encode(message) for message in messages))
        await self._writer.drain()

    async def _wait_for(self, start: int, accept: Callable[[OSCMessage], bool]) -> int:
        """Return the log index of the first accepted message at or after ``start``."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout
        position = start
        while True:
            # Clear before scanning so an arrival during the scan still wakes the wait.
            self._arrived.clear()
            for index in range(position, len(self._log)):
                if accept(self._log[index]):
                    return index
            position = len(self._log)
            if self._reader_error is not None:
                raise ConnectionError(str(self._reader_error))
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError("Eos did not answer in time")
            try:
                await asyncio.wait_for(self._arrived.wait(), remaining)
            except asyncio.TimeoutError:
                raise TimeoutError("Eos did not answer in time") from None

    async def barrier(self) -> int:
        """Send a ping with a fresh token and wait for its echo; return its log index."""
        token = f"kb-{next(_tokens)}"
        start = len(self._log)
        await self._send(OSCMessage("/eos/ping", (token,)))
        return await self._wait_for(
            start, lambda m: m.address == "/eos/out/ping" and m.arguments[:1] == (token,)
        )

    async def exchange(self, *messages: OSCMessage) -> list[OSCMessage]:
        """Send messages and return every reply that arrived before the closing ping."""
        if not messages:
            raise ValueError("nothing to send")
        self._guard()
        start = len(self._log)
        await self._send(*messages)
        end = await self.barrier()
        self._guard()
        return self._log[start:end]

    async def get(self, path: str) -> list[OSCMessage]:
        """Read ``/eos/get/<path>`` and return the replies for it."""
        if not path or path.startswith("/") or "\0" in path:
            raise ValueError("invalid Eos get path")
        return await self.exchange(OSCMessage(f"/eos/get/{path}"))

    async def command(self, text: str) -> CommandFeedback | None:
        """Run one command line as this session's user on a cleared command line.

        Returns the completed feedback, or ``None`` when Eos did not confirm
        completion in time. ``error=True`` is a hard failure: callers must not retry.
        """
        if not text or "\0" in text or len(text) > 512:
            raise ValueError("invalid Eos command line")
        self._guard()
        address = f"/eos/out/user/{self.user}/cmd"
        start = len(self._log)
        await self._send(OSCMessage(f"/eos/user/{self.user}/newcmd", (text,)))

        def finished(message: OSCMessage) -> bool:
            if message.address != address or len(message.arguments) < 2:
                return False
            line, error = message.arguments[0], message.arguments[1]
            return error not in (0, False) or str(line).rstrip().endswith("#")

        try:
            index = await self._wait_for(start, finished)
        except TimeoutError:
            return None
        feedback = self._log[index]
        await self.barrier()
        self._guard()
        return CommandFeedback(str(feedback.arguments[0]), feedback.arguments[1] not in (0, False))
