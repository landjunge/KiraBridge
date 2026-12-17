# Bedienkatalog der eingebauten Logic-Plug-ins

Stand: Logic Pro 12.2 (Build 6644), Intel-Mac, deutsche Oberfläche. Der Katalog
liefert Fakten über Instrumente, MIDI-Effekte und Audioeffekte von Apple. Er
trifft keine Klangentscheidungen: Kira wählt Plug-ins und Werte selbst, der
Katalog prüft nur Namen, Einheiten, Bereiche und Auswahlwerte.

Drittanbieter-Plug-ins und externe Ordner sind ausgeschlossen (kommt später).

## Dateien

| Datei | Inhalt |
|---|---|
| `src/kirabridge/logicgen/plugin_controls.py` | API für KiraBridge/MCP und CLI |
| `src/kirabridge/logicgen/data/plugins/index.json` | Kurzliste aller Plug-ins |
| `src/kirabridge/logicgen/data/plugins/<slug>.json` | Kopf und Bedienelemente je Plug-in (ein Element pro Zeile) |
| `src/kirabridge/logicgen/data/plugins/curated.json` | gepflegte Quelle: Art, Kategorie, Menüpfad, Handbuch-URLs, eigene Kurzbeschreibungen, Einheiten und Auswahlwerte der Tiefen-Plug-ins |
| `scripts/logicgen_build_plugin_controls.py` | erzeugt `index.json` und die Plug-in-Dateien neu |
| `tests/logicgen/test_plugin_controls.py` | Daten, API und Generator |

Neu erzeugen (liest nur, schreibt nur in den Datenordner):

```
python scripts/logicgen_build_plugin_controls.py          # schreiben
python scripts/logicgen_build_plugin_controls.py --check  # Abweichung → Exitcode 1
```

## Methode und Quellen

Installierter Stand, nur gelesen:

1. `Logic Pro.app/Contents/Resources/Plug-In Settings/<Plug-in>/CSParameterOrder.plist`
   (und `CSParameterOrderGB.plist`, `ControlsViewParameters.plist`): Einträge
   `"<ID> <Name>"` liefern Parameter-ID und englischen Parameternamen.
   `!Name$Label` ist ein Smart-Control-Kurzname, `-1` ein Platzhalter.
2. `Resources/{de,en}.lproj/QuickHelp.plist`: Schlüssel
   `<Plug-in-Nr>_<Variante>_<N>` mit Titel und Hilfetext je Bedienelement.
   Belegt an Compressor, Gain und Arpeggiator: **N = Parameter-ID + 1**.
   Gespeichert werden nur Schlüssel und Titel; den Hilfetext liest
   `get_control` zur Laufzeit aus der installierten App.
   QuickHelp nummeriert auch Anzeigen; Einträge nur aus QuickHelp gelten deshalb
   als `unverified`, bis Handbuch oder Live-Prüfung sie bestätigen.
3. `Frameworks/MAContentTagging.framework/.../DefaultPluginMapping.plist`:
   interne Plug-in-Nummer `EMAG|<Nr>|<Variante>` (z. B. Compressor 154,
   Pedale 273 mit Variante, Echo 147/33).
4. Werkspresets `*.pst` aus der App und aus
   `/Library/Application Support/Logic/Plug-In Settings/<Plug-in>/`
   (gleiche Dateien nur einmal gezählt): Standardwert aus `#default.pst`,
   beobachteter Wertebereich und – bei höchstens acht verschiedenen Werten –
   die vorkommenden Codes.

Dokumentiert: Apple-Handbuch „Logic Pro Benutzerhandbuch für den Mac“,
Version 12.2, deutsch (`https://support.apple.com/de-de/guide/logicpro/<id>/12.2/mac/15.6`).
Die früheren Einzelhandbücher für Instrumente und Effekte sind in diesem
Handbuch aufgegangen. Kategorien, Menüpfade und Seiten-URLs stammen aus dessen
Inhaltsverzeichnis; die Funktionsbeschreibungen der Tiefen-Plug-ins sind eigene
Kurzfassungen. Apple-Texte werden nicht im Repository gespeichert.

