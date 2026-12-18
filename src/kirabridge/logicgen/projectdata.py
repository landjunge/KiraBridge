"""Chunk-Reader/-Writer für Logic-Pro-ProjectData (Logic 12.2, Projektformat 2512).

Belegter Aufbau (siehe docs/logicgen/FORMAT.md, Abschnitt "Belegt"):

* Dateikopf, 24 Bytes: Magic ``23 47 c0 ab``, unbekannte Bytes 4..15 (unverändert
  übernommen), ``u64 LE`` bei 0x10 = Dateigröße - 24.
* Danach eine *flache* Folge von Chunks (kein Baum). Jeder Chunk hat einen
  36-Byte-Kopf und ``length`` Datenbytes:

  ====== ===== ==============================================================
  Offset Größe Bedeutung
  ====== ===== ==============================================================
  0      4     Tag, rückwärts gespeichert (``qSvE`` = EvSq)
  4      2     ``u16`` Klasse/Version (z. B. 1 = qSvE, 5 = UCuA/qeSM, 7 = OCuA)
  6      2     ``u16`` Listen-ID (0x0e Mixer, 0x14 Environment, 0x17 Arrange …)
  8      2     reserviert (immer 0 gesehen)
  10     4     ``u32`` Objekt-ID (Schrittweite 4)
  14     4     ``u32`` Referenz A (OCuA/UCuA: Kanalzug-Index; qSvE: Sequenz-Nr.)
  18     4     ``u32`` Referenz B (UCuA: Slot; karT: Spurindex)
  22     6     ``02 00 00 00 02 00`` in allen ProjectData-Chunks; im Patch-#Root.cst
               ``02 00 00 00 01 00`` (Byte 26 = Formatstand, verbatim behalten)
  28     8     ``u64 LE`` Datenlänge
  ====== ===== ==============================================================

Es gibt keine Prüfsummen und keine absoluten Datei-Offsets in den Daten: eine
Größenänderung eines Chunks verlangt nur die Anpassung seines Längenfelds und des
Dateikopf-Längenfelds (belegt am Vergleichspaar, siehe FORMAT.md).

Alle unbekannten Bytes bleiben unverändert: ``ProjectData.parse(b).to_bytes() == b``.
"""

from __future__ import annotations

import plistlib
import re
import struct
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

FILE_MAGIC = b"\x23\x47\xc0\xab"
FILE_HEADER_SIZE = 24
CHUNK_HEADER_SIZE = 36
CHUNK_CONST = b"\x02\x00\x00\x00\x02\x00"

PPQ = 960
#: Position von Takt 1 in Logics interner Zählung. Belegt: erstes Tempo-Event in
#: allen untersuchten 12.2-Projekten liegt bei 0x9600; Taktwechsel im Orchesterprojekt
#: fallen auf ganzzahlige Vielfache von 3840 Ticks (4/4, PPQ 960) ab dieser Position.
BAR1_TICK = 0x9600

RECORD_SIZE = 16
END_STATUS = 0xF1

# Slot-Nummern in UCuA (Referenz B). Belegt durch Namen in den Orchester-Kanälen:
SLOT_INSTRUMENT = 2  # Instrument (Sampler, Studio Strings, Klopfgeist …)
SLOT_FIRST_AUDIO_FX = 3  # 3.. = Audio-Effekte in Reihenfolge
SLOT_MIDI_FX = 0x10  # Scripter im Taiko-Kanal
SLOT_PATCH_INFO = 0x11  # Patch-/Kanalzugname + Kategorie
#: 0x12..0x15: NSKeyedArchiver-bplists (Inhalt nicht dekodiert, verbatim behalten)


class ProjectDataError(ValueError):
    pass


def tag_name(stored: bytes) -> str:
    """Rückwärts gespeichertes Tag in Lesereihenfolge (``qSvE`` -> ``EvSq``)."""
    return stored[::-1].decode("latin-1")


@dataclass
class Chunk:
    header: bytes
    data: bytes
    offset: int = -1  # Position in der gelesenen Datei (nur Information)

    @property
    def tag(self) -> bytes:
        return self.header[:4]

    @property
    def name(self) -> str:
        return tag_name(self.tag)

    @property
    def cls(self) -> int:
        return struct.unpack_from("<H", self.header, 4)[0]

    @property
    def list_id(self) -> int:
        return struct.unpack_from("<H", self.header, 6)[0]

    @property
    def obj_id(self) -> int:
        return struct.unpack_from("<I", self.header, 10)[0]

    @property
    def ref_a(self) -> int:
        return struct.unpack_from("<I", self.header, 14)[0]

    @property
    def ref_b(self) -> int:
        return struct.unpack_from("<I", self.header, 18)[0]

    @property
    def declared_length(self) -> int:
        return struct.unpack_from("<Q", self.header, 28)[0]

    def with_data(self, data: bytes) -> "Chunk":
        """Neuer Chunk mit gleichem Kopf und neuer Länge."""
        hdr = bytearray(self.header)
        struct.pack_into("<Q", hdr, 28, len(data))
        return Chunk(bytes(hdr), bytes(data), -1)

    def to_bytes(self) -> bytes:
        if self.declared_length != len(self.data):
            raise ProjectDataError(
                f"Längenfeld {self.declared_length} != Daten {len(self.data)} "
                f"({self.name} @ {self.offset:#x})"
            )
        return self.header + self.data

    def describe(self) -> dict[str, Any]:
        return {
            "tag": self.name,
            "cls": self.cls,
            "list": self.list_id,
            "id": self.obj_id,
            "ref_a": self.ref_a,
            "ref_b": self.ref_b,
            "length": len(self.data),
            "offset": self.offset,
        }


