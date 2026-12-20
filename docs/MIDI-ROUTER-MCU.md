# MIDI-Router und virtuelles Pult (MCU)

Ein Pult in KiraBridge: Router, virtueller Mackie-Controller, virtuelle Tasten und
Faderautomation laufen in der Bridge (nicht im Agenten-Chat), teilen sich einen Zustand und
brauchen `pip install 'kirabridge[midi]'`. Ohne `python-rtmidi` meldet der Status
`problems.backend`; die Bridge startet trotzdem. Alles Gespeicherte liegt in
`<data_dir>/midi/runtime.json` (0600) und kommt nach einem Neustart zurück.

## 1. MIDI-Router

Eine Route verbindet **einen** Eingang mit **einem** Ausgang (exakte Portnamen aus `midi_ports`):

| Feld | Bedeutung |
|---|---|
| `id` | `a-z 0-9 . _ -`, bis 48 Zeichen |
| `source` / `target` | Eingangs- und Ausgangsname, müssen verschieden sein |
| `enabled` | aus = Ports werden freigegeben, Regel bleibt gespeichert |
| `kinds` | `note poly_pressure cc program pressure pitch_bend sysex` (Standard: alle außer `sysex`) |
| `channels` | Kanäle 1–16, leer = alle |
| `to_channel` | schreibt den Kanal der weitergeleiteten Nachricht um (Kanal-Mapping) |
| `transpose`, `note_low`, `note_high` | nur Noten; Ergebnis außerhalb 0–127 wird verworfen, nie umgebrochen |
| `cc_numbers` | nur diese Controller, leer = alle |

- **Sichtbar:** `midi_router_status` zeigt jede Regel mit `forwarded`, `filtered`, `errors`,
  die offenen Ports und `problems` (nicht gefundene oder doppelt benannte Ports; die Regel bleibt).
- **Ein/Aus:** `midi_router_enable` schaltet eine Route um, ohne sie neu zu definieren, mit
  eigener Berechtigung `midi.router.enable`. Das geht ohne offenen Agenten-Chat, weil die
  Bridge die Ports hält. `midi_router_rescan` öffnet nach dem Umstecken alles neu.
- **Netzwerk:** Der Router nutzt, was CoreMIDI als Port zeigt. Eine aktivierte
  Netzwerk-MIDI-Sitzung (Audio-MIDI-Setup, RTP-MIDI) erscheint als normaler Ein- und Ausgang
  und lässt sich wie jeder andere Port routen. Einen eigenen KiraBridge-Netzwerktransport
  zwischen zwei Rechnern gibt es noch nicht; das ist eine offene Entscheidung (Sicherheit,
  Zeitverhalten, Namensraum).
- **Keine Rückkopplungserkennung.** Wer einen Ausgang zurück in seine eigene Quelle routet,
  erzeugt eine Schleife. Eine automatische Abschaltung gibt es bewusst nicht.

## 2. Virtueller MCU-Controller

`midi_mcu_control action=start blocks=N` (1–4) veröffentlicht N Blöcke zu je acht Fadern: ein
MCU-Hauptblock und bis zu drei XT-Blöcke, zusammen 32 Fader ohne Bankwechsel. Jeder Block ist
ein eigenes Port-Paar (`KiraBridge MCU`, `KiraBridge MCU XT 1` … `XT 3`; anderer Name per
`name`), dazu ein Port `<Name> Keys` für gelernte Tasten. Keine echte Hardware nötig.

In Logic Pro: Control Surfaces → Setup → ein *Mackie Control* und je Zusatzblock ein
*Mackie Control XT* hinzufügen, Ein- und Ausgang auf den passenden Port stellen.

- **Fader-Nummern sind global:** 0–31 über alle Blöcke, 32 = Master (liegt im Hauptblock).
  Router, Tastenbelegung und Kurven kennen keine Blöcke und hängen nicht von der Faderzahl ab.
- **Von Logic gelesen** (`midi_mcu_state`): Fader, LEDs (`on`/`blink`), V-Pot-Ringe, Pegel,
  LCD mit Kanalnamen, Zeitcode, Handshake-Stand je Block.
- **An Logic gesendet** (`midi_mcu_act`): `button` (MCU-Name wie `play`, `stop`, `record`,
  `save`, `rec1`, `solo3`, `mute2`, `select1`, `shift`, `bank_left`; `block` für Streifentasten
  eines XT-Blocks), `fader` (`fader` 0–32, `position` 0.0–1.0, mit Touch), `vpot`, `jog`.
- Der Handshake läuft automatisch; die Antwort von Logic wird nicht geprüft.

### „MIDI gesendet" und „Logic meldet zurück" sind getrennt

`midi_mcu_state.faders` führt je Fader `sent`, `sent_at`, `reported`, `reported_at` und
`state`:

| `state` | Bedeutung |
|---|---|
| `nothing_sent` | KiraBridge hat diesen Fader nicht bewegt |
| `sent_not_reported` | gesendet, Logic hat seitdem nichts zu diesem Fader gemeldet |
| `reported_same` | Logic meldete danach denselben Wert (±0,01) zurück |
| `reported_different` | Logic meldete danach einen anderen Wert |

Tasten haben `sent_no_led_change` / `led_reported_after_send`. Ein Task meldet `sent` nur für
den Transport, nie für die Wirkung in Logic.

## 3. Virtuelle Tasten

`midi_key_set` legt eine frei benannte Taste an:

