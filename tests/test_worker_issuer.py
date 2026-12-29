import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import request

from kirabridge.agent_manager.issuer_operator import _identity
from kirabridge.agent_manager.worker_issuer import (
    AUDIENCE,
    enrollment_fingerprint,
    issue_accepted_openrouter,
    public_enrollment,
)
from kirabridge.bridge_core.config import AgentConfig
from kirabridge.bridge_core.models import BridgeError
from kirabridge.openrouter_models import OPENROUTER_DEFAULT_MODEL

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX issuer boundary")


@pytest.fixture
def issuer(bridge, tmp_path, monkeypatch):
    source = os.environ.get("KIRABRIDGE_TEST_4ALLPASS_SOURCE")
    if not source:
        pytest.skip("Set KIRABRIDGE_TEST_4ALLPASS_SOURCE to the enrolled receiver checkout")
    monkeypatch.syspath_prepend(str(Path(source).resolve()))
    # Provision an independent test identity in a fresh private directory; no installed state.
    temp = tmp_path / "isolated-test-issuer"
    temp.mkdir(mode=0o700)
    ident, signer = _identity(temp, create=True)
    bridge.config.agents["openrouter"] = AgentConfig(kind="openrouter_api")
    policy = bridge.config.principals["local"]
    policy.agents = ["openrouter"]
    task = request(
        "agent.execute",
        {
            "agent": "openrouter",
            "model": OPENROUTER_DEFAULT_MODEL,
            "prompt": "synthetic request",
            "cwd": policy.roots[0],
        },
    )
    return ident, signer, task, temp


def packet(bridge, issuer):
    ident, signer, task, _ = issuer
    return issue_accepted_openrouter(
        bridge.config,
        bridge.store.db,
        "local",
        task.task_id,
        "kirabridge-vault-worker",
        ident,
        signer,
    )


@pytest.mark.parametrize("mode", ["manual", "automatic"])
def test_registered_identity_and_real_admission(bridge, issuer, mode):
    from cryptography.exceptions import InvalidSignature
    from protected_executor.cap1 import CapabilityClaims

    ident, key, task, temp = issuer
    d = public_enrollment(ident, key.public_key())
    ident2, reloaded = _identity(temp, create=True)
    assert d == public_enrollment(ident2, reloaded.public_key())
    assert len(enrollment_fingerprint(d)) == 64
    bridge.config.principals["local"].approval_mode = mode
    bridge.submit(
        "local", task, bridge.security.grant("local", task, ttl=12) if mode == "manual" else ""
    )
    accepted = bridge.store.claim_exact("kirabridge-vault-worker", 60, task.task_id)
    proof = packet(bridge, issuer)
    claims = CapabilityClaims(**proof["claims"])
    assert claims.aud == AUDIENCE and claims.capability_id == ident
    assert claims.grant_ref == accepted["receipt"]
    assert packet(bridge, issuer) == proof
    if mode == "manual":
        deadline = bridge.store.db.execute("SELECT expires FROM approvals").fetchone()[0]
        assert claims.expires_at <= deadline
    assert claims.expires_at <= accepted["lease_until"]
    encoded = json.dumps(proof["request"], sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(encoded).hexdigest() == claims.request_hash
    signature = bytes.fromhex(proof["signature"])
    reloaded.public_key().verify(signature, claims.signing_bytes())
    with pytest.raises(InvalidSignature):
        reloaded.public_key().verify(signature, replace(claims, v="4AP-CAP-1").signing_bytes())


@pytest.mark.parametrize(
    "case",
    [
        "pending",
        "queued",
        "wrong_owner",
        "missing_grant",
        "expired_grant",
        "revoked_agent",
        "wrong_model",
        "expired_lease",
        "altered_task",
        "changed_receipt",
    ],
)
def test_no_issuer_on_missing_authority_or_scope(bridge, issuer, case):
    _, _, task, _ = issuer
    if case == "wrong_model":
        task.arguments["model"] = "unreviewed:free"
    if case == "pending":
        bridge.prepare("local", task)
    else:
        bridge.submit("local", task, bridge.security.grant("local", task))
        if case != "queued":
            owner = "other" if case == "wrong_owner" else "kirabridge-vault-worker"
            bridge.store.claim_exact(owner, 60, task.task_id)
    db = bridge.store.db
    updates = {
        "missing_grant": "DELETE FROM approvals",
        "expired_grant": "UPDATE approvals SET expires=1",
        "altered_task": "UPDATE tasks SET idem='other'",
        "changed_receipt": "UPDATE tasks SET receipt='other'",
        "expired_lease": "UPDATE tasks SET lease_until=1",
    }
    if case in updates:
        db.execute(updates[case])
    if case == "revoked_agent":
        bridge.config.principals["local"].agents.clear()
    with pytest.raises(BridgeError):
        packet(bridge, issuer)


def test_permissive_private_seed_is_refused(issuer):
    _, _, _, temp = issuer
    (temp / "identity.v1").chmod(0o640)
    with pytest.raises(PermissionError):
        _identity(temp)


def test_public_enrollment_and_receiver_on_actual_task(bridge, issuer, tmp_path):
    from protected_executor import installed_issuer
    from protected_executor.contracts import Rejected
    from protected_executor.replay import ConsumedNonces

    ident, key, task, _ = issuer
    actual_worker_owner = bridge.tasks.owner
    bridge.submit("local", task, bridge.security.grant("local", task))
    bridge.store.claim_exact(actual_worker_owner, 60, task.task_id)
    pin = tmp_path / "synthetic-receiver"
    pin.mkdir(mode=0o700)
    directory = os.open(pin, os.O_RDONLY | os.O_DIRECTORY)
    try:
        descriptor = public_enrollment(ident, key.public_key())
        installed_issuer._enroll(
            directory,
            os.getuid(),
            json.dumps(descriptor).encode(),
            enrollment_fingerprint(descriptor),
        )
        verifier = installed_issuer._verifier(
            directory, os.getuid(), ConsumedNonces(pin / "spent").consume
        )
        result = issue_accepted_openrouter(
            bridge.config, bridge.store.db, "local", task.task_id, None, ident, key
        )
        checked, expiry = installed_issuer._claim(result, verifier)
        assert checked == result["request"] and expiry == result["claims"]["expires_at"]
        with pytest.raises(Rejected, match="capability_nonce_used"):
            installed_issuer._claim(result, verifier)
    finally:
        os.close(directory)


def test_same_public_identity_from_fresh_process(issuer):
    import subprocess
    import sys

    ident, signer, _, temp = issuer
    code = """
import json, sys
from pathlib import Path
# -I ignores PYTHONPATH. Pin this test child to the same checkout as its parent.
sys.path.insert(0, sys.argv[2])
from kirabridge.agent_manager.issuer_operator import _identity
from kirabridge.agent_manager.worker_issuer import public_enrollment
identifier, key = _identity(Path(sys.argv[1]))
print(json.dumps(public_enrollment(identifier, key.public_key())))
"""
    other = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            code,
            str(temp),
            str(Path(__file__).resolve().parents[1] / "src"),
        ],
        capture_output=True,
        check=True,
        text=True,
        timeout=10,
    )
    assert json.loads(other.stdout) == public_enrollment(ident, signer.public_key())


