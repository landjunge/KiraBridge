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
from test_release_package_contract import script

from kirabridge.mcp_gateway.server import create_server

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
    pin = script("build_release").KIROS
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
        WHOAMI: {"principal": "local", "session": "codex#1"},
        "team_get": {"id": "core", "members": {}},
        "team_session_get": {"sessions": []},
        "team_work_list": {"work": [], "truncated": False},
        "team_messages": {"messages": []},
    }

    @asynccontextmanager
    async def offline(**options):
        connections.append(options["principal"])

        async def invoke(name, arguments):
            calls.append((name, arguments))
            if name == STATUS:
                return dict(
                    can_manage=True,
                    revision=7,
                    candidates=[dict(principal="claude", session_id="provider-2", generation=3)],
                )
            return replies.get(name, {"ok": True})

        yield invoke

    with patch.dict(sys.modules):
        for name in list(sys.modules):
            if name == "kiros" or name.startswith("kiros."):
                del sys.modules[name]
        monkeypatch.syspath_prepend(str(source))
        from kiros import cli, coordinator, launcher

        assert launcher.__file__.startswith(str(source))
        monkeypatch.setattr(cli, "load_config", lambda: SimpleNamespace(language="en"))
        monkeypatch.setattr(coordinator, "connection", offline)

        def run(args, expected, code=0):
            calls.clear()
            connections.clear()
            assert launcher.main(["team", *args, "--principal", "local"]) == code
            assert connections == (["local"] if expected else [])
            assert [name for name, _ in calls] == expected
            for name, payload in calls:
                validate(payload, catalog[name].inputSchema)
                if name == WHOAMI:
                    assert payload == {}
            return dict(calls)

        yield run, replies


@pytest.mark.parametrize("capabilities", [{}, {"team_expected_sender_v1": True}])
def test_pinned_kiros_team_cli_matches_mcp(pinned_cli, capabilities):
    run, replies = pinned_cli
    for session in ("codex#1", None):
        # The pinned legacy client accepts both server generations.
        replies[WHOAMI] = {"principal": "local", "session": session, **capabilities}
        for args, tool in WRITES:
            expected = [WHOAMI, STATUS, HANDOFF] if tool == HANDOFF else [WHOAMI, tool]
            calls = run(args, expected)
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
    for identity in (
        {"principal": "local"},
        {"principal": "other", "session": "claude#2"},
        {"principal": "local", "session": "provider-2"},
    ):
        replies[WHOAMI] = identity
        for args, _ in WRITES:
            run(args, [WHOAMI], code=2)


def test_pinned_kiros_reads_without_account_probe(pinned_cli):
    run, replies = pinned_cli
    replies[WHOAMI] = {"error": {"code": "forbidden"}}
    for args, expected in READS:
        calls = run(args, expected)
        if "team_work_list" in calls:
            assert calls["team_work_list"]["compact"] is True
