# Claude Code

Adapter `claude_code`, Schnittstellenversion `1`. Geprüfte lokale CLI:
Claude Code **2.1.236**. KiraBridge startet einen eigenen kurzlebigen Prozess;
vorhandene interaktive Claude-, Codex- oder Grok-Sitzungen werden nicht übernommen.

```toml
[agents.claude]
kind = "claude_code"
executable = "/usr/local/bin/claude"
api_key_env = "ANTHROPIC_API_KEY"
allow_local_tools = false
```

Die Identität muss zusätzlich in `principals.<zugang>.agents` freigegeben sein.
Ein Auftrag verwendet `agent.execute` mit `agent = "claude"`, `prompt`, einem
erlaubten `cwd` und einem Zeitlimit. `local_tools = true` wird vor Prozessstart
abgelehnt; dieser Adapter ist ausschließlich für Textantworten vorgesehen.

Der native `--safe-mode` erhält die native Anmeldung, lädt aber keine persönlichen
oder projektbezogenen Anpassungen. Zusätzlich setzt der Adapter leere
Einstellungsquellen, `disableAllHooks`, eine leere Werkzeugliste, `dontAsk`, eine
explizit leere strikte MCP-Konfiguration und deaktiviert Skills, Chrome sowie
Sitzungspersistenz. Er benutzt weder Berechtigungsumgehung noch `resume`.
Organisationsrichtlinien werden nicht umgangen. Die Umgebung enthält nur den
minimalen Terminalkontext, HOME und die ausdrücklich konfigurierte Schlüsselvariable.
Vorhandene Benutzereinstellungen werden nicht geändert. Prompttext wird als
rekonstruierbare JSON-Zeichenfolge über stdin übertragen; ein festes Präfix und
Unicode-Escapes für `@` verhindern Slash-/Dateiverweis-Vorverarbeitung.
Der angeforderte Arbeitsordner wird zuerst gegen die erlaubten Wurzeln geprüft;
der eigentliche Textturn läuft in einem eigenen leeren temporären Arbeitsordner.
Damit werden auch vor der Werkzeugprüfung keine Kontextdateien aus dem
angeforderten Repository eingelesen. Das ist keine behauptete Betriebssystem-Sandbox.

Ein Prozessstart oder `system/init` belegt keine Modellarbeit. Erst eine native
Assistentenantwort beziehungsweise das native erfolgreiche Resultat belegt Arbeit.
Erfolg erfordert `result/subtype=success`, `is_error=false`, eine konsistente
Sitzungs-ID und Exitcode 0. Fehlendes Resultat, Timeout, Beendigung, Sitzungswechsel oder
unerwartet aktivierte Werkzeuge führen zu unbekanntem Ausgang; kein blinder Retry.
Native Fehlertexte werden nicht in Fortschritts- oder Ergebnisnachweise kopiert.
Ausgabetext bleibt auf 64 KiB begrenzt. Ein erfolgreicher Modellturn bestätigt
keinen vollständigen Projektabschluss.

Am 19.10.2026 meldete der lesende lokale `claude auth status --json` ausdrücklich
**nicht angemeldet**. `ANTHROPIC_API_KEY` war nicht gesetzt. Das ist kein
funktionsfähiger Anbieterzugang und kein erfolgreicher echter Modelltest.
Login, Tarif oder Abrechnung müssen separat vorhanden sein; der Adapter bucht nichts.

Quellen, abgerufen am 19.10.2026:

