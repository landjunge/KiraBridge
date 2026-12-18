# Eos DMX Toolkit — Abnahme 2026-12-18

Gegen ETCnomad 3.3.11.29, Modus `Offline` mit Augment3d (`Offline w/viz`), auf
diesem Mac. Nur lokale Teststrecke: keine echten Fixtures, keine physische
DMX-Ausgabe, keine Freigabe für Live-Netzwerkausgabe. Bestehende Shows wurden
nicht verändert; die Testshow ist eine frische, ungespeicherte `(untitled)`.

## Testaufbau

- Zwei virtuelle Scheinwerfer: Eos-Standardtyp `Generic Dimmer`, je ein
  DMX-Slot, Kanäle 1 und 2.
- Testuniversum **U100** (bewusst abseits von U1), Adressen 50689 und 50690.
- Eos: `OfflineOutputEnable=1`; sACN auf en0 (10.10.2.10) und Wi-Fi
  (172.20.10.6) aktiviert, Art-Net aus.
- Patch gesetzt über das Patch-Display (Nutzer 90): `[Address/Patch]` zweimal,
  dann `1 At 50689 Enter` und `2 At 50690 Enter`.

## 1. Patch-Auslesen: Soll und Ist

| Feld | Soll | Ist (`eos-dmx patch --expected-show "(untitled)"`) |
|---|---|---|
| Anzahl Records | 2 | 2 |
| Kanal 1 | Dimmer, Part 1 | `Dimmer`, Part 1 |
| Kanal 2 | Dimmer, Part 1 | `Dimmer`, Part 1 |
| Hersteller | Generic | `Generic` |
| Universe/Offset Kanal 1 | U100/001 | U100/001 |
| Universe/Offset Kanal 2 | U100/002 | U100/002 |
| Absolute Adresse K1/K2 | 50689 / 50690 | 50689 / 50690 |
| Footprint | 1 / 1 | 1 / 1 |
| Endadresse | 50689 / 50690 | 50689 / 50690 |
| Intensitätsadresse | 50689 / 50690 | 50689 / 50690 |
| Vollständig | ja | `complete: true` |

Der Reader liest außerdem UID, Label, Gel und die Textfelder. Ein zweiter
Durchlauf mit den ursprünglichen U1-Adressen (1/2) ergab ebenfalls die
erwarteten U1/001 und U1/002.

### Befund: `/eos/get/patch/count` zählt Records, nicht Kanäle

Beim Repatchen entstanden Parts. Eos meldete `/eos/get/patch/count = 4`
(2 Kanäle × 2 Parts) und später `6` (2 Kanäle × 3 Parts). Die erste Fassung
des Toolkits verglich den Count mit der Zahl **distinkter Kanäle** und meldete
fälschlich „patch incomplete“. Korrigiert: Der Count wird jetzt mit der Zahl
der gelesenen **Records** verglichen. Regressionstest:
`test_read_patch_end_to_end` mit 3 Records für 2 Kanäle.

### Bedienhinweise aus dem Live-Test

- `1 At 50689 Enter` auf einem bereits gepatchten Kanal legt **Part 2** an, es
  verschiebt die Adresse nicht. Zum sauberen Neupatch zuerst `Delete 1 Enter`
  und die Bestätigung mit der **Taste** `/eos/key/Enter` (nicht als
  Kommandotext `Enter`).
- `1 Unpatch Enter` fordert ebenfalls eine Bestätigung an.
- `/eos/chan/1=50` und `/eos/chan/1` mit Float-Argument änderten den Pegel im
  Test nicht. Der dokumentierte Kommandoweg `Chan 1 At 50 Enter` im
  Live-Display funktioniert und wurde verwendet.

## 2. Dunkel → 50 Prozent: gemessene DMX-Werte

Ablauf: beide Kanäle auf 0, dann auf 50, dann zurück auf 0. Passiv mitgehört
mit `DmxMonitor` auf U100, Interface en0. Kein Sender des Toolkits während der
Eos-Messung.

| Messung | Quelle | Transport | DMX U100/001 | DMX U100/002 |
|---|---|---|---|---|
| Eos, dunkel | `Mac` (Eos) | sACN-Multicast 239.255.0.100:5568 | 0 | 0 |
| Eos, 50 % | `Mac` (Eos) | sACN-Multicast 239.255.0.100:5568 | **128** | **128** |
| Toolkit-Testsignal | `eos-dmx-test` | sACN-Unicast 127.0.0.1:15568 | **128** | **128** |

