# KiraBridge UI control map · 2026-12-06

This is a version-pinned operator index for ChatGPT. It supplements, but does
not replace, the binding app-abnahme requirements #620, #699, #767 and #769.
It is not evidence that any listed action worked in the installed app.

## Target and evidence

| Component | Observed identity |
| --- | --- |
| Installed app bundle on disk | `0.8.0rc84`, `KiraBridgeSourceCommit=69c56f19024e2ac4e21f9a170bbf5fb8f49f6aac`; executable SHA-256 `f93bb1c69e1d4e304e97e826fc0f60d0a7e6bdd0d44eb9f88ead8c639b61349f`; `Info.plist` SHA-256 `5ee2bef925b5597f3f2a7124f65db7f8f8087f4f6e9447fe28743fdf41a29b35`. |
| Running app process | PID `70275`, started 2026-12-04 22:47:15 local time, executable path matches the installed bundle. A loaded-image hash was not observed. |
| Native operation helper | Release path `0.8.0rc84-c6e5b338bde0`, source `c6e5b338bde0cf63dc69541da6324228d18dced2`; executable SHA-256 `712d16f1c441e2a479909a2e8de57fc61c8eaf2bc8e5014762a9aa4d0d07bb38`. |
| Last screenshot | 1600 × 838 window capture, 2026-12-06 09:54:22 UTC, PNG content SHA-256 `f56bb90621c47d450b32b39b8979a64f8f6665ae831b814676209d24c991a856`. It showed the six Family targets, agent list, Workspace/Status/Inbox, Tools, Codex properties and Details. |
| Runtime state | Screenshot showed “The local console is currently unreachable.” App-bundle and helper source pins differ. The exact loaded native image was not independently attested. |
| Interaction evidence | A click was posted at the gear location, but no menu appeared in the readback. Native mouse evidence explicitly says receiver processing is unconfirmed. Deep accessibility reads failed; keyboard input is not proven. No control below is marked runtime-verified. |

**Pin rule:** this is a mixed-source installation: the native shell map refers
to bundle source `69c56f`; the local console/helper map refers to runtime source
`c6e5b338`. They are not one source pin. Refresh this map whenever either
component changes.

## Fast, safe control resolution

1. Identify the running app by PID **and** start time; also read the on-disk app
   bundle and helper pins. A version string alone is insufficient.
2. Read fresh `apps.list` and `windows.list`, then capture the exact target with
   `capture.window`. For control discovery use `accessibility.inspect` with a
   bounded subtree (`max_depth>0`). Resolve by the mapped stable ID first, then
   role + accessible label + current view/state.
3. Activate a freshly observed node with `accessibility.action` (`press`,
   `confirm`, `show_menu`, or `pick`) when its action is exposed. Use
   `keyboard.inspect` before keyboard navigation and `keyboard.sequence`/
   `keyboard.control` for deliberate key events. Do not retain element tokens,
   revisions, or screen coordinates across reads.
4. Use `mouse.click` screen coordinates only as a fallback, derived from a fresh
   screenshot plus current display/window geometry. Supply `window` with the
   captured `window_id`, `expected_pid`, `expected_start`, and `expected_revision`
   to bind the click to the visible foreground window owner. Confirm the result
   with a fresh observation after the posting receipt.
5. After every state-changing action, use a fresh capture/tree or state readback.
   Do not replay an action whose outcome is unknown.
6. Treat process start, session close, service restart, role/permission change,
   approval, send, file import and deletion as consequential controls. A control
   being visible in this map does not authorize activating it.

If the accessibility tree cannot be read or the app does not respond, stop at
that boundary and record it. Do not infer success from source code, a click
receipt, or a synthetic browser fixture.

## Native AppKit shell · bundle source `69c56f`

