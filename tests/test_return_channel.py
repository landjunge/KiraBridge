"""Private ASGI console + synthetic MCP host. No login, network, tasks or service changes."""

import json
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from test_control_center import KEY, headers
from test_event_push import SECRET, URL, SimulatedHost

from kirabridge import event_queue
from kirabridge import return_channel as channel
from kirabridge.approval_console import ORIGIN, ApprovalConsole
from kirabridge.event_push import EVENT_NAME, EventError, EventJournal, EventPush
from kirabridge.operator_application import operator_application

PATH = "/api/control/return-channel"


@pytest.fixture
async def setup(tmp_path, monkeypatch, bridge, config):
    directory = (tmp_path / "events").resolve()
    monkeypatch.setenv("KIRABRIDGE_CHAT_EVENTS_STATE", str(directory))
    config.principals["chatgpt"] = config.principals["local"].model_copy(deep=True)
    host = SimulatedHost()
    host.key = SECRET
    journal = EventJournal(directory)
    push = EventPush(journal, config.state_path / "bridge.sqlite3", "chatgpt", host, AsyncMock())
    app = ApprovalConsole(operator_application(bridge), KEY)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as c:
            assert (await c.get(PATH)).status_code == 401
            c.headers.update(headers())
            yield c, push
    finally:
        journal.db.close()


def delivery(url=URL):
    return {"mode": "webhook", "url": url, "secret": SECRET}


@pytest.mark.parametrize("platform", ["macos", "debian"])
async def test_pair_receive_and_reconnect(setup, monkeypatch, platform):
    client, push = setup
    monkeypatch.setattr(channel, "system", lambda: platform)
    assert (await client.get(PATH)).json()["state"] == "unavailable"
    assert not await push.deliver_once()
    assert (await client.get(PATH)).json()["state"] == "idle"
    assert (
        await client.post(
            PATH, headers={"Origin": "https://other.invalid"}, json={"action": "connect"}
        )
    ).status_code == 403
    pair = (await client.post(PATH, json={"action": "connect"})).json()
    assert pair["state"] == "pairing" and pair["platform"] == platform
    args = {"task_id": pair["pairing_id"]}
    assert channel.PROBE in {e["name"] for e in push.event_list()["events"]}
    ordinary = (await push.subscribe(EVENT_NAME, args, delivery()))["id"]
    selected = (await push.subscribe(channel.PROBE, args, delivery()))["id"]
    other = (await push.subscribe(channel.PROBE, args, delivery(URL + "-other")))["id"]
    assert set((await client.get(PATH)).json()["targets"]) == {selected, other}
    with pytest.raises(EventError):
        push.binding(args["task_id"], selected)
    send = dict(action="probe", pairing_id=args["task_id"], target=selected, consent=True)
    for invalid in [dict(consent=1), dict(target=ordinary), dict(pairing_id="stale")]:
        assert (await client.post(PATH, json={**send, **invalid})).status_code == 409
    assert not await push.deliver_once()
    assert (await client.post(PATH, json=send)).json()["state"] == "pending"
    assert (await client.post(PATH, json=send)).status_code == 409
    assert await push.deliver_once()
    assert not await push.deliver_once()
    assert not event_queue.rows(push)
    push.authorize_task.assert_not_awaited()
    events = [
        (url, json.loads(body))
        for url, body, _ in push.sender.calls
        if "eventId" in json.loads(body)
    ]
    assert len(events) == 1 and events[0][0] == URL
    event = events[0][1]
    assert event["name"] == channel.PROBE
    data = event["data"]
    status = await client.get(PATH)
    assert status.json()["state"] == "awaiting_receipt"
    for hidden in [SECRET, URL, data["receipt_token"], data["code"], other]:
        assert hidden not in status.text
    confirm = dict(action="confirm", pairing_id=args["task_id"], target=selected, code=data["code"])
    assert (await client.post(PATH, json=confirm)).status_code == 409
    with pytest.raises(EventError):
        push.receipt(other, event["eventId"], args["task_id"], data["receipt_token"])
    push.receipt(selected, event["eventId"], args["task_id"], data["receipt_token"])
    assert (await client.get(PATH)).json()["state"] == "awaiting_code"
    wrong = f"{(int(data['code']) + 1) % 100000000:08d}"
    assert (await client.post(PATH, json={**confirm, "code": wrong})).status_code == 409
    assert (await client.post(PATH, json=confirm)).json()["state"] == "connected"
    pulse = channel.setting(push.db, channel.PULSE)
    channel.save(push.db, channel.PULSE, {**pulse, "at": time.time() - 30})
    assert (await client.get(PATH)).json()["state"] == "offline"
    # Fresh sender, same persisted binding. A failed challenge cannot turn the status green.
    push = EventPush(push.journal, push.source_db, push.principal, push.sender, AsyncMock())
    push.sender.bad_challenge = True
    assert not await push.deliver_once()
    assert (await client.get(PATH)).json()["state"] == "offline"
    assert push.sender.calls[-1][0] == URL
    push.sender.bad_challenge = False
    push._pulse_at = push._check_after = 0
    assert not await push.deliver_once()
    assert sum("eventId" in json.loads(body) for _, body, _ in push.sender.calls) == 1
    assert (await client.get(PATH)).json()["state"] == "connected"
    push.db.execute("UPDATE subscriptions SET expires=0 WHERE id=?", (selected,))
    assert (await client.get(PATH)).json()["state"] == "expired"
    with pytest.raises(EventError):
        await push.subscribe(channel.PROBE, args, delivery(URL + "-other"))
    await push.subscribe(channel.PROBE, args, delivery())
    assert (await client.get(PATH)).json()["state"] == "connected"
    assert not await push.deliver_once()
    push.unsubscribe(channel.PROBE, args, delivery())
    assert (await client.get(PATH)).json()["state"] == "revoked"
    with pytest.raises(EventError):
        await push.subscribe(channel.PROBE, args, delivery())
    assert (
        await client.post(PATH, json=dict(action="disconnect", pairing_id=args["task_id"]))
    ).json()["state"] == "idle"


async def test_unconfirmed_transport_never_replayed(setup, monkeypatch):
    client, push = setup
    monkeypatch.setattr(channel, "system", lambda: "unsupported")
    assert (await client.get(PATH)).json()["state"] == "unsupported"
    monkeypatch.setattr(channel, "system", lambda: "debian")
    await push.deliver_once()
    pair = (await client.post(PATH, json={"action": "connect"})).json()["pairing_id"]
    sub = await push.subscribe(channel.PROBE, {"task_id": pair}, delivery())
    push.sender.timeout = True
    await client.post(
        PATH, json=dict(action="probe", consent=True, target=sub["id"], pairing_id=pair)
    )
    wrong = EventPush(
        push.journal, push.source_db.parent / "other", "chatgpt", push.sender, AsyncMock()
    )
    assert not await wrong.deliver_once()
    assert len(push.sender.calls) == 1
    monkeypatch.setattr(channel, "system", lambda: "macos")
    assert (await client.get(PATH)).json()["state"] == "unavailable"
    assert not await push.deliver_once()
    monkeypatch.setattr(channel, "system", lambda: "debian")
    assert await push.deliver_once()
    push.recover()
    assert not await push.deliver_once()
    assert len(push.sender.calls) == 2
    assert (await client.get(PATH)).json()["state"] == "failed"
