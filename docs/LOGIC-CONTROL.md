# Logic Pro über KiraBridge

Entwicklungsstand für Logic Pro 12.2 auf Intel, deutsche Oberfläche. Keine Installation oder Änderung der Voreinstellungen erforderlich für die Entwicklung. Für den Einsatz muss der laufende MCP-Server diesen Code enthalten und der native macOS-Helfer Zugriff auf Bedienungshilfen haben. Kein Bildschirmvideo, keine MIDI-Ports. Die sichtbare Fensterstruktur ist erforderlich.

1. Mit logic_status den vollständigen Fenstertitel (project), Spur (track), Nummer, Transport, Mixerwerte und sichtbare Slots lesen. null bedeutet unbekannt. Mixer einblenden für Slots. Eine eindeutige Auswahl und genau ein Spurenfenster verwenden.
2. Logic in den Vordergrund bringen, weitere Fenster schließen. Für logic_control project und track unverändert übernehmen. Pro Auftrag eine neue request_id verwenden. Keine parallelen Eingaben.
3. verified und task_ids beachten. Bei ausstehender Freigabe den Beleg unter receipt prüfen. Status jeder Aufgabe per task.observe lesen. Unklares Ergebnis nie automatisch wiederholen. Keine verspätete Mausaktion nach Fensterwechsel freigeben. Änderungen sind nicht atomar. Bibliothek, Suche oder Menüs können offen bleiben.

| command | Zusatzfelder | Kontrolle |
|---|---|---|
| play, stop | keine | Wiedergabeschalter |
| cycle, mute, solo | value als Boolean | jeweiliger Schalter |
| select_track | track_number und track | Auswahl über die Spurspalte (AXSelectedChildren), Rücklesen von Nummer und Name, ohne Maus |
| volume, pan | value als ganze Zahl 0–173 bzw. 0–128 | Rohwert im Spurkopf, keine dB; schrittweise, jeder Schritt zurückgelesen |
| insert | category, effect, format_name als exakte Menütexte | bisherige Kette plus Effekt |
| load_patch | patch als exakter Bibliotheksname | neuer Spurname und geänderte Kette |

Logic 12.2 nimmt den Druck auf „Hat Fokus“ einer nicht gewählten Spur an, wechselt aber nicht. select_track, previous_track und next_track setzen deshalb die Auswahl an der Spurspalte; dafür muss der native Helfer diesen Code enthalten. Stumme und soloierte Spuren tragen in der Beschriftung einen Zusatz wie „, stumm“ und werden mitgezählt.

`track_number` zusammen mit `track` bindet die Zielspur, auch wenn ein Name doppelt vorkommt; ohne Nummer bleibt ein doppelter Name mehrdeutig. Logic übernimmt bei Pegel und Panorama keinen geschriebenen Zielwert, sondern nur einzelne Schritte (beobachtet: Ziel 55, gelesen 63). Deshalb läuft ein Aufruf höchstens etwa 20 Sekunden; ein weiter Weg wird mit neuer request_id fortgesetzt. insert, load_patch und bypass öffnen den Mixer selbst.

Für insert und load_patch nur eine Software-Instrumentenspur mit gestopptem Transport verwenden. Ein Patch kann die Kette ersetzen. Die Kontrolle vergleicht sichtbare Slotnamen zweimal, keine internen Parameter oder Audiosignale. Die Klickposition kommt aus dem aktuellen Bedienelement. Globale Mausklicks bleiben bei Fokuswechseln oder verzögerter Ausführung riskant. Nur im separaten Testprojekt erproben.

Live lesend mit nativen KiraBridge-Abfragen bestätigt: Spur 1 House Heads, Drum Machine Designer, Channel EQ, Bitcrusher. Schreibbefehle der neuen Integration noch nicht live abgenommen. Keine Aufnahme, Speicherung oder MIDI-Steuerung. Spurwahl per Nummer, Schrittregler und Mixeröffnen sind bisher nur mit synthetischen Fällen getestet; die Bedienelemente dafür wurden in Logic 12 lesend bestätigt.

## Komposition, Plug-ins und Master

- logic_compose erzeugt ein MIDI-Arrangement mit Tempo, Abschnitten, Akkorden, Melodie, Bass und Schlagzeug als Base64 samt SHA-256. Der Seed macht die Ausgabe reproduzierbar. Erst als .mid speichern und in ein separates Projekt importieren. Instrumentierung, Übergänge und Mix abhören. Die Mixvorschläge in dB sind keine Rohwerte für logic_control.
- scripts/logic_inventory.py liest lokale Logic-Presetordner und Component-Metadaten. Die JSON-Ausgabe liegt unter ~/Documents/Zusatzarbeiten/Logic-Automatisierung/Plugin-Inventar.json. logic_plugins durchsucht sie mit den Dateileserechten des Aufrufers. Ziffern in Parameternamen stammen aus Apples CSParameterOrder.plist. Keine MIDI-CC-Nummern daraus ableiten.
- logic_control unterstützt zusätzlich bypass mit eindeutigem effect und booleschem value. logic_editor liest numerische AXSlider des einzigen offenen Editors. Für parameter den exakten Fenstertitel editor, Spur, Projekt, effect, parameter, current und value angeben. Nur bei stehendem Transport, sichtbarem Mixer und eindeutig benanntem Plug-in verwenden. Titel muss Spur und Plug-in enthalten. Eigene Grafikoberflächen, nicht beschriftete Regler und nicht exponierte Werte bleiben offen. Erst im Testprojekt erproben.
- logic_analyze liest kurze PCM-WAV-Ausschnitte über die bestehenden Dateiberechtigungen. Pegel, Stereokorrelation und Kanalbalance unterstützen den Mix. Kein Zugriff auf das laufende Audiosignal.
- Für einen vollständigen Stereo-Bounce lokal im Quellordner beispielsweise python3.11 scripts/logic_master.py Mix.wav Master.wav --lufs -16 --tp -1.5 --lra 8 ausführen. Benötigt FFmpeg und FFprobe. Die Zielwerte sind Beispiele. Ausgabedatei neu anlegen, nachmessen, pegelangepasst gegenhören. Lautheitsanpassung ersetzt keine künstlerische Mastering-Entscheidung.
