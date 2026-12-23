"""TollGate daily-budget gate at the single AgentManager.execute hook (fake TollGate)."""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from kirabridge.agent_manager import AgentManager, tollgate_gate
from kirabridge.bridge_core.config import AgentConfig, Config
from kirabridge.bridge_core.models import AgentInput, BridgeError, digest


def verdict(decision, source="none", plan=None, reason="r"):
    return {
        "decision": decision,
        "reason": reason,
        "limit_source": source,
        "day": {"spent_usd": 5.2, "limit_usd": 5.0, "usd_kind": "measured"},
        "plan": plan,
        "valid_until": None,
    }


class Harness:
    def __init__(self, tmp_path, gate, **config):
        self.calls, self.runs = [], []
        self.manager = AgentManager(Config(**config), None)
        harness = self

        class Adapter:
            interface_version = "1"

            async def execute(self, task, args, config, roots, running, progress):
                harness.runs.append(task["id"])
                return {"success": True, "text": "ok", "evidence": {"adapter": "fake"}}

        def fake_gate(consumer):
            self.calls.append(consumer)
            if isinstance(gate, BaseException):
                raise gate
            if callable(gate):
                return gate(consumer)
            return gate

        self.manager.adapters["opencode_http"] = Adapter()
        self.manager.config.agents["grok"] = AgentConfig(
            kind="opencode_http",
            model="m/x",
            server_url="http://127.0.0.1:1",
            server_username_env="U",
            server_password_env="P",
        )
        self.manager.tollgate_loader = lambda: fake_gate
        self.principal = SimpleNamespace(
            agents=["grok"], permission_level=None, roots=[str(tmp_path)], capabilities=[]
        )
        self.args = AgentInput(agent="grok", prompt="p", cwd=str(tmp_path), timeout=5)

    async def run(self, task_id="t1"):
        return await self.manager.execute(
            {"id": task_id, "principal": "local"},
            self.args,
            self.principal,
            AsyncMock(),
            AsyncMock(),
        )


async def test_deny_from_user_envelope_blocks_the_run(tmp_path):
    h = Harness(tmp_path, verdict("deny", "user_envelope"))
    with pytest.raises(BridgeError) as raised:
        await h.run()
    assert raised.value.code == "tollgate_budget_reached"
    assert "grok" in str(raised.value) and "5.2" in str(raised.value) and "5.0" in str(raised.value)
    assert h.runs == [] and h.calls == ["grok"]


async def test_allow_runs_with_evidence(tmp_path):
    h = Harness(tmp_path, verdict("allow", "user_envelope"))
    result = await h.run()
    assert h.runs == ["t1"]
    assert result["evidence"]["tollgate"] == {
        "decision": "allow",
        "reason": "r",
        "limit_source": "user_envelope",
        "plan_exhausted": False,
    }


async def test_unknown_runs(tmp_path):
    h = Harness(tmp_path, verdict("unknown", "unavailable"))
    result = await h.run()
    assert h.runs == ["t1"] and result["evidence"]["tollgate"]["decision"] == "unknown"


async def test_tollgate_reported_unavailable_runs_with_distinct_evidence(tmp_path):
    h = Harness(
        tmp_path,
        {
            "decision": "unknown",
            "reason": "tollgate_unavailable",
            "limit_source": "unavailable",
            "day": {"spent_usd": None, "limit_usd": None, "usd_kind": "unknown"},
            "plan": None,
            "valid_until": None,
        },
    )
    result = await h.run()
    assert h.calls == ["grok"] and h.runs == ["t1"]
    assert result["evidence"]["tollgate_unavailable"] is True
    assert result["evidence"]["tollgate"] == {
        "decision": "unavailable",
        "reason": "tollgate_unavailable",
        "limit_source": "unavailable",
        "plan_exhausted": False,
        "diagnostic_stage": "provider_unavailable",
    }


async def test_deny_without_user_envelope_never_blocks(tmp_path):
    h = Harness(tmp_path, verdict("deny", "none"))
    await h.run()
    assert h.runs == ["t1"]


