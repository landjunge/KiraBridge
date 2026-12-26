"""Authenticated MCP discovery through to a single bound simulated native input."""

# ruff: noqa: F401, F811
import pytest
from test_explicit_cli_edit import configure, frame
from test_guarded_cli_input import chat_client
from test_mcp import http_bridge
from test_session_return import key_visible, literal_visible, visible

from kirabridge.mcp_gateway.client import MCPClientPool, Peer


@pytest.mark.parametrize(
    "cli", ["codex", "claude", "grok", "qwen", "gemini", "copilot", "opencode", "kiros"]
)
@pytest.mark.parametrize("draft,submit", [("", True), ("AC", True), ("", False)])
async def test_exact_agent_prompt_once(
    chat_client, key_visible, http_bridge, cli, draft, submit, monkeypatch
):
    bridge, transport, row, _ = key_visible
    _, endpoint = http_bridge
    configure(bridge, row, cli)
    transport["text"] = frame(cli, draft)
    calls = []

    async def insert(pane, text, **guards):
        assert guards["identity_guard"][901].endswith("/bin/" + cli)
        assert guards["composer_only"] == cli
        calls.append(("paste", text))
        transport["text"] = frame(cli, "A" + text + "C" if draft else text, 2)

    async def enter(pane, **guards):
        assert guards["expected_screen"] == transport["text"]
        calls.append(("return", None))

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    async with MCPClientPool() as pool:
        await pool.connect(Peer("chatgpt", url=endpoint, token=chat_client))
        tools = {t.name: t for t in await pool.list_tools("chatgpt")}
        assert "expected_agent_pid" in tools["session_prompt"].inputSchema["required"]
        result = (
            await pool.call(
                "chatgpt",
                "operation_catalog",
                {"operations": ["terminal.visible", "terminal.output"]},
            )
        ).structuredContent
        assert "read_query" in result["error"]["message"]
        pane = dict(pane_id=row["pane_id"], expected_pid=900)
        view = (await pool.call("chatgpt", "session_read", pane)).structuredContent
        payload = dict(
            **pane,
            submit=submit,
            expected_cursor=view["next_cursor"],
            expected_agent_pid=view["input_readiness"]["binding"]["agent_pid"],
            task_id="session-prompt-once",
            idempotency_key="prompt-unique-once",
            text="Prüfe abcdef-abcdefg-abcdefghi.",
        )
        for _ in range(2):
            result = (await pool.call("chatgpt", "session_prompt", payload)).structuredContent
            assert result.get("id") == payload["task_id"], result
            task = await bridge.tasks.wait("chatgpt", payload["task_id"], timeout=5)
            assert task["state"] == "completed", task
            assert (
                task["result"]["submitted"] is (submit and not draft)
                and task["result"]["insertion_verified"]
            )
            assert not task["result"]["agent_confirmed"]
            readback = (
                await pool.call("chatgpt", "task_get", {"task_id": payload["task_id"]})
            ).structuredContent
            receipt = readback["prompt_delivery"]
            assert (
                receipt["stage"]
                == ("draft_preserved" if draft else "return_sent" if submit else "inserted")
                and receipt["insertion_verified"]
            )
            follow = dict(receipt["follow"])
            assert follow.pop("tool") == "session_read"
            assert follow.get("prompt_task_id") == payload["task_id"], str(readback.get("evidence"))
            observed = (await pool.call("chatgpt", "session_read", follow)).structuredContent
            assert observed["prompt_observation"]["stage"] == "still_visible_in_input", observed
            assert not observed["prompt_observation"]["execution_confirmed"]
            assert receipt["expected_agent_pid"] == 901 and receipt["transport_accepted"]
            assert (
                not receipt["agent_acceptance_observed"] and not receipt["agent_response_observed"]
            )
        assert calls == [("paste", payload["text"])] + (
            [] if draft or not submit else [("return", None)]
        )


