# Optionaler ChatGPT-Events-Anschluss

Status, private Vorbereitung, Grenzen und Abnahme:
[CHATGPT-EVENTS-20261019.md](../../docs/CHATGPT-EVENTS-20261019.md).
**Die Live-Abnahme der neuen In-App-Kopplung steht auf beiden Plattformen aus.**

Separates Abhängigkeitsprojekt; verändert die laufende SDK-1-Bridge nicht:

```sh
uv sync --project integrations/chat-events --locked
integrations/chat-events/.venv/bin/python integrations/chat-events/serve.py --help
```

Produktiv: `serve.py --external-sender` hinter dem vorhandenen privaten Tunnel,
zusätzlich derselbe Einstieg mit `--sender-only` als dauerhafter lokaler Dienst.
Beide benötigen dieselbe private `--state`-Datei und die tatsächlich geprüften
`--allow-callback-host`-Werte. `--config` verweist auf die bestehende TOML-Policy;
keine neuen Tokens/Rechte. Die Standard-Allowlist ist leer.

`prepare.py` schreibt nur neue private Kandidaten, installiert oder startet nichts.
`check_protocol.py` ist ausschließlich ein simulierter Host für isolierte Tests.
Niemals diesen Testadapter mit der echten App verbinden.

Normale Task-Schemas bleiben unverändert. Push ist optional über das bestehende
`completion_target=push:<echte bestätigte Subscription-ID>`; kein neues Pflichtfeld.
[Aktueller Betrieb und Abnahmegrenze](../../docs/MCP-SCHEMA-CACHE-20261019.md).

## Einmalige Kopplung in der KiraBridge-Übersicht

Die lokale Konsole auf macOS oder Debian liest `KIRABRIDGE_CHAT_EVENTS_STATE`
als absoluten Pfad zum **vorhandenen** privaten Verzeichnis des Senders
(`--state`). Bei fehlender Zuordnung, fehlendem `task.read` für `chatgpt` oder
abweichender Plattform bzw. Bridge-Datenbank ist die Einrichtung nicht verfügbar.
Die Konsole legt weder einen Tunnel noch das Journal oder Schlüssel an.
Die Kopplung benötigt die Events-Fassade und den Sender mit Probe-Unterstützung.

1. In der KiraBridge-Übersicht unter „ChatGPT-Rückkanal“ auf „Weckruf einrichten“
   klicken. „Chat-Nachricht kopieren“ wählen und die Nachricht im gewünschten Chat
   absenden. Sie enthält die Kopplungs-ID und bittet den Chat,
   `kirabridge.kira.completion` mit der ID als `task_id` zu abonnieren.
   Das ältere `kirabridge.channel.probe` prüft nur den Empfang. Die beiden
   Ereignisse dürfen nicht parallel für dieselbe Kopplung abonniert werden.
   [Einrichtung und Reparatur](../../docs/CHATGPT-RETURN.md).
   Dieser Filter enthält keine ausführbare Aufgabe. Die API hat kein Chatverzeichnis.
2. Nach der signierten Callback-Prüfung die letzten zehn Zeichen der vom Host
   angezeigten Abo-ID vergleichen, Ziel auswählen und der Probe zustimmen.
3. Der Sender übermittelt einmalig einen Prüfcode. Der Empfänger zeigt ihn
   im Chat an und quittiert das Ereignis mit `completion_chat_receipt`.
   Der Token bleibt beim Empfänger. Erst nach dieser Quittung und Eingabe
   des richtigen Codes bestätigt KiraBridge die Kopplung. Der Code ist ein
   Nutzerbeleg für den Empfang. Die Chatoberfläche wird nicht ausgelesen.
4. Bei einem Neustart oder einer unterbrochenen Sendermeldung prüft der
   Sender den bestehenden Callback erneut per signierter Challenge. Ein
   Fehler lässt die Verbindung unbestätigt. Nur diese technische Prüfung
   darf sich wiederholen. Die Empfangsprobe wird nicht erneut versandt.
   Der Host erneuert das Abo. Widerruf erfordert eine neue Kopplung.
   Aufträge behalten ihre eigenen Freigaben und exakten `push:`-Abos.

