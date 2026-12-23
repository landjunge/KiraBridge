from uuid import uuid4

import pytest

from kirabridge import kiros_team_setup as setup
from kirabridge.bridge_core.models import BridgeError


@pytest.fixture
def host(tmp_path, monkeypatch):
    host = pytest.importorskip("kiros.host")
    monkeypatch.setenv("KIROS_WORKSPACE_FILE", str(tmp_path / "workspace.json"))
    monkeypatch.setattr(host, "team_role_profiles", lambda: None)

    async def models(cli, config):
        return {
            "models": [f"{cli}-model", "catalogue-paid", "catalogue-unpriced"],
            "pricing": {
                f"{cli}-model": {"free": True, "input": "0", "output": "0"},
                "catalogue-paid": {"free": False, "input": "1", "output": "2"},
            },
        }

    monkeypatch.setattr(setup, "member_models", models)
    return host


@pytest.mark.asyncio
async def test_reuses_team_workspace_and_requires_fresh_read_before_adding(host):
    worker = setup.KirosTeamMember(
        member_id=str(uuid4()), cli="codex", role="worker", model="codex-model"
    )
    request = setup.KirosTeamCreate(
        team_id="team",
        workspace_id=str(uuid4()),
        idempotency_key="create",
        name="Saved team",
        members=[worker],
    )
    assert await setup.prepare(request, None) is None
    created = setup.save(request)
    assert created["state"] == "saved" and created["start_state"] == "not_requested"
    assert created["members"] == [worker.saved()]
    assert host.load()["teams"][0]["layout"]["panes"] == []

    document = host.workspace_path()
    timestamp = document.stat().st_mtime_ns
    repeat = await setup.prepare(request, None)
    assert repeat["state"] == "already_saved"
    assert setup.save(request)["state"] == "already_saved"
    assert document.stat().st_mtime_ns == timestamp

    coordinator = setup.KirosTeamMember(
        member_id=str(uuid4()), cli="claude", role="coordinator", model="claude-model"
    )
    add = setup.KirosTeamMemberAdd(
        team_id=request.team_id,
        workspace_id=request.workspace_id,
        expected_revision=created["workspace_revision"],
        idempotency_key="add",
        member=coordinator,
    )
    assert await setup.prepare(add, None) is None
    with host.edit() as native:
        native["teams"][0]["name"] = "Changed in KirOS"
    with pytest.raises(BridgeError, match="Read the current team again"):
        setup.save(add)
    assert host.load()["teams"][0]["members"] == [worker.saved()]
    fresh = add.model_copy(update={"expected_revision": setup.digest(host.load()["teams"][0])})
    assert await setup.prepare(fresh, None) is None
    saved = setup.save(fresh)
    assert saved["members"] == [worker.saved(), coordinator.saved()]
    assert host.load()["teams"][0]["layout"]["panes"] == []
    assert (await setup.prepare(fresh, None))["state"] == "already_saved"


@pytest.mark.asyncio
async def test_does_not_save_unverified_models_or_replace_an_existing_coordinator(host):
    member = setup.KirosTeamMember(
        member_id=str(uuid4()), cli="codex", role="coordinator", model="not-listed"
    )
    request = setup.KirosTeamCreate(
        team_id="team",
        workspace_id=str(uuid4()),
        idempotency_key="create",
        name="Saved team",
        members=[member],
    )
    with pytest.raises(BridgeError, match="Select a current TollGate model"):
        await setup.prepare(request, None)
    assert not host.workspace_path().exists()
    member = member.model_copy(update={"model": "codex-model"})
    request = request.model_copy(update={"members": [member]})
    assert await setup.prepare(request, None) is None
    created = setup.save(request)
    other = member.model_copy(update={"member_id": str(uuid4())})
    add = setup.KirosTeamMemberAdd(
        team_id=request.team_id,
        workspace_id=request.workspace_id,
        expected_revision=created["workspace_revision"],
        idempotency_key="add",
        member=other,
    )
    with pytest.raises(BridgeError, match="KirOS rejected"):
        setup.save(add)
    assert host.load()["teams"][0]["members"] == [member.saved()]


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["catalogue-paid", "catalogue-unpriced"])
async def test_catalogue_entry_alone_cannot_create_or_add_an_unbound_profile(host, model):
    worker = setup.KirosTeamMember(
        member_id=str(uuid4()),
        cli="codex",
        role="worker",
        model=model,
    )
    create = setup.KirosTeamCreate(
        team_id="team",
        workspace_id=str(uuid4()),
        idempotency_key="create",
        name="Saved team",
        members=[worker],
    )
    with pytest.raises(BridgeError, match="confirmed free TollGate model"):
        await setup.prepare(create, None)
    assert not host.workspace_path().exists()

    saved = setup.save(create.model_copy(update={"members": []}))
    before = host.workspace_path().read_bytes()
    add = setup.KirosTeamMemberAdd(
        team_id=create.team_id,
        workspace_id=create.workspace_id,
        expected_revision=saved["workspace_revision"],
        idempotency_key="add",
        member=worker,
    )
    with pytest.raises(BridgeError, match="confirmed free TollGate model"):
        await setup.prepare(add, None)
    assert host.workspace_path().read_bytes() == before