async def test_interim_echo_is_private_and_no_second_paste(
    chat_client, key_visible, http_bridge, monkeypatch
):
    from test_codex_interim import setup_input

    bridge, endpoint = http_bridge
    _, transport, row, _ = key_visible
    await setup_input(bridge, transport, monkeypatch, row)
    terminal = bridge.sessions.terminal_app
    paste = terminal.insert

    async def insert(pane, text, **guards):
        assert guards["capture_echo"]
        await paste(pane, text, **guards)
        return {"echo": {"screen": transport["text"], "columns": 90}}

    async def unexpected_read(*args, **kwargs):
        pytest.fail("separate geometry read after paired snapshot")

    monkeypatch.setattr(terminal, "insert", insert)
    monkeypatch.setattr(terminal, "input_columns", unexpected_read)
    async with MCPClientPool() as clients:
        await clients.connect(Peer("chatgpt", url=endpoint, token=chat_client))
        args = dict(
            pane_id=row["pane_id"],
            expected_pid=900,
            expected_agent_pid=901,
            text="Einmal",
            intent="interim",
            task_id="interim-echo",
            idempotency_key="single-echo",
        )
        task = (await clients.call("chatgpt", "session_prompt", args)).structuredContent
        assert task.get("id") == "interim-echo", task
        done = await bridge.tasks.wait("chatgpt", task["id"], timeout=5)
        assert done["state"] == "completed", done
        assert "screen" not in done["result"]
        assert transport["literal_calls"] == [("paste", "Einmal"), ("return", None)]


def test_pending_approval_and_unknown_input_are_not_confirmation():
    from kirabridge.prompt_receipt import prompt_receipt

    task = dict(
        id="task",
        state="created",
        args=dict(text="x", pane_id="terminal:123:ttys004", expected_pid=9, expected_agent_pid=10),
    )
    receipt = prompt_receipt(task)
    assert receipt["approval_required"] and receipt["follow"]["tool"] == "task_get"
    assert not receipt["transport_accepted"]
    task.update(
        state="unknown",
        error={"code": "visible_focus_changed"},
        evidence={"last_observation": {"insertion_verified": True}},
    )
    receipt = prompt_receipt(task)
    assert receipt["stage"] == "outcome_unknown" and receipt["insertion_verified"]
    assert not receipt["return_observed"] and not receipt["automatic_retry"]


async def test_chatgpt_tool_search(chat_client, key_visible, http_bridge, tmp_path, monkeypatch):
    from test_appcard_run import finder_card
    from test_appcard_search import install
    from test_macos_provider import provider

    from kirabridge.appcards import runtime
    from kirabridge.platform_adapters.linux.provider import LinuxProvider

    card = finder_card()
    card["actions"].append(
        {
            "id": "script.get.file",
            "title": "Read",
            "effect": "read",
            "params": {"object": {"type": "app_object"}},
            "routes": [
                {
                    "id": "jxa",
                    "kind": "apple_event",
                    "command": "get",
                    "class": "file",
                    "property": "size",
                }
            ],
        }
    )
    install(tmp_path, monkeypatch, card)
    monkeypatch.setattr(runtime, "ranked", lambda item: pytest.fail("No host probes"))
    bridge, *_ = key_visible
    monkeypatch.setattr(bridge, "macos", provider())
    policy = bridge.config.principals["chatgpt"]
    policy.capabilities.extend(["accessibility.action", "process.inspect"])
    policy.permission_level = "medium"
    _, endpoint = http_bridge
    async with MCPClientPool() as pool:
        await pool.connect(Peer("chatgpt", url=endpoint, token=chat_client))

        async def search(q):
            reply = await pool.call("chatgpt", "tool_search", {"query": q})
            assert not reply.isError, reply.content
            return reply.structuredContent["results"]

        for q, tool in [
            ("Terminal Agent Prompt senden", "session_prompt"),
            ("Sitzung finden", "session_catalog"),
            ("Auftrag Rückmeldung Status", "read_query"),
            ("Terminal Ausgabe lesen", "read_query"),
            ("read draft", "session_read"),
            ("Fehler Ursache", "task_diagnose"),
            ("Entwurf Enter", "session_enter"),
            ("task_get", "task_get"),
            ("Wurde der Prompt angenommen", "task_get"),
            ("Warum ist der Auftrag blockiert", "task_diagnose"),
            ("Terminal auswählen", "session_catalog"),
            ("Find active session", "session_catalog"),
            ("last response", "session_read"),
            ("read stdout", "read_query"),
            ("Ergebnis lesen", "read_query"),
            ("Werkzeuge suchen", "tool_search"),
        ]:
            hits = await search(q)
            assert hits and hits[0]["route"]["tool"] == tool, hits
            if tool == "read_query":
                assert hits[0]["operation"] == (
                    "terminal.output"
                    if q in ("read stdout", "Terminal Ausgabe lesen")
                    else "task.observe"
                )
            if tool in {"task_get", "task_diagnose"}:
                assert len(hits) == 1
            if tool == "session_prompt":
                assert "expected_agent_pid" in hits[0]["required"]
        # A website is answered by its cards, and the arguments given can be sent as they are.
        (hit,) = await search("Schreib in Discord, dass das Update da ist")
        assert hit["operation"] == "browser.card" and hit["route"]["tool"] == "action_request"
        request = {"operation": "browser.card", "arguments": hit["arguments"]}
        request |= {"task_id": "discord-1", "idempotency_key": "discord-1"}
        level, policy.permission_level = policy.permission_level, "full"
        reply = await pool.call("chatgpt", "action_request", {"request": request})
        policy.permission_level = level
        assert reply.structuredContent["state"] == "completed", reply.structuredContent
        assert "discord.nachricht" in str(reply.structuredContent["result"])
        hit = await search("Finder Datei löschen")
        assert hit and hit[0]["available"] is None and hit[0]["status"] == "not_probed", hit
        assert (await search("Finder read"))[0]["action_id"] == "script.get.file"
        policy.permission_level = "ask"
        policy.automatic_operations = []
        for name in ("session.catalog", "session.read"):
            route = (await search(name))[0]
            assert route["permission_decision"]["approval_required"]
            assert route["route"]["tool"] == "action_request"
        policy.permission_level = "medium"
        linux = LinuxProvider(owned_terminal=bridge.sessions.linux)
        linux.capability_probe.facts["platform"] = "linux"
        monkeypatch.setattr(bridge, "macos", linux)
        assert all(
            hit.get("route", {}).get("tool") != "session_prompt"
            for hit in await search("Terminal Agent Prompt senden")
        )
        policy.capabilities = [
            c for c in policy.capabilities if c not in {"task.read", "accessibility.action"}
        ]
        assert not await search("Auftrag Rückmeldung Status")
        assert not await search("Finder Datei löschen")


