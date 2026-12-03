# Workplan Loop

Das Modul prüft live bestätigte Antworten aus der zugewiesenen nativen CLI-Sitzung. Es kann derselben Sitzung nach einem offenen Arbeitsschritt genau einmal `Weitermachen` übergeben. Fertigstellung beendet den Lauf. Eine bestätigte Blockade pausiert ihn. Ein neuer ausdrücklich gestarteter Arbeitsauftrag kann einen neuen Lauf beginnen.

## Unterstützte Zuweisungen

| CLI | Freigegebener nativer Pfad |
| --- | --- |
| Codex | Zugewiesene Root-Sitzung unter macOS |
| Qwen Code 0.28.6 | Zugewiesene sichtbare Sitzung unter macOS |
| Claude Code 2.1.335 | Zugewiesene sichtbare Sonnet-Sitzung unter macOS mit niedrigem Aufwand |
| OpenCode 1.4.4 | Zugewiesene sichtbare Sitzung mit privatem Backend unter macOS |
| Grok Build 1.0.94 alpha (`49fbe53cca3a`) | Geprüfte macOS-Intel-Binärdatei mit dem unten genannten SHA-256 |

## ThreadDesk-Owner für sichtbare Sitzungen

Für Qwen, Claude, Grok und OpenCode ist die exakte `threaddesk_workspace_id` aus dem Owner-Katalog bei JSON und SQLite erforderlich. Der dynamische ThreadDesk-Leseproxy muss freigegeben sein. Der bereits verbundene Owner muss `whiteboard.workplan_status` anbieten und denselben Store-Typ wie `threaddesk.storage` bestätigen. Bei fehlendem oder wechselndem Anschluss, abweichendem Store-Typ oder unbekannter Antwort unterbleibt die Folgeeingabe.

## Codex-Konfiguration

Ohne den Eintrag bleibt das Modul aus. Der Pilot unterstützt die bestehende native Codex-Root-Bindung unter macOS mit einem lokalen ThreadDesk-JSON- oder SQLite-Workspace. Die vorhandene Sitzung muss geladen sein. Der Einstieg erfolgt über einen adressierten Auftrag oder durch die ausdrückliche Armierung eines gerade aktiven Turns. `bridge_health.workplan_loop` zeigt die konfigurierte Verfügbarkeit.

Die Werte in diesem Ausschnitt sind Platzhalter. Verwende die kanonischen absoluten Workspace-Pfade, die IDs der vorhandenen `visible_handoffs.native_codex`-Bindung und die ausdrücklich gewählte Whiteboard-ID.

Mit `enabled: false` im Codex-Profil deaktivierst du den Loop und behältst
die gebundenen IDs. Bestehende Profile ohne dieses Feld bleiben aktiviert.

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

Für SQLite muss `threaddesk.storage` auf `"sqlite"` stehen und der autorisierte dynamische ThreadDesk-Leseproxy aktiviert sein. Ergänze im Codex-Profil `threaddesk_workspace_id` mit der Workspace-ID aus dem ThreadDesk-Owner-Katalog. Der bereits verbundene Owner muss `whiteboard.workplan_status` als Leseoperation anbieten. KiraBridge prüft die Workspace-ID, den vom Owner gemeldeten SQLite-Store und die vollständige Statusantwort. Ein älterer, nicht verbundener oder gewechselter Owner lässt den Turn ohne Folgeeingabe enden. Im Codex-Profil entfällt `threaddesk_workspace_id` für JSON.

Der ursprüngliche adressierte Auftrag muss eine Antwort anfordern. Für die spätere Eingabe gelten die aktuellen automatischen Freigaben für `agent.execute` und `session.input` einschließlich des bestehenden Eingabepuffers. Zusätzlich prüft KiraBridge `session.inspect` und `threaddesk.read`.

## Bereits aktiven Turn armieren

Der Betreiber kann im Codex-Profil optional `arm_principal` auf die exakte KiraBridge-Identität setzen, die einen aktiven Turn armieren darf. Diese Identität benötigt dieselben Freigaben wie der adressierte Einstieg. Der Statusautor ruft während des gewünschten Turns `workplan_loop_arm` ohne Argumente auf. Die Antwort liefert die serverseitig beobachteten IDs `thread_id`, `session_id`, `turn_id` und `whiteboard_id`. Schreibe erst danach den Status für diese Turn-ID. Für die von KiraBridge ausgelösten Folgeturns reicht `workplan_loop_context`.

Die Armierung gilt einmalig für den aktuell beobachteten Turn auf derselben Hostgeneration. Sie eröffnet eine begrenzte Live-Beobachtung. Die Antwort muss zu genau einer eindeutigen Textnachricht im Turn gehören. Verbindungsabbruch, Ablauf oder ein wechselnder Scope beenden den Einstieg. Der genehmigte Principal autorisiert den Turn zur Fortsetzung. Die Herkunft der Eingabe in TUI oder API spielt dabei keine Rolle.

