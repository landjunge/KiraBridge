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
- Belege für Apple Events gelten nur, wenn im selben Python genau der geprüfte Stand von
  KiraBridge App Adapters installiert ist. Sonst `unverified`. KiraBridge liefert die
  Bibliothek noch nicht mit.
- Der Import erteilt keine Rechte.

Noch nicht vorhanden: Ausführen der Kartenaktionen, signierte Kataloge (Sperrliste,
Rücknahme), Anzeige in der Oberfläche und Belege `mode: "kirabridge"`.
