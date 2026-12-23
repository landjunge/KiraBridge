"""Optional offline handoff for one synthetic provider operation on a claimed KiraBridge task."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import asdict

from kirabridge.bridge_core.models import BridgeError, TaskRequest, UncertainExecution
from kirabridge.security_manager import request_hash

_AGENT = "openrouter-fixture"
_MODEL = "fixture-openrouter-model"
_OWNER = "kirabridge-fixture-worker"


def issue_fixture_handoff(bridge, principal, task_id, owner, private_key):
    """Called by the trusted fixture worker with its ephemeral signer, never an RPC parameter."""
    from protected_executor.cap1 import CapabilityClaims

    policy = bridge.security.principal(principal, "agent.execute")
    bridge.security.authorize(principal, "agent.execute")
    with bridge.store.transaction():
        task = bridge.store.get(task_id, principal, resolve_output=False)
        now = time.time()
        if (
            task["state"] != "accepted"
            or not task["accepted"]
            or not task["receipt"]
            or owner != _OWNER
            or task["lease_owner"] != owner
            or (task["lease_until"] or 0) <= now
        ):
            raise BridgeError("fixture_admission", "Expected a currently claimed fixture task")
        args = task["args"]
        if (
            task["operation"] != "agent.execute"
            or task["parent_id"] is not None
            or policy.team_only_execution
            or _AGENT not in policy.agents
            or set(args) != {"agent", "model", "prompt", "cwd"}
            or args["agent"] != _AGENT
            or args["model"] != _MODEL
            or args["prompt"] != "synthetic request"
            or args["cwd"] not in policy.roots
        ):
            raise BridgeError("fixture_scope", "Task falls outside the offline fixture")
        original = TaskRequest(
            task_id=task["id"],
            operation=task["operation"],
            arguments=args,
            idempotency_key=task["idem"],
            parent_id=task["parent_id"],
        )
        if request_hash(original) != task["request_sha256"]:
            raise BridgeError("fixture_integrity", "Stored task differs from its admission")
        request = {
            "issuer": "kirabridge-fixture",
            "audience": "openrouter-fixture-host",
            "principal": principal,
            "task_id": task_id,
            "attempt_id": task["receipt"],
            "task_request_sha256": task["request_sha256"],
            "grant_ref": "openrouter-fixture-grant",
            "operation": original.operation,
            "agent": _AGENT,
            "provider": "openrouter",
            "model": _MODEL,
            "prompt": args["prompt"],
            "max_input_bytes": 32,
            "max_output_bytes": 8,
        }
        encoded = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(encoded.encode("ascii")).hexdigest()
        # Stable for this receipt, so rereading one accepted task cannot mint another use.
        nonce = hashlib.sha256(task["receipt"].encode("ascii")).hexdigest()[:32]
        issued = int(task["accepted"])
        expiry = min(issued + 30, int(task["lease_until"]))
        if not issued <= now < expiry:
            raise BridgeError("fixture_expired", "Fixture admission expired")
        claims = CapabilityClaims(
            request["issuer"],
            request["grant_ref"],
            principal,
            digest,
            request["audience"],
            nonce,
            issued,
            expiry,
        )
        signature = private_key.sign(claims.signing_bytes()).hex()
        return {"request": request, "claims": asdict(claims), "signature": signature}


async def execute_fixture_handoff(bridge, principal, task_id, owner, private_key, reader, writer):
    """Consume one dedicated pipe pair already connected by the trusted fixture launcher."""
    raw = bytearray()
    try:
        packet = issue_fixture_handoff(bridge, principal, task_id, owner, private_key)
        async with asyncio.timeout(10):
            writer.write(json.dumps(packet, allow_nan=False).encode("ascii") + b"\n")
            await writer.drain()
            writer.close()  # One packet; host exits on EOF after its reply.
            while len(raw) <= 512:
                chunk = await reader.read(513 - len(raw))
                if not chunk:
                    break
                raw.extend(chunk)
        if len(raw) > 512 or not raw.endswith(b"\n") or raw.count(b"\n") != 1:
            raise ValueError
        # Parse the one-level result as pairs so duplicate fields cannot mask an error.
        pairs = json.loads(raw, object_pairs_hook=tuple)
        if not isinstance(pairs, tuple):
            raise ValueError
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
    except (ValueError, TypeError, OSError, TimeoutError, RecursionError):
        raise UncertainExecution(
            "fixture_unknown", "Fixture response could not be confirmed"
        ) from None
    finally:
        writer.close()
    if result == {"provider": "openrouter", "model": _MODEL, "result": "OK"}:
        return result
    if result == {"error": "vault_locked"}:
        raise BridgeError("vault_locked", "Fixture vault is locked")
    if result == {"error": "capability_nonce_used"}:
        raise UncertainExecution("capability_nonce_used", "Fixture attempt already consumed")
    raise UncertainExecution("fixture_unknown", "Fixture response could not be confirmed")