| Control family | Controls and source locator | Behavior / state |
| --- | --- | --- |
| Family product icons | `kirabridge`, `threaddesk`, `4allpass`, `tollgate`, `agent-authority`, `kiros`; `ProductHeaderView` in `integrations/desktop/FamilyShell.swift` | Six icon targets. KiraBridge and KirOS select in-window workspaces. ThreadDesk tries its native read-only work area and falls back to the product broker only if native-view preconditions fail (console URL/loading plus owning content/main view); later data-read failures stay in the in-window view. TollGate may use its explicitly configured local pilot; other products use the broker. Missing installs are shown as not installed; this does not prove the target can launch. |
| Family product names | Same six product names; `ProductHeaderView` | Six name buttons mirror the icon actions. The bundle source does not declare matching stable accessibility identifiers for these name buttons. |
| Service indicator | `FamilyHeaderView` | Read-only state: checking, unknown, ready, working, paused, maintenance or failed. It is not a button. |
| Service restart | `FamilyHeaderView.restartButton` | Opens a confirmation alert. Cancel is the safe/default choice; Restart is a separately confirmed service restart. |
| Window magnet | No magnet button or mode exists in the inspected 69c56f bundle source/UI schema. | Required by #699; this is a known missing control, not an omitted working button. PR #479 is not installed and its independent review has unresolved geometry/peer/state findings. |
| Native toolbar | `toolbar.sidebar`, `toolbar.permissions`, `toolbar.settings`, `toolbar.inspector`; `main.swift` toolbar factory | Show/hide left sidebar, open Permissions, toggle Settings popover, show/hide right Details. Some panel buttons become unavailable when the window is too narrow. |
| App menu | About KiraBridge; Quit KiraBridge (`⌘Q`); `main.swift` application menu | About opens app information; Quit ends the app and its owned children. |
| Settings popover | Language, appearance, Open KiraBridge data folder, Reset sidebars; `FamilySettingsController` | Language and appearance are pickers. Reset sidebars appears only in the main split. Data-folder opening uses Finder. Showbox visibility switches are conditional on the active shell supporting them. |
| Collection bar | K1/K2/K3 segmented tabs, Choose tabs pull-down, Open original; `FamilyCollectionBar` | Present on product views that provide collection data. Choose tabs toggles visibility and keeps at least one tab available. It stores view preferences, not data membership/access. ThreadDesk labels the original button Open ThreadDesk. |
| Center navigation | Workspace, Status, Inbox segmented control; `CenterViewController` | Exactly one selected. Returning from Status/Inbox restores the previous Workspace destination. |
| Tools menu | Workspace, Terminals, Agent sessions, Keyboard, Diagnostics, Activity log; `CenterViewController.toolsMenu` | Pull-down menu. Activity log opens a separate window. Selection returns to the existing destination route. |
| Center refresh | Refresh button; `CenterViewController.refreshButton` | Visible on Status/Inbox. Reads current information; it is not a service restart. |
| Console retry | Retry console; `CenterViewController.webRetry` | Appears in the native unavailable/loading fallback when the embedded console cannot load. |
| Status metric cards | Coordinator, agent count, pending approvals; `MetricCard.actionButton` | Card action opens Team, agent cards or approvals. Label/action depends on the current metric. Values may be loading, stale or unavailable. |
| Process/team filter | `KirOSTeamSidebar.teams` pop-up; All agents / No team, saved team choices, separator, New team | In KiraBridge, All agents shows the process list; a selected linked team shows member cards. In KirOS, No team and saved teams are listed. New team opens the editor. |
| Agent list | Dynamic process/agent rows; `AgentSidebarViewController` | Selects the Details context. Up/Down/Home/End move; Return/Space selects. The row set and labels depend on current inventory. |
| Agent Details | Open terminals; `InspectorViewController.advanced` | Opens the Terminals destination for the selected context. This does not start a process. |
| ThreadDesk in-window work area | Open ThreadDesk; search; refresh/back; load more collection/document; thread/node/file rows; dependency expansion/open link; `ThreadDeskFamilyView.swift` | ThreadDesk opens in-window only when the native console is loaded; otherwise the product broker opens the original ThreadDesk app. Search updates immediately. Pagination is bound to the collection/document snapshot. Opening a linked object shows that object in the in-window document view; the separate Open ThreadDesk control invokes the broker. |
| KirOS team selector | Team menu, New team, Edit team; `KirOSWorkspace.swift` | Switches or creates/selects a saved team. Menu labels can be disambiguated when names collide. |
| KirOS team editor | Add worker, CLI/model/role pickers, Show optional links, Cancel, Save | Dynamic fields reflect the selected team/profile. Save changes a team profile; it is not a harmless navigation action. |
| KirOS sessions | Session tabs, New session menu, Copy session ID, Restart session, Close CLI tab | New session starts from a saved profile on explicit request. Restart appears only for an ended session. Close is disabled while closing or when cleanup is unverified; a running-pane close asks before ending its child. |
| KirOS layout | Single, automatic grid, horizontal split, vertical split, free placement; maximize/restore, detach/Reattach | Layout controls affect the presentation of existing panes. Dragging splitters or free-pane grips resizes/moves them. |
| KirOS member role controls | W, K and H on member cards | W/K edit the linked team role/coordinator; H is the global-operator binding and remains inactive in paused team controls. Role changes are consequential. |
| KirOS file preview | Dynamic recent-file rows, Quick Look, Show in Finder | Rows select a file for preview. Finder opens the existing selected file/folder; it does not import or edit it. |
| KirOS profile properties | Overview, Configuration, Sessions, Communication, Permissions tabs; Back to terminals | Back restores the workspace and selected pane. Session/property actions reflect the selected member and team. |
| Native Showbox side tabs | Left: Agents / Left showbox. Right: Details / Right showbox; `FamilyShowboxSideController.tabs` | Shown only when that side’s Showbox is enabled. Selected side is a per-app preference; selecting Showbox replaces the regular panel. AppKit supplies segmented-control keyboard behavior. |
| Native Showbox settings | Showbox links / Showbox rechts switches; `FamilySettingsController.leftShowbox/rightShowbox` | Conditional per-side visibility settings. They do not import a campaign. |
| Native side panels | Left and right split-view columns | Normal process and Details panels are fixed at 240 points. They collapse when the center needs their space; toolbar controls toggle visibility. The AppKit dividers are not user-resize controls. The embedded KirOS workspace and standalone browser have separate layout controls. |