def test_same_uid_cannot_attest(tmp_path):
    from kirabridge.agent_manager.issuer_operator import _authority

    with pytest.raises(PermissionError):
        _authority({"admission_uid": 1000, "worker_uid": 1000}, tmp_path)


def test_kiros_worker_scope_signed_before_running(bridge, issuer, monkeypatch, tmp_path):
    from uuid import uuid4

    from protected_executor import installed_issuer
    from protected_executor.contracts import Rejected
    from protected_executor.replay import ConsumedNonces

    from kirabridge.bridge_core.config import OpenRouterWorkerBudget

    ident, key, task, _ = issuer
    model = OPENROUTER_DEFAULT_MODEL
    ref = "4allpass:" + "ab" * 32
    actor = uuid4()
    cfg = bridge.config
    cfg.principals["kiros"] = cfg.principals["local"].model_copy(deep=True)
    cfg.agents["openrouter"] = AgentConfig(
        kind="openrouter_api",
        model=model,
        openrouter_fallback_models=[],
        openrouter_max_output_tokens=128,
        openrouter_max_prompt_bytes=4096,
        openrouter_credential_routes={model: {"sources": [{"reference": ref}]}},
    )
    lane = OpenRouterWorkerBudget(
        workspace_id=uuid4(),
        profile="openrouter",
        project_id="kiros-cli-owner",
        workflow_id="worker",
        consumer_id="kiros",
        accounts={"A": ref},
    )
    cfg.workflow_control.openrouter_workers[actor] = lane
    monkeypatch.setattr(
        bridge.tasks, "_credential_session_active", lambda p, s: p == "kiros" and s == "test"
    )
    bridge.submit("kiros", task, bridge.security.grant("kiros", task), credential_session="test")
    bridge.store.claim_exact(bridge.tasks.owner, 60, task.task_id)

    def sign():
        return issue_accepted_openrouter(
            cfg, bridge.store.db, "kiros", task.task_id, None, ident, key
        )

    packet = sign()
    scope = packet["request"]["worker_scope"]
    assert scope == dict(
        actor_id=str(actor),
        project_id="kiros-cli-owner",
        consumer_id="kiros",
        workflow_id="worker",
        account_id="A",
    )
    cfg.workflow_control.openrouter_workers[uuid4()] = lane
    with pytest.raises(BridgeError):
        sign()
    pin = tmp_path / "receiver"
    pin.mkdir(mode=0o700)
    directory = os.open(pin, os.O_RDONLY | os.O_DIRECTORY)
    try:
        descriptor = public_enrollment(ident, key.public_key())
        installed_issuer._enroll(
            directory,
            os.getuid(),
            json.dumps(descriptor).encode(),
            enrollment_fingerprint(descriptor),
        )
        verifier = installed_issuer._verifier(
            directory, os.getuid(), ConsumedNonces(pin / "spent").consume
        )
        altered = json.loads(json.dumps(packet))
        altered["request"]["worker_scope"]["account_id"] = "B"
        with pytest.raises(Rejected):
            installed_issuer._claim(altered, verifier)
        assert installed_issuer._claim(packet, verifier)[0] == packet["request"]
    finally:
        os.close(directory)
