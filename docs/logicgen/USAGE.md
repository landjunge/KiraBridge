# Logic-Projektgenerator – Benutzung

Erzeugt aus einem JSON-Plan (`kira.logicgen.plan` v1) in einem Durchlauf eine **neue**
`.logicx` für Logic Pro 12.2 (Projektformat 2512). Der Generator wählt keine Klänge:
Jede Spur nennt eine exakte Katalog-ID. Fehlt ein Preset, bricht er mit Meldung ab
(„Preset fehlt: … ; ähnliche Treffer: …“ – Vorschläge werden nie eingesetzt).
Es werden keine General-MIDI-Program-Changes geschrieben.

Aufruf (im Repo): `PYTHONPATH=src .venv/bin/python -m kirabridge.logicgen <befehl>`
In KiraBridge (MCP) dieselben Funktionen über `kirabridge.logicgen.api`.
Die Grenzen der lesenden Werkzeuge und der Projektbedienung stehen in
[Logic als KiraBridge-Modul](MODULE.md).

| Befehl | Zweck |
|---|---|
| `scan [--extra-root ORDNER] [--full]` | Katalog der lokalen Logic-Library bauen; ohne `--full` nur Änderungen |
| `search TEXT [--kind cst\|patch\|exs…] [--family …]` | Katalog durchsuchen (ID, Art, Name, Familie, Pfad) |
| `samples KATALOG-ID` | tatsächlich referenzierte Sample-Dateien, fehlende als `FEHLT` |
| `export-catalog ZIEL.json` | Katalog exportieren (kopiert keine Sound Library) |
| `knowledge [--query TEXT \| --card ID \| --index] [--user]` | Skill abrufen, Klangkarten suchen oder JSON aus Markdown ableiten |
| `schema` | JSON-Schema des Planformats |
| `validate PLAN.json` | Plan prüfen; Fehler mit JSON-Pfad, z. B. `$.tracks[0].midi.regions[0].notes[2].velocity` |
| `preview PLAN.json [--json]` | Spur → Klang → Spielweise → Effekte → offene Abhängigkeiten |
| `generate PLAN.json --out NEU.logicx [--seed VORLAGE.logicx] [--dry-run] [--smf BELEG.mid] [--report BERICHT.json]` | validieren → auflösen → Vorschau → schreiben → Bericht |
| `orchestra-map ~/Music/Kira-Orchester-Instrumente.json [--out PLAN.json]` | Orchester-Zuordnung in Plan-Rumpf umsetzen (Noten ergänzt Kira) |

Exit-Codes: `0` ok, `1` Plan ungültig, `2` Preset/Sample fehlt, `3` Modul (Katalog/Writer) nicht verfügbar.
Zielpfade werden nie überschrieben. Vorlagen und Library werden nur gelesen.
Beim konkreten Generatorlauf ist eine von Logic 12.2 gespeicherte Vorlage (`--seed`,
im MCP-Werkzeug `seed`) erforderlich. Sie enthält eine MIDI-Region mit Noten je
verlangter Instrumentenspur, dieselben Regionsstarts und die geplanten Effekte bereits
in den richtigen Slots. Verwende eine separate Vorlage mit genau den
MIDI-Regionen der geplanten Spuren. Der Generator übernimmt die Kanalzüge.
`length_bars` begrenzt den geplanten Inhalt. Der Logic-Projektendmarker und
die globale Tonart stammen aus der Vorlage.
Kann er einen Auftragspunkt nicht umsetzen, veröffentlicht er das Projekt nicht.
Die Vorschau prüft Plan und Katalog. Die Vorlage prüft der konkrete Generatorlauf.

## Klangwissen und Tastenkombinationen

Ein neuer Agent findet den mitgelieferten Skill über `logic_knowledge` im
MCP-Katalog oder im Lese-Batch. Ohne Argumente kommt ein kurzer Einstieg zu
Komposition, Mixing und Mastering; `full=true` lädt bei Bedarf den vollständigen
Skill und die Gesamtübersicht. `query` sucht nach einem Klangziel oder Symptom,
`card_id` lädt genau eine vollständige Karte. `verification` trennt
`documentation`, `logic_control` und `listening`. Dokumentation allein bestätigt
weder Steuerbarkeit noch Hörprobe; `status` enthält den Kontext im Klartext.
`python -m kirabridge.logicgen knowledge --index` schreibt den aktuell
aus Markdown abgeleiteten Index als JSON auf die Standardausgabe.

