# Live-Filter · Hochpass, Bandpass und Notch für Flächen

## ID

live-filter-hochpass-bandpass-notch

## Klangziel

Einer Fläche oder einem zweitstimmigen Lead kurz Platz machen, ohne das ganze Arrangement auszudünnen.

## Genres

Ambient, Techno, Live-Elektronik

## Instrumente

SEM V, Alchemy, Flächen und Texturen

## Referenz

[Arturia: SEM V und sein State-Variable-Filter](https://www.arturia.com/products/software-instruments/sem-v/overview)

## Quellenbeleg

SEM V dokumentiert einen kontinuierlichen Übergang von Tiefpass über Notch zu Hochpass und einen separaten Bandpass. Apple beschreibt entsprechende Filterfamilien für [Alchemy](https://support.apple.com/guide/logicpro/lgsi377044f2/12.2/mac/15.6); nicht jedes Instrument hat dieselbe Reglerbelegung.

## Logic-Umsetzung

**DAW-neutrale Ableitung mit Logic-Beispiel:** Hochpass auf Pad oder Textur hebt Tiefe für Kick/Bass frei; nicht als Standard auf den ganzen Mix legen. Bandpass für einen schmalen Telefonton-Fill, Notch für eine wandernde Kerbe, wenn Ränder erhalten bleiben sollen. Beispiel für ein Pad: Takt 1 Grundstellung; Takt 3 HP-Makro 35 % des geprüften Bereichs; Takt 4 Ende kurz halten; Takt 5 zurück. Für Bandpass- oder Notch-Variante eigene Kurve statt mitten im Sweep den Typ umzuschalten.

## Hörkriterium

Beim Übergang wird die Gitarre freier, aber Kick und Bass verlieren keinen Druck. Pegel- und Mono-A/B: ein Bandpass darf absichtlich schmal sein, eine Notch soll nicht wie ein Dropout klingen.

## Prüfstatus

Quellenbeleg recherchiert. Einstellung und Hörtest sind eigene Ableitungen, nicht auf diesem Mac in Logic abgenommen.

## Suchbegriffe

Hochpass Live Pad, Bandpass Fill, Notch Filter, SEM, Alchemy, Filterautomation
