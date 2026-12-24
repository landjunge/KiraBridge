# Mike Senior · Gefiltertes Delay vor dem Hall

## ID

praxis-delay-vor-hall

## Klangziel

Mehr Tiefe, ohne den Hall lauter zu machen.

## Genres

Ambient, Pop, Elektro

## Instrumente

Stereo Delay, ChromaVerb, Aux, EQ

## Referenz

[Mike Senior: Reverb-drenched sound · Sound On Sound](https://www.soundonsound.com/sound-advice/q-how-do-achieve-reverb-drenched-sound-full-mix)

## Quellenbeleg

Ein gefiltertes, temposynchrones Feedback-Delay vor dem Hall verlängert die Tiefe, ohne die Hallleistung stark anzuheben.

## Logic-Umsetzung

Auf dem Aux erst Stereo Delay, dann ChromaVerb; Tiefen und Höhen im Delay-Feedback filtern, den Rückweg zusätzlich mit EQ formen.

## Hörkriterium

Der Raum wirkt tiefer, die Verständlichkeit bleibt.

## Prüfstatus

Aus der Recherche vom 24.12.2026 übernommen; die Quelle wurde beim Einpflegen nicht erneut geöffnet. Werte sind Startwerte. Nicht in Logic geschrieben, rückgelesen oder per Gehör abgenommen. Recherche-Tipp 18.

## Suchbegriffe

Delay in Hall, verhallt, Tiefe ohne Matsch, Mike Senior, Ambient, Pop, Elektro

## Reglerkarten

- logic:stereo-delay: beat_sync, left_feedback, right_feedback, low_cut, high_cut
- logic:chromaverb: wet_pct, dry_pct, decay_s