@dataclass
class ProjectData:
    file_header: bytes
    chunks: list[Chunk] = field(default_factory=list)

    # ---------------------------------------------------------------- parse
    @classmethod
    def parse(cls, raw: bytes) -> "ProjectData":
        if raw[:4] != FILE_MAGIC:
            raise ProjectDataError(f"Kein ProjectData (Magic {raw[:4].hex()})")
        if len(raw) < FILE_HEADER_SIZE:
            raise ProjectDataError("Datei zu kurz")
        declared = struct.unpack_from("<Q", raw, 16)[0]
        if declared != len(raw) - FILE_HEADER_SIZE:
            raise ProjectDataError(f"Dateilänge {declared} != {len(raw) - FILE_HEADER_SIZE}")
        chunks: list[Chunk] = []
        pos = FILE_HEADER_SIZE
        while pos < len(raw):
            if pos + CHUNK_HEADER_SIZE > len(raw):
                raise ProjectDataError(f"Abgeschnittener Chunk-Kopf bei {pos:#x}")
            hdr = raw[pos : pos + CHUNK_HEADER_SIZE]
            length = struct.unpack_from("<Q", hdr, 28)[0]
            end = pos + CHUNK_HEADER_SIZE + length
            if end > len(raw):
                raise ProjectDataError(f"Chunk {tag_name(hdr[:4])} bei {pos:#x} überläuft Datei")
            chunks.append(Chunk(hdr, raw[pos + CHUNK_HEADER_SIZE : end], pos))
            pos = end
        return cls(raw[:FILE_HEADER_SIZE], chunks)

    @classmethod
    def load(cls, path: str | Path) -> "ProjectData":
        return cls.parse(Path(path).read_bytes())

    def to_bytes(self) -> bytes:
        body = b"".join(c.to_bytes() for c in self.chunks)
        head = bytearray(self.file_header)
        struct.pack_into("<Q", head, 16, len(body))
        return bytes(head) + body

    # ---------------------------------------------------------------- query
    def find(
        self,
        name: str | None = None,
        *,
        cls: int | None = None,
        list_id: int | None = None,
        obj_id: int | None = None,
        ref_a: int | None = None,
        ref_b: int | None = None,
    ) -> list[int]:
        out = []
        for i, c in enumerate(self.chunks):
            if name is not None and c.name != name:
                continue
            if cls is not None and c.cls != cls:
                continue
            if list_id is not None and c.list_id != list_id:
                continue
            if obj_id is not None and c.obj_id != obj_id:
                continue
            if ref_a is not None and c.ref_a != ref_a:
                continue
            if ref_b is not None and c.ref_b != ref_b:
                continue
            out.append(i)
        return out

    def replace_data(self, index: int, data: bytes) -> None:
        self.chunks[index] = self.chunks[index].with_data(data)


# =====================================================================
# Event-Sequenzen (qSvE / EvSq)
# =====================================================================


@dataclass
class Event:
    """Ein Event = Kopf-Record (16 B) + Fortsetzungs-Records (Status 0x00).

    Belegt: Fortsetzungs-Records haben in Byte 7 ein Flag mit gesetztem Bit 7
    (0x88/0x89/0x8a/0x80); im Kopf-Record ist Byte 7 das höchste Byte der Position
    (immer < 0x80). Byte 0 der Fortsetzung ist nicht immer 0 (Tempo: BPM*10000).
    """

    records: list[bytes]

    @property
    def status(self) -> int:
        return self.records[0][0]

    @property
    def kind(self) -> int:
        return self.status & 0xF0 if self.status >= 0x80 else self.status

    @property
    def position(self) -> int:
        return struct.unpack_from("<I", self.records[0], 4)[0]

    def to_bytes(self) -> bytes:
        return b"".join(self.records)


def _is_continuation(rec: bytes) -> bool:
    return (rec[7] & 0x80) != 0


