# KiraBridge macOS Tauri target

This target builds the `KiraBridge` executable under the existing
`de.netzwerkpunkt.kirabridge` bundle identifier. It reuses the authenticated
KiraBridge console for KiraBridge and KirOS and owns their four native
Showboxes. The configured minimum is macOS 12. The ordinary AppKit package and
installer continue to use their existing entry point.

## Build and installation boundary

From the repository root, with the pinned Cargo dependencies available:

```sh
MACOSX_DEPLOYMENT_TARGET=12.0 cargo build --offline --locked --release --jobs 1 \
  --manifest-path integrations/desktop/tauri/Cargo.toml
```

`build.rs` compiles the checked-in native Swift sources with the matching
macOS target and links them into `KiraBridge`. The Tauri config defines the
native `.app` bundle, its original identifier and its dock icon. Its
`icons/icon.png` is the unmodified `ic08` image from that dock icon. No
frontend service or HTML directory must be assembled for this target.

The linked binary can be inspected without launching it. An interactive run
needs an eligible packaged bundle and the installed approvals launcher. This target shares
the registered bundle ID, the default persistent WebKit store and the original
preferences with AppKit. Before initializing Wry the app checks its installed
bundle identity, source and protocol metadata, and the canonical
`/Applications/KiraBridge.app` path. Exercise the full login and pane lifecycle in a private
macOS account or VM before using the registered profile. The configured
minimum and the Mach-O deployment target do not replace a runtime check on
macOS 12, including the upstream WebKit fullscreen fallback on 12.0–12.2.

Before replacing the ordinary AppKit package, verify the existing Family Dock
and cross-app focus handling, separate activity log, KirOS native workspace and
PTY lifecycle, the companion's manifest and system-operation entry point,
release metadata and signature, and user campaign/storage retention. The
Browser console provides its existing views during this migration, including
the separate native activity log.

## Seal a private review bundle

The existing macOS packager can sign an already-linked Tauri product binary.
Use a new owner-only directory with mode `0700`. Supply the exact source
commit and the executable SHA-256 from the link receipt.

```sh
python3 scripts/build_desktop_app.py \
  --out /private/tmp/review-directory/KiraBridge.app \
  --tauri-review-executable /private/tmp/link-directory/KiraBridge \
  --tauri-source-commit "$linked_source_commit" \
  --tauri-executable-sha256 "$linked_executable_sha256"
```

This path uses the original executable name, app identifier, icon and license.
It checks the linked source against the current clean checkout, then verifies
the Mach-O architecture, macOS 12.0 floor and native product entry points.
Its review metadata records the actual source and packager commits and the
pre-sign executable hash. The output has an ad-hoc signature for local
review. The review bundle seals the original PTY child and terminal assets and is
excluded from the ordinary installer contract. Its marker makes interactive and
direct worker startup exit 78 before Wry or installation and profile lookups.

## Authenticated console and native Showboxes

`src/main.rs` creates the real Tauri console and calls the native layout from
Tauri's main-thread platform callback. The layout retains Wry's existing host
view and reserves separate AppKit containers to its left and right. Its two
Showbox controls act on the product selected by the authenticated console and
write their own per-product, per-side visibility/open preferences
(`family.showbox.<app>.<side>.visible`/`.open`). These are separate from the
AppKit Showbox tabs, which use `.enabled` and `.selected` per product and side.
The ordinary Browser process and detail rail content remains in the console.

`family_console.rs` routes the native launch through
`DesktopConsoleTauriBootstrap.swift` and the existing desktop approvals
launcher. The private login file returned by that launcher remains scoped to
its exact file URL. The console's top-level navigation allows the owned
loopback login and console routes. The WebKit failure delegate forwards Wry's
own callbacks and clears admissions on failed navigation or process loss.
The main console must pass an authenticated `/api/control/status` check before
new players can load. A retained Showbox keeps its last valid campaign while
the console reconnects.

The real Browser console's **Protokoll** button keeps its existing
`window.open` entry. Tauri denies the renderer popup and hands off only the
exact loopback `/protocol` URL after checking the current authenticated
console generation and refreshing its credentials check. An independent native
window reuses the owner's exact WebKit data store, with its own view and no
Tauri IPC or opener. Reopening reloads and focuses the same window. The log's
KiraBridge wordmark focuses the existing console. The window closes on a new
console navigation, an ended session or owner-window close.

The dedicated Showbox views use the separate `http://localhost:8766` panel
origin of the AppKit Showbox tabs, not the authenticated `127.0.0.1` console
origin, with the existing app-and-side player routes and the same persistent
WK default store. Each view has a fresh user-content controller, an exact owned address
and no Tauri IPC or capability. Its main frame alone can open the side's ZIP
chooser. Switching workspaces hides the previous views and retains them.


