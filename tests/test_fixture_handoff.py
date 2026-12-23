import hashlib
import json
import os
from pathlib import Path

import pytest
from conftest import request

from kirabridge.agent_manager.fixture_handoff import issue_fixture_handoff
from kirabridge.bridge_core.models import BridgeError
from kirabridge.security_manager import request_hash

OWNER = "kirabridge-fixture-worker"


@pytest.fixture
def fixture_worker(bridge, monkeypatch):
    source = os.environ.get("KIRABRIDGE_TEST_4ALLPASS_SOURCE")
    if not source:
        pytest.skip("Set KIRABRIDGE_TEST_4ALLPASS_SOURCE to the protected-executor checkout")
    monkeypatch.syspath_prepend(str(Path(source)))
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    policy = bridge.config.principals["local"]
    policy.agents.append("openrouter-fixture")
    task = request(
        "agent.execute",
        {
            "agent": "openrouter-fixture",
            "model": "fixture-openrouter-model",
            "prompt": "synthetic request",
            "cwd": policy.roots[0],
        },
    )
    return task, Ed25519PrivateKey.generate()


@pytest.mark.parametrize("mode", ["manual", "automatic"])
def test_issue_only_after_real_admission(bridge, fixture_worker, mode):
    from protected_executor.cap1 import CapabilityClaims

    task, signer = fixture_worker
    policy = bridge.config.principals["local"]
    policy.approval_mode = mode
    receipt = bridge.prepare("local", task)
    if mode == "manual":
        assert receipt["state"] == "created"
        assert bridge.store.claim_exact(OWNER, 60, task.task_id) is None
        with pytest.raises(BridgeError, match="currently claimed"):
            issue_fixture_handoff(bridge, "local", task.task_id, OWNER, signer)
        receipt = bridge.submit("local", task, bridge.security.grant("local", task))
    assert receipt["state"] == "queued"
    with pytest.raises(BridgeError, match="currently claimed"):
        issue_fixture_handoff(bridge, "local", task.task_id, OWNER, signer)
    claim = bridge.store.claim_exact(OWNER, 60, task.task_id)
    assert claim["state"] == "accepted"
    packet = issue_fixture_handoff(bridge, "local", task.task_id, OWNER, signer)
    assert packet == issue_fixture_handoff(bridge, "local", task.task_id, OWNER, signer)
    payload = packet["request"]
    assert payload["task_request_sha256"] == request_hash(task)
    assert payload["attempt_id"] == claim["receipt"]
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    claims = CapabilityClaims(**packet["claims"])
    assert claims.request_hash == hashlib.sha256(canonical).hexdigest()
    signer.public_key().verify(bytes.fromhex(packet["signature"]), claims.signing_bytes())


@pytest.mark.parametrize(
    "issue",
    [
        "wrong_principal",
        "wrong_owner",
        "wrong_model",
        "extra_args",
        "revoked_agent",
        "changed_request",
    ],
)
def test_scope_checked_before_signing(bridge, fixture_worker, issue):
    task, signer = fixture_worker
    if issue == "wrong_model":
        task.arguments["model"] = "wrong"
    if issue == "extra_args":
        task.arguments["local_tools"] = True
    bridge.submit("local", task, bridge.security.grant("local", task))
    bridge.store.claim_exact(OWNER, 60, task.task_id)
    if issue == "revoked_agent":
        bridge.config.principals["local"].agents.remove("openrouter-fixture")
    if issue == "changed_request":
        bridge.store.db.execute("UPDATE tasks SET idem='changed' WHERE id=?", (task.task_id,))
    with pytest.raises(BridgeError):
        issue_fixture_handoff(
            bridge,
            "other" if issue == "wrong_principal" else "local",
            task.task_id,
            "other" if issue == "wrong_owner" else OWNER,
            signer,
        )


