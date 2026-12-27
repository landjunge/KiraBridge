# eBay-Karten

KiraBridge hilft bei eBay, ohne eBay zu bedienen. Stand: in ChatGPT abgenommen am
27.12.2026 mit der privaten Testfassung 0.8.0rc101; nicht veröffentlicht. Die Erinnerung lief dabei
mit einer erfundenen Artikelnummer. Ein Kaufauftrag wurde nicht live gestellt, die Absage ist nur in
Tests belegt. Nenne im Auftrag „KiraBridge“: ohne das Wort rief ChatGPT bei der Suche keine Karte auf.

## Warum keine Bedien-Schablone und kein echtes Gebot

eBay untersagt automatisierten Zugriff ohne ausdrückliche Genehmigung und nennt dabei
„buy-for-me agents, LLM-driven bots“ ([robots.txt](https://www.ebay.de/robots.txt), Fassung August
2026). Die Kasse ist nur für Menschen. Zugleich erlaubt die eBay-Hilfe
[Gebote in letzter Sekunde samt Sniper-Software](https://www.ebay.de/help/buying/bidding/gebote-der-letzten-sekunde-platzieren?id=4224).
Ob das auch für einen KI-Assistenten gilt, ist offen. Deshalb bietet KiraBridge nur in einer
erfundenen Auktion und erinnert bei echten; bieten macht der Mensch. Abgerufen am 27.12.2026; die
AGB ließen sich nur zum Teil lesen.

## Was geht

| Karte | Zweck |
|---|---|
| `ebay.oeffnen` | Bereich oder Artikel in Chrome öffnen, wie ein angeklickter Link |
| `ebay.suchen` | Suche mit Preis, Art, Zustand und Sortierung öffnen |
| `ebay.text` | Titel (höchstens 80 Zeichen), Beschreibung oder Nachricht in die Zwischenablage legen |
| `ebay.gebot_planen` | Vor Auktionsende erinnern: Artikel öffnet sich, Limit liegt bereit |
| `ebay.gebote`, `ebay.gebot_aendern`, `ebay.gebot_stoppen` | Aufträge ansehen, ändern, stoppen |
| `ebay.uebung` | Automatisches Gebot an einer erfundenen Auktion |
| `ebay.grenzen` | Sagt, was nicht geht und warum |

```
kirabridge browser ebay.gebot_planen '{"artikel":"123456789012","hoechstgebot":"25,50","versand":"4,99","ende":"2026-12-31 20:15:30"}'
kirabridge browser ebay.uebung '{"hoechstgebot":"30","gegner":"20","dauer":20}'
```

## Das Gebot in der Übung

- Ein Auftrag bietet höchstens einmal und nie über dem Limit, auch bei zwei Zeitgebern oder Absturz.
- Direkt davor werden Artikel, Anmeldung, Auktionsende, Währung, Versand und Mindestgebot geprüft.
  Weicht etwas ab, wird nicht geboten und der Grund steht in `ebay.gebote`.
- Ein unklarer Ausgang heißt `unbestaetigt` und wird nicht wiederholt.
- Bis zum Beginn lässt sich der Auftrag ändern oder stoppen.

Ein eigener Prozess (`kirabridge.browser.bidding`) hält die Zeit und endet, wenn nichts mehr
ansteht. Er richtet keinen Autostart ein: Nach einem Neustart läuft er erst wieder, wenn
`ebay.gebote` oder ein neuer Auftrag ihn startet. Schläft der Rechner zum Zeitpunkt, kommt die
Erinnerung danach oder heißt `verpasst`. Die Zeit ist die Uhr dieses Rechners, nicht die von eBay.

## Offen

- Echte Gebote bräuchten eine Genehmigung von eBay oder die offizielle Schnittstelle.
- Unter Windows und Linux ist die Zwischenablage nicht an einem echten Rechner geprüft; unter Linux
  gibt es keine Mitteilung.
