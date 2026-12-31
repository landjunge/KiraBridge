# App-Karten (Import aus KiraBridge App Atlas)

```sh
kirabridge appcards import PFAD.kbcard [WEITERE.kbcard …]
kirabridge appcards list
kirabridge appcards source ORDNER   # neue Kartenfassungen automatisch übernehmen
```

Format und Vertrag (`kb-appcard/1` und `/2`) gehören dem eigenständigen Werkzeug KiraBridge App Atlas.

- Pakete werden nur im Speicher gelesen und vollständig geprüft. Unbekannte Felder, fremde
  Einträge und falsche Beleg-Prüfsummen führen zur Ablehnung.
- Ablage: `<KiraBridge-Datenordner>/appcards/<plattform>/<karte>/<version>.kbcard`. Dieselbe
  Version nimmt keinen anderen Inhalt an.
- Der Status wird bei jedem Aufruf aus Belegen und Rechnerdaten berechnet, nie aus dem Paket
  übernommen. Ein Direktimport ist nie vertrauenswürdig: höchstens `reported`.
- Belege für Apple Events gelten nur mit passendem App-Adapter; bei `/2` muss zusätzlich
  der geprüfte Atlas-Übersetzungspfad passen. Sonst `unverified`, oder ausdrücklich
  `carried` bei passendem begründetem Übertragungsnachweis.
- Der Import erteilt keine Rechte.

## GitHub-Import im laufenden Betrieb

Im selben Benutzer- und Datenprofil wie der Dienst ausführen.

```sh
kirabridge appcards github
kirabridge appcards github --commit "$ATLAS_MAIN_SHA"
```

