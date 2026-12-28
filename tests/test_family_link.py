import os
from types import SimpleNamespace

import pytest

from kirabridge import family_link as link


def test_private_endpoint_rejects_rebinding(tmp_path):
    cfg = SimpleNamespace(state_path=tmp_path)
    root = tmp_path / "family-link"
    root.mkdir(mode=0o700)
    path = root / "server.json"
    valid = (
        '{"alias":"example","python":"/home/example/.local/share/'
        'kirabridge/staged/abc123abc123/release/.venv/bin/python"}'
    )
    path.write_text(valid)
    os.chmod(path, 0o600)
    assert link.endpoint(cfg)[0] == "example"
    os.chmod(path, 0o644)
    with pytest.raises(ValueError):
        link.endpoint(cfg)
    os.chmod(path, 0o600)
    for value in ("-oProxyCommand=test", "hello;id", "example bad"):
        path.write_text(valid.replace("example", value, 1))
        with pytest.raises(ValueError):
            link.endpoint(cfg)
    path.rename(root / "alternate")
    path.symlink_to("alternate")
    with pytest.raises(ValueError):
        link.endpoint(cfg)


@pytest.mark.asyncio
async def test_read_only_probe_never_dispatches(monkeypatch):
    async def forbidden(*args):
        pytest.fail("customer job reached operator SSH")

    monkeypatch.setattr(link, "remote", forbidden)
    for verb in ["submit", "latest"]:
        data = await link.run(None, [verb, "server", "someone-else"])
        assert data["state"] == "failed" and "result" not in data


@pytest.mark.asyncio
async def test_independent_health(monkeypatch):
    async def offline(config):
        raise ConnectionError

    async def local(config):
        return {"state": "online", "version": "0.8.0rc106", "extra": "private"}

    monkeypatch.setattr(link, "remote", offline)
    monkeypatch.setattr(link, "inspect_service", local)
    result = await link.run(None, ["status"])
    assert result["local"] == {"state": "online", "version": "0.8.0rc106"}
    assert result["server"]["state"] == "offline"


@pytest.mark.asyncio
async def test_desktop_and_server_intersection(monkeypatch):
    principal = SimpleNamespace(
        agents=["codex", "claude"], capabilities=["file.read", "file.write"]
    )
    cfg = SimpleNamespace(principals={"local": principal})

    async def inventory(*args):
        return {"profiles": {"codex": "model-a", "other": "model-b"}, "capabilities": ["file.read"]}

    monkeypatch.setattr(link, "remote", inventory)
    monkeypatch.setattr(link, "decision", lambda *args: {"authorized": True})
    data = await link.models(cfg, "server", "codex")
    assert data["models"] == ["model-a"]
    assert data["missing_capabilities"] == ["file.write"]
    for cli in ("claude", "other"):
        assert not (await link.models(cfg, "server", cli))["models"]
    monkeypatch.setattr(link, "decision", lambda *args: {"authorized": False})
    assert not (await link.models(cfg, "server", "codex"))["models"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation,state,expected",
    [
        ("agent.execute", "running", True),
        ("agent.execute", "queued", False),
        ("agent.execute", "completed", False),
        ("file.read", "running", False),
    ],
)
async def test_colour_only_for_active_agent(operation, state, expected):
    from kirabridge.family_peer import agent_running

    async def call(peer, method, args):
        assert (peer, method, args["state"]) == ("daemon", "task_list", "running")
        return SimpleNamespace(
            isError=False, structuredContent={"tasks": [{"operation": operation, "state": state}]}
        )

    assert await agent_running(SimpleNamespace(call=call)) is expected


@pytest.mark.asyncio
async def test_poll_retains_only_work_signal_and_version():
    async def probe():
        return {"state": "agent_working", "version": "1.0", "tasks": ["private"]}

    assert await link.status(probe()) == {"state": "agent_working", "version": "1.0"}


@pytest.mark.asyncio
async def test_audit_only_accepts_named_local_thread(monkeypatch):
    from kirabridge import housekeeper_audit

    calls = []
    monkeypatch.setattr(
        housekeeper_audit, "audit", lambda key, config: calls.append(key) or {"id": key}
    )
    key = "A_123-b"
    for host, value in [("server", key), ("mac", ""), ("mac", "../" + key)]:
        assert (await link.run(None, ["housekeeper", host, value]))["state"] == "failed"
    assert await link.run(None, ["housekeeper", "mac", key]) == {"id": key}
    assert calls == [key]


@pytest.mark.asyncio
async def test_server_profiles_require_membership_and_exact_source(monkeypatch):
    from kirabridge.family_peer import server_agents

    class Pool:
        async def call(self, endpoint, tool, args):
            assert endpoint == "daemon"
            if tool == "team_list":
                teams = [
                    {"id": "other", "members": {}},
                    {"id": "ours", "members": {"local": {"active": True}}},
                ]
                return SimpleNamespace(isError=False, structuredContent={"teams": teams})
            assert (tool, args) == ("team_kiros_sessions", {"team_id": "ours"})
            return SimpleNamespace(isError=False, structuredContent=report)

    report = {
        "team_id": "wrong",
        "source_status": "observed",
        "profiles": [
            {
                "name": "Worker",
                "cli": "cli",
                "model": "m",
                "state": "free",
                "session": {"id": "private"},
            }
        ],
    }
    with pytest.raises(ValueError):
        await server_agents(Pool())
    report["team_id"] = "ours"

    async def remote(config, mode):
        assert mode == "agents"
        return {"agents": await server_agents(Pool())}

    monkeypatch.setattr(link, "remote", remote)
    monkeypatch.setattr("kirabridge.family_peer.decision", lambda *args: {"authorized": True})
    assert await link.run(None, ["agents", "server"]) == {
        "agents": ["ours · Worker · cli · m · free"]
    }
    report["source_status"] = "unavailable"
    with pytest.raises(ValueError):
        await server_agents(Pool())
    report.clear()
    report["error"] = "denied"
    with pytest.raises(ValueError):
        await server_agents(Pool())
    monkeypatch.setattr(
        "kirabridge.family_peer.decision", lambda *args: {"authorized": args[-1] == "team.read"}
    )
    with pytest.raises(PermissionError):
        await link.run(None, ["agents", "server"])
