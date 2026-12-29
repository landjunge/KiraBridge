"""Local authority for exact, previously admitted OpenRouter text tasks."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import asdict
from pathlib import Path

from kirabridge.bridge_core.models import AgentInput, BridgeError, TaskRequest
from kirabridge.openrouter_models import OPENROUTER_FREE_MODELS
from kirabridge.permissions import decision
from kirabridge.security_manager import request_hash

AUDIENCE = "4allpass-local-openrouter-worker"
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")


def _hash(value):
    return hashlib.sha256(
        json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("ascii")
    ).hexdigest()


def public_enrollment(installation_id, public_key):
    if not isinstance(installation_id, str) or not _ID.fullmatch(installation_id):
        raise BridgeError("issuer_identity", "Invalid installation identity")
    return {
        "schema": "kirabridge-issuer-v1",
        "installation_id": installation_id,
        "public_key_hex": public_key.public_bytes_raw().hex(),
    }


def enrollment_fingerprint(descriptor):
    return _hash(descriptor)


def _approval_deadline(db, task, policy, now):
    manual = db.execute(
        """SELECT expires FROM approvals WHERE principal=? AND task_id=? AND request_hash=?
           AND used IS NOT NULL AND used <= ? ORDER BY expires""",
        (task["principal"], task["id"], task["request_hash"], task["accepted"]),
    ).fetchall()
    if manual:
        # No token material is selected. The earliest matching grant bounds any ambiguity.
        if manual[0][0] <= now:
            raise BridgeError("issuer_approval", "Exact-task approval expired")
        return int(manual[0][0])
    auto = db.execute(
        """SELECT 1 FROM audit WHERE kind='task.auto_approved' AND principal=? AND task_id=?
           AND json_extract(metadata,'$.request_hash')=?
           AND json_extract(metadata,'$.source')='principal_policy' AND at<=?""",
        (task["principal"], task["id"], task["request_hash"], task["accepted"]),
    ).fetchone()
    if not (auto and policy["automatic"]):
        raise BridgeError("issuer_approval", "No delegatable task approval")
    return int(task["lease_until"])


WORKER_MODELS = frozenset({"particle-ai/particle-1:free", "nvidia/nemotron-3-ultra-550b-a55b:free"})


def worker_scope(config, profile, model):
    """Select exactly one operator-owned vault lane. No caller-provided identity."""
    from kirabridge.bridge_core.config import is_vault_reference

    agent = config.agents[profile]
    route = (agent.openrouter_credential_routes or {}).get(model)
    if (
        model not in WORKER_MODELS
        or not route
        or len(route.sources) != 1
        or route.sources[0].fallback_on
        or not is_vault_reference(route.sources[0].reference)
        or agent.openrouter_max_prompt_bytes != 4096
        or agent.openrouter_max_output_tokens != 128
        or agent.openrouter_allow_paid
        or agent.openrouter_auto_free
        or agent.openrouter_fallback_models
        or agent.bridge_tools
        or agent.openrouter_mcp_tools
    ):
        raise BridgeError("issuer_scope", "Expected one free text route")
    matches = [
        dict(
            project_id=lane.project_id,
            workflow_id=lane.workflow_id,
            actor_id=str(member),
            account_id=account,
            consumer_id=lane.consumer_id,
        )
        for member, lane in config.workflow_control.openrouter_workers.items()
        if lane.profile == profile
        for account, ref in lane.accounts.items()
        if ref == route.sources[0].reference
    ]
    if (
        len(matches) != 1
        or matches[0]["project_id"] != "kiros-cli-owner"
        or matches[0]["consumer_id"] != "kiros"
    ):
        raise BridgeError("issuer_scope", "Expected one worker account")
    return matches[0]


def issue_accepted_openrouter(config, db, principal, task_id, owner, installation_id, private_key):
    """Trusted host API. Reads its own authority snapshot; callers supply no claims or content."""
    from protected_executor.cap1 import CapabilityClaims

    public_enrollment(installation_id, private_key.public_key())
    if not isinstance(principal, str) or not _ID.fullmatch(principal):
        raise BridgeError("issuer_admission", "Invalid principal")
    if db.in_transaction:
        raise BridgeError("issuer_admission", "Issuer requires an independent admission snapshot")
    db.execute("BEGIN")
    try:
        task = db.execute(
            "SELECT * FROM tasks WHERE id=? AND principal=?", (task_id, principal)
        ).fetchone()
        now = time.time()
        if (
            not task
            or task["state"] != "accepted"
            or task["operation"] != "agent.execute"
            or task["parent_id"] is not None
            or not task["receipt"]
            or not task["lease_owner"]
            or (owner is not None and task["lease_owner"] != owner)
            or (task["lease_until"] or 0) <= now
        ):
            raise BridgeError("issuer_admission", "Task has no active owned acceptance")
        evidence = json.loads(task["evidence"])
        if (
            evidence.get("receipt_id") != task["receipt"]
            or evidence.get("worker") != task["lease_owner"]
            or evidence.get("receiver") != "kirabridge.dispatcher"
        ):
            raise BridgeError("issuer_admission", "Dispatch receipt is unavailable")
        arguments = json.loads(task["args"])
        original = TaskRequest(
            task_id=task_id,
            operation=task["operation"],
            arguments=arguments,
            idempotency_key=task["idem"],
            parent_id=task["parent_id"],
        )
        if request_hash(original) != task["request_hash"]:
            raise BridgeError("issuer_integrity", "Task integrity check failed")
        args = AgentInput.model_validate(arguments)
        policy = decision(config, principal, "agent.execute")
        principal_config = config.principals.get(principal)
        agent = config.agents.get(args.agent)
        if (
            not policy["authorized"]
            or not principal_config
            or principal_config.team_only_execution
            or args.agent not in principal_config.agents
            or task["agent"] != args.agent
            or not agent
            or agent.kind != "openrouter_api"
            or agent.openrouter_allow_paid
            or args.model not in OPENROUTER_FREE_MODELS
            or not args.wait_for_reply
            or args.local_tools
            or args.mcp_grants
            or args.mcp_operations
            or args.mcp_read_roots
            or args.resume_session
            or not Path(args.cwd).is_absolute()
            or not any(
                Path(args.cwd).resolve().is_relative_to(Path(root).resolve())
                for root in principal_config.roots
            )
            or len(args.prompt.encode("utf-8")) > agent.openrouter_max_prompt_bytes
        ):
            raise BridgeError("issuer_scope", "Task does not match the protected text-worker scope")
        expiry = min(
            _approval_deadline(db, task, policy, now),
            int(task["lease_until"]),
            int(task["accepted"]) + 30,
            int(task["accepted"] + args.timeout),
        )
        issued = int(task["accepted"])
        if not issued <= time.time() < expiry:
            raise BridgeError("issuer_expired", "Task capability expired")
        request = {
            "issuer": installation_id,
            "audience": AUDIENCE,
            "principal": principal,
            "task_id": task_id,
            "attempt_id": task["receipt"],
            "task_request_sha256": task["request_hash"],
            "grant_ref": task["receipt"],
            "operation": "agent.execute",
            "agent": args.agent,
            "provider": "openrouter",
            "model": args.model,
            "prompt": args.prompt,
            "max_input_bytes": agent.openrouter_max_prompt_bytes,
            "max_output_tokens": agent.openrouter_max_output_tokens,
        }
        if principal == "kiros":
            request["worker_scope"] = worker_scope(config, args.agent, args.model)
        nonce = hashlib.sha256(task["receipt"].encode("ascii")).hexdigest()[:32]
        claims = CapabilityClaims(
            installation_id,
            task["receipt"],
            principal,
            _hash(request),
            AUDIENCE,
            nonce,
            issued,
            expiry,
            v="4AP-KB-1",
        )
        signature = private_key.sign(claims.signing_bytes()).hex()
        return {"request": request, "claims": asdict(claims), "signature": signature}
    finally:
        db.rollback()
