from types import SimpleNamespace
from uuid import UUID

from kirabridge.agent_manager import kiros_openrouter
from kirabridge.agent_manager.kiros_openrouter import KirosOpenRouterAuthority
from kirabridge.bridge_core.config import Config
from kirabridge.bridge_core.models import digest
from kirabridge.model_router.credentials import CredentialIdentity, CredentialStatus

WORKSPACE = "8ac4bc59-67d1-4d4d-ab9a-c42067c56b7a"
MEMBER = "7073634e-6b9d-4c33-9888-aa5171b69571"
REFERENCE_A = "env:OPENROUTER_API_KEY_A"
REFERENCE_B = "env:OPENROUTER_API_KEY_B"


def test_named_worker_authority_rechecks_exact_session_process_and_access(monkeypatch):
    config = Config.model_validate(
        {
            "workflow_control": {
                "openrouter_workers": {
                    MEMBER: {
                        "workspace_id": WORKSPACE,
                        "profile": "routed",
                        "project_id": "project",
                        "workflow_id": "existing-job",
                        "consumer_id": "worker-budget",
                        "accounts": {"A": REFERENCE_A, "B": REFERENCE_B},
                    }
                }
            },
        }
    )
    configured = config.model_dump()["workflow_control"]["openrouter_workers"]
    assert configured[MEMBER]["workspace_id"] == WORKSPACE
    assert digest(config.model_dump())
    assert tuple(config.workflow_control.openrouter_workers) == (UUID(MEMBER),)
    member = {
        "id": MEMBER.upper(),
        "cli": "kiros",
        "model": "model-a",
        "accessReference": {"providerID": "openrouter", "accessID": "A"},
    }
    workspace = {"teams": [{"id": WORKSPACE.upper(), "members": [member]}]}
    row = {
        "team_id": WORKSPACE,
        "member_id": MEMBER,
        "id": "kiros#7",
        "bridge_session": "kiros#7",
        "cli": "kiros",
        "state": "running",
        "pid": 555,
        "generation": "boot:555:100.000000",
        "owner_confirmed": True,
    }
    registry = [row]
    generation = {"boot": "boot", "pid": 555, "birth": "100.000000"}
    monkeypatch.setattr(
        kiros_openrouter, "process_generation", lambda pid: generation if pid == 555 else None
    )
    bridge = SimpleNamespace(
        config=config,
        tasks=SimpleNamespace(
            credential_session=lambda task_id, principal: (
                "kiros#7" if (task_id, principal) == ("one", "local") else None
            )
        ),
    )
    authority = KirosOpenRouterAuthority(bridge, read_identity=lambda: (workspace, registry))
    task = {"id": "one", "principal": "local", "args": {"agent": "routed"}}
    identity = authority.identity_for(task)
    assert identity == CredentialIdentity(MEMBER, "kiros#7")
    assert (
        authority.status(REFERENCE_A, "openrouter", "model-a", identity)
        is CredentialStatus.AVAILABLE
    )
    lane = next(iter(config.workflow_control.openrouter_workers.values()))
    with monkeypatch.context() as patch:
        patch.setitem(lane.accounts, "B", REFERENCE_A)
        assert authority.grant_for(task, "model-a") is None
    assert authority.grant_for(task, "model-a").account_id == "A"
    assert authority.grant_for({**task, "principal": "other"}, "model-a") is None
    assert authority.grant_for({**task, "args": {"agent": "other-profile"}}, "model-a") is None

    member["model"] = "model-b"
    member["accessReference"]["accessID"] = "B"
    assert (
        authority.status(REFERENCE_A, "openrouter", "model-a", identity) is CredentialStatus.DENIED
    )
    alternate = authority.grant_for(task, "model-b")
    assert (alternate.actor_id, alternate.workflow_id, alternate.account_id) == (
        MEMBER,
        "existing-job",
        "B",
    )
    assert alternate.credential_ref == REFERENCE_B
    registry.append({**row, "id": "kiros#8", "bridge_session": "kiros#8"})
    assert authority.grant_for(task, "model-b") is None
    registry.pop()
    generation["birth"] = "101.000000"
    assert authority.grant_for(task, "model-b") is None