async def test_plan_exhausted_note(tmp_path):
    h = Harness(
        tmp_path,
        verdict("allow", "user_envelope", plan={"limit_status": "exhausted", "fresh": True}),
    )
    result = await h.run()
    assert result["evidence"]["tollgate"]["plan_exhausted"] is True


@pytest.mark.parametrize("failure", [RuntimeError("boom"), ImportError("x"), ValueError("pin")])
async def test_exception_runs_with_unavailable_evidence(tmp_path, failure):
    h = Harness(tmp_path, failure)
    result = await h.run()
    assert h.runs == ["t1"]
    assert result["evidence"]["tollgate_unavailable"] is True
    assert result["evidence"]["tollgate"]["decision"] == "unavailable"
    assert "diagnostic_stage" not in result["evidence"]["tollgate"]


async def test_loader_failure_runs_with_unavailable_evidence(tmp_path):
    h = Harness(tmp_path, verdict("allow"))

    def broken():
        raise ImportError("no tollgate")

    h.manager.tollgate_loader = broken
    result = await h.run()
    assert h.runs == ["t1"] and result["evidence"]["tollgate_unavailable"] is True
    assert result["evidence"]["tollgate"]["diagnostic_stage"] == "load_failed"


async def test_timeout_runs_with_unavailable_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(tollgate_gate, "GATE_TIMEOUT_SECONDS", 0.05)
    h = Harness(tmp_path, lambda consumer: time.sleep(0.5) or verdict("deny", "user_envelope"))
    started = time.monotonic()
    result = await h.run()
    assert time.monotonic() - started < 0.4
    assert h.runs == ["t1"] and result["evidence"]["tollgate_unavailable"] is True
    assert result["evidence"]["tollgate"]["diagnostic_stage"] == "deadline"


async def test_malformed_answer_runs(tmp_path):
    h = Harness(tmp_path, {"nonsense": 1})
    result = await h.run()
    assert h.runs == ["t1"] and result["evidence"]["tollgate_unavailable"] is True
    assert result["evidence"]["tollgate"]["diagnostic_stage"] == "invalid_reply"


async def test_switch_off_makes_no_call(tmp_path):
    h = Harness(tmp_path, verdict("deny", "user_envelope"), workflow_control={"budget": False})
    result = await h.run()
    assert h.calls == [] and h.runs == ["t1"]
    assert "tollgate" not in result["evidence"]


async def test_retry_of_same_task_calls_gate_again_without_duplicate_run(tmp_path):
    answers = iter([verdict("deny", "user_envelope"), verdict("allow", "user_envelope")])
    h = Harness(tmp_path, lambda consumer: next(answers))
    with pytest.raises(BridgeError):
        await h.run("same")
    assert h.runs == []
    await h.run("same")
    assert h.calls == ["grok", "grok"] and h.runs == ["same"]


async def test_not_granted_agent_is_not_gated(tmp_path):
    h = Harness(tmp_path, verdict("allow"))
    h.principal.agents = []
    with pytest.raises(BridgeError) as raised:
        await h.run()
    assert raised.value.code == "agent_denied" and h.calls == []


async def test_default_loader_without_pin_is_unavailable_not_an_exception(tmp_path):
    manager = AgentManager(Config(), None)
    note = await tollgate_gate.check_budget(manager.tollgate_loader, "grok")
    assert note["decision"] == "unavailable"


def test_budget_switch_is_strict_and_keeps_the_config_digest():
    assert Config().workflow_control.budget is True
    assert "budget" not in Config().model_dump()["workflow_control"]
    assert digest(Config().model_dump()) == digest(Config(workflow_control={}).model_dump())
    assert (
        Config(workflow_control={"budget": False}).model_dump()["workflow_control"]["budget"]
        is False
    )
    with pytest.raises(ValidationError):
        Config(workflow_control={"budget": "no"})


