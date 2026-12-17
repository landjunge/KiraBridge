# Logic-Projektgenerator – Benutzung

Erzeugt aus einem JSON-Plan (`kira.logicgen.plan` v1) in einem Durchlauf eine **neue**
`.logicx` für Logic Pro 12.2 (Projektformat 2512). Der Generator wählt keine Klänge:
Jede Spur nennt eine exakte Katalog-ID. Fehlt ein Preset, bricht er mit Meldung ab
(„Preset fehlt: … ; ähnliche Treffer: …“ – Vorschläge werden nie eingesetzt).
Es werden keine General-MIDI-Program-Changes geschrieben.

Aufruf (im Repo): `PYTHONPATH=src .venv/bin/python -m kirabridge.logicgen <befehl>`
In KiraBridge (MCP) dieselben Funktionen über `kirabridge.logicgen.api`.

| Befehl | Zweck |
|---|---|
| `scan [--extra-root ORDNER] [--full]` | Katalog der lokalen Logic-Library bauen; ohne `--full` nur Änderungen |
| `search TEXT [--kind cst\|patch\|exs…] [--family …]` | Katalog durchsuchen (ID, Art, Name, Familie, Pfad) |
| `samples KATALOG-ID` | tatsächlich referenzierte Sample-Dateien, fehlende als `FEHLT` |
| `export-catalog ZIEL.json` | Katalog exportieren (kopiert keine Sound Library) |
| `schema` | JSON-Schema des Planformats |
| `validate PLAN.json` | Plan prüfen; Fehler mit JSON-Pfad, z. B. `$.tracks[0].midi.regions[0].notes[2].velocity` |
| `preview PLAN.json [--json]` | Spur → Klang → Spielweise → Effekte → offene Abhängigkeiten |
| `generate PLAN.json --out NEU.logicx [--seed VORLAGE.logicx] [--dry-run] [--smf BELEG.mid] [--report BERICHT.json]` | validieren → auflösen → Vorschau → schreiben → Bericht |
| `orchestra-map ~/Music/Kira-Orchester-Instrumente.json [--out PLAN.json]` | Orchester-Zuordnung in Plan-Rumpf umsetzen (Noten ergänzt Kira) |

Exit-Codes: `0` ok, `1` Plan ungültig, `2` Preset/Sample fehlt, `3` Modul (Katalog/Writer) nicht verfügbar.
Zielpfade werden nie überschrieben; Vorlagen und Library werden nur gelesen.

## Planformat (Kurzform)

```json
{"schema": "kira.logicgen.plan", "schema_version": 1,
 "project": {"name": "…", "tempo_bpm": 90, "time_signature": [4, 4], "key": "D minor"},
 "markers": [{"bar": 1, "name": "A"}],
 "tempo_changes": [{"bar": 9, "bpm": 84}],
 "tracks": [{
   "id": "horn", "name": "Waldhorn", "role": "Hörner – Melodie",
   "instrument": {"catalog_id": "path:/Library/…/French Horn Section Legato.cst",
                  "expect_name": "French Horn Section Legato"},
   "articulation": "Legato",
   "midi": {"channel": 1, "regions": [{"start_bar": 1, "length_bars": 2, "notes": [
     {"pitch": "F3", "start": "1.1", "length": 1, "velocity": 30},
     {"pitch": 65, "start": "1.4.480", "length": "1/8", "velocity": 127}]}]},
   "effects": [{"slot": 1, "plugin": "Logic:Compressor", "bypass": false,
     "params": {"threshold_db": -24, "ratio": 4, "attack_ms": 15, "release_ms": 120,
                "makeup_db": 3}}],
   "mix": {"volume_db": -6, "pan": -12}}]}
```

- `catalog_id`: Katalog-ID oder `path:` + absoluter Pfad (`.cst`, `.patch`, `.exs`).
- `pitch`: MIDI-Zahl oder Name; `C4` = 60 (mit `"note_names": "logic"` gilt `C3` = 60 wie in Logic).
- `start`: `"Takt.Schlag[.Tick]"` relativ zur Region (1-basiert, 960 Ticks pro Viertel) oder Zahl in Vierteln.
- `length`: Viertel als Zahl oder Bruch (`"1/8"`, `"1/4."`). `velocity` 1–127.
- Statt `midi` geht `"midi_file": {"path": "phrase.mid", "track": "Name"}`.
- Eigene Zusatzfelder beginnen mit `x_` (z. B. `x_todo`, erscheint in der Vorschau unter „Offen“).
- Noten außerhalb des Spielbereichs des Katalogeintrags → Warnung.

## Bericht von `generate`

`requested` (aus dem Plan) · `written` (vom Writer in die Datei geschrieben) ·
`from_template` · `rejected` · `loaded_in_logic` und `audible` bleiben
„unbestätigt“, bis Logic die Datei geöffnet, die Klänge zurückgelesen und die
Spuren abgespielt hat. Beispiele: `examples/logicgen/acceptance-horn-clarinet.json`,
`examples/logicgen/orchestra-16.json`.
