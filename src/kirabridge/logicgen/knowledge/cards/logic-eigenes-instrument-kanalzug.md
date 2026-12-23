# Logic · Eigene Instrumente und Lieblingssounds als Kanalzug sichern

## ID

logic-eigenes-instrument-kanalzug

## Klangziel

Einen selbst gebauten oder im Song gefundenen guten Klang wiederfinden und in
einem anderen Song mit derselben Instrumenten- und Effektkette spielen können.

## Genres

Alle, insbesondere Synth-Pop, Elektro, Filmmusik und Live-Set

## Instrumente

Software-Instrument, Sampler oder Synth, MIDI-FX, Audio-Inserts, Channel Strip, Patch

## Referenz

[Apple: Channel-Strip-Einstellungen bearbeiten und sichern](https://support.apple.com/en-sg/guide/logicpro/lgcp35966da6/mac) ·
[Apple: Eigene Patches in der Bibliothek sichern](https://support.apple.com/en-is/guide/logicpro/lgcpe0e71c76/mac) ·
[Apple: Projektgrundlagen zu Patches, Aux und Smart Controls](https://support.apple.com/en-asia/guide/logicpro/lgcpe9cc47b2/10.7/mac/11.0)

## Quellenbeleg

Logic kann Einstellungen eines Kanalzugs (.cst) sichern und auf einen passenden
Kanalzug laden. Eigene Patches lassen sich in der Bibliothek sichern und in
anderen Projekten nutzen. Ein Patch kann mehrere Kanalzüge, Aux-Routing und
Smart Controls enthalten. Ein Synth-Preset ist dagegen nicht der ganze
Kanalzug und keines davon ist eine neue Plug-in-Engine.

## Logic-Umsetzung

1. **Bauen:** In einer Software-Instrumentenspur die Klangquelle wählen und
   einstellen. Wenn nötig MIDI-FX vor dem Instrument, Audioeffekte danach.
   Prüfen, ob ein Send, ein Aux-Rückweg oder eine zweite Spur zum Klang gehört.
2. **Sichern:** Für einen einzelnen Instrument-Kanalzug unter Einstellungen als
   neues Channel-Strip-Setting sichern. Für einen Klang mit mehreren
   Kanalzügen, Aux-Wegen oder Smart Controls eher als Benutzer-Patch in der
   Bibliothek sichern und im Zielprojekt den vollständigen Umfang prüfen.
   **Ablage:** Den von Logic vorgeschlagenen Benutzerordner benutzen:
   ein Instrument-Kanalzug-Setting unter den eigenen Channel Strip Settings
   des Typs Instrument, ein Patch unter Benutzer-Patches in Logics Bibliothek.
   Das Instrument nicht in Apples Werksbestand und nicht ins KiraBridge-Repo
   schreiben. Den tatsächlichen Benutzerpfad und den Eintrag in Logic nach dem
   Sichern prüfen. Der lokale KiraBridge-Index soll den Klang von dort finden;
   die Datei bleibt in Logic. Ein vorhandenes Nutzerpreset nicht überschreiben. Für **nur den Synth-Sound** ein normales
   Benutzer-Preset im Plug-in-Setting-Menü sichern, nicht als neuen
   Standard. [Apple: Plug-in-Settings](https://support.apple.com/en-mo/guide/logicpro/lgcp4dcb0092/mac).
   Externe Sidechain-Quellen und projektgebundene Aux-Wege zusätzlich
   benennen und im neuen Song prüfen; ein Preset allein ersetzt das Routing nicht.
3. **Lieblingssound:** Sagt der Nutzer, dass dieser konkrete Klang
   wiederverwendbar bleiben soll, exakte Spur/Kette bestätigen und einen
   wiedererkennbaren Namen vergeben. Dazu kurz festhalten: musikalische Rolle,
   Klangmerkmale, benötigte Instrumente/Plug-ins und Samples, Prüfstand.
   KiraBridge soll beim nächsten Stück zuerst nach dem so benannten Sound im
   lokalen Bestand suchen, statt ihn nachzubauen oder zu erraten.
4. **Erneut laden:** In einer separaten Testspur oder einem Testprojekt laden,
   Instrument und Reihenfolge der Effekte, bei Bedarf Aux, Sends und Makros
   zurücklesen. Samples und Drittanbieter-Plug-ins als Abhängigkeiten prüfen;
   eine .cst-Datei oder ein Patch beweist nicht, dass die Dateien mitkopiert
   wurden. Song-Noten und Automationskurven getrennt vom Sound behandeln.

In anderen DAWs entspricht das im Prinzip einem Instrument-/Spur-Preset oder
Rack; Dateiformate und Umfang des enthaltenen Routings sind nicht austauschbar.

## Hörkriterium

Dieselbe kurze MIDI-Phrase über Original und neu geladenen Klang pegelgleich
vergleichen. Anschlag, Tiefe, Ausklang und gegebenenfalls Effektweg sollen
wiedererkennbar sein. Fehlende Samples, falsch geladene Slots, stiller Aux oder
abweichende Makros ausdrücklich melden.

## Prüfstatus

Apple-Arbeitsweg dokumentiert, KiraBridge-Kartensuche geprüft.
Automatisches Sichern, Wiederladen und Hörabnahme in Logic separat nachweisen.

## Suchbegriffe

eigenes Instrument bauen, Channel Strip, Kanalzug speichern, Lieblingssound,
Benutzer-Patch, User Patch, Synth-Preset, eigenes Instrument wiederverwenden
