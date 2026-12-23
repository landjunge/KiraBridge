# KiraBridge ↔ ETC Eos: Fähigkeitenmatrix

Stand 2026-12-17. Ziel: KiraBridge kann Eos vollständig und zuverlässig programmieren **und** bedienen.
Gesteuert wird über OSC auf TCP. Die Showdatei (`.esf3d`) wird nur gelesen (Inventar, Sicherungsvergleich, Profilprüfung), **nie** geschrieben.

Quellen:
- [D] ETC OSC Dictionary: https://www.etcconnect.com/webdocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/OSC_Dictionary.htm
- [C] OSC Eos Control: https://www.etcconnect.com/webdocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/Using_OSC_with_Eos/OSC_Eos_Control.htm
- [S] Eos OSC Setup: https://www.etcconnect.com/WebDocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/Using_OSC_with_Eos/Eos_OSC_Setup.htm
- [KB] [ETCNOMAD-KIRABRIDGE.md](ETCNOMAD-KIRABRIDGE.md): bisherige Praxistests

Die ETC-Seiten gehören zum Handbuch von Eos 3.3.11 und wurden am 2026-12-17 abgerufen.

Status:
- **bestätigt**: lokal gegen ETCnomad 3.3.11.29 geprüft und unabhängig zurückgelesen.
- **dokumentiert**: steht in der ETC-Doku, lokal noch nicht getestet.
- **offen**: unklar oder bisher gescheitert.

## Testgrenze ohne Dongle

Lokal läuft ETCnomad 3.3.11.29 im Modus `Offline w/viz`. OSC-Steuerung braucht keinen Dongle [KB]. **Die sACN-Ausgabe ist lokal messbar, wenn `OfflineOutputEnable=1` und sACN auf einem NIC aktiviert ist** (live bestätigt am 2026-12-18: Source `Mac`, U100, 50 % = 128). Die physische Ausgabe an echten Fixtures und die Abnahme an Konsole oder Dongle bleiben offen (Abschnitt „Abnahme an echter Hardware“).

## Zuverlässigkeitsrahmen (gilt für jede Schreibfunktion)

Umgesetzt in `src/kirabridge/etc_session.py` (`EosSession`). Die Live-Proben vom 2026-12-17 haben einige Annahmen aus dem Entwurf korrigiert, sie sind unten vermerkt.

| # | Regel | Umsetzung | Status |
|---|---|---|---|
| 1 | **Eine Verbindung je Vorgang**, TCP 3037, OSC 1.1/SLIP | `EosSession` hält eine Verbindung für Befehl und Rücklesen | bestätigt |
| 2 | **Ping-Schranke** | Eine neue Verbindung erhält zuerst einen Zustandsschwall, darin die *alte* Kommandozeile jedes Nutzers. Antworten zählen erst nach einem `/eos/ping`-Echo mit eigenem Token. Get-Antworten kommen in Sendereihenfolge, ein Ping nach einem Get schließt die Antwort ab. | bestätigt |
| 3 | **Eigener Nutzer** (Standard 90, `KIRABRIDGE_ETC_USER`) | `/eos/user` mit Int-Argument `N` setzt den Nutzer **nur für diese Verbindung**, Bestätigung `/eos/out/user [N]`. Die Kommandozeile des Bedieners (Nutzer 1) bleibt unberührt. Nutzer 0 ist ausgeschlossen. Wenn der Konsolen-OSC-Nutzer gleich `N` ist, wird abgelehnt. *Korrektur:* Das Präfix `/eos/user/N/ping` liefert kein Echo; der Nutzer wird über `/eos/user` gesetzt. | bestätigt |
| 4 | **Saubere Kommandozeile** | `/eos/user/N/newcmd`, immer mit `Enter` | bestätigt |
| 5 | **Fehlerkanal** | `/eos/out/user/N/cmd = <Zeile>, <error>`. `error = 1` (z. B. `Error: Syntax Error`) ist ein harter Fehler; nichts wird wiederholt. *Korrektur:* Die Rückmeldung kommt **asynchron, nach** einem direkt folgenden Ping-Echo. Abgeschlossen ist ein Befehl erst, wenn die Zeile auf `#` endet oder `error = 1` meldet. Kommt keine Rückmeldung, heißt das Ergebnis `command_not_confirmed`. | bestätigt |
| 6 | **Unabhängiges Rücklesen** auf derselben Verbindung | Die Auswahl (`/eos/get/chans`) gehört zum Nutzer und wird deshalb auf der Sitzung von Nutzer 90 gelesen. *Korrektur:* `/list/<i>/<n>` teilt die **Argumente eines Datensatzes** (`i` = Versatz, `n` = Gesamtzahl), z. B. `/eos/out/get/fx/901/list/0/8` mit 8 Argumenten. `assemble_lists` setzt die Teile zusammen und verlangt lückenlose Abdeckung. Ohne passenden Rückleseweg heißt das Ergebnis „gesendet, nicht verifiziert“. | bestätigt |
| 7 | **Showwechsel / Sperre** | Show aus dem Zustandsschwall und aus Push-Meldungen; `/eos/out/event/locked`. Vor Befehl und Rücklesen zusätzlich eine eigene Statusabfrage über eine neue Verbindung. | bestätigt (Push bei Showwechsel noch nicht live gesehen) |
| 8 | **Änderungen anderer** | `/eos/subscribe=1` wird gesendet, `/eos/out/notify/…` wird in `EosSession.notifications` gesammelt. | **offen**: notify erscheint nur bei Änderungen an Showdaten, live noch nicht gesehen; die Sequenzprüfung ist noch nicht scharf geschaltet |
| 9 | **Idempotenz und Überschreibschutz** | Ziel zuerst lesen. Gleicher Inhalt ergibt `created: false`; anderer Inhalt wird abgelehnt. | bestätigt für Gruppen [KB] |

