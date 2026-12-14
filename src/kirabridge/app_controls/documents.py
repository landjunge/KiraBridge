"""Synthetic Apple document probes. No app launches, accounts, import or execution."""

import json
import plistlib
import struct
import subprocess
import tempfile
import wave
import zlib
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as XML
from zipfile import ZipFile

from .media import wav_duration
from .resolver import Unresolved, one

# Bundle, disposable extension, semantic target and the limit of each observation.
_SPECS = {
    "iCal": ("ics", "Kalendertermin und Dauer prüfen", "Kein Import oder Kalendereintrag."),
    "AddressBook": ("vcf", "vCard-Kontakt prüfen", "Kein Adressbuchzugriff oder Import."),
    "Safari": ("html", "Lokales HTML-Ziel prüfen", "Kein Tab oder Netzwerkaufruf."),
    "Notes": ("html", "Notizüberschrift aus HTML prüfen", "Kein Notiz- oder Cloudzugriff."),
    "iBooksX": ("epub", "EPUB-Lesereihenfolge prüfen", "Kein Bibliothekszugriff oder Import."),
    "ScriptEditor2": ("applescript", "AppleScript-Quelldatei prüfen", "Keine Skriptausführung."),
    "dt.Xcode": ("swift", "Swift-Quelldatei prüfen", "Kein Build oder Projektzugriff."),
    "PlaygroundsMac": ("playground", "Playground-Paket prüfen", "Keine Codeausführung."),
    "Automator": ("workflow", "Leeren Arbeitsablauf prüfen", "Keine Aktionen oder Ausführung."),
    "ColorSyncUtility": ("png", "PNG-Farbmuster prüfen", "Keine Änderung von Farbprofilen."),
    "archiveutility": ("zip", "Archivinhalt und Prüfsumme lesen", "Kein Entpacken auf die Platte."),
    "garageband10": ("wav", "Länge der Audiospur prüfen", "Kein Projektzugriff oder Import."),
    "TV": ("mov", "Testfilm und Bildgröße prüfen", "Keine Wiedergabe oder Mediathek."),
    "Console": ("log", "Synthetischen Protokolleintrag lesen", "Keine Systemprotokolle gelesen."),
    "SystemProfiler": ("spx", "Testbericht auswerten", "Kein Geräteinventar gelesen."),
    "GenerativePlaygroundApp": ("png", "PNG-Bildformat prüfen", "Keine Bilderzeugung in der App."),
    "MobileSMS": ("png", "PNG-Anhang prüfen", "Kein Chat, Entwurf oder Versand."),
    "Photos": ("xmp", "XMP-Bildbewertung prüfen", "Keine Fotos oder Mediathek gelesen."),
}
DOCUMENTS = {
    "com.apple." + name: ("document." + ext, title) for name, (ext, title, _) in _SPECS.items()
}


def _require(condition):
    if not condition:
        raise Unresolved("Inhaltsprüfung der Testdatei fehlgeschlagen.")


def _epub(path):
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            """<container version="1.0"
 xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
 <rootfile full-path="package.opf" media-type="application/oebps-package+xml"/>
 </rootfiles></container>""",
        )
        archive.writestr(
            "package.opf",
            """<package xmlns="http://www.idpf.org/2007/opf"
 version="3.0" unique-identifier="book"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
 <dc:identifier id="book">urn:example:kb</dc:identifier><dc:title>KB</dc:title>
 <dc:language>de</dc:language><meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
 </metadata><manifest><item id="c" properties="nav" href="page.xhtml"
 media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>""",
        )
        archive.writestr(
            "page.xhtml",
            """<html xmlns="http://www.w3.org/1999/xhtml"
 xmlns:epub="http://www.idpf.org/2007/ops"><head><title>KB</title></head>
 <body><nav epub:type="toc"><ol><li><a href="#target">KB</a></li></ol></nav>
 <p id="target">Kapitel 17</p></body></html>""",
        )
    with ZipFile(path) as book:
        _require(book.testzip() is None and book.read("mimetype") == b"application/epub+zip")
        container = XML.fromstring(book.read("META-INF/container.xml"))
        manifest = one(container.findall(".//{*}rootfile")).attrib["full-path"]
        opf = XML.fromstring(book.read(manifest))
        key = one(opf.findall(".//{*}itemref")).attrib["idref"]
        href = one(n for n in opf.findall(".//{*}item") if n.attrib["id"] == key).attrib["href"]
        page = XML.fromstring(book.read(href))
        _require(one(page.findall(".//{*}p")).text == "Kapitel 17")
    return "Lesereihenfolge, Manifest und Kapitel 17 stimmen überein."


def _png(path):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    pixels = b"\x00\xff\x00\x00\x00\x00\xff"
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )
    data = path.read_bytes()
    _require(
        struct.unpack(">II", data[16:24]) == (2, 1) and zlib.decompress(data[41:-16]) == pixels
    )
    return "Zwei Pixel in Rot und Blau aus der PNG-Datei zurückgelesen."


