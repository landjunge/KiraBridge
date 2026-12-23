"""One identity per CLI session: replies reach the asking window, never a sibling window."""

import json

import pytest
from test_team_manager import domain as imported_domain
from test_team_manager import message

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.message_overview import inbox
from kirabridge.session_identity import (
    ENVIRONMENT,
    end,
    header_from_environment,
    issue,
    sessions,
    verify,
    write_file,
)

domain = imported_domain


def credential(domain, principal):
    session_id, key = issue(domain.store, principal, principal)
    return session_id, f"{session_id}:{key}"


def test_sessions_are_numbered_per_agent_and_never_reused(domain):
    first, header = credential(domain, "codex")
    second, _ = credential(domain, "codex")
    assert (first, second) == ("codex#1", "codex#2")
    assert verify(domain.store, "codex", header) == "codex#1"
    assert verify(domain.store, "codex", None) is None
    assert end(domain.store, "codex#1") and not end(domain.store, "codex#1")
    with pytest.raises(BridgeError):
        verify(domain.store, "codex", header)  # ended
    assert credential(domain, "codex")[0] == "codex#3"
    states = {row["id"]: row["state"] for row in sessions(domain.store, "codex")}
    assert states == {"codex#1": "ended", "codex#2": "active", "codex#3": "active"}
    assert all("key" not in str(row) for row in sessions(domain.store))


@pytest.mark.parametrize("header", ["codex#2:wrong", "grok#1:x", "codex:x", "codex#2"])
def test_a_wrong_or_foreign_session_credential_is_refused(domain, header):
    credential(domain, "codex")
    credential(domain, "codex")
    with pytest.raises(BridgeError) as refused:
        verify(domain.store, "codex", header)
    assert refused.value.code == "session_unauthorized"


def test_another_principal_cannot_use_a_session(domain):
    _, header = credential(domain, "codex")
    with pytest.raises(BridgeError):
        verify(domain.store, "grok", header)


def test_the_credential_file_is_private_and_read_from_the_environment(tmp_path):
    path = tmp_path / "sessions" / "claude-2.json"
    write_file(path, "claude#2", "k" * 40)
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert header_from_environment({ENVIRONMENT: str(path)}) == "claude#2:" + "k" * 40
    assert header_from_environment({}) is None
    path.write_text(json.dumps({"session": "bad id", "key": "x"}))
    with pytest.raises(BridgeError):
        header_from_environment({ENVIRONMENT: str(path)})


def test_a_reply_reaches_only_the_session_that_asked(domain):
    asking, _ = credential(domain, "codex")
    sibling, _ = credential(domain, "codex")
    question = domain.send(
        "codex", message(recipient="grok", kind="question", idempotency_key="q1"), session=asking
    )
    assert question["sender_session"] == asking
    answer = domain.send(
        "grok",
        message(recipient="codex", kind="answer", reply_to=question["id"], idempotency_key="a1"),
    )
    assert answer["recipient_session"] == asking
    # The sibling window of the same principal neither sees nor acknowledges the answer.
    seen = inbox(domain.bridge, "codex", session=sibling)
    assert answer["id"] not in {item["id"] for item in seen["items"]}
    with pytest.raises(BridgeError):
        domain.ack("codex", "test-team", answer["id"], session=sibling)
    with pytest.raises(BridgeError):
        domain.ack("codex", "test-team", answer["id"])  # a client without session
    mine = inbox(domain.bridge, "codex", session=asking)
    item = next(item for item in mine["items"] if item["id"] == answer["id"])
    assert item["to_session"] == asking and asking in item["speech"]
    assert domain.ack("codex", "test-team", answer["id"], session=asking)["acknowledged"]


def test_reading_as_a_sibling_session_does_not_acknowledge_foreign_mail(domain):
    domain.config.team.auto_ack_on_observe = ["codex"]
    asking, _ = credential(domain, "codex")
    sibling, _ = credential(domain, "codex")
    question = domain.send(
        "codex", message(recipient="grok", kind="question", idempotency_key="q2"), session=asking
    )
    answer = domain.send(
        "grok",
        message(recipient="codex", kind="answer", reply_to=question["id"], idempotency_key="a2"),
    )
    inbox(domain.bridge, "codex", session=sibling)
    row = domain.store.db.execute(
        "SELECT acknowledged FROM team_messages WHERE id=?", (answer["id"],)
    ).fetchone()
    assert row["acknowledged"] is None
    inbox(domain.bridge, "codex", session=asking)
    row = domain.store.db.execute(
        "SELECT acknowledged FROM team_messages WHERE id=?", (answer["id"],)
    ).fetchone()
    assert row["acknowledged"] is None