Das Handbuch nennt für fast keinen Regler Zahlengrenzen. Bereichsangaben im
Katalog tragen deshalb immer ihre Grundlage (`range.basis`):

* `dokumentiert …` – Zahl steht im Handbuch (z. B. Arpeggiator Note Length 1–150 %),
* `logisch zwingend …` – folgt aus Einheit oder Definition (Ratio ≥ 1, Zeit ≥ 0),
* sonst nur `observed` aus den Werkspresets (kein Grenzwert, nur Belegung).

## Statusmodell

Jedes Bedienelement hat getrennte Ebenen:

| Feld | Werte | Bedeutung |
|---|---|---|
| `documented` | `ja` (+ URL), `nicht abgeglichen`, `nein` | Handbuch beschreibt den Regler; `nicht abgeglichen` = Handbuchseite vorhanden, Regler nicht einzeln zugeordnet |
| `installed` | `ja`/`nein` + `evidence` | in App-Ressourcen belegt (CSParameterOrder-Liste, QuickHelp-Schlüssel, Anzahl .pst-Werte) |
| `kirabridge.readable` | `ja`, `nein`, `unbekannt – live zu prüfen` | KiraBridge kann den aktuellen Wert in Logic lesen |
| `kirabridge.settable` | dito | KiraBridge kann den Wert setzen |
| `kirabridge.confirmable` | dito | KiraBridge kann den gesetzten Wert danach zurücklesen und bestätigen |
| `status` | `ok`, `unverified`, `missing`, `display` | `ok` = Parameter-ID und Name belegt; `unverified` = ID ohne gesicherten Namen/Bedeutung; `missing` = dokumentiert, aber ohne Parameter-ID (nicht über Parameter steuerbar); `display` = reine Anzeige |

`ja` bei `kirabridge` ist nur mit Live-Beleg zulässig (Feld
`kirabridge_evidence`, Test erzwingt das). Derzeit steht überall
`unbekannt – live zu prüfen`, außer bei reinen Anzeigen (`settable`/`confirmable`
= `nein`, weil es nichts einzustellen gibt). Werte, die für alle Elemente eines
Plug-ins gleich sind, stehen einmal in `control_defaults`.

Auswahlwerte haben `choices.options[].value` (interner Code oder `null`) und
`choices.code_status`, das sagt, ob die Codes belegt, aus Presetnamen
abgeleitet oder nur in Handbuchreihenfolge angenommen sind.

## API (`kirabridge.logicgen.plugin_controls`)

Alle Antworten JSON-serialisierbar und ≤ 20 KB; längere Listen seitenweise
(`offset`, `next_offset`).

* `list_plugins(kind=None, query="", offset=0, limit=50)` – `kind` ∈
  `instrument`, `midi_fx`, `audio_fx`; `query` durchsucht Namen, Kategorie,
  Menüpfad und Reglernamen (`matched_controls`).
* `get_plugin(plugin_id, offset=0, limit=60)` – Kopf (Menüpfad, Formate,
  Belege, Wertekodierung, Handbuch-URLs) plus Seite der Bedienelemente in
  Kurzform; `kirabridge` als `???`/`j`/`n` für lesen/setzen/bestätigen.
* `get_control(plugin_id, control, include_help=True)` – alle Angaben zu einem
  Element; `control` als Schlüssel (`threshold_db`), Name EN/DE,
  CSParameterOrder-Name, `param:<ID>` oder eindeutiger Präfix (`attack`).
  Mehrdeutige Namen (Compressor „Gain“) liefern `candidates`.
* `validate_settings(plugin_id, params)` → `{ok, errors, warnings, normalized}`.
  Fehler: unbekanntes Plug-in oder Element, `missing`/`display`, falscher Typ,
  unbekannter Auswahlwert oder Code, falsche Einheit (`{"value": 10, "unit": "ms"}`),
  Verletzung dokumentierter oder logisch zwingender Grenzen. Warnungen: Codes
  nur abgeleitet/angenommen, Wert außerhalb der Werkspresets, unbenannte
  Parameter und der fehlende Live-Beleg fürs Setzen. `normalized` enthält je
  Element `param_id` und Wert (Auswahl als Code).

