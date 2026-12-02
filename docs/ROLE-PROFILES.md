# Zentrale Rollenprofile

KiraBridge definiert die fachlichen Rollen unabhängig von Modell, Anbieter und
CLI. Koordinator und Worker sind für die Teamzusammenstellung vorgesehen.
Reviewer und Beobachter bleiben in der bestehenden Teamverwaltung verfügbar.
Der Hausmeister ist produktübergreifend und hat den Geltungsbereich `global`.
Sein Profil startet keine Prüfung und ändert keinen Dienstzustand.

## Fachliche Erweiterung je Produkt

Die gemeinsame Definition enthält Aufgaben, Berechtigungsanforderungen,
Werkzeugreferenzen und Kommunikationsregeln. In `config.toml` kann der Betreiber
für ein Produkt die Referenzen ergänzen.

```toml
[roles.products.threaddesk.worker]
tasks = ["check_index"]
permissions = ["workspace.read"]
tools = ["td_search_threads"]
communication = ["cite_original"]
```

`threaddesk` und `worker` sind hier Produkt- und Rollenkennung. Die vier Listen
enthalten fachliche Referenzen und werden mit dem Basisprofil zusammengeführt.
Für ein anderes Produkt gilt dessen eigener Abschnitt. Der Abschnitt kann den
Rollengeltungsbereich und die Teamzuordnung nicht ändern. Er erteilt keine
Berechtigung. Wirksame Zugriffe laufen weiterhin über den bestehenden Principal,
seine Fähigkeiten, die autorisierte Teamzuordnung und das konkrete Task-/MCP-Grant.
Die bisherige Speicherung von Teamrollen, Aufgaben und Koordinatorwechseln bleibt
die maßgebliche Datenquelle.

## Agenten und Sitzungen

- `kirabridge team roles [TEAM_ID] --product threaddesk` und das lesende MCP-Tool
  `team_role_profiles` liefern Katalogversion `1`, Profile und vorhandene eigene
  Zuordnungen. Sie verlangen `team.read`. Für eine Teamzuordnung ist die aktive
  Mitgliedschaft des anfragenden Principals erforderlich.
- `membership_role` beschreibt die vorhandene Teamrolle. `caller_session_id`
  wird ausschließlich aus dem vorhandenen authentifizierten Sitzungskanal
  bestimmt. `managed_session` gibt einen separat gespeicherten Zuordnungsbeleg
  des bestehenden Team-Managers zurück. Eine Mitgliedschaft beweist keine aktive
  Sitzung. Koordinatorwechsel verwenden weiterhin den beleggebundenen Handoff.
- Eine optionale Betreiberzuordnung `[roles.housekeeper]` mit `principal` und
  `session_id` referenziert genau eine bereits ausgestellte Sitzung. Der
  Rücklesewert erscheint erst nach Authentifizierung beider Werte. Eine
  beendete Sitzung oder eine Geschwistersitzung kann diese Zuordnung nicht
  übernehmen. Die Zuordnung führt keine Aufgabe aus und verleiht keine Rechte.
- Teamkommunikation und Quittungen laufen weiterhin über die vorhandenen
  KiraBridge-Teamwerkzeuge. Profilreferenzen verändern keine Zustellung,
  Wiederholung oder Quittierungslogik.

KirOS bezieht die Teamrollenauswahl über
`kirabridge.kiros_api.team_role_profiles(product="kiros")`.
Mit `kiros host member roles --bridge-config PFAD --json` liest KirOS auch die
produktspezifischen Ergänzungen aus der angegebenen Betreiberkonfiguration.
Ohne diese Datei zeigt KirOS die Basisprofile.
Das Ergebnis enthält `id`, `scope`, `team_selectable`, `product`, `tasks`,
`permissions`, `tools` und `communication`. Die gespeicherten Rollen-IDs eines
bestehenden KirOS-Workspaces bleiben stabil.
