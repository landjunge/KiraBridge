"""Local consent for a host-created MCP probe subscription. No task routing grants."""

import asyncio
import hashlib
import hmac
import json
import os
import platform
import re
import secrets
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError

WAKE = "kirabridge.kira.completion"
PROBE = "kirabridge.channel.probe"
PAIR = "channel.chatgpt.v1"
PULSE = PAIR + ".sender"
PATTERN = "^pair_[a-f0-9]{32}$"


def system():
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "linux":
        try:
            if platform.freedesktop_os_release().get("ID") == "debian":
                return "debian"
        except OSError:
            pass
    return "unsupported"


def setting(db, key):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def save(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value)))


def identity(source, host):
    return hashlib.sha256(f"{host}:{Path(source).resolve()}".encode()).hexdigest()


def sender_pulse(push):
    if push.principal != "chatgpt":
        return
    now = time.time()
    if 0 <= now - getattr(push, "_pulse_at", 0) < 5:
        return
    host = system()
    if host == "unsupported":
        return
    source = identity(push.source_db, host)
    pair = setting(push.db, PAIR)
    if pair and pair.get("source") != source:
        return
    old = setting(push.db, PULSE)
    restart = not getattr(push, "_pulse_at", None) or not 0 <= now - old.get("at", 0) < 20
    restore = bool(
        pair.get("confirmed_at")
        and not pair.get("revoked")
        and (restart or old.get("reconnecting"))
    )
    save(
        push.db,
        PULSE,
        {
            "source": source,
            "at": now,
            "reconnecting": restore,
            "wake_available": push.authorize_work is not None,
        },
    )
    push._pulse_at = now
    if restore and now >= getattr(push, "_check_after", 0):
        return pair


async def reconnect(push, pair):
    """Revalidate only the existing callback after interruption. Never extend its grant."""
    import httpx

    from kirabridge.event_push import EventError

    sub = push.journal.subscription(push.principal, pair["target"])
    if (
        sub["state"] != "active"
        or sub["expires"] <= time.time()
        or sub["task_id"] != pair["id"]
        or sub["target"] != ("kira:" if pair.get("wake_capable") else "probe:") + pair["target"]
    ):
        return
    push._check_after = time.time() + 30
    try:
        async with asyncio.timeout(5):
            await push.verify_callback(sub["id"], sub["secret"], sub["url"])
    except (EventError, httpx.HTTPError, TimeoutError):
        return
    with push.journal.transaction():
        current = push.journal.subscription(push.principal, pair["target"])
        if (
            setting(push.db, PAIR) == pair
            and current["secret"] == sub["secret"]
            and current["state"] == "active"
            and current["expires"] > time.time()
        ):
            save(
                push.db,
                PULSE,
                {
                    "source": pair["source"],
                    "at": time.time(),
                    "wake_available": push.authorize_work is not None,
                },
            )
            push._check_after = 0


def pairing_matches(push, task, sub):
    pair = setting(push.db, PAIR)
    return (
        pair.get("source") == identity(push.source_db, system())
        and pair.get("id") == task
        and pair.get("target", sub) == sub
        and not pair.get("revoked")
    )


def can_subscribe(push, task, sub):
    """Check before verification and again under BEGIN IMMEDIATE across sender frontends."""
    if not pairing_matches(push, task, sub):
        return False
    if setting(push.db, PAIR).get("target") == sub:
        return True  # Preserve an explicitly selected binding and its renewals.
    return (
        push.db.execute(
            "SELECT 1 FROM subscriptions WHERE principal='chatgpt' AND task_id=? "
            "AND target IN ('probe:'||id,'kira:'||id) AND id<>? AND state='active' AND expires>?",
            (task, sub, time.time()),
        ).fetchone()
        is None
    )


def revoke(db, sub):
    pair = setting(db, PAIR)
    if pair.get("target") == sub:
        save(db, PAIR, {**pair, "revoked": True})


def permitted_probe(push, sub, delivery):
    pair = setting(push.db, PAIR)
    return (
        pair.get("source") == identity(push.source_db, system())
        and sub["principal"] == "chatgpt"
        and sub["target"] == ("kira:" if pair.get("wake_capable") else "probe:") + sub["id"]
        and pair.get("target") == sub["id"]
        and pair.get("id") == sub["task_id"]
        and not pair.get("revoked")
        and pair.get("event") == delivery["event_id"]
        and delivery["attempts"] == 0
    )


def probe(db, pair, target):
    code = f"{secrets.randbelow(100_000_000):08d}"
    event = "evt_" + secrets.token_hex(32)
    token = secrets.token_urlsafe(32)
    wake_capable = bool(
        db.execute(
            "SELECT 1 FROM subscriptions WHERE id=? AND target='kira:'||id", (target,)
        ).fetchone()
    )
    origin = secrets.token_hex(32) if wake_capable else None
    payload = {
        "eventId": event,
        "name": WAKE if wake_capable else PROBE,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "cursor": None,
        "data": {
            "task_id": pair["id"],
            "subscription_id": target,
            "receipt_token": token,
            **({"kira_origin": origin} if origin else {}),
            "code": code,
            "message": f"KiraBridge · Empfangsprobe / Receipt test · {code}",
        },
    }
    db.execute(
        "INSERT INTO deliveries(event_id,subscription_id,notice_id,body,receipt_hash,state,next_at)"
        " VALUES(?,?,?,?,?,'pending',?)",
        (
            event,
            target,
            pair["id"],
            json.dumps(payload),
            hashlib.sha256(token.encode()).hexdigest(),
            time.time(),
        ),
    )
    save(
        db,
        PAIR,
        {
            **pair,
            "wake_capable": wake_capable,
            **({"origin_hash": hashlib.sha256(origin.encode()).hexdigest()} if origin else {}),
            "target": target,
            "event": event,
            "consented_at": time.time(),
        },
    )


