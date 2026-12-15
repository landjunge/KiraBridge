# KiraBridge als Linux-Server

KiraBridge läuft hier als privater MCP-Dienst in einer systemd-Benutzersitzung.
Das ist die Serverfassung von KiraBridge, nicht ThreadDesk Server&Sync und nicht
die macOS-Desktopinstallation.

## Download und Voraussetzungen

Wähle den veröffentlichten **Debian-Server**-Download in der
[README](https://github.com/landjunge/KiraBridge/blob/main/README.de.md) oder ein geeignetes `linux-*`-Release unter
[GitHub Releases](https://github.com/landjunge/KiraBridge/releases). Verwende für das x86_64-Archiv und seine
Prüfsummen einen leeren Ordner.

Für den optionalen Download per GitHub CLI ersetze zuerst den Platzhalter
durch das gewählte Tag `linux-v…`.

```sh
release_tag='REPLACE_WITH_PUBLISHED_LINUX_TAG'
archive="KiraBridge-${release_tag#linux-v}-Linux-x86_64.tar.gz"
gh release download "$release_tag" -R landjunge/KiraBridge \
  -p "$archive" -p "$archive.sha256" -p SHA256SUMS
```

Vorausgesetzt werden Debian 13 oder Ubuntu 24.04 x86_64, ein normaler Benutzer,
`sh`, `tar`, `curl`, CA-Zertifikate und `sha256sum`. Für den Standarddienst muss
der systemd-Benutzermanager laufen (`systemctl --user is-system-running`).
Der Bootstrap lädt uv 0.11.6 mit SHA-Prüfung, CPython 3.11.15 und gesperrte
Pythonabhängigkeiten von GitHub/PyPI. Das System-Python wird nicht ersetzt.
Das ist ein Onlineinstaller, kein vollständig offline nutzbares Paket. Keine
automatische Änderung an Administratorrechten, Paketverwaltung, Firewall,
Berechtigungen oder Linger. Bei `Linger=no` hängt die Dienstlebensdauer von der
Benutzersitzungsrichtlinie des Hosts ab; Betrieb über Logout/Neustart hinaus
benötigt einen vom Betreiber eingerichteten Benutzermanager.

## Paket prüfen

Das Archiv heißt `KiraBridge-<version>-Linux-x86_64.tar.gz`. Daneben liegt
dieselbe Prüfsumme in `SHA256SUMS` und in `<archiv>.sha256`.

```sh
sha256sum -c KiraBridge-*-Linux-x86_64.tar.gz.sha256
tar -xzf KiraBridge-*-Linux-x86_64.tar.gz
cd KiraBridge-*-Linux-x86_64
sha256sum -c SHA256SUMS
```

Bei einer Abweichung abbrechen. Das Paket akzeptiert Debian 13 und Ubuntu 24.04
auf x86_64.

## Installieren und aktualisieren

Als normaler Benutzer, ohne `sudo`:

```sh
sh install.sh --yes
```

Englisch: `sh install.sh --yes --language en`.
Nur die Laufzeit vorbereiten, ohne Dienst: `sh install.sh --prepare-only --yes`.
Launcher ohne Dienst: `sh install.sh --yes --service none`.

`install.sh` prüft das Paket, legt die gepinnte Laufzeit unter
`~/.local/share/kirabridge/releases/<version>-<commit>` ab und ruft
`installer/install.py` auf. Eine vorhandene Konfiguration und vorhandene
Zugangsdaten werden nicht ersetzt. Neue Aufgaben, Ergebnisse und
UNKNOWN-Zustände bleiben in der bestehenden Datenbank. Ein Rollback schreibt
kein altes Datenbankbackup darüber.

**KirOS ohne GUI im Entwicklungspaket.** Das Archiv enthält ein Wheel aus
dem in der zentralen Versionsquelle eingetragenen KirOS-Commit. Der Installer
prüft Commit und SHA-256, installiert dieses Wheel offline in der Laufzeit
des Releases und prüft `kiros --version`. Die erste Vorbereitung von
KiraBridge braucht weiterhin Netzwerkzugriff. Es startet keine Desktop-App
und kein zusätzlicher Dienst.

Nach der Aktivierung kannst du `~/.local/bin/kiros --version` aufrufen.
Bei eigenem `--launcher` liegt der verwaltete Befehl neben `kirabridge`.
Wenn dort schon eine eigene Datei oder ein Link liegt oder du nur
`--prepare-only` verwendet hast, nutze `<install-dir>/.venv/bin/kiros --version`.
In älteren Paketen kann KirOS fehlen.

Die passende ChatGPT-Events-Fassade und der Sender liegen als Quellstand unter
`<install-dir>/integrations/chat-events/` und verwenden den Core aus diesem
Paket. Richte die vorhandenen Events-Dienste getrennt nach der enthaltenen
README ein. Die Vorbereitung lässt bestehende Dienste weiterlaufen.

Der Dienst ist die Benutzerunit `kirabridge.service`:

```sh
systemctl --user status kirabridge.service
systemctl --user restart kirabridge.service
```

Die Unit folgt `examples/kirabridge.service`. Die optionale `secrets.env` liegt
neben der gewählten Konfigurationsdatei; eine isolierte Installation lädt nicht
die Standard-Umgebungsdatei einer anderen Installation.
Fehlt die Datei, startet der Dienst trotzdem. Es wird kein Linger gesetzt
und kein Systemdienst installiert.

## Zugang

Der Dienst spricht HTTP nur auf dem konfigurierten Loopback-Endpunkt.
Jeder Aufruf braucht `Authorization: Bearer`. Ohne oder mit falschem Token
antwortet der Dienst mit 401. `bridge_health` ist der authentifizierte
Gesundheitsaufruf. Er bestätigt den lokalen Dispatcher und nicht eine
ChatGPT-Verbindung.

Für einen vertrauenswürdigen Remoteclient die Loopbackbindung behalten und bei
Bedarf einen SSH-Tunnel nutzen, etwa
`ssh -N -L 18765:127.0.0.1:8765 benutzer@host`; der Client verwendet dann
`http://127.0.0.1:18765/mcp`. Bearer-Zugang lokal aus der privaten Datei
`~/.config/kirabridge/credentials.json` beziehen, niemals in URL, Shellverlauf
oder Bericht schreiben. ChatGPT-Verbindung, öffentlicher HTTPS-Endpunkt und
Kontoverknüpfung benötigen gesonderte Einrichtung; die Installation stellt sie
nicht automatisch her.

## Grenzen

Direkte Befehle über `terminal_control` / `terminal.visible` sowie ChatGPTs normale
`terminal.execute`-Route führen exakte argv in einer neuen kurzlebigen Linux-PTY
der Bridge aus. Ergebnisse binden Auftrag, PID und TTY an zusammengeführte
stdout/stderr-Ausgabe, beobachteten Exitstatus und Cleanupbelege. Ein Timeout
beendet nur diese eigene Prozesssitzung. Die PTY wird danach geschlossen; bestehende
Benutzershells werden nicht übernommen. Ausgabe über `terminal.output` am
Originalauftrag nachlesen; unsichere Befehle nicht wiederholen. Rechte-, Programm-
und Arbeitsverzeichnisprüfungen gelten weiter. `create_if_needed` betrifft nur
macOS-Fenster; beide Werte verwenden unter Linux eine temporäre PTY. Explizite
Pane-Ziele und privilegierte Direktausführung sind nicht unterstützt. Für vorhandene
eigene interaktive Sitzungen dienen die getrennten Sessionwerkzeuge.

Auf diesem Server gibt es keine macOS-GUI, kein Terminal.app, keine native
Tastatursteuerung und keine Desktop-Sitzung. Die Zwischenablage ist nur
verfügbar, wenn `wl-clipboard` oder `xclip` vorhanden ist, und der Server
braucht sie nicht. `platform.status` und `bridge_health` melden diese
Grenzen. Sie behaupten keine GUI-Parität.

### Nachweise zum früheren Debian-Release

Das [RC41-Archiv](https://github.com/landjunge/KiraBridge/releases/tag/linux-v0.8.0rc41) ist die Basis für die
isolierten Debian-Upgrade- und Rollback-Prüfungen. Der
[Abnahmebeleg für RC41](evidence/debian-dirktest-release-20261107.json)
beschreibt diesen nativen Debian-Lauf. macOS-Prüfungen und Ubuntu-Container-Smokes
decken andere Umgebungen ab. So rufst du die RC41-Basis in einem leeren
Ordner ab und prüfst das Archiv:

```sh
gh release download linux-v0.8.0rc41 -R landjunge/KiraBridge \
  -p 'KiraBridge-0.8.0rc41-Linux-x86_64.tar.gz' \
  -p 'KiraBridge-0.8.0rc41-Linux-x86_64.tar.gz.sha256' &&
  sha256sum -c KiraBridge-0.8.0rc41-Linux-x86_64.tar.gz.sha256
```

## Rollback

Mit denselben Pfaden wie bei der Installation:

```sh
~/.local/share/kirabridge/releases/<version>-<commit>/.venv/bin/python3 \
  installer/install.py rollback \
  --prefix "${XDG_DATA_HOME:-$HOME/.local/share}/kirabridge/install" \
  --config "${XDG_CONFIG_HOME:-$HOME/.config}/kirabridge/config.toml" \
  --launcher "$HOME/.local/bin/kirabridge" \
  --service systemd-user
```

Der Rückweg stellt den vorherigen Launcher und die Unit wieder her. Für
`kiros` stellt er den vorherigen verwalteten Launcher wieder her oder entfernt
den erstmals angelegten Launcher. Fremde oder nachträglich ersetzte Launcher
bleiben erhalten. Konfiguration, Zugangsdaten, Aufgaben und UNKNOWN-Zustände
behalten ihren aktuellen Stand.
Paketversion sowie ThreadDesk-, KirOS- und TollGate-Quellcommits stehen gemeinsam in [der validierten Versionsquelle](../src/kirabridge/release-versions.json). Linux-Serverpakete und Desktoppakete verwenden dieselbe Quelle.
