"""KirOS worker adapter (kind ``kiros``): Core ownership, stdin prompt, tool grant."""

import json
import sys
from pathlib import Path

import pytest
from conftest import request, submit

from kirabridge.bridge_core.config import AgentConfig

PROMPT = "Summarize the fixture --not-a-flag"


def fake_kiros(tmp_path, lines, *, exit_code=0):
    """A stand-in ``kiros`` that records argv/stdin and prints protocol lines."""
    record = tmp_path / "kiros-record.json"
    executable = tmp_path / "kiros"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\nfrom pathlib import Path\n"
        "prompt = sys.stdin.read()\n"
        f"Path({str(record)!r}).write_text(json.dumps({{'argv': sys.argv[1:], 'stdin': prompt}}))\n"
        "print('kiros diagnostic line, not protocol', flush=True)\n"
        + "".join(f"print({line!r}, flush=True)\n" for line in lines)
        + f"sys.exit({exit_code})\n"
    )
    executable.chmod(0o700)
    return str(executable), record


def result_line(**values):
    return json.dumps({"kiros_worker": "1", "type": "result", **values})


STARTED = json.dumps({"kiros_worker": "1", "type": "started"})
OK = result_line(
    success=True,
    text="KIROS_OK",
    model="nvidia/nemotron-3-ultra-550b-a55b:free",
    prompt_tokens=7,
    completion_tokens=2,
    reported_cost_usd="0",
)


def configure(config, executable, *, model="nvidia/nemotron-3-ultra-550b-a55b:free", **extra):
    config.agents["kiros"] = AgentConfig(kind="kiros", executable=executable, model=model, **extra)
    config.principals["local"].agents = ["kiros"]
    config.principals["local"].executables.append(executable)


def kiros_request(config, **arguments):
    return request(
        "agent.execute",
        {
            "agent": "kiros",
            "prompt": PROMPT,
            "cwd": config.principals["local"].roots[0],
            "timeout": 10.0,
            **arguments,
        },
        task_id="kiros-worker",
        key="kiros-once",
    )


async def run(bridge, value):
    submit(bridge, value)
    async with bridge:
        return await bridge.tasks.wait("local", value.task_id)


def test_kiros_is_registered_as_a_headless_worker_kind(bridge, config, tmp_path):
    executable, _ = fake_kiros(tmp_path, [OK])
    configure(config, executable)
    adapter = bridge.agents.adapters["kiros"]
    assert adapter.interface_version == "1" and type(adapter).__name__ == "KirosAdapter"
    assert config.agents["kiros"].api_key_env == ""
    agent = bridge.agents.inventory(["kiros"])["agents"][0]
    assert agent["kind"] == "kiros" and agent["adapter_available"]
    assert agent["execution_mode"] == "isolated_text_only"


async def test_worker_turn_runs_once_with_the_prompt_on_stdin(bridge, config, tmp_path):
    executable, record = fake_kiros(tmp_path, [STARTED, OK])
    configure(config, executable)
    final = await run(bridge, kiros_request(config))
    assert final["state"] == "completed" and final["agent"] == "kiros"
    assert final["result"]["text"] == "KIROS_OK"
    evidence = final["result"]["evidence"]
    assert evidence["adapter"] == "kiros" and evidence["exit_code"] == 0
    assert evidence["model"] == "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert evidence["reported_cost_usd"] == "0" and evidence["prompt_tokens"] == 7
    assert evidence["local_tools_enabled"] is False
    seen = json.loads(record.read_text())
    assert seen["stdin"] == PROMPT
    assert seen["argv"] == ["worker", "--json", "--model", "nvidia/nemotron-3-ultra-550b-a55b:free"]
    assert not bridge.terminal.sessions


async def test_local_tools_need_the_existing_full_access_grant(bridge, config, tmp_path):
    executable, record = fake_kiros(tmp_path, [OK])
    configure(config, executable)
    final = await run(bridge, kiros_request(config, local_tools=True))
    assert final["state"] == "failed" and final["error"]["code"] == "agent_tools_denied"
    assert not record.exists()


async def test_granted_local_tools_reach_the_worker_as_its_tool_flags(bridge, config, tmp_path):
    executable, record = fake_kiros(tmp_path, [OK])
    configure(config, executable, bridge_tools=True, allow_local_tools=True)
    policy = config.principals["local"]
    policy.capabilities.append("agent.local_tools")
    policy.permission_level = "full"
    final = await run(bridge, kiros_request(config, local_tools=True))
    assert final["state"] == "completed", final.get("error")
    assert json.loads(record.read_text())["argv"][-2:] == ["--tools", "--auto-approve"]
    assert final["result"]["evidence"]["local_tools_enabled"] is True


@pytest.mark.parametrize(
    ("lines", "exit_code", "code"),
    [
        ([STARTED], 0, "agent_unconfirmed"),
        ([OK, OK], 0, "agent_protocol"),
        ([result_line(success="yes", text="x")], 0, "agent_protocol"),
    ],
)
async def test_missing_or_ambiguous_results_stay_unknown(
    bridge, config, tmp_path, lines, exit_code, code
):
    executable, _ = fake_kiros(tmp_path, lines, exit_code=exit_code)
    configure(config, executable)
    final = await run(bridge, kiros_request(config))
    assert final["state"] in {"unknown", "failed"}
    assert final["error"]["code"] == code


async def test_a_failed_worker_result_is_not_success(bridge, config, tmp_path):
    failed = result_line(success=False, text="", error="err.rate_limit")
    executable, _ = fake_kiros(tmp_path, [failed], exit_code=2)
    configure(config, executable)
    final = await run(bridge, kiros_request(config))
    assert final["state"] == "failed" and final["error"]["code"] == "agent_exit_nonzero"
    result = final["result"]
    assert result["text"] == "" and result["evidence"]["error"] == "err.rate_limit"


async def test_cwd_outside_the_principal_roots_is_refused(bridge, config, tmp_path):
    executable, record = fake_kiros(tmp_path, [OK])
    configure(config, executable)
    final = await run(bridge, kiros_request(config, cwd=str(Path(tmp_path))))
    assert final["state"] == "failed" and final["error"]["code"] == "path_denied"
    assert not record.exists()