## KirOS native workspace

Tauri mounts the AppKit workspace below the authenticated console, with the
Family Dock and Showbox rails still available. Teams, the team editor, session
tabs, pane layouts and detach/reattach use the same native controller and
workspace format 1. A conflicting save reads the newer document. Reopen an
editor whose draft was based on the previous document. Team data stays native.
**Results** opens the shared native work-folder inspector for the selected team.
It previews the selected result through Quick Look and can reveal it in Finder.
The right Showbox retains its own view and settings.


### Installed launcher verification

A saved KirOS session slot exposes a native launcher check in the authenticated
KirOS work area. The check compares the current workspace before and after
reading the active installation. It uses the same receipts, launcher hash and
sealed terminal resource hashes as AppKit. The review-bundle flag ends the
check before reading installation receipts. The UI shows the result in its
native row. The session factory rechecks the saved pane and release before and
after the installed preparation. Each pane retains the original pinned local
document and its own Darwin PTY. Input follows the authenticated selected pane
and its exact key window. A workspace switch or console loss hides the canvas
and detached windows while retaining their sessions. Close and Quit await the
owned terminals and report any unconfirmed cleanup. The signed normal package,
macOS 12 runtime and combined UI lifecycle still require acceptance.


## Family Dock and Reopen

The existing console Dock opens KiraBridge locally in the Tauri main window.
KirOS is its own Family app (sixth product, optional in the broker
registration; owner decision 10.12.2026), so the KirOS Dock entry first sends
the catalog ID `kiros` through the same broker route. The Tauri console has no
local KirOS view, so there is no local fallback: when no KirOS app is registered
or installed (broker result "missing", including `family_target_invalid`), the
Dock shows "KirOS is not installed/registered". "failed" (switch running,
ThreadDesk opening, refused admission) stays silent; an uncertain receipt shows
"Outcome unclear - check KirOS" and starts no second action. A second click
while a switch is pending is ignored. Reopen raises and, when needed,
deminiaturizes the pinned main window. The five standalone app actions
(ThreadDesk, 4AllPass, TollGate, Agent Authority, KirOS) send one fixed
catalog ID from the owned authenticated main document through WebKit. The
installed host checks
the console session again in the originating frame and checks its navigation
generation immediately before starting the CLI. Review and staged bundles
cannot reach the CLI, broker or its registered app paths.

The broker path uses `FamilySwitchLogic.swift`, the installed
`kirabridge --principal local family switch <id> --source-pid <host>` route
and the existing Swift window broker. Its private release worker is selected
by `native/KiraBridge.app`, exact source commit and binary SHA-256, with system
and family-window protocol version 1. The ordinary installer currently uses
the same native payload for that worker and the registered GUI. Tauri checks
for the review marker first and recognizes the exact sole internal argument
`--system-operation` before creating Wry. Accepted invocations run the shared
Swift worker under the existing identity and protocol. Its JSON response
line, error codes, EOF handling and failure exit statuses remain the original
worker's. The review and invalid-identity refusals produce no stdout frames.
The console renderer has no worker dispatch capability.

The runner only reports focus for a verified native receipt for the exact
target. The worker verifies the registered GUI identity, caller lineage, and
retained window before acting. An uncertain receipt prevents a second switch
during the current host lifetime. The separate protocol window can produce
the existing ambiguous-window result. The signed production release and real
focus handoff still require acceptance.

The authenticated ThreadDesk Dock choice uses the original native read-only
workspace and collection strip. The toolbar restores the prior console view
and provides ThreadDesk's sidebar and inspector controls while it is visible.
The original **Open ThreadDesk** action uses the same registered standalone
broker. The embedded view uses the current console document only for its
existing read routes and clears its presentation when that authentication
expires or the main document changes.

For the next signed review, include the Reopen and system-worker ABI exports
and the shared Swift worker inputs in the source provenance comparison.

### Optional TollGate pilot

The TollGate dock action uses the standalone broker by default. With the
existing owner-only pilot pin and separate private test home, it uses the
shared AppKit launch and readiness contract. The exact authenticated console
document, active window and registered KiraBridge bundle must still match
when the session starts. TollGate retains its dedicated nonpersistent WebKit
view on the inherited loopback listener. The console token stays in the main
view and TollGate retains its own authorization.

**Return to console** hides the dashboard and restores the previous console,
Showbox and KirOS selection while the pilot owns the same helper. Close and
Quit await the pending start and owned helper/backend cleanup alongside the
KirOS terminal. The pilot still requires a separately approved isolated
runtime check with an exact signed TollGate bundle.
