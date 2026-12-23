# Logic-Bibliothek für KiraBridge

## Zwei unterschiedliche Fragen

- **Was kann Logic Pro 12.2 grundsätzlich?** `logic-12.2-stock-catalog.json` enthält Namen, Typ, Funktion, Reglerhinweis, Prüfschritt, Quelle, Architekturhinweise und die passende `card_id`. Der bestehende Aufruf `logic_knowledge(card_id="…")` liefert die kurze Klangkarte ohne Handbuchabruf. Ein ausgefallener Link verhindert die Benutzung der Karte nicht.
- **Was liegt auf diesem Mac?** `logic_library` nutzt den lokalen SQLite-Katalog im KiraBridge-Benutzerprofil für Patches, Presets, Sampler-Instrumente und Sample-Abhängigkeiten; zusätzlich gibt es Treffer für Apple Loops, MIDI-Dateien, Step-Sequencer-Dateien, Projektvorlagen und AU-Komponenten. Der ältere separate JSON-Export ist nur eine Momentaufnahme, nicht die Quelle der neuen Suche. Neu erfasste persönliche Metadaten und Zusatzordner liefert das Tool nur in den für den Aufrufer freigegebenen Pfaden.

## Modell für den automatischen Abgleich

- **Werkswissen:** Logic-Version und Build kommen aus der installierten App. Ein mitgelieferter, passender Katalog liefert die Offline-Klangkarten. Gibt es für die Version noch keinen Katalog, bleiben erkannte Neuerungen als lokal entdeckt gekennzeichnet; die nächstgelegene Versionsdokumentation wird nicht als Beleg ausgegeben. Ein Werks-Preset-Ordner ist ein Fundhinweis, keine vollständige Liste aller internen Werkzeuge.
- **Persönlicher Bestand:** Der Index auf diesem Mac erfasst Metadaten von Sounds, Audiodateien, Instrumenten, Plug-ins und MIDI-Inhalten aus den vorgesehenen Bibliotheken. Zusatzordner auf internen Laufwerken sind gezielt konfigurierbar; externe Datenträger und Symlinks werden nicht automatisch durchlaufen. Frühere Treffer unter nicht erreichbaren Quellen bleiben erhalten und werden als nicht verfügbar markiert, statt als gelöscht zu gelten. Es werden keine Medien kopiert und keine persönlichen Bestandsdaten ins Repository übernommen.
- **Live-Nachweis:** Ein Dokumentationstreffer, eine installierte Komponente und ein nachgewiesenes Mapping in Logic sind drei verschiedene Dinge. Der Katalog soll keine automatische Steuerbarkeit aus Namen, Plist oder Presets ableiten.

## Einstieg für Agenten

- `logic_library(status=true)`: erkannte Logic-Version und Build, Status des Werksprofils und Stand des letzten Abgleichs.
- `logic_library(kind="stock", query="Tape Delay")`: Werkzeug im passenden Werksprofil finden; für die Kurzfassung die `card_id` mit `logic_knowledge` aufrufen.
- `logic_library(kind="midi_file", query="…")`: lokal verfügbare MIDI-Dateien suchen. Weitere Filter sind `apple_loop`, `pattern`, `project_template` und `au_component`; die bisherigen Filter bleiben bestehen.
- Automatischer Abgleich beim ersten Zugriff und danach bei Bedarf: Versions-/Buildwechsel sofort beim nächsten Zugriff, reguläre Änderungen beim nächsten Zugriff nach fünf Minuten seit dem letzten Abgleich. Über MCP bleibt das Werksprofil sofort lesbar. `sync.state="indexing"` bedeutet, dass nur der vorige lokale Stand oder noch keine persönlichen Treffer vorliegen; erst `ready` ist der abgeschlossene Abgleich. `failed` steht für einen nicht abgeschlossenen Scan. Keine dauernde Suche über das ganze Home oder in Logic-Projekten. Für Dateiänderungen wird vorhandene Metadatenarbeit wiederverwendet.

## Separat installierbare Apple-Soundpakete

