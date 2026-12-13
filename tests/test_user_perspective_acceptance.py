"""A transport reply alone cannot demonstrate that a user operation succeeded."""

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("state", ["completed", "unknown", "running", "failed", "wrong_id"])
async def test_user_probe_verifies_result_identity_and_errors(monkeypatch, state):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import accept_e2e_user_perspective as suite

    async def call(who, tool, args):
        if tool == "session_catalog":
            value = {"error": {"code": "terminal_read_timeout"}}
        else:
            request = args["request"]
            value = {
                "id": "different" if state == "wrong_id" else request["task_id"],
                "operation": request["operation"],
                "state": "completed" if state == "wrong_id" else state,
                "result": {},
            }
        return SimpleNamespace(isError=False, structuredContent=value)

    pool = SimpleNamespace(call=call)
    assert not (await suite.call_tool(pool, "local", "session_catalog", {}))["ok"]
    result = await suite.call_operation(pool, "local", "system.info")
    assert result["ok"] is (state == "completed")


@pytest.mark.parametrize("printed", [False, True])
async def test_user_terminal_probe_requires_printed_line(tmp_path, monkeypatch, printed):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import accept_e2e_user_perspective as suite

    marker = None

    async def call(who, tool, args):
        nonlocal marker
        if tool == "terminal_control":
            marker = args["argv"][1]
            value = {"state": "running"}
        else:
            assert tool == "task_get"
            output = f"$ /bin/echo {marker}\r\n" + (marker + "\r\n" if printed else "")
            value = {
                "state": "completed",
                "args": {"argv": ["/bin/echo", marker]},
                "result": {"exit_code": 0, "terminal_output": output},
            }
        return SimpleNamespace(isError=False, structuredContent=value)

    result = await suite.check_terminal_control(SimpleNamespace(call=call), tmp_path)
    assert result["ok"] is printed