def snapshot(db, host, online, *, team_read=True):
    pair = setting(db, PAIR)
    task, target = pair.get("id", ""), pair.get("target", "")
    result = {"platform": host, "pairing_id": task, "target": target, "targets": []}
    pulse = setting(db, PULSE)
    result["wake_available"] = online and team_read and pulse.get("wake_available", True)
    if not online:
        return dict(result, state="offline", reason="sender_pulse_missing")
    if not task:
        return dict(result, state="idle")
    rows = db.execute(
        "SELECT id,state,expires,target FROM subscriptions WHERE principal='chatgpt' AND task_id=? "
        "AND target IN ('probe:'||id,'kira:'||id) AND verified>0 ORDER BY id",
        (task,),
    ).fetchall()
    now = time.time()
    active = {
        r["id"]: "wake" if r["target"].startswith("kira:") else "probe"
        for r in rows
        if r["state"] == "active" and r["expires"] > now
    }
    if not target:
        return dict(result, state="pairing", targets=list(active), target_kinds=active)
    if pair.get("revoked") or not any(r["id"] == target and r["state"] == "active" for r in rows):
        return dict(result, state="revoked")
    if target not in active:
        return dict(result, state="expired")
    wake = active[target] == "wake"
    if wake != bool(pair.get("wake_capable")) or (wake and not pair.get("origin_hash")):
        return dict(result, state="failed", reason="target_mismatch")
    if wake and list(active.values()).count("wake") > 1:
        return dict(result, state="failed", reason="ambiguous_target")
    row = db.execute(
        "SELECT state,assistant_receipt FROM deliveries WHERE event_id=? AND subscription_id=? "
        "AND notice_id=?",
        (pair["event"], target, task),
    ).fetchone()
    if not row or row["state"] not in ("pending", "sending", "webhook_accepted"):
        state = "failed"
    elif row["state"] != "webhook_accepted":
        state = "pending"
    elif not row["assistant_receipt"]:
        state = "awaiting_receipt"
    elif not pair.get("confirmed_at"):
        state = "awaiting_code"
    elif wake and not result["wake_available"]:
        result["reason"] = "wake_unavailable"
        state = "offline"
    elif pulse.get("reconnecting"):
        result["reason"] = "callback_revalidation_pending"
        state = "offline"
    else:
        state = "connected" if wake else "probe_confirmed"
    return dict(result, state=state, wake_capable=wake)


def change(db, status, data):
    action = data.get("action")
    if action == "connect" and status["state"] == "idle":
        save(
            db,
            PAIR,
            {"id": "pair_" + secrets.token_hex(16), "source": setting(db, PULSE)["source"]},
        )
        return
    task, target = status["pairing_id"], data.get("target")
    if not task or task != data.get("pairing_id"):
        raise BridgeError("stale_pairing", "Kopplung nicht aktuell")
    pair = setting(db, PAIR)
    if action == "disconnect":
        db.execute(
            "UPDATE deliveries SET state='paused' WHERE event_id=? AND state='pending'",
            (pair.get("event"),),
        )
        db.execute(
            "UPDATE subscriptions SET state='stopped' WHERE principal='chatgpt' "
            "AND task_id=? AND target IN ('probe:'||id,'kira:'||id)",
            (task,),
        )
        db.execute("DELETE FROM settings WHERE key=?", (PAIR,))
        return
    if (
        action == "probe"
        and status["state"] == "pairing"
        and target in status["targets"]
        and (status["target_kinds"][target] == "probe" or status["wake_available"])
        and data.get("consent") is True
    ):
        probe(db, pair, target)
        return
    if action == "confirm" and status["state"] == "awaiting_code" and target == status["target"]:
        code = data.get("code")
        row = db.execute(
            "SELECT body FROM deliveries WHERE event_id=?", (pair["event"],)
        ).fetchone()
        if (
            isinstance(code, str)
            and re.fullmatch("[0-9]{8}", code)
            and hmac.compare_digest(code, json.loads(row[0])["data"]["code"])
        ):
            save(db, PAIR, {**pair, "confirmed_at": time.time()})
            return
        raise BridgeError("invalid_code", "Prüfcode ungültig")
    raise BridgeError("invalid_pairing", "Ziel, Zustimmung oder Empfang nicht bestätigt")


def private_journal_path():
    root = Path(os.environ.get("KIRABRIDGE_CHAT_EVENTS_STATE", ""))
    if not root.is_absolute():
        return None
    path = root / "events.sqlite3"
    if path.resolve(strict=True) != path or not path.is_file():
        return None
    for item in (root, path):
        info = item.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            return None
    return path


def control(config, data=None):
    """Only attach to an explicitly configured, existing private sender database."""
    host = system()
    if host == "unsupported":
        return {"platform": host, "state": "unsupported"}
    unavailable = {"platform": host, "state": "unavailable"}
    principal = config.principals.get("chatgpt")
    if not principal or "task.read" not in principal.capabilities:
        return unavailable
    try:
        path = private_journal_path()
        if path is None:
            return unavailable
        mode = "rw" if data is not None else "ro"
        with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if data is not None else "BEGIN")
            pulse = setting(db, PULSE)
            if pulse.get("source") != identity(config.state_path / "bridge.sqlite3", host):
                return unavailable
            if setting(db, PAIR).get("source", pulse["source"]) != pulse["source"]:
                return unavailable
            online = 0 <= time.time() - pulse["at"] < 20
            status = snapshot(db, host, online, team_read="team.read" in principal.capabilities)
            if data is not None:
                change(db, status, data)
                status = snapshot(db, host, online, team_read="team.read" in principal.capabilities)
                db.commit()
            return status
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        return unavailable
