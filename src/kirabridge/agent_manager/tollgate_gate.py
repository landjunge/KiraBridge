"""Read-only TollGate budget gate, called once per agent run.

Only a user-set daily envelope reached by measured spend can deny a run. Every
other outcome (missing/unpinned TollGate, import error, exception, timeout)
is recorded as evidence. Groq requires an explicit allow. After the run its reported
cost is booked in TollGate's own ledger, so the envelope sees KiraBridge's spend.
A sealed team task may include its work reference. No keys, prompts or paths are sent.
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError

GATE_TIMEOUT_SECONDS = 2.0


def _windows_release_tollgate(package_path):
    """Windows package layout ``<root>/releases/<id>/src/kirabridge``: the TollGate pin
    of the package provenance, only when the installer verified that provenance."""
    release = Path(package_path).resolve().parents[2]
    if release.parent.name != "releases":
        return None
    try:
        manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("provenance_verified") is not True:
            return None
        provenance = json.loads((release / "provenance.json").read_text(encoding="utf-8"))
        return provenance.get("tollgate")
    except (OSError, ValueError, AttributeError):
        return None


def _release_tollgate_fingerprint():
    """The fingerprint the installer recorded for the TollGate it shipped, or None."""
    import kirabridge
    from kirabridge.platform_adapters.macos.system_identity import _release_document

    _, manifest, _ = _release_document(kirabridge.__file__)
    pin = (manifest or {}).get("tollgate") or _windows_release_tollgate(kirabridge.__file__)
    value = pin.get("package_sha256") if isinstance(pin, dict) else None
    return value if isinstance(value, str) and len(value) == 64 else None


class TollGatePackageMismatch(ValueError):
    """The configured package fingerprint differs from the installed package."""


def load_pinned_tollgate(settings):
    """Import the TollGate package only when its source matches an approved fingerprint.

    An operator pin in ``workflow_control`` takes precedence; only without one does the
    fingerprint the installer recorded in this release's release.json approve the
    TollGate it shipped.
    """
    from kirabridge.configured_workflow import package_fingerprint

    approved = settings.source_package_sha256 or _release_tollgate_fingerprint()
    if not approved:
        raise ValueError("pinned TollGate source required")
    spec = importlib.util.find_spec("tollgate")
    if (
        spec is None
        or not spec.submodule_search_locations
        or len(spec.submodule_search_locations) != 1
    ):
        raise ValueError("installed source package required")
    root = Path(next(iter(spec.submodule_search_locations))).resolve(strict=True)
    if package_fingerprint(root) != approved:
        raise TollGatePackageMismatch("installed source differs from approved package")
    import tollgate

    return tollgate


def _local_budget_host():
    import sys

    return sys.platform == "darwin"


def require_paid_contract(settings):
    """Check the local ledger role and capabilities before any reservation or limit update."""
    import inspect

    if not _local_budget_host():
        raise ValueError("catalog-only host")
    load_pinned_tollgate(settings)
    from tollgate.workflow_control import Quote, WorkflowControl

    try:
        inspect.signature(Quote).bind(*([None] * 6), credential_ref_sha256=None)
        for method in ("reserve", "reserve_after_denial", "dispatch"):
            operation = getattr(WorkflowControl, method, None)
            if not callable(operation):
                raise ValueError("incomplete paid contract")
            inspect.signature(operation).bind(None, None, None)
    except TypeError as exc:
        raise ValueError("incompatible paid contract") from exc


def load_pinned_agent_gate(settings):
    """Load tollgate.agent_gate only from the pinned, fingerprint-checked package."""
    load_pinned_tollgate(settings)
    from tollgate import agent_gate as module

    return module.agent_gate


def load_pinned_usage_recorder(settings):
    """TollGate's own ledger writer, from the same fingerprint-checked package."""
    load_pinned_tollgate(settings)
    from tollgate import usage_ledger

    return usage_ledger.record_usage


