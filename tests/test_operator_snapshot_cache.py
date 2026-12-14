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


def test_profile_processes_parse_each_command_once_and_exclude_daemons(monkeypatch):
    from unittest.mock import Mock

    parse = Mock(wraps=operator_control.shlex.split)
    monkeypatch.setattr(operator_control.shlex, "split", parse)
    rows = [
        {"pid": i, "comm": name, "args": args}
        for i, (name, args) in enumerate(
            [
                ("codex", "codex app-server"),
                ("python", "python /opt/bin/kiros --workspace test"),
                ("codex", "codex 'not closed"),
                ("agent", "agent daemon --launch"),
                ("node", 'node "/some path/bin/claude"'),
            ]
        )
    ]
    assert operator_control._profile_processes(rows) == [
        (1, "python", ["python", "/opt/bin/kiros", "--workspace"], True),
        (2, "codex", [], False),
        (4, "node", ["node", "/some path/bin/claude"], False),
    ]
    assert parse.call_count == 3


def test_connection_history_preserves_exact_event_and_sequence(bridge):
    from kirabridge.audit_manager import AuditReader

    store = bridge.store
    with store.transaction():
        for i in range(52):
            store.audit("connection.checked", "local", None, {"number": i})
        store.audit("Connection.Checked", "local", None, {"number": -1})
    rows = AuditReader(store).recent_connection_checks()
    assert [row["number"] for row in rows] == list(range(51, 1, -1))
