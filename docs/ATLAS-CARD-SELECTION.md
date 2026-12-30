# Atlas-Karten aus Sicht des ChatGPT-Aufrufers

Stand der Quellprüfung vom 30. Dezember 2026. Getestet mit [App Atlas c00f767a](https://github.com/landjunge/KiraBridge-App-Atlas/commit/c00f767aa6084636ab887225c099061c6b8200e9). Die [Bestandsprüfung](https://github.com/landjunge/KiraBridge-App-Atlas/blob/c00f767aa6084636ab887225c099061c6b8200e9/docs/CONTRACT-COVERAGE.md) benennt alle offenen Belege. Hier geht es um die tatsächlich zurückgelieferten Antworten. Die installierte Fassung und der Kandidat wurden getrennt betrachtet.

## Kleinanzeigen

**Beobachtung auf der echten Startseite vor der Änderung.** In der Kategorienleiste erschienen fünf Rahmen ohne bedienbaren Knopf. Der erste Bericht nennt für die fünf Kennungen jeweils `im_bild=true` ohne Warnung. Eine spätere eigene Abfrage über die installierte KiraBridge fand über `browser.sehen` alle fünf Beschriftungen wieder. Diesmal war `im_bild=false` für alle fünf, auch für die Kategorienauswahl und den Knopf zum Weiterscrollen. Der Kartenabgleich meldete eine passende Karte und ein Hintergrundfenster. Es gab keinen Klick und keinen Fokuswechsel. Das frühere Layout ließ sich damit weder bestätigen noch widerlegen.

**Kontrollierter Vergleich in Chromium.** [Das Testdokument](../tests/test_overlay_visibility.py) hat 1200 × 700 CSS-Pixel und eine horizontal abgeschnittene Leiste mit 140 Pixeln Innenbreite. Ein Eintrag passt hinein. Die folgenden fünf liegen rechnerisch innerhalb des Fensters. An ihren Mittelpunkten liefert der Browser jeweils das übergeordnete `SECTION`. Die Nummern sind im Test reproduzierbar vergeben. Im Betrieb gelten jeweils nur die frisch ermittelten Kennungen.

| Element im Testdokument | [Vorher](https://github.com/landjunge/KiraBridge/blob/3afefe57c99342bea9cd0f5058219f2e8d705889/src/kirabridge/browser/overlay.js) | Mit dem Kandidaten |
| --- | --- | --- |
| K44091 · Kategorie auswählen | Echter Treffer, Rahmen, frei | Echter Treffer, Rahmen, bedienbar |
| K44106–K44110 · Musik, Tickets, Dienstleistungen, Verschenken, Unterricht | 5/5 im Bild, 5 Rahmen, 5 freie Ziele trotz Treffer auf dem Abschnitt | 0/5 im Bild, 0 Rahmen, 0 freie Ziele. Fünfmal `grund=abgeschnitten` |
| Nach Scrollen um einen Eintrag | Kein eigener Vorherwert | K44106 erhält einen Rahmen und einen freien Treffer. Der vorige Eintrag verliert seinen Rahmen. |
| Teilweise sichtbar, Faktor 1,5 | Kein eigener Vorherwert | Treffer innerhalb der Schnittfläche. Kein Bildschirmziel für den alten Mittelpunkt. |

Die Ursache im Test war eine Kombination aus fehlender Begrenzung auf den sichtbaren Bereich der Vorfahren und einem akzeptierten Treffer auf den Vorfahren selbst. Die konkrete Ursache auf der echten Seite bleibt offen. Dort fehlt die Prüfung der installierten Änderung im selben sichtbaren Layout einschließlich Scrollwechsel und unabhängig bestätigter Wirkung.

**Bedienung.** Bei der Frage „Kleinanzeigen Schablone sichtbare Schaltflächen browser sehen“ bot die installierte Kartensuche `schablone.stand` an. [Der isolierte MCP-Test](../tests/test_browser_cards.py) durchläuft `tool_search`, `browser.card` mit `karten` und dann die vorgeschlagene Karte `browser.sehen`. Die Voreinstellung zeigt den Kategorienknopf. Die gezielte Namenssuche zeigt auch den abgeschnittenen Eintrag mit dem Grund. Diese Prüfung verwendet einen eigenen Browserdienst und eine lokale Übungsseite. Der Test des Erweiterungsskripts verwendet eine lokale Nachrichtenschnittstelle ohne installierte Chrome-Erweiterung.

* `im_bild` bezieht sich auf den Seitenbereich. `bedienbar` verlangt zusätzlich ein freies Zeigerziel. Beide Angaben allein können weder den Betriebssystemfokus noch die spätere Wirkung bestätigen.
* Bei `abgeschnitten` zuerst die betreffende Liste prüfen. Bei `verdeckt`, `deaktiviert`, `geschuetzt`, `ausgeblendet`, `transparent` oder `kein_zeiger` keinen Klick auf den alten Punkt ableiten. Die Dateiauswahl bleibt ein getrennter Weg. Beim Scrollen, Ändern der Größe und nach dem Laden erneut abfragen.
* Die [Fensterbindung](ATLAS-SEARCH-WINDOWS.md) verlangt zusätzlich eine eindeutige Zuordnung. Ohne frische Trefferangabe einer älteren Schablone entfällt die Bildschirmposition. Die gespeicherten relativen Rechtecke bleiben erhalten.
* Ein Zielwechsel während der Ereignisfolge führt in der Erweiterung zu `unbestaetigt`. Den Zustand prüfen. Die Eingabe wird nicht automatisch wiederholt. Bei abgebrochenen Klicks verfällt die zugehörige Dialogfreigabe. Login- und Zahlungseingaben in offenen Shadow Roots pausieren die Chrome-Schablone.

## Auswahlsicherheit und Suche

Der gepaarte Bericht prüft 1.314 Projektionen. Die Vertragsbindungen stimmen für den gesamten Bestand überein. 1.228 Verträge haben keine erfasste fachliche Lücke. Die beiden gemischten Leseabläufe bleiben auf Profilebene offen. Die Auswahl trennt jetzt das Öffnen einer Unterhaltung und das Erfassen einer Karte vom Lesen der Liste oder einer vorhandenen Karte. Bei Entwürfen beschränkt sie auch die Parameter und möglichen Ergebnisse auf die ausgewählten Schritte.

| KiraBridge-Suche | Alte Begleitdateien | Begleitdateien aus Atlas #155 | Korrekte Enthaltungen auf beiden Seiten |
| --- | ---: | ---: | ---: |
| 3afefe57 | 65/74 | 70/74 | 25/25 |
| Kandidat | 69/74 | 74/74 | 25/25 |

Die Zeilen verwenden dieselben vorhandenen Regressionsfälle. Windows Explorer, Rechner und Paint erkennen die vier früheren Ausfälle. Ein zwischenzeitlich verlorener englischer Explorer-Fall ist ebenfalls abgedeckt. Dies sind bekannte Beispiele. Eine allgemeine Trefferquote oder eine Geschwindigkeitsaussage lässt sich daraus nicht ableiten.

Bei Image Events ergab die installierte Suche nach „Pixeldichte in ppi“ innerhalb der App null Treffer. Die Beschreibung von `get.image.resolution` hatte keinen Werttyp. [Der MCP-Test mit dem Kandidaten](../tests/test_atlas_advice.py) liefert die Aktion zuerst, mit `number_pair` und der Einheit `ppi`. Das Testgerät hat dabei absichtlich keine verfügbare App. Ein Treffer weist keine Ausführbarkeit nach.

## Vorprüfung und Rückmeldung

* Die Suche und die Beschreibung nennen den ausgewählten Weg. `available` beschreibt die technische Voraussetzung. `status` benennt den Beleggrad. `route_proven` umfasst auch einzelne bestandene Läufe und gemeldete Belege. Übernommene Belege zählen dabei nicht. `permission_status=not_checked` lässt die tatsächliche Betriebssystemberechtigung offen. Im reinen Katalogmodus bleiben Verfügbarkeit und Nachweis unbekannt.
* [Die Sammelprüfung](../tests/test_appcard_preflight_steps.py) erweitert `appcard.preflight` um bis zu sieben weitere unabhängige Schritte in `additional_steps`. Jeder Schritt nennt `card_id`, `action_id` und explizite Ziele in `params`. Die Antwort nennt Hindernisse je Schrittnummer. Sie importiert keine Karten und führt keine Aktion aus. Eine Ausführung muss Objekt, Rechte und Ziel erneut prüfen. Abhängigkeiten zwischen Schritten werden nicht aufgelöst.
* Für zugelassene Dateipfade liefert eine Beobachtung über das Dateisystem Name, Art, Existenz, Änderungszeit, bei Dateien logische und soweit verfügbar belegte Bytes. Erstellungszeit und das Benutzer-Sperrbit werden nur auf unterstützten Systemen ausgewiesen. Finder-Kommentar, Etikett und ein tatsächliches App-Objekt brauchen weiterhin eigene Karten. Ein bereits vorhandenes Ziel bei `on_existing=fail` und eine fehlende Eingabedatei erscheinen als Hindernis.
* `appcard.run` ergänzt die originale Antwort um `result_state`. `checked` verweist auf die genannte Nachprüfung, `returned` auf eine Leseantwort, `partial` auf einen Teilbeleg wie die bloße Existenz einer Ausgabe, `blocked` auf eine Ablehnung und `unclear` auf einen unklaren Ausgang. Vor erneutem Schreiben das jeweilige Objekt zurücklesen. Eine Quittung ersetzt keine Inhaltsprüfung.

Für eine automatische Verkettung über Apps fehlen durchgehend nachgewiesene Objektidentitäten mit Konto, Revision und Gültigkeit. Ein allgemeines Wiederaufnehmen, Wechseln des Schreibwegs oder Rückgängigmachen wäre ohne diese Belege unsicher. Die Karten behalten ihre bestehenden Freigaben. Die Katalogprüfung liefert keine neuen nativen Nachweise für Windows oder Linux. Eine neue Dezimalübergabe würde abgestimmte Änderungen an beiden Schemas und den jeweiligen Adaptern erfordern. Bestehende Einheiten bleiben an die geprüfte Eingabeform gebunden. Die Rangfolge kann vorhandene p95-, CPU- und Speicherdaten nutzen. Neue Laufzeitwerte, Ersatzwerte für fehlende Kaltstarts und pauschale Änderungen der Prioritäten gibt es hier nicht.

## Reproduktion ohne Produktivprofil

Ein leeres Testprofil, die Python-Testabhängigkeiten beider Projekte, eine lokale Playwright-Chromium-Installation und die passende Apple-Adapterbibliothek verwenden. Für den gepaarten Abgleich aus dem Atlas-Verzeichnis die [dokumentierte Bestandsprüfung](https://github.com/landjunge/KiraBridge-App-Atlas/blob/c00f767aa6084636ab887225c099061c6b8200e9/docs/CONTRACT-COVERAGE.md) mit diesem KiraBridge-Quellverzeichnis zuerst im Python-Suchpfad ausführen. Die SHA-256 des Ergebnisberichts war `53a4c1fec94cfacf8bf7b862a1e7fbc1f160aa2c531bc12cac28cb474df50a16`. Die zugehörigen Prüfungen lassen sich im KiraBridge-Verzeichnis gezielt starten.

```sh
export ATLAS=/path/to/KiraBridge-App-Atlas
export PYTHONPATH="$PWD/src:$ATLAS:$PYTHONPATH"
export KIRABRIDGE_ATLAS_DIST="$ATLAS/dist/macos"
python -m pytest -q tests/test_overlay_visibility.py tests/test_browser_window_binding.py \
  tests/test_browser_cards.py::test_chatgpt_uses_the_cards_through_mcp \
  tests/test_website_bindings.py tests/test_retrieval_windows_language.py \
  tests/test_appcard_preflight_steps.py tests/test_atlas_advice.py
```
