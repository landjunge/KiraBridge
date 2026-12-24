# App-Karten (Import aus KiraBridge App Atlas)

```sh
kirabridge appcards import PFAD.kbcard [WEITERE.kbcard …]
kirabridge appcards list
```

Format und Vertrag (`kb-appcard/1`) gehören dem eigenständigen Werkzeug KiraBridge App Atlas.

- Pakete werden nur im Speicher gelesen und vollständig geprüft. Unbekannte Felder, fremde
  Einträge und falsche Beleg-Prüfsummen führen zur Ablehnung.
- Ablage: `<KiraBridge-Datenordner>/appcards/<plattform>/<karte>/<version>.kbcard`. Dieselbe
  Version nimmt keinen anderen Inhalt an.
- Der Status wird bei jedem Aufruf aus Belegen und Rechnerdaten berechnet, nie aus dem Paket
  übernommen. Ein Direktimport ist nie vertrauenswürdig: höchstens `reported`.
- Belege für Apple Events gelten nur mit genau dem geprüften Stand von KiraBridge App
  Adapters (siehe unten). Sonst `unverified`.
- Der Import erteilt keine Rechte.

## Ausführen

In der Mac-App unter **Werkzeuge → App-Karten**, in der Konsole unter **App-Karten**, oder als Auftrag (auch für Kira über `action_request`):

```json
{"operation": "appcard.run", "arguments": {"card_id": "macos.com.apple.finder",
 "action_id": "get.file.name", "params": {"object": "/Users/ich/Ordner/datei.txt"}}}
```

- Recht: `accessibility.action`, Freigaben wie bei jedem Auftrag.
- Finder-Objekte und Dateipfade müssen absolute Pfade in den erlaubten Wurzeln sein.
  Versteckte Systempfade wie `/private/tmp` findet der Finder nicht.
- Andere App-Objekte (z. B. Notizen) werden über ihre **Objekt-ID** angesprochen, nicht über
  den Namen. `script.make.note` liefert die ID der neuen Notiz. Eine gelöschte Notiz liegt in
  „Zuletzt gelöscht“; ihre ID existiert dort weiter.
- Der Kartenstatus steht im Ergebnis (`card_status`). Er sperrt nichts: Auch eine Karte
  ohne passenden Beleg läuft, wenn das Recht dafür da ist.
- Unklarer Ausgang bleibt `unknown` und wird nicht wiederholt.
- Ausgeführt werden nur `apple_event`-Routen, und nur mit KiraBridge App Adapters: im selben
  Python installiert oder als Ordner `kirabridge_app_adapters` unter
  `<KiraBridge-Datenordner>/appcards/adapters/`. KiraBridge liefert die Bibliothek nicht mit.
- macOS fragt je App nach der Freigabe „Automation“.
- Die Bibliotheksfassung muss zu den Belegen passen: Die Karten unten gelten nur mit
  **v0.1.0** (`712f44c`). Eine andere Fassung setzt alle Aktionen auf `unverified`.

Noch nicht vorhanden: signierte Kataloge (Community, Sperrliste, Rücknahme), andere
Routenarten und Belege `mode: "kirabridge"`.

## Importierter Stand 24.12.2026

Aus App Atlas `6c0ef66`, geprüft mit App Adapters v0.1.0 (`712f44c`), macOS x86_64, Deutsch.

| Karte | App-Stand | Aktionen | SHA-256 |
|---|---|---|---|
| `macos.com.apple.finder` 1 | Finder 15.5 (1732.6.4.1) | 33 | `8958c6575ebe048a5548d997bf26bf5641c0c45d0a632df4f79f5cbf93f47baa` |
| `macos.com.apple.notes` 1 | Notizen 4.12.7 (2998.63.0.1) | 20 | `fa94890b73489f3bab8433049b956918ea30bb0e6f82882b2e8769341dfd41a8` |

Mit diesem Adapterstand im Python-Pfad stehen alle 53 Aktionen auf `reported` (unsigniert).
Die Schreibaktionen für Notizen sind nur durch erneutes Lesen in Notizen geprüft.
