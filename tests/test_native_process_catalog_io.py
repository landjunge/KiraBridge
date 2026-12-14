"""Real private subprocess pipes; no Terminal, live process census or UI effects."""

import asyncio
import os
import sys

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport


def redirect_ps(monkeypatch, program):
    import kirabridge.platform_adapters.terminal_app as module

    original = asyncio.create_subprocess_exec
    children = []

    async def spawn(*argv, **options):
        assert argv == ("/bin/ps", "-ao", "uid=,pid=,ppid=,tty=,comm=")
        child = await original(sys.executable, "-I", "-B", "-c", program, **options)
        children.append(child)
        return child

    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", spawn)
    return TerminalAppTransport(asyncio.Lock()), children


def assert_reaped(children):
    assert len(children) == 1
    assert children[0].returncode is not None
    with pytest.raises(ProcessLookupError):
        os.kill(children[0].pid, 0)


async def test_catalog_drains_valid_output_larger_than_pipe_buffer(monkeypatch):
    transport, children = redirect_ps(
        monkeypatch,
        "import os; os.write(1, b''.join(f'501 {p} 1 ?? /bin/example\\n'.encode() "
        "for p in range(1,16001)))",
    )
    output, code = await transport._ps_catalog()
    assert len(output) > 256 * 1024
    assert len(output.splitlines()) == 16000
    assert code == 0
    assert_reaped(children)


async def test_catalog_rejects_oversized_unfinished_output_before_observation_timeout(monkeypatch):
    transport, children = redirect_ps(
        monkeypatch,
        "import os,time; os.write(1,b'x'*(2*1024*1024)); time.sleep(60)",
    )
    with pytest.raises(BridgeError) as error:
        await transport._ps_catalog()
    assert error.value.code == "session_observation_invalid"
    assert error.value.provider_error == {
        "phase": "native_process_catalog",
        "reason": "output_limit",
    }
    assert_reaped(children)


@pytest.mark.parametrize("close_stdout", [False, True], ids=["stdout_read", "exit_wait"])
async def test_catalog_times_out_without_partial_success(monkeypatch, close_stdout):
    line = b"501 1 0 ?? /bin/example\n"
    close = "os.close(1); " if close_stdout else ""
    transport, children = redirect_ps(
        monkeypatch, f"import os,time; os.write(1,{line!r}); {close}time.sleep(60)"
    )
    with pytest.raises(BridgeError) as error:
        await transport._ps_catalog()
    assert error.value.code == "session_observation_timeout"
    metadata = error.value.provider_error
    assert metadata["phase"] == "native_process_catalog"
    assert metadata["reason"] == "timeout"
    assert metadata["stage"] == ("exit_wait" if close_stdout else "stdout_read")
    assert metadata["stdout_bytes"] == len(line)
    assert metadata["stdout_eof"] is close_stdout
    assert metadata["exit_status"] is None
    assert metadata["elapsed_ms"] >= 3000
    assert metadata["cleanup_ms"] >= 0
    assert "/bin/example" not in str(metadata)
    assert_reaped(children)


async def test_catalog_cancellation_reaps_own_blocked_child_without_retry(monkeypatch):
    transport, children = redirect_ps(monkeypatch, "import time; time.sleep(60)")
    task = asyncio.create_task(transport._ps_catalog())
    async with asyncio.timeout(5):
        while not children:
            await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert_reaped(children)


@pytest.mark.parametrize("delta", [-1, 0, 1])
async def test_catalog_output_limit_boundary(monkeypatch, delta):
    size = 1048576 + delta
    transport, children = redirect_ps(monkeypatch, f"import os; os.write(1,b'x'*{size})")
    if delta > 0:
        with pytest.raises(BridgeError) as error:
            await transport._ps_catalog()
        assert error.value.provider_error == {
            "phase": "native_process_catalog",
            "reason": "output_limit",
        }
    else:
        output, code = await transport._ps_catalog()
        assert len(output) == size
        assert code == 0
    assert_reaped(children)


async def test_catalog_returns_exit_status_after_eof(monkeypatch):
    line = b"501 1 0 ?? /bin/example\n"
    transport, children = redirect_ps(
        monkeypatch, f"import os,sys; os.write(1,{line!r}); sys.exit(7)"
    )
    assert await transport._ps_catalog() == (line, 7)
    assert_reaped(children)


async def test_concurrent_native_catalogs_cannot_overtake_or_reuse_rows(monkeypatch):
    from types import SimpleNamespace

    import kirabridge.platform_adapters.terminal_app as module

    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="darwin"))
    transport = TerminalAppTransport(asyncio.Lock())
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def scan():
        number = len(calls) + 1
        calls.append(number)
        if number == 1:
            started.set()
            await release.wait()
        return [{"expected_pid": number}]

    monkeypatch.setattr(transport, "_native_catalog", scan)
    async with asyncio.timeout(3):
        first = asyncio.create_task(transport.catalog())
        await started.wait()
        second = asyncio.create_task(transport.catalog())
        await asyncio.sleep(0)
        release.set()
        assert calls == [1]
        assert await first == [{"expected_pid": 1}]
        assert await second == [{"expected_pid": 2}]
