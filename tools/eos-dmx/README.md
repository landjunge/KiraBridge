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
eos-dmx patch --expected-show "(untitled)"   # Show-Guard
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

## Live geprüft (2026-12-18)

Gegen ETCnomad 3.3.11.29 auf diesem Mac. Abnahme: frische `(untitled)`-Show,
zwei `Generic Dimmer` auf U100/001 und U100/002 (Adressen 50689/50690), keine
echten Fixtures, kein Live-DMX vom Toolkit. Vollständige Soll/Ist-Tabelle:
`docs/ETC-DMX-ACCEPTANCE-20261218.md` im KiraBridge-Repo.

| Probe | Ergebnis |
|---|---|
| OSC-Verbindung TCP 3037, Nutzer 90 | bestätigt (`/eos/out/user = 90`) |
| Patch-Auslesen (2 Records) | bestätigt: `Dimmer`/`Generic`, U100/001-002, Adressen 50689/50690, Footprint 1, `complete: true` |
| Show-Guard `--expected-show` | bestätigt: falsche Show wird abgewiesen |
| Eos-Ausgang dunkel | bestätigt: Source `Mac`, U100, DMX 0/0 |
| Eos-Ausgang 50 % | bestätigt: Source `Mac`, U100, DMX **128/128** |
| Toolkit-Signal | bestätigt: Source `eos-dmx-test`, Loopback-Unicast `:15568`, 128/128 |
| `capture` → `send` → `capture` → `diff` | bestätigt: `0 → 128` je Adresse |
| `examples/verify_loop.py` | bestätigt: Footprint-Prüfung `True` |
| Testsuite | 37 Tests bestanden, Ruff und Format sauber |

Wichtiger Befund: **`/eos/get/patch/count` zählt Patch-Records inklusive
Parts, nicht distinkte Kanäle.** Beim Repatchen entstanden Parts (Count 4/6
bei 2 Kanälen); die Vollständigkeitsprüfung vergleicht jetzt Records mit dem
Count. Ein weiterer Live-Befund: `1 At <adresse>` legt auf einem bereits
gepatchten Kanal einen Part an; sauberes Neupatchen braucht vorher `Delete`
und die Bestätigung mit der **Taste** `/eos/key/Enter`.

## Grenzen

- **Eos offline kann DMX aussenden.** Mit `OfflineOutputEnable=1` und
  aktiviertem sACN sendet ETCnomad auf den konfigurierten NICs (im Test en0
  und Wi-Fi). Das ist ein echter Netzwerkausgang; die Abnahme wechselte
  deshalb auf das eigene Testuniversum U100. Vor Produktivbetrieb müssen
  NICs/sACN-Ausgabe kontrolliert werden. Physische Fixtures wurden nicht
  abgenommen.
- **Ein Host kann nicht zwei Wildcard-Bindings auf UDP 5568 haben.** Darum
  bindet der Monitor je Universe auf die Multicast-Gruppe; das funktioniert
  neben einer laufenden Eos auf demselben Mac (live geprüft). Unicast-sACN
  geht über `--sacn-unicast-port` auf einem eigenen Port.
- **Kein sACN-Sync-Modus** und keine Priority-Merge-Logik. Der Monitor zeigt
  den letzten Packet-Zustand je Quelle/Universum, keine HTP/LTP-Verschmelzung.
- **Patch-Format:** Das Werkzeug folgt dem dokumentierten Eos-OSC-Layout
  (`/list/<offset>/<count>`, 21 Argumente inkl. Listenindex). Bei
  mehrteiligen Fixtures werden die Parts nachgelesen; der Count umfasst sie.

## MCP-Integration

Die drei lesenden Werkzeuge sind im KiraBridge-ETC-Modul registriert und über
einen MCP-stdio-Test-Gateway abgenommen:

| Tool | Aufgabe |
|---|---|
| `etc_patch_read` | Patch-Records inkl. Universe, Offset und Footprint lesen |
| `etc_dmx_monitor` | sACN/Art-Net passiv für ein kurzes Fenster mithören |
| `etc_dmx_diff` | zwei Captures vergleichen, jede geänderte Adresse melden |

Nachweis: `tools/list` zeigte alle drei; `etc_patch_read` las die zwei
Dimmer, `etc_dmx_monitor` capturete 0/0 und 128/128, `etc_dmx_diff` meldete
`0→128` auf U100/001 und U100/002. Kein Tool sendet DMX.

**Blocker für die laufende Installation:** Die aktuelle KiraBridge-Version
`0.8.0rc91` lädt ihren eigenen Release-Checkout und kennt die Tools erst nach
einem neuen Build. Der Test-Gateway nutzt eine isolierte Config; die
vorhandene Produktions-Config des Release-Branches scheitert derzeit an
`visible_handoffs.native_codex.protocol_version = "0.178.0"`.

Die Zuordnung DMX-Slot → Attribut (Intensität, Rot, Pan …) kommt aus der
Eos-Fixture-Bibliothek (`eos-showfile`). Sie ist für die Prüfung nützlich,
für die Steuerung selbst nicht nötig, weil Eos die Attributlogik bereits
kapselt.

## Quellen

- ANSI E1.11 (DMX512-A), ANSI E1.31 (sACN), Art-Net 4 — offene Standards
- ETC OSC Dictionary: <https://www.etcconnect.com/webdocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/OSC_Dictionary.htm>
- ETC OSC Get (Patch-Felder): <https://www.etcconnect.com/WebDocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/Using_OSC_with_Eos/OSC_Third-Party_Integration/OSC_Get.htm>
