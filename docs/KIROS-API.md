# KirOS-Fassade `kirabridge.kiros_api`

Zweck: einzige, schmale Importfläche für das Modul KirOS
(Spezifikation: KirOS `docs/SPEC.md`, Abschnitt 8, Punkt 1). Die Fassade enthält
keine eigene Logik, sondern re-exportiert nur die stabilen Bausteine:

- `OpenRouterAdapter` — OpenAI-kompatible Text-/Tool-Turns über OpenRouter; mit
  `tool_host=` führt derselbe Werkzeugkreis (Katalogprüfung, 16 Werkzeuge,
  Bytegrenzen, Zug-/Aufrufbudget, Kostenobergrenze) Werkzeuge im Prozess des
  Aufrufers aus, ohne Daemon und ohne MCP-Proxy
- `OPENROUTER_TOOL_MODELS` — Modelle, die Werkzeugaufrufe nutzen dürfen
- `keychain_credential`, `keychain_status`, `credential_status` — lokaler Keychain-Zugriff
- `opencode_credential` — OpenRouter-Eintrag aus OpenCode `auth.json` (gleiche Dateiprüfungen)
- `OPENROUTER_MEMORY_CREDENTIAL_SOURCE` — Quelle `memory` für `OpenRouterAdapter`
- `OPENROUTER_FREE_MODELS`, `OPENROUTER_PAID_MODELS` — verifizierte Modellsammenstellungen
- `OPENROUTER_DEEPSEEK_MAX_PRICE`, `OPENROUTER_DEFAULT_MODEL` — Preis-Obergrenze, Standardmodell
- `ACPClient` — ACP-v1-stdio-Client
- `record_completion` — Abschluss-Meldung mit Handoff

Stabilitätszusage: Nur die Namen in `__all__` sind die unterstützte Fläche.
**Aenderungen an diesen Namen brauchen einen Test aus KirOS-Sicht**
(`tests/test_kiros_api.py`); alles andere in KiraBridge ist intern.

Secret-Regel: `keychain_credential` und `opencode_credential` liefern ein Secret nur
im Speicher an den Aufrufer. Nie Schluesselwerte loggen, ausgeben oder persistieren.

Quelle `memory`: KirOS löst die Schlüsselkette (4AllPass, Keychain, OpenCode) selbst
auf und setzt in seiner Adapter-Konfiguration `openrouter_credential_source = "memory"`
und `openrouter_credential_provider` auf eine Funktion ohne Argumente, die den
Schlüssel liefert. Der Wert gelangt so weder in Argumente noch in die
Prozessumgebung noch in `repr()` der Konfiguration. Fehlt die Funktion oder liefert
sie keinen Text, bricht der Adapter mit `agent_auth` ab. Konfigurationsdateien
können diese Quelle nicht wählen.
