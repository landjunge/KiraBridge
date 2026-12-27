"""What an official status page of the usual kind (Statuspage) says about a service."""

import json
import urllib.request

from .store import Refused, now

WORDS = {
    "operational": "läuft",
    "degraded_performance": "langsam",
    "partial_outage": "teilweise gestört",
    "major_outage": "gestört",
    "under_maintenance": "Wartung",
}
OVERALL = {
    "none": "läuft",
    "minor": "kleine Störung",
    "major": "große Störung",
    "critical": "schwere Störung",
    "maintenance": "Wartung",
}


def fetch(address: str, most: int = 2_000_000):
    """Public JSON, without a key and without the person's sign-in."""
    request = urllib.request.Request(address, headers={"User-Agent": "KiraBridge"})
    with urllib.request.urlopen(request, timeout=8) as answer:
        return json.loads(answer.read(most))


def told(read, service: str, source: str) -> dict:
    """``read`` fetches the summary. A page that does not answer is no sign of a fault."""
    try:
        data = read()
        overall = data["status"]["indicator"]
        broken = [
            {"dienst": c["name"], "zustand": WORDS.get(c["status"], c["status"])}
            for c in data["components"]
            if c["status"] != "operational" and not c.get("group")
        ]
        trouble = [
            {"meldung": i["name"], "seit": i["created_at"], "stand": i["status"]}
            for i in data["incidents"]
        ]
        planned = [
            {"wartung": m["name"], "ab": m["scheduled_for"]} for m in data["scheduled_maintenances"]
        ]
        since = data["page"]["updated_at"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Refused(
            "status_unbekannt",
            f"Die Statusseite von {service} antwortet nicht. Ob {service} läuft, ist damit offen.",
        ) from exc
    return {
        "zustand": OVERALL.get(overall, overall),
        "gestoert": broken[:15],
        "stoerungen": trouble[:5],
        "wartungen": planned[:5],
        "statusseite_vom": since,
        "abgefragt": now(),
        "quelle": source,
    }
