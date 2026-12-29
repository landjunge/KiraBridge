import hashlib
import json
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from test_openrouter_adapter import _args, _callback, _scoped_catalogue

from kirabridge.agent_manager import kiros_openrouter
from kirabridge.agent_manager import vault_executor as vault
from kirabridge.agent_manager.openrouter import OpenRouterAdapter
from kirabridge.bridge_core.config import AgentConfig, OpenRouterWorkerBudget
from kirabridge.bridge_core.models import BridgeError, UncertainExecution, digest
from kirabridge.openrouter_models import OPENROUTER_DEFAULT_MODEL as MODEL


@pytest.mark.parametrize(
    "change",
    [
        "ok",
        "expired",
        "scope",
        "hash",
        "generation",
        "account_id",
        "workflow_id",
        "actor_id",
        "project_id",
        "request_hash",
        "attempt_id",
        "task_id",
        "cost_microusd",
        "replaced",
        "lost",
    ],
)
async def test_protected_turn(monkeypatch, change):
    ref = "4allpass:" + "ab" * 32
    team, actor = uuid4(), uuid4()
    config = AgentConfig(
        kind="openrouter_api",
        model=MODEL,
        openrouter_fallback_models=[],
        openrouter_max_output_tokens=128,
        openrouter_max_prompt_bytes=4096,
        openrouter_credential_routes={MODEL: {"sources": [{"reference": ref}]}},
    )
    lane = OpenRouterWorkerBudget(
        workspace_id=team,
        profile="openrouter",
        project_id="kiros-cli-owner",
        workflow_id="workflow",
        consumer_id="kiros",
        accounts={"A": ref},
    )
    bridge = SimpleNamespace(
        config=SimpleNamespace(
            workflow_control=SimpleNamespace(openrouter_workers={actor: lane}),
            agents={"openrouter": config},
            principals={"kiros": SimpleNamespace(agents=["openrouter"])},
        ),
        tasks=SimpleNamespace(credential_session=lambda *_: "s"),
    )
    member = dict(
        id=str(actor),
        role="worker",
        cli="kiros",
        model=MODEL,
        accessReference=dict(providerID="openrouter", accessID="A"),
    )
    row = dict(
        id="s",
        bridge_session="s",
        state="running",
        owner_confirmed=True,
        team_id=str(team),
        member_id=str(actor),
        cli="kiros",
        pid=12,
        generation="b:12:1",
    )
    monkeypatch.setattr(
        kiros_openrouter, "process_generation", lambda pid: dict(pid=pid, boot="b", birth=1)
    )
    monkeypatch.setattr("kirabridge.agent_manager.openrouter_vault.account_bound", lambda *_: True)
    assert vault.worker_scope(bridge.config, "openrouter", MODEL)["actor_id"] == str(actor)
    executor = vault.VaultExecutor(bridge.config)
    monkeypatch.setattr(executor, "available", lambda **kw: True)
    auth = kiros_openrouter.KirosOpenRouterAuthority(
        bridge,
        read_identity=lambda: ({"teams": [dict(id=str(team), members=[member])]}, [row]),
        vault_executor=executor,
    )
    adapter = OpenRouterAdapter(
        client_factory=lambda **kw: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: pytest.fail("unexpected HTTP")), **kw
        ),
        model_catalog_reader=_scoped_catalogue(),
    )
    auth.attach(adapter)
    args = _args(model=MODEL)
    task = dict(
        id="one",
        principal="kiros",
        args=args.model_dump(),
        state="accepted",
        receipt="receipt",
        request_sha256="a" * 64,
        accepted=time.time(),
        evidence=dict(receipt_id="receipt"),
    )
    expires = int(task["accepted"]) + (-1 if change == "expired" else 30)
    calls = []

    async def issue(task_id):
        calls.append("issue")
        return dict(
            request=dict(
                issuer="issuer",
                audience="4allpass-local-openrouter-worker",
                principal="kiros",
                task_id=task_id,
                attempt_id="receipt",
                task_request_sha256="" if change == "hash" else "a" * 64,
                grant_ref="receipt",
                operation="agent.execute",
                agent="openrouter",
                provider="openrouter",
                model=MODEL,
                prompt=args.prompt,
                max_input_bytes=4096,
                max_output_tokens=128,
                worker_scope=dict(
                    project_id="kiros-cli-owner",
                    workflow_id="workflow",
                    actor_id=str(actor),
                    account_id="A" if change != "scope" else "B",
                    consumer_id="kiros",
                ),
            ),
            claims=dict(expires_at=expires),
            signature="test",
        )

    async def running(_):
        calls.append("running")

    async def pipe(argv, data, timeout):
        calls.append(argv[1].split("-")[-1])
        if calls[-1] == "submit":
            if change == "lost":
                raise TimeoutError
            rid = hashlib.sha256(
                json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()[:32]
            return dict(state="awaiting_owner_review", request_id=rid, expires=expires)
        assert data["attempt_id"] == "receipt"
        result = dict(
            **data,
            state="settled",
            project_id="kiros-cli-owner",
            workflow_id="workflow",
            actor_id=str(actor),
            account_id="A",
            model=MODEL,
            answer="Test",
            generation="gen-1",
            cost_microusd=0,
            request_hash=digest(
                dict(
                    model=MODEL,
                    messages=[dict(role="user", content=args.prompt)],
                    max_tokens=128,
                    provider=dict(
                        allow_fallbacks=False, max_price=dict(prompt=0, completion=0, request=0)
                    ),
                )
            ),
        )
        if change == "replaced":
            row.update(pid=13, generation="b:13:1")
        elif change != "ok":
            result[change] = 1
        return result

    monkeypatch.setattr(vault, "issue", issue)
    monkeypatch.setattr(vault, "pipe", pipe)
    turn = adapter.execute(task, args, config, ["/tmp"], running, _callback)
    if change == "ok":
        result = await turn
        assert result["text"] == "Test" and result["evidence"]["request_id"] == "gen-1"
    else:
        with pytest.raises((BridgeError, UncertainExecution)):
            await turn
    if change in {"expired", "hash", "scope"}:
        assert calls == ["issue"]
    else:
        assert calls == ["issue", "running", "submit"] + ([] if change == "lost" else ["status"])


async def test_real_json_pipe():
    assert await vault.pipe(
        [sys.executable, "-I", "-c", "import sys;print(sys.stdin.read())"], {"text": "Grüße"}, 5
    ) == {"text": "Grüße"}
    with pytest.raises(ValueError):
        await vault.issue("bad;command")
