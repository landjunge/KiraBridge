# Roland MC-707 · Cutoff auf der Groovebox gezielt fahren

## ID

live-filter-roland-mc707

## Klangziel

Beim Gitarrespielen einen Synth-Part bewegen, ohne andere Parts zu steuern.

## Genres

Live-Elektronik, Techno, Psytrance

## Instrumente

Roland MC-707, MIDI-Controller

## Referenz

[Roland: MC-707 Reference Manual — Tone Filter](https://static.roland.com/assets/media/pdf/MC-707_Reference_eng02_W.pdf#page=78)

## Quellenbeleg

Roland dokumentiert TVF-Typen und Besonderheiten des gewählten Tiefpasses; PKG ist ein Peaking-Typ, nicht Notch. Für externe Drehreglersteuerung nennt Rolands [MIDI-FAQ](https://support.roland.com/hc/en-us/articles/360038852252-MC-707-Can-I-use-external-MIDI-messages-to-control-the-values-of-knobs-FILTER-MOD-FX) CC80 FILTER, CC81 MOD und CC82 FX pro Spurkanal. CC80 bedient die FILTER-Zuordnung, nicht automatisch jeden beliebigen Cutoff.

## Logic-Umsetzung

**DAW-neutrale Ableitung mit Logic-Beispiel:** Auf einem einzelnen Synth-Part die lokale FILTER-Zuordnung überprüfen. Tiefpass für Bassbewegung, Bandpass eher für eine Mid-Textur, Hochpass für Intro/Break auf Nicht-Bassspuren. Kurvenidee: geprüfter Ausgangswert → kleine Öffnung im letzten Takt → Rückkehr zum Ausgangswert auf der nächsten Eins. In Logic CC-Kurve nur nach Port-, Spurkanal- und Zuordnungsnachweis planen; keine Verbindung zu KiraBridge voraussetzen.

## Hörkriterium

Nur der gewählte Part ändert sich, die Lautstärke bleibt beherrschbar und der vorherige Klang kommt ohne Sprung wieder. Keine Bestätigung allein aus der MIDI-Sendequittung.

## Prüfstatus

Quellenbeleg recherchiert. Einstellung und Hörtest sind eigene Ableitungen, nicht auf diesem Mac in Logic abgenommen.

## Suchbegriffe

Roland MC-707 Filter Cutoff, CC80 FILTER, TVF, Live Groovebox, MIDI Automation
