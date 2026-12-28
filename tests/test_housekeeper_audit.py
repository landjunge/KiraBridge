"""One exact read and no session, task, model or thread content in the report."""

import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from mcp.types import CallToolResult
from test_threaddesk_dynamic_lifecycle import configured, declared

from kirabridge import housekeeper_audit as check
from kirabridge.bridge_core.models import digest

THREAD = "abc123"
TOOL = "td_worker__context"


@pytest.fixture
def peer(config, monkeypatch):
    configured(config)
    monkeypatch.setattr(check, "load_config", lambda: config)
    manager = check.ThreadDeskManager(config)
    manager.connect = AsyncMock()
    manager.close = AsyncMock()
    manager.read_operation_catalog = AsyncMock(return_value=[declared(TOOL, readonly=True)])
    manager.authentication_meta = lambda principal, tool, args: None
    data = {
        "id": THREAD,
        "revision": 7,
        "project_id": "private-project",
        "mirror_id": None,
        "metadata_conflict_count": 2,
        "notes": "private-thread-content",
    }

    async def read(connection, tool, args, **kwargs):
        assert connection == "threaddesk" and tool == TOOL
        assert args["arguments"] == {"id": THREAD}
        workspace = args["workspace_id"]
        body = {"workspace_id": workspace, **data}
        return CallToolResult(
            content=[],
            structuredContent={
                "schema": "threaddesk.command-result.v1",
                "command": "worker.context",
                "workspace_id": workspace,
                "result": body,
                "next_offset": None,
                "result_digest": digest(body),
            },
        )

    manager.pool.call = AsyncMock(side_effect=read)
    monkeypatch.setattr(check, "ThreadDeskManager", lambda cfg: manager)
    return SimpleNamespace(manager=manager, data=data)


def test_one_exact_read_and_role_without_global_session(peer):
    report = check.audit(THREAD)
    assert set(report) == {"status", "role", "prompt", "thread_id", "revision", "finding", "pid"}
    assert report["status"] == "ok" and report["role"] == "housekeeper"
    assert report["thread_id"] == THREAD and report["revision"] == 7
    assert report["pid"] == os.getpid() and "Hausmeister" in report["prompt"]
    assert "2" in report["finding"] and "Projekt zugeordnet" in report["finding"]
    assert "private" not in json.dumps(report)
    peer.manager.pool.call.assert_awaited_once()
    peer.manager.close.assert_awaited_once()


def test_fresh_results_include_missing_project_and_present_mirror(peer):
    peer.data.update(revision=8, metadata_conflict_count=0, project_id=None, mirror_id="hidden")
    report = check.audit(THREAD)
    assert report["revision"] == 8 and "0" in report["finding"]
    assert "Keine Projektzuordnung" in report["finding"]
    assert "Spiegel hinterlegt" in report["finding"] and "hidden" not in str(report)


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "other"},
        {"workspace_id": "other"},
        {"revision": True},
        {"revision": -1},
        {"metadata_conflict_count": None},
        {"metadata_conflict_count": False},
        {"project_id": "/private"},
    ],
)
def test_unconfirmed_data_never_produces_a_finding(peer, bad):
    peer.data.update(bad)
    with pytest.raises(ValueError) as error:
        check.audit(THREAD)
    assert "private" not in str(error.value)
    peer.manager.close.assert_awaited_once()


@pytest.mark.parametrize("thread", ["", "../other", "abc\n", 42, None])
def test_invalid_id_cannot_start_a_peer(peer, thread):
    with pytest.raises(ValueError):
        check.audit(thread)
    peer.manager.connect.assert_not_awaited()


def test_denied_read_never_connects(config, peer):
    config.principals["local"].capabilities.remove("threaddesk.read")
    with pytest.raises(ValueError):
        check.audit(THREAD)
    peer.manager.connect.assert_not_awaited()


def test_non_read_tool_is_never_called(peer):
    peer.manager.read_operation_catalog.return_value = [declared(TOOL)]
    with pytest.raises(ValueError):
        check.audit(THREAD)
    peer.manager.pool.call.assert_not_awaited()
    peer.manager.close.assert_awaited_once()
