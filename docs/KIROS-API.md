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
OpenRouter- und Groq-Profile.

Mit `--order-id ID --principal NAME` führt KirOS einen einzelnen Auftrag aus und
liefert ein JSON-Ergebnis mit KiraBridge-Auftrags-ID und Zustand.
`--instructions-file DATEI` übernimmt eine gespeicherte UTF-8-Anweisung.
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

An account-bound OpenRouter task may request `pause_on_budget: true` in its
agent arguments. A confirmed pre-dispatch budget or admission denial then
publishes `evidence.event = tollgate_budget_paused` and an opaque
`evidence.pause_id` while the original task keeps its existing deadline.
`task_resume_budget(task_id, pause_id)` requires the original authenticated
session and consumes the pause once. It releases the live adapter to request
a fresh TollGate reservation for the same unsent call. This does not grant
budget or confirm dispatch, and a service restart or expiry ends the pause.

For a named OpenRouter worker profile, `agent_inventory` lists selectable
models only for the authenticated active session's saved access. A missing
or changed session, a stale pricing snapshot or a conflicting price class
leaves no selectable entry for the affected models. The inventory never
returns the credential reference.

The owned-terminal frame inspector accepts a read-only
`observe_model_menu: "true"` request for Codex. A recognized visible picker
returns only its display labels and the one-based highlighted and current
row numbers. The receipt carries no provider ID, price, or permission to
send a selection key. Duplicate labels, busy output and incomplete menus
return an unconfirmed result.

The Codex `member-models` response can include `native_model_labels`, a
mapping from unique exact display labels in the local Codex model cache to
model IDs that the compatible TollGate catalogue prices. The mapping is
omitted for duplicate labels or IDs, hidden models and unpriced entries.
A matching label alone carries no permission or proof of a model change.

`kiros_codex_model_status(pane_id, expected_pid)` reads the current picker
in a KirOS-owned Codex terminal without changing focus. It requires the
existing Codex inspection and terminal read grants. The response includes
the session generation, priced matched rows and the confirmed current
model when it can be matched. Terminal text, descriptions and unmatched
labels are omitted. The call performs no selection.
Pass `expected_generation` and `expected_model` together to compare
against a previous observation of the same process. Only Codex's
current marker can confirm a match. Moving the highlight never confirms
a change. After a session-only change closes the picker, the same read
can observe the current model and effort below a verified idle composer.
This is a readback without a selection cursor. Workspace paths and
historical footer text are excluded.

Use the returned `selection_cursor` with an approved `session.input`
task and `intent = codex_model` to confirm exactly one already highlighted
free Codex model. The task must include the same pane, PID and agent PID,
`key = enter`, and the exact TollGate model ID in `expected_model`. KiraBridge
rechecks the zero price and model label. The native PTY writes Enter only
while the cursor and highlighted row still match. The input receipt does
not confirm the model changed. Use the same-generation model read to check
the result. Paid external models have no reservation-backed selection path.
The model read includes `highlighted_row`. The same intent accepts `up`
or `down` with `submit = false` for one adjacent row. Its model must match
`expected_model` and still have a confirmed zero price. A movement receipt
does not confirm a model change. Read fresh output before sending another
key. KirOS refuses a repeat while the renderer still shows the previous
output revision.
When Codex opens its model-specific reasoning dialog, the status can
return `reasoning_selection_required` and the priced `pending_model`
for the same session and generation. For a known highlighted effort on
a free model with the observed `s session` footer, the response includes
`session_effort` and a fresh `selection_cursor`. Use the same approved
`session.input` intent with `key = session`, `submit = false` and
`expected_effort` to apply the selected effort for that session only.
KirOS checks the model, effort and footer again. The reasoning dialog's
`enter default` action is unavailable through this contract.

Codex 0.177.4 can show `↓` below the viewport. The match covers only the
visible numbered rows. The current model may be unknown when its marker
is outside that viewport.

`kiros_opencode_model_status(pane_id, expected_pid)` projects the current
and highlighted model from the OpenCode Zen picker in an owned KirOS
session. It returns only exact model IDs that match the known picker
labels and an independently priced zero-cost TollGate entry. The current
and highlighted IDs can be unknown independently. An OpenCode Go profile
does not inherit Zen choices.
When a visible highlight is confirmed, the same response provides a cursor
for an approved `session.input` with `intent = opencode_model`. An arrow
moves only to the exact adjacent priced row. Enter confirms only the exact
highlighted row. Follow up with the current Zen model read below the
idle composer. An owned OpenCode worker launched with a valid member ID
stores OpenCode state in a private directory for that member. The native
terminal requires this isolation before accepting model-selection keys.
