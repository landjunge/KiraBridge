# eos-dmx

DMX-Werkzeugkasten für ETC Eos: Patch lesen, sACN/Art-Net mithören, Ausgabe
prüfen. Gebaut als fehlende DMX-Schicht für die KI-Steuerung (KiraBridge).

Das Paket liegt eigenständig unter `tools/eos-dmx` und ist **nicht** Teil des
KiraBridge-Wheels. Es hat keine Laufzeitabhängigkeiten und kann separat
installiert werden; die MCP-Werkzeuge in KiraBridge bauen später darauf auf.

## Warum kein „Reverse Engineering“ am DMX nötig ist

- **DMX512 (ANSI E1.11), sACN (ANSI E1.31) und Art-Net sind offene,
  dokumentierte Protokolle.** Die Paketformate hier sind aus den Standards
  implementiert, nicht aus ETC-Software erraten.
- Proprietär ist die **Eos-Showdatei**. Sie ist bereits mit
  `eos-showfile` dekodiert (ESF3D/ZIP, Augment3d-JSON, LZ4-Fixture-Bibliothek).
- Die **DMX-Adressen stehen nicht lesbar in der `.esf3d`**. Im Augment3d-Patch
  liegt nur `console_data` (die Kanalnummer). Die verbindliche Adresse liefert
  Eos über OSC: `/eos/get/patch/count` und `/eos/get/patch/<kanal>/<part>`.
  Genau das macht dieses Werkzeug.

Damit ist die Kette vollständig:

```
Showdatei (lesen)  ──> Namen, Gruppen, Profile, 3D-Position
OSC (schreiben)    ──> programmieren und abspielen
sACN/Art-Net       ──> tatsächliche Ausgabe messen und prüfen
```

## Was drin ist

| Modul | Aufgabe |
|---|---|
| `eos_dmx.sacn` | E1.31-Pakete kodieren/dekodieren, Multicast-Gruppe |
| `eos_dmx.artnet` | ArtDmx/ArtSync kodieren/dekodieren |
| `eos_dmx.osc` | OSC 1.1 über TCP mit SLIP, Ping-Schranke |
| `eos_dmx.patch` | Patch über OSC lesen, absolute Adresse → Universe/Offset |
| `eos_dmx.monitor` | passiv mithören, Universe-Zustand, Änderungen, Sequenzlücken |
| `eos_dmx.sender` | Testsignale senden (standardmäßig nur Loopback) |
| `eos_dmx.cli` | `patch`, `monitor`, `send`, `capture`, `diff` |

Keine Laufzeitabhängigkeiten außer der Python-Standardbibliothek.
Python 3.9 oder neuer.

## Installation

```sh
cd tools/eos-dmx
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e .
```

Tests:

```sh
python3.11 -m pytest
```

## Schnellstart

Patch aus der laufenden Eos lesen (read-only, eigener Eos-Nutzer 90):

```sh
eos-dmx patch
eos-dmx patch --json > patch.json
eos-dmx patch --user 0        # ohne eigenen Nutzer, nur zum Vergleich
```

sACN/Art-Net mithören:

```sh
eos-dmx monitor --universes 1-4
eos-dmx monitor --universes 1-4 --map patch.json
```

Änderungen prüfen (für die KI-Rückmeldung):

```sh
eos-dmx capture --universes 1-4 --duration 2 --out before.json
# ... KI-Befehl über OSC ausführen ...
eos-dmx capture --universes 1-4 --duration 2 --out after.json
eos-dmx diff before.json after.json --map patch.json
```

Testsignal senden (Loopback, erreicht nur die lokale Eos):

```sh
eos-dmx send --universe 1 --values 1=255,2=128
eos-dmx send --protocol artnet --universe 1 --values 1=255
```

Auf ein echtes Netz senden, ausdrücklich freigegeben:

```sh
eos-dmx send --universe 1 --values 1=255 \
  --target 239.255.0.1 --allow-live
```

## KI-Regelkreis

Die KI steuert **nicht** blind DMX. Eos bleibt die Show-Engine (Cues,
Tracking, Paletten). Der Regelkreis ist:

1. **Absicht** — die KI formuliert eine Änderung („Front-Wash warm, 40 %“).
2. **Auflösen** — Patch + Showdatei liefern Kanäle, Typen und Adressen.
3. **Ausführen** — OSC-Befehl über KiraBridge (`EosSession`, eigener Nutzer).
4. **Prüfen** — `eos-dmx capture`/`diff` zeigt, welche DMX-Adressen sich
   tatsächlich geändert haben, und ob sie zum erwarteten Footprint passen.
