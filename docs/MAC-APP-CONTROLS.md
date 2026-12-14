# Mac-App-Steuerung aus dem lokalen Checkout

Logic, TextEdit und QuickTime verwenden den vorhandenen lokalen KiraBridge-Daemon.
Sie setzen eine laufende App und AX-Zugriff des nativen Workers voraus.
Kurzbefehle verwendet die lokale Apple-CLI und einen eigenen Swift-Dialoghelfer. Es gibt keinen neuen MCP-Server. Aus dem Worktree mit
einer vorhandenen KiraBridge-Python-Umgebung ausführen.

```sh
PYTHONPATH=src python -m kirabridge.app_controls logic --language de
PYTHONPATH=src python -m kirabridge.app_controls logic --language de --navigate
PYTHONPATH=src python -m kirabridge.app_controls textedit /tmp/KB-Beispiel.txt
```

- **Logic Pro 12.2 (6644)** liest die I/O-Puffergröße in Samples. Ohne
  `--navigate` muss das Einstellungsfenster bereits sichtbar sein. Mit dieser
  Option darf bei fehlendem Fenster genau ein `accessibility.action`-Auftrag
  den Menüeintrag „Audio …“ aufrufen. Das App-Menü muss in der gewählten Sprache
  vorliegen. Die Zuordnung akzeptiert Deutsch und Englisch (Settings oder
  Preferences). Nur Deutsch wurde live geprüft. Der Reiter Geräte bzw. Devices
  muss aktiv sein. Die Steuerung wechselt weder Reiter noch Werte. Sie fordert
  keinen Fokus an. Eine inaktive App kann das Fenster erst nach Aktivierung
  zeigen. In diesem Fall nur lesend nachprüfen.
- **TextEdit 1.20 (409)** vergleicht ein bereits geöffnetes UTF-8-Testdokument
  mit einer Datei von höchstens 256 KiB. Der Fenstertitel muss exakt dem
  Dateinamen entsprechen. Der vollständige Inhalt muss übereinstimmen, auch
  Zeilenenden. Das Ergebnis enthält den SHA-256-Hash. Es belegt den sichtbaren
  Text, keine Pfadidentität und keinen Schreibvorgang.

Bei den drei AX-Leseprofilen bestätigt `verified` zwei übereinstimmende Beobachtungen.
`ambiguous`, `not_found`, `wrong_tab`, `unsupported_version`, `changed` und
`incomplete` sind unterschiedliche Grenzen. Native Fehlercodes bleiben sichtbar.
Bei einem unklaren Navigationsauftrag die ausgegebene `navigation_task` mit
`task_get` prüfen. Ein erneuter Aufruf mit `--navigate` wäre ein neuer Auftrag.

## Erweiterung

In `src/kirabridge/app_controls/profiles.py` Bundle-ID, Build, Version,
Sprachvarianten und die Profilrevision angeben. In `goals.py` den fachlichen
Nachweis ergänzen und mit einem passenden Fenster und Ziel verbinden. Der
Resolver bindet Prozessstart und Worker-Generation, durchläuft Menüpfade nach
Rolle und lokalisiertem Titel und ergänzt abgeschnittene Teilbäume gezielt.
Die Leseprofile benötigen keine stabilen AX-Kennungen. Flüchtige
`_NS`-Nummern, Reihenfolge und absolute Bildschirmpositionen entscheiden nie.
Das Logic-Profil verlangt eine in beide Richtungen eindeutige Zeile im selben
Container. Eine zusätzliche Navigation erfordert eigenen geprüften Code.

Pro Daemon-Aufruf stehen 120 native Leseabfragen zur Verfügung, pro Fenster maximal
2048 zusammengeführte Knoten. Die nativen Zeit- und Bytebudgets gelten weiterhin.
AX-Snapshots sind nicht atomar. Zwei Beobachtungen vergleichen die Revisionen
der Zielknoten und ihrer Elternpfade. Zwischenzeitliche Änderungen, die vor
der zweiten Beobachtung wieder verschwinden, sind nicht ausgeschlossen.
Die Versionsprüfung verwendet die Info.plist des gemeldeten App-Pfads.

## Katalog, QuickTime und Kurzbefehle

```sh
PYTHONPATH=src python -m kirabridge.app_controls catalog
PYTHONPATH=src python -m kirabridge.app_controls quicktime /tmp/KB-Beispiel.wav
PYTHONPATH=src python -m kirabridge.app_controls shortcuts
PYTHONPATH=src python -m kirabridge.app_controls shortcuts --run --allow-once
```