def read_budget_status(settings):
    """Read accounting through the fingerprint-checked TollGate package."""
    import sqlite3

    from kirabridge.bridge_core.models import BridgeError

    try:
        load_pinned_tollgate(settings)
        from tollgate.mcp_accounting import budget_status
    except (ImportError, OSError, ValueError):
        raise BridgeError(
            "tollgate_budget_unavailable", "Pinned TollGate budget support is unavailable"
        ) from None
    try:
        return budget_status()
    except (OSError, sqlite3.Error, ValueError):
        raise BridgeError(
            "tollgate_budget_unavailable", "TollGate accounting state could not be read"
        ) from None


def write_budget_policy(settings, arguments):
    """Apply one explicitly authorized policy in the pinned TollGate store."""
    import sqlite3

    from pydantic import ValidationError

    from kirabridge.bridge_core.models import BridgeError

    if not _local_budget_host():
        raise BridgeError("tollgate_catalog_only", "This host provides catalog data only")

    try:
        load_pinned_tollgate(settings)
        from tollgate.mcp_accounting import set_budget_policy
    except (ImportError, OSError, ValueError):
        raise BridgeError(
            "tollgate_budget_unavailable", "Pinned TollGate budget support is unavailable"
        ) from None
    try:
        return set_budget_policy(**arguments)
    except ValidationError:
        raise BridgeError("invalid_arguments", "Invalid TollGate budget policy") from None
    except (OSError, sqlite3.Error, ValueError):
        raise BridgeError(
            "tollgate_budget_write_failed", "TollGate did not confirm the budget policy update"
        ) from None


def read_account_balance(settings, account_id, credential_ref):
    """Read the selected account's last proven snapshot from the pinned ledger."""
    import sqlite3

    try:
        load_pinned_tollgate(settings)
        from tollgate.accounting.balances import read_openrouter_balance

        return read_openrouter_balance(account_id, credential_ref=credential_ref)
    except (ImportError, OSError, sqlite3.Error, ValueError):
        return {"account_id": account_id, "status": "unavailable"}


def worker_budget(
    config,
    *,
    workspace_id,
    member_id,
    expected_binding=None,
    limit_microusd=None,
    authorize_increase=False,
):
    """Use only the operator-configured lane that also scopes paid worker dispatch."""
    from uuid import UUID

    from kirabridge.bridge_core.models import BridgeError, UncertainExecution, digest

    member = UUID(member_id)
    workspace = UUID(workspace_id)
    settings = config.workflow_control
    lane = settings.openrouter_workers.get(member)
    if lane is None or lane.workspace_id != workspace:
        raise BridgeError(
            "tollgate_worker_budget_unbound", "No TollGate budget is bound to this worker"
        )
    if not _local_budget_host():
        raise BridgeError("tollgate_catalog_only", "This host provides catalog data only")
    if not lane.accounts or len(set(lane.accounts.values())) != len(lane.accounts):
        raise BridgeError("tollgate_worker_budget_unbound", "Ambiguous account binding")
    profile = config.agents.get(lane.profile)
    if profile is None or profile.kind != "openrouter_api":
        raise BridgeError("tollgate_worker_budget_unbound", "The worker API profile is unavailable")
    selected = {
        "workspace_id": str(workspace),
        "member_id": str(member),
        "project_id": lane.project_id,
        "workflow_id": lane.workflow_id,
        "consumer_id": lane.consumer_id,
    }
    binding = digest({**selected, "profile": lane.profile, "accounts": lane.accounts})
    if limit_microusd is not None and expected_binding != binding:
        raise BridgeError("tollgate_worker_budget_changed", "The worker budget binding changed")

    try:
        require_paid_contract(settings)
        from tollgate.workflow_control import ControlError, WorkflowControl, WorkflowScope

        control = WorkflowControl()
        scope = WorkflowScope(lane.project_id, lane.workflow_id)
    except (ImportError, OSError, ValueError):
        raise BridgeError(
            "tollgate_worker_budget_unavailable",
            "Pinned TollGate worker budget support is unavailable",
        ) from None

    if limit_microusd is not None:
        try:
            control.configure_budget(
                scope,
                str(member),
                lane.consumer_id,
                limit_microusd,
                authorize_increase=authorize_increase,
            )
        except ControlError:
            raise BridgeError(
                "tollgate_worker_budget_refused",
                "TollGate refused the worker budget update",
            ) from None
        except (OSError, ValueError):
            raise UncertainExecution(
                "tollgate_worker_budget_unknown",
                "TollGate did not confirm the worker budget update",
            ) from None
    try:
        status = control.status(scope)
        budget = next((row for row in status["budgets"] if row["actor_id"] == str(member)), None)
    except (ControlError, OSError, ValueError):
        if limit_microusd is not None:
            raise UncertainExecution(
                "tollgate_worker_budget_unknown",
                "TollGate worker budget readback failed",
            ) from None
        raise BridgeError(
            "tollgate_worker_budget_unavailable",
            "TollGate worker budget could not be read",
        ) from None

    if limit_microusd is not None and (
        budget is None
        or budget["consumer_id"] != lane.consumer_id
        or budget["limit"] != limit_microusd
    ):
        raise UncertainExecution(
            "tollgate_worker_budget_unknown",
            "TollGate worker budget readback differs from request",
        )
    if budget is not None and budget["consumer_id"] != lane.consumer_id:
        raise BridgeError(
            "tollgate_worker_budget_changed", "The ledger belongs to a different consumer"
        )
    return {**selected, "binding": binding, "stopped": status["stopped"], "budget": budget}


