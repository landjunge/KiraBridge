"""Noninteractive Apple targets. Never inspect a running process or open an app."""

import math
import plistlib
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path

from .resolver import Unresolved, normalize, one

DEEP = {
    "com.apple.Preview": ("pdf.page", "Gehe zu Seite → zweite PDF-Seite"),
    "com.apple.finder": ("file.size", "Informationen → Allgemein → Größe"),
    "com.apple.calculator": ("scientific.sqrt", "Wissenschaftlich → Quadratwurzel"),
    "com.apple.systempreferences": ("general.about.os", "Allgemein → Info → macOS"),
}
_ABOUT = Path("/System/Library/ExtensionKit/Extensions/AboutExtension.appex/Contents")

# Construct a document in RAM via Quartz. PDFKit must find two distinct pages
# and return the geometry of the selected second page, not merely a page count.
_PDF = """
import Foundation
import PDFKit
import CoreGraphics

let data = NSMutableData()
guard let sink = CGDataConsumer(data: data as CFMutableData),
      let ctx = CGContext(consumer: sink, mediaBox: nil, nil) else { exit(2) }
for width in [210, 347] {
    var rect = CGRect(x: 0, y: 0, width: width, height: 480)
    let bytes = Data(bytes: &rect, count: MemoryLayout<CGRect>.size)
    ctx.beginPDFPage([kCGPDFContextMediaBox as String: bytes] as CFDictionary)
    ctx.fill(CGRect(x: 10, y: 10, width: 15, height: 20))
    ctx.endPDFPage()
}
ctx.closePDF()
guard let doc = PDFDocument(data: data as Data), let page = doc.page(at: 1) else { exit(3) }
let box = page.bounds(for: .mediaBox)
print(doc.pageCount, doc.index(for: page), Int(box.width), Int(box.height))
"""


def _plist(path):
    if path.stat().st_size > 8 * 1024 * 1024:
        raise Unresolved("Zu große Ressource")
    with path.open("rb") as stream:
        return plistlib.load(stream)


def _translated(table, de, fr):
    """Match both languages independently, not by a build-specific object ID."""

    def match(lang, title):
        return one(
            key
            for key, value in table[lang].items()
            if isinstance(value, str) and normalize(value) == normalize(title)
        )

    if match("de", de) != match("fr", fr):
        raise Unresolved("Abweichende Menüschlüssel")


def _pdf_geometry():
    result = subprocess.run(
        ["/usr/bin/swift", "-e", _PDF],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=25,
        check=True,
    )
    if result.stdout.split() != [b"2", b"1", b"347", b"480"]:
        raise Unresolved("PDF-Seite nicht bestätigt")


def _preview(contents, info):
    one(
        item
        for item in info["CFBundleDocumentTypes"]
        if "com.adobe.pdf" in item.get("LSItemContentTypes", [])
        and item.get("CFBundleTypeRole") in ("Editor", "Viewer")
    )
    table = _plist(contents / "Resources/MainMenu.loctable")
    _translated(table, "Gehe zu Seite …", "Aller à la page…")
    _pdf_geometry()
    return (
        "adapter",
        "Menü in zwei Sprachen. PDFKit las Seite 2 von 2 mit 347 × 480 pt.",
        "Keine PDF in Vorschau geöffnet. Sprung im Fenster ungeprüft.",
    )


def _finder(contents, info):
    def labels(name):
        return {
            lang: _plist(contents / "Resources" / f"{lang}.lproj" / f"{name}.strings")
            for lang in ("de", "fr")
        }

    _translated(labels("MenuBar"), "Informationen", "Lire les informations")
    pane = labels("InfoWindowGeneralView")
    _translated(pane, "Allgemein", "Général")
    _translated(pane, "Größe", "Taille")
    payload = b"KB" * 2048 + b"!"
    with tempfile.TemporaryDirectory(prefix="kb-finder-") as directory:
        path = Path(directory) / "Probe.bin"
        path.write_bytes(payload)
        if path.stat().st_size != len(payload) or path.read_bytes() != payload:
            raise Unresolved("Dateigröße nicht bestätigt")
    return (
        "adapter",
        "Menü und Größenfeld zugeordnet. 4097 Bytes per Dateistatus und Inhalt bestätigt.",
        "Kein Finder-Fenster ausgelesen. Angezeigte Rundung offen.",
    )


