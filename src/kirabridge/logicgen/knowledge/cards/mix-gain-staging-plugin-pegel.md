# Mixing · Gain-Staging: Pegel vor und nach Plug-ins richtig setzen

## ID

mix-gain-staging-plugin-pegel

## Klangziel

Ein sauberer Signalweg mit genug Reserve, gewünschter Plug-in-Reaktion und fairen Hörvergleichen, ohne den Mix über eine starre Zielzahl zu normieren.

## Genres

Genreübergreifend, Aufnahme, Mixing, Remix

## Instrumente

Logic Region-Gain, Gain als erstes Insert, Plug-in Input und Output, Pre-Fader-Metering, Bus- und Stereo-Out-Meter

## Referenz

[Apple: Gain-Plug-in](https://support.apple.com/en-az/guide/logicpro/lgcef2d8c650/mac) · [Apple: Pre-Fader-Metering](https://support.apple.com/en-lb/guide/logicpro/lgcpe21609ef/mac) · [iZotope: Gain-Staging](https://izotope.com/community/blog/gain-staging-what-it-is-and-how-to-do-it) · [Waves: Pegel in der DAW](https://www.waves.com/gain-staging-in-your-daw-better-mix)

[Gain Staging in Logic · Sound On Sound](https://www.soundonsound.com/techniques/gain-staging-logic-pro)

[5 Mixing Mistakes · Sound On Sound](https://www.soundonsound.com/techniques/5-biggest-mixing-mistakes-and-how-avoid-them)

## Quellenbeleg

Die Hersteller unterscheiden Pegel an einzelnen Verarbeitungsstufen und die von Plug-ins erwarteten Eingangspegel. Pre-Fader-Metering zeigt den Pegel unabhängig vom Fader, ist aber keine Messstelle vor jedem Insert. Ein analog modelliertes Plug-in kann je nach Eingangspegel hörbar anders reagieren.

## Logic-Umsetzung

1. Lauteste Passage abhören. Bei neuen Aufnahmen zuerst Hardware-Preamp und Wandler sauber aussteuern. In der Datei bereits aufgezeichnetes Clipping lässt sich durch spätere Absenkung nicht rückgängig machen.
2. Wenn ein Insert zu heiß angefahren wird, Audio-Region-Gain, Instrument-Ausgang, ein Gain-Plug-in **vor** dem betroffenen Insert oder dessen Input verwenden. Mit dem Kanalfader stellst du die Balance ein; er repariert keinen bereits überfahrenen Insert. Wenn es erst am Bus eng wird, Summe und die Eingänge der Bus-Plug-ins prüfen.
3. Ausschlaggebend ist das Verhalten des jeweiligen Plug-ins. Ein Hersteller-Referenzpegel ist keine universelle Spitzenvorgabe: −18 dBFS als Kalibrierung entspricht nicht automatisch dem Zielwert jedes Peaks. Sättigung darf absichtlich sein, unbeabsichtigtes Clipping am Wandler oder Export nicht. Genug Reserve für laute Stellen lassen statt auf eine feste Zahl zu normalisieren.
4. Bearbeitet/unbearbeitet mit Output-Trim bei ähnlich wahrgenommener Lautheit vergleichen. Kurzbeispiel Gitarre: vor dem Kompressor beispielhaft 6 dB leiser einspeisen, für den Hörvergleich Ausgang passend anheben. Vergleiche Gain Reduction, Anschlag und Ausklang; die 6 dB sind eine Demonstration, kein Sollwert. Für die Schlusskontrolle auch bei aktiver Automation Bus und Stereo Out durch den lauten Abschnitt beobachten.

**Ergänzung (Recherche 24.12.2026, Tipp 42; ungeprüfte Startwerte):** Abnahme von Klangrezepten: trockenen und Effektkanal pegelangepasst vergleichen, keine Clip-Spitzen am Ausgang, Sättigung vor und nach dem EQ vergleichen, Kick und Sub in Mono prüfen, Hall-Länge und Ducking im Kontext beurteilen und das Projekt nach Speichern und Neuöffnen nachprüfen. Ein Gain vor und nach analog modellierten Effekten trennt Farbe und Pegel.

## Hörkriterium

Der gewünschte Anschlag und die Dynamik bleiben erkennbar. Ein Plug-in soll bei gleichem Hörpegel durch Klang gewinnen, nicht durch mehr Lautheit. Wenn ein Problem nur auf einer Stufe auftritt, dort korrigieren statt den ganzen Mix leiser zu machen.

## Prüfstatus

Herstellerquellen und Logic-Bedienweg dokumentiert; nicht in einem Logic-Projekt ausgeführt oder abgehört.

## Suchbegriffe

Gain-Staging, Gain Staging, Eingangspegel, Pre-Fader, Plug-in-Pegel, Headroom, Clip Gain, Pegel vor dem Kompressor, Fader nach Inserts, Sättigung vor nach EQ, Clipping Ausgang, Mix Abnahme

## Reglerkarten

- logic:gain: gain_db, mono
