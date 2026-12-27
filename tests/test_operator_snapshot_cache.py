"""Console status polling spawns ps/launchctl once per cache window."""

import asyncio

from kirabridge import operator_control
from kirabridge.operator_control import OperatorControl


def test_snapshot_reuses_observation_within_ttl(monkeypatch):
    spawns = []
    control = OperatorControl.__new__(OperatorControl)
    control.cache, control.cache_at = None, 0.0
    control._health_read = None
    control.status_lock = asyncio.Lock()
    now = [1000.0]
    monkeypatch.setattr(operator_control.time, "monotonic", lambda: now[0])

    async def processes():
        spawns.append("ps")
        raise RuntimeError("stop after the observation")

    control.processes = processes
    control.config = lambda: None
    control.cache, control.cache_at = {"cached": True}, now[0]

    async def run():
        results = [await control.snapshot() for _ in range(5)]
        now[0] += operator_control.SNAPSHOT_TTL_SECONDS + 1
        try:
            await control.snapshot()
        except RuntimeError:
            pass
        return results

    results = asyncio.run(run())
    assert all(r == {"cached": True} for r in results)
    assert spawns == ["ps"]  # 6 polls -> 1 observation (was 6 with the 2 s window)


async def test_settings_require_an_observed_config_revision(bridge, monkeypatch):
    from unittest.mock import AsyncMock

    from kirabridge.operator_application import operator_application

    control = operator_application(bridge).control
    monkeypatch.setattr(control, "processes", AsyncMock(return_value=[]))
    monkeypatch.setattr(control, "command", AsyncMock(return_value=(1, "", "")))
    health = AsyncMock(return_value={"error": {"code": "unreachable"}})
    monkeypatch.setattr(control, "_observe_health", health)
    assert not (await control.snapshot(fresh=True))["settings_loaded"]
    bridge.config._source_sha256 = "a" * 64
    for revision, expected in [("b" * 64, False), ("a" * 64, True)]:
        health.return_value = {"runtime": {"config_sha256": revision}}
        assert (await control.snapshot(fresh=True))["settings_loaded"] is expected


def test_codex_helpers_do_not_count_as_interactive_sessions():
    commands = [
        "/Applications/ChatGPT.app/Contents/MacOS/codex -c a=true -c b=false exec-server --remote",
        "codex app-server daemon",
        "codex --config=flag=true mcp-server",
        "codex --enable some_feature app-server",
        "/usr/local/bin/codex",
        "codex resume abc",
        "codex -c a=true 'explain exec-server or app-server'",
        "codex -- exec-server",
    ]
    rows = [{"pid": i, "comm": "codex", "args": line} for i, line in enumerate(commands)]
    assert [row[0] for row in operator_control._profile_processes(rows)] == [4, 5, 6, 7]