async def test_stale_exhausted_plan_is_not_noted(tmp_path):
    h = Harness(
        tmp_path,
        verdict("allow", "user_envelope", plan={"limit_status": "exhausted", "fresh": False}),
    )
    result = await h.run()
    assert result["evidence"]["tollgate"]["plan_exhausted"] is False


async def test_malformed_answers_fail_open(tmp_path):
    for answer in (
        {"decision": []},
        {"decision": "allow", "day": 5},
        "text",
        None,
        {"decision": "x"},
    ):
        h = Harness(tmp_path, answer)
        result = await h.run()
        assert h.runs == ["t1"], answer
        assert result["evidence"]["tollgate_unavailable"] is True
        assert result["evidence"]["tollgate"]["diagnostic_stage"] == "invalid_reply"


async def test_slow_loader_is_inside_the_timeout(tmp_path, monkeypatch):
    import time

    from kirabridge.agent_manager import tollgate_gate

    monkeypatch.setattr(tollgate_gate, "GATE_TIMEOUT_SECONDS", 0.05)

    def slow_loader():
        time.sleep(0.3)
        return lambda consumer: {"decision": "deny", "limit_source": "user_envelope"}

    note = await tollgate_gate.check_budget(slow_loader, "codex")
    assert note["decision"] == "unavailable"
    assert note["diagnostic_stage"] == "deadline"


def test_native_codex_result_gets_an_evidence_dict():
    from kirabridge.agent_manager import AgentManager

    note = {"decision": "unavailable", "reason": "tollgate_unavailable"}
    result = AgentManager.with_budget_note({"final_message": "x"}, note, create=True)
    assert result["evidence"]["tollgate"] == note and result["evidence"]["tollgate_unavailable"]
    plain = AgentManager.with_budget_note({"text": "x"}, note)
    assert "evidence" not in plain


# Shipped TollGate: release fingerprint and cost booking


def test_release_fingerprint_approves_the_shipped_package(tmp_path, monkeypatch):
    import importlib.machinery
    import sys

    package = tmp_path / "site" / "tollgate"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "agent_gate.py").write_text("def agent_gate(consumer):\n    return {}\n")
    (package / "usage_ledger.py").write_text("def record_usage(*a, **k):\n    return {}\n")
    from kirabridge.configured_workflow import package_fingerprint

    fingerprint = package_fingerprint(package)
    spec = importlib.machinery.ModuleSpec("tollgate", None, is_package=True)
    spec.submodule_search_locations = [str(package)]
    monkeypatch.setattr(tollgate_gate.importlib.util, "find_spec", lambda name: spec)
    monkeypatch.syspath_prepend(str(package.parent))
    for name in ("tollgate", "tollgate.agent_gate", "tollgate.usage_ledger"):
        sys.modules.pop(name, None)
    settings = SimpleNamespace(source_package_sha256="")
    monkeypatch.setattr(tollgate_gate, "_release_tollgate_fingerprint", lambda: None)
    with pytest.raises(ValueError, match="pinned TollGate source required"):
        tollgate_gate.load_pinned_agent_gate(settings)
    monkeypatch.setattr(tollgate_gate, "_release_tollgate_fingerprint", lambda: "0" * 64)
    with pytest.raises(ValueError, match="differs"):
        tollgate_gate.load_pinned_agent_gate(settings)
    monkeypatch.setattr(tollgate_gate, "_release_tollgate_fingerprint", lambda: fingerprint)
    assert callable(tollgate_gate.load_pinned_agent_gate(settings))
    assert callable(tollgate_gate.load_pinned_usage_recorder(settings))
    # An operator pin in the config is still approved on its own.
    monkeypatch.setattr(tollgate_gate, "_release_tollgate_fingerprint", lambda: None)
    assert callable(
        tollgate_gate.load_pinned_agent_gate(SimpleNamespace(source_package_sha256=fingerprint))
    )
    for name in ("tollgate", "tollgate.agent_gate", "tollgate.usage_ledger"):
        sys.modules.pop(name, None)