## Qwen Code 0.28.6

Für Qwen unter macOS beginnt der Workplan mit einer ausdrücklich gebundenen
sichtbaren Sitzung und einem verbundenen ThreadDesk-Owner mit JSON oder SQLite. Das optionale
`[workplan_loop.qwen]`-Profil enthält `principal`, die bestehende
`host_session` (zum Beispiel `qwen#2`), Qwens `native_session`, das exakt
gewählte `model`, den absoluten kanonischen `workspace` und Qwens absoluten
`transcript_path`. `kirabridge workplan-loop qwen-binding` zeigt `pane_id`,
`expected_pid`, `agent_pid` und `generation` für die vorhandene native
Zuweisung. Übernimm diese vier Werte gemeinsam. `whiteboard_id`,
`threaddesk_workspace` und `threaddesk_workspace_id` binden den Status an den
bereits verbundenen ThreadDesk-Owner.

Die zugewiesene Qwen-Sitzung und ihr KiraBridge-MCP-Client verwenden die bereits
ausgestellte Sitzungsdatei über `KIRABRIDGE_SESSION_FILE`.
`kirabridge workplan-loop qwen-settings --launcher /absolut/kirabridge` gibt
einen Hook-Ausschnitt für die ausdrücklich gewählte Projektkonfiguration aus.
Füge ihn in die dortige `.qwen/settings.json` ein und genehmige die Hooks in
Qwen. Das Erzeugen des Ausschnitts verändert keine Konfiguration. Der Hook
öffnet eine Bridge-Verbindung ausschließlich mit der zugewiesenen
Sitzungsidentität. Ohne passende Sitzungsdatei bleibt er stumm.

Schalte den Lauf aus einer lokalen Betreiber-Shell mit
`kirabridge workplan-loop qwen-on` ein und mit `qwen-off` aus.
`qwen-status` zeigt die Konfiguration und den Schalterzustand. Ein Neustart
der Bridge lässt den Schalter aus. Schreibe den Boardstatus während des
aktiven Qwen-Turns mit den IDs aus `workplan_loop_context`.

Der native `UserPromptSubmit` bindet die Prompt-ID. `Stop` liefert die
Schlussantwort, und der nachgelagerte native `idle_prompt`-Hook löst die
einmalige Prüfung aus. KiraBridge kontrolliert den aktuellen letzten Prompt
und die Antwort im Transkript, den gespeicherten Boardstatus, die aktuelle
Prozessgeneration und das leere Eingabefeld. Vor dem einmaligen Return
verifiziert die lokale Terminalroute die tatsächlich eingefügte Eingabe
und prüft den Owner-Status erneut. Eine bestätigte Statusänderung meldet
`workplan_status_changed` und verhindert den Return. Das bereits eingefügte
Literal kann dann als ungesendeter Entwurf sichtbar bleiben.
Fehlende, überholte oder widersprüchliche Belege beenden diesen Versuch.

## Claude Code 2.1.335 mit Sonnet und niedrigem Aufwand

Das optionale Profil `[workplan_loop.claude]` verwendet dieselben Felder wie
das Qwen-Profil. Wähle die private `host_session` der Form `claude#2`, die
native Claude-Sitzungs-UUID und ihren vorhandenen privaten JSONL-Transkriptpfad.
Das Profil verwendet die als `local` zugewiesene sichtbare Claude-Sitzung.
`kirabridge workplan-loop claude-binding` gibt die vier Werte für das zugewiesene
Terminal und seine Prozessgeneration aus. Setze `model` auf die exakte Sonnet-ID
der Sitzung und starte diese mit `--effort low`. Der bestehende ThreadDesk-Owner
muss für diesen sichtbaren Pfad JSON oder SQLite verwenden.

Erzeuge mit `kirabridge workplan-loop claude-settings --launcher /absolut/kirabridge`
einen Hook-Ausschnitt für die private Settings-Datei. Übergib diese Datei beim
Start der ausgewählten Claude-Sitzung mit `--settings /absolut/private-settings.json`.
Die Hook-Prozesse und der MCP-Client dieser Sitzung verwenden dieselbe bereits
ausgestellte `KIRABRIDGE_SESSION_FILE`. Der lokale Betreiber aktiviert den
gebundenen Pfad mit `claude-on` und schaltet ihn mit `claude-off` ab.
`claude-status` zeigt den Schalterzustand. Beim Start der Bridge ist er aus.

