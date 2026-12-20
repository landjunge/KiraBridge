# KiraBridge 0.8.0 RC91

Fixes macOS release activation when an existing LaunchAgent carries `PYTHONPATH` or another Python environment override. A pinned release service now imports from its own verified release package, while retaining unrelated service variables. This prevents a stale Logic extension overlay from shadowing the RC91 package and withholding the ETC MCP tools.

The source change is covered by the focused installer test `test_pinned_release_service_drops_ambient_python_overrides`.

## Live stand · Intel-Mac · 17.12.2026

RC91 is installed and running on the Intel Mac: version `0.8.0rc91`, source commit
`f2d6b5f026df7eae80959c58b4cbd43ada0606b7`, LaunchAgent `com.kirabridge.bridge`,
dispatcher PID `62037`. The current pointer, LaunchAgent program path and live process
all refer to the same RC91 release directory. KiraBridge health returned this same
version and source.

The installed ETC OSC module returned Eos `3.3.11.29`, show `kirabridgeetctest`, user
1. Read-only inventory returned 0 patched channels, 4 groups, 1 cue list and 9 cues;
Cue 22 metadata returned label `Full 100%`. Eos was visibly `Offline w/viz` with Cue 22
live. This verifies the installed OSC client and readback, not physical DMX output.

The active ChatGPT KiraBridge operation catalog does not expose `etc_*` actions, even
though `mcp_gateway/server.py` registers them and gateway tests cover their schemas and
permissions. A fresh query to the live RC91 operation catalog (`overview=true`) on
2026-12-17 returned no operation names matching `etc`, `eos`, `logic` or `midi`; the
active ChatGPT KiraBridge tool list likewise contains no dedicated Logic/Eos/MIDI
tools. End-to-end use through this connected MCP tool surface remains open. Generic
desktop tools are available, but are not a substitute for application-specific
readback and safe structured controls.

The RC91 source also contains Logic fix `40d14213`: repeated project-root reads send
only the exact Logic PID and start time; helper/worker tokens stay on element-scoped
reads. The regression test `tests/test_logic_window.py` passed (1 test), and the
installed RC91 `logic_control.py` is byte-identical to the integration source. This
fix addresses the prior `Invalid read query` failure before a Logic write. However,
the active connected KiraBridge operation catalog currently returns no names matching
`logic` or `midi`; end-to-end Logic control through this ChatGPT tool connection remains
open. The Logic fix itself is present and installed, but Kira cannot call its dedicated
Logic interface through the current connection.

CoreMIDI is not in the currently installed RC91 package (`coremidi.py`,
`midi_operations.py` and `mcp_gateway/midi_tools.py` are absent there). The feature
branch adds them on top of RC91 and is not yet rebuilt or installed.

## Source acceptance evidence · 17.12.2026

On the integration branch, the focused suite covering CoreMIDI, MIDI operations,
permissions, operations service, readiness, MCP registration, installer regression
and rollback behavior passed: **133 passed**. The Logic root-read regression passed:
**1 passed**. Ruff checks and formatting checks passed for the touched Python files;
`git diff --check` is clean. No RC91+CoreMIDI package has been built in this work
section, and no new package has been installed.

CoreMIDI was not sent to hardware. The controller's passive receive test remains
inconclusive because no bytes were observed and it was not confirmed that a control
was moved during that window. No Logic project was changed, saved, played or recorded.

## Connector discovery follow-up · 17.12.2026

The local FastMCP source registers ETC tools (`etc_status` at `server.py:1749`), Logic
tools (`logic_status` at `:1868`) and `midi_ports`/`midi_send` through
`register_midi_tools` (`:2131-2133`). The server's `current_tools()` returns its local
`server.list_tools()` catalog, filtering only native-operation availability. The
separate generic `operation_catalog()` selects from the bridge `INPUTS` table; it is
not the inventory of those direct FastMCP tools. This explains why a successful local
gateway test does not prove that the active ChatGPT tool connection exposes them.

The live ChatGPT KiraBridge connector's callable schemas still contain no dedicated
Logic/Eos/MIDI names. Its `read_tools` wrapper also lists a fixed read-only allowlist
that excludes those names. The KiraBridge plugin permission is already set to “Allow
all actions”; missing schemas are therefore not caused by a denied permission. A live
query of `midi.ports` and `midi.send` returned `invalid_arguments`, consistent with
those operations being absent from installed RC91 (the CoreMIDI branch is not installed).

OpenAI's current [MCP metadata refresh instructions](https://developers.openai.com/plugins/deploy/connect-chatgpt#refresh-metadata)
say to deploy/restart the MCP server, refresh the connection in ChatGPT Plugins,
confirm the advertised metadata changed, then start a new conversation and rerun
the affected tool-selection tests. The plugin settings page's “Tools aktualisieren”
action was executed and returned to its enabled state, but showed no changed metadata
or tool list. A fresh live tools/catalog read still exposes no dedicated Logic/Eos/MIDI
tools. The active connector does expose general `apps.list`, `windows.list`, and
`accessibility.inspect` routes: `apps.list` sees Logic Pro and an Eos Family Welcome
Screen; Logic's AX tree can be read (project window title, menus and transport controls),
but no selected-track name was retrieved. Eos accessibility inspection failed with
`macos_accessibility_unavailable`; the visible ETCnomad Shell window does not establish
an Eos control/readback interface. Thus generic UI control may cover some Logic steps,
while reliable Eos access remains unproven.

The wake-channel status was also checked. The `local` peer is configured, but its exact
visible-terminal route is `absent` because the original target is gone and no replacement
is assigned. A direct addressed message to `kira` in the documented `eve-kira-shared`
conversation was attempted, but the bridge returned `message_peer_denied` / “Shared voice
channel is participant-only”; no message was delivered. This ChatGPT session is not an
authorized Kira/Eve participant. The Kira/Eve channel exists, but this sender cannot use
it. The connector may still expose a separate fixed surface; fresh ChatGPT tool metadata
after the refresh remains unverified.

Fresh `agent_status` still reports the Codex target as ambiguous (`replacement_not_unique`,
2 candidates) and recent installer/terminal tasks as `unknown`. No service restart,
build or installation was attempted in this follow-up.

## Connector route correction · 17.12.2026

The live operation catalog confirmed that the installed RC91 did not expose the new
Logic/Eos action operations or the CoreMIDI send operation. The direct application
read tools were registered in the MCP server, but Kira's generic `read_tools` batch
had a separate fixed allowlist. The integration branch now adds those direct read-only
tools to that allowlist and routes Logic/Eos changes through the existing permissioned
`action_submit` task path, with target validation, permission checks, no automatic MIDI
retry and explicit uncertainty after an Eos cue send without a verified response.

Focused local selection: **84 passed** across application tasks, ETC control, Logic
control, read-tool batch and MIDI operation tests. Ruff and `git diff --check` passed.
This verifies source behavior only. RC91 remains the installed source; no new candidate
has been built or installed, and no Logic change, MIDI send or Eos cue was performed.
The existing runtime has a recoverable RC91 release pointer and preserved prior RC89
release. A previous installer task ended `dispatcher_restart` and remains recorded as
unknown; no installer process is currently present. End-to-end use still requires a
single reviewed release candidate, controlled activation with rollback, then checking
whether the active ChatGPT connector refreshes the new `read_tools`/operation schemas.
