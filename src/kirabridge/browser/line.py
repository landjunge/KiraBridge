"""The private line between a caller and the browser service on the same computer: a socket only
its owner may open, on Windows a named pipe only its owner may write to."""

import asyncio
import contextlib
import hashlib
import os
import sys
import tempfile
from pathlib import Path

WINDOWS = sys.platform == "win32"
LIMIT = 8 * 1024 * 1024
PIPES = "\\\\.\\pipe\\"


def address(home: Path, where: str = "eigen") -> Path | str:
    owner = os.environ.get("USERNAME", "") if WINDOWS else os.getuid()
    # A socket's path may hold about 100 characters; the data folder is often longer.
    name = hashlib.sha256(f"{owner}:{home}:{where}".encode()).hexdigest()[:16]
    if WINDOWS:
        return f"{PIPES}kirabridge-browser-{name}"
    return Path(tempfile.gettempdir()) / f"kirabridge-browser-{name}.sock"


def offered(at) -> bool:
    """Whether a service listens there. Asking opens nothing."""
    if not WINDOWS:
        return at.exists()
    with contextlib.suppress(OSError):
        return str(at).removeprefix(PIPES) in os.listdir(PIPES)
    return False


@contextlib.asynccontextmanager
async def offer(answer, at):
    """Calls ``answer(reader, writer)`` for every caller while the block runs."""
    if WINDOWS:
        loop = asyncio.get_running_loop()

        def protocol():
            return asyncio.StreamReaderProtocol(
                asyncio.StreamReader(limit=LIMIT, loop=loop), answer, loop=loop
            )

        # The first instance: another program holding this name makes it fail, not listen in.
        (server,) = await loop.start_serving_pipe(protocol, at)
        try:
            yield
        finally:
            server.close()
        return
    with contextlib.suppress(FileNotFoundError):
        at.unlink()
    old = os.umask(0o177)
    try:
        server = await asyncio.start_unix_server(answer, str(at), limit=LIMIT)
    finally:
        os.umask(old)
    try:
        async with server:
            yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            at.unlink()


async def _open(at):
    if not WINDOWS:
        return await asyncio.open_unix_connection(str(at), limit=LIMIT)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=LIMIT, loop=loop)
    protocol = asyncio.StreamReaderProtocol(reader, loop=loop)
    transport, _ = await loop.create_pipe_connection(lambda: protocol, at)
    return reader, asyncio.StreamWriter(transport, protocol, reader, loop)


async def _ask(at, line: bytes, seconds: float) -> bytes:
    reader, writer = await _open(at)
    try:
        writer.write(line + b"\n")
        await writer.drain()
        answer = await asyncio.wait_for(reader.readline(), seconds)
        if not answer:
            raise ConnectionResetError
        return answer
    finally:
        writer.close()


async def ask(at, line: bytes, seconds: float) -> bytes:
    """One line there, one line back."""
    if WINDOWS and not hasattr(asyncio.get_running_loop(), "create_pipe_connection"):
        # Only one of the two kinds of loops on Windows knows pipes; the caller may have the other.
        def aside():
            loop = asyncio.ProactorEventLoop()
            try:
                return loop.run_until_complete(_ask(at, line, seconds))
            finally:
                loop.close()

        return await asyncio.to_thread(aside)
    return await _ask(at, line, seconds)