def parse_events(data: bytes) -> list[Event]:
    if len(data) % RECORD_SIZE:
        raise ProjectDataError(f"Eventdaten nicht durch 16 teilbar ({len(data)})")
    events: list[Event] = []
    for off in range(0, len(data), RECORD_SIZE):
        rec = data[off : off + RECORD_SIZE]
        if events and _is_continuation(rec) and events[-1].status != END_STATUS:
            events[-1].records.append(rec)
        else:
            events.append(Event([rec]))
    return events


def serialize_events(events: Iterable[Event]) -> bytes:
    return b"".join(e.to_bytes() for e in events)


@dataclass
class Note:
    """MIDI-Note in Logics internem Format (2 Records = 32 Bytes).

    Kopf: [0]=0x90|Kanal, [4:8]=u32 Position (PPQ 960, regionsrelativ, Ursprung 0x9600),
    [10]=Feinvelocity (0), [11]=Velocity, [12]=Tonhöhe, [15]=0x01 (in 12.2 bei allen
    Noten 1, auch der letzten).
    Fortsetzung: [7]=0x89, [12:16]=u32 Länge in Ticks.
    Belegt: Velocity-Byte durch das Vergleichspaar (0x2b -> 0x5a an Record-Offset 11).
    """

    position: int
    pitch: int
    velocity: int
    length: int
    channel: int = 0
    head_tail: bytes = b"\x00\x00\x01"  # Bytes 13..15 des Kopfs
    cont_template: bytes = bytes(7) + b"\x89" + bytes(8)

    @classmethod
    def from_event(cls, ev: Event) -> "Note":
        head = ev.records[0]
        if len(ev.records) < 2:
            raise ProjectDataError("Note ohne Fortsetzungs-Record")
        cont = ev.records[1]
        return cls(
            position=struct.unpack_from("<I", head, 4)[0],
            pitch=head[12],
            velocity=head[11],
            length=struct.unpack_from("<I", cont, 12)[0],
            channel=head[0] & 0x0F,
            head_tail=head[13:16],
            cont_template=cont,
        )

    def to_event(self) -> Event:
        for name, value, hi in (
            ("pitch", self.pitch, 127),
            ("velocity", self.velocity, 127),
            ("channel", self.channel, 15),
        ):
            if not 0 <= value <= hi:
                raise ProjectDataError(f"{name} außerhalb 0..{hi}: {value}")
        if self.position < 0 or self.length <= 0:
            raise ProjectDataError("Position/Länge ungültig")
        head = bytearray(16)
        head[0] = 0x90 | self.channel
        struct.pack_into("<I", head, 4, self.position)
        head[11] = self.velocity
        head[12] = self.pitch
        head[13:16] = self.head_tail
        cont = bytearray(self.cont_template)
        struct.pack_into("<I", cont, 12, self.length)
        return Event([bytes(head), bytes(cont)])


END_RECORD = bytes.fromhex("f1000000ffffff3f0000000000000000")


def notes_in(data: bytes) -> list[Note]:
    return [Note.from_event(e) for e in parse_events(data) if e.kind == 0x90]


def set_velocity(data: bytes, note_index: int, velocity: int) -> bytes:
    """Ändert genau ein Byte (Velocity) der n-ten Note. Belegte Minimaländerung."""
    events = parse_events(data)
    notes = [e for e in events if e.kind == 0x90]
    ev = notes[note_index]
    head = bytearray(ev.records[0])
    head[11] = velocity
    ev.records[0] = bytes(head)
    return serialize_events(events)


def build_note_events(notes: Iterable[Note], *, keep: Iterable[Event] = ()) -> bytes:
    """Neue Eventliste: behaltene Events + Noten, nach Position sortiert, plus Endmarke.

    Sortierung stabil nach Position; Endmarke ``f1 .. ff ff ff 3f`` wie in allen Sequenzen.
    """
    evs = [e for e in keep if e.status != END_STATUS]
    evs += [n.to_event() for n in notes]
    evs.sort(key=lambda e: e.position)
    return serialize_events(evs) + END_RECORD


# =====================================================================
# Tempo, Marker, Texte
# =====================================================================

TEMPO_STATUS = 0x60
MARKER_STATUS = 0x12
REGION_STATUS = 0x20


def tempo_events(data: bytes) -> list[dict[str, Any]]:
    """Read the tempo position, BPM × 10000 and cached value (see FORMAT.md)."""
    out = []
    for e in parse_events(data):
        if e.status == TEMPO_STATUS and len(e.records) >= 2:
            c = e.records[1]
            out.append(
                {
                    "position": e.position,
                    "bpm": struct.unpack_from("<I", c, 0)[0] / 10000.0,
                    "aux": struct.unpack_from("<I", c, 8)[0],
                }
            )
    return out


def marker_events(data: bytes) -> list[dict[str, Any]]:
    """Marker-Event: [0]=0x12, [4:8] Position; Fortsetzung [0:4] = Objekt-ID des qSxT-Texts."""
    out = []
    for e in parse_events(data):
        if e.status == MARKER_STATUS and len(e.records) >= 2:
            out.append(
                {"position": e.position, "text_id": struct.unpack_from("<I", e.records[1], 0)[0]}
            )
    return out


