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
