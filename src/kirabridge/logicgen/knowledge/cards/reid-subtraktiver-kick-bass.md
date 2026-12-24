# Gordon Reid · Subtraktiven Bass unter eine Kick setzen

## ID

reid-subtraktiver-kick-bass

## Klangziel

Ein trockener, kurzer Bass bleibt zwischen den Kick-Schlägen sauber und trägt auf kleinen Boxen.

## Genres

Psytrance, Techno, Elektro

## Instrumente

Mono-Synth, Kick

## Referenz

[Gordon Reid: Modulation und Klangformung](https://www.soundonsound.com/techniques/modulation)

[Apple: Retro Synth Filter](https://support.apple.com/en-mn/guide/logicpro/lgsi213c45bb/mac)

## Quellenbeleg

Reid unterscheidet Filter- und Verstärkerverläufe: Sie formen Helligkeit und Lautstärke unabhängig. Das ist der Ausgangspunkt, nicht ein Rezept für ein bestimmtes Genre.

## Logic-Umsetzung

**DAW-neutrale Ableitung mit Logic-Beispiel:** Mono-Sägezahn oder Puls, wenig Resonanz, recht kurzer Amp-Decay und nur so viel kurze Filterhüllkurve, dass der Anschlag lesbar wird. Kick auf die Viertel, danach als Ausgangspunkt drei kurze Sechzehntel auf gleicher Bassnote. In Logic Retro Synth Analog, zunächst ohne Unisono, Hall und Kompression.

**Ergänzung (Recherche 24.12.2026, Tipp 3; ungeprüfte Startwerte):** Variante in Retro Synth Analog oder ES2: mono, Sinus/Dreieck als Unterlage plus Sägezahnanteil, LP24 mit maßvoller Resonanz, Amp- und Filter-Attack etwa 1–10 ms, Decay etwa 100–250 ms, Release etwa 30–100 ms, Sustain nach Material. Sub nicht verbreitern und nicht lang verhallen; moderate Sättigung macht ihn auf kleinen Lautsprechern hörbar. Immer mit der Kick im Kontext abhören.

## Hörkriterium

Im A/B nur Bass-Notenlänge oder Release ändern. Wenn Kick und Bass verschmieren, Bass kürzen; wenn nur im Solo Biss auffällt, nicht einfach den Pegel erhöhen.

## Prüfstatus

Quellenbeleg recherchiert. Einstellung und Hörtest sind eigene Ableitungen, nicht auf diesem Mac in Logic abgenommen.

## Suchbegriffe

subtraktiver Bass, Psytrance Bass, Kick mit Sechzehnteln, Filterhüllkurve, Retro Synth, tiefer stabiler Bass, Retro Synth Bass, ES2 Bass, mono Sub, LP24

## Reglerkarten

- logic:retro-synth: voices, filter_type, cutoff, resonance, filter_env_attack, filter_env_decay, amp_env_attack, amp_env_decay, amp_env_release
- logic:es2: voices, lpf_cutoff, lpf_resonance, sine_level, drive