5. **Bewerten** — Abweichung wird gemeldet, nicht stillschweigend als Erfolg
   verbucht.

Der wichtige Punkt: `/eos/out/active/chan` zeigt nur interne Live-Werte. Erst
die DMX-Beobachtung belegt, was wirklich am Ausgang ankommt.

## Live geprüft (2026-12-17)

Gegen ETCnomad 3.3.11.29 auf diesem Mac, Show `(untitled)`, keine gepatchten
Kanäle:

| Probe | Ergebnis |
|---|---|
| OSC-Verbindung TCP 3037, Nutzer 90 | bestätigt (`/eos/out/user = 90`) |
| `/eos/get/patch/count` | bestätigt: `0` |
| sACN-Multicast U1 neben laufender Eos | bestätigt: eigener Gruppen-Socket, Paket empfangen |
| sACN-Sender → Monitor (Multicast) | bestätigt: `001=255`, `002=128` |
| sACN-Sender → Monitor (Unicast `:15568`) | bestätigt: `001=42` |
| Art-Net-Sender → Monitor (`:6454`) | bestätigt: `001=10`, `002=20` |
| `capture` → `send` → `capture` → `diff` | bestätigt: `0 → 255`, `0 → 128` |
| `examples/verify_loop.py` | bestätigt: Footprint-Prüfung `True` |
| Testsuite | 36 Tests bestanden, Ruff und Format sauber |

Noch nicht live geprüft: das Parsen einer **gefüllten** Patch-Tabelle. Die
laufende Show hat 0 gepatchte Kanäle; der Parser ist gegen das dokumentierte
21-Argumente-Layout und gegen einen nachgebauten Eos-Server (inkl. geteilter
`/list`-Pakete) getestet. Sobald ein Fixture im Testshow gepatcht ist, genügt
`eos-dmx patch`.

## Grenzen

- **ETCnomad ohne Dongle gibt kein DMX aus.** Lokal prüfbar sind Patch,
  Programmieren, Abspielen und OSC-Rückmeldungen. Die physische Ausgabe
  braucht eine Konsole, ein Gadget II/III oder einen sACN-Knoten.
- **Ein Host kann nicht zwei Wildcard-Bindings auf UDP 5568 haben.** Darum
  bindet der Monitor je Universe auf die Multicast-Gruppe; das funktioniert
  neben einer laufenden Eos auf demselben Mac (live geprüft). Unicast-sACN
  geht über `--sacn-unicast-port` auf einem eigenen Port.
- **Kein sACN-Sync-Modus** und keine Priority-Merge-Logik. Der Monitor zeigt
  den letzten Packet-Zustand je Quelle/Universum, keine HTP/LTP-Verschmelzung.
- **Patch-Format:** Das Werkzeug folgt dem dokumentierten Eos-OSC-Layout
  (`/list/<offset>/<count>`, 21 Argumente inkl. Listenindex). Bei
  mehrteiligen Fixtures werden die Parts nachgelesen.

## Nächster Schritt: MCP-Integration

Der Werkzeugkasten ist bewusst eigenständig und ohne Abhängigkeiten. Für den
Produktivbetrieb wandern die Teile als MCP-Werkzeuge in den KiraBridge-Kern:

- `etc_dmx_monitor` — Universen lesen, Änderungen und Sequenzlücken melden
- `etc_dmx_capture` / `etc_dmx_diff` — Vorher/Nachher-Nachweis
- `etc_patch_read` — Patch-Tabelle für die KI-Auflösung
- `etc_dmx_send` — nur mit ausdrücklicher Freigabe und Loopback-Standard

Die Zuordnung DMX-Slot → Attribut (Intensität, Rot, Pan …) kommt aus der
Eos-Fixture-Bibliothek (`eos-showfile`). Sie ist für die Prüfung nützlich,
für die Steuerung selbst nicht nötig, weil Eos die Attributlogik bereits
kapselt.

## Quellen

- ANSI E1.11 (DMX512-A), ANSI E1.31 (sACN), Art-Net 4 — offene Standards
- ETC OSC Dictionary: <https://www.etcconnect.com/webdocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/OSC_Dictionary.htm>
- ETC OSC Get (Patch-Felder): <https://www.etcconnect.com/WebDocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/Using_OSC_with_Eos/OSC_Third-Party_Integration/OSC_Get.htm>