## Showbox panel · bundle source `69c56f`, helper compatibility unresolved

The native 69c56f shell opens `/showbox-panel` on its local-console origin.
The c6e5b338 helper source does not contain the Showbox route/assets. Therefore
these controls are in the bundle source map, but **must not be treated as
available in this mixed-source runtime** until the matching route is present and
the panel loads successfully.

| Control | Locator / label | Behavior / state |
| --- | --- | --- |
| Previous campaign | `data-showbox-control="previous"` | Disabled with fewer than two campaigns. |
| Next campaign | `data-showbox-control="next"` | Disabled with fewer than two campaigns. |
| Play / Stop | `data-showbox-control="play"` | Dynamic label. Disabled without an active campaign; reduced-motion starts stopped. |
| Sound | `data-showbox-control="sound"` | Dynamic Mute/Unmute label. Starts muted; disabled unless the presentation has video. |
| Campaign management | `<details>/<summary>` “Manage campaign” | Disclosure for the local campaign controls. |
| Campaign picker | Associated “Campaign” `<select>` | Automatic server feed plus validated local campaign/version choices; selection persists per app and side. |
| Campaign ZIP import | Label “Import campaign ZIP”; `.zip` file input | One ZIP at a time; disabled while importing. Import is a data-changing action. |

The panel reports loading, ready, stale (last valid presentation remains) or
unavailable. A hidden panel stops playback while synchronization remains active.
These controls are source-inventoried only; the screen capture does not prove the
campaign feed or any player action is currently available.
In the standalone web host, Showbox rail tabs use ArrowLeft/ArrowRight/Home/End.
The 69c source inserts the two settings checkboxes below
`#family-showbox-settings`; they have no `data-family-showbox-side` attribute.
The native AppKit settings switches are separate controls.
Standalone rail-tab IDs are generated as
`agent-sidebar-{regular|showbox}-tab` and
`details-panel-{regular|showbox}-tab`. Their `role=tab`, `aria-controls` and
`aria-selected` values track the visible panel. The checkboxes and rail tabs are
69c-only source controls; the c6e helper lacks `center-showboxes.mjs`.
The Settings checkboxes are appended under `#family-showbox-settings`; they are
ordinary checkbox inputs with labels, not `[data-family-showbox-side]` controls.

## Embedded and standalone console · helper/runtime source `c6e5b338`

In native-shell mode AppKit owns the outer header, Workspace/Status/Inbox, Tools,
and the sidebars; the c6e5b338 console supplies inner Workspace content and
agent-property content. “Unavailable” is a real visible state; console controls
may not be present until the local console has loaded.

The **standalone browser console** has additional HTML chrome and page navigation.
Those controls are listed separately and are not AppKit controls in the installed
native shell.