Der Katalog enthält die unterstützten Ziele und Referenzversionen. Erst der
Profilaufruf prüft die tatsächliche Installation. Bei QuickTime und Kurzbefehle
weist `reference_build: false` auf eine andere Version oder einen anderen Build
hin. Das Ergebnis gilt nur für die konkret beobachteten Merkmale. Unbekannte
Beschriftungen und konkurrierende Treffer ergeben keine Bestätigung.

**QuickTime Player** sucht genau ein Fenster mit dem vollständigen Dateinamen.
Die Testdatei muss eine geöffnete PCM-WAV mit ganzzahliger Dauer und höchstens
32 MiB sein. Der Resolver vergleicht den vollständig gelesenen AX-Zeitwert mit
der Dauer aus PCM-Frames und Abtastrate. Unterstützte Feldnamen sind Dauer,
Duration, Durée und Duración. Keine Wiedergabe. Bei fehlender AX-Antwort kann
es nötig sein, das Testfenster in den Vordergrund zu holen. Gleicher Titel und
gleiche Dauer belegen keine Identität des Dateipfads.

**Kurzbefehle** sucht im lokalen Katalog nach genau einem Eintrag namens
„QR-Code erstellen“, „Make QR Code“ oder „Create QR Code“. Ohne `--run`
bedeutet `identified` mit Exitcode 0 nur, dass der Eintrag gefunden wurde.
Die Namen belegen keine Integrität des Kurzbefehls. Nur mit einem bekannten,
vertrauenswürdigen QR-Kurzbefehl ausführen. Die UUID wird vor dem Start erneut
geprüft. Der Test erzeugt eine zufällige nicht aufgerufene .invalid-Adresse.
Der Swift-Helfer benötigt macOS 14+, eine vorhandene Swift-Toolchain sowie
bereits erteilten AX- und Bildschirmzugriff. Er wählt den Website-Zweig im
eindeutigen Dialog des Apple-Dienstes, liest Auswahl und Eingabe zurück und
erfasst ausschließlich dessen einzelnes Quick-Look-Fenster. Vision muss genau
einen QR-Code mit identischem UTF-8-Inhalt erkennen. Das Bild bleibt im Speicher.

`--allow-once` erlaubt bei passender Nachfrage die einmalige Ausgabe eines
Barcodes erst nach der Prüfung. Ohne die Option muss die Nachfrage manuell
beantwortet werden. Es gibt keine automatische Wiederholung. Bei Abbruch
kann ein Dialog offen bleiben. `verified` mit `preview_verified: true` bestätigt
die dekodierte Vorschau und einen erfolgreichen CLI-Abschluss. `png_verified`
gilt nur für eine separat dekodierte temporäre PNG-Datei. Es wird keine
dauerhafte Datei exportiert. Die Live-Belege beziehen sich auf die deutsche
Oberfläche von QuickTime 10.5 (1216.2) und Kurzbefehle 7.0 (3612.0.2.5).

## Mail und Musik ohne App-Start

```sh
PYTHONPATH=src python -m kirabridge.app_controls mail
PYTHONPATH=src python -m kirabridge.app_controls music --locale it
```

Beide Profile erzeugen ihre Dateien in einem eigenen temporären Verzeichnis
und entfernen sie anschließend. Sie akzeptieren keine Eingabepfade. Sie lesen
die installierte Info.plist und fragen mit dem vorhandenen Swift-Werkzeug
und NSWorkspace die registrierten Apps für die konkrete Testdatei ab.
`registered_handler` bestätigt Dateityp, Bundle-ID und App-Pfad. Welche App
standardmäßig öffnet, bleibt offen. Beide Befehle arbeiten ohne Verbindung
zum KiraBridge-Daemon und ohne die Apps zu starten. Sie melden `live_ui: false`.

**Mail** erzeugt eine isolierte EML mit zufälligem Betreff, reinem Text und
Adressen unter example.invalid. Der Adapter liest die MIME-Datei zweimal ein
und bildet synthetische AX-Knoten für Titel, Kopf und Nachrichtentext.
`adapter_checked` belegt den Abgleich mit den erzeugten Referenzdaten.
Fehlt der vollständige Text oder wechselt sein Element, bleibt der Betreff
separat prüfbar und `body` wird `unconfirmed`. Das belegt keine Auslesbarkeit
im echten Mail-Fenster. Es gibt keinen Postfach-, Entwurfs- oder Versandweg.