async def test_late_claude_read_no_replay(chat_client, key_visible, http_bridge, monkeypatch):
    from test_explicit_cli_edit import claude_frame

    from kirabridge.bridge_core.models import BridgeError

    bridge, endpoint = http_bridge
    _, transport, row, _ = key_visible
    configure(bridge, row, "claude")
    transport["text"] = claude_frame("")
    calls = []

    async def insert(pane, text, **guards):
        calls.append(text)
        transport["text"] = claude_frame(text)

    async def enter(pane, **guards):
        calls.append("Return")
        raise BridgeError("session_transport_unavailable", "lost acknowledgement")

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    async with MCPClientPool() as pool:
        await pool.connect(Peer("chatgpt", url=endpoint, token=chat_client))
        args = dict(pane_id=row["pane_id"], expected_pid=900)
        tid = "late-claude"
        await pool.call(
            "chatgpt",
            "session_prompt",
            dict(
                args, expected_agent_pid=901, text="Example proof", task_id=tid, idempotency_key=tid
            ),
        )
        task = await bridge.tasks.wait("chatgpt", tid, timeout=8)
        assert task["state"] == "unknown", task
        receipt = bridge.task("chatgpt", tid)["prompt_delivery"]
        assert receipt["follow"]["prompt_task_id"] == tid
        for screen, expected in [
            (claude_frame("Example proof"), "still_visible_in_input"),
            ("❯ Another\n" + claude_frame(""), "unconfirmed"),
            ("❯ Example proof  \n" + claude_frame(""), "matching_transcript_entry"),
        ]:
            transport["text"] = screen
            result = (
                await pool.call("chatgpt", "session_read", dict(args, prompt_task_id=tid))
            ).structuredContent
            assert result.get("prompt_observation", {}).get("stage") == expected, result
            assert not result["prompt_observation"]["return_observed"]
        assert calls == ["Example proof", "Return"]


def test_codex_receipt_excludes_live_draft_duplicate_and_truncation():
    from kirabridge.prompt_receipt import codex_transcript

    prompt = "Grüße  123"
    line = "› " + prompt
    footer = "› Ask Codex to do anything\n\n  GPT-6 high · ~"
    assert codex_transcript(line + "\n\n• 42\n" + footer, prompt)
    for history in (
        "",
        line + "\n  continued\n",
        line + "\n\n" + line + "\n\n",
        line + "\n\n› Other\n\n",
        "» " + prompt + "\n\n",
    ):
        assert not codex_transcript(history + footer, prompt)
    assert not codex_transcript(line, prompt)
