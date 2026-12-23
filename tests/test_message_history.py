"""Authenticated MCP history reads must never consume a message."""

import pytest
from test_team_chatgpt_status_e2e import CHATGPT_TOKEN, chatgpt_identity
from test_team_gateway import http_bridge as http_bridge_fixture
from test_team_gateway import setup_team
from test_team_return_path import grant_message_read

from kirabridge.mcp_gateway.client import Peer
from kirabridge.session_identity import issue
from kirabridge.team_manager.models import TeamMessageSend

http_bridge = http_bridge_fixture


@pytest.mark.parametrize("principal", ["chatgpt", "local"])
async def test_history_session_boundary(http_bridge, monkeypatch, principal):
    bridge, endpoint, pool = await setup_team(http_bridge)
    try:
        chatgpt_identity(bridge.config, monkeypatch)
        grant_message_read(bridge)
        assert bridge.config.team.auto_ack_on_observe == ["chatgpt"]
        bridge.config.team.max_pending_per_member = 100
        team, sender, bare, token = "gateway", "other", "owner", "local-test-" + "a" * 40
        if principal == "chatgpt":
            team, sender, bare, token = "inbox", "local", "chatgpt", CHATGPT_TOKEN
            await pool.connect(Peer(bare, url=endpoint, token=token))
            created = await pool.call(
                "owner",
                "team_create",
                dict(
                    request=dict(
                        team_id=team,
                        name="Test",
                        members={"chatgpt": "worker"},
                        coordinator="local",
                        idempotency_key="second",
                    )
                ),
            )
            assert created.structuredContent["id"] == team

        sessions = {}
        for label in ("target", "sibling"):
            sid, key = issue(bridge.store, principal, principal)
            sessions[label] = sid
            await pool.connect(Peer(label, url=endpoint, token=token, session=f"{sid}:{key}"))
        await pool.connect(
            Peer("bad", url=endpoint, token=token, session=f"{sessions['target']}:wrong")
        )

        def send(body, label=None):
            request = TeamMessageSend(
                team_id=team,
                recipient=principal,
                recipient_session=sessions.get(label),
                kind="result",
                body=body,
                idempotency_key=body,
            )
            return bridge.teams.send(sender, request)["id"]

        first, middle, last = [send(f"target-{i}", "target") for i in range(3)]
        sibling = send("sibling", "sibling")
        generic = send("generic")
        db = bridge.store.db
        cursor = db.execute("SELECT seq FROM team_messages WHERE id=?", (first,)).fetchone()[0]

        def rows():
            return [
                list(map(tuple, db.execute(query)))
                for query in (
                    "SELECT * FROM team_messages ORDER BY seq",
                    "SELECT * FROM messages ORDER BY id",
                )
            ]

        before = rows()

        async def read(label, tool="team_messages", **params):
            data = (await pool.call(label, tool, params)).structuredContent
            assert rows() == before
            return data

        exact = dict(team_id=team, session_inbox=True, limit=1)
        for label, after, expected in (
            ("target", 0, last),
            ("target", cursor, middle),
            ("sibling", 0, sibling),
        ):
            page = await read(label, after=after, **exact)
            assert page["session"] == sessions[label] and page["read_only"]
            assert [m["id"] for m in page["messages"]] == [expected]
        for label in (bare, "bad"):
            assert (await read(label, **exact))["error"]["code"] == "session_unauthorized"
        assert (await read("target", session_inbox=True))["error"]["code"] == "invalid_request"

        for label, expected in (
            (bare, {generic}),
            ("target", {first, middle, last, generic}),
            ("sibling", {sibling, generic}),
        ):
            for tool, params in (
                ("team_messages", dict(team_id=team, session_inbox=False)),
                ("team_messages", {}),
                ("team_messages", dict(session_inbox=False)),
                ("team_messages", {"latest": 10}),
                ("messages_overview", {}),
            ):
                page = await read(label, tool, **params)
                assert page["read_only"] and page["history_only"]
                assert page["acknowledged_by_read"] == {"direct": [], "team": []}
                assert page["total"] == len(expected)
                assert {
                    m["id"] for m in page["messages" if "team_id" in params else "items"]
                } == expected

        # Only an explicit ACK by the addressed session can change the receipt.
        args = dict(team_id=team, message_id=last)
        denied = await pool.call("sibling", "team_message_ack", args)
        assert denied.structuredContent["error"]["code"] == "not_found"
        assert rows() == before
        accepted = await pool.call("target", "team_message_ack", args)
        assert accepted.structuredContent["acknowledged"]
        assert rows() != before
        before = rows()
        page = await read("target", "messages_overview")
        assert {m["id"] for m in page["items"] if m["read"]} == {last}
    finally:
        await pool.__aexit__(None, None, None)
