# KiraBridge installieren und aktualisieren

[English](INSTALL-EN.md) · [README](../README.de.md)

Diese Anleitung gilt für das öffentliche macOS-Intel-Release. Wähle ein
veröffentlichtes Intel-Release mit macOS-Archiv und Prüfsummen über die
[README](../README.de.md) oder [GitHub Releases](https://github.com/landjunge/KiraBridge/releases).
Die Voraussetzungen stehen in den Hinweisen zum gewählten Release.

## Voraussetzungen

Normales Benutzerkonto ohne sudo, Python 3.11 und uv 0.11.6 im Terminal
sowie Internetzugang zu GitHub und PyPI. Der optionale Downloadbefehl
verwendet die angemeldete GitHub CLI (`gh`). Frühere Installationsprüfungen
belegen macOS 15.7.4 auf Intel. Die unterstützten macOS-Versionen und
Architekturen stehen beim gewählten Release. Ein iMac-Modelljahr allein
belegt keine Betriebssystemunterstützung.

Die App ist ad-hoc-signiert und ohne Apple-Notarisierung. Gatekeeper nicht
global deaktivieren. Die Installation ändert keine OS- oder TCC-Rechte
und installiert keine Paketmanager, Compiler oder Python automatisch.
Agenten und Konten separat einrichten. Zugangsdaten gehören weder in
Befehle noch in Protokolle oder Git.

## Installation / Update

1. Lade **KiraBridge-macos.tar.gz** und die zugehörige SHA-256-Prüfsumme aus
   demselben veröffentlichten Intel-Release herunter. Prüfe das Archiv vor
   dem vollständigen Entpacken mit seinem Eintrag in `SHA256SUMS` oder
   seiner `.sha256`-Datei.
2. Starte die Installation **einmal**. Öffne **KiraBridge.command** mit einem
   Doppelklick. Bestätige im Terminal mit **j** (englische Anzeige **y**) und
   der Eingabetaste. Die Eingabetaste allein bricht ab.
   **Nur wenn die Datei im Paket fehlt**, starte stattdessen `install.sh`
   nach der Anleitung unten in einem eigenen Terminalfenster. Lass laufende
   Sitzungen unberührt.
3. Der Installer aktualisiert Dienst und Desktop-App gemeinsam und erstellt eine
   Rückfallsicherung. Öffne nach erfolgreichem Abschluss `KiraBridge.app` in `~/Applications`.

Das Archiv enthält das App-/Dienstpaket; Python und uv bleiben Voraussetzungen.
Python 3.11 und uv 0.11.6 müssen vorher im Terminal verfügbar sein. Der Installer verbindet kein ChatGPT-Konto automatisch.
Nur bei fehlender Verbindung im lokalen Terminal
`~/.local/bin/kirabridge chatgpt setup --language de` starten und der
[Verbindungsanleitung](CHATGPT.md) folgen.

Nach Installation oder Update den [ChatGPT-Rückkanal prüfen](CHATGPT-RETURN.md). Browser und Desktop teilen die bestehende Kopplung.

Für Download und Prüfung desselben Archivs mit der GitHub CLI setze
`release_tag` auf den genauen Tag des gewählten Intel-Releases. Ersetze
den Platzhalter in der ersten Zeile vor der Ausführung.

```sh
release_tag='REPLACE_WITH_PUBLISHED_RELEASE_TAG'
download_dir=$(mktemp -d) &&
  gh release download "$release_tag" -R landjunge/KiraBridge -D "$download_dir" \
    -p 'KiraBridge-macos.tar.gz' -p 'KiraBridge-macos.tar.gz.sha256' &&
  (cd "$download_dir" &&
    shasum -a 256 -c KiraBridge-macos.tar.gz.sha256 &&
    tar -xzf KiraBridge-macos.tar.gz)
```

Fahre erst nach erfolgreicher Prüfung und Entpackung fort. Führe im
Verzeichnis mit dem entpackten Ordner `KiraBridge` aus (bei CLI-Download
zuerst `cd "$download_dir"`):

```sh
sh KiraBridge/install.sh --desktop --require-visible-terminal --language de --motion full
```

Reduzierte Bewegung: `--motion reduced`; Sprache: `--language de` oder `--language en`.
Diese Darstellungsschalter sind im aktuellen Paket vorhanden; für ältere Archive
nicht voraussetzen. Der Renderer wird aus dem geprüften Paket geladen; Fehler- und
Statusmeldungen haben Vorrang, statischer Text bleibt verfügbar.

`--preserve-aux-services` lässt Zusatzdienste einschließlich des ChatGPT-Tunnels
und seines HTTP-Gateways weiterlaufen. Ohne `--desktop` ist der Schalter nur
für ein Core-Update mit unveränderten Runtime- und Abhängigkeitsdateien bei
bereits gesundem Core verfügbar. Der Core startet beim Wechsel neu. Zusammen
mit `--desktop` aktualisiert der Schalter ausschließlich die App und die
Freigabekonsole. Dafür muss genau die geprüfte Paketversion bereits als Core
laufen. Beim Rückweg gilt der aufgezeichnete Umfang auch ohne erneute Angabe
des Schalters.

Neue Installation: Benutzerdateien mit eigenem Konfigurations-/Datenpfad.
Update: dieselbe versionierte Transaktion mit Backup, Leerlauf-, Ownership-,
Integritäts- und Healthprüfungen. Vorhandene Konfiguration, Zugangsdaten,
Berechtigungen, Whiteboards, Datenbank und Nutzerdateien erhalten. Keine Rechte
ändern, keine unbekannten Jobs wiederholen und fremde Dienste nicht ersetzen.
Ausnahme ab RC46: In einem vorhandenen `[threaddesk]`-Abschnitt (Start über
`-m threaddesk.ui.mcp_stdio`) zeigen `source_root` und `command` danach auf die
mitgelieferte Bibliothek `install/shared/threaddesk-<pin>/src` und das Python der
Release. `rollback` setzt genau diese zwei Werte zurück, solange sie seitdem
niemand geändert hat.

TollGate gehört ebenfalls zum Desktop-Paket. Der Installer legt das gepinnte
TollGate-Wheel (`TOLLGATE` in `scripts/build_release.py`) mit `--no-deps` in die
Release-venv, importiert offline `tollgate.agent_gate` und `tollgate.usage_ledger` und
trägt den Paketfingerabdruck in `release.json` ein. Vor jedem Agentenlauf fragt
KiraBridge die Budgetprüfung von TollGate; danach bucht es die gemeldeten Kosten des
Laufs im Kostenbuch von TollGate (Consumer = Agentname). Nur ein selbst gesetztes
Tagesbudget (`consumer_envelopes.<agent>.max_usd_day` in TollGate) kann einen Lauf
ablehnen. Ein Paket-Pin in `[workflow_control]` hat Vorrang vor dem Fingerabdruck der
Release.
Das Windows-Offlinepaket (`scripts/build_windows_standalone.py --tollgate-repo`) bringt
TollGate als Quelle mit und trägt den Fingerabdruck in `provenance.json` ein;
`Install.cmd`/`Update.cmd` prüfen ihn und den Import vor dem Umschalten.

KirOS gehört zum Desktop-Paket. Der Installer legt das gepinnte KirOS-Wheel
(`KIROS` in `scripts/build_release.py`) mit `--no-deps` in die Release-venv und
prüft es offline mit `import kirabridge.kiros_api` und `kiros --version`. Scheitert die
Prüfung, endet die Vorbereitung vor der Umschaltung. Den Pin hält der Workflow
`.github/workflows/kiros-pin.yml` aktuell: Nach jedem grünen KirOS-main-Push startet
ihn die KirOS-CI (stündlich als Rückfall), und er übernimmt den neuesten KirOS-main-Commit mit grüner KirOS-CI, baut und prüft das Wheel wie der Installer,
lässt die KirOS-Tests gegen diese KiraBridge und danach Verify (Linux und Windows, ohne
gehostetes macOS) laufen und mergt erst dann. Auf einen Rechner kommt die neue Fassung wie bisher mit dem nächsten
KiraBridge-Update. Ist `~/.local/bin/kiros` frei
oder bereits von KiraBridge verwaltet, folgt der Launcher der jeweiligen
KiraBridge-Release bei Aktualisierungen und Rollbacks. Eigenständige Befehle und
Symlinks bleiben erhalten. Der mitgelieferte Befehl ist über den am Installationsende
angezeigten Pfad erreichbar. Er liegt unter
`~/.local/share/kirabridge/install/releases/<version>-<source-12>/source/.venv/bin/kiros`.
Der aktuelle main-basierte Kandidat pinnt zusätzlich eine signierte eigenständige
`KirOS.app` in derselben versionierten Release und öffnet sie direkt aus dem
KiraBridge-Family-Header. Der veröffentlichte RC84 enthält diese Ergänzung noch
nicht. Eine separat verwaltete `~/Applications/KirOS.app` wird nicht ersetzt;
eine laufende ältere KirOS-App und ihre Release bleiben bis zum Prozessende
erhalten.

Der launchd-Benutzerdienst läuft weiter, wenn Terminal oder Browser geschlossen
werden. Die sichtbare Installation ist kein Fenster, das den Dienst am Leben hält.

Nach erfolgreicher Umschaltung und Prüfung stellt der Installer die Zusatzdienste
(`com.kirabridge.*` neben der Bridge, etwa Freigaben, Chat-Events, Grok) auf die neue
Release um: Pfade unter `install/releases/<version>/` werden ersetzt, die alte plist
liegt im Rückweg-Backup, der Dienst wird neu gestartet; der ChatGPT-Tunnel wird per
`kickstart -k` neu gestartet. Fehlt eine Datei in der neuen Release oder scheitert ein
Neustart, bleibt diese plist unverändert und die Zusammenfassung nennt sie; das Update
selbst gilt trotzdem. `rollback` stellt die umgestellten plists wieder her.

## macOS-PKG für App und Dienst

Prüfe unter **Apple-Menü → Über diesen Mac**, ob ein Intel-Prozessor oder ein Apple-Chip verbaut ist.
Wähle in der [Downloadleiste](../README.de.md) das passende PKG und hole die
zugehörige Datei `.sha256` aus demselben Release. Prüfe beides vor dem Öffnen.

### RC113 für einen Rückweg sichern

Falls du später zu RC113 zurückkehren möchtest, sichere vor dem Update das
Paket für deinen Prozessor zusammen mit dem Installationsbeleg und der
Transaktionssicherung. Verwende nur den passenden Befehlsblock in einem neuen
Verzeichnis. Die Befehle laden Dateien herunter und prüfen sie. Ein Downgrade
findet dabei nicht statt. Beachte für die Wiederherstellung den Abschnitt
[Status und Rückweg](#status-und-rückweg).

**[RC113 · Intel](https://github.com/landjunge/KiraBridge/releases/tag/macos-0.8.0rc113-intel)**

```sh
gh release download macos-0.8.0rc113-intel -R landjunge/KiraBridge -D intel-rc113 \
  -p 'KiraBridge-macOS-Intel.pkg' -p 'KiraBridge-macOS-Intel.pkg.sha256'
(cd intel-rc113 && shasum -a 256 -c KiraBridge-macOS-Intel.pkg.sha256)
```

**[RC113 · Apple Silicon](https://github.com/landjunge/KiraBridge/releases/tag/macos-0.8.0rc113-arm64)**

```sh
gh release download macos-0.8.0rc113-arm64 -R landjunge/KiraBridge -D arm64-rc113 \
  -p 'KiraBridge-macOS-AppleSilicon.pkg' -p 'KiraBridge-macOS-AppleSilicon.pkg.sha256'
(cd arm64-rc113 && shasum -a 256 -c KiraBridge-macOS-AppleSilicon.pkg.sha256)
```

### Installation

Öffne für die Installation die gewünschte, geprüfte PKG-Datei per Doppelklick.
macOS benötigt Administratorrechte für die Installationsdateien in
`/Library/Application Support/KiraBridge Installer/<commit>`. Das PKG ist unsigniert.
Der Installer prüft den eingebetteten Stand erneut. Das sichtbare Terminal installiert
die App in `/Applications` und den lokalen Dienst. Die eigenständige KirOS-App
bleibt erhalten. macOS 15 oder 26, Python 3.11 und uv 0.11.6 sind
erforderlich. Die gesperrten Python-Abhängigkeiten können Internetzugang erfordern.
App und Installer sind ad hoc signiert. Es liegt keine Apple-Notarisierung vor.

### Frühere Intel-Versionen

Für einen Abgleich mit der vorherigen Intel-Version kannst du RC111 separat sichern.

```sh
gh release download macos-0.8.0rc111-intel -R landjunge/KiraBridge -D intel-rc111 \
  -p 'KiraBridge-macOS-Intel.pkg' -p 'KiraBridge-macOS-Intel.pkg.sha256'
(cd intel-rc111 && shasum -a 256 -c KiraBridge-macOS-Intel.pkg.sha256)
```

Das DMG von RC84 bietet die ältere Desktop-Variante. Für reproduzierbare Vergleiche
bleibt das vorherige Intel-Archiv separat verfügbar. Jeder Befehl lädt ausschließlich
die genannten Dateien. Wende für einen Rollback die Schritte im Abschnitt weiter unten an.

```sh
gh release download macos-0.8.0rc110-intel -R landjunge/KiraBridge -D intel-rc110 \
  -p 'KiraBridge-macos.tar.gz' -p 'KiraBridge-macos.tar.gz.sha256'
gh release download v0.8.0rc84 -R landjunge/KiraBridge -D intel-rc84 \
  -p 'KiraBridge-macOS-Intel.dmg' -p 'KiraBridge-macOS-Intel.dmg.sha256'
```

Für einen lokalen Intel-Bau mit den Git-Quellen aus dem [RC111-Bericht](RELEASE-0.8.0rc111.md) verwende auf dem Intel-Mac folgende Befehle.

```sh
python3.11 scripts/build_release.py --out dist/intel --atlas-repo "$ATLAS_REPO" --adapters-repo "$ADAPTERS_REPO"
python3.11 scripts/build_installer_pkg.py --archive dist/intel/KiraBridge-macos.tar.gz --out dist/KiraBridge-macOS-Intel.pkg
```

## Status und Rückweg

Bei Ausfällen nach der Anmeldung zeigt `~/.local/bin/kirabridge doctor --live` ab macOS 13, welche Hintergrunddienste eine Freigabe benötigen. Ein laufender Prozess und der Eintrag „enabled“ bei launchctl belegen den nächsten Autostart nicht. Prüfe unter **Systemeinstellungen → Allgemein → Anmeldeobjekte & Erweiterungen** die Hintergrundaktivität für die gewünschten Dienste. Die Bridge, der Freigabedienst und der ChatGPT-Tunnel haben getrennte Dienstdefinitionen. Der ChatGPT-Tunnel wartet nach der Anmeldung bis zu 24 Stunden auf seinen lokalen MCP-Dienst. „Läuft, aber nicht verbunden“ bedeutet, dass der Prozess aktiv, die Verbindung aber nicht bereit ist. Prüfe nach der Freigabe die Diagnose erneut und beim nächsten regulären Login den Dispatcher und die Verbindung aus ChatGPT.

`~/.local/bin/kirabridge status` liest den tatsächlich antwortenden Dienst.
`python3.11 KiraBridge/installer/install.py status` nennt zusätzlich den
installierten Commit. Nach geklärter Leerlaufsituation kann der Betreiber
`launchctl kickstart -k gui/$(id -u)/com.kirabridge.bridge` verwenden und den
Status erneut lesen; dieser Neustart darf keine laufenden Aufträge unterbrechen.

Logs: `~/.local/share/kirabridge/install/logs/`. Backups und Laufzeiten:
`~/.local/share/kirabridge/install/`. Konfiguration und separate Zugangsdaten:
`~/.config/kirabridge/`. Kein PATH- oder Shellprofil wird für diese Installation
automatisch umgeschrieben.

Rollback aus dem erhaltenen, zuletzt installierten Paket, im sichtbaren Terminal:
`python3.11 KiraBridge/installer/install.py rollback --bundle KiraBridge --require-visible-terminal`.
Ohne `--bundle` bricht der Desktop-Schritt ab.
Vorhandene Guards und neue Daten bleiben erhalten; keine Datenbank unbesehen
zurückspielen. Erst eine erfolgreich gelesene alte Dienstversion bestätigt den
Rückweg. Ein Timeout oder nur zurückgesetzter Versionszeiger reicht nicht.

## Fehlerbehebung

- `BUSY`: gemeldete echte Arbeit prüfen und geordnet abschließen lassen. Keine
  Codex-/Grok-Sitzung töten und keine pauschale Queue-Löschung erzwingen.
- Sichtbarkeit/Fenster/TTY geändert: im einen eigenen bestätigten Arbeitsfenster
  fortsetzen; kein verstecktes Ersatzterminal. Keine fremde Session auswählen.
  Beendete Terminalfenster („[Prozess beendet]“) zählen bei der Prüfung nicht:
  Ihr Tab behält einen alten TTY-Namen, den macOS neu vergibt; nur laufende Tabs passen.
- Prüfsumme falsch: vor Ausführung abbrechen und autorisiertes Original beziehen.
- GitHub HTTP 403 oder 404: Tag, Dateiname und Anmeldung der GitHub CLI prüfen.
- Bereits belegter Port oder fremde Dienstdefinition: Besitzer klären, erhalten.
- Readiness-Timeout: Exitcode/Logs/Transaktion prüfen; keinen Erfolg behaupten.

[Nachgewiesener Intel-Rollback und ursprünglicher Fehler](https://github.com/landjunge/KiraBridge/blob/307004e5b2e4285c19e8d7544bedf45b28297a0b/docs/RC14-ROLLBACK-20261026.md).

## Historische Intel-Nachweise

[RC49](https://github.com/landjunge/KiraBridge/releases/tag/v0.8.0rc49)
erschien am 12. November 2026 aus dem Quellstand `edc4429`. Die
[Nachweise vom 7. November](evidence/readme-current-20261107.json) dokumentieren
auch die separat installierte RC40-Laufzeit aus dem Quellstand `d12838a`.

Für isolierte Intel-Upgrade- und Rollback-Prüfungen lade das RC59-Archiv
und seine Prüfsumme in einen leeren Ordner und prüfe das Archiv vor der Nutzung.

```sh
gh release download v0.8.0rc59 -R landjunge/KiraBridge \
  -p 'KiraBridge-macos.tar.gz' -p 'KiraBridge-macos.tar.gz.sha256' &&
  shasum -a 256 -c KiraBridge-macos.tar.gz.sha256
```

## Bekannte Einschränkungen in RC36

RC36 repariert die Fenstererzeugung bei minimierten Terminalfenstern; spätere
native Prüfungen reproduzierten aber einen Tabwechselfehler. Die lokalen
RC37–RC40-Reparaturen sind nicht in RC36 enthalten. Siehe [RC36-Bericht](TERMINAL-MINIMIZED-RC36-20261104.md)
und [anschließende Reparatur](TERMINAL-RECOVERY-20261104.md).
Interaktive Agentenmenüs wie `/resume` entsprechen keinem gewöhnlichen Arbeitsauftrag;
benutze bei benötigtem Menü das eigene Terminal des Agenten.

Apple Silicon, andere macOS-Versionen und andere Plattformen sind durch die
Intel-Releaseprüfungen nicht bestätigt. Eine empfangene oder freigegebene Anfrage
ist noch kein fertiger Auftrag; prüfe unklare Ergebnisse vor einer Wiederholung.
Gespeicherte Ergebnisse wecken keinen inaktiven Chat automatisch auf. Nicht jeder
Chat- oder Sprachmodus ist garantiert verfügbar.
[Releasedetails und Belege](evidence/readme-current-20261107.json).

## Wenn macOS die App blockiert

Die App hat keine Apple-Notarisierung. Prüfe die Herkunft vom verlinkten Release
und die Prüfsumme aus `SHA256SUMS`; bei Abweichung abbrechen. Wenn macOS eine
geprüfte App blockiert, der du vertraust, nutze die Freigabe für diese einzelne App
unter Systemeinstellungen → Datenschutz & Sicherheit, sofern angeboten.
Gatekeeper nicht pauschal deaktivieren. [Apples Anleitung](https://support.apple.com/en-us/102445).

## Andere Plattformen und optionale Werkzeuge

Die separate [Windows-Einrichtungsvorschau](WINDOWS-SETUP-20261104.md) bietet ein
begrenztes Tastatur-/Fenster-/MCP-Paket, keinen aktuellen macOS-Funktionsgleichstand
oder Windows-Dienstinstaller. Windows-/Installer- und Linux-/Debian-Serverarbeit
läuft weiter. Ältere veröffentlichte Linuxartefakte belegen keine Abnahme dieser
aktuellen Serverarbeit. Der Quellstand enthält einen separaten Linuxinstaller;
Paketbau und native Abnahme sind von dieser Intel-macOS-Anleitung getrennt.
ThreadDesk und Providerintegrationen sind optional, keine Kernvoraussetzungen.

[macOS-Vertrag](https://github.com/landjunge/KiraBridge/blob/307004e5b2e4285c19e8d7544bedf45b28297a0b/docs/INSTALL-MACOS.md),
[Teamkoordination](TEAM-ORCHESTRATION.md), [Werkzeuge und Grenzen](../README.de.md),
[ChatGPT-Einrichtung](CHATGPT.md), [RC36-Releasehinweise](https://github.com/landjunge/KiraBridge/blob/v0.8.0rc36/docs/RELEASE-0.8.0rc36.md).