def rtf_plain_text(rtf: str) -> str:
    """Minimaler RTF->Text-Extraktor für Marker (letzte Textzeile nach Steuerwörtern)."""
    body = rtf.rstrip().rstrip("}")
    last = body.rsplit("\n", 1)[-1]
    last = re.sub(
        r"\\'([0-9a-fA-F]{2})",
        lambda m: bytes([int(m.group(1), 16)]).decode("cp1252", "replace"),
        last,
    )
    last = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) % 65536), last)
    words = [w for w in last.split(" ") if w and not w.startswith("\\")]
    text = " ".join(words)
    return text.replace("\\{", "{").replace("\\}", "}").replace("\\\\", "\\")


def marker_text(chunk: Chunk) -> str | None:
    idx = chunk.data.find(b"{\\rtf")
    if idx < 0:
        return None
    return rtf_plain_text(chunk.data[idx:].decode("latin-1"))


# =====================================================================
# Kanalzüge (OCuA) und Plug-in-Zustände (UCuA)
# =====================================================================


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")


def channel_name(chunk: Chunk) -> str:
    """OCuA-Kanalname bei Offset 0x3c (z. B. ' Inst 1')."""
    return _cstr(chunk.data[0x3C:0x5C]).strip()


@dataclass
class PluginRecord:
    """Belegte Felder eines UCuA-Plug-in-Datensatzes (Klasse-1-Record).

    0x00 u32 (0x1a8 in ProjectData; in .cst = Recordgröße)
    0x04 u16 Record-Art (1 = Plug-in, 5 = Patch-Info)
    0x06 u16 Slot relativ zum Instrument (Sampler 0, Compressor in Slot 4 -> 2)
    0x0a u16 Formatversion (0x1235 in 12.2-ProjectData, 0x1234 in .cst von 2011)
    0x0e     Preset-Name (NUL-terminiert, ``#Custom#`` = ungespeichert)
    0x78     Plug-in-Name (12 B), 0x84 Hersteller-4CC rückwärts (``GAME`` = emag)
    0x98     u32 Blobgröße
    0xac     meist Zustandsblob: u32 Größe (inkl. Feld), u32 Version, u32 Anzahl, 8 B
             Kennung, danach plug-in-spezifisch. Nach dem Blob: 16 B UUID + 4 B.
    """

    preset_name: str
    plugin_name: str
    manufacturer: str
    kind: int
    rel_slot: int
    version: int
    blob: bytes
    raw: bytes

    @property
    def blob_magic(self) -> bytes:
        return self.blob[12:20] if len(self.blob) >= 20 else b""


def plugin_blob_span(data: bytes) -> tuple[int, int] | None:
    """(Start, Größe) des Zustandsblobs in einem 0x1235-Plug-in-Record.

    Belegt: u32 @0x98 = Blobgröße; der Blob beginnt mit genau diesem Größenfeld.
    Im ProjectData endet er 20 Byte vor Chunkende (16 B UUID + 4 B), im Patch-#Root.cst
    am Recordende. Meist liegt er bei 0xac; Records mit zusätzlichem Zwischenteil
    (z. B. 700-Byte-Compressor) haben ihn weiter hinten.
    """
    if len(data) < 0xB0:
        return None
    size = struct.unpack_from("<I", data, 0x98)[0]
    for start in (0xAC, len(data) - 20 - size, len(data) - size):
        if (
            0xAC <= start
            and start + size <= len(data)
            and size >= 20
            and struct.unpack_from("<I", data, start)[0] == size
        ):
            return start, size
    return None


def parse_plugin_record(data: bytes) -> PluginRecord | None:
    if len(data) < 0xB0:
        return None
    kind, rel_slot = struct.unpack_from("<HH", data, 4)
    version = struct.unpack_from("<H", data, 10)[0]
    if kind != 1:
        return None
    span = plugin_blob_span(data)
    blob = data[span[0] : span[0] + span[1]] if span else b""
    return PluginRecord(
        preset_name=_cstr(data[0x0E:0x4C]),
        plugin_name=_cstr(data[0x78:0x84]),
        manufacturer=data[0x84:0x88][::-1].decode("latin-1"),
        kind=kind,
        rel_slot=rel_slot,
        version=version,
        blob=blob,
        raw=data,
    )


def parse_patch_info(data: bytes) -> dict[str, str] | None:
    """UCuA-Slot 0x11 / .cst-Record Art 5: Patchname @0x10, Kategorie @0x50."""
    if len(data) < 0x60 or struct.unpack_from("<H", data, 4)[0] != 5:
        return None
    return {"name": _cstr(data[0x10:0x50]), "category": _cstr(data[0x50:0x90])}


