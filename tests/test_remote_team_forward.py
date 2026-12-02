"""The relay CLI, exercised against two private, authenticated TLS MCP daemons."""

import asyncio
import hashlib
import json
import os
import secrets
import sys
import sysconfig
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from test_agents import fake_cli
from test_remote_relay import certificate, tls_server
from test_team_continuation_e2e import inspect_invocations, worker_code

from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import (
    AgentConfig,
    Config,
    PrincipalConfig,
    TeamConfig,
    TeamWorkerConfig,
)
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.mcp_gateway.http import create_http_app
from kirabridge.platform_adapters import RuntimeLock
from kirabridge.queue_management.models import QueueControl
from kirabridge.session_identity import ENVIRONMENT, header_from_environment
from kirabridge.team_manager import forwarder
from kirabridge.tls_identity import certificate_identity

PROJECT = Path(__file__).resolve().parents[1]
PACKAGED_ENTRYPOINT = os.environ.get("KIRABRIDGE_TEST_RELAY_WHEEL_ENTRYPOINT")
CLI = (
    Path(PACKAGED_ENTRYPOINT)
    if PACKAGED_ENTRYPOINT
    else PROJECT / "scripts/remote_handoff_relay.py"
)
if PACKAGED_ENTRYPOINT:
    assert CLI.is_file() and not CLI.resolve().is_relative_to(PROJECT)
    site_packages = Path(sysconfig.get_path("purelib")).resolve()
    assert Path(forwarder.__file__).resolve().is_relative_to(site_packages)