Die beiden Signale sind eindeutig unterscheidbar:

- **Eos-Signal:** Source-Name `Mac`, Multicast-Gruppe U100, Port 5568,
  Priorität 1, fortlaufende Sequenz.
- **Toolkit-Signal:** Source-Name `eos-dmx-test`, nur Loopback-Unicast auf
  Port 15568. Es belegt die Messkette, **nicht** die Eos-Ausgabe.

Ergebnis: 50 % entsprechen bei diesem Dimmer **DMX 128**. Eos offline liefert
also einen messbaren Ausgang; die frühere Annahme „ohne Dongle kein DMX“ gilt
für diese Konfiguration nicht.

### Sicherheitsbefund

Eos sendet die sACN-Ströme auf den aktivierten NICs (en0 und Wi-Fi). Vor dem
Umbau auf U100 war U1 mit den versehentlich gesetzten Pegeln 10 %/20 %
(26/51) aktiv. Das ist ein echter Netzwerkausgang, kein reiner Loopback. Für
die Abnahme wurde deshalb auf das eigene Testuniversum U100 gewechselt; der
Toolkit-Sender blieb ausschließlich auf Loopback-Unicast. Vor einem Einsatz
auf einer Produktionsnetwork müssen die Eos-NICs bzw. die sACN-Ausgabe
kontrolliert werden.

## 3. MCP-Einbindung

Neu im ETC-Modul (`src/kirabridge/etc_control.py`) und im Gateway
(`src/kirabridge/mcp_gateway/server.py`):

| Tool | Art | Permission |
|---|---|---|
| `etc_patch_read` | liest Patch-Records inkl. Universe/Offset/Footprint | `bridge.health` |
| `etc_dmx_monitor` | passives sACN/Art-Net-Mithören für ein kurzes Fenster | `bridge.health` |
| `etc_dmx_diff` | vergleicht zwei Captures, listet jede geänderte Adresse | `bridge.health` |

Keines der Tools sendet DMX. Der Monitor bindet Multicast-Gruppen bzw. einen
separaten Unicast-Port und schreibt nur den empfangenen Zustand.

### Nachweis über eine echte MCP-Verbindung

Ein Test-Gateway aus dem Feature-Branch wurde über den MCP-stdio-Transport
gestartet, mit einer isolierten minimalen Config (eigener `data_dir`, Port
18765, Principal `local`, nur `bridge.health`). Die laufende produktive
KiraBridge-Instanz wurde nicht verändert.

`tools/list` lieferte unter anderem:

```
etc_dmx_diff, etc_dmx_monitor, etc_patch_read,
etc_list_records, etc_play_cue, ...
```

Aufrufe über dieselbe MCP-Session:

| Aufruf | Ergebnis |
|---|---|
| `etc_patch_read` mit `expected_show="(untitled)"` | `verified: true`, 2 Records, U100/001 und U100/002, Adressen 50689/50690 |
| `etc_dmx_monitor` U100, dunkel | Eos `Mac`, U100/001=0, U100/002=0 |
| `etc_dmx_monitor` U100, 50 % | Eos `Mac`, U100/001=128, U100/002=128 |
| `etc_dmx_diff` dunkel → 50 % | 2 Änderungen: Adresse 1 `0→128`, Adresse 2 `0→128` |

### Konkreter Blocker für die laufende Installation

Die aktuell laufende KiraBridge-Instanz (`0.8.0rc91`) lädt ihren eigenen
Release-Checkout; sie kennt die neuen Tools erst nach einem neuen Build. Ein
Start mit der vorhandenen Produktions-Config aus dem Release-Branch scheitert
zusätzlich an einer Versionsdifferenz:

```
visible_handoffs.native_codex.protocol_version = "0.178.0"
erwartet: 0.169.x | 0.171.0 | 0.172.0 | 0.173.0 | 0.177.4
```

Deshalb wurde für den Nachweis ein isolierter Test-Gateway verwendet. Kein
Merge, keine produktive Installation, kein Live-DMX.

### Offener Packaging-Punkt

Der Lazy-Import findet `tools/eos-dmx/src` nur im Quellbaum. Für einen
Release muss das Toolkit als eigenes Paket mitinstalliert oder nach
`src/kirabridge/etc_dmx/` übernommen werden; sonst schlägt
`etc_patch_read`/`etc_dmx_monitor` in der installierten App mit
`eos-dmx toolkit is not installed` fehl. Das ist vor dem nächsten Build zu
entscheiden.
