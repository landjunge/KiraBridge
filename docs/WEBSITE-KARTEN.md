# Website-Karten ohne Bedienung der Seite

Für Websites, auf denen KiraBridge nichts bedienen darf oder soll: Links öffnen, Texte bereitlegen,
Grenzen nennen. Stand 27.12.2026: Quellcode mit Tests. Noch in keinem Paket und in ChatGPT nicht
abgenommen.

## Angebote suchen

`angebote.suchen` beantwortet Kaufwünsche mit tatsächlichen Angeboten. Eine geöffnete Suchseite ist
kein Ergebnis.

| Marktplatz | Weg | Stand |
|---|---|---|
| LapStore | Öffentliche Such- und Artikelseiten; robots.txt gibt sie frei, die AGB nennen keine Regel dagegen | wird gelesen |
| Kleinanzeigen | Mails gespeicherter Suchaufträge; Sammeln durch Programme verbieten die Nutzungsbedingungen | nur diese Treffer |
| eBay | Browse API, im Echtbetrieb eBay-Partnern vorbehalten | nicht unterstützt |
| Amazon | Creators API, braucht ein Partnerkonto | nicht unterstützt |
| Reverb | Schnittstelle, braucht eine Registrierung | nicht unterstützt |
| Refurbed, Back Market, Rebuy, AliExpress, Alibaba, Quoka, buyZOXS | AGB, robots.txt oder Sperre stehen entgegen | nicht unterstützt |

- Je Suche werden höchstens zehn Artikelseiten gelesen, drei zugleich; eine Antwort gilt zehn Minuten.
  robots.txt wird mitgelesen und befolgt.
- `preis_bis` gilt einschließlich Versand nach Deutschland. Unbekannter Versand bleibt offen.
- Genannte Mängel werden in optisch, technisch und unklar getrennt. Was die Seite nicht sagt, steht
  unter `offen`, zum Beispiel Akkuzustand oder Kamera.
- Jede Antwort nennt, was aussortiert wurde und warum, und je Marktplatz den Stand. Eine Störung wird
  nicht als „keine Angebote“ gemeldet.
- `marktradar=ja` ergänzt je Angebot eine Zeile für den Import (`ingest`) von MarketRadar oder die
  fehlenden Angaben. Bei Notebooks fehlt meist das Baujahr. Die Erfassungszeit bleibt bei einem
  wiederverwendeten Seitenabruf unverändert. `preisvergleich` vergleicht nur diese Suchantwort.

### Privater MarketRadar-Kanal (Quellstand)

Standardmäßig ist nichts verbunden. Ein ausdrücklich eingerichteter Kanal für genau den
berechtigten KiraBridge-Principal übergibt bereits gelesene **öffentliche LapStore-Angebote**
und bekommt die Bewertung sowie den bestätigten Importstatus zurück. Andere Quellen, Suchmails,
Zugangsdaten und private Benutzerinformationen werden nicht übertragen. Für einen eingerichteten
Principal wird der Kanal bei `angebote.suchen` automatisch benutzt; `marktradar=nein` schaltet ihn
für diesen Aufruf ab. Es werden keine neuen externen Abfragen gestartet und keine Käufe ausgeführt.

Der MarketRadar-Dienst muss separat im privaten Benutzerkontext auf einem ausdrücklich gewählten
Loopback-Port laufen. Der lokale Eigentümer legt im KiraBridge-Browser-Datenordner
(`kirabridge.paths.data_dir() / "browser"`) zwei Dateien mit Modus 0600 an:

- `marketradar.json`: `{"enabled":true,"principal":"chatgpt","port":48329}`, wobei der Principal
  genau dem authentifizierten KiraBridge-Profil entsprechen muss. Für den lokalen CLI-Aufruf ist
  der Principal `local`.
- `marketradar.token`: derselbe 64-stellige zufällige Hex-Schlüssel wie beim MarketRadar-Dienst.
  Beide Dateien bleiben im Benutzer-Datenordner und gehören weder in Git noch in Chat-Nachrichten.

Nur Unix-Dateien mit geprüftem Eigentümer und ohne fremde Zugriffsrechte werden unterstützt. Der
Client verbindet sich ausschließlich mit 127.0.0.1; beliebige Ziele, Weiterleitungen und Proxys
werden nicht benutzt. Ein späterer Debian-Einsatz muss in derselben privaten Umgebung oder über
bereits abgesicherte private Weiterleitung eingerichtet und abgenommen werden, nicht öffentlich.
Der Kanal authentifiziert Anfrage und Rückgabe per HMAC; bei Ausfall wird nicht automatisch
wiederholt. `market_radar.state` zeigt importiert, nicht importierbar oder unbestätigt, unabhängig
von den weiterhin gelieferten Suchtreffern. Ein bestätigter Import belegt nur Angebotspreise;
Kamera, Akku, Grundfunktionen und fehlende Vergleichsverkäufe bleiben ausdrücklich offen.
Die Live-Verbindung ist in diesem Quellstand noch nicht installiert oder abgenommen.

## Karten

