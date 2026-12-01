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
    assert row["acknowledged"] is not None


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
    assert (sent["wake_state"], sent["wake_reason"]) == ("inbox_only", "session_addressed")
    assert tickets(domain) == []
    domain.restore_tickets()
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

    def unexpected_ticket(*args):
        pytest.fail("A foreign historical receipt must not reach delivery")

    monkeypatch.setattr(domain, "_ensure_ticket", unexpected_ticket)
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

    def unexpected_ticket(*args):
        pytest.fail("An ambiguous historical receipt must not reach delivery")

    monkeypatch.setattr(domain, "_ensure_ticket", unexpected_ticket)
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

    def unexpected_ticket(*args):
        pytest.fail("An unverifiable historical receipt must not reach delivery")

    monkeypatch.setattr(domain, "_ensure_ticket", unexpected_ticket)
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
