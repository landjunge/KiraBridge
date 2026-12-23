# Apple-Steuerungskarten für den Pilot 2c58ca720475

Die drei Fälle aus #1–5 prüfen genau ein Ergebnis je Funktion. Der Lauf liest ausschließlich öffentliche App-Metadaten, Wörterbücher, SDK-Header und vorhandene Quellbelege. Er verwendet Python 3.11 mit Standardbibliothek und startet keine App. Er benötigt keine App-Freigaben. Der vorhandene Katalog unter `src/kirabridge/app_controls/apple_checks.json` bleibt unverändert.

## Wiederholen

Im Verzeichnis `scripts/apple_pilot` auf dem Mac ausführen. Für die SDK-Nachweise wird das bereits vorhandene Command-Line-Tools-SDK erwartet.

```sh
python3.11 -B run.py
python3.11 -B -m unittest -v test_pilot
```

Die Standardausgabe des ersten Befehls ist der JSON-Bericht. [result.json](result.json) enthält den archivierten Lauf. Zwei Durchläufe sollen außer `utc` und `duration_us` bei gleichem Quellen-, OS-, SDK- und App-Stand identisch sein. Exit 0 erfordert vollständige Schnittstellenbelege und bestandene synthetische Vergleiche. Eine fehlende Gerätefreigabe bleibt auch dann sichtbar. Eine abweichende Kartendatei wird vor dem Test abgewiesen.

## Datenvertrag

- [cards.json](cards.json) im Format `apple-pilot/1` enthält nur Aktion, Bundle-ID, feste Testparameter und das vorab festgelegte Soll. Drei bekannte Aktionen sind intern an Funktionen gebunden. Keine Pfade zu privaten Beständen, Skriptfelder, Plugins, Live-Schalter oder dynamischen Imports. Änderungen erfordern Review einschließlich der Testgrenzen und Aktualisierung des SHA-256 in `run.py`.
- `apple-pilot-result/1` enthält Zeitpunkt, Modus, Referenzcommit, Kartenprüfsumme und je Aktion die Eingabekarte mit Versionsbelegen, Schnittstelle, benötigten Rechten und getrennten Ergebnissen. `prior` verweist auf frühere, anders gelagerte Katalogaktionen. Ein anderer Build macht deren Belege nicht übertragbar.
- `discovery.status` meldet **gefunden** nur bei passenden öffentlichen Schnittstellenbelegen. Metadaten fehlen oder sind unklar ergibt **blockiert**. Ein SDK-Header ist kein Laufzeitbeleg.
- `synthetic` protokolliert Ist, Einzelvergleiche, zusätzliche Beobachtungen und Laufzeit der Simulation. **Synthetisch geprüft** setzt exakte Übereinstimmung und alle Kontrollfälle voraus. Falsche Werte ergeben **fehlgeschlagen**. Offline, Zeitüberschreitung und Zugriff verweigert sind separate Blocker. Die Testdauer ist keine App-Latenz.
- `mac` dokumentiert Versuche, Beobachtung und Blocker. **Am Mac bestätigt** ist für einen späteren separat freigegebenen Ergebnisnachweis reserviert. Dieser Pilot kann diese Einstufung nicht vergeben. `observed: null` bei null Versuchen ist kein leerer Suchtreffer.

## Abnahme und Grenzen

1. **Finder** nutzt zwei temporäre Dateien gleichen Namens. Dateipfad, Gerät und Inode werden wirklich verglichen. Ordner, URL-Liste, Sichtbarkeit, Aliasstatus und Zeit sind simulierte Rückmeldungen. Die vorhandene native Teilprüfung `tests/test_kiros_results_native.py` lief separat mit synthetischen Verzeichnissen. Sie prüft KirOSWorkFolder einschließlich Austausch und Symlink. Erst mit freigegebenem Testfenster und Datei einmal die Auswahl über KirOSResultsView auslösen. Binnen fünf Sekunden die sichtbare Einzelmarkierung im vereinbarten Fenster, Finder-Zielordner und Auswahl-URL samt Identität unabhängig prüfen. Keine Wiederholung bei unklarem Ausgang.
2. **Notizen** enthält das Wort nur im synthetischen Text des Solltreffers, mit zerlegtem Umlaut. Das Änderungsdatum wurde für die Simulation festgelegt. Kontrollobjekte in anderen Konten, Ordnern und Unterordnern werden ausgeschlossen. Bei gesperrtem, geteiltem oder unbekanntem Status wird kein Text gelesen. Für den Mac einen bestätigten ungeteilten Testordner und ein Testkonto mit vorhandener Automation verlangen. Das wirkliche Änderungsdatum unabhängig festhalten. Nur Titel und Änderungszeit ausgeben.
3. **Kalender** bewertet konkrete synthetische Vorkommen im offenen Zeitintervall nach dem Stichtag bis vor dem siebten Folgetag zur gleichen Uhrzeit. Gleichstand bleibt mehrdeutig. Ausgefallene Vorkommen sind als abgesagt modelliert. EventKit-Serienauflösung bleibt offen. Erst im isolierten Profil mit vorhandenem Vollzugriff die feste Testkalender-ID auflösen. Ausschließlich diesen Kalender an EventKit übergeben. Weder nil noch eine Gesamtabfrage verwenden.

Für alle drei Wege bleibt die gezielte AX-Kontrolle ein separater Ausweichweg mit vorhandenen Rechten und bestätigtem Testfenster. Keine Zuordnung allein anhand von Koordinaten oder Titeln. Frühere ICS-, HTML- und Menüprüfungen bestätigen diese drei Funktionen nicht.

## Separater Stopptest zu #9–13

Nur die neuen Fälle mit `python3.11 -B -S stop_cases.py` aus diesem Ordner ausführen.
[stop_result.json](stop_result.json) enthält das Protokoll im Format `target-stop/1`.
Exit 0 bedeutet, dass auch alle vorgeschriebenen Stopps und offenen Ergebnisse
erkannt wurden. Die beiden Bestätigungen beziehen sich ausschließlich auf das
synthetische Modell. App- und OS-Build bleiben in dieser Simulation leer.

`stop_probe.probe` erhält die erwartete Zielidentität und drei fest im Code
verdrahtete Funktionen. `focus` liefert die aktive Bindung, `perform` übernimmt
den einzigen Ausführungsversuch, `read` erhebt einen neuen Messwert unabhängig
von der Aufrufquittung. Das Ziel umfasst App, PID, Fenster, Tab und Dokument
oder Ordner. Der Titel dient nur zur Darstellung. Ein Zähler macht beobachtete
Wechsel auch nach der Rückkehr zur selben Ansicht erkennbar. Unbeobachtete
Wechsel zwischen zwei Messungen kann diese Probe nicht ausschließen.
Die Obergrenze von einem Aufruf gilt pro Probe. Es gibt keine Wiederholung
oder alternative Eingabe bei ungewissem Ausgang.

Die Finder-Simulation trennt den NSWorkspace-Aufruf von der Abfrage der aktiven
Ansicht und ihrer Auswahl. Eine Bestätigung verlangt den gebundenen Ordner
sowie genau eine passende URL und Datei-ID. Beim echten Test zusätzlich die
Sichtbarkeit und Zeitgrenze aus #9 prüfen. Für einen späteren Windows-Piloten
dieselbe Probe mit Prozess, HWND, Tab und Ordner bzw. Dokument belegen.
Für Explorer sind Shell-Aufruf und Auswahl der gebundenen Ansicht getrennte
Schritte. Windows-Adapter und eine echte Geräteabnahme bleiben offen.
