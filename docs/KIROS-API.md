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

## CLI-Aufträge und API-Profile

Im interaktiven Chat zeigt `/api` die verfügbaren API-Profile des angemeldeten
Prinzipals. `/api PROFIL` wechselt das Profil für folgende Nachrichten. Der
bisherige Gesprächsverlauf geht in den nächsten Auftrag ein. `--api PROFIL`
wählt den Zugang beim Start. Der KirOS-Chat unterstützt Text über konfigurierte
OpenRouter- und Groq-Profile. Mit `/chain` laufen mehrere ausdrücklich gewählte
API-Schritte nacheinander. Antworten der fertigen Schritte stehen den folgenden
Schritten als Gesprächskontext zur Verfügung.

Mit `--order-id ID --principal NAME` führt KirOS einen einzelnen Auftrag aus und
liefert ein JSON-Ergebnis mit KiraBridge-Auftrags-ID und Zustand.
`--instructions-file DATEI` übernimmt eine gespeicherte UTF-8-Anweisung. Ein
benanntes Profil wie `--order-profile hausmeister` liest die hinterlegte
Anweisung und die ausdrücklich konfigurierten Operationen aus der KirOS-Konfiguration.
`--allow-tool` gibt einzeln eine bereits für das Profil verfügbare Operation frei. Der
gleiche Auftrag behält dieselbe Auftrags-ID.

Für mehrere Schlüssel beim selben Anbieter können Administratoren mehrere
OpenRouter-Agentenprofile anlegen. Jedes Profil nennt seine eigenen
`openrouter_credential_routes` für die überprüften kostenlosen Modelle.
Der Prinzipal muss für das jeweilige Profil berechtigt sein. Ein benannter
Schlüsselzugang erfordert eine authentifizierte KiraBridge-Sitzung, wie sie
KirOS beim sichtbaren Start erhält. In Chatverlauf und Auftrag steht nur der
Profilname. Schlüssel kommen zur Laufzeit aus dem konfigurierten lokalen
Speicher.

Beispiel für einen bestehenden Agenteneintrag mit einer ausdrücklich erlaubten
Ersatzquelle bei einem nicht verfügbaren Primärschlüssel.

```toml
[agents.openrouter-project.openrouter_credential_routes."particle-ai/particle-1:free"]
sources = [
  { reference = "env:OPENROUTER_API_KEY_PROJECT", fallback_on = ["unavailable"] },
  { reference = "env:OPENROUTER_API_KEY_PROJECT_FALLBACK" },
]
```

### MP3-Ausgabe

Ein OpenRouter-Profil kann zusätzlich ein geprüftes kostenloses Sprachmodell anbieten.

```toml
[agents.openrouter-speech]
kind = "openrouter_api"
openrouter_speech_model = "fish-audio/s3-pro:free"
```

Der KiraBridge-Prinzipal benötigt die Freigabe für diese Agenten-ID. Ein Auftrag mit
`output = "speech"` verwendet das konfigurierte Modell und verarbeitet den Prompt als
reinen Sprechtext. Bei benannten Schlüsselquellen muss eine Route für genau dieses
Sprachmodell konfiguriert sein. Die Antwort enthält MP3-Audio, Länge und SHA-256 im
bestehenden Auftragsresultat. KirOS prüft Länge und Prüfsumme beim Schreiben der MP3-Datei.
[OpenRouter-Sprachmodell](https://openrouter.ai/fish-audio/s3-pro:free)
