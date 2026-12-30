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

## Erfahrung pro Schritt

Die [gezielte Prüfung über MCP](../tests/test_card_experience.py) verwendet einen ChatGPT-Prinzipal, einen privaten Testordner und die eingebaute lokale Auskunft `ebay.grenzen`. Sie benötigt weder eine geöffnete Seite noch eine laufende Installation. Die Folge ist `action_request` mit `browser.card` und `karten`, Auswahl der Funktion, Auskunft, Feedback, erneute Auswahl und inkrementeller Export. Bei `queued` liest der Test genau denselben Auftrag mit `task_get`. Die zweite Auswahl zeigt eine Rückgabe und die Notiz `ok`. Der Prüfgrad bleibt gleich. Der Atlas-Import erkennt die Funktion ohne einen neuen Prüfnachweis.

Bei der ersten Auswahl kam über `karten` nur die Einzelkarte ohne Funktionsbindung zurück. Die exakte Schrittsuche hatte zunächst die besten Sprachsuchtreffer gefiltert. Der neue Index ordnet den Schritt direkt allen zugehörigen Funktionen zu. [Kontrolle über alle im Katalog registrierten Webschritte](../tests/test_card_experience.py) mit demselben Bestand und exakt einem Namen pro Aufruf, jeweils mit passender Atlas-Vertragsbibliothek, ohne Ausführung der Schritte.

| Kriterium | Vorher (ee666227 mit Statusanzeige) | Mit Schrittindex |
| --- | ---: | ---: |
| Alle zugehörigen Funktionsbindungen verfügbar | 21/142 | 142/142 |
| Ausschließlich die angefragte Karte in `karten` | 122/142 | 142/142 |

**Auswahl.** `card_state` unterscheidet den Paketstand, das geprüfte Gerät und einen Webexport. `available=null` bedeutet ungeprüft. Historische Belege enthalten die geprüfte Fassung. Übernommene Belege erfordern eine Nachprüfung. Bei mehreren Webprofilen den passenden Wert aus `card_state.binding` als `function_binding` neben `card` senden. Er ordnet nur die Beobachtung zu. Fehlt eine eindeutige Bindung, bleibt der Versuch in der Historie. Die optionale lokale Datei `evolution.json` darf nur bekannte, versionsgleiche Schritte als `navigation_hints` anzeigen. Ein solcher Hinweis erteilt keine Berechtigung und löst keine Aktion aus.

**Abschluss.** Der autorisierte Task für `appcard.run` beziehungsweise `browser.card` liefert `card_feedback`. Katalogabfragen, Vorprüfungen, Dienststopp und Aufrufe außerhalb der Task-Schnittstelle erzeugen keine Versuche. `returned` beschreibt eine Antwort, `checked` die technische Ergebniskontrolle. Eine offene Freigabe bleibt `pending`. Nach einem ungewissen Klick oder einem Abbruch nach Dispatch zuerst den Zustand zurücklesen. Auch wenn `stored=false` ist, die Aktion niemals zum Nachtragen wiederholen. Bei einer Ausnahme nach Dispatch steht die Kennung in der letzten Auftragsbeobachtung. Ein harter Prozessabbruch vor dem Speichern kann keinen Abschluss garantieren.

**Ein Feedback-Aufruf.** Über `action_request` mit `operation=appcard.feedback` genügen `attempt` aus dem Abschluss und `issue`, etwa `mask_miss`, `wrong_hit`, `slow`, `partial` oder `ok`. Optional stehen in `steps` bis zu 16 eigene, verschiedene Versuche derselben Umgebung in Abschlussreihenfolge. `alternative` nennt den späteren Ausweichversuch, `completed` das Gesamtergebnis und `elapsed_ms` die berichtete Gesamtdauer. Eine identische Wiederholung ist wirkungslos. Eine widersprüchliche zweite Notiz wird abgewiesen. `mode=inspect` mit `attempt` liest den Eintrag. `mode=export` mit `after` und `limit` gibt nur eigene Änderungen zurück. Bei `more` mit `after=next` weiterlesen und den Cursor erst nach gesichertem Roboterlauf übernehmen.

Das [lokale Register](../src/kirabridge/appcards/experience_store.py) liegt getrennt von Kartenpaketen im privaten Zustandsordner. Es speichert opake Kennungen, technische Kategorien, Dauern und strukturierte Beobachtungen. Aufträge, Feldwerte, URLs, Seitentexte und Zugangsdaten gehören nicht ins Register. Die Zähler beziehen sich auf die Kartenbindung und den Aufrufer, bei Webkarten auf die gewählten Schritte. Sie dienen als Erfahrungsverlauf über Gerätefassungen hinweg. Automatische Veröffentlichung, synchronisierte Warteschlange und selbstständige Wiederholung sind nicht vorgesehen.
