# Katalog- und Autorisierungspfad schneller (02.12.2026)

Auftrag: Geschwindigkeitsoptimierung aus ChatGPT-Perspektive (W1/W2 der Sammlung
„KiraBridge Arbeiten“ #454/#457). Zwei Ursachen wurden im Quellcode belegt und behoben:

1. `operation_catalog` erzeugte die Argument-Schemas aller angefragten Operationen bei
   jedem Aufruf neu (`model_json_schema()`). `cached_json_schema` erzeugt sie einmal pro
   Eingabemodell (`functools.lru_cache`, Klassen sind unveränderlich). Antworten bleiben
   bytegleich; Validierung und Autorisierung lesen den Cache nie.
2. `decision()` berechnete `permission_revision(config)` bei jedem Aufruf als volle
   JSON-Serialisierung plus SHA-256 der Whitelist – im Vollkatalog dutzende Male pro
   Anfrage. Ein Ein-Eintrags-Cache mit eingefrorenem Inhalts-Fingerabdruck erkennt
   In-place-Änderungen und neue Config-Objekte und überspringt die Serialisierung.

## Messung (synthetisch, isoliert, gleicher Mac, je 60 Aufrufe nach 5 Warmstarts)

`PYTHONPATH=src python tests/bench_operation_catalog.py --label … --output …`
Direkter stdio-Handler ohne Wire-Serialisierung; nur passive Metadaten, kein nativer
Worker, kein Terminal. Belege: `docs/evidence/speed-chatgpt-20261202-*.json`.

| Pfad | vorher p50 | nachher p50 | vorher p95 | nachher p95 |
|---|---|---|---|---|
| Vollkatalog | 144,5 / 91,8 ms | 6,8 / 7,0 ms | 278,8 / 175,0 ms | 22,3 / 28,3 ms |
| Übersicht (overview) | 21,8 / 14,5 ms | 7,1 / 6,5 ms | 65,2 / 49,1 ms | 36,7 / 22,9 ms |
| Kompakt (3 Schemas) | 13,0 / 10,9 ms | 4,1 / 3,7 ms | 45,8 / 69,2 ms | 27,3 / 19,7 ms |
| Authorisierung file.read | 0,059 / 0,06 ms | 0,018 / 0,02 ms | 0,098 / 0,11 ms | 0,047 / 0,06 ms |

Zwei Messpaare (erste Zahl Paar 1, zweite Paar 2); Payload-Bytes je Pfad unverändert.
Postfach-Lesen und tools/list waren bereits index- bzw. definitionscached und bleiben es.

## Offen

- Cloud-Latenz und produktive ChatGPT-Abnahme am echten Connector stehen aus.
- Der native Plattform-Snapshot (`operation_catalog`-Zeilen) wird weiter pro Aufruf
  frisch gebaut; Frische der Berechtigungsbeobachtung hat Vorrang vor weiterer Latenz.
- Windows-Setup-Verifikation nutzt denselben Schema-Cache, ist hier nicht gemessen.