| Karte | Wirkung |
|---|---|
| `angebote.suchen` | Echte Angebote lesen: Modell, Zustand, Mängel, Preis mit Versand, Verkäufer, offene Angaben, Link |
| `<website>.oeffnen` | Bereich, benannten Ort (Profil, Kanal, Repository) oder erlaubten Link in Chrome öffnen |
| `<website>.suchen` | Suche mit belegten Filtern öffnen; die Treffer liest der Mensch |
| `<website>.text` | Text auf Länge, Hashtags, Kontaktdaten oder Schlüssel prüfen und in die Zwischenablage legen |
| `<website>.entwurf` | Formular der Website mit vorbereitetem Text öffnen; absenden macht der Mensch |
| `<website>.grenzen` | Was nicht geht und warum, was Geld kostet, Quellen, Ersatz |
| `<website>.bedingungen` | Nur Läden: Zustandsstufen, Garantie, Rückgabe, Versand, wer verkauft, worauf achten |
| `<website>.stand` | Dienststatus von der offiziellen Statusseite |

| Website | Kennung | Karten außer öffnen, Text und Grenzen |
|---|---|---|
| Reverb | `reverb` | Suche mit Preis und Zustand |
| Suno | `suno` | keine; eine Suchadresse ist nicht belegt |
| OpenRouter | `openrouter` | Suche; `openrouter.modelle` und `openrouter.kosten` |
| YouTube mit Studio | `youtube` | Suche nach Videos, Kanälen, Playlists |
| Telegram Web | `telegram` | Entwurf an einen öffentlichen Namen |
| Facebook | `facebook` | Suche nach Art |
| TikTok mit Studio | `tiktok` | Suche nach Art |
| Instagram | `instagram` | Suche |
| GitHub | `github` | Suche, neues Issue vorbereiten, Status; `github.lesen` |
| Reddit | `reddit` | Suche mit Community, Zeit und Sortierung, Beitrag vorbereiten, Status |
| LinkedIn | `linkedin` | Suche nach Art, Status |
| AliExpress | `aliexpress` | Suche mit Preis, Bedingungen |
| Alibaba | `alibaba` | Suche, Bedingungen |
| Amazon mit Retourenkauf | `amazon` | Suche mit Retourenkauf (B-Ware), Preis, Sortierung; Bedingungen |
| Refurbed | `refurbed` | Suche über Google, Bedingungen |
| Back Market | `backmarket` | Suche, Bedingungen |
| Rebuy | `rebuy` | Suche, Bedingungen |
| LapStore | `lapstore` | Suche, Ersatzteil-Rubriken, Bedingungen; Angebote über `angebote.suchen` |
| buyZOXS | `buyzoxs` | Suche über Google, Bedingungen |

Selbst gelesen wird nur, was die Anbieter für Programme veröffentlichen, ohne Schlüssel und ohne
Anmeldung: OpenRouters Modellliste, öffentliche GitHub-Repositories (60 Abfragen je Stunde) und die
drei Statusseiten.

Anmelden, senden, veröffentlichen, generieren, kaufen, löschen und Einstellungen ändern macht immer
der Mensch. Links zum An- und Abmelden, Bezahlen, Löschen und Freigeben von Zugängen öffnet keine
Karte.

Die Suche nach einer Funktion findet diese Websites nur, wenn der Auftrag ihren Namen nennt.

## Aufbau

Je Website eine Datei in `src/kirabridge/browser/links/`; `linked.py` macht daraus die Karten. Eine
neue Website braucht diese Datei, ein Profil im App Atlas und dessen Export in `sites/`.

## Was offen ist

- Keine dieser Adressen wurde bisher in Chrome angesehen. Belegte Adressen stehen mit Quelle im
  Atlas-Profil; die übrigen entsprechen dem bekannten Aufbau der Websites und können falsch sein.
- Belegt sind bei den Textgrenzen YouTube (Titel, Beschreibung, Hashtags), LinkedIn (Beitrag) und
  Telegram (Bio). Alle anderen sind verbreitete Werte ohne amtliche Quelle; deshalb wird ein zu
  langer Text nur benannt und nie gekürzt. Die Grenze von 5 Hashtags bei Instagram und TikTok stammt
  aus Presseberichten.
- Die Bedingungen von Reverb, Instagram und Reddit waren nicht abrufbar.
- Ob Reddit den Text im vorbereiteten Beitrag übernimmt, ist unsicher; der Titel ist belegt.
- Bei Refurbed und buyZOXS ist keine Suchadresse belegt; dort sucht Google auf der Website.
  Preisfilter gibt es deshalb nur bei AliExpress, Amazon und Reverb.
- Nicht belegt sind die Zustandsstufen von Back Market und buyZOXS und deren Bedeutung bei Rebuy. Die
  Karten sagen das. Angaben zu Garantie und Versand gelten für den genannten Stand.
- Die Bedingungen von AliExpress, Alibaba, Amazon und Rebuy waren nicht lesbar; buyZOXS weist
  Programme ab. KiraBridge liest dort keine Preise, ein Preisvergleich ist damit nicht möglich.