def exs_reference(blob: bytes) -> str | None:
    """Sampler/EXS24-Blob: Kennung ``MELCPMAS1MAS`` gefolgt vom .exs-Dateinamen."""
    i = blob.find(b"MELCPMAS1MAS")
    if i < 0:
        i = blob.find(b"MELCPMASLMNA")  # Drum Kit Designer
    if i < 0:
        return None
    name = _cstr(blob[i + 12 : i + 12 + 256])
    return name or None


# ---------------------------------------------------------------- Compressor
#: Logic Compressor (interne ID 0x9a im Blob nach ``GAMETSPP``). Parameter-Werte sind
#: float32 LE ab Blob-Offset 0x1c; Index = Logic-Parameter-ID + 1 (Wert 0 davor).
#: IDs 0,1,2,4 belegt durch Logic Pro.app/Contents/Resources/ControlsViewParameters.plist;
#: Werte belegt durch #default.pst (-20 dB, 2.1, 15 ms, 51 ms?, 0 dB). Rest siehe FORMAT.md.
COMPRESSOR_INTERNAL_ID = 0x9A
COMPRESSOR_PARAMS: dict[str, dict[str, Any]] = {
    "threshold_db": {"id": 0, "name": "Threshold", "unit": "dB", "evidence": "belegt"},
    "ratio": {"id": 1, "name": "Ratio", "unit": ":1", "evidence": "belegt"},
    "attack_ms": {"id": 2, "name": "Attack", "unit": "ms", "evidence": "belegt"},
    "release_ms": {
        "id": 3,
        "name": "Release",
        "unit": "ms",
        "evidence": "vermutet (Lücke zwischen ID 2 und 4, Default 51 passt zu ~50 ms)",
    },
    "makeup_db": {"id": 4, "name": "Gain", "unit": "dB", "evidence": "belegt"},
    "knee": {"id": 5, "name": "Knee", "unit": "", "evidence": "vermutet (Default 0.7)"},
}
_BLOB_VALUES_OFFSET = 0x18  # erster float (Index 0); 0x14 = interne Plug-in-ID


