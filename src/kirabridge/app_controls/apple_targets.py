"""Resolve specific localized control resources without reading a window or invoking a command."""

import plistlib

from .inventory import read_plist
from .resolver import Unresolved, normalize, one

# Exact semantic anchors, independent of Interface Builder object numbering.
TARGETS = {
    "com.apple.AppStore": ("Localizable", "de", "Updates"),
    "com.apple.Chess": ("MainMenu", "de", "Spielprotokoll"),
    "com.apple.clock": ("Localizable", "de", "Digitale Stoppuhr anzeigen"),
    "com.apple.Dictionary": ("MainMenu", "de", "Ordner „Dictionaries“ öffnen"),
    "com.apple.FaceTime": ("Localizable", "de", "Ziffernblock"),
    "com.apple.findmy": ("Localizable", "de", "Meine Geräte"),
    "com.apple.FontBook": ("MainMenu", "de", "Als Probe anzeigen"),
    "com.apple.freeform": ("CRLMacMainMenu", "de", "Auf Auswahl zoomen"),
    "com.apple.Home": ("HOLocalizable", "de", "Kameras"),
    "com.apple.Image_Capture": ("Localizable", "de", "Größe"),
    "com.apple.Maps": ("Localizable", "de", "Satellit"),
    "com.apple.exposelauncher": ("Menu", "de", "Programmfenster einblenden"),
    "com.apple.news": ("Localizable", "en", "Search"),
    "com.apple.Passwords": ("Localizable", "de", "Automatisch ausfüllen & Passwörter"),
    "com.apple.PhotoBooth": ("MainMenu", "de", "Nächste Seite mit Effekten"),
    "com.apple.podcasts": ("Localizable", "de", "Transkriptmenü einblenden"),
    "com.apple.reminders": ("MainMenu", "de", "Alle Unteraufgaben ausblenden"),
    "com.apple.Stickies": ("MainMenu", "de", "Dokument jetzt prüfen"),
    "com.apple.stocks": ("Localizable", "de", "Datenschutz"),
    "com.apple.backup.launcher": ("Menu", "de", "Time Machine öffnen"),
    "com.apple.helpviewer": ("MainMenu", "de", "Suchen"),
    "com.apple.VoiceMemos": ("Localizable", "de", "Wiedergabetempo"),
    "com.apple.weather": ("Localizable", "de", "Details zur Luftqualität öffnen"),
    "com.apple.ActivityMonitor": ("SMCPUHistoryPanel", "de", "CPU-Verlauf"),
    "com.apple.airport.airportutility": ("MainMenu", "de", "AirPort-Analyse"),
    "com.apple.audio.AudioMIDISetup": ("MainMenu", "de", "MIDI-Studio einblenden"),
    "com.apple.BluetoothFileExchange": ("Localizable", "de", "Aktuelle Liste neu laden"),
    "com.apple.bootcampassistant": ("Localizable", "de", "Windows-Supportsoftware"),
    "com.apple.DigitalColorMeter": ("MainMenu", "de", "In Adobe RGB anzeigen"),
    "com.apple.DiskUtility": ("MainMenu", "de", "Alle Geräte einblenden"),
    "com.apple.grapher": ("MainMenu", "de", "Gleichungspalette einblenden"),
    "com.apple.printcenter": ("Localizable", "de", "Drucker-Pools"),
    "com.apple.ScreenSharing": ("MainMenu", "de", "Dateiübertragungen"),
    "com.apple.Terminal": ("TTWindow", "de", "Tab-Informationen"),
    "com.apple.VoiceOverUtility": ("Braille-LayoutTab", "de", "Mehrere Objekte anzeigen"),
    "com.apple.RemoteDesktop": ("Localizable", "English", "Show Detailed Progress"),
    "com.apple.TestFlight": ("OALocalizable", "de", "App-Details"),
    "com.apple.iMovieApp": ("PELocalizable", "de", "Zu Informationen wechseln"),
    "com.apple.iPhoto": ("Localizable", "English", "Show Info"),
    "com.apple.appleseed.FeedbackAssistant": ("MainMenu", "de", "Seed-Programm: F&A"),
    "com.apple.DVDPlayer": ("MainMenu", "de", "Nächstes Kapitel"),
    "com.apple.DeskCam": ("DCAStringsForBuiltInUltraWide", "de", "Anzeigebereich auswählen"),
    "com.apple.DirectoryUtility": ("MainMenu", "de", "Verzeichnisdienste-Hilfe"),
    "com.apple.FolderActionsSetup": ("MainMenu", "de", "Ersetzungen einblenden"),
    "com.apple.keychainaccess": ("MainMenu", "de", "Über „Schlüsselbundverwaltung“"),
    "com.apple.Ticket-Viewer": ("TicketViewer", "de", "Diagnose-Informationen"),
    "com.apple.wifi.diagnostics": ("Localizable", "de", "Aktuelle WLAN-Kanäle"),
    "com.apple.AccessibilityInspector": ("Localizable", "en", "Notifications"),
    "com.apple.FileMerge": ("Localizable", "en", "differences"),
    "com.apple.AVB-Audio-Configuration": ("Localizable", "de", "Herstellername"),
    "com.apple.CertificateAssistant": ("Localizable", "de", "Informationen zum Schlüsselpaar"),
    "com.apple.displaycalibrator": ("MainMenu", "de", "Transformationen"),
}


