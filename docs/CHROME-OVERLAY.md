# Atlas-Schablone für Chrome

Eine Chrome-Erweiterung legt die Bedien-Schablone über Kleinanzeigen im **normalen Chrome** mit der
bestehenden Anmeldung. Der [eigene KiraBridge-Browser](BROWSER.md) bleibt daneben erhalten; beide
nutzen dieselben Karten und Entwürfe.

Stand: Quellcode, geprüft mit echtem Chromium an einer erfundenen Übungsseite. Im normalen Chrome
auf der echten Seite sind Verbindung, Schalter und das Aufnehmen der Bedienkarten von sechs Seiten
geprüft, ebenso das Ausfüllen mit zwei Testanzeigen (26.12.2026). Veröffentlichen, Verwalten und
Nachrichten sind dort noch nicht abgenommen. In keinem
Installationspaket enthalten. Läuft auf Mac, Windows und Linux; unter Windows bisher nur an der
Übungsseite geprüft.

## Einrichten

```
uv sync --extra browser
.venv/bin/kirabridge browser chrome.einrichten
```

Der Befehl legt den Ordner der Erweiterung an und trägt in Chrome das Programm ein, das die
Erweiterung starten darf. Danach in Chrome `chrome://extensions` öffnen, **Entwicklermodus**
einschalten, **Entpackte Erweiterung laden** und den genannten Ordner wählen. Ab dann gehen Karten
an Chrome; `--in eigen` (MCP: `browser: "eigen"`) wählt den eigenen Browser.

## Der Schalter

Klick auf das Symbol der Erweiterung, **Alt+Umschalt+K** oder per Sprache über KiraBridge
(`schablone.schalten`). Er gilt für einen Tab. Auf der Seite steht dann ein Streifen mit
**Ausschalten**; er weicht Bedienelementen aus.

| Zeichen | Bedeutung |
|---|---|
| AUS | Seite erkannt, KI hat keinen Zugriff. Kein Skript liest oder beobachtet die Seite |
| AN | KI kann diesen Tab bedienen |
| KI | KI bedient gerade |
| II | Pausiert: Anmeldung, Passwort-, Passkey-, Einmalcode- oder Kartenfeld |
| ! | An, aber KiraBridge ist nicht verbunden |

- Eine erkannte Seite schaltet sich nie von selbst ein.
- Von Hand ausgeschaltet bleibt aus: KiraBridge kann diesen Tab nicht wieder einschalten.
- Einschalten per Sprache lässt sich im Fenster der Erweiterung verbieten.
- Bei einer Anmeldung verschwindet die Schablone ganz. Die Anmeldeseite selbst liegt außerhalb der
  Rechte der Erweiterung. Cookies und Passwörter werden nie gelesen.
- Tippt oder klickt der Mensch, wartet die KI.
- Freigaben erscheinen in einem eigenen Fenster der Erweiterung. Nur ein echter Klick dort zählt.

## Mehrere Tabs

- KiraBridge arbeitet in **einem** Tab und bleibt darin, auch wenn der Mensch woanders hinsieht.
  Antworten nennen ihn (`im_reiter`) und sagen, wenn der Mensch einen anderen eingeschalteten Tab
  vor sich hat (`mensch_sieht_reiter`).
- Ist der Tab zu, aus oder auf einer fremden Seite, rückt kein anderer nach. Die Antwort nennt die
  eingeschalteten Tabs, `browser.reiter` wählt. Ausnahme: ein Tab, den der Mensch erst danach
  einschaltet, gilt als gewählt.
- Die Nummer eines Tabs bleibt gleich und wird nicht neu vergeben, bis Chrome neu startet.
- Kennungen gelten nur in ihrem Tab. Ab dem zweiten Tab tragen sie einen Buchstaben: `F206a`.
- Eine Freigabe wirkt in dem Tab, für den sie erteilt wurde, sonst gar nicht.
- Öffnet ein Klick einen neuen Tab, nennt ihn `neuer_reiter`. Er ist aus.
- Eingeschaltete Tabs nimmt Chrome vom Schlafenlegen aus.

## Fenster und Fokus

`browser.fenster` holt das Fenster nach vorn, setzt es auf normal, maximiert oder minimiert und
verschiebt es (`lage`). Die Antwort beschreibt, was danach wirklich gilt: `zustand`, `fenster`,
`vorn` (hat die Tastatur), `sichtbar` (liegt oben), `erreicht`.

Lesen und Ausfüllen brauchen keinen Fokus. Sie laufen auch, wenn Chrome minimiert ist oder hinter
einem anderen Programm liegt, und nehmen dem Menschen die Tastatur nicht weg.

## Windows

`kirabridge browser chrome.einrichten` legt zusätzlich eine Startdatei `chrome-start.cmd` an und
trägt sie für den angemeldeten Benutzer in die Registry ein
(`HKCU\Software\Google\Chrome\NativeMessagingHosts`). Administratorrechte sind nicht nötig. Die
Erweiterung lädt der Mensch wie auf dem Mac selbst.