Die isolierten Prüfungen in `tests/test_return_channel.py` und
`tests/return_channel_browser_probe.py` verwenden ausschließlich Testdaten.
Offen ist die separate Live-Abnahme im eingebetteten Mac-Fenster und im
Debian-Browser mit echter Host-Unterstützung für das neue Probe-Ereignis.
Ein erfolgreicher Aufgaben-Weckruf allein deckt diese Einrichtung nicht ab.

## Debian isoliert prüfen

`prepare.py --service-manager systemd` erzeugt unter Linux standardmäßig eine
private Benutzer-Unit ohne Install-Abschnitt und eine Kopie des JSON-Profils.
Im Profil ändert sich nur das Kommando des vorhandenen Kanals `main`.
Die Unit liest optional `secrets.env` neben der angegebenen TOML-Datei.
Auf dem Mac bleibt `launchd` voreingestellt. Beide Varianten verwenden für
Fassade und Sender dasselbe private Verzeichnis. Kandidaten enthalten private
Profilangaben und gehören außerhalb des Repositories aufbewahrt.

Mit beiden Projektumgebungen, systemd-analyze und dem vorhandenen tunnel-client
im Projektverzeichnis ausführen

```sh
PYTHONPATH="$PWD/src" .venv/bin/python scripts/accept_debian_events.py \
  --tunnel-client "$(command -v tunnel-client)"
```

Der Test erzeugt ein temporäres Profil und prüft die Unit mit
`systemd-analyze --user verify`. Er startet die Argumente der Unit direkt
als Kindprozess und prüft einen Senderdurchlauf. systemd lädt keine Unit.
Der lokale Entwicklungsproxy und das Backend laufen auf Debian ohne Mac.
Anschließend ersetzen ein simulierter Codex-Turn und ein signaturprüfender
Testempfänger die externen Teilnehmer. Der Test prüft die Ablehnung eines
falschen Schlüssels, drei Zwischenstände bei getrennter Fassade, einen
Abschluss und die Quittungen nach Wiederverbindung. Für die Live-Abnahme
fehlen weiterhin eine vom Dot-Host erzeugte Subscription, eine echte
Codex-Sitzung und das beobachtete Aufwecken des ursprünglichen Chats.

## Optionaler privater HTTP-Transport

`--external-sender --http-unix-socket /absoluter/pfad/mcp.sock` startet die
gleiche Fassade mit dem Streamable-HTTP-Transport des SDK. Die Fassade legt
keinen TCP-Listener an und verwendet ausschließlich den bestehenden Principal
`chatgpt`. Verwende einen kanonischen absoluten Pfad ohne Symlinks. Das
Socket-Verzeichnis muss dem Dienstbenutzer gehören und für Gruppe und andere
unzugänglich sein, etwa Modus 0700. Ein systemeigenes Sticky-Verzeichnis wie
`/private/tmp` auf macOS darf darüber liegen. Der Socket wird mit Modus 0600
angelegt. Beim regulären Beenden entfernt der Dienst seinen eigenen Socket.
Ein Neustart nach einem harten Abbruch kann den eigenen Socket wiederverwenden.
Dafür speichert der Dienst neben dem Socket eine Datei `<socket>.owner` mit
Modus 0600 und hält darauf während der Laufzeit eine exklusive Sperre. Nur wenn
der Socket zur aufgezeichneten Dateiidentität passt und eine Verbindung mit
`ECONNREFUSED` abgewiesen wird, ersetzt der Dienst ihn. Lebende oder
unbekannte Endpunkte bleiben erhalten. Ein leerer Eigentümerbeleg kann beim
Start ergänzt werden, solange es noch keinen Socket gibt. Bleibt nach einem
Startabbruch ein Socket ohne gespeicherte Identität zurück, ist eine manuelle
Prüfung nötig.
Ältere Socket-Dateien ohne passenden Eigentümerbeleg bleiben ebenfalls erhalten.

