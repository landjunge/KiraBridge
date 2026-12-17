# Eos DMX: Patch, Mitschnitt und Ausgabeprüfung

Stand 2026-12-17. Werkzeug: [`tools/eos-dmx`](../tools/eos-dmx/README.md).

## Befund

- **DMX512 (ANSI E1.11), sACN (ANSI E1.31) und Art-Net sind offene Standards.**
  Am DMX-Protokoll gibt es nichts zu reverse-engineeren; die Paketformate sind
  aus den Spezifikationen implementiert.
- Proprietär ist die **Eos-Showdatei**. Sie ist mit `eos-showfile` bereits
  lesbar (ESF3D/ZIP, Augment3d-JSON, LZ4-Fixture-Bibliothek).
- **Die DMX-Adressen stehen nicht lesbar in der `.esf3d`.** Im
  Augment3d-Patch liegt nur `console_data`, also die Kanalnummer. Die
  verbindliche Adresse, der Footprint und die Parts kommen über OSC:
  `/eos/get/patch/count` und `/eos/get/patch/<kanal>/<part>`.
  Das Feld `<address>` ist absolut (1-basiert, 512 Slots je Universe).

Damit ist die Kette für die KI-Steuerung vollständig:

| Schicht | Weg | Werkzeug |
|---|---|---|
| Showinhalt, Namen, Gruppen, Profile | Showdatei lesen | `eos-showfile` |
| Programmieren und Abspielen | OSC über TCP 3037, eigener Nutzer | `src/kirabridge/etc_*` |
| Patch und DMX-Wahrheit | OSC lesen, sACN/Art-Net mithören | `tools/eos-dmx` |

## Werkzeug

`tools/eos-dmx` ist ein eigenständiges Python-Paket ohne Laufzeitabhängigkeiten:

- `eos_dmx.sacn` / `eos_dmx.artnet` — Codec für E1.31 und ArtDmx
- `eos_dmx.osc` — OSC 1.1 über TCP/SLIP mit Ping-Schranke und Nutzer 90
- `eos_dmx.patch` — Patch lesen, absolute Adresse → Universe/Offset, Parts
- `eos_dmx.monitor` — passiv mithören, Änderungen und Sequenzlücken
- `eos_dmx.sender` — Testsignale, standardmäßig nur Loopback
- CLI: `patch`, `monitor`, `send`, `capture`, `diff`

## Live geprüft

Gegen ETCnomad 3.3.11.29, Show `(untitled)`, keine gepatchten Kanäle:

- OSC-Nutzer 90 bestätigt, `/eos/get/patch/count = 0`.
- sACN-Multicast U1 **neben der laufenden Eos** empfangen (eigener
  Gruppen-Socket; Eos hält UDP 5568).
- sACN Unicast `:15568` und Art-Net `:6454` empfangen.
- `capture` → `send` → `capture` → `diff` zeigt `0 → 255` und `0 → 128`.
- 36 Tests, Ruff und Format sauber.

Noch offen: eine **gefüllte** Patch-Tabelle live zu lesen. Die laufende Show
hat 0 gepatchte Kanäle; der Parser ist gegen das dokumentierte
21-Argumente-Layout und einen nachgebauten Eos-Server getestet. Sobald ein
Fixture im Testshow gepatcht ist, genügt `eos-dmx patch`.

## KI-Regelkreis

1. Absicht („Front-Wash warm, 40 %“).
2. Auflösen über Patch und `eos-showfile`-Profile.
3. Ausführen über OSC (`EosSession`, Nutzer 90).
4. Prüfen mit `eos-dmx capture`/`diff` gegen den erwarteten Footprint.
5. Abweichung melden, nicht stillschweigend als Erfolg verbuchen.

Eos bleibt die Show-Engine. Direktes sACN ist Test- und Notfallweg, nicht der
Produktivpfad. Die Attributzuordnung DMX-Slot → Parameter (Intensität, RGB,
Pan …) kommt aus `release_fix.idx`/`release_par.idx` in `eos-showfile`; für
die Steuerung selbst genügt OSC, weil Eos die Attributlogik kapselt.

## Grenzen

- ETCnomad ohne Dongle gibt kein DMX aus. Physische Ausgabe braucht Konsole,
  Gadget II/III oder einen sACN-Knoten.
- Kein sACN-Sync-Modus und keine Priority-Merge-Logik (HTP/LTP).
- Ein Host kann nicht zwei Wildcard-Bindings auf UDP 5568 haben; der Monitor
  bindet je Universe auf die Multicast-Gruppe. Unicast geht über einen
  eigenen Port (`--sacn-unicast-port`).

## Nächste Schritte

1. `etc_patch_read`, `etc_dmx_monitor`, `etc_dmx_capture/diff` als
   KiraBridge-MCP-Werkzeuge registrieren.
2. Patch mit einem gepatchten Testshow live abnehmen.
3. Hardware-Abnahme: sACN von Konsole/Gadget mitschneiden, Soll/Ist je
   Adresse vergleichen.