def test_workspace_uses_active_family_layout(host, tmp_path, monkeypatch):
    legacy = host.workspace_path()
    family = tmp_path / "Family"
    tool = family / "KiraBridge"
    tool.mkdir(parents=True)
    (tool / "tool.json").write_text('{"layout_state":"active"}')
    monkeypatch.delenv("KIROS_WORKSPACE_FILE")
    monkeypatch.setenv("KIRABRIDGE_FAMILY_HOME", str(family))
    request = setup.KirosTeamCreate(
        team_id="team", workspace_id=str(uuid4()), idempotency_key="create", name="Team", members=[]
    )
    result = setup.save(request)
    assert result["workspace_id"] == request.workspace_id.upper()
    assert host.workspace_path() == tool / "config" / "kiros-workspace.json"
    assert not legacy.exists()


def test_member_ids_are_unique_across_swift_uuid_spellings(host):
    member = setup.KirosTeamMember(
        member_id=str(uuid4()), cli="codex", role="worker", model="codex-model"
    )
    with host.edit() as native:
        original = host.create_team(native, "Other", bridge_team_id="other")
        host.add_member(original, "codex", member_id=member.member_id.lower())
    request = setup.KirosTeamCreate(
        team_id="team",
        workspace_id=str(uuid4()),
        idempotency_key="create",
        name="Team",
        members=[member],
    )
    with pytest.raises(BridgeError, match="A profile ID exists in another team"):
        setup.save(request)
    assert len(host.load()["teams"]) == 1


def test_later_access_metadata_does_not_invalidate_team_creation_receipt(host):
    member = setup.KirosTeamMember(
        member_id=str(uuid4()), cli="codex", role="worker", model="codex-model"
    )
    request = setup.KirosTeamCreate(
        team_id="team",
        workspace_id=str(uuid4()),
        idempotency_key="create",
        name="Team",
        members=[member],
    )
    setup.save(request)
    access = {"providerID": "openrouter", "accessID": "work"}
    with host.edit() as native:
        native["teams"][0]["members"][0]["accessReference"] = access
    refreshed = setup.read_existing(request)
    assert refreshed["state"] == "already_saved"
    assert refreshed["members"] == [member.saved()]
    assert setup.save(request)["state"] == "already_saved"
    assert host.load()["teams"][0]["members"][0]["accessReference"] == access


@pytest.mark.asyncio
async def test_named_access_requires_exact_scope_and_price_before_profile_is_saved(
    host, monkeypatch
):
    from uuid import UUID

    member_id, workspace_id = uuid4(), uuid4()
    price = {"free": False, "input": "1", "output": "2"}
    member = setup.KirosTeamMember(
        member_id=str(member_id),
        cli="kiros",
        role="worker",
        model="provider/model",
        named_access=setup.KirosNamedAccess(
            account_id="work",
            expected_pricing=setup.KirosModelPrice(**price),
        ),
    )
    request = setup.KirosTeamCreate(
        team_id="team",
        workspace_id=str(workspace_id),
        idempotency_key="named-create",
        name="Saved team",
        members=[member],
    )
    reads = []

    async def choices(cli, config, *, workspace_id, member_id, load_workspace):
        proposed = load_workspace()["teams"][0]
        scope = (workspace_id, member_id, proposed["members"][0]["accessReference"]["accessID"])
        reads.append(scope)
        assert cli == "kiros" and UUID(proposed["id"]) == workspace_id
        if scope != (UUID(request.workspace_id), UUID(member.member_id), "work"):
            return {"models": []}
        return {
            "models": [member.model],
            "pricing": {member.model: price},
            "credential_status": "configured_access",
        }

    monkeypatch.setattr(setup, "member_models", choices)
    for access in (
        member.named_access.model_copy(update={"account_id": "wrong"}),
        member.named_access.model_copy(
            update={
                "expected_pricing": setup.KirosModelPrice(free=False, input="0", output="2"),
            }
        ),
    ):
        changed = request.model_copy(
            update={"members": [member.model_copy(update={"named_access": access})]}
        )
        with pytest.raises(BridgeError, match="named TollGate access or price was not confirmed"):
            await setup.prepare(changed, None)
        assert not host.workspace_path().exists()

    assert await setup.prepare(request, None) is None
    assert setup.save(request)["start_state"] == "not_requested"
    (team,) = host.load()["teams"]
    (saved,) = team["members"]
    assert saved["accessReference"] == {"providerID": "openrouter", "accessID": "work"}
    assert team["layout"]["panes"] == []
    before = host.workspace_path().read_bytes()
    assert (await setup.prepare(request, None))["state"] == "already_saved"
    assert host.workspace_path().read_bytes() == before
    assert len(reads) == 3

    legacy = member.model_copy(update={"named_access": None})
    assert "named_access" not in legacy.model_dump()