**Musik** prüft eine dreisekündige PCM-WAV mit Stille. Das Profil ermittelt
den Equalizer-Schlüssel aus den installierten MainMenu-Ressourcen für
Deutsch, Französisch, Spanisch und britisches Englisch. Mindestens zwei
Sprachen müssen verfügbar sein und alle verfügbaren Treffer müssen eindeutig
denselben Schlüssel ergeben. Die gewünschte Sprache braucht eine eigene
Ressource mit eindeutigem Titel. Standard ist `de`. Der Schlüssel wird pro
Build neu aufgelöst. `resources_checked` belegt die Ressourcen und die
Dateiunterstützung. Menübedienung, Equalizer-Zustand, Import und Wiedergabe
bleiben offen. Die Mediathek wird nicht angesprochen.

## Installierte Apple-Apps

In der Arbeitsbereichsübersicht öffnet **Apple-Apps** unterhalb der CLI-Karten
den lokalen Katalog. Die Suche berücksichtigt auch Bundle-ID, Ziel, Version,
Sprache und Grenzen. Neu laden liest ausschließlich Paketmetadaten und den
datierten Nachweisstand. Die Konsole sendet keine Bedienbefehle.

```sh
PYTHONPATH=src python -m kirabridge.app_controls catalog --installed
PYTHONPATH=src python -m kirabridge.app_controls probe com.apple.Preview
```

Der zweite Aufruf prüft nur das ausgewählte neue Profil. Er startet keine App.
Bei mehreren Installationen derselben Bundle-ID bleibt die Auswahl offen.
Der Rückgabecode ist ungleich null, wenn mindestens ein angefragtes Ziel
blockiert ist. Die Einzelbefunde bleiben getrennt. Für die bisherigen sechs
Profile gelten die oben dokumentierten Befehle. Der einfache Befehl
`catalog` zeigt weiterhin deren Aufrufziele.

### Erfassung und Beleggrenzen

Die Erfassung durchsucht die Programmordner des Systems, von /Applications,
des Benutzers und die Apple- und Entwickler-Programmordner in /Library.
Sie berücksichtigt auch CoreServices/Applications, eigenständige Apps in
CoreServices und die beiden Applications-Ordner innerhalb von Xcode.
Abgrenzung anhand von Pakettyp und com.apple.-Kennung, ohne Signaturprüfung.
Safari-Web-Apps, Simulator-Runtimes und eingebettete Hilfsprogramme gehören
nicht zum Inventar. Keine Durchsuchung beliebiger Benutzerdateien oder Volumes.

- **Live geprüft** gilt ausschließlich für die angegebene Beobachtung zur
  vermerkten Version. Bei Menüproben werden das Ziel, die angebotene AXPress-
  Aktion und der Aktivierungszustand zweimal am selben Prozess gelesen.
  Die Aktion wird nicht ausgelöst. Auch ein deaktivierter Eintrag kann so
  eindeutig beobachtet werden.
- **Adaptertest** verwendet eigene Testdaten. Die Dokumentprofile lesen
  den Inhalt zurück und prüfen zusätzlich den deklarierten Dateityp und
  die Zuordnung zum konkreten App-Pfad über NSWorkspace. Die Registrierung
  belegt weder einen Import noch die Anzeige in der App.
- **Ressourcen** ordnen lokalisierte Beschriftungen über eindeutige Schlüssel
  oder technische Dateitypen über Paketdeklarationen zu. Daraus folgt keine
  Bedienbarkeit im aktuellen Fenster.
- **Blockiert** benennt das fehlende Ergebnis. Bei einem abweichenden Build
  bleiben frühere Belege mit ihrer alten Version sichtbar.

`apple_checks.json` enthält den versionierten, lokalen Befund pro Ziel.
Die geschützte Route `GET /api/apple-apps` gibt keine Installationspfade aus.
Aktuelle Einzelprüfungen überschreiben die dokumentierten Belege nicht.
Neue Ziele werden in `apple_targets.py`, `documents.py`, `deep.py` oder
`apple_menus.py` einer Bundle-ID zugeordnet. Ein aktualisierter Nachweis
gehört nur mit überprüfter Version, Sprache und Reichweite in die Übersicht.
