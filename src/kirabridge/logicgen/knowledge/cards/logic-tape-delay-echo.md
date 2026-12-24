# Tape Delay · Echo nur am Phrasenende

## ID

logic-tape-delay-echo

## Klangziel

Eine kurze Echo-Antwort, ohne den nächsten Satz zu verdecken.

## Genres

Gesang, Dub, Pop, Sounddesign

## Instrumente

Tape Delay, Aux-Send

## Referenz

[Apple · Logic Pro Benutzerhandbuch](https://support.apple.com/de-de/guide/logicpro/lgcef18b8994/mac) · geprüft am 19.12.2026.

[Apple: Stereo Delay](https://support.apple.com/en-mide/guide/logicpro/lgcef18b892f/10.7/mac/11.0)

## Quellenbeleg

Delay-Zeit bestimmt den Abstand; Feedback führt Echo zum Eingang zurück. Low/High Cut formen die Wiederholungen im Rückkopplungsweg, Dry/Wet regeln Original und Effekt getrennt. Flutter moduliert die Verzögerung; Freeze hält Wiederholungen fest. Viel Feedback kann den Pegel aufbauen.

## Logic-Umsetzung

Am Aux Dry auf null, Wet für reinen Effekt; nur den Send am letzten Wort kurz anheben, dann wieder zurück. Im Insert stattdessen Dry stehen lassen und Wet klein anfangen. Feedback zunächst klein, Freeze aus; danach Tempo oder Filter einzeln ändern. Die konkreten Werte sind Hörstartpunkte, keine Preset-Defaults.

**Ergänzung (Recherche 24.12.2026, Tipp 9; ungeprüfte Startwerte):** Breite, warme Echos: Tape Delay oder Stereo Delay temposynchron, Feedback moderat (15–30 %), Low- und High-Cut im Feedbackweg. Beim Tape Delay wirkt der Filter mit jeder Wiederholung stärker. Nicht jedes Instrument gleich stark verzögern.

## Hörkriterium

Das letzte Wort bleibt klar, das Echo füllt die Lücke und verdeckt den nächsten Einsatz nicht. Die Fahne beim Bounce mitnehmen.

## Prüfstatus

Handbuchwissen recherchiert; vorgeschlagene Einstellungen und technische Belegung für diese Karte in Logic noch nicht geprüft. Keine Hörabnahme.

## Suchbegriffe

Tape Delay, Echo, Delay Throw, Send, Feedback, Dry, Wet, Low Cut, High Cut, Phrasenende, breite Echos, warme Atmosphäre, Feedback Filter, Stereo Delay

## Reglerkarten

- logic:tape-delay: sync_to_tempo, note, feedback, low_cut, high_cut
- logic:stereo-delay: beat_sync, left_note, right_note, left_feedback, right_feedback, low_cut, high_cut
