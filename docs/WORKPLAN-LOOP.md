# Workplan Loop

Das Modul prüft live bestätigte Antworten aus der adressierten nativen Codex-Sitzung von KiraBridge. Es kann derselben Sitzung nach einem offenen Arbeitsschritt genau einmal `Weitermachen` übergeben. Fertigstellung beendet den Lauf. Eine bestätigte Blockade pausiert ihn. Ein neuer ausdrücklich gestarteter Arbeitsauftrag kann einen neuen Lauf beginnen.

## Konfiguration

Ohne den Eintrag bleibt das Modul aus. Der Pilot unterstützt die bestehende native Codex-Root-Bindung unter macOS mit einem lokalen ThreadDesk-JSON- oder SQLite-Workspace. Die vorhandene Sitzung muss geladen sein. Der Einstieg erfolgt über einen adressierten Auftrag oder durch die ausdrückliche Armierung eines gerade aktiven Turns. `bridge_health.workplan_loop` zeigt die konfigurierte Verfügbarkeit.

Die Werte in diesem Ausschnitt sind Platzhalter. Verwende die kanonischen absoluten Workspace-Pfade, die IDs der vorhandenen `visible_handoffs.native_codex`-Bindung und die ausdrücklich gewählte Whiteboard-ID.

```json
{
  "workplan_loop": {
    "cli": {
      "codex": {
        "workspace": "/Users/example/Projects/repository",
        "threaddesk_workspace": "/Users/example/ThreadDesk/workspace",
        "whiteboard_id": "a1b2c3d4e5f6",
        "thread_id": "11111111-1111-7111-8111-111111111111",
        "session_id": "22222222-2222-7222-8222-222222222222"
      }
    }
  }
}
```

Für SQLite muss `threaddesk.storage` auf `"sqlite"` stehen und der autorisierte dynamische ThreadDesk-Leseproxy aktiviert sein. Ergänze im Codex-Profil `threaddesk_workspace_id` mit der Workspace-ID aus dem ThreadDesk-Owner-Katalog. Der bereits verbundene Owner muss `whiteboard.workplan_status` als Leseoperation anbieten. KiraBridge prüft die Workspace-ID, den vom Owner gemeldeten SQLite-Store und die vollständige Statusantwort. Ein älterer, nicht verbundener oder gewechselter Owner lässt den Turn ohne Folgeeingabe enden. Für JSON entfällt `threaddesk_workspace_id`.

Der ursprüngliche adressierte Auftrag muss eine Antwort anfordern. Für die spätere Eingabe gelten die aktuellen automatischen Freigaben für `agent.execute` und `session.input` einschließlich des bestehenden Eingabepuffers. Zusätzlich prüft KiraBridge `session.inspect` und `threaddesk.read`.

## Bereits aktiven Turn armieren

Der Betreiber kann im Codex-Profil optional `arm_principal` auf die exakte KiraBridge-Identität setzen, die einen aktiven Turn armieren darf. Diese Identität benötigt dieselben Freigaben wie der adressierte Einstieg. Der Statusautor ruft während des gewünschten Turns `workplan_loop_arm` ohne Argumente auf. Die Antwort liefert die serverseitig beobachteten IDs `thread_id`, `session_id`, `turn_id` und `whiteboard_id`. Schreibe erst danach den Status für diese Turn-ID. Für die von KiraBridge ausgelösten Folgeturns reicht `workplan_loop_context`.

Die Armierung gilt einmalig für den aktuell beobachteten Turn auf derselben Hostgeneration. Sie eröffnet eine begrenzte Live-Beobachtung. Die Antwort muss zu genau einer eindeutigen Textnachricht im Turn gehören. Verbindungsabbruch, Ablauf oder ein wechselnder Scope beenden den Einstieg. Der genehmigte Principal autorisiert den Turn zur Fortsetzung. Die Herkunft der Eingabe in TUI oder API spielt dabei keine Rolle.

## Status pro Antwortturn

Der Read `workplan_loop_context` liefert `thread_id`, `session_id`, `turn_id` und `whiteboard_id` aus der vergebenen nativen Sitzung. Die bestehende ThreadDesk-Operation `whiteboard.append` speichert am zurückgegebenen Whiteboard genau einen eindeutigen Status als strukturierte Entry-Metadaten. Verwende für den Beitrag `entry_type: "note"` und für die Entscheidung das Feld `state` in den Metadaten.

```json
{
  "workplan_loop": {
    "version": 1,
    "thread_id": "11111111-1111-7111-8111-111111111111",
    "session_id": "22222222-2222-7222-8222-222222222222",
    "turn_id": "<turn_id aus workplan_loop_context>",
    "state": "open"
  }
}
```

| Planstatus | Exakte letzte Antwortzeile | Ergebnis |
| --- | --- | --- |
| `open` | `Auftrag nicht abgearbeitet` | Einmalig `Weitermachen`, sobald dieselbe Sitzung nachweislich eingabebereit ist. |
| `blocked` | Eine der beiden vorgesehenen Schlusszeilen | Pause. |
| `completed` | `Auftrag erledigt` | Lauf beendet. |

Der Beitrag muss nach der bestätigten Eingabeannahme oder der ausdrücklichen Armierung des zugehörigen Turns entstanden sein. Ein einzelner abschließender Zeilenumbruch als LF oder CRLF ist zulässig. Formatierung, Leerzeichen, zusätzliche Leerzeilen, fehlende oder widersprüchliche Statusbelege führen zu keiner Folgeeingabe.

Die Entscheidung liegt atomar im vorhandenen KiraBridge-Store. Die vorhandene native Eingaberoute prüft Hostgeneration, Root, Workspace, letzten abgeschlossenen Turn und Eingabebereitschaft unmittelbar vor dem Absenden. Ein unklarer Ausgang bleibt verbraucht. Im selben Bridge-Prozess können Nativeingaben auf dieselbe Root nur nacheinander versucht werden. Codex bietet für `turn/start` keine atomare Bedingung auf den zuletzt abgeschlossenen Turn. Ein externer TUI-Client oder ein anderer Prozess kann daher zwischen der letzten Prüfung und der RPC-Annahme einen eigenen Turn beginnen.
