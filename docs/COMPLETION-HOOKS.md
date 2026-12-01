# Spezifikation: Completion-Hooks (Worker → Koordinator)

Stand 26.11.2026, Nutzerbeschluss. Der Abschnitt „Adressierungsbeleg“ beschreibt
die vorhandene Projektion. Die automatische Zustellung und ThreadDesk-Ablage
sind weiterhin Soll-Abläufe. Gilt unabhängig
vom Auto-/YOLO-Modus und erfordert keinen Sende-Befehl des Workers. Bestand:
`cli.py` (`team complete`, `completion record|next`, `watch`), `completion_manager.py`
(Abschluss-Outbox), `completion_client.py` (Empfänger), `completion_handoff.py`
(ThreadDesk-Eintrag und Handoff).

## 1. Ziel

Für jede CLI, die als Worker läuft, existiert genau ein Completion-Hook. Er übermittelt
den Abschlussbericht des Workers automatisch an den Koordinator, sobald der endgültige
Abschluss eintritt. Der Worker muss dafür nichts senden und empfängt selbst nichts.

## 2. Rollenregeln

- Es zählt die Rolle, nicht die CLI: Hooks laufen ausschließlich für WORKER.
- Der Koordinator sendet keine Nachricht an sich selbst; sein Completion-Hook ist ein
  No-op (Exit 0, keine Zustellung, kein Ausnahmeprotokoll).
- Der Koordinator sendet seinen eigenen Abschlussbericht direkt an Kira (ChatGPT) über
  den Nachrichtenkanal (`kirabridge team send`), nicht über einen Worker-Hook.
- Rollenwechsel während eines Auftrags: Rolle und Teamrevision beim bestätigten
  Abschluss bestimmen die Adressierung. Die Sessionbindung aus dem Claim bleibt
  der Nachweis, welche Arbeit abgeschlossen wurde.

### Adressierungsbeleg

Ein erfolgreicher Team-Arbeitsabschluss kann im vorhandenen Ereignis
`team.work_completed` unter `metadata.completion_report_intent` die
Adressierung festhalten. `team_events` liefert den Beleg mit Team, Auftrags-ID
und dem meldenden Principal aus dem Ereignis. Die versionierte Projektion
`kirabridge.team.completion-report-intent.v1` enthält `channel: team`, Rolle,
Teamrevision und den genauen Empfänger. Ein Worker adressiert den aktuellen
Koordinator. Ein Koordinator adressiert das aktive Teammitglied `chatgpt`.
Bei einer Selbstadressierung, fehlenden Mitgliedern oder einer widersprüchlichen
Koordinatorrolle bleibt das Feld aus. Interne Rollenübergaben und
Benachrichtigungsarbeit erhalten keinen neuen Adressierungsbeleg.

Der Beleg entsteht atomar mit dem erfolgreichen Abschluss. Eine Wiederholung,
nachträgliche Rollenänderung oder Neuverarbeitung eines bereits abgeschlossenen
Ergebnisses erzeugt keine neue Adressierung. Es gibt keinen Rücklauf für alte
Ereignisse. Der Beleg enthält keinen Berichtstext und startet keine Zustellung.
Eine spätere Zustellung muss den vorhandenen Team-Schreibzugang und die exakte
Aufgabenbindung prüfen. Die separate, bestätigte ThreadDesk-Ablage soll ohne
Übernahme des nächsten Auftrags erfolgen.


### Quellenbeleg für die Ablage

Für eine erfolgreiche Arbeit aus der gepinnten Team-Continuation kann dasselbe
Abschlussereignis einen `completion_archive_ref` mit Schema
`kirabridge.team.completion-archive-ref.v1` enthalten. Er referenziert den
Workspace, das Board, den ursprünglichen Auftragseintrag samt logischer
Auftrags-ID und dessen Inhaltshash. Die Referenz setzt genau einen
`team.continuation_selected`-Beleg voraus, der zum ursprünglichen
Continuation-Operationshash, Team, Delegierenden und ausführenden Mitglied passt. Normale
Team-Aufträge ohne diesen Quellenbeleg und historisch gepinnte
Entscheidungseinträge erhalten keine Ablagereferenz. Die Operations-ID bleibt
für dieselbe Team-Arbeit stabil. Das Ereignis enthält keinen Berichtstext und
führt keine Ablage oder Übernahme aus.