## Matrix

### Status und Lesen

| Funktion | OSC senden | Rücklesen | Status |
|---|---|---|---|
| Version, Show, Nutzer | `/eos/get/version`, `/eos/ping` | `/eos/out/get/version`, `/eos/out/show/name` | bestätigt |
| Inventar (Anzahl je Typ) | `/eos/get/<t>/count` | `/eos/out/get/<t>/count` | bestätigt |
| Alle Objekte einer Art | `/eos/get/<t>/count`, dann `/eos/get/<t>/index/<i>` | `/eos/out/get/<t>/<nummer>/list/<versatz>/<anzahl>` plus Unterlisten; ein fehlendes Objekt antwortet ohne `/list` (`/eos/out/get/<t>/0 [0]`) | bestätigt (`etc_list_records`, 18 Effekte 901–918 vollständig; leere Arten korrekt leer) |
| Patch lesen | `/eos/get/patch/<ch>/<part>` | Label, Hersteller, Typ, Adresse, Level, Gel, Text 1–10, Parts, Endadresse [D] | **bestätigt**: `etc_patch_read`, 2 Dimmer U100 live; Count zählt Records inkl. Parts |
| Cue lesen | `/eos/get/cue/<list>/<cue>/<part>` | Label, Zeiten, Mark/Block/Assert, Link, Follow/Hang, Parts, Notes, Scene [D] | bestätigt (`etc_read_cue`) |
| Kanal-Parameter lesen | `/eos/get/params/<chan>` | `/eos/out/get/params/<chan>` | dokumentiert |
| Aktiver und nächster Cue | implizit | `/eos/out/active/cue/…`, `/eos/out/pending/cue/…` | dokumentiert; Aktualisierung ca. 1/s [C] |

### Programmieren

| Funktion | OSC senden | Rücklesen | Status |
|---|---|---|---|
| Kanal auswählen | `newcmd "Chan N Enter"` als eigener Nutzer | `/eos/get/chans` auf derselben Sitzung | bestätigt (`etc_select_channel`, Nutzer 90) |
| Gruppe speichern/lesen/auswählen | `Record Group N Enter` / `Group N Enter` als eigener Nutzer | `/eos/get/group/N` | Auswahl live bestätigt; Speichern über die Sitzung bisher nur mit Fake-Eos getestet |
| Pegel setzen | `/eos/chan/<n>=<0-100>`, `/eos/chan/<n>/param/<p>=` | `/eos/get/params/<n>` | dokumentiert |
| Cue aufzeichnen | `newcmd "Record Cue <l>/<c> Enter"` | `/eos/get/cue/<l>/<c>` plus Kanalwerte | Werte per Blind-Anzeige bestätigt [KB]; automatisches Rücklesen der Kanalwerte **offen** |
| Cue Only / Track | `/eos/key/CueOnly` oder `/eos/key/CueOnlyTrack` | Folge-Cue unverändert lesen | **offen**: `Q Only` und `/eos/key/CueOnly` ergaben `Syntax Error` [KB] |
| Cue-Zeiten, Label, Notes | `newcmd "Cue N Time T Enter"`, `/eos/set/cue/<l>/<c>/label` | `/eos/get/cue/…` | Label bestätigt [KB], Zeiten dokumentiert |
| Paletten/Presets speichern | `Record Intensity_Palette N Enter` usw. | `/eos/get/ip`, `fp`, `cp`, `bp`, `preset/N` | dokumentiert |
| Makro anlegen | Kommandozeile (Makro-Editor) | `/eos/get/macro/N` | offen |
| Patch anlegen/ändern | `newcmd "Patch Chan N Type …"` | `/eos/get/patch/N` | offen; Profil vorher offline gegen die Fixture-Bibliothek prüfen |
| Labels/Texte | `/eos/set/<type>/<i>/label`, `/eos/set/patch/<ch>/text1..10` | zugehöriges `get` | dokumentiert (Doku hat Kopierfehler [D], einzeln verifizieren) |
| Löschen | `newcmd "Delete <obj> N Enter Enter"` | `get` liefert leere Antwort | offen; nur mit ausdrücklicher Freigabe |