- [Native Automatisierung und JSONL-Protokoll](https://code.claude.com/docs/en/headless)
- [CLI-Flags einschließlich Safe Mode, Werkzeugliste und MCP](https://code.claude.com/docs/en/cli-reference)
- [Einstellungsquellen und Richtlinien](https://code.claude.com/docs/en/settings)
- Lokale `claude --help`, `claude auth status --help` und strukturierter Authstatus.

Die aktuelle Online-Dokumentation enthält auch neuere Flags als die installierte
Version. Der Adapter verwendet ausschließlich lokal vorhandene Flags; insbesondere
kein neueres `--permission-prompts` und kein OAuth-deaktivierendes `--bare`.

## Claude ACP

`claude_acp` ist ein zusätzliches Textprofil für eine neue verwaltete ACP-v1-Sitzung.
KiraBridge verwendet den offiziellen Adapter `@agentclientprotocol/claude-agent-acp@0.113.0`.
Das Profil nutzt die vorhandene native Anmeldung des Dienstkontos. Es startet
keine Anmeldung und reicht keine API-Schlüssel durch. Der Adapter erzeugt für
jeden Auftrag einen eigenen Prozess und einen privaten Arbeitsordner nach der
Prüfung des erlaubten Auftragsordners. Tools, MCP-Server, Hooks und die
Sitzungspersistenz sind deaktiviert. Die Sitzung bestätigt Berechtigungsmodus
und optionales Modell vor dem Prompt. [Offizieller ACP-Adapter v0.113.0](https://github.com/agentclientprotocol/claude-agent-acp/releases/tag/v0.113.0)

`claude_acp` is an additional text profile for a fresh managed ACP v1 session.
KiraBridge uses the official adapter at version `0.113.0` and reuses the native
sign-in of the account running the service. Every task has a private working
directory and process. Tools, MCP servers, hooks, session persistence, login
operations, and API-key forwarding are disabled. The adapter confirms the
permission mode and the requested model before sending the prompt.

### Installation und Einrichtung / Installation and configuration

Use a versioned, user-owned directory outside the checkout and temporary storage,
for example `~/.local/share/kirabridge/providers/claude-agent-acp/0.113.0/`. For the
standalone distribution, use the platform archive from the pinned release,
verify its SHA-256 against the release asset digest, and keep its two executables
(`claude-agent-acp` and `claude`) together. The macOS Intel asset is
`claude-agent-acp-darwin-x64.zip` with SHA-256
`3ecfe12daa3171bc9a2dbdb07b616ac053e360aa548f69c61f051b8450d9078b`.
Check that `claude-agent-acp --version` returns `0.113.0`.
[Release binaries and provenance](https://github.com/agentclientprotocol/claude-agent-acp/releases/tag/v0.113.0)

For npm, use the same private version directory with Node.js 22 or later on the
service's configured search path. Save the exact `0.113.0` dependency and
`package-lock.json`, then use `npm ci --ignore-scripts --no-audit --no-fund` in
that directory for reproducible installs. Point the executable at the absolute
`node_modules/.bin/claude-agent-acp` path in that directory. Both distributions
provide their paired Claude CLI. Keep the version directory writable only by its
owner. There is no global package install or executable replacement.

```toml
[agents.claude_acp]
kind = "claude_acp"
executable = "/ABSOLUTE/USER/PROVIDER/PATH/claude-agent-acp/0.113.0/claude-agent-acp"
model = "haiku" # optional

[team.workers.claude_acp_worker]
agent = "claude_acp"
cwd = "/ABSOLUTE/AUTHORIZED/WORKDIR"
timeout = 60
execution_scope = "separate_managed_session"
```

Use an explicitly authorized worker identity with `claude_acp` in its existing
`agents` list, existing permission for `agent.execute` in sealed managed work,
and a `cwd` under its existing roots. Use the existing coordinator and
authorized team assignment. The worker example is for a distinct named identity
and does not require changing the existing `claude_code` profile, visible
execution policy, routing defaults, or any current team member. Verify
`claude auth status --json` under the same account before starting. The
text-only adapter rejects local tools and the adoption or resumption of an
interactive session.

On 2026-11-28, the pinned npm build on macOS Intel completed one sealed
KiraBridge Core task with the existing Claude.ai Pro sign-in, model option
`haiku`, one `session/prompt`, an exact synthetic marker and `end_turn`.
This documents the tested source and the isolated provider install.
