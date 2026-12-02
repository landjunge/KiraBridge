# Vorabprüfung und Diagnose · 0.5.2 · 18.10.2026

Auftrag nach der lokalen Reparatur: konkrete Voraussetzungen vor Arbeitsbeginn
und nachvollziehbare Fehler anhand der **bestehenden** Task-/Event-/Auditdaten.
Keine zweite Logdatei, keine neue Taskzustandsmaschine, keine neuen Rechte oder
externen Gegenstellen. Die bestätigte ChatGPT-Dateiabnahme
`chatgpt-file-verification-20261018-1311` bleibt unverändert erhalten und wird
nicht erneut ausgeführt. Repository weiterhin privat; Lizenz/Veröffentlichung
sind ausdrücklich unentschieden.

## Vor Beginn eines Arbeitsablaufs

Bestehendes MCP-Tool **`bridge_readiness`** mit den tatsächlich benötigten
`read_paths`, `executables`, `operations` und einer eigenen `workflow_id` aufrufen.
Operationsrechte werden gegen genau den authentifizierten Principal geprüft;
Clipboard-Lesung/-Schreiben prüft nur die Backend-Voraussetzung, keinen Inhalt.
Die Auswahl ist der Vertrag der Prüfung: Nicht angegebene Ressourcen oder die
Funktion eines fremden Diensts werden daraus nicht abgeleitet. Lokaler Weg:

```sh
kirabridge --principal chatgpt readiness \
  --workflow-id project-review-20261018 \
  --read-path /Users/landjunge/KiraBridge/README.md \
  --operation file.read --operation terminal.execute \
  --executable /usr/bin/osascript
```

Der CLI-Abgleich erkennt zusätzlich Abweichungen zwischen laufendem Dienst und
lokalem Quell-/Konfigurationsstand. `requested_prerequisites_ready=false` oder
CLI-Exit1 verlangt zuerst die genannte Korrektur. Ein konkreter Workflow mit
fehlender Audit-Aufzeichnung wird ebenfalls nicht grün ausgegeben. Ohne
Anforderungen bleibt das Ergebnis `null`. Die Abfrage führt kein Tool, keinen
Prozess und keine Dateiinhaltslesung aus. Mit `workflow_id` speichert sie einen
begrenzten Metadatenbeleg in der vorhandenen Audit-Kette.

Zusätzlich prüft der Dispatcher **jeden neuen Task vor dem Operationsstart**:
Dateilesung/-liste, verändernde Elternpfade, Terminalprogramm und CWD bzw.
Agenten-CWD. Ablehnung bleibt `failed`, mit tatsächlicher Annahmezeit und
`started=null`; Annahme ist keine Ausführung. Eine Capabilityprüfung allein
belegt keine erfolgreiche Programmausführung oder fremde Anmeldung. Die echten
Manager prüfen weiterhin unmittelbar bei Verwendung, weil Dateien und Rechte
sich nach der Vorabprüfung ändern können. Anfragehashes, Grants und
Idempotenzschlüssel bleiben unverändert; fertige alte Tasks laufen nicht neu.

## Fehlerbericht aus vorhandenen Daten

**`task_get`** ergänzt für failed/unknown/blocked einen kompakten `diagnostic`-
Block. **`task_diagnose`** liefert nur die reduzierte Diagnose für einen eigenen
Task; fremde Principals bleiben ausgeschlossen. Lokaler, rein lesender Weg:

```sh
kirabridge --principal chatgpt diagnose codex-open-review-read-20261018-1243
```

Der Bericht enthält Vorgangs-/Taskkennung, Berichtszeit, Operation/Fehlercode,
persistierte Annahme-/Start-/Abschlusszeiten, Quittung und tatsächlichen Status,
Ausführungsruntime mit Version/Konfigurations-/Quellfingerabdrücken sowie
Auditreferenzen zur Vorabprüfung und beobachteten Verbindung. Die lesende Runtime
ist getrennt. Bei historischen Tasks ohne Runtimebeleg bleibt die damalige
Ausführungsruntime **unbekannt**. `unknown` ist kein erfolgreicher Abschluss.
Abgewiesene Einreichungen vor Persistierung erhalten einen gesonderten Bericht,
ohne eine Annahme zu erfinden. Bei vorhandener eigener Task-ID wird der bereits
gespeicherte Zustand berücksichtigt. Transportfehler berichten den fremden
Taskzustand als unbekannt, nicht als nachweislich ungestartet.

