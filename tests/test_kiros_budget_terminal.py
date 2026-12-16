"""Run KirOS in a fresh PTY against a loopback-only Bridge and simulated provider."""

import asyncio
import importlib
import os
import shutil
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_openrouter_adapter import _config, _tollgate_catalog_reader

from kirabridge.agent_manager.openrouter_budget import (
    OpenRouterBudgetGrant,
    TollGateOpenRouterDispatcher,
)
from kirabridge.configured_workflow import package_fingerprint
from kirabridge.session_identity import issue, write_file

pytest_plugins = ("test_mcp",)


@pytest.mark.parametrize("surface", ["pty", "desktop"])
async def test_real_kiros_terminal_continues_one_budget_pause(
    http_bridge, monkeypatch, tmp_path, surface
):
    if not os.environ.get("KIROS_REPO"):
        pytest.skip("Set KIROS_REPO to the pinned KirOS checkout")
    if surface == "desktop" and (sys.platform != "darwin" or not shutil.which("xcrun")):
        pytest.skip("macOS native KirOS window fixture")
    pty = pytest.importorskip("pty")
    tollgate = pytest.importorskip("tollgate")
    from tollgate.accounting import accounts, db
    from tollgate.workflow_control import WorkflowControl, WorkflowScope

    bridge, _ = http_bridge
    monkeypatch.setenv("TOLLGATE_HOME", str(tmp_path / "tollgate"))
    for name in ("GNOM_WS", "TOLLGATE_CONFIG", "GNOM_KEYS_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        importlib.import_module("tollgate.gateway.admit"),
        "admit",
        lambda *_a, **_kw: SimpleNamespace(allowed=True),
    )
    model = "deepseek/deepseek-v4.1-flash"
    ref = "env:OPENROUTER_API_KEY_TEST_BUDGET_TERMINAL"
    monkeypatch.setenv(ref.removeprefix("env:"), "synthetic-pty-test-key")
    with closing(db.connect()) as conn:
        accounts.add_account(conn, "test-account", "openrouter", "api", credential_ref=ref)
    scope = WorkflowScope("project", "terminal-test")
    control = WorkflowControl()
    actor = "openrouter"
    consumer = "terminal-lane"
    control.configure_budget(scope, actor, consumer, 0)
    bridge.config.agents[actor] = _config(
        model=model,
        openrouter_fallback_models=[],
        openrouter_credential_routes={model: {"sources": [{"reference": ref}]}},
        openrouter_allow_paid=True,
        openrouter_paid_max_output_tokens=16,
        openrouter_paid_max_prompt_bytes=4096,
        openrouter_paid_max_cost_usd="0.001",
    )
    policy = bridge.config.principals["local"]
    policy.agents = [actor]
    policy.approval_mode = "automatic"
    policy.capabilities += ["agent.execute"]
    adapter = bridge.agents.adapters["openrouter_api"]
    adapter.paid_dispatcher = TollGateOpenRouterDispatcher(
        SimpleNamespace(source_package_sha256=package_fingerprint(Path(tollgate.__file__).parent)),
        lambda *_: OpenRouterBudgetGrant(
            "project", "terminal-test", actor, consumer, "test-account", ref
        ),
    )
    catalogue = _tollgate_catalog_reader(model)

    async def read_provider(provider, ids):
        assert provider == "openrouter"
        result = await catalogue.read_openrouter(ids)
        result["models"][0]["capabilities"] = ["text"]
        return result

    adapter.model_catalog_reader = SimpleNamespace(
        read_openrouter=catalogue.read_openrouter,
        read_provider=read_provider,
    )

    async def inventory_catalog():
        return await read_provider("openrouter", [model])

    async def synthetic_terminal_observation(*_args):
        return {"terminal_observation": {"status": "not_authorized"}}

    monkeypatch.setattr(bridge.agents, "openrouter_model_catalog", inventory_catalog)
    monkeypatch.setattr("kirabridge.discovery.live", synthetic_terminal_observation)
    calls = []

    def provider(request):
        calls.append(request.headers["Authorization"])
        return httpx.Response(
            200,
            json={
                "id": "synthetic-response",
                "model": model,
                "usage": {"cost": "0.000006"},
                "choices": [{"message": {"content": "Synthetic answer"}, "finish_reason": "stop"}],
            },
        )

    adapter.client_factory = lambda **kw: httpx.AsyncClient(
        transport=httpx.MockTransport(provider), **kw
    )

    session, key = issue(bridge.store, "local", "kiros")
    session_file = tmp_path / "session.json"
    write_file(session_file, session, key)
    config_path = tmp_path / "bridge.toml"
    config_path.write_text(
        f'host="127.0.0.1"\nport={bridge.config.port}\n'
        '[principals.local]\ntoken_env="BRIDGE_TEST_TOKEN"\n'
    )
    env = os.environ.copy()
    env.pop("KIRABRIDGE_SESSION_FILE", None)
    root = Path(env["KIROS_REPO"])
    env["PYTHONPATH"] = os.pathsep.join(
        (str(root / "src"), str(Path(__file__).resolve().parents[1] / "src"))
    )
    env["HOME"] = str(tmp_path)
    arguments = (
        sys.executable,
        "-B",
        "-m",
        "kiros.cli",
        "--lang",
        "en",
        "--principal",
        "local",
        "--api",
        actor,
        "--model",
        model,
        "--bridge-config",
        str(config_path),
        "--session-file",
        str(session_file),
        "--workdir",
        str(policy.roots[0]),
    )

    def approve():
        assert calls == []
        (budget,) = control.status(scope)["budgets"]
        assert budget["spent"] == budget["reserved"] == 0
        control.configure_budget(scope, actor, consumer, 100, authorize_increase=True)

    if surface == "desktop":
        await exercise_desktop_budget_pause(tmp_path, arguments, env, approve)
        assert calls == ["Bearer synthetic-pty-test-key"]
        (budget,) = control.status(scope)["budgets"]
        assert (budget["spent"], budget["reserved"]) == (6, 0)
        return

    master, slave = pty.openpty()
    process = None
    output = bytearray()

    async def expect(marker):
        deadline = asyncio.get_running_loop().time() + 20
        while marker not in output:
            if asyncio.get_running_loop().time() >= deadline:
                pytest.fail(output.decode(errors="replace"))
            try:
                output.extend(os.read(master, 8192))
            except BlockingIOError:
                pass
            except OSError:
                pytest.fail(output.decode(errors="replace"))
            await asyncio.sleep(0.03)

    try:
        process = await asyncio.create_subprocess_exec(
            *arguments,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=env,
        )
        os.close(slave)
        slave = None
        os.set_blocking(master, False)
        await expect(b"kiros> ")
        os.write(master, b"/model\n")
        await expect(b"KiraBridge access: openrouter")
        await expect(b"paid, USD per 1M tokens: input 0.0498 / output 0.1992")
        assert calls == []
        os.write(master, b"synthetic terminal turn\n")
        await expect(b"press Enter to continue")
        approve()
        os.write(master, b"\n")
        await expect(b"Synthetic answer")
        assert calls == ["Bearer synthetic-pty-test-key"]
        del output[: output.index(b"Synthetic answer") + len(b"Synthetic answer")]
        await expect(b"kiros> ")
    finally:
        if slave is not None:
            os.close(slave)
        os.close(master)
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()


