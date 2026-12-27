"""An opt-in private MarketRadar handoff. No new marketplace acquisition or public endpoint."""

import asyncio
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import stat
import time
from pathlib import Path

MAX_REQUEST_BYTES = 262_144
MAX_RESPONSE_BYTES = 524_288
TIMEOUT = 4
CARD = "angebote.suchen"
PATH = "/bridge/v1/offers"
HEX_KEY = re.compile(r"[0-9a-f]{64}\Z")


def _private_file(path: Path, limit: int) -> bytes:
    if not hasattr(os, "getuid") or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("Private bridge requires an owner-checked Unix file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > limit
        ):
            raise ValueError("Not an owner-only regular file")
        raw = os.read(fd, limit + 1)
        if len(raw) > limit:
            raise ValueError("Private bridge file too large")
        return raw
    finally:
        os.close(fd)


def configuration(home: Path, principal: str | None):
    """Only the verified KiraBridge principal named by a local owner may use the channel."""
    if not principal:
        return None, "not_authorized"
    path = home / "marketradar.json"
    try:
        config = json.loads(_private_file(path, 4096))
    except FileNotFoundError:
        return None, "not_configured"
    except (OSError, ValueError, UnicodeError):
        return None, "config_invalid"
    if isinstance(config, dict) and config.get("enabled") is False:
        return None, "disabled"
    if (
        not isinstance(config, dict)
        or set(config) != {"enabled", "principal", "port"}
        or config["enabled"] is not True
        or not isinstance(config["principal"], str)
        or type(config["port"]) is not int
        or not 1 <= config["port"] <= 65535
    ):
        return None, "config_invalid"
    if config["principal"] != principal:
        return None, "not_authorized"
    try:
        token = _private_file(home / "marketradar.token", 128).decode("ascii").strip()
        if not HEX_KEY.fullmatch(token):
            raise ValueError("Invalid token")
    except (OSError, ValueError, UnicodeError):
        return None, "config_invalid"
    return (config["port"], bytes.fromhex(token)), None


def _payload(answer):
    """Send only the already-read public LapStore offer projection, never saved-search mail."""
    if answer.get("ok") is not True or answer.get("karte") != CARD:
        return None
    sources = answer.get("quellen")
    offers = answer.get("angebote")
    if not isinstance(sources, list) or not isinstance(offers, list):
        return None
    matching = [s for s in sources if isinstance(s, dict) and s.get("quelle") == "LapStore"]
    if len(matching) != 1 or matching[0].get("stand") != "gelesen":
        return None
    fields = (
        "quelle",
        "nummer",
        "titel",
        "link",
        "preis_eur",
        "versand_eur",
        "gesamt_eur",
        "zustand",
        "maengel",
        "offen",
        "lieferbar",
    )
    rows = []
    for offer in offers:
        if not isinstance(offer, dict) or offer.get("quelle") != "LapStore":
            continue
        row = {k: offer[k] for k in fields if k in offer}
        # Never pass arbitrary extra fields from a future, private card.
        seller = offer.get("verkaeufer")
        if isinstance(seller, dict) and isinstance(seller.get("garantie"), str):
            row["verkaeufer"] = {"garantie": seller["garantie"]}
        export = offer.get("marktradar")
        if isinstance(export, dict) and isinstance(export.get("zeile"), dict):
            raw = export["zeile"]
            if "proof" in raw or "same_item" in raw:
                rows.append(row)
                continue
            keys = (
                "source",
                "listing",
                "url",
                "title",
                "price",
                "shipping",
                "fees",
                "currency",
                "country",
                "status",
                "seller",
                "seen",
                "grade",
                "defect",
            )
            clean = {k: raw[k] for k in keys if k in raw}
            specs = raw.get("specs")
            if isinstance(specs, dict):
                clean["specs"] = {
                    k: specs[k] for k in ("category", "model", "variant") if k in specs
                }
            row["marktradar"] = {"zeile": clean}
            if isinstance(export.get("fehlt"), list):
                row["marktradar"]["fehlt"] = export["fehlt"]
        rows.append(row)
    if not rows or len(rows) > 100:
        return None
    return {
        "angebote": rows,
        "anzahl": len(rows),
        "quellen": [{"quelle": "LapStore", "stand": "gelesen"}],
        "vollstaendig": False,
    }


def _sign(key, prefix, nonce, body, stamp=None):
    material = prefix + b"\n" + nonce.encode("ascii") + b"\n"
    if stamp is not None:
        material += stamp.encode("ascii") + b"\n"
    return hmac.new(key, material + body, hashlib.sha256).hexdigest()


def _exchange(connection, payload):
    port, key = connection
    try:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError):
        return {"state": "not_sent", "reason": "invalid_offer_projection"}
    if not 0 < len(body) <= MAX_REQUEST_BYTES:
        return {"state": "not_sent", "reason": "response_too_large"}
    nonce, stamp = secrets.token_hex(16), str(int(time.time()))
    signature = _sign(key, b"marketradar-request-v1", nonce, body, stamp)
    # Construct the host ourselves: no redirect, proxy, DNS, or arbitrary URL.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
    try:
        conn.request(
            "POST",
            PATH,
            body=body,
            headers={
                "Content-Type": "application/json",
                "X-MarketRadar-Nonce": nonce,
                "X-MarketRadar-Time": stamp,
                "X-MarketRadar-Signature": signature,
                "Connection": "close",
            },
        )
        response = conn.getresponse()
        data = response.read(MAX_RESPONSE_BYTES + 1)
        expected = _sign(key, b"marketradar-response-v1", nonce, data)
        returned = response.getheader("X-MarketRadar-Signature", "")
        if (
            len(data) > MAX_RESPONSE_BYTES
            or not HEX_KEY.fullmatch(returned)
            or not hmac.compare_digest(expected, returned)
        ):
            return {"state": "unconfirmed", "reason": "invalid_service_receipt"}
        if response.status != 200:
            return {"state": "rejected", "reason": "service_refused"}
        result = json.loads(data)
        if (
            not isinstance(result, dict)
            or result.get("format") != "marketradar/bridge-offers/1"
            or result.get("state") not in ("imported", "no_importable_rows")
            or result.get("complete") is not False
            or result.get("requirements_verified") is not False
            or type(result.get("count")) is not int
            or not isinstance(result.get("accepted"), list)
            or not isinstance(result.get("skipped"), list)
            or not 0 <= result["count"] <= len(result["accepted"]) <= payload["anzahl"]
        ):
            return {"state": "unconfirmed", "reason": "invalid_service_receipt"}
        return result
    except (OSError, ValueError, http.client.HTTPException):
        # The request might already have committed. Never retry by guessing.
        return {"state": "unconfirmed", "reason": "service_unreachable"}
    finally:
        conn.close()


async def complete(answer, connection):
    payload = _payload(answer)
    if not payload:
        return {"state": "not_sent", "reason": "no_authorized_structured_offers"}
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_exchange, connection, payload), TIMEOUT + 1
        )
    except TimeoutError:
        return {"state": "unconfirmed", "reason": "service_timeout"}
