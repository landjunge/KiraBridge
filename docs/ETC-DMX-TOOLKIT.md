# Eos DMX: Patch, Mitschnitt und Ausgabeprüfung

Stand 2026-12-18. Werkzeug: [`tools/eos-dmx`](../tools/eos-dmx/README.md).
Abnahme: [`ETC-DMX-ACCEPTANCE-20261218.md`](ETC-DMX-ACCEPTANCE-20261218.md).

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

## Live geprüft (2026-12-18)

Gegen ETCnomad 3.3.11.29, frische Show `(untitled)`, zwei `Generic Dimmer`
auf U100/001 und U100/002 (Adressen 50689/50690):

- **Patch:** `eos-dmx patch --expected-show "(untitled)"` liest zwei Records,
  Typ `Dimmer`, Hersteller `Generic`, Universum 100, Offsets 1/2, Footprint 1,
  `complete: true`. Soll und Ist stehen in der Abnahme.
- **Eos-Ausgabe:** Eos sendet offline sACN (Source `Mac`, Priorität 1) auf
  U100. Dunkel = 0/0, 50 % = **128/128**.
- **Toolkit-Signal:** eigener Sender auf Loopback-Unicast `:15568`,
  Source `eos-dmx-test`, 128/128 — klar vom Eos-Signal unterscheidbar.
- **MCP:** `etc_patch_read`, `etc_dmx_monitor` und `etc_dmx_diff` sind über
  eine echte MCP-stdio-Verbindung sichtbar und aufrufbar; der Diff zeigt
  `0→128` auf U100/001 und U100/002.
- **Tests:** 37 Toolkit-Tests, 39 ETC-/MCP-Tests, Ruff und Format sauber.

Damit sind Patch-Auslesen und Signalprüfung belegt. Die physische Ausgabe an
echten Fixtures bleibt offen (Hardware-Abnahme).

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

- **Eos offline kann DMX aussenden.** Mit `OfflineOutputEnable=1` und
  aktiviertem sACN sendet ETCnomad auf den konfigurierten NICs (im Test en0
  und Wi-Fi). Das ist ein echter Netzwerkausgang; vor Produktivbetrieb müssen
  NICs/sACN-Ausgabe kontrolliert werden. Physische Fixtures wurden nicht
  angeschlossen oder abgenommen.
- `OfflineOutputEnable` und die sACN-Ausgabe sind Konfigurationssache, keine
  Garantie. Ohne diese Einstellung bleibt der Ausgang aus; dann ist die
  Messung ausdrücklich „kein Signal“ und kein bestandener Test.
- `/eos/get/patch/count` zählt Patch-Records inklusive Parts, nicht distinkte
  Kanäle. Das Toolkit vergleicht den Count mit der Zahl der gelesenen Records.
- Kein sACN-Sync-Modus und keine Priority-Merge-Logik (HTP/LTP).
- Ein Host kann nicht zwei Wildcard-Bindings auf UDP 5568 haben; der Monitor
  bindet je Universe auf die Multicast-Gruppe. Unicast geht über einen
  eigenen Port (`--sacn-unicast-port`).
- Die laufende KiraBridge-Installation `0.8.0rc91` kennt die neuen MCP-Tools
  erst nach einem neuen Build. Der Nachweis lief über einen isolierten
  Test-Gateway; die produktive Config des Release-Branches scheitert derzeit
  an `visible_handoffs.native_codex.protocol_version = "0.178.0"`.

## Nächste Schritte

1. Neue KiraBridge-Version bauen und die drei Tools über die installierte
   Verbindung abnehmen (dann ersetzt der Release-Checkout den Test-Gateway).
2. Hardware-Abnahme: sACN von Konsole/Gadget mitschneiden, Soll/Ist je
   Adresse vergleichen.
3. Optional: DMX-Slot → Attribut (Intensität, RGB, Pan …) aus
   `release_fix.idx`/`release_par.idx` zuordnen, um auch Farb-/Positionswerte
   gegen den erwarteten Footprint zu prüfen.