def test_windows_release_pin_needs_a_verified_provenance(tmp_path):
    import json

    release = tmp_path / "KiraBridge" / "releases" / "1.0-abc"
    module = release / "src" / "kirabridge" / "__init__.py"
    module.parent.mkdir(parents=True)
    module.write_text("")
    pin = {"commit": "b" * 40, "package_sha256": "c" * 64}
    (release / "provenance.json").write_text(json.dumps({"tollgate": pin}))
    assert tollgate_gate._windows_release_tollgate(module) is None
    (release / "manifest.json").write_text(json.dumps({"provenance_verified": False}))
    assert tollgate_gate._windows_release_tollgate(module) is None
    (release / "manifest.json").write_text(json.dumps({"provenance_verified": True}))
    assert tollgate_gate._windows_release_tollgate(module) == pin
    (release / "manifest.json").write_text("[]")
    assert tollgate_gate._windows_release_tollgate(module) is None
    # Any other layout (development checkout, macOS release venv) is not a Windows release.
    other = tmp_path / "checkout" / "src" / "kirabridge" / "__init__.py"
    other.parent.mkdir(parents=True)
    assert tollgate_gate._windows_release_tollgate(other) is None


@pytest.mark.parametrize(
    ("evidence", "booked"),
    [
        (
            {"reported_cost_usd": "0.0021", "prompt_tokens": 10, "completion_tokens": 5},
            (0.0021, 10, 5),
        ),
        ({"reported_cost_usd": "0", "prompt_tokens": 10, "completion_tokens": 5}, (0.0, 0, 0)),
        ({"reported_cost_usd": None, "prompt_tokens": 10, "completion_tokens": 5}, (0.0, 10, 5)),
        ({"reported_cost_usd": "nan", "prompt_tokens": 3}, (0.0, 3, 0)),
        ({"reported_cost_usd": True}, None),
        ({}, None),
        ("junk", None),
    ],
)
def test_spend_rules_never_invent_a_cost(evidence, booked):
    assert tollgate_gate._spend(evidence) == booked


async def test_finished_run_is_booked_in_the_tollgate_ledger(tmp_path):
    booked = []

    def recorder(provider, **kwargs):
        booked.append((provider, kwargs))

    h = Harness(tmp_path, verdict("allow", "user_envelope"))

    class Adapter:
        interface_version = "1"

        async def execute(self, task, args, config, roots, running, progress):
            return {
                "success": True,
                "text": "ok",
                "evidence": {
                    "adapter": "openrouter_api",
                    "reported_cost_usd": "0.5",
                    "prompt_tokens": 7,
                    "completion_tokens": 3,
                },
            }

    h.manager.adapters["opencode_http"] = Adapter()
    h.manager.tollgate_recorder = lambda: recorder
    result = await h.run()
    assert booked == [
        (
            "openrouter",
            {
                "op": "agent_run",
                "usd": 0.5,
                "tokens_in": 7,
                "tokens_out": 3,
                "consumer": "grok",
                "meta": {"source": "kirabridge"},
            },
        )
    ]
    assert result["evidence"]["tollgate_booking"] == "recorded"


async def test_booking_is_skipped_when_tollgate_is_unavailable_and_never_raises(tmp_path):
    attempts = []

    def recorder(*_a, **_k):
        attempts.append(1)
        raise RuntimeError("ledger broken")

    h = Harness(tmp_path, verdict("allow", "user_envelope"))
    h.manager.tollgate_recorder = lambda: recorder
    result = await h.run()
    assert "tollgate_booking" not in result["evidence"]
    assert (
        await tollgate_gate.record_spend(recorder, "grok", {"evidence": {"reported_cost_usd": "1"}})
        == "skipped"
    )

    assert (
        await tollgate_gate.record_spend(
            lambda: recorder, "grok", {"evidence": {"reported_cost_usd": "1"}}
        )
        == "unknown"
    )
    calls = []
    h2 = Harness(tmp_path, RuntimeError("no tollgate"))
    h2.manager.tollgate_recorder = lambda: calls.append(1)
    await h2.run()
    assert calls == []


