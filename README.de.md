<!-- readme-header-v1: Kopf nach ThreadDesk docs/contracts/readme-header-v1.md. Nicht von Hand umgestalten; scripts/readme_header.py apply/check verwenden. -->

<p align="center"><a href="README.md">English</a> &nbsp;|&nbsp; <strong>Deutsch</strong></p>

<p align="center">
  <img src="assets/readme/normalized/KiraBridge-large.svg" alt="KiraBridge" width="256" height="256">
</p>

<p align="center">
  <a href="https://github.com/landjunge/ThreadDesk/blob/main/README.de.md" title="ThreadDesk"><img src="assets/readme/normalized/ThreadDesk-small.svg" alt="ThreadDesk" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/4AllPass/blob/main/README.de.md" title="4AllPass"><img src="assets/readme/normalized/4AllPass-small.svg" alt="4AllPass" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/TollGate/blob/main/README.de.md" title="TollGate"><img src="assets/readme/normalized/TollGate-small.svg" alt="TollGate" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/AgentAuthority/blob/master/README.de.md" title="Agent Authority"><img src="assets/readme/normalized/Agent-Authority-small.svg" alt="Agent Authority" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/BlockDesign/blob/main/README.de.md" title="BlockDesign"><img src="assets/readme/normalized/BlockDesign-small.svg" alt="BlockDesign" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KirOS/blob/main/README.de.md" title="KirOS"><img src="assets/readme/normalized/KirOS-small.svg" alt="KirOS" width="48" height="48"></a>
</p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/design/wordmarks/KiraBridge-dark.svg"><img src="assets/design/wordmarks/KiraBridge-light.svg" alt="KiraBridge" width="312"></picture></p>

<!-- AUTO-DOWNLOADS:START -->
<p align="center">
  <img src="assets/readme/download-macos-apple-silicon.svg" alt="macOS Apple Silicon: In Vorbereitung / Coming soon" width="190" height="52">
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc84/KiraBridge-macOS-Intel.dmg" title="KiraBridge-macOS-Intel.dmg herunterladen / download"><img src="assets/readme/download-macos-intel.svg" alt="Download macOS Intel 0.8.0rc84" width="190" height="52"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc83/KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip" title="KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip herunterladen / download"><img src="assets/readme/download-windows.svg" alt="Download Windows 0.8.0rc83" width="190" height="52"></a>
  &nbsp;
  <img src="assets/readme/download-linux-desktop.svg" alt="Linux Desktop: In Vorbereitung / Coming soon" width="190" height="52">
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/linux-v0.8.0rc83/KiraBridge-0.8.0rc83-Linux-x86_64.tar.gz" title="KiraBridge-0.8.0rc83-Linux-x86_64.tar.gz herunterladen / download"><img src="assets/readme/download-debian-server.svg" alt="Download Debian Server 0.8.0rc83" width="190" height="52"></a>
</p>
<!-- AUTO-DOWNLOADS:END -->

**Intel-Mac:** Der DMG-Knopf installiert nur die Desktop-App. Für die App **und** den KiraBridge-Dienst brauchst du `KiraBridge-macos.tar.gz` aus dem Intel-Release. Folge dafür der Anleitung weiter unten.