def _calculator(contents, info):
    table = _plist(contents / "Resources/Localizable.loctable")
    for lang, mode in (("de", "Wissenschaftlich"), ("fr", "Scientifique")):
        if table[lang]["Scientific_Menu"] != mode or table[lang]["Scientific"] != mode:
            raise Unresolved("Rechnermodus unklar")
    _translated(table, "Quadratwurzel", "Racine carrée")
    operand = 1764
    value = Decimal(operand).sqrt()
    if value != math.isqrt(operand) or value * value != operand:
        raise Unresolved("Rechenprobe gescheitert")
    return (
        "adapter",
        f"Modus und Funktion zugeordnet. Referenzwert √{operand} = {value} rückgeprüft.",
        "Rechenprobe im Adapter. Keine Eingabe oder Anzeige im Rechner.",
    )


def _settings(contents, info):
    general = contents / "PlugIns/GeneralSettings.appex/Contents"
    extension = _plist(general / "Info.plist")
    about = _plist(_ABOUT / "Info.plist")
    panel = "com.apple.systempreferences.GeneralSettings"
    section = "com.apple.SystemProfiler.AboutExtension"
    attrs = extension["EXAppExtensionAttributes"]["SettingsExtensionAttributes"]
    if (
        extension["CFBundleIdentifier"] != panel
        or about["CFBundleIdentifier"] != section
        or attrs["presentsInSidebar"] is not True
    ):
        raise Unresolved("Erweiterung nicht eindeutig")
    sidebar = _plist(contents / "Resources/Sidebar.plist")
    one(item for group in sidebar for item in group.get("content", []) if item == panel)
    one(target for target in attrs["hosted_bundles"] if target == section)
    parent = _plist(general / "Resources/InfoPlist.loctable")
    child = _plist(_ABOUT / "Resources/InfoPlist.loctable")
    labels = _plist(_ABOUT / "Resources/SPInfo.loctable")
    for lang in ("de", "fr"):
        if (
            not parent[lang]["CFBundleDisplayName"]
            or not child[lang]["CFBundleDisplayName"]
            or labels[lang]["OS_LABEL"] != "macOS"
        ):
            raise Unresolved("Feldbezeichnung fehlt")
    return (
        "resources",
        "Seitenleiste, Allgemein-Erweiterung, Info-Modul und macOS-Feld verknüpft.",
        "Nur Paketdaten. Keine Geräteinformationen oder Einstellungen gelesen.",
    )


_CHECKS = {
    "com.apple.Preview": _preview,
    "com.apple.finder": _finder,
    "com.apple.calculator": _calculator,
    "com.apple.systempreferences": _settings,
}


def probe(bundle: str, app: Path) -> dict:
    try:
        contents = app / "Contents"
        info = _plist(contents / "Info.plist")
        if info["CFBundleIdentifier"] != bundle:
            raise Unresolved("Bundle-ID stimmt nicht überein")
        status, evidence, limit = _CHECKS[bundle](contents, info)
    except (
        OSError,
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        plistlib.InvalidFileException,
        subprocess.SubprocessError,
        Unresolved,
    ) as exc:
        status, evidence = "blocked", "Kein vollständiger Nachweis"
        if isinstance(exc, Unresolved):
            limit = {"ambiguous": "Mehrere Treffer", "not_found": "Kein eindeutiger Treffer"}.get(
                str(exc), str(exc)
            )
        elif isinstance(exc, subprocess.SubprocessError):
            limit = "PDFKit-Prüfung gescheitert oder Zeitlimit erreicht"
        else:
            limit = "Paketressource oder Prüfwerkzeug fehlt oder hat ein anderes Format"
    return dict(
        status=status,
        evidence=evidence,
        language="de, fr" if status != "blocked" else "",
        limit=limit,
    )