async def test_booking_timeout_is_unknown_and_never_repeated(monkeypatch):
    calls = []

    def slow(*_a, **_k):
        calls.append(1)
        time.sleep(0.3)

    monkeypatch.setattr(tollgate_gate, "GATE_TIMEOUT_SECONDS", 0.05)
    outcome = await tollgate_gate.record_spend(
        lambda: slow, "grok", {"evidence": {"reported_cost_usd": "0.1"}}
    )
    assert outcome == "unknown" and calls == [1]


async def test_model_per_request_is_only_for_openrouter_agents(tmp_path):
    from kirabridge.bridge_core.config import PrincipalConfig

    manager = AgentManager.__new__(AgentManager)
    manager.config = SimpleNamespace(
        agents={"claude": SimpleNamespace(kind="claude_code")},
        visible_handoffs=SimpleNamespace(enabled=False),
    )
    manager.adapters = {"claude_code": object()}
    principal = PrincipalConfig(agents=["claude"])
    args = AgentInput(agent="claude", prompt="x", cwd=str(tmp_path), model="a/b")
    with pytest.raises(BridgeError) as raised:
        await manager.run_agent({}, args, principal, None, None)
    assert raised.value.code == "agent_model_unsupported"


def test_openrouter_inventory_lists_selectable_models_and_tool_operations():
    from kirabridge.openrouter_models import OPENROUTER_FREE_MODELS

    config = AgentConfig(
        kind="openrouter_api",
        model="particle-ai/particle-1:free",
        bridge_tools=True,
        allow_local_tools=True,
        openrouter_mcp_tools=["task_request", "task_get"],
        openrouter_mcp_operations=["file.read", "file.list"],
    )
    choices = AgentManager.openrouter_choices(config)
    assert {m["id"] for m in choices["selectable_models"]} == set(OPENROUTER_FREE_MODELS)
    assert not any(m["paid"] for m in choices["selectable_models"])
    assert choices["tool_operations"] == ["file.read", "file.list"]
    paid = AgentManager.openrouter_choices(
        AgentConfig(
            kind="openrouter_api",
            model="deepseek/deepseek-v4.1-flash",
            openrouter_fallback_models=[],
            openrouter_allow_paid=True,
            openrouter_paid_max_prompt_bytes=1000,
            openrouter_paid_max_output_tokens=100,
            openrouter_paid_max_cost_usd=0.01,
        )
    )
    assert not any(m["paid"] for m in paid["selectable_models"])
    assert {
        "id": "deepseek/deepseek-v4.1-flash",
        "paid": True,
        "reason": "tollgate_required",
    } in paid["blocked_models"]
    assert paid["tool_operations"] == []


async def test_legacy_recorder_receives_one_booking_without_work_keyword():
    calls = []

    def legacy(provider, *, op, usd, tokens_in, tokens_out, consumer, meta):
        calls.append((provider, usd, meta))

    status = await tollgate_gate.record_spend(
        lambda: legacy, "test", {"evidence": {"reported_cost_usd": 1}}, work_id="tw-" + "b" * 32
    )
    assert status == "recorded"
    assert calls == [("kirabridge", 1, {"source": "kirabridge"})]


async def test_recorder_type_error_after_booking_is_not_replayed():
    calls = []

    def recorder(provider, *, work_id=None, **kwargs):
        calls.append(work_id)
        raise TypeError("response lost after booking")

    work = "tw-" + "b" * 32
    status = await tollgate_gate.record_spend(
        lambda: recorder, "test", {"evidence": {"reported_cost_usd": 1}}, work_id=work
    )
    assert status == "unknown" and calls == [work]


async def test_provider_cannot_supply_a_work_reference():
    calls = []

    def recorder(provider, *, work_id=None, **kwargs):
        calls.append(work_id)

    evidence = {"reported_cost_usd": 1, "work_id": "tw-" + "f" * 32}
    await tollgate_gate.record_spend(lambda: recorder, "test", {"evidence": evidence})
    assert calls == [None]