Auf macOS setzt der Betrieb ein Dateisystem mit aktivierter
Dateieigentümerschaft voraus. Prüfe vor der Inbetriebnahme die wirksamen ACLs
aller Pfadkomponenten und des Sockets samt Eigentümerdatei. Erweiterte ACLs dürfen anderen Benutzern
keinen zusätzlichen Zugang zum privaten Socket-Verzeichnis und keine Rechte zum
Ändern des Sockets oder der übergeordneten Verzeichnisse geben. POSIX-Modi
allein belegen diesen Schutz auf einem Volume mit abweichenden ACLs oder
deaktivierter Eigentümerschaft nicht.

Für ein separat geprüftes Tunnelprofil ersetzt eine HTTP-Bindung den
Stdio-Befehl des Kanals `main`. Der Wert für `--mcp.server-url` bzw.
`MCP_SERVER_URL` lautet beispielsweise:

```text
url=http://127.0.0.1:9080/mcp,channel=main,unix-socket=/absoluter/pfad/mcp.sock
```

Die URL gibt HTTP-Host und MCP-Pfad an. Der Tunnel wählt den Unix-Socket als
Transport. Fassade und Tunnel laufen unter demselben lokalen Benutzer. Die
Fassade verwendet dieselbe `--config`, denselben Principal, den vorhandenen
separaten Sender und dieselben Callback-Hostfreigaben. Die bestehende
Stdio-Einrichtung bleibt der Standard. Der opt-in Transport ändert kein
vorhandenes Tunnelprofil und startet keinen Dienst neu.

Beim Start wartet die HTTP-Fassade vor dem Öffnen des Sockets auf den Dispatcher. Bei vorübergehender Nichterreichbarkeit oder explizit inaktivem Dispatcher prüft derselbe Prozess nach einer Pause erneut ausschließlich `bridge_health`. Anmeldefehler und ungültige Antworten beenden den Start. Während der Wartezeit nimmt die Fassade keine Aufträge entgegen. Der externe Sender bleibt eigenständig.

Über HTTP kann `server/discover` mit MCP 2026-07-28 ohne Legacy-Sitzung laufen,
während ein anschließendes `initialize` für MCP 2025-11-25 seine eigene
HTTP-Sitzung erhält. Beide verwenden dieselben Werkzeuge und Events. Die
isolierte Abnahme nutzt den installierten Tunnel-Client mit `dev proxy`,
einen Test-Principal und keinen echten Chat:

```sh
PYTHONPATH=src python scripts/accept_chat_protocol.py \
  --adapter-python integrations/chat-events/.venv/bin/python \
  --tunnel-client /pfad/zum/tunnel-client
```

## Automatische Codex-Fertigmeldung auf dem Mac

Der Zielchat abonniert vor dem Auftrag `kirabridge.task.completed` für genau
eine neue `task_id`. Erst nach signierter Callback-Prüfung verwendet der Auftrag
`agent.execute` für `codex` die zurückgegebene ID als `completion_target`
mit Präfix `push:`. Die Option `wait_for_reply` bleibt eingeschaltet.
Für den zugewiesenen Tab verwendet KiraBridge die vorhandene Bindung.
Hat der Nutzer Codex selbst in Terminal.app gestartet, übernimmt der
Auftrag unter `request.arguments.mac_codex_session` die drei aktuellen
Werte `pane_id`, `expected_pid` und `agent_pid` aus der Sitzungsauswahl.
Die Auswahl gilt nur für diesen Auftrag. Sie benötigt den konfigurierten
Codex-Eingabevertrag und die üblichen Terminalrechte. Ein übergeordnetes
Abo oder ein anderer Tab ersetzt die Auswahl nicht.

KiraBridge ermittelt vor der Eingabe den Schreiber des Sitzungsprotokolls
im Arbeitsverzeichnis. Beim manuellen Start muss dieser bereits eindeutig
feststehen. Vor Return wird der Ausgangsstand nochmals geprüft. Erst der
neue Turn mit passendem Auftragstext, Endantwort und `task_complete` ergibt
eine Fertigmeldung. Dafür braucht Codex weder einen Marker noch eine
zusätzliche Antwort über das Postfach. Frühere Turns und frei eingetippte
Aufträge außerhalb von KiraBridge werden nicht nachträglich zugeordnet.
Bei unklarem Versand bleibt der Ausgang offen, ohne automatischen Neuversand.

