"""Version-bound evidence for the console and an explicit, read-only CLI probe."""

import json
import plistlib
from collections import Counter
from pathlib import Path
from xml.parsers.expat import ExpatError

from .apple_menus import MENUS, read_menus
from .apple_targets import PROJECTS, TARGETS, project_probe, resource_probe
from .deep import DEEP, probe
from .documents import DOCUMENTS, probe_documents
from .inventory import inventory
from .profiles import CATALOG
from .resolver import Unresolved, one

# The six existing controls retain their original CLI and evidence. The inventory
# never starts a workflow, opens a document or connects to an agent.
PRIOR = {profiles[0].bundle: profiles[0] for profiles in CATALOG.values()}
LIMITS = {
    "DiagnosticsModeAssistant": "Diagnosemodus würde den Gerätezustand verändern.",
    "Batteries": "Keine isolierte synthetische Batteriequelle verfügbar.",
    "screenshot.launcher": "Bildschirmaufnahme könnte private Fenster einbeziehen.",
    "ScreenTimeWidgetApplication": "Bildschirmzeit erfordert private Nutzungsdaten.",
    "BluetoothSetupAssistant": "Keine isolierte Gegenstelle für das Koppeln.",
    "ExpansionSlotUtility": "Keine Testhardware für die Steckplatzbelegung.",
    "EnhancedLogging": "Diagnoseprotokolle würden Systemdaten erfassen.",
    "PeopleMessageService": "Familienanfragen erfordern persönliche Konten.",
    "PairedDevices": "Die Geräteliste würde private Kopplungen zeigen.",
    "installer": "Kein Paketlauf oder Eingriff in die Installation freigegeben.",
    "IPAInstaller": "Kein isoliertes Testgerät für eine App-Installation.",
    "ScreenContinuity": "Keine getrennte Testumgebung für die iPhone-Spiegelung.",
    "launchpad.launcher": "Starter ohne isolierten Katalog. Private Anordnung ausgeklammert.",
    "EraseAssistant": "Löschassistent ohne sicheren Testmodus.",
    "MediaMLPluginApp": "Kein eigenständiges, überprüfbares Bedienziel im Plug-in.",
    "MigrateAssistant": "Keine isolierten Testkonten für eine Migration.",
    "musicrecognition.mac": "Erkennung würde Audiozugriff oder einen Onlinedienst benötigen.",
    "rcd": "Mediensteuerung kann fremde Wiedergabesitzungen beeinflussen.",
    "OAHSoftwareUpdateApp": "Rosetta-Aktualisierung würde Software installieren.",
    "ShortcutsActions": "Hintergrunddienst ohne eigenes Bedienfenster.",
    "siri.launcher": "Kein isolierter Sprach- und Kontokontext.",
    "Language-Chooser": "Sprachwechsel würde die reale Umgebung verändern.",
    "SetupAssistant": "Keine isolierte Erstkonfiguration.",
    "UserNotificationCenter": "Keine Trennung von privaten Benachrichtigungen.",
    "AboutThisMacLauncher": "Starter öffnet reale Gerätedaten. Info-Feld separat geprüft.",
}


def version(app):
    return f"{app.version or '–'} ({app.build or '–'})"


def describe(app):
    bundle = app.bundle
    if bundle in DEEP:
        return DEEP[bundle]
    if bundle in DOCUMENTS:
        return DOCUMENTS[bundle]
    if bundle in TARGETS:
        table, _, label = TARGETS[bundle]
        return ("label." + table, "Bedienziel finden · " + label)
    if bundle in PROJECTS:
        return ("type." + PROJECTS[bundle][1], "Dateityp zuordnen · ." + PROJECTS[bundle][1])
    return None


def blocked(app, reason):
    return dict(status="blocked", evidence="", language="", limit=reason, version=version(app))


def single_probe(app):
    bundle = app.bundle
    if bundle in DEEP:
        return probe(bundle, app.path)
    if bundle in PROJECTS:
        return project_probe(bundle, app.path)
    return resource_probe(bundle, app.path)


def measure(apps):
    """Continue past failed profiles. Only explicitly selected bundles enter the batch."""
    counts = Counter(a.bundle for a in apps)
    targets = {a.bundle: a for a in apps if describe(a) and counts[a.bundle] == 1}
    docs = {b: a.path for b, a in targets.items() if b in DOCUMENTS}
    try:
        document_results = probe_documents(docs) if docs else {}
    except (OSError, ValueError):
        document_results = {}
    menu_results = read_menus(targets)
    results = {}
    for b, a in targets.items():
        try:
            observation = document_results[b] if b in DOCUMENTS else single_probe(a)
        except (
            Unresolved,
            KeyError,
            OSError,
            TypeError,
            ValueError,
            AttributeError,
            ExpatError,
            plistlib.InvalidFileException,
        ):
            observation = blocked(a, "Paketinhalt nicht eindeutig zugeordnet.")
        results[b] = actions(a, observation, menu_results.get(b))
    return results


def actions(app, observation, menu=None):
    action_id, title = describe(app)
    entries = [dict(observation, id=action_id, title=title, version=version(app))]
    if menu:
        path = " → ".join(MENUS[app.bundle]["de"])
        entries.append(dict(menu, id="menu.inspect", title=path, version=version(app)))
    return entries


def load_evidence():
    return json.loads(Path(__file__).with_name("apple_checks.json").read_text(encoding="utf-8"))


def overview(installed=None, evidence=None):
    apps = inventory() if installed is None else installed
    proof = load_evidence() if evidence is None else evidence
    counts = Counter(a.bundle for a in apps)
    rows = []
    for app in apps:
        data = proof["profiles"].get(app.bundle)
        entries = []
        blocker = ""
        if counts[app.bundle] != 1:
            blocker = "Mehrere Installationen mit gleicher Bundle-ID."
        elif data:
            entries = [
                dict(item, version=f"{item['version']} · Belegstand {proof['date']}")
                for item in data["actions"]
            ]
            if (
                (not app.build or not app.version)
                and any(e["status"] != "blocked" for e in entries)
                or data["version"] != app.version
                or data["build"] != app.build
            ):
                blocker = "Build nicht bestätigt. Angaben betreffen den früheren Stand."
                entries = [dict(entry, status="blocked") for entry in entries]
        else:
            blocker = LIMITS.get(
                app.bundle.removeprefix("com.apple."),
                "Kein bestätigtes Profil für diese Installation.",
            )
        rows.append(
            dict(
                bundle=app.bundle,
                name=app.name,
                version=app.version,
                build=app.build,
                actions=entries,
                blocker=blocker,
            )
        )
    return {"apps": rows, "evidence_date": proof["date"]}


def inspect_one(bundle):
    app = one(a for a in inventory() if a.bundle == bundle)
    if bundle in PRIOR:
        raise Unresolved("use_existing_profile")
    if not describe(app):
        raise Unresolved("blocked")
    return {"bundle": bundle, "actions": measure([app])[bundle]}
