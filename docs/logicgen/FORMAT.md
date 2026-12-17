# Logic Pro 12.2 – ProjectData, Kanalzüge, Plug-in-Zustände (Projektformat 2512)

Stand 17.12.2026, Team „Format“. Quellen: `Orchester-Dateitest 2512.logicx` (Kopie;
`Alternatives/000/ProjectData` 1 194 050 B und `Project File Backups/00/ProjectData`
1 194 038 B), weitere 12.2-Projekte in `~/Music/Logic` (nur gelesen: Kira-test,
kira-style, Projekt 13/14), Library-`.cst`, `Toy Celesta.patch/#Root.cst`,
`Plug-In Settings/Compressor/#default.pst`,
`Logic Pro.app/Contents/Resources/ControlsViewParameters.plist`. Zum Abgleich wurde die
öffentliche Beschreibung von [jonkubis/LogicProFormatWriter](https://github.com/jonkubis/LogicProFormatWriter)
(`PROJECTDATA_FORMAT.md`, ohne angegebene Lizenz, kein Code übernommen) gelesen. Wo sie
abweicht, steht das unten.

Code: `src/kirabridge/logicgen/projectdata.py`, `cst.py`, `writer.py`.
Tests: `tests/logicgen/test_projectdata.py`, `test_cst.py`, `test_writer.py`.

Evidenzstufen: **belegt** = durch Logic-gespeicherte Dateien eindeutig nachgewiesen
(Vergleichspaar oder mehrere unabhängige Dateien); **strukturell** = Kodierung belegt,
aber nie in Logic geöffnet *nach unserer Änderung*; **vermutet** = Hypothese.

## 1. Belegt

### 1.1 Datei und Chunks
* Dateikopf 24 B: `23 47 c0 ab`, Bytes 4..15 werden verbatim übernommen, `u64 LE` @0x10 =
  Dateigröße − 24.
* Danach eine **flache** Chunkfolge bis Dateiende (837 Chunks im Orchesterprojekt, kein Baum).
  Kopf 36 B: Tag rückwärts (4) · u16 Klasse @4 · u16 Liste @6 · 0 @8 · u32 Objekt-ID @10 ·
  u32 Ref A @14 · u32 Ref B @18 · `02 00 00 00 02 00` @22 · u64 Länge @28.
  Im Patch-`#Root.cst` steht @22 `02 00 00 00 01 00` (Byte 26 = Formatstand).
* Keine Prüfsummen, keine absoluten Offsets: `parse → serialize` ist bytegleich (Test), und
  eine Größenänderung verlangt nur Chunk-Länge + Datei-Länge.

### 1.2 Vergleichspaar (Backup → aktuell)
Chunkweise ausgerichtet: beide Dateien haben 837 Chunks mit gleichen Tags. Die 210 533
abweichenden Bytes eines naiven Vergleichs sind die Verschiebung um 12 B ab Chunk 602.
Tatsächliche Unterschiede:

| Chunk | Inhalt | Unterschied |
|---|---|---|
| 673 `qSvE` („Klavier - Motiv“) | Note 1 | **1 Byte: Velocity @0x3b 0x2b→0x5a (43→90)** – die gezielte Änderung |
| 602 `qeSM` (Ordner) | Name | „Ohne Namen 22“ → „Wo das Licht noch trägt“: u16-Länge @0x10, Name in **NFD**, auf gerade Länge aufgefüllt; Chunk +12 B; dazu einzelne Flags im selben Chunk |
| Dateikopf | Länge @0x10 | +12 |
| 0 `gnoS` | 46 Bytes | Song-Zustand (Zeitstempel/Ansicht, nicht ausgewertet) |
| 85…209 `OCuA` | @0x55/@0x77 (=gleicher Wert), @0x59 | Kanalzug-Werte von Logic geändert (90→87 usw.; 64→72) – nicht Teil der Velocity-Änderung |
| 105, 150, 158, 214 `UCuA` | einzelne Bytes | Plug-in-Zustände von Logic neu gespeichert |
| 480 `OCuA` Master, 525…591 `ivnE`/`vEuA` | wenige Bytes | Environment/Automation-Zustand |
| 609 `karT`, 621 `qSvE` @0x1ef | 1–3 Bytes | Spur-/Regions-Auswahlflags (0→0x80) |

**Regel (belegt):** Velocity, Tonhöhe, Position, Länge ändern = nur die Bytes im Event;
keine Zähler/Prüfsummen. Noten hinzufügen/entfernen = Eventdaten neu bauen
(32·N + 16 B), Chunk-Länge und Dateilänge anpassen (**strukturell**; das Öffnen nach
Notenanzahl-Änderung ist noch nicht in Logic nachgewiesen). Die übrigen Paar-Unterschiede
sind weitere Speicherungen durch Logic, nicht Folge der Velocity-Änderung.

### 1.3 Events (`qSvE` = EvSq), 16-Byte-Records
* Kopf-Record: [0] Status, [4:8] u32 Position; Byte 7 < 0x80.
  Fortsetzungs-Records: Byte 7 mit Bit 7 (0x80/0x88/0x89/0x8a); Byte 0 ist nicht immer 0.
* Endmarke `f1 00 00 00 ff ff ff 3f 00…`.
* **Note** (2 Records): `90|Kanal`, Pos, [10] Feinvelocity 0, [11] Velocity, [12] Tonhöhe,
  [15] = 0x01 (in 12.2 bei **allen** Noten; jonkubis beschreibt 0x81 für die letzte Note –
  in 12.2 nicht so); Fortsetzung [7]=0x89, [12:16] u32 Länge.
* PPQ 960. Notenpositionen regionsrelativ mit Ursprung **38400 (0x9600)**; Region-Platzierung
  (Event 0x20, 5 Records) mit Ursprung **34560** = Takt 1. Belegt: alle 16 Regionen liegen bei
  34560, erste Noten bei 38400; Tempo-/Markerwechsel bei 38400 + k·3840.
* **Region-Platzierung 0x20**: Rec 1 [0:4] Environment-Objekt-ID, [4:6] Spurnummer;
  Rec 2 [0:4] Objekt-ID der Region (`qeSM`).
* **Tempo** (Liste 3): Event 0x60, Fortsetzung [0:4] u32 BPM·10000, [8:12] Zeit-Cache
  (Einheit 1/2000 s seit Start: 192 Viertel bei 68.7731 BPM = 335 015). Kopien des Tempos im
  `gnoS` bei Payload 0x6e/0x72/0xc6/0x382 (Einzeltempo-Projekte: alle vier gleich).
* **Taktart** (Liste 1): Event 0x30 (`02 04` = 2^2/4), Tonart 0x32 (0x16 = 22 =
  `SignatureKey` in MetaData).
* **Marker** (Liste 0x16, Objekt 4): Event 0x12, Fortsetzung [0:4] = Objekt-ID des Texts;
  Text in `qSxT` (TxSq) als RTF, u32-Größe @0 und @0x14.

### 1.4 Regionen (`qeSM` = MSeq)
u16 Namenslänge @0x10, UTF-8-NFD-Name @0x12 (gerade aufgefüllt). **Regionslänge** u32 an
`0x12 + gerade(n) + 0x3c` (belegt an 5 Regionen: auf ganze Takte gerundetes Notenende).

### 1.5 Spur → Kanalzug
`karT` (Liste 0x17) Payload @8 = Environment-ID; `ivnE` (Liste 0x14): Name-Länge @0x9e, Name
@0xa0, danach u32 = OCuA-Kanalindex + 1; die UUID am Ende von `ivnE` = UUID in `OCuA` @0xf1.
Belegt an allen 16 Spuren (Studio Grand → Inst 1/OCuA 7 … Classic Pad → Inst 16/OCuA 22).

### 1.6 Kanalzüge (`OCuA`) und Plug-in-Zustände (`UCuA`)
* OCuA (Klasse 7, Liste 0x0e): Ref A = Kanalindex, Name @0x3c (" Inst 1").
* UCuA (Klasse 5): Ref A = Kanal, **Ref B = Slot**: 2 Instrument, 3… Audio-Effekte in
  Reihenfolge, 0x10 MIDI-FX (Scripter), 0x11 Patch-Info (Name @0x10, Kategorie @0x50),
  0x12…0x15 NSKeyedArchiver-bplists (unverändert mitgeführt).
* Plug-in-Record: u16 Art @4 (1 Plug-in, 5 Patch-Info), u16 relativer Slot @6, Version
  0x1235 @0x0a, Preset-Name @0x0e (`#Custom#`), Plug-in-Name @0x78, 4CC @0x84 (`GAME`, `MELC`),
  Kennung @0x8c (`1MAS` bzw. interne ID 0x9a = Compressor), **u32 Blobgröße @0x98**.
  Blob: u32 Größe (inkl.), u32 Version, u32 Anzahl, 8 B Kennung (`GAMETSPP`, `MELCPMAS`,
  `MELCTSPP`), dann Inhalt; liegt meist bei 0xac, bei manchen Records (700-B-Compressor)
  weiter hinten; im Projekt folgen 16 B UUID + 4 B.
* Sampler-Blob: `MELCPMAS1MAS` + `.exs`-Dateiname (Drum Kit Designer: `MELCPMASLMNA`).
* **Patch-#Root.cst = Projekt-Blob:** Toy Celesta – Sampler- und Compressor-Blob
  byte-gleich (Test). Unterschiede nur: Chunk-Klasse 2↔5, Kopfbyte 26, Record @0
  (0x108↔0x1a8), @0x4c, @0x74, @0x92/@0x96, +20 B UUID im Projekt.

### 1.7 Logic Compressor
`.pst` und Projekt-Blob haben dasselbe Layout: Kennung `GAMETSPP`, interne ID 0x9a, dann
float32-LE-Werte ab Blob-Offset 0x18; Wert[0] = 0, **Parameter-ID k bei Wert[k+1]**.
IDs 0 Threshold, 1 Ratio, 2 Attack, 4 Gain laut `ControlsViewParameters.plist`. Werte laut
`#default.pst`: −20 dB, 2.1, 15 ms, (ID 3) 51, 0 dB, (ID 5) 0.7.

### 1.8 Kanalzug-Dateien (.cst)
* Record-Format (Library-.cst 2011, Version 0x1234): Kopf 0x9c, Records `u32 Größe, u16 Art,
  u16 Index`; Art 5 Patch-Info, Art 1 Plug-in (Index 0 Instrument), 0xffff Ende.
  `French Horn Section Legato.cst` → EXS24 mit **French Horns Legato.exs**, Channel EQ,
  Space Designer (1.7s_Medium Sweet.SDIR). `Clarinet Legato.cst` → Clarinet Solo Legato.exs.
* Chunk-Format (`.patch/#Root.cst`): OCuA + UCuA-Slots 2…, Patch-Info Slot 10, bplists 11–14.

## 2. Vermutet / offen
* Compressor ID 3 = Release, ID 5 = Knee, Circuit Type – Lage nicht belegt; Writer schreibt
  sie **nicht**.
* Bypass-Bit eines Plug-ins, Kanal-Lautstärke (OCuA @0x55/0x77 = 90 bei 0 dB?) und Pan
  (@0x59, 64 = Mitte?) – nicht belegt, Writer lehnt ab.
* Tempo-Zeitcache beim ersten Event (Orchester 0, Kira-test 7 200 000): Bedeutung offen.
* UCuA-Felder @0x4c/@0x74/@0x92/@0x96 und die Projekt-UUIDs: Bedeutung offen; deshalb ist der
  Instrument-Transfer aus Patches nur **experimentell**.
* Legacy-.cst (0x1234, EXS24): Logic wandelt beim Laden um; die Umwandlung in einen
  12.2-UCuA-Record ist nicht belegt → abgelehnt.
* Spuren anlegen/löschen, Spurnamen (`ivnE`-Name), Marker neu anlegen: nicht belegt
  (jonkubis nennt dafür u. a. `gnoS`-Zähler, `MneG`-Spurliste, Arrange-Höhe und
  `NumberOfTracks`; für 12.2 nicht nachgeprüft).

## 3. Writer-Regeln (aus den Befunden)
1. Seed muss mit Logic 12.2 gespeichert sein; erstes Tempo bei 38400.
2. Instrument nur aus dem Seed: Zuordnung, wenn `.exs` im Seed-Sampler-Blob oder
   Patch-Name gleich ist; sonst Ablehnung mit Liste der Seed-Kanalzüge (kein Ersatz).
3. Noten: Eventliste neu (nur Noten, Endmarke), Regionslänge auf Takte gerundet.
4. Regionsname wie Logic (NFD, gerade aufgefüllt).
5. Compressor nur, wenn der Seed-Slot bereits einen Compressor enthält; nur belegte IDs.
6. Tempo: Event + 4 Song-Kopien; weitere Tempo-Events des Seeds entfernt.
7. Marker: vorhandene Seed-Marker wiederverwenden (Position + RTF-Text), überzählige
   Marker-Events entfernen.
8. Nicht verwendete Seed-Spuren: Noten/CC/Programmwechsel entfernt (Spur bleibt).
9. Neues Bundle ohne Undo, Autosave, Backups und WindowImage; Ziel darf nicht existieren.
10. Rücklesen (`read_back`) der fertigen Datei; Noten werden gegen den Plan verglichen.

## 4. Benötigte Vergleichsdateien aus Logic (priorisiert)
Jeweils: neues Projekt in Logic 12.2, „Speichern unter“ mit dem angegebenen Namen, danach
**nur** die genannte Änderung, erneut speichern als zweite Datei. Kein Autosave-Zwischenstand.

* **V1 Seed Horn/Klarinette (Abnahme-Voraussetzung):** Leeres Projekt, 2 Software-
  Instrument-Spuren. Spur 1: Kanalzug „French Horn Section Legato“ laden, Spur 2:
  „Clarinet Legato“. Auf Spur 1 Slot 1 *Logic Compressor* (Standard) einfügen. Je Spur eine
  leere MIDI-Region Takt 1–4 (Bleistift), einen Marker bei Takt 1 anlegen. Speichern als
  `Seed-Horn-Klarinette.logicx`. Danach kann der Writer die Abnahme ohne experimentelle Pfade
  schreiben (Instrument „aus Vorlage übernommen“).
* **V2 Compressor-Parameter:** Kopie von V1; im Compressor *nur* Release auf 120 ms →
  `V2a-release.logicx`; aus V1 *nur* Knee auf 1.0 → `V2b-knee.logicx`; aus V1 *nur*
  Circuit Type „Vintage VCA“ → `V2c-circuit.logicx`. Belegt Release/Knee/Circuit-IDs.
* **V3 Bypass:** aus V1 nur den Compressor auf Bypass → `V3-bypass.logicx`.
* **V4 Mix:** aus V1 nur Lautstärke Spur 1 auf −6.0 dB → `V4a-vol.logicx`; aus V1 nur Pan
  Spur 1 auf −12 → `V4b-pan.logicx`.
* **V5 Spurname:** aus V1 nur Spur 1 in „Waldhorn“ umbenennen → `V5-name.logicx`.
* **V6 Instrumentwechsel:** aus V1 auf Spur 2 statt Clarinet den Patch „Toy Celesta“ laden →
  `V6-patch.logicx` (prüft den experimentellen Patch-Transfer: welche Felder Logic in
  UCuA/ivnE/MetaData setzt).
* **V7 Tempo/Marker anlegen:** aus V1 nur Tempo 90 → `V7a-tempo.logicx`; aus V1 nur zweiten
  Marker bei Takt 3 → `V7b-marker.logicx`.
* **V8 Spur hinzufügen:** aus V1 eine dritte Software-Instrument-Spur (leer) →
  `V8-track.logicx` (Zähler für Spuranlage).
* **Gegenprobe Writer-Ausgabe:** Die erzeugte Datei
  `/private/tmp/claude-501/s/641097866058/scratchpad/format/out/Format-Test Celli Celesta.logicx`
  in Logic öffnen: Notenanzahl (Celli 2, Celesta 1), Velocities 20/110/64, Tempo 96,
  Marker „Anfang“/„Mitte ä“, Compressor Celli −24 dB/4:1/12 ms/+3 dB, Abspielen hörbar.
  Erst danach gelten „strukturell“-Einträge als belegt.