**Veröffentlichte Downloads:** macOS Intel **0.8.0rc84**, Windows x64 **0.8.0rc83**, Debian Server x64 **0.8.0rc83**. Der Quellstand auf `main` ist derzeit **0.8.0rc88**; dafür ist kein Installer veröffentlicht. Pakete und Prüfsummen stehen unter [GitHub Releases](https://github.com/landjunge/KiraBridge/releases).

Die Schaltflächen verlinken veröffentlichte Installationspakete aus der neuesten geeigneten Desktop-Veröffentlichung und dem separaten Debian-Server-Zweig. Erfolgreiche macOS-Builds auf `main` speichern ihre Pakete vorübergehend als Artefakte in GitHub Actions. Die veröffentlichte Windows-x64-Vorabversion ist ein eigenständiges ZIP. Folge zur Einrichtung der verlinkten Windows-Anleitung. [macOS-Builds auf main](https://github.com/landjunge/KiraBridge/actions/workflows/macos-build-main.yml) · [Windows-Einrichtung](docs/WINDOWS-SETUP.md)

<sub>macOS-DMGs: nicht von Apple notarisiert. Beim ersten Start kann eine Freigabe unter Systemeinstellungen → Datenschutz & Sicherheit nötig sein. Das bisherige macOS-Archiv ist keine DMG.</sub>

<p align="center"><strong>Du sprichst mit deiner KI. KiraBridge verbindet Sprache mit der Steuerung deines Computers.</strong></p>


### Welchen Download brauche ich?

- **Intel-Mac, nur die Desktop-App:** Nutze oben den DMG-Button **macOS Intel**. Das DMG installiert den KiraBridge-Dienst nicht.
- **Intel-Mac, Desktop-App und Dienst:** Lade `KiraBridge-macos.tar.gz` und die SHA-256-Prüfsumme aus [demselben Intel-Release](https://github.com/landjunge/KiraBridge/releases/tag/v0.8.0rc84). Prüfe das Archiv und starte das enthaltene Installationsskript nach der [macOS-Anleitung](docs/INSTALL-DE.md).
- **Windows x64:** Entpacke das Windows-ZIP und öffne per Doppelklick `Einrichtung-starten.cmd`. [Windows-Einrichtung](docs/WINDOWS-SETUP.md)
- **Debian Server x64:** Nutze den separaten Server-Download und folge der [Debian-Server-Anleitung](docs/INSTALL-LINUX-SERVER.md).

[ChatGPT verbinden](docs/CHATGPT.md) ist ein eigener Schritt nach der Installation. Der Download und die Installation verbinden dein Konto noch nicht.

<!-- family-discovery-v1 -->
## Die KiraBridge Family

**Sag, was erledigt werden soll. Lass mehrere KI-CLIs an einem gemeinsamen Auftrag arbeiten.**

Über KiraBridge gibst du den Auftrag in ChatGPT per Sprache oder Text. In KirOS stellst du ein Team aus CLIs wie Codex und Claude zusammen und bestimmst, welche davon die anderen koordiniert, auch über Anbietergrenzen hinweg. Der Koordinator teilt den Auftrag auf, gibt Teile an die anderen CLIs und führt die Ergebnisse zusammen. KirOS verwaltet die Terminal-Sitzungen selbst und zeigt sie nebeneinander. Du musst also nicht raten, welches von drei offenen Codex-Fenstern zu deinem Auftrag gehört.

ThreadDesk hält den Auftrag zusammen: von der ersten Idee über Entscheidungen bis zum Arbeitsstand. Wenn ein anderer Agent übernimmt, kann er dort nachsehen, was schon versucht wurde und wo es weitergeht.

Die Werkzeuge bleiben eigenständig. Zusammen sollen sie einen Auftrag durchgängig nachvollziehbar machen: Welche Sitzung hat ihn übernommen? Welcher Zugang war freigegeben? Was hat es gekostet und welches Ergebnis ist belegt? Dafür greifen 4AllPass, TollGate und Agent Authority ineinander. KiraBridge ist der Zugang per Sprache, auch für freigegebene Funktionen auf deinem Rechner.

Wir bauen daran noch. Was du heute ausprobieren kannst und was noch in Entwicklung ist, steht im jeweiligen Repo. Wer testen, Fehler melden oder mitentwickeln möchte, ist willkommen.

- [KirOS](https://github.com/landjunge/KirOS#readme): Eigenständige CLI und sichtbare Sitzungen für KI-Teams.
- [ThreadDesk](https://github.com/landjunge/ThreadDesk#readme): Entscheidungen, Arbeitsstände und Übergaben festhalten.
- [TollGate](https://github.com/landjunge/TollGate#readme): Modellwahl und Kostenlimits kontrollieren.
- [4AllPass](https://github.com/landjunge/4AllPass#readme): Lokaler Passworttresor.
- [AgentAuthority](https://github.com/landjunge/AgentAuthority#readme): Agentenaktivitäten und Belege nachlesen.
- [KirasShowbox](https://github.com/landjunge/KirasShowbox#readme): Webvorschauen und Einbettungen selbst hosten.

**Mitmachen:** [Offene Aufgaben und Fehler ansehen](https://github.com/landjunge/KiraBridge/issues).

**Erste Aufgaben zum Mitmachen:** [Intel-Mac-Erststart prüfen](https://github.com/landjunge/KiraBridge/issues/521) · [ChatGPT-Verbindung erklären](https://github.com/landjunge/KiraBridge/issues/522).

## Du sprichst. Dein KI-Team arbeitet.

**Ein Gespräch. Mehrere KI-Agenten. Ein gemeinsames Projekt.**

Stell dir vor, du sprichst mit ChatGPT im Live-Sprachmodus. Ganz natürlich, ohne komplizierte Befehle eingeben zu müssen. Du entwickelst eine Idee, besprichst ein Projekt oder erklärst, was du erreichen möchtest. Doch diesmal endet die Arbeit nicht mit einer Antwort im Chat.

Mit KiraBridge kann deine KI mit deinem Computer arbeiten, Informationen organisieren, Entwicklungspläne erstellen und Aufgaben an andere KI-Agenten übergeben. Während du bereits über deine nächste Idee nachdenkst, kann dein KI-Team an der Umsetzung arbeiten.

## Deine Stimme wird zur Schnittstelle

KiraBridge verbindet ChatGPT mit deinem Computer, deinen Servern und einer Familie spezialisierter Werkzeuge. Sprich in natürlicher Sprache, um freigegebene Dateien zu lesen und zu bearbeiten, unterstützte Anwendungen zu bedienen, erlaubte Befehle auszuführen, Projekte zu organisieren und Arbeitsaufträge zu verteilen. Du bestimmst, welche Möglichkeiten deine KI erhält.

## Ein ganzes KI-Team statt eines einzelnen Assistenten

KiraBridge verbindet eingerichtete Terminal-Agenten wie Codex, Claude und Qwen über gemeinsame Nachrichtenkanäle. Die Agenten können miteinander kommunizieren, Aufgaben austauschen und Ergebnisse zurückmelden.

Im Entwicklungsstand prüft KiraBridge den ausgewählten Mac-Terminaltab vor dem Einfügen und vor Return erneut. Eine Quittung bestätigt den Empfang der Nachricht. Antwort und Abschluss des Auftrags werden getrennt erfasst. Prüfe bei unklarem Ausgang den Auftragsstatus. Sende dieselbe Nachricht nicht erneut, solange nicht bestätigt ist, dass sie nicht angenommen wurde.

Im RC91-Entwicklungsstand verändert das Öffnen des Nachrichtenverlaufs keine Quittungen. Für die direkte Zustellung gibt es einen Versuch.

Über die Koordinatorrolle kannst du einem Agenten die Organisation deines KI-Teams übertragen. Er verteilt Aufgaben und führt Ergebnisse zusammen. Die Rolle ist nicht grundsätzlich an einen bestimmten Anbieter gebunden; die verfügbaren Kombinationen hängen von der Einrichtung und den unterstützten Schnittstellen ab.

Der [zentrale Rollenkatalog](docs/ROLE-PROFILES.md) definiert die Aufgaben von Koordinator, Worker und Hausmeister unabhängig von CLI und Modell. KirOS kann ihn zur Teamzusammenstellung nutzen. Die tatsächlichen Berechtigungen folgen weiterhin den eingerichteten Freigaben.

Der zuschaltbare Workplan Loop ist in Entwicklung. Er setzt einen offenen Plan in derselben unterstützten CLI-Sitzung fort, sobald ThreadDesk den Planstatus bestätigt und die CLI eingabebereit ist. [Workplan Loop](docs/WORKPLAN-LOOP.md)

Du musst nicht jedes Terminal selbst bedienen und jeden Arbeitsauftrag einzeln weitergeben.

**Du konzentrierst dich auf deine Ziele. Dein KI-Team kümmert sich um die Arbeitsteilung.**

## ThreadDesk – Aus Gesprächen entsteht Wissen

Eine gute Idee sollte nicht irgendwo in einem Chatverlauf verloren gehen. Mit [ThreadDesk](https://github.com/landjunge/ThreadDesk) erhält KiraBridge eine gemeinsame Wissens- und Projektumgebung.

Während du mit ChatGPT sprichst, kannst du:

- Neue Threads und Whiteboards anlegen.
- Ideen sammeln und miteinander verknüpfen.
- Konzepte und Entwicklungspläne erarbeiten.
- Bestehende Projekte organisieren.
- Entscheidungen und Fortschritte dokumentieren.
- Arbeitsaufträge für deine KI-Agenten vorbereiten.

Deine Agenten können gemeinsame Whiteboards lesen, Entwicklungspläne abrufen, Aufgaben bearbeiten und ihre Ergebnisse dokumentieren. So entsteht ein wachsendes Wissensnetz, auf dem du und deine KI-Agenten gemeinsam aufbauen können.

Im Entwicklungsquellstand kann der optionale ThreadDesk-Leseproxy die lokale Suche in Threadfeldern und Whiteboard-Einträgen in einer begrenzten Anfrage verbinden. Die Ergebnisse weisen die Abdeckung je Quelle aus und können unvollständig sein.

## Deine Ideen kennen keinen Standort

Du bist unterwegs und hast plötzlich eine Idee? Nimm dein Smartphone und sprich mit ChatGPT.

Über eine eingerichtete und erreichbare Serverumgebung kannst du mit ThreadDesk arbeiten, Ideen festhalten, neue Threads anlegen und Projekte weiterentwickeln – selbst wenn dein Computer zu Hause ausgeschaltet ist. Mit eingerichteter und funktionierender Synchronisation kannst du später an deinem Arbeitsplatz auf dem aktualisierten Wissensstand weiterarbeiten.

**Dein Computer kann ausgeschaltet sein. Deine Ideen müssen deshalb nicht warten.**

## Eine Werkzeugfamilie, die zusammenarbeitet

- **KiraBridge:** Rechnersteuerung, Kommunikation und Zusammenarbeit zwischen ChatGPT, Computern, Servern und KI-Agenten.
- **[ThreadDesk](https://github.com/landjunge/ThreadDesk):** Vernetztes Wissen, Ideen, Projekte, Whiteboards, Entwicklungspläne und Entscheidungen.
- **[4AllPass](https://github.com/landjunge/4AllPass):** Geschützte Verwaltung von Zugangsdaten und API-Schlüsseln, getrennt von der eigentlichen Agentenarbeit.
- **[TollGate](https://github.com/landjunge/TollGate):** Budgets, Verbrauch und Kostenlimits für KI-Agenten.
- **[Agent Authority](https://github.com/landjunge/AgentAuthority):** Nachvollziehbarkeit von Agentenaktivitäten, Zuständigkeiten und Arbeitsnachweisen.
- **[KirOS](https://github.com/landjunge/KirOS):** Die Arbeitsfläche in Entwicklung, auf der du Agententeams organisierst und ihre Terminalsitzungen startest.
- **[BlockDesign](https://github.com/landjunge/BlockDesign):** Ein eigenständiger Layout-Editor, kein Kernprodukt der Family. Eine Anbindung ist nicht bestätigt.

## Der Hausmeister – Ordnung für dein wachsendes Wissen

Je mehr Ideen, Projekte und Agenten zusammenkommen, desto wichtiger wird eine übersichtliche Organisation. Deshalb entwickeln wir den produktübergreifenden Hausmeister.

Er soll regelmäßig Projektstrukturen überprüfen, zusammengehörige Themen erkennen, Doppelungen und Widersprüche aufdecken und Entwicklungspläne auf fehlende Zusammenhänge untersuchen. Du sollst nicht jedes Whiteboard selbst durchsehen müssen. Der Hausmeister unterstützt die Organisation und liefert Verbesserungsvorschläge; Entscheidungen und Freigaben bleiben unter deiner Kontrolle.

## Für wen ist KiraBridge geeignet?

- **Entwickler:** Projekte organisieren, KI-Agenten koordinieren und Entwicklungsaufgaben verteilen.
- **Selbstständige und Unternehmen:** Arbeitsabläufe vereinfachen, Informationen verknüpfen und Projekte strukturieren.
- **Projektleiter:** Aufgaben, Entscheidungen und Fortschritte zusammenführen.
- **Kreative und Forscher:** Ideen entwickeln, Wissen organisieren und komplexe Vorhaben vorbereiten.
- **Privatanwender:** Digitale Aufgaben mit natürlicher Sprache vereinfachen.
- **Menschen mit eingeschränkten Bedienmöglichkeiten:** Alternative Zugänge zur klassischen Computerbedienung nutzen.

## Desktop und Server

### KiraBridge Desktop

Verbinde ChatGPT mit deinem Arbeitsplatz. Nutze freigegebene Dateien, unterstützte Anwendungen, lokale Werkzeuge und eingerichtete Terminal-Agenten.

Im aktuellen macOS-Quellstand bleibt der bestätigte Exitcode eines sichtbaren Befehls erhalten, auch wenn sich danach der Fensterinhalt nicht lesen lässt. KiraBridge meldet den Lesefehler separat.

Im Entwicklungsstand hat das ThreadDesk-Dashboard zwei eindeutige Werkzeugnamen: `td_dashboard` für den bisherigen Aufruf und `td_command_dashboard` für den Befehl mit Arbeitsbereich und Argumenten. Beim Aufruf fragt die Bridge nur das benötigte Werkzeugschema ab.

In der RC91-Mac-App erkennst du einen ThreadDesk-Eintrag, seine Verknüpfungen und den Dokumenttitel an derselben Farbe. Die beiden Reiter jeder Showbox-Seitenleiste teilen sich die verfügbare Breite gleichmäßig.

### KiraBridge Server

Betreibe KiraBridge auf einem Debian-Server, unabhängig von deinem Desktop-Computer. Die Server-Version arbeitet ohne grafische Benutzeroberfläche und stellt authentifizierte MCP-Schnittstellen für unterstützte serverseitige Aufgaben bereit. In Verbindung mit einer eingerichteten ThreadDesk-Serverumgebung kannst du auch unterwegs an deinem gemeinsamen Wissensstand arbeiten.

Das Linux-Serverpaket für x86_64 enthält im RC91-Entwicklungsstand die KirOS-Kommandozeile, die Dateien für Chat Events und die Bibliothek zum Lesen von PDFs. Die [RC91-Versionshinweise](docs/RELEASE-0.8.0rc91.md) beschreiben den Quellstand. Die Downloadlinks oben beziehen sich auf veröffentlichte Pakete.

### Showbox-Kampagnen — Entwicklungsstand

Der Quellstand der Standalone-Konsole kann optionale Kampagnen in der linken und rechten Seitenleiste anzeigen. Kampagnenfeeds werden ohne Konsolenzugangsdaten gelesen; importierte ZIP-Dateien werden geprüft und lokal für Produkt und Seite gespeichert. Ein kompatibler nativer Family-Host kann denselben Player über die lokale Route `/showbox-panel` laden. Im Quellstand der nativen KiraBridge-App bietet jede Seitenleiste direkt unter der Kopfzeile eine optionale Showbox-Registerkarte; in den Einstellungen lässt sie sich je Seite ausblenden. Dem installierten RC84-Helper fehlt diese Route noch. Die Steuerelemente sind erst mit einem passenden, geprüften und veröffentlichten Helper-Build verfügbar.

## Deine KI. Deine Regeln.

KiraBridge setzt auf definierte Berechtigungen, authentifizierte Verbindungen und nachvollziehbare Arbeitsabläufe. Du bestimmst, welche Werkzeuge, Dateien und Aktionen deiner KI zur Verfügung stehen. Nachrichten und Ergebnisse sind in der lokalen Konsole nachvollziehbar. Die einzelnen Produkte behalten ihre eigenen Zuständigkeiten.

## Verfügbarkeit und Entwicklungsstand

Bereits nutzbare Funktionen umfassen abhängig von Plattform, Einrichtung und Freigaben die lokale Rechnersteuerung, MCP-Kommunikation, Nachrichtenkanäle, Agentenkoordination und die Zusammenarbeit mit ThreadDesk. Die gemeinsame KirOS-Sitzungsumgebung, der produktübergreifende Hausmeister und weitere Integrationen befinden sich in unterschiedlichen Entwicklungs- und Testphasen. Die technischen Referenzen dokumentieren den jeweiligen Funktionsstand.

Der aktuelle macOS-Entwicklungsstand paketiert ein separat quellgepinntes **KirOS.app** neben KiraBridge in der versionierten Release; der veröffentlichte RC84 enthält diese Ergänzung noch nicht. Im aktualisierten Kandidaten öffnet das **KirOS**-Icon dieses Fenster; beide nativen Apps nutzen denselben Magneten in der Titelleiste, Teams und Layouts bleiben gespeichert. Eine unabhängig installierte KirOS-App und laufende KirOS-Sitzungen bleiben erhalten.
Im Entwicklungsstand bereitet der macOS-Installer den KiraBridge-Ordner unter
dem von `kirabridge paths` gemeldeten Family-Stamm vor. Standard ist
`~/Library/Application Support/KiraBridge Family/KiraBridge`; vorhandene Ordner
und Daten bleiben erhalten.
Beim Teamwechsel, Teilen, Größenändern und Auskoppeln läuft dieselbe Sitzung
weiter. Links stehen Team und Verknüpfungen, rechts die Dateivorschau für den
Arbeitsordner des Teams.
[Bedienung und Prüfung](docs/UI-SCHEMA.md#kiros-team-workspace)

Der macOS-Entwicklungsstand bietet eine **ThreadDesk**-Arbeitsfläche zum Lesen
markierter Threads, Whiteboards und ihrer sichtbaren Abhängigkeiten. Sie braucht
eine kompatible ThreadDesk-Verbindung. Die vollständige ThreadDesk-App lässt
sich aus der Arbeitsfläche öffnen. [ThreadDesk-Arbeitsfläche](docs/UI-SCHEMA.md#threaddesk-work-area)

## Downloads

Dem rc88-Adapter fehlt die kontogebundene TollGate-Reservierung. Kostenpflichtige OpenRouter-Modelle bleiben auch mit gesetzter Preisgrenze gesperrt.

**Private Testpakete:** Installierte Entwicklungsstände können aktueller sein als die öffentlichen Downloads. Private Pakete sind keine öffentlichen Releases.

- **macOS Intel:** Veröffentlichte Desktop-Pakete.
- **Debian x86_64:** Separat veröffentlichte Server-Pakete.
- **Windows:** Experimentelle Pakete mit eigenen Testnachweisen.
- **macOS Apple Silicon und Linux Desktop:** In Vorbereitung.

[Veröffentlichungen und Prüfsummen](https://github.com/landjunge/KiraBridge/releases)

## Erste Schritte

1. Installiere KiraBridge auf deinem Computer oder Server.
2. Richte die Verbindung zu ChatGPT ein.
3. Lege die gewünschten Berechtigungen fest.
4. Starte mit einer kleinen Aufgabe, etwa dem Lesen einer Datei aus einem erlaubten Ordner.
5. Erweitere deine Arbeitsumgebung um weitere Agenten und Werkzeuge.

### Installationsanleitungen

- [macOS](docs/INSTALL-DE.md)
- [Debian Server](docs/INSTALL-LINUX-SERVER.md)
- [Windows](docs/WINDOWS-SETUP.md)
- [ChatGPT verbinden](docs/CHATGPT.md)

## Technische Dokumentation

Eine reine Eingabe meldet submitted. Arbeit und Antwort bleiben unbestätigt. OpenRouter unterscheidet Vorbereitung, Versuch und HTTP-Annahme.

Manuelle Aufträge müssen vor dem Abschluss angenommen werden. Wer einen Auftrag in einer CLI-Sitzung annimmt, schließt ihn in derselben aktiven Sitzung ab. Archivierte Sitzungen können frühere Zustellungen weiterhin quittieren. Für verknüpfte KirOS-Mitglieder muss das Register eine exklusive Zuordnung unterstützen.

- [Technische Referenz und Plattformnachweise](docs/README-REFERENCE.de.md)
- [Terminal und Desktop-Oberfläche](docs/UI-SCHEMA.md)
- [CoreMIDI](docs/COREMIDI.md) und [MIDI-Router und virtuelles MCU-Pult](docs/MIDI-ROUTER-MCU.md) (optionales MIDI-Backend)
- [CLI-Versionsinventar](docs/CLI-VERSION-INVENTORY.md)
- [Native Codex-Anbindung](docs/NATIVE-CODEX-BINDING.md)
- [Codex-Zwischenstände und Abschluss über MCP Events (experimentell)](integrations/chat-events/README.md)
- [Diagnose und Aufbewahrung](docs/DIAGNOSTICS-20261018.md)

KirOS prüft vor der Weitergabe manueller Eingaben das ausgewählte Terminal und das aktive Eingabefeld.

## Lizenz

[Netzwerkpunkt Personal Use License 1.0](LICENSE)

---

**Du lieferst die Ideen. Deine KI hilft dir, daraus Wirklichkeit zu machen.**

KiraBridge – Deine Stimme. Dein Wissen. Dein KI-Team.
