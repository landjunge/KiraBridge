"""Debian-only isolated MCP Events test. No real chat, provider or installed profile."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import secrets
import shlex
import sqlite3
import sys
import tempfile
from contextlib import asynccontextmanager, closing
from pathlib import Path

from accept_chat_events import REPO, TunnelWire, isolated_http
from accept_chat_protocol import owned

from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import AgentConfig, Config, PrincipalConfig
from kirabridge.event_push import EVENT_NAME

ADAPTER = REPO / "integrations/chat-events"
PYTHON = ADAPTER / ".venv/bin/python"
TASK = "kb859-debian-isolated"


@asynccontextmanager
async def frontend(config, state, binary, argv):
    wire = TunnelWire(str(PYTHON), config, state, binary, command=shlex.join(argv))
    try:
        await wire.start()
        assert (await wire.rpc("server/discover"))["capabilities"]["events"] == {}
        assert [x["name"] for x in (await wire.rpc("events/list"))["events"]] == [EVENT_NAME]
        health = await wire.call("bridge_health", {})
        assert health["structuredContent"]["dispatcher_active"]
        yield wire
    finally:
        if hasattr(wire, "child"):
            await wire.close()


async def verify_sender_cycle(state):
    # Only the sender's deliver_once clears expired rotation secrets. Probe with a
    # revoked, inert row in the disposable journal, never a deliverable callback.
    with closing(
        sqlite3.connect(
            (state / "events.sqlite3").as_uri() + "?mode=rw", uri=True, isolation_level=None
        )
    ) as db:
        db.execute(
            "INSERT INTO subscriptions(id,principal,task_id,target,url,secret,old_secret,"
            "expires,verified,state) VALUES('probe','chatgpt','probe','','','','expired',"
            "0,0,'revoked')"
        )
        async with asyncio.timeout(6):
            # The worker is a separate process with no shared asyncio.Event.
            while db.execute(  # noqa: ASYNC110
                "SELECT old_secret FROM subscriptions WHERE id='probe'"
            ).fetchone() != (None,):
                await asyncio.sleep(0.1)
        db.execute("DELETE FROM subscriptions WHERE id='probe'")


async def wait_events(state, count):
    async with asyncio.timeout(18):
        while True:
            with closing(
                sqlite3.connect((state / "events.sqlite3").as_uri() + "?mode=ro", uri=True)
            ) as db:
                rows = db.execute(
                    "SELECT state,attempts,body FROM deliveries ORDER BY rowid"
                ).fetchall()
            assert len(rows) <= count
            if len(rows) == count and all(row[:2] == ("webhook_accepted", 1) for row in rows):
                return [json.loads(row[2]) for row in rows]
            await asyncio.sleep(0.1)


async def run(root, binary):
    # Keep inherited tunnel settings, credentials and installed profiles out of children.
    home = root / "home"
    home.mkdir(mode=0o700)
    os.environ.clear()
    os.environ.update(
        HOME=str(home),
        PATH="/usr/bin:/bin",
        PYTHONPATH=str(REPO / "src"),
        TMPDIR=str(root),
        XDG_RUNTIME_DIR=str(home),
    )
    token = "KB_ISOLATED_DEBIAN_TOKEN"
    os.environ[token] = secrets.token_hex(32)
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    os.environ["KB_TEST_WEBHOOK_KEY"] = key
    config = Config(
        data_dir=str(root / "db"),
        principals={
            "chatgpt": PrincipalConfig(
                client_type="chatgpt",
                capabilities=["bridge.health", "task.read", "agent.execute"],
                token_env=token,
                approval_mode="automatic",
                roots=[str(root)],
                agents=["codex"],
            )
        },
        agents={"codex": AgentConfig(kind="codex", executable=sys.executable)},
    )
    bridge = Bridge(config)
    disconnected = asyncio.Event()
    started = asyncio.Event()
    release = asyncio.Event()
    runs = []

    async def simulated_turn(task, running, progress):
        # Replace ONLY the executor in this test backend. No terminal or model launch.
        assert task["id"] == TASK and task["agent"] == "codex" and not runs
        runs.append(task["id"])
        await running({"source": "test_fixture", "handoff_id": TASK, "state": "sent"})
        started.set()
        async with asyncio.timeout(40):
            await disconnected.wait()
            for step, label in [
                (1, "plan_changed"),
                (2, "blocked"),
                (2, "blocked"),
                (3, "check_passed"),
            ]:
                await progress(
                    {
                        "event": "codex_milestone",
                        "handoff_id": TASK,
                        "session_id": "fixture-thread",
                        "turn_id": "fixture-turn",
                        "step": step,
                        "milestone": label,
                    }
                )
            await release.wait()
        return {
            "success": True,
            "scope": "local_agent_turn",
            "text": "fixture answer",
            "evidence": {
                "completion_scope": "local_agent_turn",
                "handoff_id": TASK,
                "turn_id": "fixture-turn",
                "protocol_binding": {"thread_id": "fixture-thread"},
                "user_item_id": "user",
                "final_item_id": "answer",
                "process_writer_verified": True,
                "task_complete_observed": True,
                "reply_source": "bound_local_codex_rollout",
            },
        }

    bridge.tasks.executor = simulated_turn
    try:
        async with isolated_http(bridge):
            config_file = root / "test.toml"
            config_file.write_text(
                f"data_dir={json.dumps(config.data_dir)}\nport={config.port}\n"
                '[principals.chatgpt]\ncapabilities=["bridge.health","task.read","agent.execute"]\n'
                f'roots=[{json.dumps(str(root))}]\napproval_mode="automatic"\n'
                f'client_type="chatgpt"\ntoken_env="{token}"\n'
            )
            profile = root / "test.json"
            profile.write_text(
                json.dumps(
                    {
                        "mcp": {
                            "commands": [
                                {
                                    "channel": "main",
                                    "command": "kirabridge --principal chatgpt connect",
                                }
                            ]
                        }
                    }
                )
            )
            candidate = root / "candidate"
            child = await asyncio.create_subprocess_exec(
                sys.executable,
                str(ADAPTER / "prepare.py"),
                "--config",
                str(config_file),
                "--tunnel-profile",
                str(profile),
                "--output",
                str(candidate),
                "--service-manager",
                "systemd",
                "--allow-callback-host",
                "callbacks.example.test",
                stdout=asyncio.subprocess.DEVNULL,
            )
            assert await child.wait() == 0
            report = json.loads((candidate / "preparation.json").read_text())
            assert not report["activated"] and report["original_profile_unchanged"]
            unit = Path(report["candidate_service"])
            verify = await asyncio.create_subprocess_exec(
                "systemd-analyze", "--user", "verify", str(unit)
            )
            assert await verify.wait() == 0
            main = json.loads(Path(report["candidate_profile"]).read_text())["mcp"]["commands"][0]
            args = shlex.split(main["command"])
            sender = shlex.split(
                unit.read_text().split("ExecStart=:", 1)[1].splitlines()[0].replace("%%", "%")
            )
            assert sender == args[:-1] + ["--sender-only"] and args[-1] == "--external-sender"
            assert args[:2] == [str(PYTHON), str(ADAPTER / "serve.py")]
            state = candidate / "event-state"
            async with owned(*sender) as process:
                async with frontend(config_file, state, binary, args) as wire:
                    status = (await wire.call("completion_event_status", {}))["structuredContent"]
                    await verify_sender_cycle(state)
                    assert status["subscription_states"] == {} and process.returncode is None
            print("PASS candidate unit, real facade, local dev proxy and sender cycle", flush=True)
            # Only the test adapter substitutes a local signature-checking callback.
            # No test endpoint or credential is present in any installed profile.
            mock = [
                str(PYTHON),
                str(ADAPTER / "check_protocol.py"),
                "--config",
                str(config_file),
                "--principal",
                "chatgpt",
                "--state",
                str(state),
            ]
            async with owned(*mock, "--sender-only") as process:
                async with frontend(
                    config_file, state, binary, [*mock, "--external-sender"]
                ) as wire:
                    subscription = {
                        "name": EVENT_NAME,
                        "arguments": {"task_id": TASK},
                        "delivery": {
                            "mode": "webhook",
                            "url": "https://callbacks.example.test/debian",
                            "secret": "whsec_" + key,
                        },
                    }
                    wrong = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
                    bad = dict(subscription, delivery=dict(subscription["delivery"], secret=wrong))
                    rejected = await wire.rpc("events/subscribe", bad, allow_error=True)
                    assert rejected["error"]["code"] == -32015
                    print("PASS wrong signing key rejected")
                    sub = await wire.rpc("events/subscribe", subscription)
                    assert (await wire.rpc("events/subscribe", subscription))["id"] == sub["id"]
                    request = {
                        "completion_target": "push:" + sub["id"],
                        "request": {
                            "task_id": TASK,
                            "idempotency_key": TASK,
                            "operation": "agent.execute",
                            "arguments": {
                                "agent": "codex",
                                "prompt": "Synthetic check",
                                "cwd": str(root),
                                "timeout": 60,
                            },
                        },
                    }
                    for _ in range(2):
                        result = await wire.call("task_request", request)
                        assert not result.get("isError"), result.get("structuredContent", {}).get(
                            "error"
                        )
                    await asyncio.wait_for(started.wait(), 10)
                disconnected.set()
                partial = await wait_events(state, 3)
                assert [e["data"]["milestone"] for e in partial] == [
                    "plan_changed",
                    "blocked",
                    "check_passed",
                ]
                assert all(e["data"]["phase"] == "progress" for e in partial)
                assert bridge.store.get(TASK)["state"] == "running"
                print(
                    "PASS disconnected frontend: three signed milestones before final", flush=True
                )
                release.set()
                events = await wait_events(state, 4)
                assert events[-1]["data"]["phase"] == "final"
                assert all(
                    e["name"] == EVENT_NAME
                    and e["data"]["task_id"] == TASK
                    and e["data"]["subscription_id"] == sub["id"]
                    for e in events
                )
                assert len({e["data"]["turn_ref"] for e in events}) == 1
                assert len({e["eventId"] for e in events}) == 4 and runs == [TASK]
                async with frontend(
                    config_file, state, binary, [*mock, "--external-sender"]
                ) as wire:
                    assert (await wire.rpc("events/subscribe", subscription))["id"] == sub["id"]
                    for e in events:
                        receipt = await wire.call(
                            "completion_chat_receipt",
                            {
                                "task_id": TASK,
                                "subscription_id": sub["id"],
                                "event_id": e["eventId"],
                                "receipt_token": e["data"]["receipt_token"],
                            },
                        )
                        assert (
                            receipt["structuredContent"]["chat_ui_receipt_independently_verified"]
                            is False
                        )
                    saved = await wire.call("task_get", {"task_id": TASK})
                    assert saved["structuredContent"]["result"]["text"] == "fixture answer"
                    assert await wait_events(state, 4) == events and process.returncode is None
                    del subscription["delivery"]["secret"]
                    await wire.rpc("events/unsubscribe", subscription)
                print("PASS one task, four events, reconnect, receipts (simulated Codex and host)")
                print(
                    "Event IDs digest",
                    hashlib.sha256(json.dumps([e["eventId"] for e in events]).encode()).hexdigest(),
                )
    finally:
        bridge.store.close()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tunnel-client", required=True)
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="kb859-") as directory:
        asyncio.run(run(Path(directory).resolve(), parser.parse_args().tunnel_client))