### Bedienen und Abspielen

| Funktion | OSC senden | Rücklesen | Status |
|---|---|---|---|
| GO / Stop-Back Hauptliste | `/eos/key/Go_0`; `/eos/key/Stop_Back` | `/eos/out/active/cue`, `/eos/out/event/cue/<l>/<c>/fire` | dokumentiert |
| Cue direkt anfahren | `/eos/cue/<l>/<c>/fire` | `/eos/out/event/cue/…/fire`, `active/cue` | bestätigt (`etc_play_cue`) |
| Sub/Fader | `/eos/sub/<n>=<0-1>`, `/eos/fader/<bank>/<f>=` | `/eos/out/event/sub/<n>` | dokumentiert |
| Makro, Preset, Palette, Snapshot auslösen | `/eos/macro/<n>/fire`, `/eos/preset/<n>/fire`, `/eos/ip/<n>/fire`, `/eos/snap/<n>/fire` | `/eos/out/event/macro/<n>`; sonst Zustand lesen | dokumentiert (Snapshot-Doku fehlerhaft [D]) |
| Override (Notfall, nicht aufgezeichnet) | `/eos/<target>/override`, `/release` | Zustand lesen | dokumentiert |

### Ausgabe

| Funktion | Prüfung | Status |
|---|---|---|
| DMX/sACN-Ausgabe | **Offline-Ausgabe live bestätigt**: `OfflineOutputEnable=1`, sACN auf en0/Wi-Fi, Source `Mac`; U100 50 % = 128. Physische Fixtures bleiben offen. | Ausgabe bestätigt, Hardware-Abnahme offen |
| 3D-Sichtkontrolle | Augment3d `Offline w/viz` plus `/eos/get/patch/<ch>/<part>/augmented3d/position` und `…/beam` | dokumentiert, lokal testbar |
| Patch über OSC lesen | `/eos/get/patch/count` und `/eos/get/patch/<kanal>/<part>`, absolute Adresse → Universe/Offset | **live bestätigt** an 2 Dimmern U100/001-002; Count zählt Records inkl. Parts |
| DMX mithören und prüfen | `tools/eos-dmx`: sACN/Art-Net passiv, `capture`/`diff`, Änderungen je Adresse | **live bestätigt**: Eos 0→128 auf U100; Toolkit-Signal getrennt auf Loopback-Unicast |

Der DMX-Teil steht in [`ETC-DMX-TOOLKIT.md`](ETC-DMX-TOOLKIT.md),
[`ETC-DMX-ACCEPTANCE-20261218.md`](ETC-DMX-ACCEPTANCE-20261218.md) und
[`tools/eos-dmx`](../tools/eos-dmx/README.md).

Die MCP-Werkzeuge `etc_patch_read`, `etc_dmx_monitor` und `etc_dmx_diff` sind
im ETC-Modul registriert (`bridge.health`, nur lesend) und wurden über einen
isolierten MCP-stdio-Test-Gateway aufgerufen. Die laufende Installation
`0.8.0rc91` benötigt dafür einen neuen Build.

## Abnahme an echter Hardware (einmalig, später)

Gleiche Testshow und gleiche Testfolge an Konsole oder Nomad mit Dongle, dazu ein sACN-Mitschnitt. Für jeden Testcue wird die Ausgabe je Adresse mit dem Soll verglichen, Toleranz 0 bei 8 Bit. Nur Testuniversum, keine produktiven Geräte.

## Reihenfolge der Umsetzung

1. Zuverlässigkeitsrahmen als gemeinsame Schicht. **Umgesetzt** für Auswahl und Gruppen. Offen: notify-Sequenzprüfung (braucht eine beschreibbare Testshow).
2. Lesen: **Patch gedeutet** über `etc_patch_read` (Live-Abnahme U100, inkl. Universe/Offset/Footprint). `etc_list_records` liest alle Objekte einer Art roh und vollständig geprüft. Offen: Param-Deutung, aktiver/nächster Cue.
3. Abspielen: GO, Stop/Back, Cue anfahren, Makro/Sub.
4. Programmieren: Pegel, Cue aufzeichnen plus Wertrücklesen, Cue Only klären, Paletten/Presets.
5. Patch mit Offline-Profilprüfung gegen die dekodierte Fixture-Bibliothek.
6. Hardware-Abnahme der Ausgabe.
