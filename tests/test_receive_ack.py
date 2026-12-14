"""Log access never delivers, re-queues or acknowledges an old message."""

import asyncio

import pytest
from test_message_overview import direct, team
from test_team_manager import domain as imported_domain

from kirabridge.message_overview import OBSERVE_CAPABILITY, inbox, observe, team_read

domain = imported_domain


def snapshot(domain):
    return {
        table: [tuple(row) for row in domain.store.db.execute(f"SELECT * FROM {table}")]
        for table in (
            "messages",
            "message_jobs",
            "message_events",
            "team_messages",
            "team_events",
            "audit",
        )
    }


@pytest.mark.parametrize("recipient", ["chatgpt", "grok"])
def test_observers_and_coordinators_cannot_deliver_history(domain, recipient):
    domain.config.principals[recipient].capabilities.append(OBSERVE_CAPABILITY)
    domain.store.db.execute("UPDATE teams SET coordinator=?", (recipient,))
    sender = "codex" if recipient == "chatgpt" else "chatgpt"
    direct(domain, sender, recipient, "d-kira")
    team(domain, sender, recipient, "t-kira")
    before = snapshot(domain)
    for result in (
        observe(domain.bridge, recipient),
        inbox(domain.bridge, recipient, latest_count=1),
        team_read(domain.bridge, recipient, "test-team"),
    ):
        assert result["read_only"] and result["history_only"]
        assert result["acknowledged_by_read"] == {"direct": [], "team": []}
        assert result["active_count"] == result["new_count"] == result["unread_count"] == 0
    assert snapshot(domain) == before


@pytest.mark.parametrize("state", ["queued", "running", "completed", "failed", "unknown"])
def test_persisted_status_alone_never_creates_work(domain, state):
    direct(domain, "codex", "chatgpt", "old")
    domain.store.db.execute(
        "INSERT INTO message_jobs(message_id,state) SELECT id,? FROM messages WHERE idem='old' "
        "ON CONFLICT(message_id) DO UPDATE SET state=excluded.state",
        (state,),
    )
    before = snapshot(domain)
    result = inbox(domain.bridge, "chatgpt")
    assert result["total"] == 1 and result["active_count"] == 0
    assert not result["items"][0]["active"]
    assert snapshot(domain) == before


async def test_live_delivery_disappears_even_while_worker_waits_for_reply(domain):
    direct(domain, "codex", "chatgpt", "live")
    db = domain.store.db
    identifier = db.execute("SELECT id FROM messages WHERE idem='live'").fetchone()[0]
    db.execute(
        "INSERT INTO message_jobs(message_id,state) VALUES(?,'running') "
        "ON CONFLICT(message_id) DO UPDATE SET state=excluded.state",
        (identifier,),
    )
    receiver = domain.bridge.message_receiver.direct
    task = receiver.active[identifier] = asyncio.get_running_loop().create_future()
    event = receiver.ready[identifier] = asyncio.Event()
    result = inbox(domain.bridge, "chatgpt")
    assert result["active_count"] == 1 and result["items"][0]["active"]
    event.set()
    assert not task.done()
    assert inbox(domain.bridge, "chatgpt")["active_count"] == 0
    event.clear()
    db.execute("UPDATE message_jobs SET state='unknown' WHERE message_id=?", (identifier,))
    assert inbox(domain.bridge, "chatgpt")["active_count"] == 0
    db.execute("UPDATE message_jobs SET state='running' WHERE message_id=?", (identifier,))
    db.execute("UPDATE messages SET delivered=1 WHERE id=?", (identifier,))
    assert inbox(domain.bridge, "chatgpt")["active_count"] == 0
    task.set_result(None)