def _fixture(path):
    ext = path.suffix
    if ext == ".epub":
        return _epub(path)
    if ext == ".png":
        return _png(path)
    if ext == ".zip":
        with ZipFile(path, "w") as archive:
            archive.writestr("KB/Daten.txt", b"fixture 19")
        with ZipFile(path) as archive:
            _require(archive.testzip() is None and archive.read("KB/Daten.txt") == b"fixture 19")
        return "Archivpfad, CRC und Testinhalt stimmen überein."
    if ext == ".wav":
        with wave.open(str(path), "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", ""))
            stream.writeframes(bytes(32000))
        _require(wav_duration(path) == 2)
        return "16.000 PCM-Frames entsprechen zwei Sekunden."
    if ext == ".ics":
        path.write_bytes(
            b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//KB//Test//DE\r\nBEGIN:VEVENT\r\n"
            b"UID:kb@example.invalid\r\nDTSTAMP:20260101T000000Z\r\nSUMMARY:KB\r\n"
            b"DTSTART:20270101T140000Z\r\nDTEND:20270101T142500Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
        )
        lines = path.read_text().splitlines()

        def timestamp(tag):
            raw = one(s.split(":")[1] for s in lines if s.startswith(tag + ":"))
            return datetime.strptime(raw, "%Y%m%dT%H%M%SZ")

        _require((timestamp("DTEND") - timestamp("DTSTART")).total_seconds() == 1500)
        return "Aus Beginn und Ende des Testtermins ergeben sich 25 Minuten."
    if ext == ".vcf":
        path.write_bytes(
            b"BEGIN:VCARD\r\nVERSION:3.0\r\nN:Test;KB;;;\r\nFN:KB Test\r\n"
            b"EMAIL:kb@example.invalid\r\nEND:VCARD\r\n"
        )
        return "Testname und .invalid-Adresse aus der vCard dekodiert."
    if ext == ".mov":
        # Created and inspected via AVFoundation in the same isolated native batch.
        return "Eine 64 × 64 Pixel große Videospur im QuickTime-Container gefunden."
    if ext == ".html":
        path.write_text(
            "<html><head><title>KB</title></head><body><main>"
            '<h1 id="note">Test 37</h1></main></body></html>'
        )
        _require(XML.parse(path).findtext("./body/main/h1[@id='note']") == "Test 37")
        return "Lokale Überschrift mit ID „note“ aus der Dokumentstruktur gelesen."
    if ext == ".xmp":
        path.write_text("""<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
 <rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" rdf:about="" xmp:Rating="4"/>
 </rdf:RDF></x:xmpmeta>""")
        desc = one(XML.parse(path).findall(".//{*}Description"))
        _require(desc.attrib["{http://ns.adobe.com/xap/1.0/}Rating"] == "4")
        return "Die isolierte XMP-Begleitdatei enthält vier Sterne."
    if ext == ".workflow":
        doc = path / "Contents" / "document.wflow"
        doc.parent.mkdir(parents=True)
        doc.write_bytes(
            plistlib.dumps({"actions": [], "connections": {}, "AMDocumentVersion": 2.0})
        )
        _require(plistlib.loads(doc.read_bytes())["actions"] == [])
        return "Die Arbeitsablauf-Datei enthält keine Aktionen."
    if ext == ".spx":
        path.write_bytes(plistlib.dumps([{"_dataType": "KB", "_items": [{"_name": "Test 71"}]}]))
        data = one(plistlib.loads(path.read_bytes()))
        _require(one(data["_items"])["_name"] == "Test 71")
        return "Ein synthetischer Eintrag wurde im Testbericht gefunden."
    if ext == ".playground":
        path.mkdir()
        doc = path / "contents.xcplayground"
        doc.write_text('<playground version="5.0" target-platform="macos" />')
        _require(XML.parse(doc).getroot().attrib["target-platform"] == "macos")
        path = path / "Contents.swift"
    text = {
        ".swift": "// KB\nlet sample = 37\n",
        ".applescript": "-- KB\nreturn 37\n",
        ".log": "KB sample=37\n",
    }[path.suffix]
    path.write_text(text)
    _require(path.read_text().splitlines()[-1].split("=")[-1].split()[-1] == "37")
    return "Die Testmarke 37 wurde aus der Datei gelesen."


