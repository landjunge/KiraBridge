---
name: kira-logic
description: Musikproduktion in Logic Pro mit KiraBridge. Verwenden für Komposition, Filmmusik, Sounddesign, Mixing, Mastering und Export-Abnahme in Logic Pro; findet die passende Klangkarte für Instrumente, Plug-ins und Automation.
---

# Logic Pro mit KiraBridge

## Passende Klangkarte finden

Ordne den Auftrag nach Ziel ein, nicht nach Plug-in-Namen. Die [Katalogübersicht](README.md) hat drei Einstiege:

- **Komposition:** Motiv, Groove, Sounds, Arrangement oder Musik zum Bild. „Film vertonen“ → `workflow-filmmusik-bildmomente`.
- **Mixing:** Stimme oder Instrument aufnehmen, Störung auf einer Spur beseitigen, Mix vergleichen. „Gesang fiept“ → `eq-resonanzsuche-sweep`; „Mix gegen Referenz hören“ → `workflow-mix-check-referenz-mono`.
- **Mastering:** Fertigen Stereo-Mix und Lieferdateien beurteilen. „Bounce gegenhören“ oder „WAV und MP3 prüfen“ → `workflow-bounce-abnahme-wav-mp3`.

Ist der Fall bekannt, lade direkt `logic_knowledge(card_id="…")`; sonst suche mit einem kurzen Ziel wie `logic_knowledge(query="Resonanzsuche", limit=3)` und lade anschließend nur die passende Karte. Ohne das Werkzeug nutze den verlinkten Katalog und öffne nur die verlinkte Karte. Bei Überschneidungen zuerst das eigentliche Problem lösen: Eine einzelne störende Spur ist Mixing, auch wenn am Ende gemastert werden soll.

Der kurze Einstieg lädt nicht den ganzen Katalog. Nur bei Bedarf `logic_knowledge(full=true)` für den vollständigen Skill und die Übersicht verwenden. In Treffern und Karten unterscheiden die Prüffelder `verification.documentation`, `verification.logic_control` und `verification.listening` dokumentiertes Wissen, Steuerungsnachweis und Hörprobe.

Kurzfassungen funktionieren lokal. Öffne das Handbuch nur bei einer Lücke oder Versionsabweichung. Unterscheide Quellenbeleg, Logic-Umsetzung, bestätigte Steuerbarkeit und tatsächlich abgehörtes Ergebnis. Klangwissen nachschlagen verändert kein Projekt.

## Im geöffneten Projekt arbeiten

Lies `logic_status` vor der Bearbeitung. Gleiche Projekt, ausgewählte Spur und
Transport mit dem Auftrag ab. Bei laufender oder unklarer Aufnahme warte mit
Eingriffen. Stelle im Mixer die Zielspur und den betreffenden Effekt sicher.
Lies mit `logic_editor` den aktuellen Reglerwert, bevor du über `logic_control`
einen belegten Regler änderst. Prüfe danach erneut aus Logic.
Klangrezepte nennen im Feld `controls` je Plug-in die passenden Parameterschlüssel. Lade Einheit, Bereich und Teststand mit `logic_plugin_controls`; die Rezeptwerte sind ungeprüfte Startwerte. Massive und Massive X haben keine Reglerkarte.

`logic_plugin_controls` unterscheidet dokumentierte Parameter, installierte
Plug-ins und bestätigte Steuerbarkeit.

Gib bei `logic_control` neben `track` immer die `track_number` mit. Dann wird genau
diese Spur über die Bedienungshilfen gewählt, auch bei gleichem Instrumentennamen;
`select_track` wählt sie nur. `volume` und `pan` bewegen den Regler schrittweise und
lesen den Wert zurück. Panorama steht roh bei 64 in der Mitte. Bei
`verified: false` nennt das Ergebnis den erreichten Wert; fahre mit neuer
`request_id` fort. `insert`, `load_patch` und `bypass` öffnen den Mixer selbst.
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