def test_a_message_can_name_one_active_session_of_the_recipient(domain):
    target, _ = credential(domain, "grok")
    sent = domain.send(
        "codex",
        message(recipient="grok", recipient_session=target, idempotency_key="direct-session"),
    )
    assert sent["recipient_session"] == target
    with pytest.raises(BridgeError) as unknown:
        domain.send(
            "codex",
            message(recipient="grok", recipient_session="grok#9", idempotency_key="no-such"),
        )
    assert unknown.value.code == "session_unknown"
    with pytest.raises(BridgeError):
        domain.send(  # a session of another principal is not this recipient's
            "codex",
            message(recipient="codex", recipient_session=target, idempotency_key="foreign"),
        )


def test_a_reply_cannot_be_redirected_to_another_session(domain):
    asking, _ = credential(domain, "codex")
    other, _ = credential(domain, "codex")
    question = domain.send(
        "codex", message(recipient="grok", kind="question", idempotency_key="q3"), session=asking
    )
    with pytest.raises(BridgeError) as redirected:
        domain.send(
            "grok",
            message(
                recipient="codex",
                kind="answer",
                reply_to=question["id"],
                recipient_session=other,
                idempotency_key="a3",
            ),
        )
    assert redirected.value.code == "reply_conflict"


def test_messages_without_sessions_keep_their_previous_behavior(domain):
    sent = domain.send("codex", message(recipient="grok", idempotency_key="plain"))
    assert sent["sender_session"] is None and sent["recipient_session"] is None
    assert domain.ack("grok", "test-team", sent["id"])["acknowledged"]


def test_peer_carries_the_session_header(monkeypatch, tmp_path, config):
    from kirabridge import local_runtime

    path = tmp_path / "s.json"
    write_file(path, "claude#4", "z" * 40)
    monkeypatch.setenv(ENVIRONMENT, str(path))
    monkeypatch.setattr(local_runtime, "token_for", lambda *_: "t" * 40)
    peer = local_runtime.peer(config, "claude")
    assert peer.session == "claude#4:" + "z" * 40
    assert "z" * 40 not in repr(peer)


# Findings from Codex's independent review of #433 (team message 1262).


def test_team_log_hides_mail_for_another_session_of_the_caller(domain):
    from kirabridge.message_overview import team_read

    target, _ = credential(domain, "grok")
    sibling, _ = credential(domain, "grok")
    sent = domain.send(
        "codex", message(recipient="grok", recipient_session=target, idempotency_key="log")
    )
    ids = lambda page: {row["id"] for row in page["messages"]}  # noqa: E731
    assert sent["id"] not in ids(team_read(domain.bridge, "grok", "test-team", session=sibling))
    assert sent["id"] not in ids(team_read(domain.bridge, "grok", "test-team"))
    assert sent["id"] in ids(team_read(domain.bridge, "grok", "test-team", session=target))
    assert sent["id"] in ids(team_read(domain.bridge, "codex", "test-team"))  # other member


def test_foreign_session_mail_is_filtered_before_the_page_limit(domain):
    domain.config.team.max_pending_per_member = 100
    target, _ = credential(domain, "grok")
    sibling, _ = credential(domain, "grok")
    for number in range(6):
        domain.send(
            "codex",
            message(recipient="grok", recipient_session=sibling, idempotency_key=f"s{number}"),
        )
    own = domain.send(
        "codex", message(recipient="grok", recipient_session=target, idempotency_key="own")
    )
    page = inbox(domain.bridge, "grok", session=target, limit=3)
    assert own["id"] in {item["id"] for item in page["items"]}
    newest = inbox(domain.bridge, "grok", session=target, latest_count=3)
    assert [item["id"] for item in newest["items"]] == [own["id"]]


def test_only_the_addressed_session_may_reply(domain):
    target, _ = credential(domain, "grok")
    other, _ = credential(domain, "grok")
    question = domain.send(
        "codex",
        message(recipient="grok", kind="question", recipient_session=target, idempotency_key="rq"),
    )
    reply = message(recipient="codex", kind="answer", reply_to=question["id"])
    for session, key in ((other, "r-other"), (None, "r-none")):
        with pytest.raises(BridgeError) as refused:
            domain.send("grok", reply.model_copy(update={"idempotency_key": key}), session=session)
        assert refused.value.code == "reply_conflict"
    answered = domain.send(
        "grok", reply.model_copy(update={"idempotency_key": "r-ok"}), session=target
    )
    assert answered["sender_session"] == target