- Aufrufe gehen über eine benannte Leitung (Named Pipe), in die nur derselbe Benutzer schreiben
  kann; Administratoren und das System können es wie überall unter Windows auch.
- Windows gibt einem Programm im Hintergrund den Fokus oft nicht. KiraBridge umgeht das nicht: Das
  Fenster kommt sichtbar nach oben, `vorn` ist dann `false`. Das gilt auch für Freigaben.
- Bildschirmlagen (`abgleich`) misst Windows selbst, in echten Bildschirmpixeln. Nennt Chrome dabei eine unmögliche
  Lage, zählt der untere Fensterrand (`berechnet` statt `gemessen`). Ist das Fenster
  minimiert, nicht eindeutig oder anders groß als gemeldet, gibt es keine Lage.
- HEIC-Fotos wandelt nur der Mac um; unter Windows vorher als JPG speichern.

Geprüft wird bei jeder Änderung auf einem Windows-Desktop bei GitHub
(`.github/workflows/browser-windows.yml`) mit sichtbaren Fenstern, echter Erweiterung und einer
erfundenen Website, auch im installierten Google Chrome und bei 150 % Skalierung.
`tests/test_windows_desktop.py` vergleicht mit Windows selbst: echte Tastendrücke in ein anderes
Programm während des Ausfüllens, echte Mausklicks auf die genannten Punkte und auf den
Freigabeknopf.

## Bedienkarten

`schablone.erfassen` nimmt je Seite eine Karte auf (`kb-surface/1`, App Atlas
`docs/SURFACE-CARD.md`): Kennung, Name, Funktion, Lage im Verhältnis zur sichtbaren Fläche, keine
Inhalte. `schablone.karte` erkennt die Seite, lädt die Karte und nennt Abweichungen.
Ein Name wird nur gespeichert, wenn er sicher zur Oberfläche gehört. Links zu einzelnen Anzeigen,
Personen oder Suchen fehlen; Knöpfe in Listenzeilen heißen nach ihrer Tätigkeit oder bleiben ohne
Namen. `schablone.benennen` ergänzt Funktionen. Ändert sich die Seite, entsteht eine neue Version.

Geklickt wird nie nach gespeicherter Lage. Jedes Ziel wird auf der Seite neu gesucht und darauf
geprüft, dass nichts darüber liegt.

`abgleich` rechnet Seitenpunkte in Bildschirmpunkte um, mit Fenster, Bildschirm, Skalierung und
Zoom: `gemessen` (aus einer Mausbewegung), `berechnet` oder `unbekannt`. Bei `unbekannt` gibt es
keine Bildschirmlage. Ein Rahmen vom Window-Service (`fenster`) muss übereinstimmen. Auf dem Mac
hat KiraBridge noch keinen allgemeinen Window-Service; dort kommen die Angaben von Chrome.

## Anzeige ausfüllen

`anzeige.ausfuellen` wählt zuerst die Kategorie auf ihrer eigenen Seite, bis zu drei Ebenen:
`Haus & Garten > Dekoration > Vasen`. Passt eine Ebene nicht, nennt die Antwort die Möglichkeiten.
Danach folgt das Formular, jedes Feld wird zurückgelesen. Der Mensch entscheidet selbst über
„Direkt kaufen“ und prüft vorgewählte Versandmethoden. Kostenpflichtige Zusätze wählt KiraBridge nie
an und veröffentlicht nicht, solange einer angewählt ist. Fotos lädt die Seite schon beim Ausfüllen
auf ihren Server.

Verlässt KiraBridge ein selbst ausgefülltes Formular, leert es dieses vorher. Chrome fragt dann nicht
„Website verlassen?“. Bei Eingaben des Menschen bleibt die Frage, außer er wünscht `verwerfen`.

## Grenzen

- Nutzungsbedingungen § 5: Fremde Anzeigen werden nicht gelesen, die Suche wird nicht im Takt
  abgefragt.
- Rückfragen, die Chrome selbst anzeigt, beantwortet der Mensch.
- Noch offen: andere Browser und Programmfenster, Autofill über 4AllPass.

## Funktionen aus normalen Sätzen

`karten` nimmt den Wunsch in eigenen Worten (`suche: "Hat mir jemand geschrieben?"`) und nennt bis
zu drei passende Funktionen. Zur besten kommen alle Schritte in ihrer Reihenfolge mit ihren Angaben,
dazu `geprueft`: `entwurf`, `uebungsseite`, `live` (auf der echten Seite) oder `chatgpt`.

Funktionen, Wörter und Prüfstand stehen in `src/kirabridge/browser/sites/`. Die Datei kommt aus dem
App Atlas und wird nicht von Hand geändert: `appatlas web export kleinanzeigen --out …`.

`schablone.karte` gibt zu jedem Element sein `rechteck` in Anteilen der sichtbaren Fläche aus, so wie
es jetzt liegt. `schablone.karten karte=…` gibt eine Bedienkarte vollständig aus.
