# Discord-Karten

KiraBridge hilft bei Discord, ohne Discord zu bedienen. Stand: in ChatGPT abgenommen am
27.12.2026 mit den privaten Testfassungen 0.8.0rc98 und rc99; nicht veröffentlicht.

## Warum keine Bedien-Schablone

Discord untersagt, den Client zu verändern, „including automating account actions or altering the
appearance or layout of Discord“ ([Platform Manipulation](https://discord.com/safety/platform-manipulation-policy-explainer)).
Automatisch bediente normale Konten sind verboten ([Guidelines Nr. 14](https://discord.com/guidelines)),
automatisches Auslesen braucht eine schriftliche Zustimmung ([Terms](https://discord.com/terms)).
Abgerufen am 26.12.2026. Die Schablone von Kleinanzeigen ist hier deshalb nicht zulässig.

## Was geht

| Karte | Zweck |
|---|---|
| `discord.oeffnen` | Discord oder einen gemerkten Kanal in Chrome öffnen, wie ein angeklickter Link |
| `discord.nachricht` | Text prüfen, bei mehr als 2000 Zeichen teilen, in die Zwischenablage legen, Kanal öffnen |
| `discord.stand` | Dienststatus von discordstatus.com |
| `discord.merken`, `discord.orte`, `discord.vergessen` | Namen für Kanal-Links auf diesem Rechner |
| `discord.grenzen` | Sagt, was nicht geht und warum |

```
kirabridge browser discord.merken '{"name":"Ankündigungen","link":"https://discord.com/channels/…/…"}'
kirabridge browser discord.nachricht '{"text":"Version 2 ist da.","ort":"Ankündigungen"}'
```

Einfügen und Senden macht der Mensch; die Antwort sagt immer `gesendet: false`. Die Karten brauchen
weder die Chrome-Erweiterung noch den KiraBridge-Browser, kein Konto und keinen Schlüssel. Der vorige
Inhalt der Zwischenablage wird ersetzt. Ob Discord nach dem Öffnen angemeldet ist oder den Kanal
zeigt, erfährt KiraBridge nicht.

## Finden aus Alltagssätzen

Neun Runden mit je 30 frischen Aufträgen, deutsch und englisch. Fehlgriffe einer Runde wurden
verbessert. In der letzten, vorher nicht gesehenen Runde stand die richtige Funktion bei 22 von 30
an erster Stelle. Weil mehr Wörter das nicht zuverlässig beheben, nennt `karten` bei genannter
Website immer alle ihre Funktionen (`auch_moeglich`, `zur_wahl`); die richtige fehlte dadurch bei
keinem der 270 Aufträge. In der Abnahme wählte ChatGPT jedes Mal
die richtige Funktion, sobald es KiraBridge benutzte.

ChatGPT speichert die Werkzeugliste: nach der Installation einmal „Tools aktualisieren“. Den
Dienststatus beantwortet es ohne das Wort KiraBridge aus der eigenen Websuche.

## Offen

- Nachrichten lesen oder unter eigenem Namen schreiben ginge nur über einen offiziellen Discord-Bot,
  den der Betreiber selbst anlegt und in seine Server einlädt. Nicht gebaut.
- Zwischenablage unter Windows und Linux ist nicht an einem echten Rechner geprüft.