Schreibe den Status während der laufenden Antwort mit den IDs aus
`workplan_loop_context`. Claude liefert die gleiche native Prompt-ID in
`UserPromptSubmit`, `Stop` und `Notification idle_prompt`. Nach ungefähr einer
Minute ohne neue Eingabe oder weiterlaufenden Hintergrundagenten kann das
native Idle-Ereignis eintreffen. Erst dann prüft KiraBridge die abschließende
Root-Antwort im Transkript, den Status, die Prozessgeneration und das leere
Eingabefeld. Fehlt das Idle-Ereignis oder der passende Nachweis, endet der
Versuch ohne Folgeeingabe.

Für die native Terminal-Abnahme steht
`scripts/accept_workplan_visible_native.py --agent claude --executable /absolut/claude --threaddesk-source /absolut/ThreadDesk/src --threaddesk-python /absolut/ThreadDesk/.venv/bin/python --open-owned-terminal`
bereit. Für Qwen ersetze den Adapter und den Programmpfad. Führe diesen Test
in einer abgestimmten macOS-Sitzung aus. Er öffnet ein eigenes Terminalfenster,
verwendet ein temporäres Home und einen synthetischen Modellserver auf
Loopback. Der Workplan liest seine Statusbelege vom privaten
ThreadDesk-SQLite-Peer. Die Abnahme erfasst einen echten Paste, einen Return
und den daraus entstandenen nativen Folgeprompt.

## OpenCode 1.4.4

OpenCode nutzt einen ausdrücklich zugeordneten lokalen HTTP-V1-Server, eine
sichtbar zugewiesene TUI und ein privates Einzelmodellprofil. Die vorhandene
`[agents.<profil>]`-Konfiguration verwendet `kind = "opencode_http"`, die
IPv4-Loopback-Adresse des bereits laufenden Servers, private
Credential-Umgebungsnamen und genau ein Modell. Im OpenCode-Server ist dieses
Modell das einzige verfügbare Modell und besitzt keine auswählbare Variante.

`[workplan_loop.opencode]` enthält `principal`, die ausgestellte
`host_session` (`opencode#…`), OpenCodes `native_session` (`ses_…`), das
KiraBridge-`profile`, den kanonischen `workspace` und die drei üblichen
ThreadDesk-Felder `whiteboard_id`, `threaddesk_workspace` und
`threaddesk_workspace_id`. `opencode-binding --backend-pid <PID>` liefert
`backend_pid`, `backend_generation` und `tui_generation` der vorhandenen
Prozesse. `tui_scope` bezeichnet eine neue Datei in einem kurzen privaten
Verzeichnis mit Modus 0700. `opencode-prepare --tui-config /absolut/tui.json`
erstellt die expliziten privaten Dateien und meldet die beiden Pfade für die
Umgebung dieser TUI. Es überschreibt keine Konfiguration. Der TUI-Prozess
muss diese Pfade beim Start erhalten. Für die Vorbereitung kann
`tui_generation` fehlen. Binde danach die tatsächlich beobachtete
Generation. Der OpenCode-MCP-Client verwendet die zugewiesene Sitzungsdatei.

`opencode-on` öffnet vom lokalen Betreiberkonto genau einen authentifizierten
V1-Ereigniskanal für die konfigurierte Sitzung. `opencode-off` schließt ihn
und verwirft die Beobachtung. Nach Verbindungsabbruch und Bridge-Neustart ist
der Schalter aus. `opencode-status` zeigt den tatsächlichen Schalterzustand.
Der Statusautor verwendet während des aktiven Turns `workplan_loop_context`.
Folgeturns bleiben auf demselben offenen Kanal. Der native Adapter prüft vor
der Eingabe Route, Modell, Nachrichten-IDs, Modus und leeren Prompt im selben
Aufruf. Die quittierte native Eingabe bleibt ein Versuch. Der nächste
bestätigte Turn stammt wieder aus dem laufenden Ereigniskanal.

Der isolierte native Abnahmelauf ist mit dem Python der gewünschten
KiraBridge-Installation wiederholbar. Verwende den Runner
`scripts/accept_workplan_opencode.py --opencode /absolut/opencode --tmux /absolut/tmux`.
Er nutzt eine private temporäre TUI, einen lokalen Modell-Stub und den
tatsächlich importierten KiraBridge-Adapter. `--evidence` erzeugt optional
einen neuen bereinigten Beleg.

## Grok Build 1.0.94 alpha auf macOS Intel