### Optionale Zwischenstände

Für wichtige Schritte kann der Auftrag Codex um eigenständige
Kommentar-Nachrichten in diesem Format bitten.

```text
KB_EVENT plan_changed 1
KB_EVENT blocked 2
KB_EVENT check_passed 3
```

Jede Zeile steht für eine einzelne Nachricht. Die Nummer 1–99 kennzeichnet
einen Schritt innerhalb desselben Turns. Eine Wiederholung behält dieselbe
Nummer. Normale Kommentare und Terminalausgaben lösen keine Meldung aus.
`check_passed` ist eine Meldung des Agenten und kein unabhängiger CI-Beleg.

| phase | Bedeutung |
| --- | --- |
| `progress` | Der Auftrag läuft. `step`, `milestone` und `turn_ref` ordnen den Zwischenstand zu. |
| `final` | Der gebundene lokale Codex-Turn hat eine bestätigte Endantwort. Der berechtigte Empfänger liest sie über `task_get` für dieselbe ID. |
| `unconfirmed` | Die Abschlussbestätigung fehlt. Auch eine erfolgreiche Texteingabe genügt dafür nicht. |

Der Empfänger dedupliziert mit `eventId`. Ein HTTP-Erfolg oder die Bestätigung
des Empfangstokens belegt keinen geweckten Chat. Die isolierten Tests mit
simuliertem Host und Terminal prüfen die Protokollgrenze. Für die Abnahme
sind pro Host ein echter Dot-Rückruf und ein unabhängig beobachteter
Chat-Turn je Ereignis bei geschlossenem Chat erforderlich.

### Debian mit eigenem Codex-Prozess

In einer isolierten Linux-Instanz kann der Betreiber im vorhandenen Abschnitt
`[principals.chatgpt]` die Option `linux_codex_event_state` setzen. Der Wert
ist der absolute Pfad zum privaten Verzeichnis aus `serve.py --state` auf
demselben Rechner. Das Journal gehört dem Dienstbenutzer und liegt außerhalb
der vom Agenten beschreibbaren Arbeitsverzeichnisse. Die Option ist
standardmäßig aus. Auf dem Mac bleibt die sichtbare Bindung maßgeblich.

Bei einem direkten `agent.execute` für `codex` mit `wait_for_reply=true`,
ohne zugewiesene sichtbare Codex-Sitzung und mit `completion_target=push:<id>`
liest die Bridge das Journal vor dem Start. Auftrag, Principal und aktives
verifiziertes Abo müssen zusammengehören. Die bestehenden Agentenrechte,
Arbeitsverzeichnisse und das konfigurierte Programm gelten weiter.
Teamaufträge behalten ihre bisherige Route. Ein belegtes oder ausgefallenes
sichtbares Ziel löst keinen Wechsel aus.

Der gestartete Prozess erhält den Prompt über stdin. Die Bridge wertet nur
JSON-Ereignisse aus seinem stdout aus. Ein neuer Thread und ein einzelner
Turn gehören zu diesem Auftrag. Der gemeinsame `turn_ref` wird aus Thread
und Auftrags-ID abgeleitet. Nur eigenständige Agentennachrichten mit den
oben genannten Markern liefern Zwischenstände. Für `final` müssen
`turn.completed`, Exitcode 0 und die Übereinstimmung der letzten Antwort
mit der privaten Ausgabedatei von `--output-last-message` vorliegen.
Der Empfänger liest den Antworttext mit `task_get`.

Der isolierte Test auf Debian verwendet einen lokalen Testprozess anstelle
des Modells und einen simulierten Webhook-Empfänger. Die Bridge, der
Dispatcher, die Prozessausführung und der Tunnel im Modus `dev proxy`
laufen tatsächlich. Der Test ändert keine installierten Profile.

```sh
PYTHONPATH=src python scripts/accept_debian_events.py --tunnel-client /pfad/zum/tunnel-client
```

