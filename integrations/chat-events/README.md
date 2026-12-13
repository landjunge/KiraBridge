# Optionaler ChatGPT-Events-Anschluss

Status, private Vorbereitung, Grenzen und Abnahme:
[CHATGPT-EVENTS-20261019.md](../../docs/CHATGPT-EVENTS-20261019.md).
**Echter Chatempfang ist noch nicht nachgewiesen.**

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

### Private Team-Pilotverbindung mit fester Ursprungssitzung

`--pilot-session-file /absoluter/pfad/zur/sitzung.json` bindet eine eigene
private HTTP-Fassade über `--external-sender --principal chatgpt --http-unix-socket`
an eine bereits vom Eigentümer ausgestellte ChatGPT-Sitzung. Verwende für
`--state` ein vorab angelegtes privates Verzeichnis namens `pilot-events`
direkt neben dem Pilot-Socket. Die normalen Connector- und Senderpfade
verwenden weiter ihr eigenes Verzeichnis. Das Pilotprofil erlaubt keine
Callback-Hosts und dient der Abnahme des Teamkanals. Der normale
Completion-Sender bleibt separat.

Die Sitzungsdatei muss aus dem konfigurierten `data_dir/sessions` stammen und
dem Dienstbenutzer mit Modus 0600 gehören. Dieselben Eigentums- und
ACL-Voraussetzungen wie für den Socket gelten auch für die Sitzungsdatei und
das Pilotverzeichnis. Die Fassade prüft die Sitzung mit `session_whoami`
beim Start und sendet ihre feste Sitzungsangabe ausschließlich an den
eingestellten Loopback-Daemon (`127.0.0.1` oder `::1`). Die Rechte des
vorhandenen Bearer-Zugangs bleiben unverändert.

Der lokale Socket allein belegt keine exklusive Zuordnung zu einem Work-Chat.
Der Betreiber muss das externe Pilotprofil genau einem autorisierten
Work-Chat zuordnen und diese Zuordnung getrennt prüfen. Vor einer Nachricht
im Zielchat die Werkzeugliste neu laden und lesend `session_whoami` abrufen.
Nur fortfahren, wenn dieser Chat die erwartete Sitzungskennung meldet und
`team_message_send` das Feld `recipient_session` anbietet.
