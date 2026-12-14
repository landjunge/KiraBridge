import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from kirabridge.bridge_core.bridge import INPUTS, Bridge
from kirabridge.bridge_core.config import Config, PrincipalConfig
from kirabridge.bridge_core.models import TaskRequest


@pytest.fixture
def config(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    policy = PrincipalConfig(
        capabilities=[*INPUTS, "bridge.health", "task.read", "task.cancel", "agent.inspect"],
        roots=[str(workspace)],
        executables=[sys.executable],
        agents=["codex", "grok"],
    )
    result = Config(
        data_dir=str(tmp_path / "state"),
        concurrency=2,
        principals={"local": policy, "other": policy.model_copy(deep=True)},
    )
    # Unit-test legacy adapters independently. No persisted configuration can
    # disable the production visible route (its parser accepts Literal[True]).
    result.visible_handoffs.enabled = False
    return result


@pytest.fixture
def original_pids_present(bridge, monkeypatch):
    """Keep synthetic reservation checks independent of the Mac's real PID inventory."""

    async def process_ids():
        return {124, 457}

    monkeypatch.setattr(bridge.sessions.terminal_app, "process_ids", process_ids)


@pytest.fixture
def native_session_platform(monkeypatch):
    """Keep native-terminal tests on their injected transport on every host."""
    monkeypatch.setattr("kirabridge.session_manager.sys", SimpleNamespace(platform="darwin"))


@pytest.fixture
def bridge(config):
    instance = Bridge(config)

    @asynccontextmanager
    async def isolated_clipboard(text):
        # Unit fixtures must never read or modify the operator's real clipboard.
        yield SimpleNamespace(generation=1, restore_status="restored")

    instance.sessions.terminal_app.clipboard_owner = isolated_clipboard
    yield instance
    instance.store.close()


def request(operation="file.list", arguments=None, *, task_id="task-1", key=None, parent=None):
    return TaskRequest(
        task_id=task_id,
        idempotency_key=key or task_id,
        operation=operation,
        arguments=arguments or {},
        parent_id=parent,
    )


def submit(bridge, value, principal="local"):
    token = bridge.security.grant(principal, value)
    return bridge.submit(principal, value, token)


@pytest.fixture
def message_fixture_cleanup(monkeypatch):
    """Allow three real process censuses on a loaded Mac, keeping all ownership checks."""
    if sys.platform != "darwin":
        return
    from kirabridge import agent_manager, terminal_manager
    from kirabridge.platform_adapters import reap_process

    async def reap_fixture(process, **options):
        options.update(cleanup_timeout=25, census_timeout=5)
        await reap_process(process, **options)

    monkeypatch.setattr(agent_manager, "reap_process", reap_fixture)
    monkeypatch.setattr(terminal_manager, "reap_process", reap_fixture)