# One subprocess for every supplied bundle. Never open a file through Launch Services.
_NATIVE = r"""
import AppKit
import UniformTypeIdentifiers
import AVFoundation
import Contacts

struct Query: Decodable { let bundle, app, file: String }

func movie(_ url: URL) throws -> Bool {
    let writer = try AVAssetWriter(outputURL: url, fileType: .mov)
    let stream = AVAssetWriterInput(mediaType: .video, outputSettings: [
        AVVideoCodecKey: AVVideoCodecType.jpeg, AVVideoWidthKey: 64, AVVideoHeightKey: 64])
    let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: stream,
        sourcePixelBufferAttributes: nil)
    guard writer.canAdd(stream) else { return false }
    writer.add(stream)
    guard writer.startWriting() else { return false }
    writer.startSession(atSourceTime: .zero)
    var raw: CVPixelBuffer?
    guard CVPixelBufferCreate(nil,64,64,kCVPixelFormatType_32BGRA,nil,&raw)==kCVReturnSuccess,
          let pixels=raw, CVPixelBufferLockBaseAddress(pixels,[]) == kCVReturnSuccess,
          let base = CVPixelBufferGetBaseAddress(pixels) else {return false}
    memset(base,255,CVPixelBufferGetBytesPerRow(pixels)*64)
    CVPixelBufferUnlockBaseAddress(pixels,[])
    guard adaptor.append(pixels,withPresentationTime:.zero) else {return false}
    writer.endSession(atSourceTime: CMTime(value:1,timescale:1))
    stream.markAsFinished()
    let done=DispatchSemaphore(value:0)
    writer.finishWriting {done.signal()}
    guard done.wait(timeout:.now()+5) == .success, writer.status == .completed else {return false}
    let tracks = AVURLAsset(url:url).tracks(withMediaType:.video)
    return tracks.count==1 && tracks[0].naturalSize==CGSize(width:64,height:64)
}

func check(_ query: Query) throws -> String {
    let file=URL(fileURLWithPath:query.file)
    let path=URL(fileURLWithPath:query.app).resolvingSymlinksInPath().path
    if file.pathExtension=="vcf" {
        let cards=try CNContactVCardSerialization.contacts(with: Data(contentsOf:file))
        guard cards.count==1, cards[0].familyName=="Test", cards[0].givenName=="KB",
              cards[0].emailAddresses.map({$0.value as String})==["kb@example.invalid"]
        else {return "fixture"}
    }
    if file.pathExtension=="mov", try !movie(file) {return "fixture"}
    let apps=NSWorkspace.shared.urlsForApplications(toOpen:file).filter {
        $0.resolvingSymlinksInPath().path==path && Bundle(url:$0)?.bundleIdentifier==query.bundle
    }
    guard apps.count==1 else {return "handler"}
    guard let type=try file.resourceValues(forKeys:[.contentTypeKey]).contentType,
          let types=Bundle(url:apps[0])?.object(forInfoDictionaryKey:"CFBundleDocumentTypes")
            as? [[String:Any]] else {return "types"}
    let declared=types.contains { row in
        guard let role=row["CFBundleTypeRole"] as? String,
              ["Viewer","Editor"].contains(role) else {return false}
        let names=row["LSItemContentTypes"] as? [String] ?? []
        let extensions=row["CFBundleTypeExtensions"] as? [String] ?? []
        return extensions.contains { $0.lowercased()==file.pathExtension }
            || names.compactMap{ UTType($0) }.contains{ type.conforms(to:$0) }
    }
    return declared ? "match" : "types"
}
let input=FileHandle.standardInput.readDataToEndOfFile()
let queries=try JSONDecoder().decode([Query].self,from:input)
var result=[String:String]()
for query in queries {
    result[query.bundle]=(try? check(query)) ?? "fixture"
}
FileHandle.standardOutput.write(try JSONEncoder().encode(result))
"""


def _handlers(queries):
    child = subprocess.run(
        ["/usr/bin/swift", "-e", _NATIVE],
        input=json.dumps(queries).encode(),
        capture_output=True,
        timeout=40,
        check=True,
    )
    data = json.loads(child.stdout)
    return data if isinstance(data, dict) else {}


def _result(bundle, evidence, status="blocked"):
    return {
        "status": status,
        "evidence": evidence,
        "language": "sprachneutral",
        "limit": "Keine Fensterbedienung. " + _SPECS[bundle.removeprefix("com.apple.")][2],
    }


def probe_documents(apps: dict[str, Path]) -> dict[str, dict]:
    """Only disposable generated files enter the batch. Never read a user document."""
    results = {}
    queries = []
    checked = {}
    errors = {
        "handler": "macOS hat das Paket für diese Testdatei nicht eindeutig zugeordnet.",
        "types": "Das Paket deklariert den ermittelten Dateityp nicht eindeutig.",
        "fixture": "Native Inhaltsprüfung der Testdatei fehlgeschlagen.",
    }
    with tempfile.TemporaryDirectory(prefix="kb-docs-") as directory:
        for index, (bundle, app) in enumerate(apps.items()):
            if bundle not in DOCUMENTS:
                continue
            ext = _SPECS[bundle.removeprefix("com.apple.")][0]
            file = Path(directory) / f"KB{index}.{ext}"
            try:
                checked[bundle] = _fixture(file)
            except (Unresolved, OSError, ValueError, XML.ParseError, KeyError):
                results[bundle] = _result(bundle, "Inhalt der Testdatei nicht bestätigt.")
                continue
            queries.append({"bundle": bundle, "app": str(app), "file": str(file)})
        if not queries:
            return results
        try:
            handlers = _handlers(queries)
        except (OSError, ValueError, subprocess.SubprocessError):
            handlers = {}
        for bundle, proof in checked.items():
            status = handlers.get(bundle)
            if status == "match":
                results[bundle] = _result(
                    bundle, proof + " Dateityp und macOS-Zuordnung bestätigt.", "adapter"
                )
            else:
                results[bundle] = _result(
                    bundle, errors.get(status, "Native Dateiprüfung nicht verfügbar.")
                )
    return results