Kein `args`, Prompt, Dateiinhalt, Kommandozeilenargument oder roher Exceptiontext
im Diagnose-/Beobachtungsbeleg. Taskinhalt bleibt im bisherigen privaten
Taskstore und den ausdrücklich autorisierten normalen Dateiwerkzeugen verfügbar.
Benötigte Pfade werden nur in der angeforderten Bereitschaftsantwort konkret
gezeigt; im Audit stehen Ressourcenfingerabdrücke. Hashes sind Zuordnungshilfen,
keine Behauptung vollständiger Anonymität.

## Verbindung und tatsächliches Laden

Eigene MCP-Clientkomponenten beobachten `connect.started`, geöffneten
Transportkontext, `initialize.started`, dessen Antwort, `initialized.sent`,
Bereitschaft, Aufruf/Antwort oder unklaren Ausgang, Abbruch und Schließen.
Gemeinsame Verbindungskennung und Vorgängerkennung ordnen einen Reconnect zu;
Taskkennungen verbinden Toolaufrufe mit vorhandenen Belegen. `initialized.sent`
bedeutet Rückkehr des SDK-Sendens, **keine fremde Empfangsbestätigung**.
HTTP-Kontextöffnung ist kein behaupteter TLS-/Endpunkt-Funktionstest.

Diese Beobachtung gilt insbesondere für den eigenen lokalen Proxy→Dispatcher
und eigene CLI-MCP-Verbindungen. Native Tunnel-/Cloud-/Frontend-Ereignisse, die
hier nicht beobachtbar sind, bleiben `unknown`. Alte bereits laufende fremde
CLI-Proxies werden nicht beendet oder rückwirkend instrumentiert. Kein
globaler ChatGPT-Trace aus lokalen Kennungen konstruiert.

Der Dispatcher hält tatsächliches Laden unter `diagnostic.runtime.loaded` in
derselben Audit-Kette fest: Runtimekennung, vorheriger Ladebeleg, Dateihash der
Konfiguration, Hash wirksamer Werte, Quellhash und Änderungsunterschiede. Ein
CLI-Abgleich einer abweichenden lokalen Datei erzeugt `config.observed_drift`;
das behauptet noch kein Laden. Wer eine außerhalb der Bridge bearbeitete Datei
geändert hat, bleibt unbekannt. Keine Tokens oder vollständigen Configpfade
werden in diesen Metadaten gespeichert.

## Begrenzung, Rotation und Aufbewahrung

Die aktuelle Aufbewahrung verwendet folgende Standardwerte:

```toml
[diagnostics]
enabled = true
max_records = 5000
```

Ältere Konfigurationen bleiben lesbar. Werte über 5.000 werden bei der
Aufbewahrung auf 5.000 begrenzt. `max_events_per_day` ist ein Kompatibilitätsfeld.
Diagnosemetadaten sind auf 4.096 Bytes pro Eintrag begrenzt. Erfolgreiche
MCP-Routineprüfungen ohne Zustandsänderung werden nur im Arbeitsspeicher
verarbeitet. Fehler, beobachtete Zustandsänderungen und explizite Aufrufe
liefern weiterhin Diagnoseeinträge. Task-, Freigabe- und Aktionsbelege folgen
ihrer bestehenden Aufbewahrung. Der Health-Status zeigt Archivierungsfehler.

Die SQLite-Migration auf Schema 3 verschiebt den ältesten Diagnosealtbestand
mit Originalsequenzen und Hashes in das Archiv. Dieselbe Transaktion liest die
Archivkopie zurück und entfernt erst danach die aktiven Zeilen. Der Dispatcher
bereinigt archivierte Inhalte nach sieben Tagen und belegt die Sequenz- und
Hashgrenzen mit einem Eintrag der bestehenden Auditkette. Alte JSONL-Segmente
werden anhand ihrer Daten und vorhandenen Auditanker geprüft. Ihre Bereinigung
erhält ebenfalls einen Beleg.