@pytest.mark.parametrize("unlocked", [False, True])
def test_claimed_task_crosses_offline_host_pipe(bridge, fixture_worker, tmp_path, unlocked):
    import subprocess
    import sys

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    task, signer = fixture_worker
    bridge.submit("local", task, bridge.security.grant("local", task))
    bridge.store.claim_exact(OWNER, 60, task.task_id)
    packet = issue_fixture_handoff(bridge, "local", task.task_id, OWNER, signer)
    serialized = json.dumps(packet)
    unsigned = {k: v for k, v in packet.items() if k != "signature"}
    other_key = Ed25519PrivateKey.generate()
    forged = issue_fixture_handoff(bridge, "local", task.task_id, OWNER, other_key)
    # Invalid proofs cannot consume the later genuine attempt.
    probes = [json.dumps(unsigned), json.dumps(forged), serialized]
    source = Path(os.environ["KIRABRIDGE_TEST_4ALLPASS_SOURCE"]).resolve()
    ledger = tmp_path / "fixture-nonces.sqlite"
    cmd = [
        sys.executable,
        "-m",
        "protected_executor.offline_worker",
        signer.public_key().public_bytes_raw().hex(),
        str(ledger),
    ]
    if unlocked:
        cmd.append("--open-fixture")
    proc = subprocess.run(
        cmd,
        cwd=source,
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
        input="\n".join(probes) + "\n",
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert proc.stderr == ""
    expected = (
        {"provider": "openrouter", "model": "fixture-openrouter-model", "result": "OK"}
        if unlocked
        else {"error": "vault_locked"}
    )
    assert [json.loads(line) for line in proc.stdout.splitlines()] == [
        {"error": "binding_denied"},
        {"error": "capability_signature_invalid"},
        expected,
    ]
    replay = subprocess.run(
        cmd,
        cwd=source,
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
        input=serialized + "\n",
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert json.loads(replay.stdout) == {"error": "capability_nonce_used"}


def test_open_vault_still_requires_authorized_task(bridge, fixture_worker, tmp_path):
    from protected_executor.offline_worker import FixtureVault, OfflineWorkerHost

    task, signer = fixture_worker
    with FixtureVault() as vault:
        host = OfflineWorkerHost(signer.public_key(), tmp_path / "consumed.sqlite", vault)
        assert vault.unlock() == {"status": "opened"}
        assert bridge.prepare("local", task)["state"] == "created"
        with pytest.raises(BridgeError, match="currently claimed"):
            issue_fixture_handoff(bridge, "local", task.task_id, OWNER, signer)
        bridge.submit("local", task, bridge.security.grant("local", task))
        bridge.store.claim_exact(OWNER, 60, task.task_id)
        packet = issue_fixture_handoff(bridge, "local", task.task_id, OWNER, signer)
        assert host.execute(packet) == {
            "provider": "openrouter",
            "model": "fixture-openrouter-model",
            "result": "OK",
        }


@pytest.mark.parametrize("mode,opened", [("manual", False), ("manual", True), ("automatic", True)])
async def test_claimed_worker_client(bridge, fixture_worker, tmp_path, mode, opened):
    import asyncio
    import sys

    from kirabridge.agent_manager.fixture_handoff import execute_fixture_handoff

    task, signer = fixture_worker
    bridge.config.principals["local"].approval_mode = mode
    token = bridge.security.grant("local", task) if mode == "manual" else ""
    bridge.submit("local", task, token)
    bridge.store.claim_exact(OWNER, 60, task.task_id)
    cmd = [
        sys.executable,
        "-m",
        "protected_executor.offline_worker",
        signer.public_key().public_bytes_raw().hex(),
        str(tmp_path / "spent.sqlite"),
    ]
    if opened:
        cmd.append("--open-fixture")
    child = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=os.environ["KIRABRIDGE_TEST_4ALLPASS_SOURCE"],
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=512,
    )
    try:
        call = execute_fixture_handoff(
            bridge,
            "local",
            task.task_id,
            OWNER,
            signer,
            child.stdout,
            child.stdin,
        )
        if opened:
            assert await call == {
                "provider": "openrouter",
                "model": "fixture-openrouter-model",
                "result": "OK",
            }
        else:
            with pytest.raises(BridgeError) as stopped:
                await call
            assert stopped.value.code == "vault_locked"
    finally:
        child.stdin.close()
        async with asyncio.timeout(5):
            assert await child.wait() == 0


@pytest.mark.parametrize(
    "reply",
    [
        b"x" * 513,
        b"",
        b'{"result":"OK"}\n',
        b'{"provider":"wrong","provider":"openrouter","model":"fixture-openrouter-model","result":"OK"}\n',
        b'{"error":"vault_locked"}\n{"error":"vault_locked"}\n',
    ],
)
async def test_ambiguous_worker_reply_has_no_retry(bridge, fixture_worker, reply):
    import asyncio
    from unittest.mock import AsyncMock, Mock

    from kirabridge.agent_manager.fixture_handoff import execute_fixture_handoff
    from kirabridge.bridge_core.models import UncertainExecution

    task, signer = fixture_worker
    bridge.submit("local", task, bridge.security.grant("local", task))
    bridge.store.claim_exact(OWNER, 60, task.task_id)
    reader = asyncio.StreamReader()
    reader.feed_data(reply)
    reader.feed_eof()
    writer = Mock(drain=AsyncMock())
    with pytest.raises(UncertainExecution):
        await execute_fixture_handoff(bridge, "local", task.task_id, OWNER, signer, reader, writer)
    writer.write.assert_called_once()