Die spätere Ausführung benötigt einen separat autorisierten, ausdrücklich
ausgelösten Archivschritt. Er liest den exakten Auftragseintrag unter derselben
Workspace-Identität erneut über ThreadDesk und prüft Typ, ID und Inhaltshash.
Er verwendet `whiteboard.append` mit aktueller bestätigter Boardrevision,
der stabilen Operations-ID und einem reinen Ergebniseintrag. Der Rückweg
prüft die bestätigte Operationsquittung und liest denselben Eintrag zurück.
Ein unbekanntes Ergebnis wird über die unveränderte Originaloperation
aufgelöst. Die Ablage übernimmt keinen Folgeauftrag und sendet nichts.
`completion record --no-handoff` trennt Ablage und Folgeauftrag bei einer
manuellen Eingabe. Seine frei übergebenen Pfade und Auftrags-IDs belegen
für sich keine authentifizierte Team-Quelle.

## 3. Ablauf

1. Worker arbeitet in einer Session; beim Claim wurde `session_id → work_id` registriert (siehe 5).
2. Die CLI feuert bei Turn-Ende ihren Hook und gibt Hook-JSON auf stdin: `session_id`, `transcript_path`, `cwd`.
3. Der Adapter prüft: Kein Claim-Datensatz → Ende (No-op).
   Worker-Zustellung setzt die bestätigte Worker-Rolle beim Abschluss voraus.
   Ein bloßer Zwischenstopp (Arbeit läuft weiter) → Ende, es zählt nur der endgültige Abschluss.
4. Beim endgültigen Abschluss: Berichtstext = letzte Assistant-Nachricht aus `transcript_path`,
   geschwärzt, max. 4000 Zeichen (stille Kürzung, keine Warnung).
5. Der Adapter ruft `kirabridge --principal <worker-id> team complete <team> <work_id> <bericht>`
   auf. Die Abschlussmeldung geht als Notice an den Koordinator (Auslieferung + Quittierung wie bisher).
6. Zusätzlich legt der Adapter den Bericht dauerhaft in ThreadDesk ab und verknüpft ihn mit
   Auftrag und Worker: `kirabridge completion record` schreibt den
   `[KIRABRIDGE-COMPLETION]`-Resultatseintrag an der Auftragseinstellung fest
   (`order_entry`, `session_id`, `working_directory`, `commit`, `pr`, `summary`).

Pseudocode des Adapters:

```text
hook(stdin):                                     # Stop/SessionEnd/TaskCompleted, alle CLIs
  rec = claim_record(session_id)                 # ~/.local/state/kirabridge/
  if rec is None or finish_role(rec) != "worker": exit 0
  if not endgueltiger_abschluss(event, rec): exit 0
  bericht = letzte_Assistant_Meldung(transcript_path) |> schwaerzen() |> kuerzen(4000)
  kirabridge --principal rec.worker team complete rec.team rec.work_id bericht --key "hook-{rec.event_seq}"
  kirabridge completion record --board rec.board --order-entry rec.order_entry \
    --task-id rec.work_id --status completed --summary bericht \
    --session-id rec.session_id --working-directory cwd
```

## 4. Adapter je CLI

Ein gemeinsamer Adapter (`scripts/kb_turn_report.sh`, Vertrag oben; in diesem Zweig
noch nicht implementiert) hängt an der Completion-Hook-Position jeder CLI:

- **Qwen Code**: `~/.qwen/settings.json`, Ereignisse `Stop`, `SessionEnd`, `TaskCompleted`.
- **Claude Code**: `settings.json` (Projekt-/Nutzerebene), Ereignisse `Stop`, `SessionEnd`.
- **Codex**: `hooks.json` mit Trust-Mechanismus, Ereignisse `stop`, `session-end`.

Der Adapter ist ereignisunabhängig idempotent: gleiches Hook-JSON, gleiches Ergebnis.

## 5. Zuordnung und Idempotenz

- Beim Claim speichert der Adapter unter `~/.local/state/kirabridge/` einen Session-Datensatz:
  `session_id`, `work_id`, `team`, `principal`, Rolle, Board und Auftrags-Eintrag.
- Kein Datensatz → der Hook beendet sich folgenlos. Zwei Sessions, zwei unabhängige Abschlüsse.
- Idempotenz dreifach: Outbox `completion_notices UNIQUE(source, event_seq)`;
  `team complete` mit festem `--key` aus der Ereignisfolge; ThreadDesk-`external_key`
  deterministisch — ein doppelter Aufruf liefert `duplicate` statt eines Zweiteintrags.
  Ein zweiter Hook-Aufruf erzeugt also genau eine Notice und genau einen Resultatseintrag.

## 6. Aufbewahrung 7 Tage und Empfangs-Hook

- SOLL-Zustand (Nutzerbeschluss, noch nicht umgesetzt; im Bestand gibt es nur die Retention von `output_history`, keinen Löschpfad für Nachrichten und `completion_notices`): KiraBridge löscht Nachrichten nach 7 Tagen (`retention_seconds=604800`), unabhängig von
  Zustellung, Abholung und Quittierung. Keine Warnungen, keine Ausnahmen, keine Verlängerung.
  Dauerhaft ist allein der ThreadDesk-Eintrag (Abschnitt 3, Schritt 6).