def translations(resources, table, source):
    packed = resources / (table + ".loctable")
    if packed.is_file():
        return read_plist(packed)
    result = {}
    for language in dict.fromkeys((source, "fr", "es", "en", "German", "de", "English")):
        file = resources / (language + ".lproj") / (table + ".strings")
        if file.is_file():
            result[language] = read_plist(file)
    return result


# When titles repeat, use the semantic key for this specific UI context.
# Never use opaque generated object IDs to disambiguate controls.
CONTEXT = {
    "com.apple.Maps": "[Menu] Satellite",
    "com.apple.FaceTime": "Keypad",
    "com.apple.TestFlight": "BUILD_DETAILS_TITLE",
}


def lookup(tables, source, label, context=None):
    if context:
        tables = {
            lang: {context: items[context]}
            for lang, items in tables.items()
            if isinstance(items, dict) and context in items
        }

    def resolve(table, title):
        return one(
            key
            for key, value in table.items()
            if isinstance(value, str) and normalize(value) == normalize(title)
        )

    key = resolve(tables[source], label)
    # A translated label must lead back to the exact same unique control.
    for lang in ("fr", "es", "en", "de", "German", "English", "fr_CA", "en_GB"):
        other = tables.get(lang, {})
        if lang == source or not isinstance(other.get(key), str) or not normalize(other[key]):
            continue
        try:
            if resolve(other, other[key]) == key:
                return key, lang, other[key]
        except Unresolved:
            continue
    raise Unresolved("translation")


def resource_probe(bundle, app):
    table, source, label = TARGETS[bundle]
    contents = app / "Contents"
    try:
        if read_plist(contents / "Info.plist")["CFBundleIdentifier"] != bundle:
            raise Unresolved("identity")
        tables = translations(contents / "Resources", table, source)
        key, lang, text = lookup(tables, source, label, CONTEXT.get(bundle))
        return dict(
            status="resources",
            language=f"{source}, {lang}",
            evidence=f"{table} · {key} · „{label}“ ↔ „{text}“",
            limit="Nur lokalisierte Ressource. Sichtbarkeit und Bedienung in der App offen.",
        )
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        plistlib.InvalidFileException,
        Unresolved,
    ) as exc:
        reason = {
            "ambiguous": "Mehrere Ressourcen passen zur Beschriftung.",
            "not_found": "Die erwartete Beschriftung fehlt.",
            "translation": "Kein eindeutiger Rückvergleich in einer zweiten Sprache.",
        }
        return dict(
            status="blocked",
            language=source,
            evidence="",
            limit=reason.get(str(exc), "Paket oder Sprachressource nicht eindeutig lesbar."),
        )


# Separate non-localized technical profiles for developer tools.
PROJECTS = {
    "com.apple.CreateML": ("com.apple.createml.project", "mlproj"),
    "com.apple.dt.Instruments": ("com.apple.instruments.trace", "trace"),
    "com.apple.RealityComposerPro": ("com.apple.realitycomposerpro", "realitycomposerpro"),
    "com.apple.widgetkit.simulator": ("com.apple.widgetkit.simulator.timeline", "chrono-timeline"),
    "com.apple.iphonesimulator": ("com.apple.CoreSimulator.SimRuntime", "simruntime"),
}


def project_probe(bundle, app):
    uti, suffix = PROJECTS[bundle]
    info = read_plist(app / "Contents/Info.plist")
    if info["CFBundleIdentifier"] != bundle:
        raise Unresolved("identity")
    exports = info["UTExportedTypeDeclarations"]
    record = one(r for r in exports if r["UTTypeIdentifier"] == uti)
    reverse = one(
        r
        for r in exports
        if suffix in r.get("UTTypeTagSpecification", {}).get("public.filename-extension", [])
    )
    if reverse != record:
        raise Unresolved("type_mismatch")
    evidence = f"Exportierter Typ {uti} ↔ .{suffix} eindeutig."
    if bundle != "com.apple.iphonesimulator":
        row = one(
            r for r in info["CFBundleDocumentTypes"] if uti in r.get("LSItemContentTypes", [])
        )
        role = row["CFBundleTypeRole"]
        if role not in ("Viewer", "Editor"):
            raise Unresolved("unknown_role")
        evidence += f" Deklarierte Rolle: {role}."
    return dict(
        status="resources",
        language="sprachneutral",
        evidence=evidence,
        limit="Nur Typdeklaration. Keine Datei geöffnet oder Laufzeit gestartet.",
    )