Eigene Karten liegen unter `KiraBridge/data/logicgen/cards/` in der aktiven
Family-Installation oder unter `~/.local/share/kirabridge/logicgen/cards/` im
Altlayout. Verwende dieselben Markdown-Überschriften wie in einer mitgelieferten
Karte. Die Datei heißt wie die ID. Lokal bezieht `--user` diese Karten mit IDs
wie `user:meine-karte` ein. Die Paketdateien und der MCP-Katalog enthalten die
mitgelieferten Karten.

Der Skill beschreibt, wie Kira aktive Logic-Shortcuts aus einem Menü oder dem
Tastaturbefehle-Fenster ermittelt und bestätigte Kombinationen über den
freigegebenen Tastaturweg auslöst. Eigene Tastaturbefehle gehören in ein
Logic-Tastaturbefehlset.

## Planformat (Kurzform)

```json
{"schema": "kira.logicgen.plan", "schema_version": 1,
 "project": {"name": "…", "tempo_bpm": 90, "time_signature": [4, 4]},
 "markers": [{"bar": 1, "name": "A"}],
 "tracks": [{
   "id": "horn", "name": "French Horn Section Legato", "role": "Hörner – Melodie",
   "instrument": {"catalog_id": "cst:instrument/orchestral/brass/french-horn-section-legato",
                  "expect_name": "French Horn Section Legato"},
   "articulation": "Legato",
   "midi": {"channel": 1, "regions": [{"start_bar": 1, "length_bars": 2, "notes": [
     {"pitch": "F3", "start": "1.1", "length": 1, "velocity": 30},
     {"pitch": 65, "start": "1.4.480", "length": "1/8", "velocity": 127}]}]},
   "effects": [{"slot": 1, "plugin": "Logic:Compressor", "bypass": false,
     "params": {"threshold_db": -24, "ratio": 4, "attack_ms": 15, "makeup_db": 3}}]}]}
```

- `catalog_id`: Katalog-ID oder `path:` + absoluter Pfad (`.cst`, `.patch`, `.exs`).
- `pitch`: MIDI-Zahl oder Name; `C4` = 60 (mit `"note_names": "logic"` gilt `C3` = 60 wie in Logic).
- `start`: `"Takt.Schlag[.Tick]"` relativ zur Region (1-basiert, 960 Ticks pro Viertel) oder Zahl in Vierteln.
- `length`: Viertel als Zahl oder Bruch (`"1/8"`, `"1/4."`). `velocity` 1–127.
- Statt `midi` geht `"midi_file": {"path": "phrase.mid", "track": "Name"}`.
  Über MCP braucht die MIDI-Datei einen absoluten Pfad in einem freigegebenen
  Lesebereich. Die Vorlage braucht ebenfalls Lesefreigabe.
- Eigene Zusatzfelder beginnen mit `x_` (z. B. `x_todo`, erscheint in der Vorschau unter „Offen“).
- Noten außerhalb des Spielbereichs des Katalogeintrags → Warnung.

## Bericht von `generate`

`requested` (aus dem Plan) · `written` (vom Writer in die Datei geschrieben) ·
`from_template` · `rejected` · `loaded_in_logic` und `audible` bleiben
„unbestätigt“, bis Logic die Datei geöffnet, die Klänge zurückgelesen und die
Spuren abgespielt hat. Beispiele: `examples/logicgen/acceptance-horn-clarinet.json`,
`examples/logicgen/orchestra-16.json`.

## Abnahme mit Logic Pro 12.2

Der Horn/Klarinetten-Plan wurde aus einer separat in Logic gespeicherten
Vorlage erzeugt und als neues Projekt erneut geöffnet. Der Katalog hat für
die beiden Sampler-Instrumente alle referenzierten Samples aufgelöst.
Die Datei enthält sechs Horn- und sieben Klarinettennoten bei 90 BPM.
In Logic waren beide MIDI-Regionen, beide Sampler und der Compressor am
Horn sichtbar. Bei der Wiedergabe zeigten beide Spuren und Stereo Out Pegel.

Logic zeigte −24 dB Threshold, 15 ms Attack und +3 dB Make Up. Für
den Dateiwert 4,0 zeigte die Steuerungsansicht 3,9:1 an. Die exakte
Anzeigezuordnung für Ratio und die Hörabnahme sind offen. Die 16-Spur-Datei
ist ein Arbeitsplan. Deren Vorlage, der vollständige Effektaufbau und die
Live-Abnahme stehen aus.
