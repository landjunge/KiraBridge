# Native family window broker v1 (macOS)

The existing installed `kirabridge` CLI accepts:

```text
kirabridge --principal local family switch TARGET --source-pid OWN_NATIVE_PID
kirabridge --principal local family inspect TARGET --source-pid NATIVE_PID
kirabridge --principal local family registration
kirabridge --principal local family registration --app "threaddesk=$HOME/Applications/ThreadDesk.app"
```

`--source-start SECONDS.SIX_DECIMALS` is optional. The broker derives the kernel
start identity freshly when absent. Only the native host supplies its own PID;
the browser supplies one catalog ID, never a PID, path, URL, script or argv.
There is no general window-manager endpoint or new daemon. Other operating
systems return `family_unsupported`; they do not fall back to shell automation.

## Registration and policy boundary

`family-windows.json` is an operator-owned **0600** regular file in the config
directory reported by `kirabridge paths`. The default is `~/.config/kirabridge`.
An active Family directory layout uses `<FAMILY>/KiraBridge/config`. The Swift
broker and CLI resolve the same layout. An in-flight switch rechecks that its
registration location and bytes still match. The operation lock and journal
keep their single existing location across layout changes.

`registration` prints a disabled template. The standard Family installation is
`/Applications` only. It never silently picks an old user-local
`~/Applications` copy, even when that copy has the matching bundle ID.
`--app PRODUCT=PATH` is an explicit owner choice for a separately reviewed
installation, never an installer fallback. A missing canonical installation is
a disabled placeholder. Before
enabling the template, verify all five bundle paths and the existing local
policy. A missing registration returns `family_registry_missing` before native
dispatch.

The exact v1 schema is:

```json
{
  "schema": "kirabridge.family-windows.v1",
  "enabled": false,
  "policy": {
    "path": "/absolute/operator/config.toml",
    "sha256": "CURRENT_POLICY_SHA256",
    "principal": "local",
    "operations": ["windows.focus", "accessibility.set", "apps.launch"]
  },
  "apps": {
    "kirabridge": {"path": "/Applications/KiraBridge.app", "bundle_id": "de.netzwerkpunkt.kirabridge"},
    "threaddesk": {"path": "/Applications/ThreadDesk.app", "bundle_id": "de.netzwerkpunkt.threaddesk.tauri"},
    "4allpass": {"path": "/Applications/4AllPass.app", "bundle_id": "de.netzwerkpunkt.fourallpass"},
    "tollgate": {"path": "/Applications/TollGate.app", "bundle_id": "de.netzwerkpunkt.tollgate"},
    "agent-authority": {"path": "/Applications/Agent Authority.app", "bundle_id": "de.agentauthority.observer"}
  }
}
```

The template uses the resolved home path and policy hash. IDs/bundle IDs are fixed;
installation paths can be changed only in this trusted operator file. All five
must have distinct canonical paths. This file is a narrow native-host admission,
not permission to broaden the principal. Python checks the existing policy's
three automatic grants without constructing Bridge, Store or SQLite. Native code
requires the same approved policy bytes and registration before **each** effect.
Policy/registry changes invalidate admission rather than retaining stale grants.
No OS permission request or chmod of an existing policy/app is performed.

### Installer and owner refresh

A normal bundle update (or its rollback) may rewrite precisely the existing
`[threaddesk]` `source_root` and `command` strings to the pinned runtime.
That rewrite is checked against the exact old and new TOML. Before writing,
the installer asks the verified release for a read-only snapshot of the
**already valid, enabled** owner registry. This checks the old policy hash,
principal, all automatic grants, the exact installed bundles, and all registered
path scopes. The existing private registry bytes are backed up in the
transaction's private backup directory. After the approved rewrite the
installer may replace only the registry's `policy.sha256`, provided the
config and original registry still match the proof. No app, principal,
operation, root, permission, capability, or enabled-state changes are admitted.
Missing, stale, disabled, malformed, unsafe or concurrently changed registries
are not auto-enabled or rebound. A crash between writes fails closed.

On Macs using the legacy `~/.config/kirabridge` directory link, the installer
accepts that specific owner-controlled link only when it points directly to
the private canonical directory containing the active configuration. It binds
the link and directory identities at snapshot time and verifies them again
before replacing the registry at its canonical path. Changing the link, even
to a new link with the same destination, invalidates the plan. Registry files
themselves cannot be links. This exception is local to the installer and leaves
file operation permissions unchanged.

