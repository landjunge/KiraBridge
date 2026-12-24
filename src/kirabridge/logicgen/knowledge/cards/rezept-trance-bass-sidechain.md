# Alchemy/ES2 · Treibender EDM- und Trance-Bass

## ID

rezept-trance-bass-sidechain

## Klangziel

Ein rollender Mono-Bass mit klaren Anschlägen neben der Kick.

## Genres

EDM, Trance

## Instrumente

Alchemy, ES2, Compressor

## Referenz

[Bonedo: Alchemy-Workshop](https://www.bonedo.de/artikel/sounddesign-mit-logic-pro-x-alchemy/)

[Darren Burgos: Trance Bass · MacProVideo](https://macprovideo.com/article/Synth-Sound-Design/logic-pro-sound-design-trance-bass)

## Quellenbeleg

Der Alchemy-Workshop beschreibt Sidechain und Envelope Follower; Darren Burgos nutzt ES2 für gleichbleibende Bass-Transienten.

## Logic-Umsetzung

Mono, kurzes Glide, Saw plus tiefer Sinus; eigene Filterhüllkurve für definierte Transienten, Sustain knapp unter Maximum, Release ohne Überlappung. ES2 liefert besonders gleichmäßige Anschläge. Compressor mit Sidechain von der vorhandenen Kick: 3–6 dB Gain Reduction, Attack 1–10 ms, Release etwa 100–180 ms passend zum Tempo. In Alchemy alternativ den Envelope Follower mit negativer Tiefe auf das Master-Volume legen. Nur die oberen Harmonischen leicht verbreitern.

## Hörkriterium

Jeder Anschlag ist gleich deutlich, die Kick bleibt vorn.

## Prüfstatus

Aus der Recherche vom 24.12.2026 übernommen; die Quelle wurde beim Einpflegen nicht erneut geöffnet. Werte sind Startwerte. Nicht in Logic geschrieben, rückgelesen oder per Gehör abgenommen. Recherche-Tipp 4, 17.

## Suchbegriffe

Trance Bass, EDM Bass, rollender Bass, Glide Bass, Burgos, EDM, Trance

## Reglerkarten

- logic:es2: voices, glide, lpf_cutoff, sine_level, env3_decay, env3_sustain, env3_release
- logic:alchemy: master_glide, filter_1_cutoff, master_vol
- logic:compressor: sidechain_source, threshold_db, attack_ms, release_ms
