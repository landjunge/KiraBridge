# Logic Pro über KiraBridge

Entwicklungsstand für Logic Pro 12.2 auf Intel, deutsche Oberfläche. Keine Installation oder Änderung der Voreinstellungen erforderlich für die Entwicklung. Für den Einsatz muss der laufende MCP-Server diesen Code enthalten und der native macOS-Helfer Zugriff auf Bedienungshilfen haben. Kein Bildschirmvideo, keine MIDI-Ports. Die sichtbare Fensterstruktur ist erforderlich.

1. Mit logic_status den vollständigen Fenstertitel (project), Spur (track), Nummer, Transport, Mixerwerte und sichtbare Slots lesen. null bedeutet unbekannt. Mixer einblenden für Slots. Eine eindeutige Auswahl und genau ein Spurenfenster verwenden.
2. Logic in den Vordergrund bringen, weitere Fenster schließen. Für logic_control project und track unverändert übernehmen. Pro Auftrag eine neue request_id verwenden. Keine parallelen Eingaben.
3. verified und task_ids beachten. Bei ausstehender Freigabe den Beleg unter receipt prüfen. Status jeder Aufgabe per task.observe lesen. Unklares Ergebnis nie automatisch wiederholen. Keine verspätete Mausaktion nach Fensterwechsel freigeben. Änderungen sind nicht atomar. Bibliothek, Suche oder Menüs können offen bleiben.

| command | Zusatzfelder | Kontrolle |
|---|---|---|
| play, stop | keine | Wiedergabeschalter |
| cycle, mute, solo | value als Boolean | jeweiliger Schalter |
| volume, pan | value als ganze Zahl 0–173 bzw. 0–128 | Rohwert im Spurkopf, keine dB |
| insert | category, effect, format_name als exakte Menütexte | bisherige Kette plus Effekt |
| load_patch | patch als exakter Bibliotheksname | neuer Spurname und geänderte Kette |

Für die letzten beiden Befehle nur eine Software-Instrumentenspur mit sichtbarem Mixer und gestopptem Transport verwenden. Ein Patch kann die Kette ersetzen. Die Kontrolle vergleicht sichtbare Slotnamen zweimal, keine internen Parameter oder Audiosignale. Die Klickposition kommt aus dem aktuellen Bedienelement. Globale Mausklicks bleiben bei Fokuswechseln oder verzögerter Ausführung riskant. Nur im separaten Testprojekt erproben.

Live lesend mit nativen KiraBridge-Abfragen bestätigt: Spur 1 House Heads, Drum Machine Designer, Channel EQ, Bitcrusher. Schreibbefehle der neuen Integration noch nicht live abgenommen. Keine automatische Spurauswahl, Aufnahme, Speicherung oder MIDI-Steuerung.