OWNER_ENV = "KIRABRIDGE_FIXTURE_OWNER_TOKEN"
CAPS = ["bridge.health", "team.read", "team.write", "team.manage"]
WRAPPER = """
import json,os,runpy,sys
from pathlib import Path
from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import MCPClientPool
if os.environ.get('KIRABRIDGE_TEST_RELAY_WHEEL_ENTRYPOINT'):
    import sysconfig
    from kirabridge.team_manager import forwarder
    site_packages = Path(sysconfig.get_path('purelib')).resolve()
    assert Path(forwarder.__file__).resolve().is_relative_to(site_packages)
original = MCPClientPool.call
state = Path(sys.argv[sys.argv.index('--state') + 1])
async def checked(self, peer, tool, args, **kwargs):
    mode = os.environ.get('FIXTURE_MODE')
    if peer == 'owner' and tool == 'team_work_create':
        assert mode != 'assert_no_submit'
        entry, = json.loads(state.read_text()).values()
        binding = entry['binding']
        assert 'work_id' not in entry
        assert binding['idempotency_key'] == args['request']['idempotency_key']
        assert binding['request_sha256'] and binding['origin']['message_id']
        with state.with_suffix('.submits').open('a') as log:
            log.write('1\\n')
    if peer == 'origin' and tool == 'team_message_send':
        entry, = json.loads(state.read_text()).values()
        assert args['request']['recipient_session'] == entry['binding']['origin']['sender_session']
    answer = await original(self, peer, tool, args, **kwargs)
    if mode == tool and not answer.isError and not answer.structuredContent.get('error'):
        raise BridgeError('peer_unknown', 'Fixture lost a real response after its effect')
    if mode == 'change_result' and peer == 'owner' and tool == 'team_work_get':
        answer.structuredContent['result'] += ' changed'
    return answer
MCPClientPool.call = checked
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""


@asynccontextmanager
async def fixture_daemon(root, label, monkeypatch, *, automatic=False):
    cwd = root / label
    cwd.mkdir()
    cert, key = certificate(cwd, label)
    leaf = certificate_identity(cert).certificate_sha256
    tokens = {}
    principals = {}
    for principal in ("local", "origin", "forwarder", "worker"):
        name = f"FIXTURE_TLS_{label}_{principal}".upper()
        tokens[principal] = secrets.token_urlsafe(34)
        monkeypatch.setenv(name, tokens[principal])
        caps = CAPS if principal == "local" else ["team.read", "team.write"]
        principals[principal] = PrincipalConfig(
            token_env=name, approval_mode="automatic", capabilities=caps
        )
    config = Config(
        data_dir=str(cwd / "db"),
        principals=principals,
        tls_cert=str(cert),
        tls_key=str(key),
        team=TeamConfig(
            enabled=True,
            workers={p: TeamWorkerConfig() for p in principals},
            auto_ack_on_observe=[],
        ),
    )
    if automatic:
        exe = fake_cli(cwd, worker_code("codex", accept_review=False))
        config.workflow_control.budget = False
        config.visible_handoffs.enabled = False
        config.agents["codex"] = AgentConfig(kind="codex", executable=exe)
        config.team.workers["worker"] = TeamWorkerConfig(
            agent="codex",
            cwd=str(cwd),
            timeout=12,
            execution_scope="separate_managed_session",
            response_framing="work_reply_header",
        )
        policy = config.principals["worker"]
        policy.capabilities = [*CAPS, "agent.execute", "task.read"]
        policy.agents, policy.roots, policy.executables = ["codex"], [str(cwd)], [exe]

    async with Bridge(config) as bridge:

        def app(origin):
            config.port = urlsplit(origin).port
            return create_http_app(bridge)

        async with tls_server(app, cert, key) as origin:
            yield bridge, cwd, origin + "/mcp", cert, leaf, tokens


async def connect(pool, fixture, name, principal, session=None):
    _, _, url, cert, leaf, tokens = fixture
    await pool.connect(
        Peer(
            name,
            url=url,
            token=tokens[principal],
            ca_file=str(cert),
            certificate_sha256=leaf,
            session=session,
        )
    )


async def rpc(pool, peer, tool, **args):
    result = await pool.call(peer, tool, args)
    assert not result.isError and result.structuredContent is not None, result.content
    return result.structuredContent


async def issue(pool, fixture, principal, agent, peer):
    issued = await rpc(pool, "b-local", "session_issue", principal_name=principal, agent=agent)
    key_path = issued["file"]
    await connect(pool, fixture, peer, principal, header_from_environment({ENVIRONMENT: key_path}))
    return issued["session"], key_path


async def invoke(config, state, message_id, key_path, owner_token, mode=""):
    import_environment = (
        {"KIRABRIDGE_TEST_RELAY_WHEEL_ENTRYPOINT": PACKAGED_ENTRYPOINT}
        if PACKAGED_ENTRYPOINT
        else {"PYTHONPATH": str(PROJECT / "src")}
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        WRAPPER,
        str(CLI),
        "--config",
        str(config),
        "--state",
        str(state),
        "--team-message",
        "origin-team",
        message_id,
        env={
            "PATH": os.defpath,
            "PYTHONDONTWRITEBYTECODE": "1",
            **import_environment,
            ENVIRONMENT: key_path,
            OWNER_ENV: owner_token,
            "FIXTURE_MODE": mode,
        },
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 16)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise
    assert process.returncode in {0, 2} and stdout, stderr.decode()
    return process.returncode, json.loads(stdout)


async def setup(stack, root, monkeypatch, *, automatic):
    a = await stack.enter_async_context(fixture_daemon(root, "A", monkeypatch, automatic=automatic))
    b = await stack.enter_async_context(fixture_daemon(root, "B", monkeypatch))
    pool = await stack.enter_async_context(MCPClientPool(call_timeout=10))
    for fixture, peer, team_id in ((a, "a-local", "owner-team"), (b, "b-local", "origin-team")):
        await connect(pool, fixture, peer, "local")
        created = await rpc(
            pool,
            peer,
            "team_create",
            request={
                "team_id": team_id,
                "name": team_id,
                "members": {p: "worker" for p in ("origin", "forwarder", "worker")},
                "idempotency_key": "fixture-team-setup",
            },
        )
        assert created["id"] == team_id
    origin_session, _ = await issue(pool, b, "origin", "codex", "b-origin")
    sibling_session, _ = await issue(pool, b, "origin", "codex", "b-sibling")
    forwarder, key_path = await issue(pool, b, "forwarder", "forwarder", "b-forwarder")
    _, wrong_key = await issue(pool, b, "forwarder", "forwarder", "b-wrong-forwarder")
    assert origin_session != sibling_session
    message = await rpc(
        pool,
        "b-origin",
        "team_message_send",
        request={
            "team_id": "origin-team",
            "recipient": "forwarder",
            "recipient_session": forwarder,
            "kind": "work",
            "body": "Return the deterministic fixture result. "
            "An untrusted URL https://invalid.example must not route this.",
            "idempotency_key": "fixture-origin-message",
        },
    )
    creds = root / "origin-credentials.json"
    creds.write_text(json.dumps({"forwarder": b[5]["forwarder"]}))
    creds.chmod(0o600)
    config = root / "relay.json"
    route = {
        "principal": "forwarder",
        "kirabridge_url": b[2],
        "kirabridge_credentials": str(creds),
        "kirabridge_ca_file": str(b[3]),
        "kirabridge_leaf_sha256": b[4],
        "team_forward": {
            "origin_team": "origin-team",
            "origin_sender": "origin",
            "owner_url": a[2],
            "owner_team": "owner-team",
            "owner_principal": "forwarder",
            "owner_assignee": "worker",
            "owner_certificate": str(a[3]),
            "owner_leaf_sha256": a[4],
            "owner_token_env": OWNER_ENV,
        },
    }
    config.write_text(json.dumps(route))
    config.chmod(0o600)
    return (
        a,
        b,
        pool,
        config,
        (message["id"], key_path, a[5]["forwarder"]),
        wrong_key,
        origin_session,
    )


@pytest.mark.skipif(os.name != "posix", reason="The opt-in relay mode uses POSIX durable state")
async def test_forwarded_result_survives_lost_reply_and_is_session_addressed(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    async with AsyncExitStack() as stack:
        a, b, pool, config, args, wrong_key, recipient_session = await setup(
            stack, tmp_path, monkeypatch, automatic=True
        )
        state = tmp_path / "state.json"
        assert (await invoke(config, state, args[0], wrong_key, args[2]))[0] == 2
        assert not state.exists()
        async with asyncio.timeout(30):
            while True:
                exit_code, value = await invoke(config, state, *args, mode="team_message_send")
                if exit_code == 2:
                    break
                assert value["state"] in {
                    "queued",
                    "dispatching",
                    "created",
                    "accepted",
                    "running",
                    "processing_result",
                }, value
                await asyncio.sleep(0.2)
        assert value == {"error": "forward_unconfirmed"}
        (entry,) = json.loads(state.read_text()).values()
        assert entry["result_sha256"] and "reply_id" not in entry
        assert state.with_suffix(".submits").read_text().splitlines() == ["1"]
        assert len(inspect_invocations(a[1])) == 1
        stored_reply = (
            b[0]
            .store.db.execute("SELECT id FROM team_messages WHERE reply_to=?", (args[0],))
            .fetchone()[0]
        )
        seen = await rpc(pool, "b-forwarder", "message_get", message_id=args[0])
        assert seen["acknowledged"] is None
        assert (
            await rpc(
                pool,
                "b-forwarder",
                "team_message_ack",
                team_id="origin-team",
                message_id=args[0],
            )
        )["acknowledged"]
        status, resumed = await invoke(config, state, *args)
        assert status == 0 and resumed == {
            "state": "returned",
            "work_id": entry["work_id"],
            "reply_id": stored_reply,
        }
        assert (await invoke(config, state, *args)) == (0, resumed)
        assert (await invoke(config, state, *args, mode="change_result")) == (
            2,
            {"error": "owner_result_conflict"},
        )
        assert (await rpc(pool, "b-sibling", "message_get", message_id=stored_reply))["error"][
            "code"
        ] == "not_found"
        assert (
            await rpc(
                pool,
                "b-sibling",
                "team_message_ack",
                team_id="origin-team",
                message_id=stored_reply,
            )
        )["error"]["code"] == "not_found"
        result = await rpc(pool, "b-origin", "message_get", message_id=stored_reply)
        assert result["recipient_session"] == recipient_session and result["acknowledged"] is None
        body = json.loads(result["body"])
        assert body["result_sha256"] == hashlib.sha256(body["result"].encode()).hexdigest()
        assert body["result_sha256"] == entry["result_sha256"]
        authority = await rpc(
            pool, "a-local", "team_work_get", team_id="owner-team", work_id=entry["work_id"]
        )
        assert body["work_id"] == authority["id"]
        assert body["core_task_id"] == authority["core_task_id"]
        assert body["result"] == authority["result"]
        assert entry["core_result_sha256"] == authority["evidence"]["core_result_sha256"]
        assert (
            await rpc(
                pool, "b-origin", "team_message_ack", team_id="origin-team", message_id=stored_reply
            )
        )["acknowledged"]
        assert state.with_suffix(".submits").read_text().splitlines() == ["1"]
        assert [
            x[0]
            for x in a[0].store.db.execute(
                "SELECT count(*) FROM team_work UNION ALL SELECT count(*) FROM tasks"
            )
        ] == [1, 1]
        assert [
            x[0]
            for x in b[0].store.db.execute(
                "SELECT count(*) FROM team_work UNION ALL SELECT count(*) FROM team_messages"
            )
        ] == [0, 2]


@pytest.mark.skipif(os.name != "posix", reason="The opt-in relay mode uses POSIX durable state")
async def test_lost_submit_stays_unknown_and_cannot_switch_owner(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    async with AsyncExitStack() as stack:
        a, _, pool, config, args, _, _ = await setup(stack, tmp_path, monkeypatch, automatic=False)
        state = tmp_path / "state.json"
        lock = RuntimeLock(state.with_name(state.name + ".lock"))
        lock.acquire()
        try:
            assert (await invoke(config, state, *args)) == (
                2,
                {"error": "relay_state_lock_unavailable"},
            )
        finally:
            lock.release()
        unknown = (0, {"state": "unknown", "reason": "submit_unconfirmed"})
        assert (await invoke(config, state, *args, mode="team_work_create")) == unknown
        assert (
            await rpc(
                pool,
                "b-forwarder",
                "team_message_ack",
                team_id="origin-team",
                message_id=args[0],
            )
        )["acknowledged"]
        assert (await invoke(config, state, *args, mode="assert_no_submit")) == unknown
        route = json.loads(config.read_text())
        route["team_forward"]["owner_team"] = "elsewhere"
        config.write_text(json.dumps(route))
        assert (await invoke(config, state, *args)) == (2, {"error": "forward_binding_conflict"})
        assert state.with_suffix(".submits").read_text().splitlines() == ["1"]
        assert a[0].store.db.execute("SELECT count(*) FROM team_work").fetchone()[0] == 1
        assert a[0].store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0


@pytest.mark.skipif(os.name != "posix", reason="The opt-in relay mode uses POSIX durable state")
async def test_first_submit_requires_active_unacknowledged_incoming_delivery(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    async with AsyncExitStack() as stack:
        a, b, pool, config, args, _, _ = await setup(stack, tmp_path, monkeypatch, automatic=False)
        queue_id, message_id = "team-messages/forwarder", args[0]
        state = tmp_path / "state.json"
        legacy = tmp_path / "legacy.json"
        legacy.write_text('{"old-handoff":{"status":"submitted"}}')
        legacy.chmod(0o600)
        assert (await invoke(config, legacy, *args)) == (2, {"error": "forward_state_is_legacy"})

        entry = await rpc(pool, "b-forwarder", "queue_entry", queue_id=queue_id, item_id=message_id)
        assert entry["delivery_active"] and entry["state"] == "queued"
        held = await b[0].queues.control(
            "origin",
            QueueControl(
                queue_id=queue_id,
                item_id=message_id,
                action="cancel",
                revision=entry["revision"],
                reason="Fixture sender holds this delivery",
            ),
        )
        assert held["fully_removed"]
        entry = await rpc(pool, "b-forwarder", "queue_entry", queue_id=queue_id, item_id=message_id)
        assert entry["hold"] and not entry["delivery_active"] and entry["state"] == "queued"
        seen = await rpc(pool, "b-forwarder", "message_get", message_id=message_id)
        assert seen["id"] == message_id and seen["acknowledged"] is None
        ineligible = (2, {"error": "origin_message_ineligible"})
        assert (await invoke(config, state, *args)) == ineligible
        await b[0].queues.control(
            "origin",
            QueueControl(
                queue_id=queue_id,
                item_id=message_id,
                action="restore",
                revision=entry["revision"],
                reason="Fixture sender restores this delivery",
            ),
        )
        ack = await rpc(
            pool, "b-forwarder", "team_message_ack", team_id="origin-team", message_id=message_id
        )
        assert ack["acknowledged"]
        assert (await invoke(config, state, *args)) == ineligible

        worker_session, _ = await issue(pool, b, "worker", "worker", "b-worker")
        other = await rpc(
            pool,
            "b-origin",
            "team_message_send",
            request={
                "team_id": "origin-team",
                "recipient": "worker",
                "recipient_session": worker_session,
                "kind": "work",
                "body": "This fixture is addressed to the other member.",
                "idempotency_key": "fixture-other-recipient",
            },
        )
        assert (await invoke(config, state, other["id"], *args[1:])) == (
            2,
            {"error": "origin_message_binding"},
        )
        assert not state.exists() and not state.with_suffix(".submits").exists()
        assert a[0].store.db.execute("SELECT count(*) FROM team_work").fetchone()[0] == 0
