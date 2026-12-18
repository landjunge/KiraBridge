---
name: kira-logic
description: Musikproduktion in Logic Pro mit KiraBridge. Verwenden für Klanggestaltung, Arrangement, Instrumente, Plug-ins, Automation, Mix und Logic-Projekte.
---

# Logic Pro mit KiraBridge

Lies die [Klangwissen-Übersicht](README.md) für Gestaltung und Arrangement. Mit
`logic_knowledge(query="Kick und Bass trennen")` findest du passende Karten.
Lade konkrete Karten über `logic_knowledge(card_id="…")`. Prüfe Quellenbeleg,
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

`logic_control` überprüft mit `previous_track` und `next_track` die
Spurnummer und den Spurnamen nach dem Wechsel. `mixer` erhält die gewünschte
Sichtbarkeit als Boolean und prüft Schaltfläche und Mixer. Verwende für
`parameter` den rohen AX-Wert aus `logic_editor`. Wenn Logic eine Anzeige
mit Einheit liefert, steht sie als `display_value` daneben. Passagebezogene
Hall- und Pan-Automation sowie Delay am Phrasenende sind derzeit nicht unterstützt.

Vor einem Projektwechsel liest `logic_prepare_project_switch` das aktuelle
Projekt und den gestoppten Transport. Wenn Logic nach Änderungen fragt,
liefert `logic_save_dialog` den Wortlaut und die verfügbaren Schaltflächen.
Mit `logic_resolve_save_dialog` bedienst du die ausdrücklich gewählte
Schaltfläche. Gib für Sichern oder Nicht sichern auch den erwarteten Titel des
Zielprojekts an. Bestätige den Wechsel erst nach erfolgreichem Rücklesen.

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

## Ein separates Projekt erzeugen

Die KI wählt die Technik und formuliert einen eindeutigen Plan. Ermittle mit
`logic_library` die exakten, lokal aufgelösten Katalog-IDs und ihre Sample-
Abhängigkeiten. Wähle eine passende Logic-Vorlage und prüfe den Plan mit
`logic_project_check`. Leite aus den Klangkarten nur die für das Stück
gewünschten Noten, Instrumente und Effekte ab. Kompressorwerte aus einer
Karte sind Ausgangspunkte für den beschriebenen Hörversuch.

Mit `logic_project_generate` in einen neuen Zielpfad schreiben. Vergleiche
den Dateibericht mit dem Plan. Öffne das separate Projekt in Logic, prüfe
Spuren, Instrumente und Effekte sichtbar und beurteile das Hörkriterium.
Halte Datei-Rücklesung, Live-Bestätigung und Hörurteil getrennt fest.