`plugin_id` = `"logic:"` + englischer Name klein, Sonderzeichen → `-`
(`logic:compressor`, `logic:channel-eq`, `logic:rawk-distortion`, `logic:io`).
Akzeptiert werden auch `Logic:Compressor` (Plan-Schreibweise), `Compressor`
und der deutsche Name.

## Umfang

193 Plug-ins: 132 Audioeffekte (82 aktuelle, 35 Pedalboard-Pedale ohne eigenen
Insert-Eintrag, 15 ältere), 52 Instrumente (26 aktuelle inkl. Utility, 26 ältere
wie EXS24, Ultrabeat und GarageBand-Instrumente), 9 MIDI-Effekte.
5 137 Bedienelemente: 4 248 `ok`, 885 `unverified`, 2 `missing`, 2 `display`.

Ohne installierten Beleg (nur Handbuch): Auto Sampler, Drum Machine Designer,
External Instrument, I/O, Surround MultiMeter. Ohne Handbuchseite (nur
installiert): EXS24, Loopback, Playback, Surround Balancer, Surround Panner.
Ohne Parameterliste (16, keine CSParameterOrder/QuickHelp-Einträge): Scripter,
Studio Piano, Tuner, Correlation Meter, Down Mixer, I/O, Auto Sampler, Drum
Machine Designer, External Instrument, Surround MultiMeter, Loopback, Playback
sowie die älteren Bass Amp, DJ EQ, Guitar Amp Pro, Silver EQ.

## Wertekodierung (.pst)

Belegt an Compressor (`#default.pst`, 140 Byte) und Channel EQ:

* Kopf: `0x00` Länge, `0x04` Versions-/Variantenfeld (bei Pedalen und
  Varianten oberes Byte = Variante), `0x08` Anzahl, `0x0C` `GAMETSPP`
  (little-endian) oder `EMAGPPST` (big-endian, ältere Presets), `0x14`
  Plug-in-Nummer.
* Ab `0x18` float32; `0x18` ist ein Kopfwert, **Parameter-ID k liegt bei
  `0x1C + 4·k`**.
* Werte physikalisch (dB, ms, Hz, %, Menü-/Schalterindex), nicht 0–1-normalisiert.
* Sampler, Quick Sampler, EXS24 und Teile von EVOC/Vintage-EQ nutzen andere
  Formate (`MELC…PMAS`, `GAMEPMAS`, `GAMEOMUM`) – nicht abgeleitet.

Compressor (`#default.pst` und `06 Compressor By Type/Classic Drums.pst`):

