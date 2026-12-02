<!-- readme-header-v1: Kopf nach ThreadDesk docs/contracts/readme-header-v1.md. Nicht von Hand umgestalten; scripts/readme_header.py apply/check verwenden. -->

<p align="center"><a href="README.md">English</a> &nbsp;|&nbsp; <strong>Deutsch</strong></p>

<p align="center">
  <img src="assets/readme/normalized/KiraBridge-large.svg" alt="KiraBridge" width="256" height="256">
</p>

<p align="center">
  <a href="https://github.com/landjunge/ThreadDesk#readme" title="ThreadDesk"><img src="assets/readme/normalized/ThreadDesk-small.svg" alt="ThreadDesk" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/4AllPass#readme" title="4AllPass"><img src="assets/readme/normalized/4AllPass-small.svg" alt="4AllPass" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/TollGate/blob/main/README.de.md" title="TollGate"><img src="assets/readme/normalized/TollGate-small.svg" alt="TollGate" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/AgentAuthority#readme" title="Agent Authority"><img src="assets/readme/normalized/Agent-Authority-small.svg" alt="Agent Authority" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/BlockDesign#readme" title="BlockDesign"><img src="assets/readme/normalized/BlockDesign-small.svg" alt="BlockDesign" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KirOS/blob/main/README.de.md" title="KirOS"><img src="assets/readme/normalized/KirOS-small.svg" alt="KirOS" width="48" height="48"></a>
</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/design/wordmarks/KiraBridge-dark.svg"><img src="assets/design/wordmarks/KiraBridge-light.svg" alt="KiraBridge" width="312"></picture></p>

<!-- AUTO-DOWNLOADS:START -->
<p align="center">
  <img src="assets/readme/download-macos-apple-silicon.svg" alt="macOS Apple Silicon: In Vorbereitung / Coming soon" width="190" height="52">
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc83/KiraBridge-macOS-Intel.dmg" title="KiraBridge-macOS-Intel.dmg herunterladen / download"><img src="assets/readme/download-macos-intel.svg" alt="Download macOS Intel 0.8.0rc83" width="190" height="52"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc83/KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip" title="KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip herunterladen / download"><img src="assets/readme/download-windows.svg" alt="Download Windows 0.8.0rc83" width="190" height="52"></a>
  &nbsp;
  <img src="assets/readme/download-linux-desktop.svg" alt="Linux Desktop: In Vorbereitung / Coming soon" width="190" height="52">
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/linux-v0.8.0rc83/KiraBridge-0.8.0rc83-Linux-x86_64.tar.gz" title="KiraBridge-0.8.0rc83-Linux-x86_64.tar.gz herunterladen / download"><img src="assets/readme/download-debian-server.svg" alt="Download Debian Server 0.8.0rc83" width="190" height="52"></a>
</p>
<!-- AUTO-DOWNLOADS:END -->

