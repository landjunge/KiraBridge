# KirOS-Fassade `kirabridge.kiros_api`

KirOS ist der Terminal-Chat der Werkzeugfamilie. Jeder Chat-Zug ist ein
KiraBridge-Auftrag `agent.execute` für einen konfigurierten Agenten (Standard
`openrouter`); KiraBridge bringt Agenten, Schlüssel, Modelle, Werkzeuge, Freigaben
und die TollGate-Budgetprüfung mit. KirOS braucht dafür nur den Weg zum MCP-Server
des lokalen Daemons, den auch `kirabridge team` nutzt:

- `load_bridge_config` — lädt die KiraBridge-Konfiguration
- `local_peer` — der angemeldete Peer für einen Prinzipal; das Token bleibt im Peer
- `MCPClientPool` — die MCP-Verbindung zu `task_request`, `task_get`,
  `agent_inventory` und dem Teamkanal
- `codex_verified_answer` — KiraBridges Nachweis eines beendeten Codex-app-server-Turns
  (genau eine Nutzernachricht mit exakt dem Text, genau eine Abschlussantwort); der
  Codex-Sitzungs-Host von KirOS nutzt ihn statt einer zweiten Umsetzung
- `team_role_profiles(config=None, *, product=None)` — liefert die zentralen
  Rollenspezifikationen. KirOS verwendet für neue Teammitglieder Profile mit
  `scope="team"` und `team_selectable=true`. Aufrufe ohne Konfiguration liefern
  die gemeinsamen Basisprofile. Der separate MCP-Aufruf `team_role_profiles`
  liest zusätzlich die zur authentifizierten Identität gehörenden Zuordnungen.
  [Rollenvertrag](ROLE-PROFILES.md)

Stabilitätszusage: Nur die Namen in `__all__` sind die unterstützte Fläche.
**Änderungen an diesen Namen brauchen einen Test aus KirOS-Sicht**
(`tests/test_kiros_api.py`); alles andere in KiraBridge ist intern. Anbieter-,
Schlüssel- oder Agentenbausteine exportiert die Fassade nicht.

Ein OpenRouter-Agent in KiraBridge ist die Art `openrouter_api`
([docs/providers/OPENROUTER.md](providers/OPENROUTER.md)).