| ID | Offset | Schlüssel | Einheit | #default | Classic Drums | Presets min…max | Status |
|---|---|---|---|---|---|---|---|
| 0 | 0x1C | `threshold_db` | dB | -20.0 | -23.0 | -40.0…-5.5 | ok |
| 1 | 0x20 | `ratio` | :1 | 2.1 | 5.2 | 1.4…30.0 | ok |
| 2 | 0x24 | `attack_ms` | ms | 15.0 | 10.0 | 1.0…200.0 | ok |
| 3 | 0x28 | `release_ms` | ms | 51.0 | 48.0 | 5.0…1400.0 | ok |
| 4 | 0x2C | `makeup_db` (CS „Gain“) | dB | 0.0 | 3.5 | -7.5…19.0 | ok |
| 5 | 0x30 | `knee` | – | 0.7 | 0.7 | 0.0…1.0 | ok |
| 6 | 0x34 | `peak_rms` | Code | 1 | 1 | 0…1 | ok |
| 7 | 0x38 | `auto_gain` | Code | 2 | 2 | 0…2 | ok |
| 8 | 0x3C | `distortion` (Output Distortion) | Code | 0 | 2 | 0…3 | ok |
| 9 | 0x40 | `circuit_type` | Code | 0 | 8 | 0,1,2,4,5,6,8 | ok |
| 10 | 0x44 | `sidechain_detection` | Code | 0 | 0 | 0 | ok |
| 11 | 0x48 | `limiter_threshold_db` | dB | 0.0 | 0.0 | -2.9…0.0 | ok |
| 12 | 0x4C | `limiter` | 0/1 | 0 | 0 | 0…1 | ok |
| 13 | 0x50 | `auto_release` | 0/1 | 1 | 1 | 0…1 | ok |
| 14 | 0x54 | `param_14` | ? | 0 | 0 | 0 | unverified |
| 15 | 0x58 | `sidechain_filter` (Activity) | Code | 0 | 0 | 0 | ok |
| 16 | 0x5C | `sidechain_filter_mode` | Code | 0 | 0 | 0…2 | ok |
| 17 | 0x60 | `sidechain_freq_hz` | Hz | 7040 | 7040 | 16.35…7040 | ok |
| 18 | 0x64 | `sidechain_q` | – | 1.0 | 1.0 | 1…5 | ok |
| 19 | 0x68 | `sidechain_gain` | ? | 0.0 | 0.0 | 0…1 | ok |
| 20–23 | 0x6C–0x78 | `param_20` … `param_23` | ? | 0/0/1/0 | 0/0/1/0 | – | unverified |
| 24 | 0x7C | `mix_pct` | % | 100 | 100 | 50…100 | ok |
| 25 | 0x80 | `param_25` | ? | 0.0 | 0.0 | 0…4 | unverified |
| 26 | 0x84 | `input_gain_db` | dB | 0.0 | 0.0 | 0 | ok (nur QuickHelp) |
| 27 | 0x88 | `output_gain_db` | dB | 0.0 | – | -16.5…0 | ok (nur QuickHelp) |

Circuit-Type-Codes aus Presetnamen abgeleitet: 0 Platinum Digital, 1 Studio VCA
(„Type R“), 2 Studio FET („Type U“), 4 Vintage VCA, 5 Vintage FET, 6 Vintage Opto,
8 Classic VCA; 3 und 7 kommen nicht vor.

## Tiefe der Abnahme-Plug-ins

| Plug-in | Elemente | ok / unverified / missing / display | kuratiert |
|---|---|---|---|
| Compressor | 31 | 22 / 6 / 1 / 2 | Funktion, Einheit, Auswahlwerte, Abhängigkeiten, Sidechain-Quelle als `missing` |
| Sampler | 301 | 300 / 0 / 1 / 0 | Hauptparameter (Stimmung, Filter 1, Volume/Pan, Amp-Hüllkurve); Instrument laden als `missing` (kein Parameter, Laden über Patch/Settings) |
| Arpeggiator (MIDI-Effekt) | 47 | 43 / 4 / 0 / 0 | Play, Latch, Rate, Note Order (Codes 0–5 über QuickHelp-Reihenfolge), Variation, Octave Range, Note Length 1–150 %, Swing, Velocity |
| Channel EQ | 49 | 44 / 5 / 0 / 0 | 8 Bänder (an/Frequenz/Gain bzw. Slope/Q), Master Gain, Analyzer, Q-Couple, HQ und Processing (IDs nur aus QuickHelp) |
| ChromaVerb | 60 | 59 / 1 / 0 / 0 | Dry/Wet, Room Type (14 Typen, Codes offen), Predelay, Decay, Attack, Size, Density, Distance, Freeze |
| Gain | 6 | 6 / 0 / 0 / 0 | Gain dB, Balance, Phase L/R, Swap, Mono; Formate Mono, Mono→Stereo, Stereo |

Arpeggiator wurde als MIDI-Effekt gewählt: CSParameterOrder mit 43 Einträgen,
QuickHelp mit Auswahlreihenfolge, 83 Werkspresets und Zahlengrenzen im Handbuch.

## Live zu prüfen (Koordinator, Testprojekt)

Allgemein:

