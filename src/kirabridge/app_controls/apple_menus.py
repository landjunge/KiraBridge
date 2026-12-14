"""One-shot inspection of named menu paths in running Apple apps. No input."""

import json
import subprocess
from pathlib import Path

MENUS = {
    "com.apple.finder": {
        "de": ["Darstellung", "Darstellungsoptionen einblenden"],
        "en": ["View", "Show View Options"],
    },
    "com.apple.Preview": {"de": ["Gehe zu", "Gehe zu Seite"], "en": ["Go", "Go to Page"]},
    "com.apple.systempreferences": {"de": ["Darstellung", "Allgemein"], "en": ["View", "General"]},
    "com.apple.ActivityMonitor": {
        "de": ["Darstellung", "Meine Prozesse"],
        "en": ["View", "My Processes"],
    },
    "com.apple.AppStore": {"de": ["App Store", "Einstellungen"], "en": ["App Store", "Settings"]},
}


def read_menus(apps):
    requests = [
        dict(bundle=b, path=str(app.path.resolve()), labels=MENUS[b])
        for b, app in apps.items()
        if b in MENUS
    ]
    if not requests:
        return {}
    try:
        proc = subprocess.run(
            ["/usr/bin/swift", str(Path(__file__).with_name("AppleMenuRead.swift"))],
            input=json.dumps(requests).encode(),
            capture_output=True,
            timeout=32,
            check=True,
        )
        results = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        results = {}
    evidence = {}
    for query in requests:
        bundle = query["bundle"]
        observation = results.get(bundle, {})
        lang = observation.get("language")
        enabled = observation.get("enabled")
        if lang in MENUS[bundle] and enabled in ("true", "false"):
            state = "aktiviert" if enabled == "true" else "deaktiviert"
            evidence[bundle] = dict(
                status="live",
                language=lang,
                evidence=f"Menüelement zweimal über AX identifiziert. AXPress vorhanden, {state}.",
                limit="Nur gelesen. Menübefehl nicht ausgelöst.",
            )
        else:
            evidence[bundle] = dict(
                status="blocked",
                language="",
                evidence="",
                limit="Kein stabiler eindeutiger AX-Menüpfad in einer laufenden Instanz bestätigt.",
            )
    return evidence
