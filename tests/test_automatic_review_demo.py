"""Automatic demo boundary tests; CLI processes here are explicit test doubles."""

import asyncio
import copy
import json
import sys
from pathlib import Path

import pytest
from test_agents import fake_cli
from test_mcp import http_bridge  # noqa: F401

from kirabridge.automatic_review_demo import AutomaticDemo, validate_evidence
from kirabridge.bridge_core.config import AgentConfig
from kirabridge.mcp_gateway.client import MCPClientPool, Peer


def demo_for_test(tmp_path, config):
    root = tmp_path / "demo"
    root.mkdir()
    demo = AutomaticDemo(root, sys.executable, Path(__file__), timeout=2)
    demo.site = Path(config.principals["local"].roots[0])
    policy = config.principals["local"].model_copy(deep=True)
    policy.approval_mode = "automatic"
    config.principals["codex"] = policy
    return demo


def event_cli(tmp_path, *, outcome):
    """Emit fixed Codex events without starting a second Python interpreter."""
    success = outcome == "completed"
    marker = "invocations" if success else "error-invocations"
    session = "explicit-test-session" if success else "explicit-error-test"
    events = [{"type": "thread.started", "thread_id": session}, {"type": "turn.started"}]
    if outcome != "timeout":
        events.append({"type": f"turn.{outcome}"})
    script = [
        "#!/bin/sh",
        "set -eu",
        # Record invocation even if the deadline interrupts stdin delivery.
        f"echo 1 >> {marker}",
        "while IFS= read -r line; do :; done",
        *(f"echo '{json.dumps(event)}'" for event in events),
    ]
    if outcome == "timeout":
        script.append("exec /bin/sleep 30")
    path = tmp_path / "agent"
    path.write_text("\n".join(script) + "\n")
    path.chmod(0o700)
    return str(path)