def admission_state(settings, *, frozen=None):
    """Read or change TollGate gateway admission in the local runtime."""
    from kirabridge.bridge_core.models import BridgeError, UncertainExecution

    try:
        load_pinned_tollgate(settings)
        from tollgate.freeze import freeze_status, set_frozen

        status = freeze_status(create_missing=False)
    except (ImportError, OSError, TypeError, ValueError):
        raise BridgeError(
            "tollgate_admission_unavailable", "Pinned TollGate admission state is unavailable"
        ) from None

    changed = False
    if frozen is not None:
        if status["source"] != "config" or status["config_corrupt"]:
            raise BridgeError(
                "tollgate_admission_not_writable",
                "TollGate admission is controlled by an override or the configuration is corrupt",
            )
        if status["frozen"] is not frozen:
            try:
                set_frozen(frozen, reason="KiraBridge admission control", by="kirabridge")
                status = freeze_status(create_missing=False)
            except (OSError, ValueError):
                raise UncertainExecution(
                    "tollgate_admission_unknown", "TollGate did not confirm the admission change"
                ) from None
            if status["source"] != "config" or status["frozen"] is not frozen:
                raise UncertainExecution(
                    "tollgate_admission_unknown", "TollGate admission readback differs from request"
                )
            changed = True

    return {
        "frozen": status["frozen"],
        "source": status["source"],
        "allow_system_when_frozen": status["allow_system_when_frozen"],
        "changed": changed,
    }


def _spend(evidence):
    """(usd, tokens_in, tokens_out) to book, or None when the run reported nothing.

    A reported 0 USD books no tokens, so TollGate never estimates a cost for free runs;
    an unknown cost books the tokens and lets TollGate estimate conservatively.
    """
    if not isinstance(evidence, dict):
        return None
    tin, tout = evidence.get("prompt_tokens"), evidence.get("completion_tokens")
    tin = tin if type(tin) is int and tin >= 0 else 0
    tout = tout if type(tout) is int and tout >= 0 else 0
    raw = evidence.get("reported_cost_usd")
    if raw is None and evidence.get("adapter") == "groq_api":
        # Without the catalogue estimate TollGate falls back to generic token rates.
        raw = evidence.get("estimated_cost_usd")
    try:
        usd = float(raw) if raw is not None and not isinstance(raw, bool) else None
    except (TypeError, ValueError):
        usd = None
    if usd is not None and not (usd >= 0 and usd < 1e6):
        usd = None
    if usd is None:
        return (0.0, tin, tout) if tin or tout else None
    return (usd, tin, tout) if usd > 0 else (0.0, 0, 0)


