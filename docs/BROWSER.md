# KiraBridge-Browser

Ein eigenes, sichtbares Chromium-Fenster mit eigenem Profil. Ein Assistent bedient es über Karten,
der Mensch sieht zu, meldet sich selbst an und gibt frei. Erstes Website-Profil: Kleinanzeigen.

Stand: Quellcode mit Tests an einer erfundenen Übungsseite. In keinem Installationspaket enthalten.

## Starten

```
uv sync --extra browser
.venv/bin/python -m playwright install chromium      # einmalig
.venv/bin/kirabridge browser karten                  # alle Karten mit ihren Angaben
.venv/bin/kirabridge browser browser.oeffnen '{"seite":"meine_anzeigen"}'
```

Der erste Aufruf startet den Browser-Dienst; das Fenster bleibt bis `dienst.beenden` offen. Angaben
sind ein JSON-Objekt, `@datei.json` oder `-` für die Standardeingabe. Über MCP ist es die Operation
`browser.card` mit `{card, params}`; Fotos müssen dort in den freigegebenen Ordnern liegen.

## Eine Anzeige

1. `entwurf.anlegen` – Titel, Beschreibung, Kategorie, Zustand, Preis, Preisart, PLZ, Ort, Versand,
   Fotos. Die Antwort nennt, was fehlt. Beliebig viele Entwürfe sind möglich.
2. `entwurf.vorschau` – zeigt den Entwurf mit den fertigen Fotos.
3. `anzeige.ausfuellen` – trägt alles in das Formular ein und liest es zurück. `offen` nennt Felder,
   die nicht gesetzt werden konnten.
4. `anzeige.veroeffentlichen` – öffnet eine Freigabeseite. Erst der Klick des Menschen dort schickt
   die Anzeige ab. `freigabe.stand` nennt danach das Ergebnis: `eingereicht` heißt, die Seite hat
   sie und prüft sie noch; `online` wird ein Entwurf erst, wenn `anzeigen.liste` sie zeigt.

Jeder Entwurf bekommt ein frisches Formular, damit nichts vom vorigen übrig bleibt. Steht dort schon
etwas von Hand, fragt die Karte nach (`neu=true` verwirft es).

Fotos werden als Kopie ohne Metadaten (auch ohne Aufnahmeort) und höchstens 2000 Pixel groß
verwendet; die Originale bleiben unverändert.

## Kennungen

`browser.sehen` listet die Bedienelemente der Seite, die Folie zeichnet dieselben Kennungen ins
Fenster: F Feld, W Auswahl, K Knopf, L Link. Eine Kennung gehört zu einem Element, nicht zu einer
Stelle: Sie wandert beim Scrollen mit und wird nie für ein anderes Element wiederverwendet.
Verdeckte Elemente bleiben in der Liste als `verdeckt`, werden aber nicht gezeichnet.

## Was fest eingebaut ist

- Veröffentlichen, Ändern, Reservieren, Verlängern, Entfernen und Senden brauchen je eine Freigabe
  durch Klick. Keine Karte kann diesen Klick ausführen. Eine Freigabe gilt einmal und 15 Minuten;
  ein danach geänderter Entwurf macht sie ungültig.
- Erfolg wird nur gemeldet, wenn die Seite ihn zeigt. Sonst heißt es `unbestaetigt`, und es wird
  nichts wiederholt.
- Passwörter werden weder gelesen noch eingetragen. Anmeldung, Captcha und Sperrseiten beenden den
  Schritt; nichts davon wird umgangen.
- Der Browser öffnet nur Adressen von Kleinanzeigen.

## Schnäppchen

Die Nutzungsbedingungen (§ 5) verbieten automatisiertes Sammeln von Inhalten ohne schriftliche
Zustimmung. Deshalb liest der Browser keine fremden Anzeigen und fragt die Suche nicht im Takt ab.
Stattdessen: `suche.anlegen`, `suche.oeffnen`, dort den offiziellen Suchauftrag speichern. Der Text
der Benachrichtigungs-Mail kommt über `treffer.aufnehmen` oder als Datei (`.eml`, `.html`, `.txt`)
in den Ordner `eingang`, den der Dienst alle fünf Minuten ansieht. Er erkennt Dubletten und
Preissenkungen, vergleicht mit eigenen Marktpreisen (`vergleich.hinzufuegen`) und meldet neue
Treffer. Mails werden nicht selbst abgeholt.

## Noch offen an der echten Seite

Geprüft: Startseite lädt, Kennungen liegen richtig, und Formular, eigene Anzeigen, Nachrichten und
Suchaufträge führen ohne Anmeldung zur Anmeldeseite. Nicht geprüft, weil dafür eine Anmeldung nötig
ist: Ausfüllen, Veröffentlichen, Verwalten und Nachrichten.
