"""One explicit, session-addressed team work forward using the relay's existing state."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from kirabridge.bridge_core.models import BridgeError, canonical, digest
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.private_files import private_json
from kirabridge.session_identity import SESSION_ID, header_from_environment
from kirabridge.team_manager.models import TeamMessageSend, TeamWorkCreate

WORK_ID = re.compile(r"tw-[0-9a-f]{32}")
MESSAGE_ID = re.compile(r"tm-[0-9a-f]{32}")
SHA256 = re.compile(r"[0-9a-f]{64}")


class ForwardError(RuntimeError):
    """A fixed, safe-to-display failure code."""


async def call(pool, peer, tool, arguments):
    response = await pool.call(peer, tool, arguments)
    value = response.structuredContent
    if response.isError or not isinstance(value, dict) or value.get("error"):
        raise ForwardError(f"{peer}_{tool}_unconfirmed")
    return value


def bound_message(value, team_id, message_id, principal, session, sender):
    expected = {
        "id": message_id,
        "team_id": team_id,
        "kind": "work",
        "recipient": principal,
        "recipient_session": session,
        "sender": sender,
        "reply_to": None,
    }
    sender_session = value.get("sender_session")
    if (
        any(value.get(key) != wanted for key, wanted in expected.items())
        or not isinstance(sender_session, str)
        or not SESSION_ID.fullmatch(sender_session)
    ):
        raise ForwardError("origin_message_binding")
    return sender_session


def check_work(work, principal, request, work_id):
    if (
        not isinstance(work_id, str)
        or not WORK_ID.fullmatch(work_id)
        or work.get("id") != work_id
        or work.get("root_id") != work_id
        or work.get("parent_id") is not None
        or work.get("assigned_by") != principal
        or any(work.get(key) != request[key] for key in ("team_id", "assignee", "title", "body"))
    ):
        raise ForwardError("owner_work_binding")


async def forward(config, state, save, team_id, message_id):
    route = config["team_forward"]
    principal = config["principal"]
    local_url, owner_url = config["kirabridge_url"], route["owner_url"]
    local = urlsplit(local_url)
    remote = urlsplit(owner_url)
    pin = route["owner_leaf_sha256"]
    if (
        team_id != route["origin_team"]
        or not MESSAGE_ID.fullmatch(message_id)
        or local.scheme not in {"http", "https"}
        or local.hostname not in {"127.0.0.1", "::1", "localhost"}
        or remote.scheme != "https"
        or not remote.hostname
        or any(url.username is not None or url.query or url.fragment for url in (local, remote))
        or owner_url == local_url
        or not SHA256.fullmatch(pin)
    ):
        raise ForwardError("forward_route_config")

    local_token = private_json(Path(config["kirabridge_credentials"]).expanduser())[principal]
    owner_token = os.environ.get(route["owner_token_env"], "")
    session_header = header_from_environment()
    if (
        not session_header
        or min(len(local_token), len(owner_token)) < 32
        or local_token == owner_token
    ):
        raise ForwardError("forward_credentials")
    origin_peer = Peer(
        "origin",
        url=local_url,
        token=local_token,
        session=session_header,
        ca_file=config.get("kirabridge_ca_file"),
        certificate_sha256=config.get("kirabridge_leaf_sha256"),
    )
    owner_peer = Peer(
        "owner",
        url=owner_url,
        token=owner_token,
        ca_file=str(Path(route["owner_certificate"]).expanduser()),
        certificate_sha256=pin,
    )
    async with MCPClientPool(call_timeout=10) as pool:
        await pool.connect(origin_peer)
        identity = await call(pool, "origin", "session_whoami", {})
        if identity != {"principal": principal, "session": session_header.partition(":")[0]}:
            raise ForwardError("origin_session_binding")
        original = await call(pool, "origin", "message_get", {"message_id": message_id})
        sender = route["origin_sender"]
        sender_session = bound_message(
            original, team_id, message_id, principal, identity["session"], sender
        )
        key = "team-origin-" + digest([team_id, message_id])
        work_request = TeamWorkCreate(
            team_id=route["owner_team"],
            assignee=route["owner_assignee"],
            title="Forwarded team work " + message_id,
            body=original["body"],
            idempotency_key=key,
        ).model_dump()
        binding = {
            "origin": {
                "endpoint": local_url,
                "team_id": team_id,
                "message_id": message_id,
                "sender": sender,
                "sender_session": sender_session,
                "forwarder": principal,
                "forwarder_session": identity["session"],
            },
            "owner": {
                "endpoint": owner_url,
                "leaf_sha256": pin,
                "principal": route["owner_principal"],
            },
            "idempotency_key": key,
            "request_sha256": digest(work_request),
        }
        entry = state.get(key)
        if key in state:
            if not isinstance(entry, dict) or entry.get("binding") != binding:
                raise ForwardError("forward_binding_conflict")
            if not entry.get("work_id"):
                return {"state": "unknown", "reason": "submit_unconfirmed"}

        await pool.connect(owner_peer)
        owner = await call(pool, "owner", "session_whoami", {})
        if owner != {"principal": route["owner_principal"], "session": None}:
            raise ForwardError("owner_principal_binding")
        if entry is None:
            queue = await call(
                pool,
                "origin",
                "queue_entry",
                {"queue_id": "team-messages/" + principal, "item_id": message_id, "max_chars": 1},
            )
            expected = {
                "id": message_id,
                "target": principal,
                "state": "queued",
                "hold": None,
                "withdrawal": None,
            }
            if (
                original.get("acknowledged", False) is not None
                or queue.get("delivery_active") is not True
                or any(
                    name not in queue or queue[name] != value for name, value in expected.items()
                )
            ):
                raise ForwardError("origin_message_ineligible")
            # A crash at or after this durable write cannot cause a second submit.
            entry = state[key] = {"binding": binding}
            save()
            try:
                created = await call(pool, "owner", "team_work_create", {"request": work_request})
                work_id = created.get("id")
                check_work(created, owner["principal"], work_request, work_id)
            except (BridgeError, ForwardError):
                return {"state": "unknown", "reason": "submit_unconfirmed"}
            entry["work_id"] = work_id
            save()

        work_id = entry["work_id"]
        work = await call(
            pool, "owner", "team_work_get", {"team_id": work_request["team_id"], "work_id": work_id}
        )
        check_work(work, owner["principal"], work_request, work_id)
        return await return_result(pool, work, entry, save)


async def return_result(pool, work, entry, save):
    work_id, state = work["id"], work["state"]
    if state != "completed":
        if "result_sha256" in entry:
            raise ForwardError("owner_result_conflict")
        return {"state": state, "work_id": work_id}
    result, core_id, evidence = work.get("result"), work.get("core_task_id"), work.get("evidence")
    if (
        core_id != "team-" + work_id
        or not isinstance(result, str)
        or not result
        or not isinstance(evidence, dict)
        or evidence.get("model_turn_completed") is not True
        or evidence.get("core_task_id") != core_id
    ):
        raise ForwardError("owner_result_unconfirmed")
    core_hash = evidence.get("core_result_sha256")
    if not isinstance(core_hash, str) or not SHA256.fullmatch(core_hash):
        raise ForwardError("owner_result_unconfirmed")
    result_hash = hashlib.sha256(result.encode()).hexdigest()
    if "result_sha256" in entry:
        if entry["result_sha256"] != result_hash or entry.get("core_result_sha256") != core_hash:
            raise ForwardError("owner_result_conflict")
    origin = entry["binding"]["origin"]
    reply = TeamMessageSend(
        team_id=origin["team_id"],
        recipient=origin["sender"],
        recipient_session=origin["sender_session"],
        kind="result",
        reply_to=origin["message_id"],
        idempotency_key="team-return-" + digest([entry["binding"]["idempotency_key"], work_id]),
        body=canonical(
            {
                "work_id": work_id,
                "core_task_id": core_id,
                "result_sha256": result_hash,
                "result": result,
            }
        ),
    ).model_dump(exclude_none=True)
    if "result_sha256" not in entry:
        entry["result_sha256"] = result_hash
        entry["core_result_sha256"] = core_hash
        save()
    reply_id = entry.get("reply_id")
    if reply_id:
        received = await call(pool, "origin", "message_get", {"message_id": reply_id})
    else:
        received = await call(pool, "origin", "team_message_send", {"request": reply})
    received_id = received.get("id")
    expected = {
        "team_id": origin["team_id"],
        "reply_to": origin["message_id"],
        "kind": "result",
        "sender": origin["forwarder"],
        "sender_session": origin["forwarder_session"],
        "recipient": origin["sender"],
        "recipient_session": origin["sender_session"],
        "body": reply["body"],
    }
    if (
        not isinstance(received_id, str)
        or not MESSAGE_ID.fullmatch(received_id)
        or (reply_id and received_id != reply_id)
        or any(received.get(key) != wanted for key, wanted in expected.items())
    ):
        raise ForwardError("origin_reply_unconfirmed")
    if not reply_id:
        entry["reply_id"] = received_id
        save()
    return {"state": "returned", "work_id": work_id, "reply_id": received_id}
