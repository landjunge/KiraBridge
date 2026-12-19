---
name: kira-logic
description: Musikproduktion in Logic Pro mit KiraBridge. Verwenden für Klanggestaltung, Arrangement, Instrumente, Plug-ins, Automation, Mix und Logic-Projekte.
---

# Logic Pro mit KiraBridge

Lies die [Klangwissen-Übersicht](README.md) für Gestaltung und Arrangement. Mit
`logic_knowledge(query="Kick und Bass trennen")` findest du passende Karten.
Lade nur die zum Auftrag passende Karte über `logic_knowledge(card_id="…")`. Die Kurzfassung für Plug-in-Regler steht lokal in den Karten; öffne das Handbuch nur bei einer Lücke oder Versionsabweichung. Prüfe Quellenbeleg,
Logic-Umsetzung und Hörkriterium. Ein offener Prüfstatus bleibt offen, bis der
Versuch in Logic durchgeführt und hörend beurteilt wurde.

## Im geöffneten Projekt arbeiten

Lies `logic_status` vor der Bearbeitung. Gleiche Projekt, ausgewählte Spur und
Transport mit dem Auftrag ab. Bei laufender oder unklarer Aufnahme warte mit
Eingriffen. Stelle im Mixer die Zielspur und den betreffenden Effekt sicher.
Lies mit `logic_editor` den aktuellen Reglerwert, bevor du über `logic_control`
einen belegten Regler änderst. Prüfe danach erneut aus Logic.
`logic_plugin_controls` unterscheidet dokumentierte Parameter, installierte
Plug-ins und bestätigte Steuerbarkeit.

## Shortcuts und eigene Tastaturkombinationen

Prüfe für den konkreten Logic-Befehl die aktive Zuordnung unter
`Logic Pro → Tastaturkurzbefehle → Bearbeiten` oder im zugänglichen Menü. Für App-Menüs nutze
`keyboard.shortcuts.discover` über `action_request` mit PID und Startzeit
aus `read_query` → `native.read` → `apps.list`. Der Menübefund erfasst
die dort zugänglichen Befehle. Bei `observed_unconfirmed` prüfe die Belegung
im Logic-Tastaturbefehle-Fenster und die Wirkung im Testprojekt.
Prüfe das aktive Tastaturbelegungsset, Tastaturlayout und den Bereich, in dem
der Befehl gilt. Bevorzuge den benannten Menüpunkt, wenn mehrere Funktionen
dieselbe Kombination verwenden oder das Tastaturlayout unklar ist.

Nutze für eine bestätigte Kombination `keyboard_control` mit
`scope="app"`, dem Ziel `com.apple.logic10`, einer Taste und ihren
Modifikatoren. Für voneinander unabhängige physische Tasten kann
`keyboard_sequence` verwendet werden. Vor dem Auslösen erneut Projekt,
Transport, Fenster und Auswahl prüfen. Lies danach die erwartete Änderung
aus Logic zurück.

Auf ausdrücklichen Auftrag kannst du in Logic ein eigenes Set sichern und
eine Kombination zuweisen. Sichere das bisherige Set unter einem separaten
Namen, suche den Befehl und prüfe Konflikte. Verwende Lernen nach
Tastenbeschriftung oder Tastenposition passend zur Aufgabe. Bei Konflikten
kläre, welche Belegung der Nutzer ersetzen möchte. Prüfe anschließend die
Zuordnung und übe den Befehl an einem separaten Projekt. [Apple-Anleitung zu eigenen Logic-Shortcuts](https://support.apple.com/de-de/101929)

## Mikrofonie, Gesang und Synths

Lade zuerst nur den passenden Ablauf über `logic_knowledge(card_id=…)`:
`workflow-vocal-genie` für Aufnahme bis Textverständlichkeit,
`workflow-synth-klangwahl` für Bass, Leads, Flächen und rhythmische Synths,
`workflow-live-filter-automation` für Filtergesten im Live-Set.
Die Karten trennen Musikerpraxis und übertragbare Hörversuche von
Logic-Werkzeugen und einer tatsächlich geprüften Reglerbelegung.
Eine Kurve ist erst ausgeführt, wenn Zielparameter, Rücklesen und
Wiedergabe belegt sind. Das kann nicht aus der Klangkarte abgeleitet werden.

## Ein separates Projekt erzeugen

Die KI wählt die Technik und formuliert einen eindeutigen Plan. Ermittle mit
`logic_library` die exakten, lokal aufgelösten Katalog-IDs und ihre Sample-
Abhängigkeiten. `logic_library(status=true)` zeigt Logic-Version und
Abgleichstand; `kind="stock"` durchsucht das passende Werksprofil, nicht den
persönlichen Bestand. Für lokale MIDI-Dateien, Loops und Plug-ins siehe
[Bibliothek und Versionsabgleich](BIBLIOTHEK.md). Eine installierte Komponente
belegt kein Mapping und eine Werkseintrags-ID ersetzt keine lokale Preset-ID.
Fehlt bei der Klangauswahl ein Sound, suche das belegte Apple-Paket über
`logic_library(kind="sound_pack", query="…")` oder frage mit vorhandener
`catalog_id` und `alternatives=true` nach lokal verfügbaren Kandidaten.
Verwechsle Paketlistung nicht mit Installation und setze keinen Ersatz
automatisch in den Projektplan ein.
Wähle eine passende Logic-Vorlage und prüfe den Plan mit
`logic_project_check`. Leite aus den Klangkarten nur die für das Stück
gewünschten Noten, Instrumente und Effekte ab. Kompressorwerte aus einer
Karte sind Ausgangspunkte für den beschriebenen Hörversuch.

Mit `logic_project_generate` in einen neuen Zielpfad schreiben. Vergleiche
den Dateibericht mit dem Plan. Öffne das separate Projekt in Logic, prüfe
Spuren, Instrumente und Effekte sichtbar und beurteile das Hörkriterium.
Halte Datei-Rücklesung, Live-Bestätigung und Hörurteil getrennt fest.