- `kind=mcu` löst direkt eine MCU-Funktion aus, z. B. **Sichern** = `button=save`.
- `kind=learn` bekommt eine eigene Note auf Kanal 16 des Keys-Ports (stabil, solange die Taste
  existiert; 128 möglich). So bindest du beliebige Logic-Befehle, z. B. **Neues leeres
  Projekt**: In Logic *Tastaturbefehle → Befehl wählen → „Neue Zuweisung lernen"*, dann
  `midi_key_press`. Logic merkt sich die Zuweisung.
- `midi_key_press` sendet nur den Auslöser. Öffnet Logic daraufhin einen Dialog (z. B.
  Speichern unter), bleibt er eine eigene Entscheidung: KiraBridge bestätigt oder beantwortet
  ihn nie.
- `midi_key_status` listet die Tasten, `midi_key_remove` löscht eine (die gelernte
  Zuweisung in Logic bleibt dort stehen, bis du sie löschst).

## 4. Faderautomation

- `midi_curve_set` speichert eine Kurve: `[[zeit_ms, wert 0.0–1.0], …]`, streng steigende
  Zeit, 2–2000 Punkte, bis eine Stunde, `linear` oder `step`. Eine Kurve gehört keinem Fader.
- `midi_automation_play` startet **einen Durchlauf** mit `runs=[{fader, curve, offset_ms}, …]`:
  beliebig viele Fader (jeder einmal) auf einer gemeinsamen Zeitachse, 1–100 Schritte pro
  Sekunde. Mit `touch=true` (Standard) wird jeder Fader vor der Kurve berührt und danach
  losgelassen. Stellst du die Spur in Logic auf **Touch**, schreibt Logic die Bewegung als
  bearbeitbare Automationskurve mit. Den Modus stellt Logic selbst; KiraBridge ändert ihn nicht.
- `midi_automation_stop` bricht ab und lässt jeden noch berührten Fader los (auch nach einem
  Sendefehler). `midi_automation_status` zeigt Kurven und Durchlauf (`steps_sent` zählt nur
  gesendete MIDI-Schritte).

## Berechtigungen

Lesen: `midi.router.status`, `midi.mcu.status`, `midi.key.status`, `midi.automation.status`.
Schreiben (berechtigungsgeprüfter Task mit `task_id` und `idempotency_key`):
`midi.router.set|remove|rescan|enable`, `midi.mcu.control|act`, `midi.key.set|remove|press`,
`midi.automation.curve_set|curve_remove|play`. `midi.automation.stop` ist eine Stop-Operation
und wartet nicht hinter anderen Aufträgen. Ein unklarer Task wird mit derselben ID nachgelesen,
nicht mit neuer ID wiederholt.

## Technik: Eingänge werden abgefragt, nicht per Callback gelesen

python-rtmidi ruft im Callback-Modus Python auf dem CoreMIDI-Thread auf. Öffnet man dann einen
weiteren Port, hält der Aufrufer das GIL, während CoreMIDI auf die laufende Zustellung wartet,
und die wartet auf das GIL: der Prozess friert ein. Das trat bei sechs virtuellen Ports auf.
`midi_poller` liest deshalb alle Eingänge im Queue-Modus mit einem Thread im Millisekundentakt.

## Stand und Abnahme

- **Praktisch geprüft (18.12.2026, echtes CoreMIDI, Selbsttest in einem Prozess):** vier Blöcke
  erscheinen als fünf Ports und verschwinden nach `stop`; der XT-Block antwortet mit
  Geräte-ID 0x15 und eigener Seriennummer; ein `save`-Tastendruck und ein gelernter
  Tastendruck erreichen ihre Ports; ein Durchlauf bewegt drei Fader über zwei Blöcke und den
  Master, die Zustände zeigen korrekt „gesendet, nicht zurückgemeldet"; vorher gefundener
  Einfrier-Fehler beim Öffnen weiterer Ports ist mit dem Polling nicht mehr aufgetreten.
- **Per Test mit Fake-Backend geprüft:** Regeln und Filter, Ein/Aus, Persistenz und
  Wiederherstellung (Regeln, Tasten, Kurven, Blockzahl), Rollback bei Speicherfehler,
  Blockadressierung, Rückmeldungszustände, Durchläufe (Touch-Klammern, Abbruch, Sendefehler),
  Validierung aller Task-Eingaben, Veröffentlichung der Tools.
- **Logic Pro am 20.12.2026** · Auf dem Stand `bbba26db` aus [PR #547](https://github.com/landjunge/KiraBridge/pull/547)
  lief die Startfolge mit einem Mackie Control in einer stummgeschalteten Messkopie.
  Der Router übertrug im Touch-Lauf 22.894 Nachrichten zum Pult und 29 zurück,
  im Read-Lauf 20.621 zum Pult und 19 zurück. Inhalt und Reihenfolge stimmten
  in beiden Richtungen überein. Es gab keine Sendefehler.
- **Grenzen der Messung** · Die Rückkehr auf +0,7 dB nach einer V-Pot-Drehung
  entspricht dem erwarteten Touch-Verhalten. Die sichtbare Automationsspur,
  Latch auf diesem PR-Stand, Write/Trim und ein vollständiger Lauf mit drei XT-Blöcken
  bleiben offen. Gleiches gilt für Netzwerk-MIDI, Hotplug und die Zeitgenauigkeit
  bei 32 Fadern und 100 Schritten pro Sekunde unter Last.
- **Offen:** eigener Netzwerktransport zwischen KiraBridge-Rechnern; Zeitcode-Anzeige nur auf
  Ziffernebene dekodiert; LED-Ringe als Rohwerte (Modus, Wert, Punkt).
- Protokolltabellen (Tastennoten, Pitchbend-Fader, V-Pot-CCs, SysEx) folgen der öffentlichen
  Beschreibung von [TouchMCU](https://github.com/NicoG60/TouchMCU/blob/main/doc/mackie_control_protocol.md).
