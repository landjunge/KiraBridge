# MCU-Batch: deklarative Befehle für den virtuellen Mackie-Controller

Entwurf und Prototyp, Format `kirabridge.mcu-batch/1`. Noch an kein MCP-Werkzeug angeschlossen;
der Batch selbst ist nicht gegen Logic Pro gelaufen. Grundlage ist der [virtuelle MCU-Controller](MIDI-ROUTER-MCU.md).

Welche DAW was belegt kann, steht in [DAW-CONTROL.md](DAW-CONTROL.md). Jeder Batch nennt mit
`daw` seine Anwendung.

## Vertrag

Ein Batch ist reine Daten: benannte Kanäle und eine Liste von Operationen. Es gibt keine
Ausdrücke, Schleifen, Variablen oder Codeausführung; unbekannte Felder werden abgewiesen.
Beispiel: [mcu-batch-leerkanaele.json](examples/mcu-batch-leerkanaele.json).

| Operation | Wert | Über den echten MCU-Weg |
|---|---|---|
| `read` | – | Fader |
| `fader` | 0.0 bis 1.0 (Faderweg, keine dB) | ja |
| `mute`, `solo` | Boolean | ja |
| `pan` | ganze Zahl −64 bis 63 | ja, nur in der Pan-Ansicht |
| `plugin` mit `plugin`, `parameter` | 0.0 bis 1.0 | abgewiesen: nur im Display belegt, nicht am Bildschirm |

`plugin` ist im Vertrag reserviert; geschrieben wird es für keine Anwendung. Scharf
schalten (Record Arm) und Transport gibt es in diesem Format nicht.

## Belegte Grundlage

App Atlas hat die Einzelwege am 24.12.2026 je einmal gegen Logic Pro 12.2 (Intel, deutsch)
an eigenen Testkopien beobachtet (`kb-logicroutes/1`): Fader mit Pitchbend-Echo (erste
Antwort 42–58 ms, quantisiert, etwa 9990 bei 10000), Mute und Solo über LEDs (24–26 ms),
Pan über V-Pot und Display (3–12 ms), jeweils am Bildschirm gegengelesen; 16 Kanäle mit
Mackie Control und Extender.

Grenzen: höchstens 32 Schritte und 32 Kanäle; je Schreibnachricht höchstens 0,5 s Warten auf die
Rückmeldung; ein Pan-Schritt nutzt höchstens 16 Nachrichten zu je 15 Rastschritten und geht nur
weiter, solange jede den Wert näher ans Ziel bringt; nach 10 s beginnt kein weiterer Schritt. Ein Lauf dauert damit höchstens rund
10,5 s. `dry_run` ist voreingestellt: Werte werden gelesen, Änderungen nur gemeldet.

## Ablauf und Abbruch

1. Vor dem ersten Schreiben: Alle Operationen haben einen Weg, keine Aufnahme läuft, jeder
   Kanal trägt Nummer **und** Namen wie angegeben, jeder Zielwert wurde von der DAW gemeldet.
2. Je Schritt: Identität und Aufnahme erneut prüfen, Vorher-Wert lesen, nur bei Abweichung
   senden, auf eine **neue** Meldung der DAW warten.
3. Ergebnis je Schritt: `before`, `target`, `after`, `state` (`verified`, `unchanged`,
   `would_change`, `mismatch`, `no_feedback`, `read`), Dauer in ms.
4. Bei `mismatch` oder `no_feedback` endet der Batch. Nichts wird wiederholt oder
   zurückgesetzt; `before` nennt den vorherigen Wert, `not_run` die offenen Schritte.

Ein Batch ist nicht atomar. Wer während eines Laufs in der DAW bankt oder mischt, führt zum
Abbruch oder kann den nächsten Schritt beeinflussen.

## Nummer und Name: was MCU wirklich liefert

Das Display zeigt je Streifen höchstens sechs Zeichen und keine Spurnummer. Deshalb gilt:

- Die Nummer zählt die Streifen ab der ersten Bank über alle laufenden Blöcke (16 Kanäle mit
  zwei Blöcken). Dafür müssen in Logics Geräteeinrichtung die Faderbank-Versätze 0 (erster Block)
  und 8 (erster XT) eingetragen sein; von selbst hängt Logic neue Geräte hinter vorhandene. Bankwechsel innerhalb eines Laufs gibt es nicht. Vor dem Lauf wird einmal
  `bank_left` gesendet; ändert sich die Anzeige, wird der Lauf abgewiesen.
- Logic kürzt lange Namen nach eigenen, nicht umkehrbaren Regeln (`ThFiLe`, `TrpHea`).
  `display` nennt den gezeigten Text; ohne `display` gelten die ersten sechs Zeichen des Namens.
  Ersetzt Logic die Namen kurz durch eine Meldung, wartet der Lauf bis zu 0,5 s, sonst bricht
  er ab.
- Der Controller führt nur sichtbare Spuren, dazu Aux, Output und Master. Ausgeblendete und
  eingeklappte Spuren fehlen. Die Nummer ist deshalb die Position auf dem Pult, **nicht** die
  Spurnummer; die vollständige Spurliste liefert die Logic-Projektkarte aus der Datei.
- Gleiche Kurznamen unterscheidet nur die Position. Für eine Bindung an die Spurnummer ist der
  Weg über die Bedienungshilfen ([LOGIC-CONTROL.md](LOGIC-CONTROL.md)) da.

## Offen vor einem Einsatz an Logic

- Ein Lauf des Batches selbst gegen Logic, mit den Portpaaren von KiraBridge.
- Ob Logic in der Pan-Ansicht die LED `assign_pan` setzt; daran erkennt der Weg die Ansicht.
  Ohne sie wird `pan` abgewiesen, nicht geraten.
- Genaues Displayformat der Pan-Werte und Wirkung mehrerer Rastschritte je Nachricht.
- Plug-in-Parameter am Bildschirm gegengelesen.
- Anschluss an die Laufzeit mit Sperre gegen gleichzeitige MCU-Befehle und eigener Berechtigung.

Abnahme dafür nur in einem Testprojekt mit leeren Kanälen.
