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
CASES = (
    (["assign", "core", "claude", "Review", "Check", "it"], "team_work_create"),
    (["claim", "core", "tw-1"], "team_work_claim"),
    (["progress", "core", "tw-1", "Waiting", "--blocked"], "team_work_progress"),
    (["complete", "core", "tw-1", "Done"], "team_work_complete"),
    (["coordinator", "status", "core", "--json"], STATUS),
    (["coordinator", "handoff", "core", "claude", "provider-2"], HANDOFF),
)


@pytest.fixture
def catalog(bridge):
    tools = asyncio.run(create_server(bridge).list_tools())
    return {tool.name: tool for tool in tools}


def test_team_tool_catalog(catalog):
    for _, name in CASES:
        tool = catalog[name]
        assert tool.annotations.readOnlyHint is (name == STATUS)
        assert tool.inputSchema["required"] == ["team_id" if name == STATUS else "request"]


def test_pinned_kiros_team_cli_matches_mcp(catalog, tmp_path, monkeypatch):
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

    @asynccontextmanager
    async def offline(**options):
        async def invoke(name, arguments):
            calls.append((name, arguments))
            if name == STATUS:
                return dict(
                    can_manage=True,
                    revision=7,
                    candidates=[dict(principal="claude", session_id="provider-2", generation=3)],
                )
            return {"ok": True}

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
        for args, tool in CASES:
            calls.clear()
            assert launcher.main(["team", *args, "--principal", "local"]) == 0
            assert [name for name, _ in calls] == ([STATUS, HANDOFF] if tool == HANDOFF else [tool])
            for name, payload in calls:
                validate(payload, catalog[name].inputSchema)
        handoff = calls[-1][1]["request"]
        assert (handoff["session_id"], handoff["generation"], handoff["expected_revision"]) == (
            "provider-2",
            3,
            7,
        )
        calls.clear()
        assert (
            launcher.main(
                [
                    "team",
                    "coordinator",
                    "handoff",
                    "core",
                    "claude",
                    "claude#2",
                    "--principal",
                    "local",
                ]
            )
            == 2
        )
        assert calls == []
