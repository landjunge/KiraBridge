# Logic-Bibliothek für KiraBridge

## Zwei unterschiedliche Fragen

- **Was kann Logic Pro 12.2 grundsätzlich?** `logic-12.2-stock-catalog.json` enthält Namen, Typ, Funktion, Reglerhinweis, Prüfschritt, Quelle, Architekturhinweise und die passende `card_id`. Der bestehende Aufruf `logic_knowledge(card_id="…")` liefert die kurze Klangkarte ohne Handbuchabruf. Ein ausgefallener Link verhindert die Benutzung der Karte nicht.
- **Was liegt auf diesem Mac?** Der bestehende `logic_library`-Katalog bleibt zuständig für aufgelöste Patches, Presets, Sampler-Instrumente und Sample-Abhängigkeiten. Der getrennte lokale Metadatenexport `~/Library/Application Support/KiraBridge/logicgen/logic-library-local.json` deckt zusätzlich Apple Loops, Standard- und Nutzer-Bibliotheksordner, Step-Sequencer-Dateien und lose MIDI-Dateien im expliziten MIDI-Bibliotheksordner ab. Das ist eine datierte Beobachtung, keine dauernd aktualisierte Liste und noch kein Teil der Tool-Suche von `logic_library`. Nur Metadaten, keine Mediendateien und keine Inventardaten ins Repo.

## Eindeutige Statusgrenzen

- Eine Datei am erwarteten Ort heißt **vorhanden auf Platte**, nicht ladbar oder live geprüft. Ein Patch ist kein Plug-in: Er kann Instrument, Effekte und mehrere Einstellungen bündeln.
- Audio-, MIDI-, Pattern- und Session-Player-Loops können in der Apple-Loop-Bibliothek liegen. `.caf` und der Ordnername verraten den Typ nicht zuverlässig; `loop_type: null` heißt unbestimmt. Explizite `.mid`/`.midi` und Pattern-Dateien stehen separat. Keine Slots oder Parameter aus Dateinamen erraten.
- Notierte Klangempfehlungen, lokale Plugin-/Soundverfügbarkeit und nachgewiesene Zuordnung bzw. Automation separat lesen. Apple-Silicon- oder Formatvoraussetzungen bedeuten nicht, dass die Funktion auf einem Intel-Mac getestet wurde.

## Quellen

- [Apple: Logic Pro 12.2 – Instrumente](https://support.apple.com/guide/logicpro/instruments-introduction-lgsi6c2728cc/12.2/mac/15.6) und [Audioeffekte](https://support.apple.com/guide/logicpro/effects-overview-lgcea77399b4/12.2/mac/15.6).
- [Apple: Logic Pro Sound Library](https://support.apple.com/en-gb/125036) und [Apple Loops](https://support.apple.com/en-sa/guide/logicpro/lgcp734a05f6/mac).
- [Apple: ältere Instrumente](https://support.apple.com/guide/logicpro/legacy-instruments-overview-lgsife1e9f7b/12.2/mac/15.6): historische Instrument- und Patchkategorien separat, keine zusätzlichen Standard-Plug-in-Binärdateien.
