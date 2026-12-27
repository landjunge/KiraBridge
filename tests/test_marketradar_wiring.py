"""Private, explicitly configured MarketRadar routing (no external marketplace requests)."""

import asyncio
import json
import os
from pathlib import Path

import pytest

from kirabridge.browser import marketradar, service


def configure(home: Path, principal="chatgpt"):
    (home / "marketradar.json").write_text(
        json.dumps({"enabled": True, "principal": principal, "port": 48329}), encoding="utf-8"
    )
    (home / "marketradar.token").write_text("ab" * 32, encoding="ascii")
    for path in (home / "marketradar.json", home / "marketradar.token"):
        path.chmod(0o600)


def offer_result():
    return {
        "ok": True,
        "karte": "angebote.suchen",
        "vollstaendig": False,
        "angebote": [
            {
                "quelle": "LapStore",
                "nummer": "42",
                "titel": "iPhone SE",
                "link": "https://www.lapstore.de/a/42",
                "preis_eur": 80,
                "versand_eur": 4.9,
                "gesamt_eur": 84.9,
                "zustand": "Gut",
                "maengel": [],
                "offen": ["Kamera"],
                "lieferbar": True,
                "verkaeufer": {"garantie": "12 Monate", "not_private": "must-not-send"},
                "marktradar": {
                    "zeile": {
                        "source": "lapstore",
                        "listing": "42",
                        "status": "offer",
                        "specs": {
                            "category": "smartphone",
                            "model": "iPhone SE",
                            "variant": "64 GB",
                        },
                    }
                },
            },
            {"quelle": "Kleinanzeigen", "private_mail": "must-not-send"},
        ],
        "quellen": [
            {"quelle": "LapStore", "stand": "gelesen"},
            {"quelle": "Kleinanzeigen", "stand": "nur gespeicherte Suchaufträge"},
        ],
        "gesucht": "must-not-send",
    }


@pytest.mark.skipif(os.name != "posix", reason="owner-only Unix private bridge")
def test_owner_only_config_and_principal(tmp_path):
    assert marketradar.configuration(tmp_path, "chatgpt")[1] == "not_configured"
    configure(tmp_path)
    assert marketradar.configuration(tmp_path, "other")[1] == "not_authorized"
    assert marketradar.configuration(tmp_path, "chatgpt") == (
        (48329, bytes.fromhex("ab" * 32)),
        None,
    )
    (tmp_path / "marketradar.token").chmod(0o644)
    assert marketradar.configuration(tmp_path, "chatgpt")[1] == "config_invalid"


def test_public_projection_only():
    data = marketradar._payload(offer_result())
    assert data["anzahl"] == 1
    assert data["vollstaendig"] is False
    assert "must-not-send" not in json.dumps(data)
    assert data["angebote"][0]["marktradar"]["zeile"]["status"] == "offer"
    answer = offer_result()
    answer["quellen"][0]["stand"] = "nicht erreichbar"
    assert marketradar._payload(answer) is None


@pytest.mark.skipif(os.name != "posix", reason="owner-only Unix private bridge")
def test_real_service_route_only_for_the_configured_principal(tmp_path, monkeypatch):
    configure(tmp_path)
    seen = []
    calls = []

    async def alone(card, params, home, seconds):
        seen.append((card, params))
        return offer_result()

    async def complete(answer, connection):
        calls.append(connection)
        return {"state": "imported", "count": 1}

    monkeypatch.setattr(service, "alone", alone)
    monkeypatch.setattr(marketradar, "complete", complete)
    result = asyncio.run(
        service.call("angebote.suchen", {"suche": "iPhone"}, home=tmp_path, principal="chatgpt")
    )
    assert seen[-1][1]["marktradar"] == "ja"
    assert result["market_radar"]["state"] == "imported"
    assert result["vollstaendig"] is False
    assert len(calls) == 1
    result = asyncio.run(
        service.call("angebote.suchen", {"suche": "iPhone"}, home=tmp_path, principal="not-chatgpt")
    )
    assert result["market_radar"]["state"] == "not_authorized"
    assert len(calls) == 1
    asyncio.run(
        service.call(
            "angebote.suchen",
            {"suche": "iPhone", "marktradar": "nein"},
            home=tmp_path,
            principal="chatgpt",
        )
    )
    assert len(calls) == 1
    asyncio.run(service.call("angebote.suchen", {"suche": "iPhone"}, home=tmp_path))
    assert len(calls) == 1


@pytest.mark.skipif(os.name != "posix", reason="owner-only Unix private bridge")
def test_failed_handoff_keeps_search_result(tmp_path, monkeypatch):
    configure(tmp_path)

    async def alone(*args):
        return offer_result()

    async def complete(*args):
        return {"state": "unconfirmed", "reason": "service_timeout"}

    monkeypatch.setattr(service, "alone", alone)
    monkeypatch.setattr(marketradar, "complete", complete)
    result = asyncio.run(
        service.call("angebote.suchen", {"suche": "iPhone"}, home=tmp_path, principal="chatgpt")
    )
    assert result["ok"] and len(result["angebote"]) == 2
    assert result["market_radar"]["state"] == "unconfirmed"
    assert "nicht bestätigt" in result["bewertung"]
    assert result["vollstaendig"] is False
