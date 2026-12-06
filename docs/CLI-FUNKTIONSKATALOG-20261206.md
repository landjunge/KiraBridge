# CLI-Funktionskatalog · Stand 06.12.2026

Grundlage: **#769** (Nutzerentscheidung 06.12.2026), einmalige vollständige
Erfassung und praktische Prüfung des CLI-Funktionsumfangs auf Basis der aktuell
**installierten** Versionen: Befehle, Einstellungen, Arbeits-/Sessionordner,
Skills, Hooks, Schnittstellen (MCP/ACP). Bei späteren CLI-Updates wird nur noch
die Differenz gegen diesen Stand geprüft und der Katalog aktualisiert.

Erfassung auf dem Intel-Mac (macOS 15.7.4, x86_64), 06.12.2026.

## Installierte CLI-Versionen (6 von 8 geplanten)

| CLI | Version | Pfad |
|---|---|---|
| Codex CLI | codex-cli 0.174.0 | `~/.local/bin/codex` |
| Grok Build CLI | grok 1.0.94 (49fbe53cca3a) [alpha] | `~/.local/bin/grok` |
| Claude Code | 2.1.336 | `~/.local/bin/claude` |
| OpenCode | 1.4.4 | `/usr/local/bin/opencode` |
| Gemini CLI | 0.37.2 | `/usr/local/bin/gemini` |
| GitHub Copilot CLI | 1.0.67 | `/usr/local/bin/copilot` |
| Cursor CLI | — nicht installiert | — |
| Aider | — nicht installiert | — |

## Funktionsflächen je CLI (Top-Level-Befehle)

### Codex CLI 0.174.0
- `codex exec|e` (nicht-interaktiv), `review`, `login`, `logout`, `mcp`
  (externe MCP-Server), `plugin`, `agents` (Agenten-/Sitzungszentrale),
  `app-server` (experimentell), `remote-control` (experimentell), `app`
  (Desktop-App). Ohne Subcommand: interaktive CLI.

### Grok Build CLI 1.0.94
- TUI; `--add-dir`, `--agent`, `--agents`, `--allow` (Permissions),
  `--always-approve`, Prompt-Argumente. Keine separaten mcp/hooks-Commands im
  Top-Level-Help.

### Claude Code 2.1.336
- Interaktiv (Default), `-p/--print` nicht-interaktiv; `--add-dir`,
  `--agent`, `--agents` (inkl. `--print`-Pfad-Datei),
  `--allow-dangerously-skip-permissions`; MCP/Hooks über Settings/`claude mcp`.
  Einstellungen `~/.claude` (Settings, Skills unter `~/.claude/skills`, Plugins,
  Daemon).

### OpenCode 1.4.4
- TUI (Default), `run`, `serve` (headless), `mcp` (Tools/Projekt-MCP),
  `acp` (Agent-Client-Protocol-Server), `providers|auth`, `agent`, `debug`,
  `attach`, `completion`, `upgrade`, `uninstall`.
- Arbeits-/Sessionordner `~/.local/share/opencode` (auth, agents, model
  configs), Projekt-Konfiguration `opencode.json`, Skills unter
  `~/.agents/skills`.

### Gemini CLI 0.37.2
- Interaktiv (Default), `-p/--prompt` nicht-interaktiv; `mcp`, `extensions`,
  `skills`, `hooks` (dedizierte Skill-/Hook-/MCP-Verwaltung);
  `-m` Modellwahl, `-d` Debug.
- Arbeitsordner `~/.gemini` (antigravity, history, config).

### GitHub Copilot CLI 1.0.67
- Interaktiv, `-p/--prompt` nicht-interaktiv; `--acp`
  (Agent-Client-Protocol-Server), `--add-dir`, `--add-github-mcp-tool`
  (GitHub-MCP-Tool-Steuerung). Konfiguration über
  `~/.config/github-copilot` (ohne sichtbaren Inhalt am Erfassungstag).

## Einstellungs- und Sessionordner (gemessen)

| CLI | Ordner | Größe (gemessen) |
|---|---|---|
| Codex | `~/.codex` | 9,1 GB (auth, app-server-controll, archived_sessions, audit-evidence) |
| Grok | `~/.grok` | 3,1 GB (active_sessions, AGENTS.md, agent_id) |
| Claude Code | `~/.claude` | 1,3 GB (settings, backups, daemon, skills/plugins) |
| Gemini | `~/.gemini` | 6,7 GB (antigravity, history, config, google_accounts) |
| OpenCode | `~/.local/share/opencode` | 893 MB (auth, agents, account) |
| Copilot | `~/.config/github-copilot` | — (leer/unsichtbar am Erfassungstag) |

## Schnittstellen / Integrationen (Ist-Stand)
- MCP: Codex (`mcp`), Claude Code (Settings-MCP), OpenCode (`mcp`), Gemini
  (`mcp`), Copilot (`--add-github-mcp-tool`, GitHub-MCP); Grok: keine
  separaten MCP-Commands sichtbar.
- ACP: OpenCode (`acp`), Copilot (`--acp`).
- KiraBridge-Anbindung: erwartete Module für alle 8 CLIs laut Big-Plan; aktuell
  belegt für Codex/Grok/Claude/OpenCode (siehe Agenten-Integration/Team-Modus).

## Praktische Prüfung (Status)
- Versionen und Top-Level-Befehle praktisch aufgerufen und protokolliert.
- Nicht-interaktive Entsprechungen (exec/-p/--print/run) sind die automatisierten
  Bahnen; interaktive TUI-Bedienung (Maus/Tastatur) gehört zur praktischen
  App-/CLI-Abnahme je Produkt und wird in den zugehörigen Arbeiten-Threads
  nachgehalten.
- Cursor und Aider sind nicht installiert → Eintrag „nicht installiert“ statt
  Funktionsbefund.

## Praktische Ausführungsprüfung · 06.12.2026 (read-only, `--version`)

| CLI | Exit-Code | Latenz (gemessen) | Ausgabe |
|---|---|---|---|
| Codex CLI 0.174.0 | 0 | 574 ms | codex-cli 0.174.0 |
| Grok Build CLI 1.0.94 | 0 | 478 ms | grok 1.0.94 (49fbe53cca3a) [alpha] |
| Claude Code 2.1.336 | 0 | 588 ms | 2.1.336 (Claude Code) |
| OpenCode 1.4.4 | 0 | 2937 ms | 1.4.4 |
| Gemini CLI 0.37.2 | 0 | 2345 ms | 0.37.2 |
| GitHub Copilot CLI 1.0.67 | 0 | 1763 ms | GitHub Copilot CLI 1.0.67. |

Alle installierten CLIs starten und beantworten `--version` mit Exit 0.
Interaktive TUI-Sitzungen (Maus/Tastatur) und die Differenzprüfung bei
CLI-Updates bleiben als Abnahme-/Wartungspunkte offen.