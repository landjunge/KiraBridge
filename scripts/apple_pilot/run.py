"""Read-only discovery and fixed synthetic checks. JSON to stdout, no live mode."""

import hashlib
import json
import plistlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

import checks

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
REFERENCE = "735825b7e8027c03b23717196c7a042fd7a5cc50"
CATALOG = REPO / "src/kirabridge/app_controls/apple_checks.json"
SDK = Path("/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk/System/Library/Frameworks")
ROUTES = {
    "finder.select_one": (
        "com.apple.finder",
        "/System/Library/CoreServices/Finder.app",
        checks.finder,
        "NSWorkspace.activateFileViewerSelecting · KirOSResultsView.showInFinder",
        "Dateizugriff, genehmigter Finder-Wechsel, Automation für Auswahlkontrolle",
        "Kein freigegebenes Testfenster oder sichtbarer Wechsel. Kein Finder-Aufruf.",
        "Finder.sdef",
        ("selection", "URL", "target", "reveal"),
    ),
    "notes.find": (
        "com.apple.Notes",
        "/System/Applications/Notes.app",
        checks.notes,
        "Notes.sdef · AppleScript, nur direkte Notizen im bestätigten Konto und Ordner",
        "Bestehende Automation für Notizen, isoliertes Testkonto und Ordner-ID",
        "Testkonto und Ordner nicht bestätigt. Kein Zugriff auf Notizen.",
        "Notes.sdef",
        (
            "note",
            "account",
            "folder",
            "shared",
            "password protected",
            "plaintext",
            "modification date",
        ),
    ),
    "calendar.next": (
        "com.apple.iCal",
        "/System/Applications/Calendar.app",
        checks.calendar,
        "EventKit · calendar(withIdentifier:), predicateForEvents und events(matching:)",
        "Bestehender EventKit-Vollzugriff und bestätigter Testkalender",
        "Kein isoliertes Profil mit bestätigter Kalender-ID. Keine EventKit-Abfrage.",
        "iCal.sdef",
        ("event", "summary", "start date", "end date"),
    ),
}
# Review boundary for v1. Changing a fixture requires explicit review of its data and oracle.
APPROVED = "5a247936e40d050bf378eb5328696510610d95fde89e48df12a69f7d03731363"


def cards(raw):
    if hashlib.sha256(raw).hexdigest() != APPROVED:
        raise ValueError("Ungeprüfte Kartendaten")
    doc = json.loads(raw)
    if doc["schema"] != "apple-pilot/1" or [c["action"] for c in doc["cards"]] != list(ROUTES):
        raise ValueError("Unbekannte Aktion")
    for c in doc["cards"]:
        if (
            set(c) != {"action", "bundle", "input", "expected"}
            or c["bundle"] != ROUTES[c["action"]][0]
        ):
            raise ValueError("Kartenzuordnung")
    return doc["cards"]


def metadata(route):
    bundle, path, _, _, _, _, sdef, terms = route
    contents = Path(path) / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    if info["CFBundleIdentifier"] != bundle:
        raise ValueError("App-ID")
    app = {"version": info["CFBundleShortVersionString"], "build": info["CFBundleVersion"]}
    evidence = {}
    names = {node.get("name") for node in ElementTree.parse(contents / "Resources" / sdef).iter()}
    evidence[sdef] = all(term in names for term in terms)
    if bundle == "com.apple.iCal":
        header = (SDK / "EventKit.framework/Headers/EKEventStore.h").read_text()
        evidence["EKEventStore.h"] = all(
            token in header
            for token in (
                "calendarWithIdentifier:",
                "predicateForEventsWithStartDate:",
                "eventsMatchingPredicate:",
            )
        )
    if bundle == "com.apple.finder":
        header = (SDK / "AppKit.framework/Headers/NSWorkspace.h").read_text()
        evidence["NSWorkspace.h"] = "activateFileViewerSelectingURLs:" in header
        view = (REPO / "integrations/desktop/KirOSResultsView.swift").read_text()
        evidence["KirOSResultsView.swift:230-237"] = (
            "KirOSWorkFolder.stillAvailable(selected, in: folder)" in view
            and "activateFileViewerSelecting([selected.url])" in view
        )
    return app, evidence


def evaluate(card, catalog):
    route = ROUTES[card["action"]]
    result = {
        **card,
        "interface": route[3],
        "adapter": "KirOSResultsView · Teilweg"
        if card["action"] == "finder.select_one"
        else "kein passender Leseadapter im Referenzstand gefunden",
        "requires": route[4],
        "mac": {
            "status": "blockiert",
            "reason": route[5],
            "observed": None,
            "attempts": 0,
            "permissions": "nicht abgefragt",
        },
    }
    try:
        version, evidence = metadata(route)
        result["app"] = version
        if card["action"] != "notes.find":
            result["sdk"] = SDK.parents[2].resolve().name
        historical = catalog["profiles"][card["bundle"]]
        result["prior"] = {
            "date": catalog["date"],
            "same_build": all(historical[k] == v for k, v in version.items()),
            "other_actions": [a["id"] for a in historical["actions"]],
        }
        result["discovery"] = {
            "status": "gefunden" if all(evidence.values()) else "blockiert",
            "sources": evidence,
        }
    except (OSError, ValueError, KeyError, ElementTree.ParseError, plistlib.InvalidFileException):
        result["discovery"] = {
            "status": "blockiert",
            "reason": "App-, Katalog- oder SDK-Beleg fehlt",
        }
    start = time.perf_counter_ns()
    try:
        observed, tests, details = route[2](card["input"])
        tests["exact_result"] = observed == card["expected"]
        result["synthetic"] = {
            "status": "synthetisch geprüft" if all(tests.values()) else "fehlgeschlagen",
            "observed": observed,
            "checks": tests,
        }
        result["synthetic"]["details"] = details
    except (TimeoutError, PermissionError, ConnectionError) as exc:
        reason = (
            "Zeitüberschreitung"
            if isinstance(exc, TimeoutError)
            else ("Zugriff verweigert" if isinstance(exc, PermissionError) else "offline")
        )
        result["synthetic"] = {"status": "blockiert", "reason": reason}
    except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
        result["synthetic"] = {"status": "fehlgeschlagen", "reason": type(exc).__name__}
    result["synthetic"]["duration_us"] = (time.perf_counter_ns() - start) // 1000
    return result


def main():
    if len(sys.argv) != 1:
        sys.exit("Nur festgelegte synthetische Karten. Keine Argumente oder Live-Optionen.")
    fixed = cards((HERE / "cards.json").read_bytes())
    catalog = json.loads(CATALOG.read_bytes())
    system = plistlib.loads(Path("/System/Library/CoreServices/SystemVersion.plist").read_bytes())
    os_version = system["ProductVersion"] + " (" + system["ProductBuildVersion"] + ")"
    results = [evaluate(card, catalog) for card in fixed]
    for item in results:
        item["macos"] = os_version
    doc = {
        "schema": "apple-pilot-result/1",
        "reference": REFERENCE,
        "cards_sha256": APPROVED,
        "utc": datetime.now(timezone.utc).isoformat(),
        "mode": "synthetic",
        "cards": results,
    }
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    return int(
        any(
            r["synthetic"]["status"] != "synthetisch geprüft"
            or r["discovery"]["status"] != "gefunden"
            for r in results
        )
    )


if __name__ == "__main__":
    sys.exit(main())