def test_session_addressed_messages_take_no_name_based_wake(domain):
    from test_one_channel import tickets, wire

    wire(domain, "grok")
    target, _ = credential(domain, "grok")
    sent = domain.send(
        "local",
        message(
            recipient="grok", kind="question", recipient_session=target, idempotency_key="wake"
        ),
    )
    assert (sent["wake_state"], sent["wake_reason"]) == ("failed", "session_addressed")
    assert tickets(domain) == []
    assert sent["recipient_session"] == target
    sibling, _ = credential(domain, "grok")

    def context_ids(session):
        return {
            row["id"] for row in domain.context("grok", "test-team", session=session)["messages"]
        }

    assert sent["id"] in context_ids(target)
    assert sent["id"] not in context_ids(sibling) and sent["id"] not in context_ids(None)
    assert domain._message("test-team", sent["id"])["acknowledged"] is None
    with pytest.raises(BridgeError) as denied:
        domain.ack("grok", "test-team", sent["id"], session=sibling)
    assert denied.value.code == "not_found"
    assert domain.ack("grok", "test-team", sent["id"], session=target)["acknowledged"]
    assert tickets(domain) == []


def test_idempotency_keys_belong_to_one_session(domain):
    first, _ = credential(domain, "codex")
    second, _ = credential(domain, "codex")
    request = message(recipient="grok", idempotency_key="same-key")
    a = domain.send("codex", request, session=first)
    b = domain.send("codex", request, session=second)
    assert a["id"] != b["id"]
    assert domain.send("codex", request, session=first)["id"] == a["id"]


def test_new_session_operation_does_not_consume_a_literal_legacy_key(domain):
    session, _ = credential(domain, "codex")
    scoped = message(idempotency_key="raw|key")
    literal = scoped.model_copy(update={"idempotency_key": f"{session}|raw|key"})
    first = domain.send("codex", scoped, session=session)
    second = domain.send("codex", literal)
    assert first["id"] != second["id"]
    operations = domain.store.db.execute(
        "SELECT operation,idem FROM team_operations WHERE object_id IN (?,?)",
        (first["id"], second["id"]),
    )
    assert {tuple(row) for row in operations} == {
        (f"message.session:{session}", scoped.idempotency_key),
        ("message", literal.idempotency_key),
    }
    assert domain.send("codex", scoped, session=session)["id"] == first["id"]
    assert domain.send("codex", literal)["id"] == second["id"]


def test_existing_scoped_receipt_replays_only_for_its_recorded_session(domain, monkeypatch):
    session, _ = credential(domain, "codex")
    scoped = message(idempotency_key="old-scoped")
    literal = scoped.model_copy(update={"idempotency_key": f"{session}|old-scoped"})
    previous = domain.send("codex", scoped, session=session)
    # Represent a pre-existing #436 operation without sending a second message.
    domain.store.db.execute(
        "UPDATE team_operations SET operation='message',idem=?,request_hash=? WHERE object_id=?",
        (literal.idempotency_key, digest(literal.model_dump()), previous["id"]),
    )
    assert domain.send("codex", scoped, session=session)["id"] == previous["id"]
    assert (
        domain.store.db.execute(
            "SELECT COUNT(*) FROM team_operations WHERE object_id=?", (previous["id"],)
        ).fetchone()[0]
        == 1
    )

    def unexpected_ticket(*args, **kwargs):
        pytest.fail("A foreign historical receipt must not reach delivery")

    monkeypatch.setattr(domain, "_delivery_ticket", unexpected_ticket)
    with pytest.raises(BridgeError) as denied:
        domain.send("codex", literal)
    assert denied.value.code == "idempotency_conflict"