1. Menütexte in der deutschen Oberfläche: Das Handbuch (DE) schreibt
   „Dynamics“ > „Compressor“ und „Utility“ > „Gain“; `Localizable.strings`
   übersetzt „Dynamics“→„Dynamik“, „Reverb“→„Hall“, „Pitch“→„Tonhöhe“. Welche
   Texte das Insert-Menü wirklich zeigt, ist offen (`menu_path_de` = `null`).
2. Formate je Plug-in (Mono, Stereo, Mono→Stereo, Dual-Mono) – nur für Gain
   und Sampler dokumentiert.
3. Ob `logic_editor` (AXSlider) die Regler eines Plug-in-Fensters überhaupt
   sieht oder ob die Steuerelemente-Ansicht („Steuerungen“ statt eigener
   Grafik) nötig ist.
4. Pedal-Zuordnung zu Pedalgruppen und ob Pedale einzeln einsetzbar sind.

Compressor:

1. Threshold, Ratio, Attack, Release lesen, setzen, zurücklesen; Anzeige-
   einheiten (dB, :1, ms) und echte Reglergrenzen notieren.
2. Circuit-Type-Codes 0/1/2/4/5/6/8 gegen die sieben Tasten bestätigen.
3. Auto Gain: Code 0/1/2 ↔ Off/0 dB/-12 dB (Standard `#default.pst` = 2).
4. Distortion 0–3 ↔ Off/Soft/Hard/Clip, Peak/RMS 0/1, Detection Max/Sum.
5. Make Up (`makeup_db`, ID 4) vs. Input/Output Gain (ID 26/27, nur QuickHelp).
6. Sidechain-Filter: Activity-Codes (Off/On/Listen), Mode-Codes
   (LP/BP/HP/ParEQ/HS), Einheit von Sidechain-Gain.
7. Welche Regler je Circuit Type ausgeblendet sind (Handbuch: nicht alle in
   jedem Modell).
8. Unbenannte IDs 14, 20–23, 25 und 28 beobachten.

Sampler:

1. Ein Sampler-Instrument (.exs) über Patch/Settings laden und den geladenen
   Namen im Fenster oder Slot zurücklesen (kein Parameter).
2. Coarse/Fine Tune, Filter 1 Cutoff/Resonance, Output Volume, Amp-ADSR lesen
   und setzen; Einheiten (Halbton, Cent, dB, ms/%) bestätigen.
3. Presetformat `MELC…PMAS` (Format-Team) – Werte sind hier nicht dekodiert.

Arpeggiator:

1. Rate-Kodierung (Presets speichern 1.008–1.032) ↔ 1/4 … 1/32.
2. Note-Order-Codes 0–5 ↔ Up, Down, Up/Down, Outside-in, Random, As Played.
3. Latch-Mode-Codes, Octaving Mode (Presets 0 und 5), Cycle Length (-1/0).
4. Note Length 1–150 %, Swing (Presets 50–70: ist 50 = kein Swing?),
   Velocity 0–100 %.
5. Play-Schalter und Latch lesen/setzen bei gestopptem Transport.

ChromaVerb und Channel EQ: Room-Type-Codes 0–13, Einheiten von Predelay (ms?)
und Decay (s?), Freeze (QuickHelp nennt „Extended“); Channel-EQ-Slope-Index
↔ dB/Okt, HQ/Processing-IDs 44/45.

## Offene Punkte

* Zahlengrenzen der Regler sind kaum dokumentiert; vollständige UI-Bereiche
  lassen sich nur live (oder über das Plug-in-Fenster) ermitteln.
* Bedienelemente ohne Parameter (Kopfzeilenmenüs, Ansichtsumschalter, Laden
  von Sampler-Instrumenten) sind nur für die Tiefen-Plug-ins erfasst.
* Für 885 Einträge ist nur die ID belegt (`unverified`, meist QuickHelp-Anzeigen
  oder unbenannte Preset-Indizes).
* Die alte Suche `logic_production.catalog` (Plugin-Inventar.json) bleibt
  unverändert; die Verdrahtung des neuen Katalogs in `server.py` macht das
  Server-Team.
