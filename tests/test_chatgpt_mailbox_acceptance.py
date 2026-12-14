"""Run the ChatGPT acceptance entry point against a private authenticated MCP server."""

import json
import secrets
import sys
from pathlib import Path

import pytest

from kirabridge.automatic_review_demo import isolated_http
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import PrincipalConfig, TeamWorkerConfig


@pytest.mark.parametrize("probe_available", [True, False])
async def test_mailbox_acceptance_requires_isolation(
    config, tmp_path, monkeypatch, probe_available
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import accept_e2e_chatgpt_perspective as suite

    monkeypatch.delenv("KIRABRIDGE_SESSION_FILE", raising=False)
    config.principals.clear()
    config.team.enabled = True
    names = ["chatgpt", "local", "codex", "qwen3"]
    for name in names:
        policy = PrincipalConfig(
            capabilities=[
                "bridge.health",
                "agent.inspect",
                "agent.status",
                "message.send",
                "message.read",
                "message.ack",
                "team.read",
            ],
            message_peers=[other for other in names if other != name],
            approval_mode="automatic",
            token_env="TEST_MAILBOX_" + name.upper(),
        )
        monkeypatch.setenv(policy.token_env, secrets.token_hex(32))
        config.principals[name] = policy
        config.team.workers[name] = TeamWorkerConfig()

    client_config = config.model_copy(deep=True)
    if not probe_available:
        del client_config.principals["qwen3"]
    monkeypatch.setattr(suite, "load_config", lambda: client_config)
    monkeypatch.setattr(sys, "argv", ["accept", "--output", str(tmp_path)])
    async with isolated_http(Bridge(config)):
        client_config.port = config.port
        status = await suite.main()

    summary = json.loads((tmp_path / "summary.json").read_text())
    assert "mailbox_round_trip" not in summary["checks"]
    mailbox = summary["checks"]["message_history"]
    for check in (mailbox, summary["checks"]["recipient_not_rewritten"]):
        assert check["history_verified"] and check["history_unchanged"]
        assert check["delivered_to_recipient"] is check["acknowledged"] is False
    assert summary["checks"]["recipient_not_rewritten"]["leaked_to_coordinator"] is False
    assert mailbox["isolation_clean"] is (True if probe_available else None)
    assert mailbox["ok"] is probe_available
    assert all(c["ok"] for k, c in summary["checks"].items() if k != "message_history")
    assert summary["all_ok"] is probe_available
    assert status == (0 if probe_available else 1)