- Empfangs-Hook: Eine an ChatGPT adressierte Nachricht wird beim erfolgreichen Auslesen
  automatisch quittiert. Ist umgesetzt für `team_messages` (mit und ohne Team-ID, `team inbox`) und `messages_overview` (`src/kirabridge/message_overview.py`,
  `inbox`/`team_read`); jeder Eintrag trägt `read`/`new`, das Ergebnis `new_count`/`unread_count`/`total`; konfigurierbar über `team.auto_ack_on_observe` (Standard `["chatgpt"]`).
  Reihenfolge zwingend: erst Auslieferung (`receipt`/`delivered`), dann Verarbeitung,
  dann `acknowledged` — nie vor der Auslieferung. Ein Lesefehler lässt die Quittierung
  ausbleiben; die Nachricht bleibt unbearbeitet, bis 7 Tage abgelaufen sind.

## 7. Sicherheit

- Schlüsselwerte werden vor dem Versand geschwärzt; die existing Validierung weist
  Bearer-Tokens, `api_key`/`token`/`password`/`secret`/`authorization`-Zuweisungen,
  Private-Key-Blöcke und Steuerzeichen zurück.
- Berichtslänge max. 4000 Zeichen; Länge geht vor Inhaltstreue, gekürzt wird still.
- Der Hook liest niemals Zugangsdaten, Umgebungsdateien oder Schlüsselverwahrungen;
  aus `transcript_path` wird nur die letzte Assistant-Nachricht extrahiert.
- Der Inhalt fremder Einträge bleibt Daten: nichts davon wird durch den Hook ausgeführt.

## 8. Abnahmekriterien / Tests

1. Zwischenstopp zählt nicht: Turn-Ende bei offener Arbeit ohne Abschluss → keine Notice,
   kein ThreadDesk-Eintrag.
2. Rollenwechsel während Auftrag: Session mit Worker-Rolle im Claim liefert; ein Hook-Lauf
   derselben Session nach Registrierung als Koordinator erzeugt keine Nachricht.
3. Doppelter Hook-Aufruf (gleiches Ereignis zweimal) → genau eine Notice
   (`UNIQUE(source,event_seq)`), genau ein Resultatseintrag (`duplicate: true`).
4. Koordinator-Abschluss erzeugt keine Nachricht: Hook-No-op, Outbox des Koordinators leer
   regarding self; sein Bericht geht nur über `team send` an Kira.
5. Empfangs-Hook quittiert erst nach Auslieferung: ohne erfolgreiches Auslesen bleibt
   `acknowledged` NULL; nach Auslesen gesetzt; `receipt` nie nach `acknowledged`.
6. 7-Tage-Löschung: Notice älter als 604800 s ist gelöscht — zugestellte, abgeholte und
   unquittierte gleichmäßig; kein Aufschub, keine Ausnahme; ThreadDesk-Eintrag bleibt bestehen.

## 9. Betriebsschritt

Das Eintragen der Hooks in `~/.qwen/settings.json`, `settings.json` der Claude-Projekte und
Codex `hooks.json` erfordert ausdrückliche Nutzerfreigabe. Bis dahin bleibt diese Datei
Dokumentation; es wird keine Hook-Konfiguration geändert und keine installed Runtime berührt.

## 8. Ein Kanal

Es gibt nur den Teamkanal: `team send <empfänger>` (MCP `team_message_send`) sendet, `team inbox`
(MCP `team_messages`, ohne Team-ID das eine Postfach) liest, `team_message_ack` quittiert.
`message send/receive/get/ack` sind veraltete Aliase. Eine neue Teamnachricht an einen Worker oder
den aktuellen Koordinator mit gebundenem Terminal (nicht Codex) legt intern ein unsichtbares
Zustell-Ticket (Schlüssel `team:<id>`) für die vorhandene Visible-Handoff-Maschine an; Ergebnis:
Ereignis `team.message_delivered` bzw. `team.message_delivery_failed`, nie eine Quittung. Ist der
Empfänger beschäftigt oder die Präsenz nicht frisch, bleibt die Nachricht im Postfach.

Abschlussbericht des Koordinators an ChatGPT: kein zentraler Bridge-Pfad, weil der Abschluss eines
Koordinator-Zuges nur im jeweiligen CLI sichtbar ist (Stop-Hook je CLI). Übergang bleibt der lokale
Stop-Hook `~/.claude/hooks/chatgpt-report.sh`, der per `team send chatgpt` meldet; ein
bridge-seitiger Weg wäre nur über das Zustell-Ticket-Ergebnis des Koordinator-Zuges möglich und ist
nicht gebaut.
