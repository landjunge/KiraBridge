"""One OpenRouter send per account-bound TollGate reservation."""

import asyncio
import hashlib
import json
import threading
from dataclasses import dataclass, replace
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from kirabridge.agent_manager.tollgate_gate import require_paid_contract
from kirabridge.bridge_core.config import is_vault_reference
from kirabridge.bridge_core.models import BridgeError, UncertainExecution, digest
from kirabridge.model_router.credentials import CredentialIdentity


@dataclass(frozen=True)
class OpenRouterBudgetGrant:
    """Trusted local mapping of an authenticated worker to an existing TollGate lane."""

    project_id: str
    workflow_id: str
    actor_id: str
    consumer_id: str
    account_id: str
    credential_ref: str


def _microusd(value):
    rounded = value.quantize(Decimal("0.000001"), rounding=ROUND_CEILING)
    return int(rounded * 1_000_000)


def _unique_provider_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate fields in provider response")
    return value


def _verified_cost(raw, model):
    """Use only the authenticated OpenRouter response metadata, never model text."""
    try:
        response = json.loads(raw, parse_float=Decimal, object_pairs_hook=_unique_provider_object)
        if response["model"] != model or not isinstance(response["id"], str) or not response["id"]:
            return None
        cost = Decimal(str(response["usage"]["cost"]))
        if not cost.is_finite() or not 0 <= cost <= Decimal(10**9):
            return None
    except (ValueError, KeyError, TypeError, InvalidOperation, RecursionError):
        return None
    return _microusd(cost), digest({"provider": "openrouter", "id": response["id"]})


class BudgetDenied(BridgeError):
    """Private continuation receipt for the active adapter conversation."""

    def __init__(self, call_id, receipt):
        super().__init__("tollgate_budget_denied", "TollGate denied this paid call")
        self.call_id = call_id
        self.attempt_id = receipt["attempt_id"]
        self.resumable = receipt["reason_code"] in {
            "BUDGET_EXCEEDED",
            "ADMISSION_DENIED",
            "DAY_LIMIT_DENIED",
        }


class TollGateOpenRouterDispatcher:
    """Gate the existing async transport using TollGate's synchronous send barrier."""

    def __init__(self, settings, grant_for):
        self.settings = settings
        self.grant_for = grant_for

    async def __call__(
        self,
        *,
        task,
        model,
        turn,
        quote_usd,
        request_hash,
        credential_identity,
        selected_reference,
        send,
        resume_after: BudgetDenied | None = None,
    ):
        try:
            grant = self.grant_for(task, model)
        except Exception:
            grant = None
        if (
            not isinstance(grant, OpenRouterBudgetGrant)
            or not isinstance(credential_identity, CredentialIdentity)
            or credential_identity.agent_id != grant.actor_id
            or selected_reference != grant.credential_ref
        ):
            raise BridgeError(
                "tollgate_required", "Paid OpenRouter account or worker is unconfirmed"
            )

        loop = asyncio.get_running_loop()
        guard = threading.Lock()
        cancelled = False
        pending = None

        vault = is_vault_reference(grant.credential_ref)

        def guarded_send(attempt_id):
            nonlocal pending
            with guard:
                if cancelled:
                    raise RuntimeError("Dispatch cancelled")
                pending = asyncio.run_coroutine_threadsafe(
                    send(grant.credential_ref, grant=grant, attempt_id=attempt_id)
                    if vault
                    else send(grant.credential_ref),
                    loop,
                )
            return pending.result()

        def dispatch():
            try:
                require_paid_contract(self.settings)
                from tollgate.workflow_control import (
                    AttemptIdentity,
                    Quote,
                    WorkflowControl,
                    WorkflowScope,
                )

                scope = WorkflowScope(grant.project_id, grant.workflow_id)
                attempt_id = digest({"task": task["id"], "turn": turn})
                identity = AttemptIdentity(
                    scope, task["id"], grant.actor_id, grant.consumer_id, attempt_id, request_hash
                )
                quote = Quote(
                    "4allpass-openrouter-chat-v1" if vault else "kirabridge-openrouter-text-v1",
                    "openrouter",
                    "chat",
                    grant.account_id,
                    _microusd(quote_usd),
                    "provider-price-ceiling-v1",
                    credential_ref_sha256=hashlib.sha256(grant.credential_ref.encode()).hexdigest(),
                )
                control = WorkflowControl(registered_quotes={quote.adapter_id: quote})
                if resume_after is None:
                    receipt = control.reserve(identity, quote)
                else:
                    if resume_after.call_id != attempt_id:
                        raise ValueError("Continuation belongs to a different subcall")
                    previous = replace(identity, attempt_id=resume_after.attempt_id)
                    identity, receipt = control.reserve_after_denial(previous, quote)
            except Exception:
                raise BridgeError(
                    "tollgate_required", "TollGate could not reserve this paid call"
                ) from None
            if receipt.get("dispatch_started"):
                raise UncertainExecution(
                    "provider_attempt_recorded", "Paid attempt already reached dispatch"
                )
            if receipt["state"] != "RESERVED":
                raise BudgetDenied(attempt_id, receipt)

            raw = None

            def send_once():
                nonlocal raw
                raw = guarded_send(identity.attempt_id)

            try:
                with guard:
                    can_dispatch = not cancelled
                if not can_dispatch:
                    control.release(identity)
                    return None
                receipt = control.dispatch(identity, send_once)
                if receipt["state"] == "CANCELLED_NO_SEND":
                    raise BudgetDenied(attempt_id, receipt)
                evidence = _verified_cost(raw, model) if raw is not None else None
                if evidence is not None:
                    cost, evidence_id = evidence
                    settlement = control.settle(identity, cost, evidence_id, evidence_id)
                    if settlement["reason_code"] == "ACCOUNTING_MISMATCH":
                        raise BridgeError(
                            "provider_paid_budget", "TollGate recorded a cost above the reservation"
                        )
                    return raw
            except BridgeError:
                raise
            except Exception:
                pass
            raise UncertainExecution(
                "provider_cost_unconfirmed", "Paid request or final cost is unconfirmed"
            ) from None

        try:
            return await asyncio.to_thread(dispatch)
        except asyncio.CancelledError:
            with guard:
                cancelled = True
                if pending is not None:
                    pending.cancel()
            raise