def test_legacy_digest_collision_fails_closed_but_proved_different_request_can_start(
    domain, monkeypatch
):
    session, _ = credential(domain, "codex")
    scoped = message(idempotency_key="old-key")
    literal = scoped.model_copy(update={"idempotency_key": f"{session}|old-key"})
    legacy = domain.send("codex", literal)
    assert domain.send("codex", literal)["id"] == legacy["id"]

    def unexpected_ticket(*args, **kwargs):
        pytest.fail("An ambiguous historical receipt must not reach delivery")

    with monkeypatch.context() as patch:
        patch.setattr(domain, "_delivery_ticket", unexpected_ticket)
        with pytest.raises(BridgeError) as denied:
            domain.send("codex", scoped, session=session)
        assert denied.value.code == "idempotency_conflict"
        assert domain.store.db.execute("SELECT COUNT(*) FROM team_messages").fetchone()[0] == 1
    proved_different = scoped.model_copy(update={"body": "Proved different submission"})
    separate = domain.send("codex", proved_different, session=session)
    assert separate["id"] != legacy["id"] and separate["sender_session"] == session


def test_legacy_operation_with_unverifiable_message_owner_cannot_dispatch(domain, monkeypatch):
    session, _ = credential(domain, "codex")
    scoped = message(idempotency_key="unverifiable")
    literal = scoped.model_copy(update={"idempotency_key": f"{session}|unverifiable"})
    previous = domain.send("codex", literal)
    domain.store.db.execute("UPDATE team_messages SET sender='grok' WHERE id=?", (previous["id"],))

    def unexpected_ticket(*args, **kwargs):
        pytest.fail("An unverifiable historical receipt must not reach delivery")

    monkeypatch.setattr(domain, "_delivery_ticket", unexpected_ticket)
    for request, owner in ((literal, None), (scoped, session)):
        with pytest.raises(BridgeError) as denied:
            domain.send("codex", request, session=owner)
        assert denied.value.code == "idempotency_conflict"
    assert domain.store.db.execute("SELECT COUNT(*) FROM team_messages").fetchone()[0] == 1


def test_message_get_respects_the_session_boundary(domain):
    target, _ = credential(domain, "grok")
    sibling, _ = credential(domain, "grok")
    sent = domain.send(
        "codex", message(recipient="grok", recipient_session=target, idempotency_key="get")
    )
    with pytest.raises(BridgeError):
        domain.alias_get("grok", sent["id"], session=sibling)
    assert domain.alias_get("grok", sent["id"], session=target)["id"] == sent["id"]


def launch_fixture(store, task_id, generation, *, state="completed"):
    from kirabridge.session_identity import record_launch

    session_id, key = issue(store, "codex", "codex", launch_task_id=task_id)
    store.db.execute(
        "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,state,created,updated) "
        "VALUES(?,'local',?,'hash','session.open','{}','running',1,1)",
        (task_id, task_id),
    )
    if generation is not None:
        record_launch(store, task_id, generation)
    store.db.execute("UPDATE tasks SET state=? WHERE id=?", (state, task_id))
    return session_id, f"{session_id}:{key}"


async def test_archive_uses_exact_process_ownership_and_keeps_addressed_receipts(
    domain, monkeypatch
):
    from unittest.mock import AsyncMock

    from kirabridge import session_identity as identity

    store = domain.store
    boot = "boot-fixture"
    monkeypatch.setattr(identity, "boot_identity", lambda: boot)

    def generation(pid, birth="12"):
        return {"pid": pid, "boot": boot, "birth": birth}

    observed = {
        11: generation(11),  # Hiding its terminal has no effect on a live process.
        12: generation(12, "19"),  # The old process identity is gone; new PID owner is safe.
        13: None,  # Existing PID but outside the verified generation scope.
        15: generation(15),
    }
    monkeypatch.setattr(identity, "process_generation", lambda pid, _: observed[pid])
    live, _ = launch_fixture(store, "control-live", generation(11))
    reused, header = launch_fixture(store, "control-reused", generation(12))
    unreadable, _ = launch_fixture(store, "control-unreadable", generation(13))
    absent, _ = launch_fixture(store, "control-absent", generation(14))
    recovered, _ = launch_fixture(store, "control-recovered", generation(15), state="unknown")
    unbound, _ = launch_fixture(store, "control-unbound", None)
    legacy, _ = credential(domain, "codex")
    owner_ended, _ = credential(domain, "codex")
    end(store, owner_ended)
    question = domain.send(
        "codex",
        message(recipient="grok", kind="question", idempotency_key="after-launch"),
        session=reused,
    )
    answer = domain.send(
        "grok",
        message(
            recipient="codex",
            kind="answer",
            reply_to=question["id"],
            idempotency_key="answer-after-launch",
        ),
    )

    observe = AsyncMock(side_effect=[{11, 12, 13, 15}, set()])
    assert await identity.archive_ended_launches(store, observe) == 0
    observe = AsyncMock(return_value={11, 12, 13, 15})
    assert await identity.archive_ended_launches(store, observe) == 2
    assert await identity.archive_ended_launches(store, observe) == 0
    rows = {row["id"]: row for row in sessions(store)}
    assert rows[live]["lifecycle"] == rows[unreadable]["lifecycle"] == "current"
    assert rows[reused]["archive_reason"] == "pid_reused"
    assert rows[absent]["archive_reason"] == "process_absent"
    assert rows[owner_ended]["archive_reason"] == "owner_ended"
    assert rows[recovered]["lifecycle"] == rows[unbound]["lifecycle"] == "unknown"
    assert rows[legacy]["lifecycle"] == "unknown"
    assert verify(store, "codex", header) == reused
    with pytest.raises(BridgeError):
        domain.send("codex", message(idempotency_key="archived-send"), session=reused)
    assert domain.ack("codex", "test-team", answer["id"], session=reused)["acknowledged"]


