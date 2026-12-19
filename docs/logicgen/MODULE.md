# Logic als KiraBridge-Modul

Logic bleibt Teil von KiraBridge: kein zweites Produkt, kein Audio-Plug-in und
kein allgemeiner Plug-in-Loader. Der erste Schnitt betrifft die lesenden
Werkzeuge. Projektbedienung und Schreiben bleiben unabhängig davon in den
bestehenden, getrennt freizugebenden Logic-Pfaden.

| Zuständigkeit | Inhalt |
|---|---|
| KiraBridge-Gateway | Identität, Dateileserechte und bestehende MCP-Registrierung |
| Leseteil des Logic-Moduls | `logic_knowledge`, `logic_library`, `logic_plugin_controls` |
| Logic-Projektadapter | Aktive Projekt-/Spurbindung, Laden, Automation, Speichern und später Projektnotizen |
| Produktionswissen | Wiederverwendbare Klangkarten und Hörtests; Logic-spezifische Hinweise getrennt im Inhalt |

## Schnittstelle dieses Schritts

`kirabridge.logicgen.hosted.register_logic_read_tools` registriert die drei
unveränderten MCP-Werkzeuge beim bestehenden Gateway. Das Gateway übergibt
Identitätsprüfung, vorhandene Dateileserechte und die bestehenden Lese-Annotationen.
Das Modul vergibt selbst keine Rechte und veröffentlicht keine neuen Dateiquellen.
Die aufrufbare Oberfläche bleibt dieselbe: Klangkarten, Bibliothek und Reglerprofile.
Ein anderes DAW-Modul soll auf DAW-neutrales Produktionswissen verweisen können,
nicht auf Logics private Bibliothek, Build-Erkennung oder Regleradressen.
Eine separate Installation oder ein allgemeines Register ist nicht Teil dieses
Schritts.

## Erste zusammenhängende Live-Abnahme

Auf einer eigenen, gesicherten Testkopie und erst wenn kein anderer Lauf Logic
benutzt. Ein viertaktiger MIDI-Teil und ein lokal belegtes Instrument genügen:

1. Klangkarte und tatsächliche lokale Preset-ID finden; den Karten- oder Pakettreffer
   nicht als ladbares Preset behandeln.
2. In genau die vorgesehene Testspur laden und den Namen bzw. Instrumentenslot
   zurücklesen. Eine Quittung der Eingabe reicht nicht.
3. Dieselbe Phrase vor und nach der Änderung hören. Rollt eine Automation mit,
   Parameter und Werte separat zurücklesen und die Hörwirkung getrennt bestätigen.
4. Eine kurze Produktionsnotiz mit Karten-ID, Spur/Takten, Umsetzung, Grund und
   Prüfstand ergänzen. Vorhandene Notizen erhalten. Beim nächsten Öffnen muss die
   Notiz für Menschen und Agenten lesbar bleiben. Apple dokumentiert
   [Projektnotizen in Logic Pro](https://support.apple.com/guide/logicpro/lgcp31f4e219/mac);
   das ist kein Beleg für einen automatischen KiraBridge-Schreibweg.

Die Live-Kette gilt erst als abgenommen, wenn Laden, Wiedergabe, Speichern,
Wiederöffnen und sichtbare Notiz am selben Testprojekt belegt sind. Wenn ein
Preset fehlt, bleibt ein Ersatz ein Vorschlag. Bis die Notizfunktion tatsächlich
implementiert und geprüft ist, zählt eine Notiz im Bericht nicht als im Song
gespeichert.