def compressor_values(blob: bytes) -> list[float] | None:
    if len(blob) < 0x1C or blob[12:20] != b"GAMETSPP":
        return None
    if struct.unpack_from("<I", blob, 0x14)[0] != COMPRESSOR_INTERNAL_ID:
        return None
    count = struct.unpack_from("<I", blob, 8)[0]
    n = min(count, (len(blob) - _BLOB_VALUES_OFFSET) // 4)
    return list(struct.unpack_from(f"<{n}f", blob, _BLOB_VALUES_OFFSET))


def compressor_params(blob: bytes) -> dict[str, dict[str, Any]] | None:
    vals = compressor_values(blob)
    if vals is None:
        return None
    out = {}
    for key, meta in COMPRESSOR_PARAMS.items():
        idx = meta["id"] + 1
        if idx < len(vals):
            out[key] = {
                "id": meta["id"],
                "name": meta["name"],
                "unit": meta["unit"],
                "value": round(vals[idx], 4),
                "evidence": meta["evidence"],
            }
    return out


def set_compressor_params(blob: bytes, params: dict[str, float]) -> tuple[bytes, list[str]]:
    """Setzt Werte im Compressor-Blob. Gibt (neuer Blob, abgelehnte Schlüssel) zurück."""
    vals = compressor_values(blob)
    if vals is None:
        raise ProjectDataError("Kein Logic-Compressor-Blob")
    out = bytearray(blob)
    rejected = []
    for key, value in params.items():
        meta = COMPRESSOR_PARAMS.get(key)
        if meta is None or not isinstance(value, (int, float)) or isinstance(value, bool):
            rejected.append(key)
            continue
        struct.pack_into("<f", out, _BLOB_VALUES_OFFSET + 4 * (meta["id"] + 1), float(value))
    return bytes(out), rejected


def replace_plugin_blob(record: bytes, new_blob: bytes) -> bytes:
    """Ersetzt den Blob in einem UCuA-Record (nur gleiche Größe – belegt)."""
    span = plugin_blob_span(record)
    if span is None:
        raise ProjectDataError("Blob im Record nicht gefunden")
    start, size = span
    if len(new_blob) != size:
        raise ProjectDataError("Blobgröße geändert – nicht belegt")
    return record[:start] + new_blob + record[start + size :]


# =====================================================================
# Lesesicht: was steht tatsächlich in einer ProjectData?
# =====================================================================

ENV_LIST = 0x14
MIXER_LIST = 0x0E
ARRANGE_LIST = 0x17


def region_name(chunk: Chunk) -> str:
    """qeSM (MSeq): u16 Namenslänge @0x10, UTF-8-Name @0x12. Belegt am Vergleichspaar."""
    n = struct.unpack_from("<H", chunk.data, 0x10)[0]
    return chunk.data[0x12 : 0x12 + n].decode("utf-8", "replace")


def set_region_name(chunk: Chunk, name: str) -> Chunk:
    """Namensänderung wie von Logic im Vergleichspaar (Längenfeld + Daten wachsen).

    Belegt: Logic speichert den Namen UTF-8 in Unicode-NFD ("trägt" = a + U+0308);
    das Namensfeld ist auf gerade Länge aufgefüllt (13 -> 14, 25 -> 26 Byte).
    """
    raw = unicodedata.normalize("NFD", name).encode("utf-8")
    old = struct.unpack_from("<H", chunk.data, 0x10)[0]
    old_span = old + (old & 1)
    padded = raw + (b"\x00" if len(raw) & 1 else b"")
    data = (
        bytearray(chunk.data[:0x10])
        + struct.pack("<H", len(raw))
        + padded
        + chunk.data[0x12 + old_span :]
    )
    return chunk.with_data(bytes(data))


#: Regionsursprung: Platzierung (0x20-Event) bei 34560 = Takt 1; Notenpositionen sind
#: regionsrelativ mit Ursprung 38400 (= BAR1_TICK). Belegt im Orchester-Seed (alle 16
#: Regionen bei 34560, Noten ab 38400) und übereinstimmend mit jonkubis/LogicProFormatWriter.
REGION_ORIGIN = BAR1_TICK - 4 * PPQ


def region_length_offset(chunk: Chunk) -> int:
    n = struct.unpack_from("<H", chunk.data, 0x10)[0]
    return 0x12 + n + (n & 1) + 0x3C


def region_length(chunk: Chunk) -> int:
    """Regionslänge in Ticks (u32 0x3c Byte nach dem aufgefüllten Namen).

    Belegt an 5 Regionen: Wert = auf ganze Takte gerundetes Ende der letzten Note.
    """
    return struct.unpack_from("<I", chunk.data, region_length_offset(chunk))[0]


def set_region_length(chunk: Chunk, ticks: int) -> Chunk:
    data = bytearray(chunk.data)
    struct.pack_into("<I", data, region_length_offset(chunk), ticks)
    return chunk.with_data(bytes(data))


def sequences(pd: ProjectData) -> Iterator[tuple[int, int, int]]:
    """(qeSM-Index, qSvE-Index, Objekt-ID) für jede Sequenz mit Namen + Events."""
    for i, c in enumerate(pd.chunks):
        if c.name != "MSeq":
            continue
        for j in range(i + 1, min(i + 60, len(pd.chunks))):
            d = pd.chunks[j]
            if d.name == "EvSq" and d.obj_id == c.obj_id and d.list_id == c.list_id:
                yield i, j, c.obj_id
                break
            if d.name == "MSeq":
                break


def plugin_slots(pd: ProjectData) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = {}
    for i, c in enumerate(pd.chunks):
        if c.name != "AuCU":
            continue
        entry: dict[str, Any] = {
            "chunk_index": i,
            "channel": c.ref_a,
            "slot": c.ref_b,
            "length": len(c.data),
        }
        rec = parse_plugin_record(c.data)
        if rec is not None:
            entry.update(
                kind=(
                    "instrument"
                    if c.ref_b == SLOT_INSTRUMENT
                    else "midi_fx"
                    if c.ref_b == SLOT_MIDI_FX
                    else "audio_fx"
                    if SLOT_FIRST_AUDIO_FX <= c.ref_b < SLOT_MIDI_FX
                    else "unknown"
                ),
                plugin_name=rec.plugin_name,
                manufacturer=rec.manufacturer,
                preset_name=rec.preset_name,
                state_blob_len=len(rec.blob),
                bypass=None,
            )
            exs = exs_reference(rec.blob)
            if exs:
                entry["exs"] = exs
            comp = compressor_params(rec.blob) if rec.plugin_name == "Compressor" else None
            if comp:
                entry["parameters"] = comp
        else:
            info = parse_patch_info(c.data)
            if info:
                entry.update(kind="patch_info", **info)
            elif c.data[:8] == b"bplist00" or b"bplist00" in c.data[:32]:
                entry.update(kind="bplist")
            else:
                entry.update(kind="unknown")
        out.setdefault(c.ref_a, []).append(entry)
    return out


def read_project_data(pd: ProjectData) -> dict[str, Any]:
    """Planunabhängige Auswertung einer ProjectData."""
    result: dict[str, Any] = {"chunks": len(pd.chunks)}
    # Tempo: Sequenz der Liste 1 mit 0x60-Events (Objekt der Liste 3 in beiden Seeds)
    tempos: list[dict[str, Any]] = []
    markers: list[dict[str, Any]] = []
    for c in pd.chunks:
        if c.name != "EvSq":
            continue
        evs = parse_events(c.data)
        if not tempos and any(e.status == TEMPO_STATUS for e in evs):
            tempos = tempo_events(c.data)
        if not markers and any(e.status == MARKER_STATUS for e in evs):
            markers = marker_events(c.data)
    texts = {c.obj_id: marker_text(c) for c in pd.chunks if c.name == "TxSq"}
    for m in markers:
        m["name"] = texts.get(m["text_id"])
    result["tempo"] = [dict(t, bar=_bar(t["position"])) for t in tempos]
    result["markers"] = [dict(m, bar=_bar(m["position"])) for m in markers]
    # Kanalzüge
    channels = {}
    for c in pd.chunks:
        if c.name == "AuCO" and c.list_id == MIXER_LIST and len(c.data) > 0x5C:
            channels[c.ref_a] = channel_name(c)
    slots = plugin_slots(pd)
    result["channel_strips"] = [
        {"channel": ch, "name": channels.get(ch), "slots": slots.get(ch, [])}
        for ch in sorted(set(channels) | set(slots))
        if slots.get(ch)
    ]
    # Regionen mit Noten
    regions = []
    for i, j, oid in sequences(pd):
        evs = parse_events(pd.chunks[j].data)
        notes = [Note.from_event(e) for e in evs if e.kind == 0x90]
        if not notes:
            continue
        regions.append(
            {
                "name": region_name(pd.chunks[i]),
                "object_id": oid,
                "length_ticks": region_length(pd.chunks[i]),
                "mseq_index": i,
                "evsq_index": j,
                "notes": [
                    {
                        "position": n.position,
                        "bar": _bar(n.position),
                        "pitch": n.pitch,
                        "velocity": n.velocity,
                        "length": n.length,
                        "channel": n.channel + 1,
                    }
                    for n in notes
                ],
                "other_events": sorted(
                    {f"{e.status:#04x}" for e in evs if e.kind != 0x90 and e.status != END_STATUS}
                ),
            }
        )
    result["regions"] = regions
    return result


def _bar(position: int, bar_ticks: int = 4 * PPQ) -> float:
    return round(1 + (position - BAR1_TICK) / bar_ticks, 4)


def read_back(project_path: str | Path) -> dict[str, Any]:
    """Liest aus einer fertigen .logicx, was tatsächlich drinsteht (unabhängig vom Plan).

    Quelle ist ausschließlich die Datei: ``Alternatives/000/ProjectData`` und
    ``MetaData.plist``. "In Logic geladen" und "hörbar" sind damit NICHT belegt.
    """
    root = Path(project_path)
    pd_path = root / "Alternatives" / "000" / "ProjectData"
    pd = ProjectData.load(pd_path)
    out = read_project_data(pd)
    out["project"] = str(root)
    meta_path = root / "Alternatives" / "000" / "MetaData.plist"
    if meta_path.exists():
        meta = plistlib.loads(meta_path.read_bytes())
        out["metadata"] = {
            k: meta.get(k)
            for k in (
                "BeatsPerMinute",
                "NumberOfTracks",
                "SongSignatureNumerator",
                "SongSignatureDenominator",
                "SampleRate",
                "SamplerInstrumentsFiles",
            )
        }
    info = root / "Resources" / "ProjectInformation.plist"
    if info.exists():
        out["last_saved_from"] = plistlib.loads(info.read_bytes()).get("LastSavedFrom")
    out["evidence"] = (
        "Dateiinhalt gelesen; 'in Logic geladen' und 'hörbar geprüft' sind "
        "hiermit nicht nachgewiesen"
    )
    return out


# =====================================================================
# Spuren: Region-Platzierung -> Environment-Objekt -> Kanalzug
# =====================================================================


def env_objects(pd: ProjectData) -> dict[int, dict[str, Any]]:
    """Environment-Objekte (ivnE, Liste 0x14) mit Name und Kanalzug-Index.

    Nach dem auf gerade Länge gepolsterten Namen folgt die Kanalnummer plus eins.
    Bei manchen Sampler-Spuren trägt das High-Byte 0xff. In diesen Fällen wird
    die Zuordnung zusätzlich über die UUID des Logic-gespeicherten Kanalzugs geprüft.
    """
    mixer_uuid_by_channel = {
        chunk.ref_a: chunk.data[-48:-32]
        for chunk in pd.chunks
        if chunk.name == "AuCO" and chunk.list_id == MIXER_LIST and len(chunk.data) > 0x5C
    }
    out = {}
    for i, c in enumerate(pd.chunks):
        if c.name != "Envi" or len(c.data) < 0xB0:
            continue
        n = struct.unpack_from("<H", c.data, 0x9E)[0]
        if not 0 < n < 0x80:
            continue
        name = c.data[0xA0 : 0xA0 + n].decode("utf-8", "replace")
        after = 0xA0 + n + (n & 1)
        if after + 4 > len(c.data):
            continue
        channel_word = struct.unpack_from("<I", c.data, after)[0]
        channel = channel_word - 1
        if channel_word >> 24 == 0xFF:
            flagged_channel = (channel_word & 0xFFFFFF) - 1
            if mixer_uuid_by_channel.get(flagged_channel) == c.data[-16:]:
                channel = flagged_channel
        out[c.obj_id] = {"name": name, "channel": channel, "chunk_index": i}
    return out


def region_placements(pd: ProjectData) -> list[dict[str, Any]]:
    """0x20-Events (5 Records): Kopf Position; Record 1 [0:4] Environment-Objekt-ID,
    [4:6] Spurnummer; Record 2 [0:4] Objekt-ID der Region (qeSM)."""
    out = []
    for i, c in enumerate(pd.chunks):
        if c.name != "EvSq":
            continue
        for e in parse_events(c.data):
            if e.status == REGION_STATUS and len(e.records) >= 3:
                out.append(
                    {
                        "folder_chunk": i,
                        "position": e.position,
                        "env_id": struct.unpack_from("<I", e.records[1], 0)[0],
                        "track_no": struct.unpack_from("<H", e.records[1], 4)[0],
                        "region_id": struct.unpack_from("<I", e.records[2], 0)[0],
                    }
                )
    return out


def tracks(pd: ProjectData) -> list[dict[str, Any]]:
    """Spuren mit Noten-Region, Environment-Objekt und Kanalzug (Instrument + Effekte)."""
    envs = env_objects(pd)
    seqs = {
        pd.chunks[i].obj_id: (i, j)
        for i, j, _ in sequences(pd)
        if pd.chunks[i].list_id == ARRANGE_LIST
    }
    slots = plugin_slots(pd)
    names = {
        c.ref_a: channel_name(c)
        for c in pd.chunks
        if c.name == "AuCO" and c.list_id == MIXER_LIST and len(c.data) > 0x5C
    }
    out = []
    for pl in region_placements(pd):
        if pl["region_id"] not in seqs:
            continue
        i, j = seqs[pl["region_id"]]
        if not any(e.kind == 0x90 for e in parse_events(pd.chunks[j].data)):
            continue
        env = envs.get(pl["env_id"], {})
        ch = env.get("channel")
        strip = slots.get(ch, []) if ch is not None else []
        inst = next((s for s in strip if s.get("kind") == "instrument"), None)
        info = next((s for s in strip if s.get("kind") == "patch_info"), None)
        out.append(
            {
                "track_no": pl["track_no"],
                "region_name": region_name(pd.chunks[i]),
                "mseq_index": i,
                "evsq_index": j,
                "region_position": pl["position"],
                "env_id": pl["env_id"],
                "env_name": env.get("name"),
                "channel": ch,
                "channel_name": names.get(ch) if ch is not None else None,
                "patch_name": info.get("name") if info else None,
                "instrument": inst,
                "slots": strip,
            }
        )
    return out


def marker_text_set(chunk: Chunk, text: str) -> Chunk:
    """Ersetzt den Marker-Text (RTF) in einem qSxT-Chunk.

    Strukturell: u32 @0x00 und u32 @0x14 = Datenlänge (in allen gesehenen qSxT gleich
    der Chunklänge). Nicht durch ein Logic-Vergleichspaar belegt.
    """
    d = chunk.data
    r = d.find(b"{\\rtf")
    if r < 0:
        raise ProjectDataError("Kein RTF im Marker-Text")
    old_rtf = d[r:].decode("latin-1")
    last_nl = old_rtf.rstrip().rstrip("}").rfind("\n")
    head = old_rtf[: last_nl + 1]
    line = old_rtf[last_nl + 1 :].rstrip().rstrip("}")
    ctrl_words = []
    for w in line.split(" "):
        if not w.startswith("\\") or w.startswith(("\\'", "\\u")):
            break
        ctrl_words.append(w)
    ctrl = " ".join(ctrl_words)

    def _esc(ch: str) -> str:
        if ch in "{}\\":
            return "\\" + ch
        if ord(ch) < 128:
            return ch
        try:
            return "\\'" + ch.encode("cp1252").hex()
        except UnicodeEncodeError:
            return f"\\u{ord(ch)}?"

    esc = "".join(_esc(ch) for ch in text)
    new_rtf = (head + (ctrl + " " if ctrl else "") + esc + "}").encode("latin-1")
    data = bytearray(d[:r]) + new_rtf
    struct.pack_into("<I", data, 0, len(data))
    struct.pack_into("<I", data, 0x14, len(data))
    return chunk.with_data(bytes(data))


def set_tempo_event(data: bytes, index: int, bpm: float) -> bytes:
    """Setzt u32 BPM*10000 im n-ten Tempo-Event (Fortsetzungs-Record, Bytes 0..3)."""
    events = parse_events(data)
    tempos = [e for e in events if e.status == TEMPO_STATUS]
    ev = tempos[index]
    cont = bytearray(ev.records[1])
    struct.pack_into("<I", cont, 0, int(round(bpm * 10000)))
    ev.records[1] = bytes(cont)
    return serialize_events(events)