Der zweite Aufruf ist eine Alternative für einen vorab geprüften, vollständigen Commit.
KiraBridge fragt ausschließlich `main` von [KiraBridge-App-Atlas](https://github.com/landjunge/KiraBridge-App-Atlas)
ab und lädt das Archiv per HTTPS über den festen SHA. Bei abweichendem Pin bricht der
Import ab. Die normale Suche läuft offline. Nur der ausdrückliche CLI-Aufruf greift auf
GitHub zu. Es gibt keine zusätzliche Netzfreigabe für ChatGPT.

1. Nur die Dateiinhalte unter `dist/macos` bzw. `dist/windows` werden übernommen.
   Für Linux veröffentlicht Atlas derzeit keinen solchen Katalog. Der Import übernimmt
   keine Programme, Adapter, Arbeitsentwürfe oder Roboterläufe. Das Archiv darf bis zu
   64 MiB übertragen und 256 MiB entpackt belegen. Die Paketgrenzen gelten weiterhin.
2. KiraBridge prüft Dateityp und Vollständigkeit, SHA256SUMS, Kartenstandard 2,
   native Belege jeder Aktion, Suchindex, Paketbindung und Aktionsprüfsummen.
   Fehlende Karten einer früheren GitHub-Ausgabe, Versionsrückschritte oder Konflikte
   brechen die Aktualisierung ab. Ein gleich neuer oder neuerer lokaler Eintrag hat
   Vorrang. Lokale Dateien und frühere GitHub-Ausgaben bleiben erhalten.
3. Der Import baut den Suchindex zur Prüfung auf und ersetzt erst danach den Verweis
   `appcards/.atlas/<plattform>/current` atomar. Die Ausgabe nennt Commit, geprüfte
   Pakete, lokale Vorränge und Indexgröße. Ein bereits laufender Prozess erkennt den
   Wechsel beim nächsten Zugriff. Er prüft die gespeicherte Ausgabe beim ersten Laden
   und nach Änderungen erneut. Ein alter Paketpin passt nicht zur neuen Karte.
4. Eine Prüfsumme ist keine Signatur oder Ausführungsfreigabe. Die vorhandenen Einzelrechte,
   Genehmigungen und die Prüfung auf passende lokale Adapter gelten weiter.
   Neue Adapter oder ein neues Kartenformat können weiterhin ein Softwareupdate erfordern.
5. Braucht eine Karte eine Funktion, die diese KiraBridge noch nicht hat, wird nur diese
   Karte übersprungen. `skipped` nennt Karte, Version und Grund, `kept_version` die weiter
   genutzte Version aus dem vorigen Import. Nach einem Softwareupdate ist die neue Version
   ohne erneuten Abruf nutzbar. Beschädigte oder unbelegte Karten brechen den Import weiter ab.

Für `appcard_select` etwa „Wie groß ist die Datei im Finder, dann benenne die Datei um“
oder „List all tabs in Safari, then create a new folder in Notes“. Das Feld `workflow`
liefert pro Schritt geordnete Kandidaten aus demselben RAM-Stand. Es erfolgt keine Ausführung.
Auch fortlaufend nummerierte Zeilen ab 1 und Rückbezüge wie „Dupliziere im Finder die
Datei, benenne sie dann um und zeige mir danach ihre Größe“ sind möglich. Die Suche
übernimmt dabei nur den Objekttyp (Datei oder Ordner), keinen konkreten Zielpfad.
Bei `requires_clarification` die offenen Zuordnungen klären. `inherited_app` zeigt eine
aus dem vorigen Schritt übernommene App an. Die Auswahl ersetzt weder Parameterprüfung
noch Einzelzulassung. Ein ausführbarer Sammelauftrag bleibt an eine Karte gebunden.

## Automatische Übernahme

KiraBridge liest beim Öffnen der Ansicht, bei `list` und vor jeder Ausführung die mit
`appcards source` gewählten Ordner und `<Datenordner>/appcards/incoming/`. Jede neue
`card.version` wird gespeichert, die höchste gilt. Liegt im Ordner eine `SHA256SUMS`, muss
die Datei dazu passen. Derselbe Versionsstand mit anderer Karte wird nicht übernommen und
als Hinweis angezeigt. Ergänzt ein Paket bei gleicher Karte nur Nachweise, ersetzt es das alte. Signierte Kataloge gibt es noch nicht.

## Übernommene Belege

App Atlas kann einen bestandenen Lauf mit Begründung für neueren Ausführungscode übernehmen
(`receipt.carried`). KiraBridge zeigt das als **übernommen** (`carried`): über „ohne Beleg“,
unter „belegt“, auch mit Signatur nie als frisch geprüft. Ein Lauf mit dem vorhandenen Code
geht vor. Ein erfolgreicher passender nativer Lauf mit mindestens einer Variante wird als
**einmal geprüft** (`tested_once`) angezeigt. Auch signiert erhält er keinen höheren Status.

## Kartenstandard 2 und Systemwerkzeuge

- `/2` nennt je Aktion `capability`, `effect` und gegebenenfalls `on_existing`; vollständige
  Belege verlangen fünf erfolgreiche Läufe und mindestens drei Situationen.
  Ein-Lauf-Belege bleiben gesondert sichtbar; `/1` bleibt lesbar.
- `cli`-Routen laufen nur mit dem Ausführer von App Atlas: im selben Python installiert oder
  als Ordner `appatlas` unter `<Datenordner>/appcards/atlas/`. Er enthält die Werkzeugtabelle
  und die Schalterregeln. Ein Beleg gilt nur für genau diesen Ausführungscode.
- Werkzeugkarten gehören zum macOS-Stand, nicht zu einer App.
- Pfade (auch in Textfeldern) müssen in den erlaubten Wurzeln liegen; `..` und Verknüpfungen
  werden abgewiesen. Das Werkzeug läuft, wie von App Atlas geprüft, in einem leeren Ordner.
- Apple-Belege in `/2` gelten nur beim passenden Fingerabdruck der App-Adapters-Bibliothek
  **und** des app-spezifischen Atlas-Übersetzungspfades. KiraBridge benutzt dafür Atlas
  selbst, mit typisierten Eingabewerten, statt einer separaten Übersetzung.
  Bei `/1` wird Atlas ebenfalls verwendet, wenn vorhanden; nur alte Installationen ohne
  Atlas behalten die bisherige Übersetzung.

## Ein Auftrag über ChatGPT ab RC113

1. Mit `appcard_select` gezielt nach der gewünschten Funktion suchen, etwa
   mit `{"query":"Finder Dateigröße"}`. Bei mehreren Treffern die passende
   `card_id` auswählen. Mit dieser ID lassen sich die Funktionen seitenweise
   laden. Mit zusätzlicher `action_id` die konkreten Eingaben prüfen.
2. In einem Aufruf von `appcard_batch` das Feld `order` mit `card_id`,
   `package_sha256` aus der Auswahl und `steps` für alle Schritte senden.
   Alle Schritte gehören zur selben Kartenversion. Die Prüfsumme erteilt keine
   Rechte. Ein Wechsel des Pakets stoppt die Ausführung.
3. Pro Schritt eine neue `task_id`, einen eigenen `idempotency_key`,
   die `action_id` und die konkreten `params` angeben. Für Finder-Ziele
   absolute Pfade innerhalb der freigegebenen Ordner verwenden.
4. Der Standard ist die angegebene Reihenfolge. `after` darf nur frühere IDs
   enthalten. Mit `"bind":{"object":{"task_id":"lesen1","field":"value","path":["id"]}}`
   erhält `object` den skalaren Wert von `results.lesen1.result.value.id`,
   wenn der erste Schritt diese Struktur erfolgreich zurückgegeben hat.
   Für direkte Werte den Pfad weglassen. Alternativ ist `field:"ref"` möglich.
   Gebundene Werte nicht zusätzlich unter `params` setzen.
5. Nur unabhängige Leseaktionen mit explizitem Ziel und Apple-Event-Routen
   `get` oder `exists` mit `independent:true` markieren. Bis zu drei solcher
   direkt aufeinanderfolgenden Schritte können parallel laufen. Die Zahl der
   verfügbaren Worker kann die Parallelität begrenzen.

Eine Folge aus 37 oder 1.000 Schritten braucht nur einen Aufruf. Es gibt
weder eine feste Schrittzahl noch eine gemeinsame Zeit- oder Antwortquote.
Die gleiche Regel gilt ab RC113 für `action_request` mit `finder_reads`.
Die Parallelität entscheidet nur darüber, wie viele Lesezugriffe gleichzeitig
laufen. Jede Aktion erhält eine eigene Rechteprüfung und Quittung.

Der lokale HTTP-Dienst akzeptiert pro JSON-RPC-Nachricht höchstens
`max_task_bytes + 65536` Bytes. Mit der Standardkonfiguration ergaben
2.162.688 Bytes HTTP 200 und 2.162.689 Bytes HTTP 413. Das gilt inklusive
Umschlag. Der [Tunnel](https://github.com/openai/tunnel-client/blob/v0.0.23/docs/protocol.md)
kann für einen einzelnen Befehl eine eigene `response_timeout` vorgeben.
Sie umfasst ab Poll-Empfang auch die Rücklieferung. Eine feste ChatGPT-Grenze
lässt sich daraus nicht ableiten.

Bei ausstehender Freigabe, unbestätigter Änderung, erkanntem Verbindungsabbruch
oder Fehler startet keine weitere Gruppe. Bereits angenommene Aufträge können
noch fertig werden. Bei `appcard_batch` enthält `results` die Belege je ID,
`uncertain` nennt ungeklärte Ergebnisse und `unsubmitted` die sicher noch
nicht eingereichten Schritte. Fehlt die Antwort, zuerst über `task_get` den
Stand der ursprünglichen IDs klären. Den Auftrag niemals automatisch erneut senden.

## Finden, ansehen, prüfen

Vor dem Ausführen lesen drei Operationen den Katalog. Sie starten, fragen und ändern keine
App und laufen über `read_query` (gleiche Berechtigung wie `appcard.run`, bei Stufe „Mittel“
ohne Einzelfreigabe). Die Konsole nutzt dieselben Antworten.

```json
{"operation": "appcard.find", "arguments": {"query": "notiz text lesen", "limit": 5}}
{"operation": "appcard.describe", "arguments": {"card_id": "macos.com.apple.notes", "action_id": "get.note.plaintext"}}
{"operation": "appcard.preflight", "arguments": {"card_id": "…", "action_id": "…", "params": {}}}
```

- **find** sucht deutsch und englisch in Titel, Objektart, Fähigkeit, App, Kennung und den
  Suchbegriffen der Karten, mit einer kleinen Liste gleichbedeutender Wörter. Es ist eine
  Wortsuche, keine Bedeutungssuche. Treffer mit allen Wörtern stehen allein; sonst werden
  Teiltreffer als solche gemeldet. Filter: `app`, `effect`; Seiten über `offset`.
- Füllwörter wie „im“ oder „der“ zählen nicht; Zusammensetzungen aus Objekt und Eigenschaft werden
  getrennt („Dateigröße“ sucht „Datei“ und „Größe“). Bei gleich guten Treffern steht Lesen vor Ändern.
- Der Finder kennt zwei Größen: **Größe** (`get.file.size`) ist die Dateilänge in Bytes,
  **belegte Größe** (`get.file.physical-size`) der auf dem Datenträger belegte Platz. Beide können
  sich unterscheiden, etwa durch Blockgrößen, Komprimierung oder Sparse-Dateien.
- **describe** nennt Parameter mit Bezeichnung, Typ, Einheit, Grenzen und Art der Angabe
  (Pfad, Name, Kennung). Die Art wird aus Atlas' Übersetzer abgelesen.
- **preflight** prüft wie `run` Parameter, Grenzen, Ordnergrenzen und vorhandene Ausführer und
  meldet bei Dateizielen Vorhandensein und Größe. Ob ein App-Objekt existiert oder ein Name
  mehrdeutig ist, weiß nur die App; dafür gibt es die lesenden Aktionen der Karte.
- **Suchindex:** im Speicher des Dienstes; eine Karte wird nur neu gelesen, wenn sich ihr
  Paket oder ihre Begleitdatei geändert hat. Kein eigener Bestand, keine zweite Registry.
- **Begleittexte:** `search/*.json` (`kb-cardsearch/1`, App Atlas) in einem gewählten
  Kartenordner ergänzen Titel, Beschreibung, Suchbegriffe und Beispiele. Sie gelten nur bei
  passendem Paket- und Aktions-Digest; Parameter, Wirkung, Route und Status kommen immer
  aus der Karte.

`appcard.run` meldet zusätzlich Aktion, ausgeführte Route, deren Status, Ziele, Dauer und
`verification`. `route_proven: false` heißt: Für diese Route passt hier kein Beleg. Geprüfte
Routen haben Vorrang; gibt es keine ausführbare geprüfte, läuft die Aktion trotzdem.

### Persönliche Karten

`appcard.personal` (über `action_request`, gleiche Berechtigung wie `appcard.run`) hält eigene
Kartenentwürfe und Notizen eines Agenten im Speicher des Dienstes. Jede Kennung sieht nur ihre
eigenen. Die Regeln für Bearbeiten, Zusammenführen und Sichern kommen aus App Atlas (`personal`).

```json
{"mode": "copy", "card_id": "macos.com.apple.logic10.keys"}
{"mode": "note", "card_id": "…", "action_id": "run_command", "note": "…", "digest": "…", "revision": 1}
{"mode": "find", "query": "…"}
{"mode": "save", "card_id": "…"}
```

- **Modi:** `list`, `copy`, `create`, `get`, `find`, `describe`, `edit`, `note`, `merge`, `save`,
  `load`, `workflow`. `edit`, `note` und `merge` brauchen `digest` und `revision` aus der letzten
  Antwort; ist die Karte inzwischen anders, kommt `card_changed`.
- **Sichern:** Ohne `save` ist ein Entwurf nach einem Neustart weg; `saved` zeigt den Stand. Jede
  Sicherung bekommt eine neue Nummer unter `appcard-personal` im Datenordner, ältere bleiben. Nach
  einem Neustart lädt der Dienst beim ersten Zugriff die jeweils neueste. Beschädigte stehen unter
  `problems`.
- **Grenzen:** Persönliche Karten werden nicht ausgeführt, installiert oder veröffentlicht.
  `appcard.run` nutzt weiter die installierte Karte. `workflow` prüft einen Ablauf, startet ihn aber
  nicht. Notizen sind Hinweise, keine Anweisungen. Nur Karten im Format `kb-appcard/2`.

### Optimalweg (mit App Atlas `pathway`)

1. Statt `card_id` und `action_id` genügen `app` (Name oder Bundle-ID) und `intent`
   (Aktions-ID oder Wörter). Passen mehrere Funktionen gleich gut, kommt `ambiguous_action`
   mit der Auswahl.
2. App-Objekte dürfen als Name statt Kennung angegeben werden. Beim Anlegen (Zielbehälter) und
   beim Lesen dürfen sie fehlen: dann gilt der Standard der App, sonst das einzige Objekt.
   Ändern und Löschen verlangen immer ein genanntes Ziel. Sonst `ambiguous_target` oder
   `target_required`, und nichts wird ausgeführt.
3. Nach einer Änderung folgt ein getrennter Lesezugriff auf demselben Weg wie die Änderung:
   `readback`, `exists`, `absent` oder `output_file`. `exists` braucht eine tatsächliche Antwort
   der App, `output_file` eine nicht leere Datei, die vorher fehlte oder anders war.
   `not_confirmed` heißt: nachsehen, nicht wiederholen.
4. `reply_only`: Lesen, oder die Karte bietet keinen Rückleseweg.

**Finder:** Beim Lesen genügt der Dateiname ohne Pfad; gesucht wird per Spotlight in den
freigegebenen Ordnern. Mehrere Treffer kommen als `ambiguous_target` mit Pfaden zurück, keiner
als `target_missing`. Ändern und Löschen verlangen den absoluten Pfad, weil Spotlight nicht
alles erfasst.

Ohne installiertes `appatlas.pathway` gelten nur `card_id`/`action_id` mit allen Parametern, und
das Ergebnis bleibt `reply_only` (Ausnahme `output_file`).

### Bekannte Lücken (Stand RC95-Entwurf)

- **Objektauflösung:** Es gibt keine Liste der vorhandenen Objekte. Beispiel Kalender:
  `get.calendar.name`, `script.exists.calendar` und `script.make.event` verlangen den genauen
  Kalendernamen; keine Aktion zählt die Kalender auf. Bei Objekten mit Kennung (Termin) muss
  die Kennung bekannt sein. Mehrdeutige Namen werden nicht zur Auswahl angeboten.
- **Image Events `script.exists.image`:** Fehlt die Datei, kommt statt `false` ein
  Fehlschlag `target_missing`. „Nicht ausgeführt“ heißt hier also meist „nicht vorhanden“,
  ist aber nicht als solches belegt. preflight meldet bei Pfaden das Vorhandensein selbst.
- Keine Bedeutungssuche.

## Ausführen

In der Mac-App unter **Werkzeuge → App-Karten**, in der Konsole unter **App-Karten**, oder als Auftrag (auch für Kira über `action_request`):

```json
{"operation": "appcard.run", "arguments": {"card_id": "macos.com.apple.finder",
 "action_id": "get.file.name", "params": {"object": "/Users/ich/Ordner/datei.txt"}}}
```

- Recht: `accessibility.action`, Freigaben wie bei jedem Auftrag.
- Finder-Objekte und Dateipfade müssen absolute Pfade in den erlaubten Wurzeln sein.
  Versteckte Systempfade wie `/private/tmp` findet der Finder nicht.
- Andere App-Objekte verwenden den in der Karte und ihrem app-spezifischen
  Übersetzungsweg vorgesehenen Bezug, häufig eine **Objekt-ID**, manchmal einen Namen. `script.make.note` liefert die ID der neuen Notiz. Eine gelöschte Notiz liegt in
  „Zuletzt gelöscht“; ihre ID existiert dort weiter.
- Der Kartenstatus steht im Ergebnis (`card_status`). Er sperrt nichts: Auch eine Karte
  ohne passenden Beleg läuft, wenn das Recht dafür da ist.
- Unklarer Ausgang bleibt `unknown` und wird nicht wiederholt.
- Ausgeführt werden `apple_event`-, `cli`- und `adapter`-Routen (PhotoKit, siehe unten). Apple-Ereignisse brauchen KiraBridge App Adapters: im selben
  Python installiert oder als Ordner `kirabridge_app_adapters` unter
  `<KiraBridge-Datenordner>/appcards/adapters/`. KiraBridge liefert die Bibliothek nicht mit.
- macOS fragt je App nach der Freigabe „Automation“.
- Die Bibliotheksfassung muss zu den Belegen passen: Die Karten unten gelten nur mit
  **v0.1.0** (`712f44c`). Eine andere Fassung setzt alle Aktionen auf `unverified`.

Noch nicht vorhanden: signierte Kataloge (Community, Sperrliste, Rücknahme), andere
Routenarten und Belege `mode: "kirabridge"`.

## Fotos über PhotoKit (`adapter`-Routen, RC95)

Die Karte `macos.com.apple.photos.photokit` hat 12 Aktionen. Eine Route nennt nur den Adapter
`macos.photos`, eine freigegebene Operation und Platzhalter für Parameter. Unbekannte
Operationen und Felder, feste Werte und eine abweichende Wirkung werden beim Import abgewiesen;
`request_access` kann keine Karte nennen.

Voraussetzungen auf dem Mac, alle nur lesend geprüft:

- macOS 13 oder neuer und App Atlas mit `appatlas/photokit.py`,
- App Adapters 0.5.0 **mit** `photos_install` (Installer-Vertrag aus App Adapters PR #9),
- die dort gebaute, gültig signierte und aktuelle Hilfs-App unter
  `~/Library/Application Support/KiraBridge App Adapters/KBAAPhotos.app`.

Fehlt etwas, nennt die Aktion den Grund. KiraBridge baut die Hilfs-App nicht, startet sie zur
Prüfung nicht und fragt die Fotos-Freigabe weder an noch ab; ob sie besteht, zeigt erst
`status`. Dateiziele müssen in den erlaubten Wurzeln liegen. Löschen zeigt immer einen
Systemdialog, den nur ein Mensch bestätigt. Ein abgelehnter oder unbeantworteter Dialog ist
`unknown` und wird nicht wiederholt.

### Fester Kartenstand für RC95

App Atlas `d998a17` (Merge PR #7) und App Adapters `2a434b6` (Quellcode gleich `7fd4b36`),
nichts gemischt. Gemessen am 24.12.2026 nur durch Import und Statusberechnung: 54 Pakete,
889 Aktionen ohne Kartenprobleme, auch als Upgrade über den RC94-Bestand. Die Prüfsummen der
54 Pakete stehen in [appcards-rc95.sha256](appcards-rc95.sha256).

| Herkunft | Aktionen | Status |
|---|---|---|
| Werkzeugkarten wie RC94 | 269 | `reported` |
| übernommene Belege wie RC94 | 303 | `carried` |
| wie RC94 einmal getestet | 228 | `tested_once` |
| neu: Mail 12, Safari 7, Xcode 5, Fotos 12, 14 Prüfwerkzeuge 53 | 89 | `tested_once` |

Atlas bindet Werkzeugbelege je Werkzeug; KiraBridge vergleicht sie ab RC95 ebenso. Ältere
Atlas-Stände verhalten sich unverändert. RC94 kann die `adapter`-Route nicht lesen.

## Importierter Stand 24.12.2026

Aus App Atlas `6c0ef66`, geprüft mit App Adapters v0.1.0 (`712f44c`), macOS x86_64, Deutsch.

| Karte | App-Stand | Aktionen | SHA-256 |
|---|---|---|---|
| `macos.com.apple.finder` 1 | Finder 15.5 (1732.6.4.1) | 33 | `8958c6575ebe048a5548d997bf26bf5641c0c45d0a632df4f79f5cbf93f47baa` |
| `macos.com.apple.notes` 1 | Notizen 4.12.7 (2998.63.0.1) | 20 | `fa94890b73489f3bab8433049b956918ea30bb0e6f82882b2e8769341dfd41a8` |

Mit diesem Adapterstand im Python-Pfad stehen alle 53 Aktionen auf `reported` (unsigniert).
Die Schreibaktionen für Notizen sind nur durch erneutes Lesen in Notizen geprüft.

## Werkzeugkarten, Stand 24.12.2026

Aus App Atlas `a5a3deb` (Zweig `feat/card-standard-2`): 22 Pakete `/2` mit 269 Aktionen,
macOS 15.7.4 (24G517) x86_64, Deutsch. Alle 269 liefen am 24.12.2026 einmal über den
Ausführungsweg von KiraBridge und wurden von den Prüfern aus App Atlas bestätigt.

## Installierter Stand RC94, 24.12.2026

KiraBridge 0.8.0rc94 (`cb1f9c532c08`), privat auf einem Intel-Mac installiert, mit Atlas
`409c70f` (Ausführer und Karten) und App Adapters v0.4.0: 36 Pakete, 800 Aktionen ohne
Kartenprobleme, davon 269 `reported`, 303 `carried` und 228 `tested_once`.
Vor der Installation stimmten alle 531 Apple-Ausführungspläne für typisierte Beispielwerte
mit Atlas überein (Offline-Vertragsprüfung). Nach der Installation wurde nicht jede Aktion
erneut ausgeführt.

## RC95, noch nicht gebaut oder installiert

Finden, Ansehen, Prüfen, die eigene Kartenansicht und die ergänzten Ergebnisangaben stehen
nur im Quelltext. Sie sind mit gezielten Tests und in einer Testkonsole geprüft; eine Abnahme
in der Mac-App und echte Kartenausführungen über die neue Ansicht stehen aus. Auch die
PhotoKit-Route ist über KiraBridge noch nicht mit echten Fotos gelaufen.

Fragt Claude Code in seinem Terminal nach Zugriff auf eine App, lässt sich dieser Dialog
nach [CLAUDE-APP-DIALOG.md](CLAUDE-APP-DIALOG.md) gebunden bedienen. Das gehört nicht zum
Kartenlauf, erteilt keine Rechte und ist live noch nicht abgenommen.


## RC96, noch nicht installiert

Festgelegter Kartenstand für den nächsten Build: App Atlas `01c8d0f` (main, PR10), 56 Pakete
mit 901 Aktionen, Prüfsummen in [appcards-rc96.sha256](appcards-rc96.sha256). Das sind die 54
Pakete von RC95, unverändert, und neu:

- `macos.com.apple.terminal-1` mit fünf lesenden Aktionen (Fenstername, Tab: tty, Titel,
  Prozesse, beschäftigt).
- `macos.com.apple.logic10.project-2` mit sieben lesenden Aktionen für Logic-Projektdateien.

In einem Wegwerf-Speicher werden alle 56 ohne Meldung übernommen. Die Terminal-Karte ist mit
den App Adapters des RC95-Stands verfügbar und als `carried` geführt; über KiraBridge
ausgeführt wurde sie noch nicht. Die Logic-Karte braucht zusätzlich ein installiertes App
Atlas dieses Stands, weil ihr Leser `logic.py` dort liegt.

## Logic-Projektdateien (`macos.logic`)

Die Karte `macos.com.apple.logic10.project` liest die Dateien eines `.logicx`-Ordners über den
Leser aus App Atlas: Tempo, Tonart, Taktart, Spurzahl, Abtastrate, fehlende Dateien und ab
Fassung 2 die Spurliste mit Nummer und Name. Logic Pro wird dafür weder gestartet noch
bedient; gelesen wird der zuletzt gespeicherte Stand. KiraBridge nimmt nur diese lesenden
Operationen mit genau dem Parameter `project` an. Der Projektordner und die darin gelesenen
Dateien müssen innerhalb der Ordnergrenzen liegen, Symlinks werden nicht verfolgt. Die Karte
braucht ein App Atlas, das `logic.py` enthält; sonst nennt sie das als fehlend. Spurnamen sind
Nutzerinhalte und stehen nur im Ergebnis des Aufrufs.

`missing_files` prüft aufgeführte Dateien nur innerhalb der Ordnergrenzen, auch auf
freigegebenen externen Laufwerken. Verweise außerhalb der Grenzen, hinter einem Symlink, auf
einem nicht angeschlossenen Laufwerk oder unter einem nicht lesbaren Ordner stehen unter
`unresolved` und zählen weder als fehlend noch in `checked`. So verrät eine präparierte
Projektdatei nicht, ob beliebige Dateien existieren.

Geprüft mit synthetischen Projekten und dem Leser aus App Atlas `01c8d0f`; an einem echten
Projekt ist die Karte über KiraBridge noch nicht abgenommen.

## Natürliche Anfragen in ChatGPT und Kira (Entwicklungsstand nach RC101)

Die Suche zeigt erlaubte Funktionen und ihre Eingaben. Sie öffnet keine App und führt keine Aktion aus.

| Anfrage | Passende Funktion |
| --- | --- |
| Welche Agenten arbeiten gerade? | `agent_status` für Aufträge und Terminals. Bei fehlendem Terminalzugriff bleibt die Aktivität unbekannt. |
| Öffne die 4AllPass App-Karte | Im Katalog gezielt nach 4AllPass suchen. Fehlt die Karte, meldet die Suche das ausdrücklich. |
| Was steht in ThreadDesk an? | `list_threads` für die Übersicht |
| ThreadDesk Thread lesen | `get_thread` mit der Thread-ID in `id` |
| ThreadDesk Arbeitsauftrag finden | `search_all` mit dem Suchwort in `query` |
| Welche Modelle und Preise gibt es in TollGate? | `agent_inventory` mit `catalog_provider` je Anbieter. Bei leeren Modelllisten bleiben Preise unbekannt. |
| Wie hoch ist das Budget in TollGate? | `tollgate.budget.status` |
| Wie groß ist die Datei im Finder? | `get.file.size` mit dem Dateiobjekt in `object` |
| Suche bei eBay, Quoka, Reverb, AliExpress und Alibaba | Je vorhandener Website eine Suchfunktion. Fehlende Karten stehen unter `nicht_verfuegbar`. Ohne Suchabsicht stehen die Funktionen je Website zur Wahl. |

Bei automatischer Lesefreigabe enthält ein App-Treffer die fertige Route für die Beschreibung.
Beispiel für die Eingabe von `read_query` im Finder, ohne Zugriff auf eine Datei.

```json
{"query":{"operation":"appcard.describe","arguments":{"card_id":"macos.com.apple.finder","action_id":"get.file.size","language":"de"}}}
```

Der Katalogeintrag allein belegt weder die Installation einer App noch eine erfolgreiche Ausführung.
## Safari tabs

The card `macos.com.apple.safari.tabs` (App Atlas adapter `macos.safari`) lists, finds, opens,
points, reads, selects and closes tabs. `tab` is `front`, a reference from an earlier reply,
a URL, a title or a part of either; several matches change nothing and are returned as
`choices`. Only `http` and `https` addresses are opened. macOS asks once to allow KiraBridge
to automate Safari. Replies contain titles, addresses and page text of the user's tabs; this
may include private windows.

## Notes

The card `macos.com.apple.notes.text` (App Atlas adapter `macos.notes`) lists folders and
lists the newest notes and finds, reads, creates, appends to, edits (one passage), replaces, renames, moves and deletes
notes. `note` is the
title or the id; reading also takes a part of the title. A change needs the whole title or the
id, otherwise it returns `title_not_exact` with `choices`; several matches change nothing and
come back as `choices` too. A folder is named by name, `account/name` or id. A new note goes to
the default folder unless one is named. Appending, replacing and renaming rewrite the note and
therefore need the right for destructive actions: Notes hands out a note's body
without link addresses, numbering and checklist ticks, so appending, editing and renaming refuse a
note with a list, link or underlining (`formatting_at_risk`) unless `formatting` is `may_change`.
Locked notes are refused, and so are notes with attachments. Search returns every note that
holds the words in its title or text, titles first, each with `where` and the `passage`; past 25 the
rest follows in `more` (100). Typos and other word forms are listed under `similar`, or are the hits
when nothing holds the words as written. A change still needs the
whole title or the id. Deleted notes stay in
"Recently Deleted" of Notes.

A rejected `appcard.run` that the caller can fix (wrong parameters, unknown action, unknown
target) returns `error`, `message` and, by app and intent, `offered`: the actions that take names
with their parameters. Titles are compared without regard to case, outer spaces or typographic
quotes and dashes. `content` and `body` are read as `text`, `search` as `query`, `title` or `name`
as `note` where the action has no title of its own; a title beside a new note's text becomes its
first line. Over MCP, `appcard.run` waits up to 15 s for its result.

## RC109 – macOS catalog source pins

Use App Atlas commit `78d75a3074e36151fff37618ba6ed3e3bd5913e8` (appatlas and
dist/macos including SHA256SUMS and search), and App Adapters commit
`e69efb13cb2d3a7f10fa4c05c0303e561fc8a751` (src/kirabridge_app_adapters).
Keep the executable bits on the native helpers. The catalog is separate from the
application installer. Import through the configured source folder and compare
every installed package with SHA256SUMS. Check the loaded runner paths and
receipt status before testing each action through MCP.

The 74 macOS archives contain 1009 actions. Finder, Notes (legacy Apple events),
Reminders and System Events still use kb-appcard/1. The other 70 use kb-appcard/2,
including macos.com.apple.notes.text version 1. Its twelve operations complement
the original twenty. The archive version is independent of the schema.
The four Windows packages belong to their own catalog. Native evidence and MCP
acceptance are separate.
