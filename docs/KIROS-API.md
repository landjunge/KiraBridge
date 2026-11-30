# KirOS-Fassade `kirabridge.kiros_api`

Zweck: einzige, schmale Importfläche für das Modul KirOS. KirOS ist der Terminal-Chat
der Familie; Agenten, Werkzeuge und Freigaben bleiben in KiraBridge, Budgets und
Limits gehören zu TollGate. Die Fassade enthält keine eigene Logik, sondern
re-exportiert nur, was der Chat braucht:

- `OpenRouterAdapter` — OpenAI-kompatible Text-Turns über OpenRouter (bis KirOS das
  TollGate-Gateway nutzt)
- `keychain_credential`, `keychain_status`, `credential_status` — lokaler Keychain-Zugriff
- `opencode_credential` — OpenRouter-Eintrag aus OpenCode `auth.json` (gleiche Dateiprüfungen)
- `OPENROUTER_MEMORY_CREDENTIAL_SOURCE` — Quelle `memory` für `OpenRouterAdapter`
- `OPENROUTER_FREE_MODELS`, `OPENROUTER_PAID_MODELS`, `OPENROUTER_DEFAULT_MODEL` —
  freigegebene Modelle und Standardmodell
- `load_bridge_config`, `local_peer`, `MCPClientPool` — derselbe Weg zum MCP-Server des
  lokalen Daemons, den `kirabridge team` nutzt (Teamkanal, alle freigegebenen
  MCP-Werkzeuge); das Prinzipal-Token bleibt im Peer

Stabilitätszusage: Nur die Namen in `__all__` sind die unterstützte Fläche.
**Änderungen an diesen Namen brauchen einen Test aus KirOS-Sicht**
(`tests/test_kiros_api.py`); alles andere in KiraBridge ist intern.

Secret-Regel: `keychain_credential` und `opencode_credential` liefern ein Secret nur
im Speicher an den Aufrufer. Nie Schlüsselwerte loggen, ausgeben oder persistieren.

Quelle `memory`: KirOS löst die Schlüsselkette (4AllPass, Keychain, OpenCode) selbst
auf und setzt in seiner Adapter-Konfiguration `openrouter_credential_source = "memory"`
und `openrouter_credential_provider` auf eine Funktion ohne Argumente, die den
Schlüssel liefert. Der Wert gelangt so weder in Argumente noch in die
Prozessumgebung noch in `repr()` der Konfiguration. Fehlt die Funktion oder liefert
sie keinen Text, bricht der Adapter mit `agent_auth` ab. Konfigurationsdateien
können diese Quelle nicht wählen.

Ein OpenRouter-Agent in KiraBridge ist die Art `openrouter_api`
([docs/providers/OPENROUTER.md](providers/OPENROUTER.md)); eine eigene Agentenart
`kiros` gibt es nicht mehr.
