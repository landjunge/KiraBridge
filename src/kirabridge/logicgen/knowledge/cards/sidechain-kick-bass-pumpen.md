# Sidechain · Kick und Bass trennen oder bewusst pumpen

## ID

sidechain-kick-bass-pumpen

## Klangziel

Der Bass weicht der Kick aus, ohne seinen eigenen Groove zu verlieren.

## Genres

Psytrance, Techno, Pop

## Instrumente

Kick, Bass-Synth, Kompressor

## Referenz

[Ableton: Sidechain Compression — Praxisbeispiele](https://www.ableton.com/en/blog/sidechain-compression-part-2-common-and-uncommon-uses/)

[Armin van Buuren · Sound On Sound](https://www.soundonsound.com/people/armin-van-buuren)

[Side-chaining · Sound On Sound](https://www.soundonsound.com/techniques/side-chaining)

## Quellenbeleg

Die Kick kann den Kompressor am Bass auslösen, ohne auf dessen Tonweg zu landen. [Apple erklärt Logics Compressor-Sidechain](https://support.apple.com/en-kw/guide/logicpro/lgcef1bec9f3/mac).

## Logic-Umsetzung

Compressor auf den Bass, Kick als Steuersignal. Mit kurzen Reaktionszeiten und leichter Absenkung beginnen; Release so wählen, dass der nächste Bassanschlag wieder trägt. Für bewusstes Pumpen die Absenkung und Rückkehr hörbar einstellen. Für ein gleichmäßiges Pumpmuster auch ohne hörbare Kick ist ein separat geprüfter Trigger-Bus eine Variante. Den Trigger selbst nicht in die Summe mischen; im Zielprojekt den Eingang neu bestätigen.

**Ergänzung (Recherche 24.12.2026, Tipp 12, 40; ungeprüfte Startwerte):** Zuerst Kick und Bass passend wählen: Kompression repariert keine ungeeignete Kick (Armin van Buuren). Universeller Start: Attack so schnell wie nötig, Release bis kurz vor die nächste Kick, etwa 100–180 ms und 3–6 dB Gain Reduction (bei 131 BPM dauert eine Viertel etwa 458 ms). Pausiert die Kick, hält ein stummer Trigger die Bewegung. Alternativen sind der Envelope Follower in Alchemy oder Lautstärke- und Filterautomation; nicht alles gleichzeitig einsetzen.

## Hörkriterium

A/B mit gleicher gefühlter Lautstärke: Die Kick kommt klarer, der Bass kehrt rechtzeitig zurück. Wenn Bassnoten verschwinden, zuerst Release/Absenkung reduzieren.

## Prüfstatus

Quellen geprüft, Klangbeispiel abgeleitet. Nicht live in Logic oder mit KiraBridge abgenommen.

## Suchbegriffe

Sidechain Bass, Kick Bass, Pumpen, Ghost Trigger, Ducking, pumpender Bass, Sidechain Release, 131 BPM, Gain Reduction, Armin van Buuren

## Reglerkarten

- logic:compressor: sidechain_source, threshold_db, ratio, attack_ms, release_ms