The c6e5b338 `center.html` has no `#header-restart`, no `data-view="kiros"` and
no Showbox module. Restart and the KirOS workspace target are native AppKit
controls from bundle source 69c. The 69c Showbox shell requests
`/showbox-panel`; the inspected c6e5b338 helper source does not provide that
route. This is a source compatibility gap, not a runtime probe result.

| View | Controls / stable locators | Dynamic behavior and action |
| --- | --- | --- |
| Standalone header only | `.np-appbar-host` generated product controls; `[data-kb-language=de|en]`; `[data-panel-toggle=left|right]`; `[data-go=permissions|settings]`; `#protocol-open`; conditional KirOS help dialog Close | Language and panel visibility are local preferences; Permissions and Settings navigate; Protocol opens the activity-log view. Restart is **not** in this helper's `center.html`; the installed native AppKit shell owns Restart. Product controls are generated from the product catalog; KirOS opens in the Mac app and shows an explanatory dialog with Close. |
| Standalone process sidebar only | `#refresh`; `#mobile-process`, `#mobile-start`, `#mobile-restart`; dynamic `#processes` actions | `#refresh` is in the process sidebar, not the header. Service choices/actions are inventory-driven. In the native app, the AppKit sidebar owns the process list; do not target these standalone-only locators. |
| Standalone panel dividers | `.panel-resizer[role=separator][data-resize=left|right]` | Keyboard-focusable split handles resize the process and Details panels. Each arrow changes width by 8 px: ArrowRight expands the left pane; ArrowLeft expands the right pane. Home/End set the bounds. Pointer drag also resizes. They are separators, not buttons. |
| Standalone page navigation | `[data-view=overview|terminals|agents|keyboard|doctor|permissions]`; no c6e5 `kiros` view | One view selected. KirOS is opened by the native Family target, not by a c6e5 web tab. |
| Native embedded Workspace content | `#voice-retry`; dynamic Open conversation links; conditional Approve connection; `#agents-reload`; dynamic CLI profile/model/effort/permission selectors; Start; W/K/H; agent title/property trigger | These inner controls are generated from current connection, profile, inventory and Team state. External links require valid HTTPS URLs; approval appears only while pending. Start/selectors are gated by inventory, installation, profile, active process, route and permission state. W/K/H have distinct role semantics; K requires a valid current Team target. |
| Agent properties | `#agent-tab-summary`, `#agent-tab-configuration`, `#agent-tab-sessions`, `#agent-tab-communication`, `#agent-tab-permissions`, `[data-details-clear]` | Tabs select panels. Escape/Close restores focus to the originating card. Panel actions are conditional on fresh team/session evidence. |
| Agent properties actions | Dynamic Open terminals, Open KiraBridge permissions, Refresh messages | Displayed only when the selected profile/team evidence supports the destination/action. |
| Agent sessions | `#coordinator-refresh`, `#coordinator-team`, `#agent-session-history`; dynamic handoff actions | Team selector and archive disclosure; a coordinator action appears only for one eligible exact session. |
| Terminals | `#terminal-refresh`, `#terminal-select`, `#terminal-new-codex`, `#terminal-new-grok`, `#terminal-text`, `#terminal-send`, `#terminal-return`, `#terminal-output` | Check refreshes catalog. Session list and input eligibility depend on a fresh complete transport observation. Enter sends text except empty-field/Return behavior. Sending text or starting a CLI is consequential. |
| Diagnostics | `#doctor-check`, `#doctor-repair` | The Doctor page checks and restores eligible services; it has no service selector. Service selection and per-service Start/Restart are in the standalone process sidebar, not this page. |
| Permissions | `input[name=permission]` values `full`, `medium`, `ask`; `#permissions-save`; dynamic Revoke exception; pending approval Approve/Send now/Deny | Radio group changes the proposed level; Apply commits it. Exceptions and approvals are dynamic and consequential. |
| Keyboard — direct | `#keyboard-capabilities`, `#keyboard-apps-refresh`, `#keyboard-apps`, `#keyboard-kind`, `#keyboard-text`, `#keyboard-submit`, `#keyboard-scope`, `#keyboard-key`, `#keyboard-character`, modifier checkboxes, `#keyboard-system-action`, `#keyboard-repeat`, `#keyboard-send` | View modes: text, key/chord, system action. Choices include Return, keypad Enter, Tab, Escape, Space, Backspace/Delete, arrows, Home/End/Page Up/Down, F1–F20, Help, Keypad Clear, Keypad 0–9, decimal, comma, multiply, plus, divide, minus, equals, and custom character. System actions are loaded from current capabilities. Unclear outcomes are not retried. |
| Keyboard — profiles | `#keyboard-advanced`, `#keyboard-refresh`, `#keyboard-profiles`, `#keyboard-load`, `#keyboard-new`, `#keyboard-actions`, `#keyboard-run`, `#keyboard-discover`, `#keyboard-menu-next`, `#keyboard-editor`, `#keyboard-save`, `#keyboard-delete`, `#keyboard-context`, `#keyboard-preview`, `#keyboard-status`, `#keyboard-rights` | Advanced disclosure. Profile/action lists are dynamic. Save uses a revision check. Delete asks to confirm the exact saved profile/revision; discarding an unsaved draft also asks for confirmation. Menu observation is read-only. Run sends a saved action and needs explicit user intent. |
| Standalone Settings | `[data-go=overview]`, `[data-theme-choice=light|dark]`, `[data-panel-toggle=left|right]`, `#reset-family-layout` | Back to overview plus local appearance/layout preferences. Showbox checkboxes are not present in the c6e5b338 Settings page. |
| Permissions links | Dynamic “Check in System Settings” links | Appears when the permission check finds a missing macOS keyboard grant. The link destination and permission scope must be read before activation. |
| Activity log | Product appbar controls, DE/EN language, `#older`, `#pause`, `#filter`; conditional Retry | Filter values: all, messages, terminal, errors. Retry appears only for a network-error state. |
| Login/approval pages | `#login`, dynamic pending/recent approval actions | Separate route, normally not present in the authenticated native view. Never infer authentication from a visible page alone. |