If the registry was already out of date, the previous policy cannot be
proven from its hash alone. The owner must explicitly review and re-register:
run `kirabridge --config /absolute/operator/config.toml --principal local family registration`
(add `--app PRODUCT=/exact/path.app` for each already selected installation if
needed, including KirOS). This prints a **disabled** template with the current
policy hash. Compare the principal, three operations, roots/capabilities in the
policy, exact bundle paths/IDs and optional KirOS entry with the approved setup.
Only after owner approval, preserve the old registry as a private backup and
replace the operator registry atomically with the reviewed template using
`enabled: true`, mode 0600. Do not copy a new hash into an otherwise unreviewed
registry. A read-only `family path-check TARGET` can verify each registered
path before a native switch is tried.


Registration also preserves `apps.launch`'s existing `PathScope.directory` gate:
the registered target must be inside the principal's **roots**, with the existing
`state_exclusions` applied. Empty/unrelated roots, read-roots alone, excluded
state directories and symlink traversal do not authorize Launch or Reopen, even
with `permission_level="full"` and all three automatic capability grants. Neither
registration nor this broker changes those grants or their existing exceptions.

Python checks the target at switch admission and again before native dispatch.
Immediately before each native Launch/Reopen, the helper directly executes the
fixed installed `~/.local/bin/kirabridge --config POLICY --principal local family
path-check TARGET`, without a shell. This internal read-only subcommand reuses the
same PathScope implementation without Bridge/Store/SQLite. A bounded five-second
check returns the policy hash, registration hash, exact target/path and opened
directory's device/inode. Native code binds all fields to its frozen admission,
rechecks caller/roster/policy after the await and checks canonical directory
identity before opening the URL. Missing/outdated CLI, denial or changed evidence
admits no URL-open effect. This adds no registration-schema field or host-ABI
requirement, and prints no configuration contents.

Only the pinned native payload in the installed release manifest is used, with
its source commit and binary SHA-256 checked by existing NativeSystemTransport.
A source checkout, arbitrary global UI app or generic script is not a production
fallback. The native bundle must declare `KiraBridgeFamilyWindowProtocol = 1`.
It enters existing `--system-operation` mode before creating the desktop UI.

### Canonical macOS installation and KirOS launcher

The desktop installer always targets `/Applications/KiraBridge.app` and, unless
`--bridge-only` was explicitly selected, `/Applications/KirOS.app`.
`--system-applications` remains a compatibility spelling, not a second mode.
An existing direct copy in the personal Applications directory is preserved and
blocks that migration rather than installing another visible copy. Close any
running older copy deliberately, verify its bundle identity/source and archive
the **reviewed inactive bundle** in private owner storage or Trash; do not
delete it or move its data/configuration. Check other old working-directory
copies in the same way. The installer will not search, delete, or silently
replace arbitrary copies. Restore/failed app payloads remain in private
transaction backups; the pinned release payload is used for native-worker
verification, never to launch a second KirOS GUI. The console, header and
standalone KirOS launcher use the canonical system applications.

The managed global `kiros` CLI follows the verified active release. An older
shim left in the installer chain by a later "preserved" record is only adopted
when an exact historical managed release, its canonical/verified legacy path,
the shim bytes, and observed filesystem generation all match. A separately
owner-repaired launcher can be admitted only with private 0700
`kiros-launcher-repair-*` evidence: `kiros.before` (0700), `migration.json`
and `generation.json` (0600), matching the archived historical managed shim,
both hashes, the exact active canonical release, current launcher path and new
observed generation. Independent tools/symlinks, ambiguity, changed inode or
mtime and mismatched receipts are preserved, not taken over. The installer
backs up the proven existing shim privately, rechecks before replacement,
records its new generation and on rollback restores the **previous active
canonical release** (not an older obsolete shim). Exact referenced runtime
directories are retained while a preserved shim still points to them.

## Identity, geometry and ordering

The actual kernel UID/real UID/saved UID, PID/start, exact registered bundle path,
main executable and installation revision are captured. Source must be a regular
GUI application, be frontmost, and be an ancestor of the CLI/native helper call.
A supplied foreign PID, another ThreadDesk installation, an accessory native
helper or a Terminal/agent window cannot become the source. Before every native
write the source caller chain, application roster, policy and selected AX window
are freshly rechecked. Final receipts retain before/after identity evidence.

