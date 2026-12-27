# Quoka-Karten

KiraBridge hilft bei Quoka, ohne Quoka zu bedienen. Stand 27.12.2026: Quellcode mit Tests. Noch in
keinem Paket und in ChatGPT nicht abgenommen.

## Warum keine Bedien-Schablone

Quokas [AGB](https://hilfebereich.quoka.de/agb/) (Stand 20.11.2023) nennen weder Bots noch KI. Der
Server weist Programme aber ab, und die [robots.txt](https://www.quoka.de/robots.txt) sperrt den
eigenen Bereich, Suche und Nachrichten für sie. KiraBridge umgeht das nicht und liest dort nichts.

Offene Entscheidung: Eine Schablone könnte das eigene Anzeigenformular im angemeldeten Chrome
ausfüllen, wie bei Kleinanzeigen. Sie ist nicht gebaut.

## Karten

| Karte | Wirkung |
|---|---|
| `quoka.oeffnen` | Startseite, eigene Anzeigen, Nachrichten, Hilfe, Richtlinien, Preise oder eine Anzeige öffnen |
| `quoka.suchen` | Suche öffnen, mit Rubrik, Stadt und Bundesland oder nur „zu verschenken“ |
| `quoka.text` | Titel, Beschreibung oder Nachricht in die Zwischenablage legen; Links und Kontaktdaten im Anzeigentext werden benannt |
| `quoka.grenzen` | Was nicht geht, was Geld kostet, welche Regeln gelten |

Anmelden, veröffentlichen, erneuern, löschen, senden und bezahlen macht immer der Mensch.

## Was offen ist

- In Chrome gesehen: Startseite; die Suche nach „gitarre“ öffnete einen Reiter mit passendem Titel.
  Die übrigen Adressen stammen aus Quokas Hilfeseiten und aus Suchtreffern und sind nicht einzeln
  geöffnet worden. Stadtnamen werden nach dem Muster dieser Treffer geschrieben (`koeln`).
- Preis und Umkreis stellt der Mensch auf der Seite ein; ihre Adressen sind nicht belegt.
- Die Rubriken Elektronik und Haus & Familie fehlen aus demselben Grund. Ohne Rubrik suchen.
