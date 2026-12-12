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
    # Only the provider is simulated. The production dispatcher starts the child
    # and parses its stdout. An exclusive file proves no duplicate process ran.
    cli = root / "codex-fixture"
    cli.write_text(
        f"#!{sys.executable}\n"
        + r"""
import json, sys, time
from pathlib import Path
assert sys.argv[1] == "exec" and "--json" in sys.argv
assert sys.stdin.read() == "Synthetic check"
def emit(kind, **kwargs):
    print(json.dumps(dict(type=kind, **kwargs)), flush=True)
def wait(name):
    until = time.monotonic() + 40
    while not Path(name).exists():
        assert time.monotonic() < until
        time.sleep(0.05)
Path("started").touch(exist_ok=False)
emit("thread.started", thread_id="134a8e7f-7e53-4d60-9753-12adabb3d4c7")
emit("turn.started")
wait("disconnected")
for i, text in enumerate(["KB_EVENT plan_changed 1", "KB_EVENT blocked 2",
                         "KB_EVENT blocked 2", "KB_EVENT check_passed 3"]):
    emit("item.completed", item=dict(id=str(i), type="agent_message", text=text))
wait("release")
emit("item.completed", item=dict(id="final", type="agent_message", text="fixture answer"))
Path(sys.argv[sys.argv.index("--output-last-message")+1]).write_text("fixture answer")
emit("turn.completed")
"""
    )
    cli.chmod(0o700)
    config = Config(
        data_dir=str(root / "db"),
        principals={
            "chatgpt": PrincipalConfig(
                client_type="chatgpt",
                linux_codex_event_state=str(root / "candidate" / "event-state"),
                capabilities=["bridge.health", "task.read", "agent.execute"],
                token_env=token,
                approval_mode="automatic",
                roots=[str(root)],
                agents=["codex"],
            )
        },
        agents={"codex": AgentConfig(kind="codex", executable=str(cli))},
    )
    bridge = Bridge(config)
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
                    async with asyncio.timeout(10):
                        while True:
                            task = bridge.store.get(TASK)
                            if task["state"] == "running" and (root / "started").exists():
                                break
                            assert task["state"] in {"queued", "accepted", "running"}, (
                                task["state"],
                                task["error"],
                            )
                            await asyncio.sleep(0.05)
                (root / "disconnected").touch()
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
                (root / "release").touch()
                events = await wait_events(state, 4)
                assert events[-1]["data"]["phase"] == "final"
                assert all(
                    e["name"] == EVENT_NAME
                    and e["data"]["task_id"] == TASK
                    and e["data"]["subscription_id"] == sub["id"]
                    for e in events
                )
                assert len({e["data"]["turn_ref"] for e in events}) == 1
                assert len({e["eventId"] for e in events}) == 4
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
                    result = saved["structuredContent"]["result"]
                    assert result["text"] == "fixture answer"
                    assert result["evidence"]["reply_source"] == "managed_codex_exec"
                    assert result["evidence"]["pid"] > 0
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