### Quick selector index

- Console route: `[data-view="<view>"]`; navigation button: `[data-go="<view>"]`.
- Standalone-only refresh: `#refresh` in the process sidebar. Native Status/Inbox refresh is AppKit-owned.
- CLI card: `.cli-card[data-agent="<profile-id>"]`; dynamic generated controls
  inside the card are Start (`.play`), worker (`.worker-role`), coordinator
  (`.coordinator`), and housekeeper (`.housekeeper-role`).
- Agent property tab: `#agent-tab-<summary|configuration|sessions|communication|permissions>`.
- Showbox player (69c56f bundle only; matching c6e5 route absent): `[data-showbox-control="<next|previous|play|sound>"]`.
- Terminal actions: `#terminal-{refresh,select,new-codex,new-grok,text,send,return}`.
- Keyboard actions: `#keyboard-*` as listed in the Keyboard rows above.

### Menu and selector values

| Menu / selector | Values ChatGPT should expect | Resolve from |
| --- | --- | --- |
| Family products | KiraBridge, ThreadDesk, 4AllPass, TollGate, Agent Authority, KirOS | Six native catalog IDs; product presence/focus result remains live state. |
| Tools | Workspace, Terminals, Agent sessions, Keyboard, Diagnostics, Activity log | Native Tools menu. |
| Collections | K1, K2, K3; at least one stays visible | Per-product collection preference; menu switches visibility, segment selects the active collection. |
| Process/team selector | All agents / No team, then currently saved teams | Current workspace/team inventory, not a fixed list. |
| CLI profile/model/effort/permission | Only choices advertised for the selected verified profile | Current authenticated CLI/profile inventory and per-profile options. Never infer model access from a label. |
| Terminal session | Current sessions from a fresh, complete catalog for the selected transport | `session_catalog`; stale/incomplete/unknown disables Send/Return. |
| Service | Current installed service inventory and per-service start/restart availability | Fresh Diagnostics/service inventory. |
| Access level | Full, Medium, Approval required (`full`, `medium`, `ask`) | Fixed permission choices; current principal policy is separate. |
| Keyboard key | Direct-key list in the Keyboard row plus dynamic system-action list | Static named key catalog; Mac actions from fresh keyboard capability inventory. |
| Showbox campaign | Automatic server feed plus verified local campaigns for the selected app/side | Current Showbox package/status; unavailable until the matching `/showbox-panel` route exists. |
| Activity-log filter | All, messages, terminal, errors | Fixed `#filter` values. |

