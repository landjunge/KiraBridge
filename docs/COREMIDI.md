# Gemeinsame MIDI-Schnittstelle

`kirabridge.coremidi.MidiSystem` ist der gemeinsame Port- und Nachrichtenvertrag für lokale MIDI-Geräte. Auf macOS wählt er explizit RtMidi/CoreMIDI; das optionale Paket wird nur mit `pip install 'kirabridge[midi]'` installiert. Andere Plattformen verwenden den nativen RtMidi-Standardbackend.

```python
from kirabridge.coremidi import MidiSystem

midi = MidiSystem()
ports = midi.ports()  # Richtung, Index, exakter Name, Anzeigename und Backend
result = midi.send(0, "Synth Out", [0x90, 60, 100])
```

In KiraBridge ist `midi_ports` lesend verfügbar. `midi_send` legt einen normalen,
berechtigungsgeprüften KiraBridge-Task an und benötigt `port_index`, den zuvor gelesenen
unveränderten `name` (als `port_name` übergeben), eine vollständige Kanalnachricht sowie `task_id` und
`idempotency_key`. Ein unklarer Task wird mit derselben ID nachgelesen; er wird nicht mit
neuer ID automatisch wiederholt. Die Berechtigung `midi.send` lässt sich wie andere
Operationen pro Principal konfigurieren. Die Bibliotheks-Callback-Schnittstelle für
Eingänge bleibt vorerst programmseitig; ein MCP-Empfangsabonnement mit expliziter
Lebensdauer und Rücklese-Queue ist noch nicht angebunden.

Der rohe Portname muss zum Index passen und wird vor dem Öffnen und unmittelbar vor dem Senden erneut geprüft. `display_name` ist nur für die Anzeige; bei einem beobachteten MacRoman/UTF-8-Decodierungsfehler wird der übliche Name lesbar dargestellt, während `name` unverändert bleibt. So wird bei geänderter Portliste abgebrochen, statt an ein anderes Gerät zu senden. `send` meldet ausschließlich `state: sent`; es behauptet keine Gerätewirkung. `receive` öffnet genau einen Eingang und übergibt die RtMidi-Callback-Nachrichten an den Aufrufer; der Aufrufer muss den zurückgegebenen Port schließen. Nachrichten sind vollständige Kanalnachrichten ohne laufenden Status und SysEx. Die gezielte SysEx-Unterstützung bleibt eine eigene Erweiterung.

## Stand und Abnahme

- **Implementiert:** gemeinsame Portstruktur, CoreMIDI-Backendauswahl, gezielte Ein-/Ausgangsöffnung, Portwechselprüfung, Empfangs-Callback und Validierung vollständiger Nachrichten.
- **Praktisch geprüft:** Fake-Backend deckt Enumeration, gezieltes Senden, Eingangsöffnung und ungültige Nachrichten ab (`tests/test_coremidi.py`). Die aktuelle native CoreMIDI-Abfrage meldet 3 Eingänge und 2 Ausgänge: zwei iCON-Ports und je einen Logic-Virtual-Port. Der frühere Befund 0 Quellen/0 Ziele aus Hardware-Integration #14 ist damit als Portinventar überholt, nicht als Gerätewirkungsabnahme.
- **Nicht praktisch geprüft:** Geräte-Hotplug während eines laufenden Ports, ein echter Eingangsbericht, Controller-Feedback und die Wirkung eines Befehls. Es wurde kein MIDI-Befehl gesendet. Eine harmlose Aktion muss zuerst einem eindeutig identifizierten Port und beobachtbaren Ziel zugeordnet und unabhängig geprüft werden.
- **MCP-Oberfläche:** `midi_ports` und `midi_send` sind in einer separaten Registrierung veröffentlicht. Senden läuft über den Task-/Berechtigungspfad; Meldung `sent` bestätigt nur den Transport. Ein MCP-Empfangsabonnement ist offen.

Logic Pro bleibt über die vorhandenen Logic-Werkzeuge separat. Frisches `logic_status` bestätigt `Kira-test.logicx - Spuren`, Spur `Inst 1`, Transport gestoppt; Effekt-Slots sind `null`. Ein Live-Schreibversuch scheiterte zuvor mit `Invalid read query`, weil die installierte Erweiterung noch Worker-Tokens an eine Root-Abfrage anhängt. Der Fix ist im Quellstand, nicht in der installierten Erweiterung. Der `midi_send`-Task bestätigt ohnehin keine Logic-Pro-Wirkung. Keine MIDI-Nachricht wurde an Logic gesendet.

Am 17.12.2026 wurde der Wheel-Kandidat (Core-Commit `63b1c354`) mit dem `midi`-Extra in einer privaten Test-venv installiert. Der importierte MCP-Katalog zeigte `midi_ports` und `midi_send`; der installierte Wheel las dieselben 3 CoreMIDI-Eingänge und 2 Ausgänge wie der Quelltest. Diese Installation war isoliert und hat den laufenden KiraBridge-Dienst nicht aktualisiert.

Ursache des Fehlers am 16.12.2026: Logic Pro 12.2 ist installiert, aber die frische native App-Abfrage fand keinen laufenden Prozess mit Bundle-ID `com.apple.logic10`; auch in der Fensterliste gab es kein Logic-Fenster. `Logic.check()` filtert zuerst nach dieser Bundle-ID, und `logic_mixer._one()` wirft bei null Treffern genau diesen Fehler. Der Abbruch passiert vor AX; die Ursache, warum Logic nicht lief, und seine AX-Rechte bleiben offen.