Das optionale Profil `[workplan_loop.grok]` bindet eine vorhandene sichtbare
Grok-Build-Sitzung an den lokalen ThreadDesk-Owner mit JSON oder SQLite. Verwende
`principal`, die zugewiesene private `host_session` (`grok#2`), die native
Grok-Sitzungs-UUID unter `native_session`, den exakten Modellnamen unter
`model` und das kanonische Arbeitsverzeichnis unter `cwd`. `transcript_path`
ist der absolute native Pfad zum `updates.jsonl` im Verzeichnis der Sitzungs-UUID.
Setze `executable` auf den kanonischen Pfad der geprüften Binärdatei, auf die
der gebundene Prozess tatsächlich zugreift. Der Pilot akzeptiert die geprüfte
Intel-Binärdatei 1.0.94 alpha (`49fbe53cca3a`) mit SHA-256
`2def1f317779c0803d761c4c7d33439d845a023c3a74eb0160703ad58ee51a75`.
Bei einer abweichenden Binärdatei verweigert die Bridge die Aktivierung und
jede automatische Folgeeingabe. Grok Chat und Grok-API-Profile sind andere Eingabewege.

`kirabridge workplan-loop grok-binding` gibt `pane_id`, `expected_pid`,
`agent_pid` und `generation` für die vorhandene native Terminalzuweisung
aus. Übernimm diese vier Werte gemeinsam. `whiteboard_id`,
`threaddesk_workspace` und `threaddesk_workspace_id` binden den Status an
den bereits verbundenen ThreadDesk-Owner.

Erzeuge mit `kirabridge workplan-loop grok-settings --launcher /absolut/kirabridge`
einen Ausschnitt für eine Hook-Datei im ausdrücklich gewählten Projekt unter
`.grok/hooks/`. Der Befehl druckt den Ausschnitt. Die ausgewählte Sitzung und
ihre Hooks verwenden dieselbe bereits ausgestellte
`KIRABRIDGE_SESSION_FILE`. Ausschließlich im abgeschotteten Testprofil waren
`ui.prompt_suggestions`, `features.title_refresh` und `features.turn_summary`
ausgeschaltet, und der Testtitel war per `/rename` fest gesetzt. Damit
blieb der isolierte Test bei einem Modellaufruf pro manuell gestartetem Turn.
Die Bridge übernimmt keine Modell- oder Hook-Konfiguration in Grok und
führt für die Workplan-Prüfung keine eigenen Modell- oder Provideraufrufe aus.

Der Betreiber aktiviert die konkrete Zuweisung mit `grok-on` und schaltet sie
mit `grok-off` ab. `grok-status` zeigt den Laufzeitstand. Nach Start der
Bridge ist der Schalter aus. Schreibe den Boardstatus während des aktiven
Turns mit den IDs aus dem authentifizierten `workplan_loop_context`.

Der native `UserPromptSubmit` bindet die Prompt-ID. `Stop` liefert die exakte
Schlussantwort des erfolgreichen Turns. Das etwa eine Minute später
eintreffende `Notification idle_prompt` nennt die Sitzung und den Pfad des
Transkripts. Die Bridge bestätigt im selben Transkript den jüngsten Prompt,
die identische Antwort und dessen natives `turn_completed` mit
`stop_reason: end_turn`. Ein vorhandener Eingabeentwurf, eine abgeschnittene
Antwort, ein fehlendes Idle oder ein wechselnder Turn verhindert die
Folgeeingabe. Die gemeinsame Terminalroute prüft die leere Eingabe und den
aktuellen Owner-Status vor dem einmaligen Absenden.

### Sichtbare Grok-Abnahme

Starte diese Abnahme erst, wenn die lokale Terminal-Sitzung ein eindeutig
beobachtbares Testfenster zulässt. Koordiniere höchstens einen sichtbaren
Workplan-Test gleichzeitig. Der Test bricht ab, wenn der Fensternachweis
fehlt. Prüfe bei einem Abbruch anhand der ausgegebenen Fenster- und TTY-ID,
ob das Testfenster noch offen ist, bevor du den Test erneut startest.

Starte das Harness mit dem Python der installierten KiraBridge-Version,
der geprüften Grok-Binärdatei und dem installierten ThreadDeskServer.

```sh
/absolut/installierte-kirabridge/.venv/bin/python -sB \
  scripts/accept_workplan_visible_native.py --agent grok \
  --executable /absolut/grok-1.0.94-macos-x86_64 \
  --threaddesk-source /absolut/installierter-threaddesk/src \
  --threaddesk-server /absolut/ThreadDesk.app/Contents/Resources/bin/ThreadDeskServer \
  --open-owned-terminal
```

Der Test setzt den Titel der temporären Grok-Sitzung vor dem Start in
einer privaten PTY. Das sichtbare Fenster übernimmt diese Sitzung erst
nach Prüfung von Fenster, TTY und Prozess. Grok kann ausschließlich den
lokalen Modellserver erreichen. Das Harness prüft zwei synthetische
Modellaufrufe, einen echten Paste mit genau einem Return, den daraus
entstandenen nativen Folgeprompt und die Statusbelege des installierten
ThreadDeskServers in einem neuen SQLite-Workspace.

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