- `logic_library(kind="sound_pack", query="Visions")` sucht nach einem Apple-Paket. Wenn kein Paketname passt, kann ein exakter Name eines belegten Paketmitglieds zum zuständigen Paket führen. Beispiel: `Abandoned Warehouse Bass` verweist auf `Visions`. Mit der Treffer-ID im Feld `catalog_id` liest du die lokalen Nachweise und Beispiele des konkreten Pakets.
- `logic_library(catalog_id="…", alternatives=true)` liefert bei belegter Kategorie Kandidaten, ohne den Projektplan zu ändern. Für ein konkretes Preset bleiben Typ und genaue lokale Klangfamilie maßgeblich; ein anderes Apple-Paket derselben Kategorie ist kein garantierter Klangersatz.
- Das Apple-Verzeichnis beschreibt Paketname, Kategorie und belegte Verknüpfungen zu Werksinhalten. KiraBridge liest die bereits vorhandenen Apple-Metadaten vor Ort. Weder der allgemeine Apple-Katalog als Rohdatei noch persönliche Dateinamen oder Inhalte werden exportiert oder veröffentlicht.
- Versionsgebundene ältere Apple-Kataloge und aktuelle Paketdefinitionen sind getrennte Quellen. Aus dem älteren Katalog werden explizite Gruppen für Sound- und Producer-Packs, Alchemy, Drums, Orchester und Weltinstrumente übernommen; das ist keine vollständige Live-Ansicht des heutigen Downloads-Angebots. Ähnlich klingende Paket- und Dateinamen ersetzen keine eindeutige Verbindung.
- Pro Treffer unterscheiden: **von Apple gelistet**, **lokal belegt** (geprüfte Mitglieder oder andere konkrete Installationsbelege) und **Update belegt** (vergleichbare Versionsangaben für dieselbe Kennung). Fehlt ein Nachweis, gilt **unbekannt**; eine Listung ist weder Installations- noch Aktualitätsbeweis.
- Für einen Song zuerst passende, lokal belegte Presets/Sounds anbieten. Fehlt der gewünschte Klang, Alternativen derselben Kategorie vorschlagen, nicht automatisch einsetzen. KiraBridge lädt, installiert und löscht dabei keine Soundpakete. Für eine bewusste Installation siehe [Apples Logic-12.2-Anleitung zu Soundpaketen](https://support.apple.com/en-euro/guide/logicpro/lgcp8b3abc1c/12.2/mac/15.6).

## Eindeutige Statusgrenzen

- Eine Datei am erwarteten Ort heißt **vorhanden auf Platte**, nicht ladbar oder live geprüft. Ein Patch ist kein Plug-in: Er kann Instrument, Effekte und mehrere Einstellungen bündeln.
- Audio-, MIDI-, Pattern- und Session-Player-Loops können in der Apple-Loop-Bibliothek liegen. `.caf` und der Ordnername verraten den Typ nicht zuverlässig; `loop_type: null` heißt unbestimmt. Explizite `.mid`/`.midi` und Pattern-Dateien stehen separat. Keine Slots oder Parameter aus Dateinamen erraten.
- Notierte Klangempfehlungen, lokale Plugin-/Soundverfügbarkeit und nachgewiesene Zuordnung bzw. Automation separat lesen. Apple-Silicon- oder Formatvoraussetzungen bedeuten nicht, dass die Funktion auf einem Intel-Mac getestet wurde.

## Quellen

- [Apple: Logic Pro 12.2 – Instrumente](https://support.apple.com/guide/logicpro/instruments-introduction-lgsi6c2728cc/12.2/mac/15.6) und [Audioeffekte](https://support.apple.com/guide/logicpro/effects-overview-lgcea77399b4/12.2/mac/15.6).
- [Apple: Logic Pro Sound Library](https://support.apple.com/en-gb/125036) und [Apple Loops](https://support.apple.com/en-sa/guide/logicpro/lgcp734a05f6/mac).
- [Apple: ältere Instrumente](https://support.apple.com/guide/logicpro/legacy-instruments-overview-lgsife1e9f7b/12.2/mac/15.6): historische Instrument- und Patchkategorien separat, keine zusätzlichen Standard-Plug-in-Binärdateien.
