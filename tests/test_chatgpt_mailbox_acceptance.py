"""Run the ChatGPT acceptance entry point against a private authenticated MCP server."""

import json
import secrets
import sys
from pathlib import Path

import pytest

from kirabridge.automatic_review_demo import isolated_http
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import PrincipalConfig, TeamWorkerConfig
from kirabridge.message_overview import OBSERVE_CAPABILITY, observe


@pytest.mark.parametrize(
    "probe_available,cooperating",
    [(True, True), (False, True), (True, False)],
    ids=["True", "False", "silent"],
)
async def test_mailbox_acceptance_requires_isolation(
    config, tmp_path, monkeypatch, probe_available, cooperating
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
    bridge = Bridge(config)
    if cooperating:
        # Two synthetic internal observers, independent of the public history reader.
        # The real MCP calls and their results are left intact.
        for recipient in ("local", "codex"):
            config.principals[recipient].capabilities.append(OBSERVE_CAPABILITY)
            config.team.auto_ack_on_observe.append(recipient)
        call = suite.call_tool

        async def with_recipient(pool, who, tool, args):
            result = await call(pool, who, tool, args)
            if tool == "message_send" and result["ok"]:
                sent = result["value"]
                recipient = sent["recipient"]
                assert recipient in ("local", "codex") and sent["sender"] == "chatgpt"
                assert not sent["acknowledged"] and not sent["delivered"]
                page = observe(
                    bridge, recipient, recipient=recipient, after_direct=sent["seq"] - 1, limit=1
                )
                assert [item["id"] for item in page["items"]] == [sent["id"]]
                assert page["acknowledged_by_read"] == {"direct": [sent["seq"]], "team": []}
            return result

        monkeypatch.setattr(suite, "call_tool", with_recipient)
    async with isolated_http(bridge):
        client_config.port = config.port
        status = await suite.main()

    summary = json.loads((tmp_path / "summary.json").read_text())
    mailbox = summary["checks"]["mailbox_round_trip"]
    if not cooperating:
        assert mailbox["isolation_clean"] is True
        assert not mailbox["delivered_to_recipient"] and not mailbox["acknowledged"]
        assert not mailbox["ok"] and not summary["all_ok"] and status == 1
        third = summary["checks"]["recipient_not_rewritten"]
        assert not third["acknowledged"] and not third["ok"]
        return
    assert mailbox["delivered_to_recipient"] and mailbox["acknowledged"]
    assert mailbox["isolation_clean"] is (True if probe_available else None)
    assert mailbox["ok"] is probe_available
    assert all(c["ok"] for k, c in summary["checks"].items() if k != "mailbox_round_trip")
    assert summary["all_ok"] is probe_available
    assert status == (0 if probe_available else 1)
