"""Offline cross-repository contract. Set KIROS_REPO to a local KirOS Git checkout."""

import asyncio
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from jsonschema import validate

from kirabridge.mcp_gateway.server import create_server
from kirabridge.release_versions import load_release_versions

STATUS = "team_coordinator_status"
HANDOFF = "team_coordinator_handoff"
WHOAMI = "session_whoami"
WRITES = (
    (["assign", "core", "claude", "Review", "Check", "it"], "team_work_create"),
    (["claim", "core", "tw-1"], "team_work_claim"),
    (["progress", "core", "tw-1", "Waiting", "--blocked"], "team_work_progress"),
    (["complete", "core", "tw-1", "Done"], "team_work_complete"),
    (["coordinator", "handoff", "core", "claude", "provider-2"], HANDOFF),
)


READS = (
    (["coordinator", "status", "core", "--json"], [STATUS]),
    (["overview", "core", "--json"], ["team_get", "team_session_get", "team_work_list"]),
    (["inbox", "core", "--json"], ["team_messages"]),
)


@pytest.fixture
def catalog(bridge):
    tools = asyncio.run(create_server(bridge).list_tools())
    return {tool.name: tool for tool in tools}


def test_team_tool_catalog(catalog):
    for _, name in WRITES:
        tool = catalog[name]
        assert tool.annotations.readOnlyHint is False
        assert "expected_sender" in tool.inputSchema["properties"]
        assert tool.inputSchema["required"] == ["request"]
    for name in {WHOAMI, *(name for _, names in READS for name in names)}:
        assert catalog[name].annotations.readOnlyHint is True
    assert catalog[STATUS].inputSchema["required"] == ["team_id"]
    assert not catalog[WHOAMI].inputSchema.get("required")
    schema = catalog["team_work_create"].inputSchema["$defs"]["TeamWorkCreate"]
    assert "assignee_session" in schema["properties"]
    assert "assignee_session" not in schema["required"]


@pytest.fixture
def pinned_cli(catalog, tmp_path, monkeypatch):
    repo = os.environ.get("KIROS_REPO")
    if not repo:
        pytest.skip("Set KIROS_REPO for the offline pinned-source CLI check")
    pin = load_release_versions()["KIROS"]
    # Import the exact release tree, independent of the checkout's HEAD or installed CLI.
    source = tmp_path / "source.zip"
    source.write_bytes(
        subprocess.check_output(
            ["git", "-C", repo, "archive", "--format=zip", f"{pin}:src", "kiros"],
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
        )
    )
    calls = []
    connections = []
    replies = {
        WHOAMI: {"principal": "local", "session": None, "team_expected_sender_v1": True},
        "team_get": {"id": "core", "members": {}},
        "team_session_get": {"sessions": []},
        "team_work_list": {"work": [], "truncated": False},
        "team_messages": {"messages": []},
    }

    peer = SimpleNamespace(session=None)
    replies[STATUS] = dict(
        can_manage=True,
        revision=7,
        candidates=[dict(principal="claude", session_id="provider-2", generation=3)],
    )

    class OfflinePool:
        async def connect(self, target):
            assert target is peer
            connections.append(target.principal)

        async def call(self, server, name, arguments):
            assert server == "daemon"
            calls.append((name, arguments))
            return SimpleNamespace(structuredContent=replies.get(name, {"ok": True}))

    @asynccontextmanager
    async def offline(*, call_timeout):
        yield OfflinePool()

    def local_peer(config, principal):
        peer.principal = principal
        return peer

    with patch.dict(sys.modules):
        for name in list(sys.modules):
            if name == "kiros" or name.startswith("kiros."):
                del sys.modules[name]
        monkeypatch.syspath_prepend(str(source))
        from kiros import cli, coordinator, launcher

        assert launcher.__file__.startswith(str(source))
        monkeypatch.setattr(cli, "load_config", lambda: SimpleNamespace(language="en"))
        monkeypatch.delenv("KIRABRIDGE_SESSION_FILE", raising=False)
        monkeypatch.setattr(coordinator, "load_bridge_config", lambda path: SimpleNamespace())
        monkeypatch.setattr(coordinator, "local_peer", local_peer)
        monkeypatch.setattr(coordinator, "MCPClientPool", offline)

        def run(args, expected, code=0, *, session=None):
            peer.session = f"{session}:synthetic-secret" if session else None
            calls.clear()
            connections.clear()
            assert launcher.main(["team", *args, "--principal", "local"]) == code
            assert connections == (["local"] if expected else [])
            assert [name for name, _ in calls] == expected
            for name, payload in calls:
                validate(payload, catalog[name].inputSchema)
                if name == WHOAMI:
                    assert payload == {}
                elif name in {tool for _, tool in WRITES}:
                    assert set(payload) == {"request", "expected_sender"}
                    assert payload["expected_sender"] == {"principal": "local", "session": session}
                    assert "expected_sender" not in payload["request"]
                else:
                    assert "expected_sender" not in payload
            assert "synthetic-secret" not in repr(calls)
            return dict(calls)

        yield run, replies


