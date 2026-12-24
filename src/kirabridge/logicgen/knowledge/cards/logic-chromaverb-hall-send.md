# ChromaVerb · Raum am Phrasenende ohne verwaschenen Anschlag

## ID

logic-chromaverb-hall-send

## Klangziel

Eine Hallfahne verlängern, während Stimme oder Klavier vorne bleiben.

## Genres

Gesang, Filmmusik, Ambient

## Instrumente

ChromaVerb, Aux-Send

## Referenz

[Apple · Logic Pro Benutzerhandbuch](https://support.apple.com/guide/logicpro/lgcp11de9ce7/mac) · geprüft am 19.12.2026.

[Geoff Smith: Using ChromaVerb · Sound On Sound](https://www.soundonsound.com/techniques/using-chromaverb-logic)

## Quellenbeleg

Predelay ist die Zeit vor den ersten Reflexionen und kann temposynchron sein. Decay beeinflusst die Dauer der Hallfahne. Dry und Wet regeln Direkt- und Effektsignal getrennt.

## Logic-Umsetzung

Für punktuellen Hall einen reinen Effekt-Aux nutzen und den Send nur am Phrasenende anheben. Predelay mit sichtbarer Einheit einstellen: bei freier Zeit z. B. 10 gegen 30 ms hören, Decay und Send dabei gleich lassen. Ist die Fahne zu lang, Decay getrennt verändern. Einen normierten Rohwert nicht als Millisekunden interpretieren.

**Ergänzung (Recherche 24.12.2026, Tipp 7, 21; ungeprüfte Startwerte):** Großer Filmhall auf eigenem Aux (Synth Hall oder Concert Hall): Wet 100 %, Dry 0 %, Decay 3–5 s, Predelay etwa 25–50 ms, Hallreturn bei etwa 150–250 Hz hochpassen und Höhen sanft dämpfen; Send pro Spur regeln. Für nahe Instrumente einen zweiten kurzen Room-/Plate-Aux (0,7–1,5 s). Große Räume nicht auf den Bass summieren. Nach Geoff Smith zuerst die Early Reflections isoliert vergleichen, dann eine modulierte Hallfahne als Breiteneffekt für Flächen nutzen.

## Hörkriterium

Der Anschlag bleibt klar, das Ende öffnet sich, der vorige Akkord verschmiert den nächsten nicht. Klingt Predelay wie ein zweiter Anschlag, kürzer einstellen.

## Prüfstatus

Handbuchwissen recherchiert; vorgeschlagene Einstellungen und technische Belegung für diese Karte in Logic noch nicht geprüft. Keine Hörabnahme.

## Suchbegriffe

ChromaVerb, Hall, Predelay, Decay, Hallfahne, Aux, Send, Stimme, Anschlag, Cinematic Hall, Filmhall, Synth Hall, Concert Hall, Early Reflections, Hall Breite Pad

## Reglerkarten

- logic:chromaverb: room_type, wet_pct, dry_pct, decay_s, predelay_ms, early_late_mix, modulation_amount, low_cut_freq
