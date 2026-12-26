# DAW-Steuerung: gemeinsamer Kern, Belege je Anwendung

Architektur und Vertrag, noch ohne angeschlossenes Werkzeug. Ziel: ein gemeinsames,
deklaratives Skriptformat für Logic Pro, Cubase, Ableton Live, REAPER, Studio One, Bitwig
Studio und FL Studio über Mackie Control; Pro Tools später über ein HUI-Profil.

## Schichten

| Schicht | Inhalt | Ort |
|---|---|---|
| Vertrag | Batch `kirabridge.mcu-batch/1`, Punkte `kirabridge.automation-points/1` | `mcu_batch.py`, `automation_points.py` |
| Profil je DAW | Belege, Spuridentität, Zuordnung | `daw_profiles.py` |
| Protokoll | Mackie Control (HUI später) | `mcu.py`, `midi_mcu_bank.py` |

Nur die Protokollschicht ist gemeinsam. Dass eine DAW Mackie Control versteht, belegt keine
einzelne Funktion.

## Capability-Matrix (Stand 24.12.2026)

| Fähigkeit | Logic | Cubase | Live | REAPER | Studio One | Bitwig | FL | Pro Tools |
|---|---|---|---|---|---|---|---|---|
| Spurnamen am Controller | beobachtet | ? | ? | ? | ? | ? | ? | ? |
| Fader, Mute, Solo, Pan | beobachtet | ? | ? | ? | ? | ? | ? | ? |
| Plug-in-Parameter | nur Display | ? | ? | ? | ? | ? | ? | ? |
| 16 Kanäle | beobachtet | ? | ? | ? | ? | ? | ? | ? |
| Live-Schreibmodi Touch, Latch, Write | ? | ? | ? | ? | ? | ? | ? | ? |
| Automationspunkte lesen, anlegen, ändern | teilweise | ? | ? | ? | ? | ? | ? | ? |
| Vollständige Spurliste | beobachtet (Projektdatei) | ? | ? | ? | ? | ? | ? | ? |
| Stabile Spurkennung | ? | ? | ? | ? | ? | ? | ? | ? |

`?` heißt `unverified`. „Beobachtet“ heißt `observed_once`: einmal in der Anwendung selbst
gesehen (Logic: App Atlas `kb-logicroutes/1`, Logic Pro 12.2, Intel). Der Batch als Ganzes ist
auch für Logic noch nicht gelaufen. „Teilweise“ heißt `observed_partially` und erlaubt keine
Ausführung: In Logic wurde einmal **ein** Punkt per Menü angelegt, in der Ereignisliste gelesen
und in Einerschritten auf Position und Wert gestellt (Lautstärke und Panorama, nach Speichern
und Neuöffnen erhalten). Ein zweiter Punkt, Plug-in-Parameter und Schreibmodi sind nicht belegt.

Ein Batch für eine DAW ohne Beleg läuft nur als Simulation und nennt die unbelegten
Fähigkeiten unter `unverified`; geschrieben wird nicht.

## Ziel und Spuridentität

| | Über den Controller | Über einen direkten Weg |
|---|---|---|
| Adresse | Position auf dem Pult und gezeigter Kurzname | Spurnummer und Name, stabile Kennung falls vorhanden |
| Lücken | ausgeblendete oder eingeklappte Spuren können fehlen; Kurznamen sind nicht eindeutig | je DAW zu belegen |

Zuordnung je DAW (Bankversatz, Kürzungsregel, Faderskala, Kanalreihenfolge) steht im Profil
und wird nur eingetragen, wenn sie beobachtet wurde.

## Zwei Arten von Automation

- **Punkte** an vorgegebenen Zeitpositionen lesen, anlegen und ändern, ohne Wiedergabe. Die
  Surface-Protokolle haben dafür keine Nachricht (`not_in_protocol`); es braucht je DAW einen
  eigenen Weg (Projektdatei, Skriptschnittstelle oder Bedienung der Oberfläche). Keiner ist
  ausreichend belegt, deshalb gibt es
  keinen Ausführer: Jede Anfrage wird geprüft und mit `changed: false` abgewiesen.
- **Live-Schreibmodi** (Touch, Latch, Write): Die DAW zeichnet während der Wiedergabe auf, was
  die Fader tun. Das braucht Transport und ist nicht Teil des Batch-Formats.

Punkte-Vertrag: Ziel (Spur, Parameter), Zeiteinheit `seconds` oder `beats` (nie geraten), Werte
0.0 bis 1.0 des Regelwegs, höchstens 512 Punkte. `edit` nennt den erwarteten alten Wert; weicht
er ab, muss ein Ausführer abbrechen.

## Nachweis je DAW

App Atlas prüft die Wege einzeln an Testprojekten. Erst ein Beleg ändert einen Eintrag in
`daw_profiles.py`.