async def test_archive_skips_original_task_changed_during_the_probe(domain, monkeypatch):
    from kirabridge import session_identity as identity

    store = domain.store
    generation = {"pid": 99, "boot": "boot-fixture", "birth": "123"}
    monkeypatch.setattr(identity, "boot_identity", lambda: generation["boot"])
    session_id, _ = launch_fixture(store, "control-race", generation)

    async def observe():
        store.db.execute("UPDATE tasks SET updated=2,state='unknown' WHERE id='control-race'")
        return {42}

    assert await identity.archive_ended_launches(store, observe) == 0
    assert sessions(store)[0]["id"] == session_id
    assert sessions(store)[0]["lifecycle"] == "unknown"


def test_launch_binding_requires_the_local_task_and_its_own_credential_path(domain, tmp_path):
    from kirabridge.session_identity import credential_path, launch_agent

    store = domain.store
    session_id, _ = issue(store, "codex", "codex", launch_task_id="control-exact")
    path = credential_path(tmp_path, session_id)
    task = {
        "id": "control-exact",
        "principal": "local",
        "operation": "session.open",
        "args": {
            "argv": [
                "codex",
                "-c",
                f"mcp_servers.kirabridge.env.{ENVIRONMENT}={json.dumps(str(path))}",
            ],
            "window_authorization": "the-operator-grant",
        },
    }
    assert launch_agent(store, task, tmp_path) == "codex"
    assert launch_agent(store, {**task, "principal": "codex"}, tmp_path) is None
    assert launch_agent(store, {**task, "id": "control-sibling"}, tmp_path) is None
    assert (
        launch_agent(
            store,
            {**task, "args": {**task["args"], "argv": ["codex", "--prompt", str(path)]}},
            tmp_path,
        )
        is None
    )
    assert (
        launch_agent(
            store, {**task, "args": {**task["args"], "window_authorization": ""}}, tmp_path
        )
        is None
    )
    with pytest.raises(BridgeError, match="already has a session"):
        issue(store, "codex", "codex", launch_task_id="control-exact")


def test_legacy_session_reader_preserves_schema_keys_and_id_counter(domain):
    store = domain.store
    session_id, header = credential(domain, "codex")
    store.db.execute("DROP TABLE host_session_launches")  # Reproduce the predecessor schema.
    assert verify(store, "codex", header) == session_id
    assert sessions(store)[0]["lifecycle"] == "unknown"
    assert not store.db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='host_session_launches'"
    ).fetchone()
    assert issue(store, "codex", "codex", launch_task_id="control-new")[0] == "codex#2"
    assert {row["id"] for row in sessions(store)} == {"codex#1", "codex#2"}


def test_failed_provisioning_never_activates_or_reuses_identity(domain, tmp_path, monkeypatch):
    from kirabridge import session_identity

    def fail(*args):
        raise OSError("synthetic delivery error")

    with monkeypatch.context() as patch:
        patch.setattr(session_identity, "write_file", fail)
        with pytest.raises(OSError):
            issue(domain.store, "codex", "codex", launch_task_id="control-test", data_dir=tmp_path)
    assert sessions(domain.store, "codex") == []
    identity, _ = issue(
        domain.store, "codex", "codex", launch_task_id="control-test", data_dir=tmp_path
    )
    assert identity == "codex#2"
    assert session_identity.credential_path(tmp_path, identity).stat().st_mode & 0o077 == 0