## Source index

| Control owner | Source file | Pin |
| --- | --- | --- |
| Native family shell/header/settings | `integrations/desktop/FamilyShell.swift` | App bundle `69c56f` |
| Native toolbar/app menu/window setup | `integrations/desktop/main.swift` | App bundle `69c56f` |
| Native center tabs, Tools and status pages | `integrations/desktop/FamilyCenter.swift` | App bundle `69c56f` |
| Native process/member sidebar | `integrations/desktop/FamilySidebar.swift` | App bundle `69c56f` |
| Native Details and file preview | `integrations/desktop/FamilyInspector.swift` | App bundle `69c56f` |
| Native KirOS team/session editor | `integrations/desktop/KirOSWorkspace.swift` | App bundle `69c56f` |
| Native ThreadDesk work area and collections | `integrations/desktop/ThreadDeskFamilyView.swift`, `FamilyShell.swift` | App bundle `69c56f` |
| Native Showbox side wrapper | `integrations/desktop/FamilyShowbox.swift` | App bundle `69c56f` |
| Showbox campaign player/ZIP panel | `src/kirabridge/console_assets/showbox.mjs`, `showbox-panel.mjs`, `center-showboxes.mjs` | App bundle `69c56f`; route needs a matching helper |
| Embedded console structure/actions | `src/kirabridge/console_assets/center.html`, `center.js` | Helper source `c6e5b338` |
| Team, keyboard and activity-log views | `coordinator.js`, `keyboard.js`, `protocol.html`, `protocol.js` | Helper source `c6e5b338` |

## Completion gate

This map is **source-inventoried, not accepted runtime behavior**. The installed
69c56f bundle lacks the required #699 magnet control, while its c6e5b338 helper
lacks the Showbox route requested by the newer shell. To finish the user request,
reconcile the component pins, expose a readable per-view accessibility tree, and
confirm a harmless test action with visible state readback. Then walk all controls
and dynamic states against #620/#699, record mouse and keyboard coverage, and
measure lookup/dispatch/readback latency. Provisional targets are control lookup
≤100 ms and local navigation plus visible readback ≤1 s median / ≤2 s p95;
backend-bound actions are timed separately. The current evidence does not meet
that gate: the local console is unreachable, deep accessibility inspection and
keyboard targeting fail, and clicks did not produce a readable state change. No
runtime success is claimed. This worktree adds exact, allowlisted native
Accessibility and keyboard failure-stage classification; the installed helper
does not yet contain that change, so current live errors still show
`stage=unspecified`. The classification does not itself repair or verify an
input action.

### Runtime evidence retained

- Native app PID `70275` was observed at the installed bundle path; `ps` reported
  a start time of 2026-12-04 22:47:15 local time. Bundle metadata and executable
  hashes are recorded above; the process's loaded-image hash was not obtained.
- The gear click task `kb-ui-gear-menu-probe-20261206` posted two events, with
  `receiver_processing_confirmed=false`. The subsequent screenshot task
  `kb-ui-after-gear-menu-probe-capture-20261206` showed no opened menu
  (capture hash above).
- Deep `accessibility.inspect` task
  `kb-ui-accessibility-inspect-retry-after-reconnect-20261206` failed with
  `macos_accessibility_unavailable`. Depth-zero inspection had returned only
  the application/window/menu-bar summary.
- `keyboard.inspect` task `kb-ui-keyboard-inspect-after-focus-20261206` failed
  with `keyboard_unsupported`. The `keyboard.sequence` and system Escape
  attempts are still `unknown`; they were inspected and not replayed.
- No macOS permission request, app/service restart, or productive installation
  was performed.
- After moving this session to the KiraBridge source worktree, a fresh tool-catalog
  search for KiraBridge operations (`apps.list`, `accessibility.inspect`,
  `keyboard.inspect`, `mouse.click`) found no native KiraBridge operation tools;
  general browser tools were the only matching controls. The read-only
  `opencode.list_mcp_resources({})` call returned exactly
  `{"resources":[],"templates":[]}`. ThreadDesk board readback is consequently
  unavailable here. A coordinator question was sent before that change (team
  message `tm-135584c2a08a4e8e82b2ad6db6d3b179`, returned `wake_state=waking`);
  no coordinator takeover or team-work start is confirmed from this session.