Die Schaltflächen verlinken veröffentlichte Installationspakete aus der neuesten geeigneten Desktop-Veröffentlichung und dem separaten Debian-Server-Zweig. Erfolgreiche macOS-Builds auf `main` speichern ihre Pakete vorübergehend als Artefakte in GitHub Actions. Solange bei Windows **In Vorbereitung** steht, ist hier kein öffentliches Installationspaket verfügbar. Die Windows-Anleitung setzt ein bereits vorhandenes Paket voraus. [macOS-Builds auf main](https://github.com/landjunge/KiraBridge/actions/workflows/macos-build-main.yml) · [Windows-Einrichtung](docs/WINDOWS-SETUP.md)

<sub>macOS-DMGs: nicht von Apple notarisiert. Beim ersten Start kann eine Freigabe unter Systemeinstellungen → Datenschutz & Sicherheit nötig sein. Das bisherige macOS-Archiv ist keine DMG.</sub>

<p align="center"><strong>Du sprichst mit deiner KI. KiraBridge verbindet Sprache mit der Steuerung deines Computers.</strong></p>


## Nutzen

KiraBridge verbindet einen berechtigten ChatGPT-Chat per Text oder Sprache
mit Werkzeugen auf deinem eigenen Rechner. Lass Dateien in einem Projekt
bearbeiten, einen erlaubten Befehl ausführen oder einen Auftrag an einen
eingerichteten Terminal-Agenten übergeben. Du legst den Umfang und die
Freigaberegeln fest. Anfragen, Nachrichten und Ergebnisse stehen in der
lokalen Konsole.

## Funktionen

Der optionale TollGate-Pilot für macOS zeigt das Dashboard mit einem signierten Helfer und einem isolierten Test-Benutzerordner unter dem gemeinsamen Header. KiraBridge und sein KirOS-Terminal behalten beim Ansichtswechsel ihren Zustand. Die sichtbare Abnahme mit dem echten Dashboard steht aus. [Konfiguration und Zuständigkeiten](docs/UI-SCHEMA.md#layout-and-ownership)

| Stand | Was du nutzen kannst |
| --- | --- |
| Verfügbar | Die macOS-Intel-Veröffentlichung unterstützt die Desktop-Einrichtung und freigegebene lokale Rechnersteuerung. Auf Debian x86_64 läuft der MCP-Dienst ohne grafische Oberfläche und bietet authentifizierten Zugriff, Installation als Benutzerdienst und Rückfall. Welche Funktionen nutzbar sind, hängt vom Rechner und den Freigaben ab. |
| In eingerichteten Quellstand-Umgebungen verfügbar | Die aktuelle macOS-Arbeitsfläche bündelt Sprache, CLI-Karten und Team-Postfach. Auf „Ist eine Nachricht für uns da?“ liest ChatGPT dir die neuesten Nachrichten für dich und sich selbst vor, die neueste zuerst. KiraBridge kann Aufträge an gebundene Terminals von Codex und Grok Build übergeben. Der Quellstand enthält ACP-Adapter für Claude, Grok, Qwen und OpenCode. Je Adapter gelten eigene Einrichtung, Anbieteranforderungen und Sitzungsprüfungen. ThreadDesk und weitere Familienwerkzeuge sind optional. Agentenkarten zeigen die Einstellungen für den nächsten Start und weisen auf nicht bestätigte Profilzustände hin. Unter macOS lässt sich ein ausgewähltes, unterstütztes Profil auch dann über seine Karte starten, wenn mehrere Profile dasselbe CLI-Programm verwenden. |
| Experimentell | Neuere Quellstand-Builds und Windows-Pakete sind Kandidaten mit eigenen Testnachweisen. Für Abschluss-Events braucht es einen eingerichteten Rückkanal und ein bestätigtes Abonnement. Eine Webhook-Bestätigung belegt den Empfang am Rückkanal. |
| Geplant | Weitere Plattformen und Agentenadapter werden getrennt von veröffentlichten Paketen verfolgt. |

Im aktuellen Quellstand berücksichtigt der Terminal-Doktor das konfigurierte
Zeitlimit des Adapters bei der Prüfung des lokalen ThreadDesk-MCP-Katalogs. Er
meldet, wenn sich der Katalog nicht bestätigen lässt oder der Zugriff auf den
dynamischen Katalog deaktiviert ist.

Der aktuelle Quellstand hält bis zu 5.000 Diagnoseeinträge aktiv. Er archiviert
die ältesten Einträge zuerst und entfernt die archivierten Inhalte nach sieben
Tagen. Erfolgreiche MCP-Routineprüfungen werden nur im Arbeitsspeicher verarbeitet.
Die Auditkette enthält Belege für abgelaufene Bereiche. [Aufbewahrung und Upgrade](docs/DIAGNOSTICS-20261018.md#begrenzung-rotation-und-aufbewahrung)

Zum aktuellen Entwicklungsstand gehört eine fest gepinnte KirOS-CLI. Das
sechste Familienziel öffnet den Terminal-Chat in einem Terminal der App, wenn
die aktive Installation und der Launcher geprüft sind. Beim Ansichtswechsel
bleibt die Sitzung offen. Zwei Tabs unter dem Header wechseln zwischen der
KiraBridge-Arbeitsfläche und der eingebetteten KirOS-Sitzung; im KirOS-Tab zeigt
die rechte Spalte die neuesten Dateien im KirOS-Arbeitsordner mit
Quick-Look-Vorschau. KirOS ist die vierte CLI; seine Modellaufrufe laufen
über `openrouter_api`. Die Agentenart `kiros` stellt Aufträge nur in die
sichtbare KirOS-Sitzung zu: Der Text erscheint an einem leeren Prompt `kiros>`,
und KirOS antwortet dem Absender. Jede CLI-Sitzung kann eine eigene Kennung wie
`claude#2` bekommen (`session_issue`, nur der Besitzer). Eine CLI, die mit dieser
Schlüsseldatei startet, spricht als diese Sitzung; Teamnachrichten können eine
Sitzung nennen, und eine Antwort erreicht nur die Sitzung, die gefragt hat. Ein
Kartenstart vergibt die Sitzung automatisch und übergibt der CLI nur den Dateipfad.
Im Entwicklungsstand verschiebt **Werkzeuge → Agentensitzungen** nachweislich
beendete Sitzungen ins Archiv. Wiederverwendbare und ungeklärte Sitzungen
bleiben sichtbar. Archivierte Sitzungen behalten ihre Kennung und ihren Verlauf.
[Sitzungslebenszyklus](docs/UI-SCHEMA.md#agent-sessions)
Eine `openrouter_api`-Anfrage kann ein Modell aus der geprüften
Liste wählen; `agent_inventory` nennt diese Modelle und die Dateiwerkzeuge des
Agenten. Die KirOS-Karte startet KirOS sichtbar in seinem Arbeitsordner, mit
einem Modell aus dieser Liste und Dateiwerkzeugen an oder aus; eine laufende
KirOS-Sitzung wird nie ein zweites Mal gestartet. Die Karte meldet einen
beobachteten KirOS-Prozess und verweist auf den KirOS-Tab oder eine bereits
sichtbare Sitzung.
Das macOS-Entwicklungspaket und das aus dem Quellcode
gebaute Windows-Offlinepaket enthalten TollGate. KiraBridge
prüft dort vor jedem Agentenlauf das Budget und verbucht danach die gemeldeten
Kosten. Ein selbst gesetztes Tageslimit in TollGate kann einen Lauf ablehnen.
[Desktop-Verhalten](docs/UI-SCHEMA.md) · [KirOS-Fassade](docs/KIROS-API.md)

## Downloads

Die Download-Schaltflächen zeigen die veröffentlichten Installer je Plattform.
Debian Server hat einen eigenen Veröffentlichungszweig und läuft ohne
grafische Oberfläche. **In Vorbereitung** bedeutet, dass die ausgewählte
öffentliche Veröffentlichung für diese Plattform keinen Installer enthält.
[Veröffentlichungen und Prüfsummen](https://github.com/landjunge/KiraBridge/releases)

Automatische macOS-Builds auf `main` liefern vorübergehende GitHub-Actions-Artefakte
für Entwicklung und Tests. Öffentliche Installer stehen im jeweiligen
GitHub-Release. [Plattformnachweise und Build-Verlauf](docs/README-REFERENCE.de.md)

## Installation

1. **Installieren oder aktualisieren.** Wenn dein Download ein DMG ist, öffne es,
   ziehe `KiraBridge.app` nach `Programme` und starte die App. Andernfalls lade
   `KiraBridge-macos.tar.gz` herunter, entpacke es vollständig und führe im
   entpackten Ordner `KiraBridge` `sh ./install.sh --desktop
   --require-visible-terminal` in einem separaten Terminalfenster aus. Folge der
   Bestätigung. Laufende Agentensitzungen erhalten.
2. **App öffnen.** Der Installer aktualisiert Dienst und Desktop-App gemeinsam.
   Öffne `KiraBridge.app` in `~/Applications`. Vorhandene Einstellungen und Zugänge
   bleiben erhalten; der Installer erstellt eine Rückfallsicherung.
   Im aktuellen Quellstand aktualisiert ein Desktop-Update auch den Senderpfad
   für ChatGPT Events und erhält die separate MCP-2-Laufzeit und die Tunneleinstellungen.
   Der Entwicklungsquellstand unterstützt auch einen [optionalen privaten MCP-2-Socket](integrations/chat-events/README.md#optionaler-privater-http-transport).
3. **Chat verbinden.** Folge der [ChatGPT-Verbindungsanleitung](docs/CHATGPT.md).
   Bitte ihn zum Einstieg, eine kleine Datei aus einem erlaubten Ordner zu lesen.
   Gib die Anfrage bei Bedarf frei und prüfe das Ergebnis in deinem Chat.

- **macOS Intel:** Verwende das veröffentlichte Paket und seine Anleitung.
  Die laufende Version steht in der App oder unter `kirabridge status`.
  [macOS-Installation](docs/INSTALL-DE.md)
- **Debian x86_64:** Installiere das separat veröffentlichte Archiv als
  normaler Benutzer. Folge den Schritten für Prüfsummen, Benutzerdienst und
  Rückfall. [Debian-Server-Installation](docs/INSTALL-LINUX-SERVER.md)
- **Windows:** Wenn du bereits ein Windows-Paket hast, nutze die
  Einrichtungsanleitung. [Windows-Einrichtung](docs/WINDOWS-SETUP.md)

## Dokumentation

- [ChatGPT verbinden und den ersten Auftrag prüfen](docs/CHATGPT.md)
  Im Entwicklungsquellstand zeigt `operation_catalog(overview=true)` erlaubte Operationen,
  MCP-Aufrufwege und Anbieterverfügbarkeit. Die Laufzeitbereitschaft bleibt `not_probed`.
  Das exakte Argument-Schema liefert ein separater Aufruf mit
  `operation_catalog(operations=["file.read"], compact=true)`.
  [Operationen und Schemas finden](docs/CHATGPT.md#find-the-operation-and-its-schema--operation-und-schema-finden)
- [Terminal und Desktop-Oberfläche](docs/UI-SCHEMA.md) · [CLI-Versionsinventar](docs/CLI-VERSION-INVENTORY.md)
- [Native Codex-Rootbindung](docs/NATIVE-CODEX-BINDING.md). Der Entwicklungsstand
  unterstützt die explizite Bindung an den verwalteten Codex-Host 0.173.0.
- [Technische Referenz, Release-Verlauf und Plattformnachweise](docs/README-REFERENCE.de.md)

## Lizenz

[Netzwerkpunkt Personal Use License 1.0](LICENSE)