Ein begrenzter Export der Auditkette ist weiterhin möglich.

```sh
kirabridge audit --export /absoluter/privater/ordner/audit-0001.json --after 0 --limit 500
```

Der Export enthält bis zu 1.000 Datensätze oder Bereichsbelege und etwa 1 MB
pro privater Datei. Verfügbare Datensätze behalten Originalsequenzen und Hashes.
Für abgelaufene Bereiche nennt `expired_ranges` die Hashgrenzen und die Sequenz
des Auditbelegs. `next_cursor` setzt den Export nach dem letzten erfassten
Datensatz oder Bereich fort.

## Grenzen und Rückweg

Verbindungsfehler wiederholen niemals automatisch einen unklaren Schreibauftrag.
Zuerst ursprüngliche Task-ID lesen; neue Verbindung ist kein neuer Auftrag.
Gezielte Tests decken die bisherigen Pfad-/Programmfehler, Ownergrenzen,
Initialisierungstimeout, verlorene Antwort nach dauerhafter Annahme, Reconnect,
Budget/Export, Quellenzuordnung und Metadatensparsamkeit ab. Keine erneute
Hilfezentrum-/Provider-/Grok-Arbeit und kein erneuter ChatGPT-Dateiabnahmelauf.

Der Installer sichert die Datenbank beim Wechsel von Schema 2 auf 3. Scheitert
die Migration vor dem Commit, kann der vorherige Dienst Schema 2 weiter öffnen.
Nach bestätigtem Commit erfordert die Live-Datenbank einen Schema-3-fähigen
Quellstand. Der Rückweg stellt Startdateien und Dienstdefinitionen nur für einen
kompatiblen Quellstand wieder her und bewahrt die Live-Datenbank sowie das
Installationsjournal für die Wiederaufnahme.
## Aktiviert und belegt

Quellpin `500693049f3ce28873f2df24f9280248c9d8b9a6` (enthält die neuen
Betreiberanforderungen unverändert). Die vorhandene [CI, Lauf39124594540](https://github.com/landjunge/KiraBridge/actions/runs/39124594540)
hat alle drei macOS-/Ubuntu-/Python-Kombinationen einschließlich Paketbau bestanden.
Die zehn neuen gezielten Diagnosefälle und acht betroffenen Kompatibilitätsfälle
sind lokal bestanden; kein erneuter unveränderter Gesamtlauf.

Dispatcher0.5.2 und der eigene bestehende Tunnel-Proxy wurden bei leerer Task-/
Empfängerqueue aktiviert. Laufender Quellhash und geladene Konfiguration stimmen
mit dem lokalen Pin überein. Positiver konkreter Workflow-Preflight für README,
`file.read` und vorhandenes `osascript` ist auditbelegt. Ein neuer negativer
Aufruf über die verbundene App (`diagnostic-denied-read-20261018`) wurde angenommen,
aber vor dem Start mit `path_denied` zurückgewiesen: Versuch1, Runtimefingerabdruck
und gemeinsame Verbindungs-/Initialize-Referenzen in [der reduzierten Diagnose](evidence/diagnostics-2026-10-18.json).
Das ist kein neuer ChatGPT-Dateiabnahmelauf; dessen bestehender bestätigter
Datensatz bleibt unverändert.

[Erhaltungsbeleg](evidence/diagnostics-preservation-2026-10-18.json): alle229
vorherigen Taskzeilen unverändert, Konfiguration/Credentials/Runtime-Key/
Tunnelprofil bytegleich, Auditkette gültig. Historische cat-Ablehnung nur gelesen,
nicht wieder ausgeführt; damalige Runtime korrekt unbekannt. Unterbrechung und
verlorene Antwort nach Annahme wurden isoliert geprüft, nicht durch absichtliches
Abbrechen fremder realer Aufträge. Budget/Export isoliert geprüft; kein produktiver
Beleg gelöscht. Keine Garantie dauerhafter Tunnel- oder Kontoverfügbarkeit.
