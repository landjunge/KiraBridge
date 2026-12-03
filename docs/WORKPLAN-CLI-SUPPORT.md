# Workplan Loop und lokale CLI-Profile

Bestand auf dem Betreiber-Mac am 3. Dezember 2026. „Registriert“ bezieht sich
auf den KiraBridge-Quellstand `c90d17b5`. Die CLI-Dateien wurden lokal
zugeordnet. Ein registrierter Auftragsadapter und eine lokale CLI-Datei belegen
allein noch keinen gebundenen Workplan-Eingabepfad.

| Profil | Lokaler Bestand und vorhandene Adapter | Abschluss, Bereitschaft und Eingabepfad |
| --- | --- | --- |
| Codex | Standalone-Pin 0.173.0. Eigene interaktive CLI und nativer App Server. | Workplan bindet den aktiven Root-Turn, liest dessen Abschluss und prüft auf demselben Host die direkte Eingabebereitschaft. Lokaler Workplan-Quellstand vorhanden. |
| Qwen Code | 0.28.6. Eigene interaktive CLI, sichtbarer Adapter und eigene ACP-Auftragsroute. | Native Submit- und Stop-Hooks tragen dieselbe Prompt-ID. Der nachgelagerte Idle-Hook, das native Transkript und der leere gebundene Composer tragen die einmalige sichtbare Eingabe. [Privater nativer Prüfbeleg](evidence/workplan-qwen-native-hooks-20261203.json) |
| Claude Code | 2.1.335. Eigene interaktive CLI, sichtbarer Adapter und registrierte Claude-Code-/ACP-Auftragsrouten. `local` ist für die sichtbare Zuordnung ein Claude-Alias. | Der integrierte Workplan gleicht die native Prompt-ID über Submit, Stop und Idle ab und prüft das Root-Transkript sowie den leeren Composer. Die sichtbare Paste-/Return-Abnahme ist offen. [Prüfbeleg](evidence/workplan-claude-native-hooks-20261203.json) |
| OpenCode | 1.4.4. Eigene interaktive CLI. Sichtbarer Adapter sowie getrennte CLI-, ACP-, HTTP-V1- und HTTP-V2-Auftragsrouten. | V1-SSE korreliert Benutzer-/Antwort-IDs und endgültigen Stop. Ein privates Plugin prüft die aktuelle native Route und den Composer synchron vor genau einem Aufruf der nativen Prompt-Ref. Der Einzelmodellpfad ist im Quellstand opt-in registriert. [Prüfbeleg](evidence/workplan-opencode-native-20261203.json) |
| Grok Build | 1.0.94 alpha. Eigene interaktive CLI und sichtbarer Adapter. Strukturierte CLI-, ACP- und API-Auftragsadapter sind registriert. | Das integrierte macOS-Intel-Profil akzeptiert die geprüfte [Binärdatei mit festem SHA-256](WORKPLAN-LOOP.md#grok-build-1094-alpha-auf-macos-intel). Es prüft die gebundene Prompt-ID, den nativen Turn-Abschluss im Transkript, das `idle_prompt`-Ereignis und den leeren Composer. Die sichtbare Paste-/Return-Abnahme ist offen. |
| Gemini CLI | Homebrew-Pin 0.37.2. Eigene interaktive CLI. `gemini_cli` verarbeitet strukturierte Ausgabe eines separaten `--prompt`-Auftrags. | Die öffentlichen BeforeAgent-/AfterAgent-Daten lassen die interne Prompt-ID weg. AfterAgent läuft innerhalb der Antwortverarbeitung. Der Notification-Hook meldet ToolPermission. Die optionale Systemmeldung zum Abschluss hat keine Prompt-ID oder Composer-Bestätigung und entfällt bei fokussiertem Terminal. Ein sichtbarer Gemini-Eingabeadapter fehlt. |
| GitHub Copilot CLI | Binary 1.0.67, lokaler Cask-Pfad `copilot-cli@prerelease/1.0.66-1`. Eigene interaktive CLI und registrierter `copilot_cli`-Auftragsadapter. | Die beobachteten JSON-Ereignisse `session.start`, `assistant.turn_end` und `session.idle` stammen aus dem separaten `--prompt`-Aufruf. Eine Bindung an den offenen interaktiven Composer und dessen exakten Eingabepfad fehlt. |
| Cursor CLI | Lokaler Pin `2026.08.11-e8db854`. `cursor-agent` und `agent` zeigen auf dasselbe Binary. | Die Modellmatrix führt Cursor. Für Workplan ist im geprüften Stand weder ein nativer Live-Abschlussleser noch ein gebundener Composer-Adapter registriert. |
| Aider | Im geprüften PATH kein Binary. In der Modellmatrix geführt. | Keine lokale Laufzeit oder registrierte Workplan-Eingabe belegt. |
| KirOS | 0.1.0. Lokaler `kiros`-Wrapper für die KiraBridge-Installation und sichtbarer KirOS-Adapter. KirOS hostet Sitzungen. | Der sichtbare Adapter erkennt den leeren REPL und verifiziert Eingaben. Die native Identität der laufenden Agentensitzung und ihres Turns fehlt an dieser Stelle. |
| App- und API-Routen | `grok_app`, `openrouter_api` und weitere App-/API- oder ACP-Auftragsprofile sind keine zusätzlichen lokalen CLIs. | Ihr Ergebnis gilt für den zugehörigen Auftrag oder die jeweilige App-Oberfläche. Ein Workplan für eine offene interaktive Sitzung braucht die Bindung an deren eigenen Provider- und Eingabekanal. |

Beim OpenCode-V1-Prompt schreibt der Server den Benutzerbeitrag vor dem
Aufruf von `ensureRunning`. Deshalb dient dieser HTTP-Pfad hier ausschließlich
zur Beobachtung. Das TUI-Plugin prüft `api.route.current`, den zugehörigen
fokussierten Prompt-Ref, Editorstatus, Entwurf und aktuelle Nachrichten-IDs im
selben Aufruf. Der sichtbare API-Vertrag liefert kein verlässliches Readback
des aktuell ausgewählten Modells. Die Fortsetzung setzt deshalb ein privates
Profil mit genau einem verfügbaren Anbieter und Modell ohne auswählbare
Variante voraus.

[OpenCode 1.4.4 Statusereignisse](https://raw.githubusercontent.com/anomalyco/opencode/v1.4.4/packages/opencode/src/session/status.ts)
[OpenCode 1.4.4 Promptpfad](https://raw.githubusercontent.com/anomalyco/opencode/v1.4.4/packages/opencode/src/session/prompt.ts)
[OpenCode 1.4.4 TUI-Pluginvertrag](https://raw.githubusercontent.com/anomalyco/opencode/v1.4.4/packages/plugin/src/tui.ts)
