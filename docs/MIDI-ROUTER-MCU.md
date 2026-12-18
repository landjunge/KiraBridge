# MIDI-Router und virtueller MCU-Controller

Beides läuft in der Bridge (nicht im Agenten-Chat) und braucht `pip install 'kirabridge[midi]'`.
Ohne `python-rtmidi` meldet der Status `problems.backend`; die Bridge startet trotzdem.

## MIDI-Router

Eine Route verbindet **einen** Eingang mit **einem** Ausgang (exakte Portnamen aus `midi_ports`):

| Feld | Bedeutung |
|---|---|
| `id` | `a-z 0-9 . _ -`, bis 48 Zeichen |
| `source` / `target` | Eingangs- und Ausgangsname, müssen verschieden sein |
| `enabled` | aus = Ports werden freigegeben, Regel bleibt gespeichert |
| `kinds` | `note poly_pressure cc program pressure pitch_bend sysex` (Standard: alle außer `sysex`) |
| `channels` | Kanäle 1–16, leer = alle |
| `to_channel` | schreibt den Kanal der weitergeleiteten Nachricht um |
| `transpose`, `note_low`, `note_high` | nur Noten; Ergebnis außerhalb 0–127 wird verworfen, nie umgebrochen |
| `cc_numbers` | nur diese Controller, leer = alle |

Mehrere Routen dürfen denselben Eingang oder Ausgang nutzen. Routen werden in
`<data_dir>/midi/runtime.json` (0600) gespeichert und beim Start der Bridge wieder geöffnet.
Nicht gefundene oder doppelt benannte Ports erscheinen in `problems`, die Regel bleibt erhalten;
`midi_router_rescan` öffnet nach dem Umstecken alles neu. Pro Regel zählt der Status
`forwarded`, `filtered` und `errors`.

Der Router erkennt **keine Rückkopplung**: Wer einen Ausgang zurück in seine eigene Quelle
routet, erzeugt eine Schleife. Eine automatische Abschaltung gibt es bewusst nicht.

## Virtueller MCU-Controller (Mackie Control)

`midi_mcu_control action=start` veröffentlicht eine MIDI-Quelle und ein MIDI-Ziel namens
`KiraBridge MCU` (anderer Name per `name`). In Logic Pro: Control Surfaces → Setup →
Mackie Control hinzufügen → Ein- und Ausgang auf `KiraBridge MCU` stellen.

- **Von Logic gelesen** (`midi_mcu_state`): Fader (0.0–1.0, 8 Kanäle + Master), LEDs
  (`on`/`blink`), V-Pot-Ringe, Pegel, LCD (Kanalnamen oben/unten), Zeitcode, Handshake-Stand.
- **An Logic gesendet** (`midi_mcu_act`): `button` (Name aus der MCU-Tabelle, z. B. `play`,
  `stop`, `record`, `rec1`, `solo3`, `mute2`, `select1`, `shift`, `bank_left`), `fader`
  (`strip` 0–7, 8 = Master, `position` 0.0–1.0, mit Touch), `vpot` (`strip`, `delta`), `jog`.
- Der Handshake (Geräteabfrage → Verbindungsanfrage → Bestätigung) läuft automatisch. Die
  Antwort des Hosts wird **nicht** geprüft; die Bestätigung wird immer gesendet.
- `sent` bestätigt nur den Transport. Ob Logic reagiert hat, steht in `midi_mcu_state`.

Die Tabelle der Tastennoten, Fader-Pitchbend, V-Pot-CCs, LED-Ringe und SysEx-Befehle folgt der
öffentlichen Beschreibung von [TouchMCU](https://github.com/NicoG60/TouchMCU/blob/main/doc/mackie_control_protocol.md)
(abgeleitet aus der Logic-Control-Dokumentation).

## Berechtigungen

Lesen: `midi.router.status`, `midi.mcu.status`. Schreiben (normaler, berechtigungsgeprüfter
Task mit `task_id` und `idempotency_key`): `midi.router.set`, `midi.router.remove`,
`midi.router.rescan`, `midi.mcu.control`, `midi.mcu.act`. Ein unklarer Task wird mit derselben
ID nachgelesen, nicht mit neuer ID wiederholt.

## Stand und Abnahme

- **Praktisch geprüft (18.12.2026, echtes CoreMIDI, ein Selbsttest in einem Prozess):** die
  virtuelle Quelle und das Ziel erscheinen im System und verschwinden nach `stop`; SysEx läuft
  in beide Richtungen; Geräteabfrage → Verbindungsanfrage → Bestätigung; Host-LED, LCD-Text und
  Fader kommen im Zustand an; ein `button`-Befehl erreicht den Host als Note On.
- **Per Test mit Fake-Backend geprüft:** Regeln, Filter, Umschreiben, Persistenz und
  Wiederherstellung, Rollback bei Speicherfehler, fehlende/doppelte Ports, Sendefehler,
  Validierung aller Task-Eingaben, Veröffentlichung der Tools.
- **Nicht geprüft:** dass Logic Pro `KiraBridge MCU` als Mackie Control annimmt und danach
  Spuren, Namen und Fader tatsächlich aktualisiert; Verhalten mit echter iCON-Hardware als
  Routing-Quelle; Hotplug im laufenden Betrieb; mehr als eine MCU-Erweiterung (XT).
- **Offen:** Zeitcode-Anzeige ist nur auf Ziffernebene dekodiert und ungeprüft gegen Logic;
  LED-Ring-Darstellung wird als Rohwerte geliefert (Modus, Wert, Punkt).