async def exercise_desktop_budget_pause(tmp_path, arguments, env, approve):
    import shlex

    from test_kiros_workspace_ui_native import compile_workspace_fixture

    binary, launcher, document = await asyncio.to_thread(compile_workspace_fixture, tmp_path)
    entry = tmp_path / "kiros-test-cli"
    entry.write_text("#!/bin/sh\nexec " + shlex.join(arguments) + "\n")
    entry.chmod(0o700)
    env = {**env, "KIROS_BUDGET_FIXTURE_STATE": str(tmp_path)}
    process = await asyncio.create_subprocess_exec(
        str(binary),
        str(tmp_path / "workspace.json"),
        str(launcher),
        str(document),
        str(entry),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    output = asyncio.create_task(process.communicate())
    paused = tmp_path / "paused"
    try:
        try:
            async with asyncio.timeout(45):
                while not paused.exists():
                    if output.done():
                        _, stderr = output.result()
                        pytest.fail(stderr.decode(errors="replace"))
                    await asyncio.sleep(0.03)
        except TimeoutError:
            pytest.fail("The native desktop did not render the budget pause")
        approve()
        (tmp_path / "approved").touch()
        _, stderr = await asyncio.wait_for(asyncio.shield(output), 30)
        assert process.returncode == 0, stderr.decode(errors="replace")
        assert (tmp_path / "completed").read_text() == paused.read_text()
    finally:
        if process.returncode is None:
            process.kill()
        await output
