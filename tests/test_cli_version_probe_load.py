"""Background CLI version probe: cached, sequential, probe only on change."""

import asyncio
import os
import stat
from types import SimpleNamespace
from unittest.mock import AsyncMock

from kirabridge.agent_manager import cli_versions


def _fake_cli(tmp_path, version="1.2.3"):
    path = tmp_path / "grok"
    path.write_text(f"#!/bin/sh\necho {version}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_cache_probes_once_until_binary_changes(tmp_path, monkeypatch):
    cli = _fake_cli(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    calls = []
    real = cli_versions._probe

    async def counting(executable):
        calls.append(executable)
        return await real(executable)

    monkeypatch.setattr(cli_versions, "_probe", counting)
    cache: dict = {}

    def run(**kw):
        return asyncio.run(
            cli_versions.inventory({}, [], set(), cache=cache, sequential=True, **kw)
        )

    rows = run()
    assert [r["version"] for r in rows if r["cli"] == "grok"] == ["1.2.3"]
    run()
    run()
    assert len(calls) == 1  # was 3 before: one spawn per run
    run(force=True)
    assert len(calls) == 2
    cli.write_text("#!/bin/sh\necho 1.2.4 extra\n")
    os.utime(cli, ns=(1, 1))
    rows = run()
    assert len(calls) == 3
    assert [r["version"] for r in rows if r["cli"] == "grok"] == ["1.2.4"]


def test_failed_probe_is_not_cached(tmp_path, monkeypatch):
    _fake_cli(tmp_path, version="none")
    monkeypatch.setenv("PATH", str(tmp_path))
    cache: dict = {}
    asyncio.run(cli_versions.inventory({}, [], set(), cache=cache, sequential=True))
    assert cache == {}


async def test_interactive_version_reads_reuse_only_fresh_observations(tmp_path, monkeypatch):
    _fake_cli(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(cli_versions, "time", SimpleNamespace(monotonic=lambda: clock.now))
    probe = AsyncMock(
        side_effect=[
            {"status": "observed", "version": "1.2.3"},
            {"status": "probe_failed", "version": None},
            {"status": "observed", "version": "1.2.4"},
        ]
    )
    monkeypatch.setattr(cli_versions, "_probe", probe)
    cache = {}

    async def run():
        return (await cli_versions.inventory({}, [], set(), cache=cache, cache_max_age=30))[0]

    assert (await run())["version"] == "1.2.3"
    clock.now += 29
    assert (await run())["version"] == "1.2.3"
    probe.assert_awaited_once()
    clock.now += 1
    assert (await run())["probe_status"] == "probe_failed"
    assert cache == {}
    assert (await run())["version"] == "1.2.4"
    assert probe.await_count == 3