def test_pinned_kiros_team_cli_matches_mcp(pinned_cli):
    run, replies = pinned_cli
    for session in ("codex#1", None):
        replies[WHOAMI]["session"] = session
        for args, tool in WRITES:
            expected = [WHOAMI, STATUS, HANDOFF] if tool == HANDOFF else [WHOAMI, tool]
            calls = run(args, expected, session=session)
            request = calls[tool]["request"]
            if tool == HANDOFF:
                assert calls[STATUS] == {"team_id": "core"}
                assert request["principal"] == "claude"
                assert request["session_id"] == "provider-2"
                assert request["generation"] == 3
                assert request["expected_revision"] == 7
            elif tool == "team_work_create":
                assert "assignee_session" not in request
    args = ["assign", "core", "claude", "Review", "Check", "--assignee-session"]
    calls = run([*args, "claude#2"], [WHOAMI, "team_work_create"])
    assert calls["team_work_create"]["request"]["assignee_session"] == "claude#2"
    run([*args, "provider-2"], [], code=2)
    run(["coordinator", "handoff", "core", "claude", "claude#2"], [], code=2)


def test_pinned_kiros_refuses_unverified_writes(pinned_cli):
    run, replies = pinned_cli
    valid = dict(replies[WHOAMI], session="codex#1")
    for identity in (
        {"principal": "local", "team_expected_sender_v1": True},
        dict(valid, principal="other"),
        dict(valid, session="provider-2"),
        dict(valid, session="codex#2"),
        dict(valid, session=None),
        {"principal": "local", "session": "codex#1"},
        *(dict(valid, team_expected_sender_v1=value) for value in (False, None, 1, "true")),
    ):
        replies[WHOAMI] = identity
        for args, _ in WRITES:
            run(args, [WHOAMI], code=2, session="codex#1")


def test_pinned_kiros_does_not_retry_rejected_sender(pinned_cli):
    run, replies = pinned_cli
    replies[WHOAMI]["session"] = "codex#1"
    for args, tool in WRITES:
        replies[tool] = {"error": {"code": "session_unauthorized"}}
        expected = [WHOAMI, STATUS, HANDOFF] if tool == HANDOFF else [WHOAMI, tool]
        run(args, expected, code=2, session="codex#1")


def test_pinned_kiros_reads_without_account_probe(pinned_cli):
    run, replies = pinned_cli
    replies[WHOAMI] = {"error": {"code": "forbidden"}}
    for args, expected in READS:
        calls = run(args, expected)
        if "team_work_list" in calls:
            assert calls["team_work_list"]["compact"] is True


def test_pinned_kiros_legacy_server_without_sender_capability(pinned_cli):
    run, replies = pinned_cli
    replies[WHOAMI] = {"principal": "local", "session": None}
    for args, _ in WRITES:
        run(args, [WHOAMI], code=2)

    # A bound inbox still verifies the window, without requiring the write capability.
    replies[WHOAMI]["session"] = "codex#1"
    run(["inbox", "core", "--json"], [WHOAMI, "team_messages"], session="codex#1")
    replies[WHOAMI]["session"] = "codex#2"
    run(["inbox", "core", "--json"], [WHOAMI], code=2, session="codex#1")