Only one standard main window per registered application is admitted. Multiple
instances/windows, sheets/modal dialogs and fullscreen fail closed. No title
heuristic chooses between documents. An existing registered instance is reused;
a missing target is launched once by its exact application URL with
`createsNewApplicationInstance=false` and `allowsRunningApplicationSubstitution=false`.
A regular GUI instance of the same target
bundle ID at a different path is a known refusal and never receives focus or a
second launch. The pinned native KiraBridge helper is excluded from the GUI roster.
Waits only observe the exact PID and may see an unavailable AX window list while
the new GUI initializes. Unknown launch outcomes never issue another launch.
If the existing instance has no accessible main
window, one exact-URL Reopen is admitted; its callback must retain the original
PID/start/path and the one retained WindowServer main-window ID. No retained
handle, ambiguous handles or a newly created window remain UNKNOWN; the broker
does not adopt them. Host Reopen must show its owned main without rebuilding or
reloading its state. The broker then requires one unambiguous AX main window. A replaced process or
extra window is UNKNOWN, never silently adopted or closed. Already invisible
registered apps may omit their AX window; the public on-screen inventory must
prove absence before they are skipped. A new visible/ambiguous window is never
silently adopted. The fixture covers two consecutive switches with AX windows
absent after hiding and unchanged process identities.

Bounds are the actual AX outer window rectangle in logical desktop points.
NSScreen visibleFrame is converted from AppKit bottom-left coordinates to AX
coordinates. Clamping uses the intersecting display's visible work area, including
negative monitor coordinates. The primary display, display IDs and full logical
frames must remain stable. A Dock or menu-bar change may alter the work area
during a switch if the intended rectangle still fits the original display.
Backing pixels are not mixed with logical points
on Retina displays. Size/position changes are read back, including minimum-size
constraints; a mismatch is not reported as success.

Order: durable intent → exact target geometry → show/raise/focus and readback →
hide other registered apps, source last → final one-visible-window/identity
readback → durable receipt. No Close, Quit, webview reload, backend/collector stop,
secret access, unlock, or agent/terminal input is part of switching. 4AllPass's
normal lock policy remains effective. Failures attempt to restore the original
source only if its exact identity and the policy still match. OS-level effects
cannot be made atomic across apps; an unverified partial effect is UNKNOWN.

## Serialization and crash recovery

`~/.local/state/kirabridge/family-windows/switch.lock` is a user-private,
nonblocking cross-process flock. A second request returns `family_busy`; no queue
or delayed click replay is created. `last-operation.json` is atomically replaced
and file/directory-fsynced **before** effects. A prepared/unknown operation after
interruption blocks subsequent switches with `family_previous_unknown`.

Do not remove a pending record or retry merely because the CLI exited. The
integration operator must first inspect the registered process/window identities,
visibility and bounds, resolve the original outcome and preserve its evidence.
`inspect` is read-only and does not authorize a later switch. There is no automatic
UNKNOWN reset. Only a confirmed completed or pre-effect-failed record admits a
new operation. No task database is opened for this state.

## Exact external JSON ABI

Exit zero requires top-level JSON:

```json
{"success":true,"active_product":"threaddesk","actual_outer_bounds":{"x":10,"y":24,"width":1358,"height":664},"visible_family_windows":1}
```

Native identity, operation ID and evidence may be included, never secrets. Error
exit is nonzero and has `success:false`, `error:{code,message}` and
`execution_outcome_unknown:boolean`. Exit 3 denotes UNKNOWN; exit 2 a known refusal.
The wrapper unwraps only the authenticated native transport envelope. Text, exit
zero alone, a task wrapper, wrong target, invalid geometry or multiple visible
windows are insufficient. `inspect` reports `effect:none` and no window effects.

## Build and bounded acceptance

`scripts/build_desktop_app.py` includes `FamilyWindowBroker.swift` and
`FamilyWindowNative.swift`, defines `FAMILY_WINDOW_BROKER`, fingerprints both and
sets the protocol metadata. It preserves existing app destinations. Build only
from a clean committed source into a new candidate path; never overwrite an
installed app from a worker. The existing generic native fixtures compile without
the family feature; its dedicated fixture compiles the real implementation with
that feature and fake window effects plus real temporary-file flock/journal tests.

Run `pytest tests/test_family_windows.py tests/test_desktop_builder.py` for the
bounded CLI/ABI/identity/race/geometry/ordering/compiler checks. Existing transport
and policy tests remain relevant. No whole-suite repetitions or hosted private
macOS builds are needed here. Independent review, required CI and real installed
five-app acceptance remain integration gates. Compilation/fixtures are not a live
window-switch or installation claim.
