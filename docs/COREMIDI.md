# Gemeinsame MIDI-Schnittstelle

Router und virtueller MCU-Controller: [MIDI-ROUTER-MCU.md](MIDI-ROUTER-MCU.md).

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

Der rohe Portname muss zum Index passen und wird vor dem Öffnen und unmittelbar vor dem Senden erneut geprüft. `display_name` ist nur für die Anzeige; bei einem beobachteten MacRoman/UTF-8-Decodierungsfehler wird der übliche Name lesbar dargestellt, während `name` unverändert bleibt. So wird bei geänderter Portliste abgebrochen, statt an ein anderes Gerät zu senden. `send` meldet ausschließlich `state: sent`; es behauptet keine Gerätewirkung. `receive` öffnet genau einen Eingang und übergibt die RtMidi-Callback-Nachrichten an den Aufrufer; der Aufrufer muss den zurückgegebenen Port schließen. Der direkte Aufruf `midi_send` akzeptiert vollständige Kanalnachrichten ohne Running Status. Eine Routerregel kann SysEx ausdrücklich über `kinds` anfordern. Der Router öffnet dafür den Eingang mit `sysex=True`.

## Prüfung

Die Tests in `tests/test_coremidi.py` verwenden ein simuliertes Backend. Sie prüfen die Portauswahl, das Senden, die Eingangsöffnung und ungültige Nachrichten. Die Ergebnisse mit Logic und die Grenzen der Abnahme stehen im [Bericht zum virtuellen Pult](MIDI-ROUTER-MCU.md#stand-und-abnahme).