async def test_real_http_task_null_error_completion_and_idempotency(
    http_bridge,  # noqa: F811
    config,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    bridge, endpoint = http_bridge
    demo = demo_for_test(tmp_path, config)
    monkeypatch.setenv("DEMO_TEST_TOKEN", "demo-test-" + "x" * 40)
    config.principals["codex"].token_env = "DEMO_TEST_TOKEN"
    cli = event_cli(tmp_path, outcome="completed")
    config.agents["codex"] = AgentConfig(kind="codex", executable=cli)
    async with MCPClientPool() as pool:
        await pool.connect(Peer("codex", url=endpoint, token="demo-test-" + "x" * 40))
        demo.pool = pool
        try:
            first = await demo.turn("test-turn", "test double, no provider")
        except RuntimeError as exc:
            task = bridge.store.get("test-turn", "codex")
            exc.add_note(f"Stored task error: {(task.get('error') or {}).get('code')}")
            raise
        second = await demo.turn("test-turn", "test double, no provider")
        assert first["id"] == second["id"]
        assert (demo.site / "invocations").read_text() == "1\n"
        (demo.root / "STOP").touch()
        with pytest.raises(RuntimeError, match="operator_stop"):
            await demo.turn("blocked", "must not dispatch")
        assert bridge.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1


async def test_stop_terminates_only_owned_test_process(http_bridge, config, tmp_path, monkeypatch):  # noqa: F811
    bridge, endpoint = http_bridge
    demo = demo_for_test(tmp_path, config)
    demo.timeout = 5
    monkeypatch.setenv("DEMO_STOP_TOKEN", "demo-stop-" + "x" * 40)
    config.principals["codex"].token_env = "DEMO_STOP_TOKEN"
    cli = fake_cli(
        tmp_path,
        """import json,sys,time
sys.stdin.read()
print(json.dumps({'type':'thread.started','thread_id':'owned-stop-test'}),flush=True)
print(json.dumps({'type':'turn.started'}),flush=True)
time.sleep(30)
""",
    )
    config.agents["codex"] = AgentConfig(kind="codex", executable=cli)
    async with MCPClientPool() as pool:
        await pool.connect(Peer("codex", url=endpoint, token="demo-stop-" + "x" * 40))
        demo.pool = pool
        task = asyncio.create_task(demo.turn("stop-test", "explicit sleeping test process"))
        async with asyncio.timeout(5):
            while True:
                row = bridge.store.db.execute(
                    "SELECT state FROM tasks WHERE id='stop-test'"
                ).fetchone()
                if row and row[0] == "running":
                    break
                await asyncio.sleep(0.02)
        (demo.root / "STOP").touch()
        with pytest.raises(RuntimeError, match="operator_stop"):
            await task
        stopped = await bridge.tasks.wait("codex", "stop-stop-test", 5)
        assert stopped["state"] == "completed"
        async with asyncio.timeout(5):
            while "stop-test" in bridge.terminal.sessions:
                await asyncio.sleep(0.02)
        assert bridge.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 2


def test_actual_acceptance_evidence_and_cross_link_rejection():
    root = Path(__file__).resolve().parents[1] / "examples/review-demo/automatic-20261019-02"
    data = json.loads((root / "evidence.json").read_text())
    validate_evidence(root, data)
    changed = copy.deepcopy(data)
    changed["messages"][2]["reply_to"] = "unrelated-review"
    with pytest.raises(RuntimeError, match="correlation"):
        validate_evidence(root, changed)
    changed = copy.deepcopy(data)
    changed["browser"]["page_sha256"] = "stale"
    with pytest.raises(RuntimeError, match="correlation"):
        validate_evidence(root, changed)
    readback = json.loads((root / "connector-readback.json").read_text())
    assert readback["result"]["state"] == "completed"
    assert readback["result"]["result"]["text"] == (root / "site/index.html").read_text()


@pytest.mark.parametrize("outcome,expected", [("failed", "failed"), ("timeout", "unknown")])
async def test_failed_or_timed_out_turn_is_never_retried(
    http_bridge,  # noqa: F811
    config,
    tmp_path,
    monkeypatch,
    outcome,
    expected,  # noqa: F811
):
    bridge, endpoint = http_bridge
    demo = demo_for_test(tmp_path, config)
    demo.timeout = 0.5 if outcome == "timeout" else 2
    monkeypatch.setenv("DEMO_ERROR_TOKEN", "demo-error-" + "x" * 40)
    config.principals["codex"].token_env = "DEMO_ERROR_TOKEN"
    cli = event_cli(tmp_path, outcome=outcome)
    config.agents["codex"] = AgentConfig(kind="codex", executable=cli)
    async with MCPClientPool() as pool:
        await pool.connect(Peer("codex", url=endpoint, token="demo-error-" + "x" * 40))
        demo.pool = pool
        with pytest.raises(RuntimeError, match="execution not confirmed"):
            await demo.turn("error-test", "explicit failing test double")
        stored = bridge.store.get("error-test", "codex")
        assert stored["state"] == expected
        if outcome == "timeout":
            assert stored["error"]["code"] == "agent_timeout"
            events = demo.data["task_events"]["error-test"]["events"]
            assert events[-1]["evidence"]["automatic_retry"] is False
            assert events[-1]["evidence"]["safe_to_retry"] is False
        assert (demo.site / "error-invocations").read_text() == "1\n"
        assert bridge.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1
        assert not bridge.terminal.sessions


def test_history_evidence_requires_exact_recipient_and_read_before_rework():
    root = Path(__file__).resolve().parents[1] / "examples/review-demo/automatic-20261019-02"
    data = json.loads((root / "evidence.json").read_text())
    data["message_mode"] = "history_only"
    data["events"] = []
    for item in data["messages"]:
        data["events"].append(
            {
                "phase": "history_read",
                "message_id": item["id"],
                "recipient": item["recipient"],
                "at": item["acknowledged"],
            }
        )
        item.update(delivered=None, receipt=None, acknowledged=None)
    validate_evidence(root, data)
    for change in (
        {"recipient": "wrong"},
        {"message_id": "wrong"},
        {"at": data["tasks"][1]["created"] + 1},
    ):
        other = copy.deepcopy(data)
        other["events"][2].update(change)
        with pytest.raises(RuntimeError, match="correlation"):
            validate_evidence(root, other)