async def record_spend(loader, consumer, result, *, work_id=None):
    """Book one finished run once in TollGate's ledger; never raises or blocks the result.

    Returns "recorded", "skipped" (nothing reported or recorder unavailable) or "unknown"
    (timeout or error after dispatch; it is never repeated).
    """
    evidence = result.get("evidence") if isinstance(result, dict) else None
    spend = _spend(evidence)
    if spend is None:
        return "skipped"
    usd, tin, tout = spend
    provider = {"openrouter_api": "openrouter", "groq_api": "groq"}.get(
        evidence.get("adapter"), "kirabridge"
    )

    def call():
        recorder = loader()
        # Negotiate before the one booking. A TypeError can occur after a ledger write.
        origin = {}
        if work_id is not None:
            try:
                parameter = inspect.signature(recorder).parameters.get("work_id")
            except (TypeError, ValueError):
                parameter = None
            if parameter and parameter.kind in (
                inspect.Parameter.KEYWORD_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ):
                origin["work_id"] = work_id
        try:
            recorder(
                provider,
                op="agent_run",
                usd=usd,
                tokens_in=tin,
                tokens_out=tout,
                consumer=consumer,
                meta={"source": "kirabridge"},
                **origin,
            )
        except Exception:  # noqa: BLE001 - a write may already have reached the ledger
            return "unknown"
        return "recorded"

    try:
        return await asyncio.wait_for(asyncio.to_thread(call), timeout=GATE_TIMEOUT_SECONDS)
    except TimeoutError:
        return "unknown"
    except Exception:  # noqa: BLE001 - bookkeeping never changes a finished run
        return "skipped"


def _unavailable(stage=None):
    note = {
        "decision": "unavailable",
        "reason": "tollgate_unavailable",
        "limit_source": "unavailable",
        "plan_exhausted": False,
    }
    if stage is not None:
        note["diagnostic_stage"] = stage
    return note


def _plan_exhausted(decision):
    """TollGate reports an exhausted, fresh plan as plan.limit_status/fresh and the reason."""
    plan = decision.get("plan")
    return decision.get("reason") == "plan_exhausted_observed" or (
        isinstance(plan, dict)
        and plan.get("limit_status") == "exhausted"
        and plan.get("fresh") is True
    )


async def check_budget(loader, consumer):
    """Return the evidence note; raise BridgeError only for a user-set limit reached.

    Loading the pinned package and calling the gate both run in one worker thread under
    one timeout, and every answer is validated inside the same protected section, so a
    slow, broken or malformed TollGate can only fail open.
    """

    def call():
        try:
            gate = loader()
        except Exception:  # noqa: BLE001 - record only the fixed stage
            return None, _unavailable("load_failed")
        try:
            return gate(consumer), None
        except Exception:  # noqa: BLE001 - an unreported provider exception remains unclassified
            return None, _unavailable()

    try:
        decision, unavailable = await asyncio.wait_for(
            asyncio.to_thread(call), timeout=GATE_TIMEOUT_SECONDS
        )
    except TimeoutError:
        return _unavailable("deadline")
    except Exception:  # noqa: BLE001 - dispatch failures remain unclassified
        return _unavailable()
    if unavailable is not None:
        return unavailable

    deny = None
    try:
        if not isinstance(decision, dict):
            raise TypeError("answer is not a mapping")
        verdict = decision.get("decision")
        if not isinstance(verdict, str) or verdict not in {"allow", "unknown", "deny"}:
            raise ValueError("unknown decision")
        day = decision.get("day")
        if day is not None and not isinstance(day, dict):
            raise TypeError("day is not a mapping")
        day = day or {}
        note = {
            "decision": verdict,
            "reason": str(decision.get("reason", ""))[:300],
            "limit_source": decision.get("limit_source"),
            "plan_exhausted": _plan_exhausted(decision),
        }
        if (
            verdict == "unknown"
            and note["reason"] == "tollgate_unavailable"
            and note["limit_source"] == "unavailable"
        ):
            return _unavailable("provider_unavailable")
        if verdict == "deny" and note["limit_source"] == "user_envelope":
            deny = (
                f"Daily budget for {consumer} reached: spent {day.get('spent_usd')} "
                f"of {day.get('limit_usd')} USD (TollGate)"
            )
    except Exception:  # noqa: BLE001 - nothing blocks without a user-set limit
        return _unavailable("invalid_reply")
    if deny is not None:
        raise BridgeError("tollgate_budget_reached", deny)
    return note