## Direkter Rückruf für einen gezielten Teamauftrag

Im berechtigten Zielchat einen Teamauftrag mit festem Sitzungsziel und
`notify_chatgpt: true` anlegen. Die gebundene Codex-Koordination kann denselben
Rückruf beim Anlegen freigeben, wenn ihre eigene Rückbindung bestätigt ist.
Vor der Annahme durch den Worker im vorgesehenen Chat `kirabridge.team.work` mit
`team_id` und der Auftrags-ID in `task_id` abonnieren. Der Events-Adapter prüft
den Auftraggeber, den vorgesehenen Worker und den signierten Callback. Bei der
Annahme prüft die Bridge dasselbe private Events-Journal. Dazu verweist
`KIRABRIDGE_CHAT_EVENTS_STATE` im Bridge-Dienst auf das bestehende Verzeichnis,
das Sender und Fassade mit `--state` verwenden. Fehlt dort eine aktive Bindung
für genau diesen Auftrag, Host und Worker, bleibt der Auftrag zur Annahme offen.
Die Annahme speichert die geprüfte `chat_subscription_id` als Beleg.
Auf Debian kann ein von KirOS beaufsichtigter Worker mit festem Profilmodell
angerufen werden. Die Bridge prüft die lokale Supervisor-Identität, den Prozess,
das Team und den konkreten Modellstart. Verwaltete Provider-IDs eignen sich
weiterhin für ihre bestehenden Workflows. Für einen Chat-Auftrag wird die
kanonische Bridge-Sitzung des KirOS-Workers verwendet. Ein bereits bestätigter
Abschluss kann nach dem Schließen des PTYs über sein gebundenes Abo zugestellt
werden. Andere Ereignisse brauchen weiter den laufenden Worker. Der Modellbeleg
gilt für die Startargumente.
Der aktive Worker meldet über die vorhandenen Team-Werkzeuge Annahme, Fortschritt, Blocker
und Abschluss. Jede Meldung muss zur bestätigten Sitzung und Generation passen.
Die Nachricht enthält eine kurze Statusmeldung. Das Ergebnis lässt sich mit
`team_work_get` gezielt lesen und mit dem gelieferten Token quittieren.

Pro Auftrag kann genau ein Chat-Abo gebunden werden. Alte Ereignisse und
unvollständige Zustellungen nach einem Senderneustart werden nicht nachgeliefert.
Ein abgelaufenes oder gestopptes Abo muss durch einen neuen regulären Auftrag
ersetzt werden. Der Rückweg zur Koordination bleibt unabhängig davon beim
bestehenden adressierten Team-Weckweg. Einzelne frühere Test-Abos werden nicht
übernommen. Die Live-Aktivierung benötigt eine vom Zielchat bestätigte
Subscription für den regulären Auftrag.

### Empfang je Ereignis prüfen

Vor der Annahme im berechtigten Zielchat die vom Host bestätigte
`subscription_id` mit `completion_event_status` auf demselben Anschluss
prüfen. Nur bei `subscription_state: active` fortfahren. Team-ID, Auftrags-ID, Worker-Sitzung und Plattform abgleichen.
Nur der Host kann den konkreten Chat bestätigen. Ein erfolgreicher Callback
allein identifiziert keinen Chat. Mac und Debian getrennt prüfen.

Der Empfänger quittiert jedes Ereignis mit `completion_chat_receipt`.
Dafür übernimmt er `eventId` als `event_id` sowie `subscription_id`, `task_id`
und `receipt_token` aus diesem Ereignis. Das Token bleibt vertraulich.
`completion_event_status` zeigt je `event_seq` die Anzahl der Versuche,
den Transportstatus und optional `payload_received_at`. Bei `has_more` die
letzte angezeigte `event_seq` als `after` übergeben. Die Abfrage sendet nichts.
HTTP 200 belegt nur die Webhook-Annahme. Eine Tokenquittung belegt den Besitz
der Nachricht. Die Anzeige im vorgesehenen Chat braucht einen eigenen Beleg.
