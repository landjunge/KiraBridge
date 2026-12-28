# KiraBridge UI schema

This document records the current source contract for the macOS app and the standalone browser console.

## Layout and ownership

KiraBridge and KirOS build the same AppKit header from the desktop sources.
`FamilyProductStatus` supplies the installation and release state for the six icons,
the host version and the name buttons. `FamilyProductNavigation` owns the six
navigation targets. Its selection follows the visible workspace independently of
the host's version. `FamilyHeaderNotice` displays and announces short messages
without changing the width of the icon row.

`FamilyServiceControls` presents the status and optional restart action inside
`FamilyHeaderIdentity`. KiraBridge supplies its service state and confirmation
handler. KirOS omits both controls. `FamilyWindowToolbar` uses the window's
own actions for the magnet, settings, sidebar and inspector. Only KiraBridge
provides a permissions button. Window placement remains with `FamilyWindowMagnet`.

The native header reads authenticated `GET /api/control/status?view=header` on refresh.
It checks the dispatcher independently of the process inventory and counts all pending
approvals. Failed checks remain visible until a later observation succeeds. The browser
console keeps the full status response. A running dispatcher does not imply worker acceptance.

| Surface | Structure and owner |
| --- | --- |
| Mac archive setup | Finder opens `KiraBridge.command` in Terminal. The German or English prompt defaults to cancel. Explicit consent starts the existing visible desktop installer once. |
| Family header | The 100-point AppKit header centers six 44 × 44-point product icons and a row of six equal-width name buttons. Both hosts center a 36 × 36-point square in every slot. Each product uses the same 32 × 32-point interior and solid 2-point frame. The source rectangles in ProductHeaderView account for the original lettering margins. The TollGate G uses the same brand orange (#e77745) as its installed frame. Status colors affect only the frame. The installation and sync layers use the same frame geometry. A gray border indicates a missing app. Installed apps in /Applications retain their brand border. An orange border signals a newer compatible GitHub release and gently pulses every 3.2 seconds unless Reduce Motion is on. A successful ThreadDesk server sync or TollGate catalog sync briefly overlays the product border in green for 1.2 seconds. With Reduce Motion it stays solid for that interval. Each host checks fresh local completion markers every three seconds while visible. Check release metadata on opening the header and hourly. Double-click an icon with an orange border to confirm the update. Single clicks do nothing. Double-click checks published GitHub releases (including release candidates) and offers a compatible newer desktop app. Only explicit confirmation downloads and installs the package. Verify the GitHub SHA-256 digest, bundle identifier, version, architecture and code signature before replacement. Keep the previous app for recovery and never start or quit a product. Only the name buttons navigate. The name buttons use a gray surface, 12-point text, and a 25-point height. A thin product-colored border marks the active workspace. The separate AppKit component `FamilyHeaderIdentity` groups the 28-point wordmark, version, status indicator and optional restart button. Only the pink “Bridge” in the KiraBridge wordmark has a white 0.7-point outline. The host supplies the styled name, version, localized status and restart action. Confirmation and service control stay in the host. |
| Title bar and settings | The toolbar centers the Magnet button alone. The shared KiraBridge and KirOS header places the full bundle release directly below the wordmark in 11-point type. The independent `FamilyVersionLabel` keeps the running version visible. It turns orange only for an available host update, using the same release check as the host icon. The standalone console uses the running service version in the same position. Build identifiers remain available in About. Both sidebar toggles sit together on the right beside settings and the optional permissions control. The gear opens a native popover over the active view. Language and appearance apply to the native window and authenticated embedded console without switching products or closing sessions. **Open KiraBridge data folder** uses the local directory resolver and opens the returned existing folder in Finder. **Reset sidebars** restores sidebar visibility for the current KiraBridge or KirOS workspace. The action is absent in product views. The standalone browser console retains its own settings. |
| Desktop navigation | AppKit owns Workspace, Status, Inbox, and Tools. Workspace starts with the voice-assistant and CLI cards. Tools opens App cards, Apple apps, Terminals, or Keyboard; Status has buttons for Diagnostics and the Activity log, and agent sessions open from its team card. Returning from Status or Inbox restores the previous Workspace destination. |
| ThreadDesk in AppKit | Entry rows and link targets use a 3 × 14-point stripe derived from object kind and ID. Tinted rows indent the label 10 points, other rows 5 points. The selected document title uses its identity color, falling back to the accent when there is no selection. Titles and detail text remain visible. |
| Embedded sections | WKWebView displays the selected section, controls, live notices, and release identity. Native mode has one vertical content region. The browser header, tabs, sidebars, internal frame, and duplicate service status are hidden. |
| TollGate pilot | The Family header stays in the main KiraBridge window. The TollGate dashboard occupies the content area below it in a separate, non-persistent WebKit data store. TollGate owns dashboard controls, credentials, and data. Selecting KiraBridge restores its retained split view, including the inspector selection. Selecting TollGate again shows its retained dashboard. The KiraBridge toolbar opens the corresponding KiraBridge controls. |
| Desktop inspector | AppKit owns the selected agent ID. The right panel shows the selection's context. Activating a workspace card opens its properties in the center while the right panel keeps its current visibility. |
| Standalone console | The browser uses the same product order, title and status treatment. The name buttons wrap into two rows on narrow screens. Agent CLI cards live in the left sidebar, agent details in the right sidebar, and service controls under Diagnostics. KirOS opens within the Mac workspace. The browser shows where to open it. |
| Team work cards | The team console shows **Target session** (German **Zielsitzung**) and the exact `assignee_session` as wrapping plain text above the evidence disclosure. The target identifies the binding only. A receipt from another window cannot establish delivery. The browser authenticates as `local` and holds no CLI session proof. Only a writable local member sees **Claim work** for `queued_manual` or the result form for `accepted_manual` on their own unaddressed work without a Core task or CLI receipt. Server authorization remains authoritative. |
| Team messages | The browser sends the form once, clears its body and reply target, and keeps no pending message intent. The notice distinguishes a failed attempt, an unconfirmed attempt, a log entry and an unknown outcome. Reading history does not acknowledge messages. The recipient can explicitly acknowledge an entry. A linked answer or result may trigger one direct return to the original local Codex coordinator when its authenticated CLI session and assigned thread match. For a directly addressed KirOS question or work request, `offered` indicates a single-use 30-second opportunity to claim the request. Only the authenticated recipient session can consume it. The attempt notice does not confirm input acceptance. Only a matching turn receipt or a new matching Codex user item establishes acceptance. |
| Permissions | Approval and denial share one pending decision per task. Both buttons are disabled during submission. A missing reply triggers a read-only refresh and an unknown-outcome notice. A stale decision reports the state change. |
| Apple app catalog | Its own view in the standalone and embedded console (tab **Apple apps**; native **Tools → Apple apps**) with a read-only disclosure that is open. Showing the view loads the authenticated local inventory on demand. Search and evidence filters operate locally. Each app expands to show the installed build, recorded action versions and languages, evidence, and limitations. Reload replaces the inventory without launching an app. Filters and summaries wrap on narrow screens. |
| App cards | Its own view in the web console (tab **App cards**) and in the Mac app (**Tools** menu entry **App cards**), with a **Back to overview** button above the card disclosure, which is open. Above the list: a search field ("What do you want to do?", German or English), an app select, an effect select, card import and reload. Without a query or filter it lists the apps with their number of actions. Each app button and result row starts with a 32 px icon: the original icon of the installed app (rendered by this Mac, never shipped), one common terminal symbol for system tools, and a neutral square with the app's initial when no icon is available. The icon is decoration next to the app name; the app select stays text only. Results are one flat ranked list, 15 per page with **Show more**; each row shows a readable title, app, effect (reads, changes, deletes) and evidence status, and says when only partial matches exist. Opening a row loads its description: app version, overwrite behaviour, why it is unavailable, possible macOS automation prompt, and one field per parameter with a readable label and how the object is named (absolute path, exact name in the app, identifier from the app), unit and bounds; where another action of the card supplies valid values, a button searches for it. **Fill in example** appears only for examples App Atlas tied to a test plan. **Check** (`appcard.preflight`) validates values and roots and reports file targets without running anything; **Run** submits one `appcard.run` task under the normal permission and approval rules. The result line distinguishes done, waiting for approval, not done and unknown outcome, names a success as the app's reply that was not re-checked, and never repeats an unanswered request. Card identifiers and route kind are under **Technical details**. Cards that could not be taken over are listed below the results. Below them, **Websites** lists every website with prepared functions once, collapsed, under the headings Social media, Communication, Marketplaces, Creative & media, AI & development; empty headings are left out. The search field goes through all websites regardless of heading and opens the matches; the effect filter applies, and choosing an app hides the section. Each function shows its effect and how far it was tested. Nothing is run from here: the assistant does that. |
| Ways back (native app) | The **Workspace** tab always opens the overview, also from a tool view. The **Tools** menu names every place directly: Workspace, App cards, Apple apps, Terminals, Agent sessions, Keyboard, Diagnostics and, last, the Activity log (own window). Its title shows the open place. On Status, the tile **Agent sessions in Terminal** counts the CLI sessions of a complete terminal inventory, not configured profiles or services, and opens Agent sessions. Agent properties offer **Back to overview**; with the details column visible, its **Settings and rights** button opens those properties. The main console view shows file choosers and confirmations (card import, keyboard editor). |
| Tool views and Status (web and native) | App cards, Apple apps, Terminals, Agent sessions, Keyboard and Permissions are views of their own with **Back to overview** at the top. Diagnostics and Activity log belong to Status (web: buttons on the Status view, no header button or Doctor tab; native: buttons on the Status page); Diagnostics has **Back to status**. Agent properties: the summary links to the terminal, settings and rights; **Configuration** shows configured model, effort, CLI sandbox, program, configured provider tools and the choices for the next launch; **Rights & capabilities** shows approval level, capabilities and folders of the accounts bound to the profile, or says that none is bound. Permanent values are displayed, not edited. |
| Activity log | Tools opens the fixed local activity-log route in a separate window on the same console data store. The standalone console offers its own log link. |

The accessible service indicator measures 14.5 × 15 points on Mac and 5 × 5 CSS
pixels on the web. It is gray while the state is unknown, yellow during maintenance
or paused admission, and red when the service reports an error. The circular Mac lamp pulses
green every 3.2 seconds when ready. The web indicator stays solid when ready.
During work the Mac pulse accelerates to a 1.7-second cycle, using the
existing task, message and team-work counts. Reduced-motion mode uses a solid
indicator. The status has a tooltip and accessible text. The native restart arrow is centered on the indicator in its 26 × 28-point button.
Restart keeps its existing confirmation and uses the existing restart path in each host.

## ChatGPT return channel

Browser and desktop cards filter speech and text checks by device. Both open the same setup and repair panel. The optional Showbox help picker links the user to this path. A verified subscription hides the setup prompt. A probe-only receipt never enables wake. An interrupted sender preserves the pairing. See [setup](CHATGPT-RETURN.md) and [RC101 evidence](ui/rc101-followup/README.md).

The authenticated overview in the embedded Mac console and standalone browser
places the return channel below the voice cards. Its controls wrap at narrow widths.
The platform label identifies the sender. Sign-in and subscription renewal belong
to ChatGPT. The assistant provides a copyable, prefilled message for the intended
chat, with a selectable text fallback when clipboard access fails. The console lists verified subscription ID suffixes for the current
pairing because the host does not supply a chat directory. Choosing a different
target clears consent. Sending a single probe requires explicit consent. After a
bound payload receipt, the user confirms the eight-digit code shown in the chat.
Only the server's confirmed state marks the pairing as received. The overview
automatically rechecks the same binding without resending the probe. Forgetting
the local pairing does not manage ChatGPT credentials or task subscriptions.

## Showbox campaign panels

The standalone console can expose a Showbox tab in each side panel. Each tab
switches between that side's regular content and its Showbox player; the
per-side **Showbox tabs** settings toggle visibility. Tab selection and the
visibility setting are stored per product and side. The tabs use accessible
`tablist`/`tab` roles and ArrowLeft/ArrowRight/Home/End navigation.
Campaign feed requests start when the Program tab is selected; a previously
selected tab is restored and may refresh immediately.

The player offers previous/next campaign, play/stop, mute/unmute, and a
**Manage campaign** disclosure with the server-feed selection and explicit ZIP
import. The feed and media requests are anonymous read-only GETs to the
configured Showbox origin; the page does not send console credentials or a
referrer. In the standalone console, the player runs in a loopback `localhost`
frame separate from the authenticated `127.0.0.1` console document. The root
console CSP permits only that local frame and same-origin connections; the
panel CSP also admits the fixed GitHub raw path for KirasShowbox main/stories text pairs.
The iframe cannot access the parent document or its console storage. The trusted
first-party panel code does own its separate campaign store and can navigate its
own frame, so this is not a hard navigation sandbox for compromised panel code.
Package identity, sizes, formats, media hashes, and project fields are validated
before display.
Imported campaigns are stored in the local panel storage context for that
product and side; browser and native WebKit contexts are not implicitly shared.
In the standalone console, deselecting Showbox or collapsing its side unloads
the iframe and stops polling; reopening it restores local data and refreshes the
feed. The player also pauses animation and video when its document or viewport is
hidden. The local `/showbox-panel` route serves the same player to compatible
native Family hosts with validated app/side query values.

Native app (family decision 09.12.2026, work plan `7bb627e45ec3`, overall design
ID `d08b73529010`, #811): each sidebar has a 34-point `FamilySidebarBar` at the
top of its column. Two equal 25-point buttons switch the panel independently.
KiraBridge uses Agents on the left and Details on the right. KirOS uses Teams
and Team details. The second button reads Showbox on both sides, with the
side identified in the tooltip and accessibility label. The active button
uses the current workspace accent only for a 1-point outline at 50% opacity.
The fill stays neutral. Product names, action segments and collection buttons
use the same rule. Icon status frames retain their independent colors.

**Settings → Showbox tabs** hides the row for the active workspace and side
and restores the regular content without a gap. Each host stores row visibility
and selection under `family.showbox.<app>.<side>.enabled` and `.selected`.
Existing side-only settings remain read-only defaults. With no saved choice,
the first visit still shows the introduction. Collapsing the sidebar preserves
the selection. Changing workspace restores its choice and unloads the previous
player before loading a new one.

Wait for a nonempty sidebar layout before loading the player. If the document
still has no visible text one second after loading, reload the panel once. A persistent
empty page, navigation failure or terminated WebKit process offers a local
retry in that sidebar. Compact buttons inset leading symbols by up to 8 points. The Tools menu keeps its name on the workspace overview.

The player is the `/showbox-panel`
page on the `localhost` panel origin (query `app` = `kirabridge`, or `kiros` while
the KirOS panels are active, plus `seite`, `lang` and `theme`) in a WebKit view that
refuses any other navigation. It exists only while its tab is selected and its
column is visible: selecting the regular tab, collapsing the column or hiding the
tabs unloads it and stops its polling. Language and appearance reach a loaded
player without reloading it. The native fixture
[`tests/test_family_showbox_tabs_native.py`](../tests/test_family_showbox_tabs_native.py)
covers defaults, selection, the KirOS app switch, unloading, gap-free layout,
persistence and the URL rule without network or console access; the packaged app
and the live feed are not part of that test.

The KiraBridge service dot sits immediately before its status label. At narrow
widths the pair moves to the right of the lower header row. The compact text
bounds reserve room for the localized glyphs and AppKit's drawing margin
without shifting the product controls.

Product colours reflect the running KiraBridge app and matching product bundles
with an executable in `/Applications` or `~/Applications`. The app refreshes
installation indicators when it becomes active. The standalone targets submit their
catalog IDs to the authorized window broker even while the embedded console is
loading or unavailable. The WebKit bridge continues to bind its request and
response to the owned console document. The broker opens the exact registered
bundle on a cold start and focuses the same process when it is already running.

The TollGate name button uses the broker by default. For the macOS pilot, set
`KIRABRIDGE_TOLLGATE_PILOT_HOME` to a canonical, private test home outside
the account home. Place an owner-only `family-tollgate.json` alongside the
test home's Family registry with schema `kirabridge.tollgate-embedding.pilot.v1`
and `binary_sha256` containing the exact signed `TollGateHost` hash.
The code seal covers the bundle, including its reference to an external Python
runtime. That interpreter and its dependencies use the existing host trust.
The test registry and policy authorize the KiraBridge host and TollGate bundle.
The pilot uses the existing TollGate layout `~/.tollgate/User` inside that
test home. The host checks for a running TollGate owner before spawning the
registered helper, then binds its dashboard to the helper's authenticated-mode
IPv4 loopback instance. When a standalone TollGate owner exists, the pilot
leaves that instance alone and the header tells users to use it. If KiraBridge
cannot complete the owner check, the header reports the uncertainty. Selecting
KiraBridge or KirOS hides the dashboard and keeps the same helper running.
The KirOS PTY keeps its existing lifetime. An initial dashboard load failure
or loss of its WebKit content process releases the helper and restores
KiraBridge when the dashboard was visible. Quitting KiraBridge closes the
helper's lifetime pipe.

### Shared window layout contract

The [interactive layout reference](family-window.html) models KiraBridge and
KirOS with sample data. Open it locally from the checkout. The other four
targets are inactive. No service, installer, session or application is invoked.

The reference uses logical units (points on macOS, device-independent pixels
on Windows). Keep native window controls on their platform. Below the toolbar,
reserve the 100-unit Family header and a single 34-unit application action row.
Center the action group on the full content width, independently of either
sidebar. Each product supplies its own localized actions, selection and
handlers. The sample labels illustrate placement only. Keep contextual
commands with their content. A collection selector can occupy the same row.

Each visible sidebar starts with its own 34-unit row of two equal buttons.
The first restores that product's regular panel (Agents and Details for
KiraBridge, Teams and Team details in the KirOS example). The second
selects Showbox for that product and side. The reference keeps each choice
for the lifetime of the page, including across product switches and panel
collapse. Switching either side leaves the main view and opposite side intact.
The example cards are local. Native player behavior is described above.

The navigation sidebar, main view and inspector start at the same vertical
position below the action row. Reserve 670 units for the main view and 292
per panel plus the platform divider. Fit the left panel first, then the right.
Temporary collapse must preserve the user's panel choices. When switching by
name, restore the destination's selection and panel choices together, preserve
live sessions and retain the outer frame in Magnet mode. Icons keep their
independent installation and update behavior.

The macOS AppKit host uses `FamilyActionBar` for one centered control group
below the header. Switching groups preserves the owning controllers, their
selection and their action targets. Placement is independent of panel width.
The window controls and header remain available while the group changes.

| Surface | Actions in the row | Controls kept with their content |
| --- | --- | --- |
| KiraBridge | Workspace, Status, Inbox, contextual Refresh and Tools | Diagnostics, activity log and inbox filters |
| KirOS | Team selection, New session and available launcher or original-view actions | Terminal tabs, layout, pane actions and profile properties |
| Embedded ThreadDesk | The existing collection bar occupies the same row | Thread and document controls |
| Embedded TollGate | The dashboard supplies its own navigation. No extra row is reserved. | Dashboard controls |

Standalone app windows still own their own user interface. The layout contract
is independent of AppKit. A native, web or Windows implementation can use its
own controls and localization. Keep authentication, account state, data
access and action handlers in the owning app. Do not copy a product's actions
into a shared dispatcher. Standalone KirOS workspace embeddings without the
Family window (including Tauri) retain their inline tools.

### Main frame

In KiraBridge and KirOS, `FamilyMainFrame` uses the adaptive surface color
and reserves 16 points at each side and 12 above and below the content.
The split view controls the available width. The embedded console fills the
column and applies the same padding once within the scrolling web content.
A standalone browser keeps its own layout.

`FamilyMainNotice` centers the console loading and error messages and the
empty KirOS canvas. The host supplies localized actions. Retry appears after
a console failure. Empty lists center their notice, while a failed refresh
with cached data keeps the rows visible beneath a warning. Terminal failures
remain inline so the user can still work in other panes. The host retains
the existing web view, page selection, profile and terminal sessions across
workspace and sidebar changes.

### Shared window surface

Use the same adaptive surface for the header, action and collection bars, both
sidebar bars, main frame and footer (dark #1A1C20, light #FFFFFF). Both side
columns use regular split view items. A macOS sidebar material on only one
side changes the button fills and text contrast. Compare like selection and
hover states on the left and right. Keep the system title bar native.

### Window status bar

`FamilyStatusBar` reserves 26 points across the bottom of the native window,
below the three columns. Its center stays aligned to the window as panels
collapse. KiraBridge shows the local console endpoint on the left. The center
reports console loading or errors, then the existing dispatcher state once
the console is ready. KirOS shows the selected team or single-user mode and
summarizes the selected profile's observed local processes. A running process
does not imply model activity. Embedded product views supply their own title
and leave the activity field blank when no status is available.

The right field starts empty. It shows the newest successful sync marker
observed by the existing icon monitor during this window session. ThreadDesk
uses the status file modification time and TollGate uses the catalog's
`last_ok_at`. Hover for the full date and time. No additional polling,
network calls or history storage are required. The HTML reference displays
example values only.

Run `python -m pytest -q tests/test_family_terminal_host_native.py::test_family_layout_offscreen`
on macOS to check layout without opening a window or starting a terminal.
The separate terminal integration test opens a visible window.

### Native window geometry and Magnet mode

The primary macOS window opens centered in the main display's usable area, using
its saved size when available and otherwise the default size, widened so that
both side panels fit next to the center; it does not expand beyond the usable
area, and the title bar remains visible. When Magnet mode is on, the KiraBridge
window publishes this startup frame as the shared frame, so participating Family
windows follow it; it does not adopt a smaller stored peer frame. The KirOS app
adopts the shared outer frame when a participating Family window is already open. In this host the Family header is 100 points high and each open sidebar is
292 points wide.
Auxiliary windows and the embedded KirOS workspace remain inside their existing
window lifecycle.

The centered toolbar icon is green while Magnet mode is on. The default is on.
While it is on, only the foreground primary window publishes moves and resizes;
each participating Mac app applies the shared outer frame to its own window.
Turning the mode off allows separate geometry. Turning it on publishes the
frame of the window whose title bar received the click.
KiraBridge can show the native ThreadDesk work area below the Family header.
For external targets, KiraBridge and KirOS use the name buttons to open or
focus the matching Family bundle through Launch Services
without hiding or repositioning other windows. KirOS opens its standalone
app; without one the Tauri Dock shows a notice. The authenticated WebKit switch continues
using its existing request contract.

The shared file is `Window Magnet/state.json` in the KiraBridge Family
application-support directory (or `KIRABRIDGE_FAMILY_HOME`). Its version-1
snapshot contains `version`, `revision`, `enabled`, and an optional `frame` with
`x`, `y`, `width` and `height`. Coordinates are outer window points in the
AppKit global desktop coordinate system, with a bottom-left origin. Writers
take an exclusive flock on `Window Magnet/state.lock` and atomically replace
the snapshot after a change. Each app watches that directory and updates its
own native window. A frame on a disconnected display is ignored. The normal
minimum outer window size is 820 × 640 points, limited by unusually small
displays.

### KirOS in the family window switch

Owner decision 10.12.2026 (work plan `7bb627e45ec3`, design `d08b73529010`): KirOS is its
own family app. The window broker accepts `kiros` as an **optional** sixth product: a
registration with the five required products stays valid unchanged, and `kiros` is
switchable only when its bundle (`de.netzwerkpunkt.kiros`) is registered. A request for an
unregistered `kiros` fails with `family_target_invalid` and no window effect. The window
choreography binds `kiros` only when it is registered. The change takes effect after the
signed native broker is rebuilt and installed; running registrations are not rewritten.

### Tauri review target

The macOS Tauri target in `integrations/desktop/tauri` is a separate review and
release-candidate host; the ordinary AppKit companion and installer keep their
entry point. The AppKit window and Showbox behaviour above remain authoritative.

Tauri preserves the same opt-in pilot. The host checks the active, authenticated
main console and presents the dashboard in its own native view. **Return to
console** restores the previous workspace and its panes while retaining the
pilot session. Close and Quit await cleanup of that owned session through the
existing native shutdown callback. The ordinary TollGate dock action still
uses the standalone broker.

The Tauri target keeps the authenticated Browser console in the center while
native Family features are migrated. Its native strip owns two Showbox
selectors with off, closed and open states for the current workspace. The
console keeps its regular Browser rail content and omits the duplicate
Browser Showbox controls in this host. The side slots sit beside the console,
shrink with the window and preserve a 480-point center area. A retained
WebView belongs to one app and side. Switching between KiraBridge and KirOS
presents only the active views and preserves the other views' document state.
The players load `/showbox-panel` from the same `localhost` panel origin as the
AppKit tabs, separate from the authenticated `127.0.0.1` console, and use the
persistent default WebKit store. Only the owning top-level document can open
the side's ZIP chooser. The Showbox views carry no native command capability.
The Tauri selectors keep their own per-product, per-side preferences
(`family.showbox.<app>.<side>.visible` and `.open`). The AppKit host uses
separate keys for the same two choices.

An open Showbox in the Tauri window takes the place of the regular panel on
its side. The other panel follows its own preference. The normal panel control
is unavailable while its Showbox is open, and closing the Showbox restores the
saved choice. Tauri uses the full window width for the panel breakpoint. The
standalone browser uses its own viewport.

The KiraBridge console's existing **Protokoll** action opens a separate native
window with the current signed-in console session. Invoking it again reloads
and brings the same log window forward. The console workspace stays open.
The log window allows only the owned protocol document and has no Tauri
command access. Losing the console session closes its log. The protocol asset
and revocation wiring are covered by `tests/test_tauri_console_protocol.py`.

The existing Family Dock opens the local KiraBridge work area in the Tauri
window; Reopen raises the retained main window. KirOS is its own Family app:
its Dock entry (name or icon) uses the Family broker; when no KirOS app is
registered or installed it shows a "not installed/registered" notice (no local
fallback in the Tauri console). The five standalone targets (including KirOS) use the
installed Family broker. Only the
authenticated main console can present a catalog ID. Starting a switch
requires a fresh session check for the same document. The Dock reports focus
after a verified broker receipt and blocks retries after an uncertain result.
The installed system worker uses the same native broker as AppKit and is
selected before Wry by the sole internal `--system-operation` argument.
Review bundles refuse both startup routes before loading owner settings.

The authenticated Tauri KirOS work area mounts the original native workspace
under the Browser console and beside its Showboxes. Its team editor, pane
layouts, session tabs and detach/reattach controls share the AppKit controller
and the existing compare-and-save workspace file. A concurrent change refreshes
the saved state and leaves the next choice to the user. The selected pane can
verify the installed launcher and its sealed terminal resources. Workspace
switching retains the owned sessions and hides their inactive surfaces.
Terminal input follows the exact selected pane in its active window.
**Send** inserts text into the current CLI field, including during an active turn.
If the field contains a draft, verified insertion refreshes the displayed terminal
and asks the operator to review the combined text. Only a separate **Return**
submits that draft. The observed field and native identities must still match.
Close and Quit await each owned terminal and report unconfirmed cleanup.

**Results** opens the shared native KirOS result inspector alongside the console.
It reads the selected team's work folder and offers Quick Look and Finder for
the selected file. Changing teams refreshes the inspector. Leaving the
authenticated KirOS work area closes it. The right Showbox retains its own
view and settings.

<a id="kiros-original"></a>
### KirOS read-only Codex original

The macOS **Codex original** (**Codex-Original**) control opens a temporary
read-only view in either layout without switching modes or taking focus.
Its local WebSocket accepts up to 8 MiB per message with a one-frame queue. Oversized responses yield unknown. The input and delivery limits remain unchanged.

- **Side by side** (`horizontal`) keeps all terminal columns and dividers at
  their existing widths and positions. The original occupies a full-width
  row below them, using 40% of the available height up to 300 points. Six
  occupied terminals keep their six slots and five dividers.
- **Grid** (`grid`) appends a cell after the terminal cells.

The selector offers the exact thread and session IDs from the existing
`[visible_handoffs.native_codex]` binding in the active local `config.toml`.
No additional file is needed. An existing private team-specific
`kiros-original-<team-uuid>.json` pin takes precedence. An invalid pin
blocks fallback to another session. The first step verifies the host
generation without listing or reading threads. The operator checks both
IDs and chooses **Show original** (**Original anzeigen**) for their own
session. The first verified read pins the working directory in memory.

**Close original** restores all terminal space. Changing teams, leaving
the supported layouts or losing presentation authorization invalidates
the selection. Worker counts, recipient bindings, saved pane IDs, running
PTYs and detached windows remain independent.

The two Codex IDs are independent of the ThreadDesk thread, Bridge team
and CLI window IDs. No worker enrollment, return route or messaging grant
authorizes a view. Only the active installed release invokes the isolated
reader. It verifies the local peer, root identity, working directory,
selection and generation before and after the read. The reader never
starts a session, resumes a thread, sends terminal input or initiates a turn.

While visible, the cell refreshes five seconds after each successful
read. It replaces its content with up to 12 public assistant messages of
2,048 characters each from the latest turn. Only `agentMessage` items in
`commentary` or `final_answer` are eligible. User text, private items,
reasoning, tool traffic and raw errors stay out of the display. The helper
returns only the filtered frame. No transcript is persisted. An empty
public response is distinct from **Unknown** (**Unbekannt**). A missing or
changed binding, unloaded or ambiguous root, timeout, changed host generation
or inconsistent turn clears the frame and requires a fresh selection.

### KirOS team workspace

Linked teams display directly addressed messages and their acknowledgement in
the addressed worker terminal. For a fresh, authorized message, the existing
team turn claim permits one submission to the current empty composer. KirOS
checks the inserted draft before Return. The acknowledgement is written by the
recipient session through the existing team channel.

The KirOS transport in session_catalog lists each owned terminal's current
pane ID and PID, including sessions in other teams. The normal session_read
tool reads that exact terminal without changing focus. The normal
session.input operation accepts literal text and supported CLI commands.
Use submit=false to stage input, then read the current cursor and send a
bound Return. A PTY write is an input receipt. Read the resulting terminal
output to verify the command's effect. A replaced process or changed composer
requires a new observation.


The team editor can save a team with zero or one explicitly selected coordinator. It starts with no worker rows. Each row shows CLI, role and model. The model picker uses the read-only TollGate catalogue intersected with existing compatible launcher routes. A new or changed route needs an explicit model selection. An existing unmodified model can be displayed during a catalogue outage. Saving a team only changes team data. Credential access stays unconfirmed when no 4AllPass presence read is available.

In the Team editor, a saved member’s model menu uses that workspace and member ID. A named OpenRouter access shows only the member’s permitted models with current TollGate pricing. Under the model field, the account ID precedes the stored balance or an unavailable message. The balance tooltip includes the time of the stored snapshot when available. The editor offers models with confirmed pricing and requires a confirmed named access for paid models. Labels show free or paid status and USD input/output prices per million tokens. Saves use the original model ID. Confirmed model changes apply to the next routed turn of the existing KirOS worker. For a native external CLI, the model menu describes its configured launch route. OpenCode Zen and OpenCode Go require distinct TollGate provider entries. A missing matching provider leaves the selection empty, even when the other provider lists the same model ID. Applying a change inside an already running external CLI requires that CLI’s own session support. The editor locks the CLI for an active session and the launch model for an active external CLI when KirOS has no verified way to apply it. The save path also checks the current session state so a stale editor cannot change the launch model of a newly active external profile.

KiraBridge uses the same workspace for voice or text. The linked-team read returns the KirOS workspace ID, revision and saved model per profile. Voice and text can read the same TollGate choices as the editor. Team setup requires stable workspace and profile IDs and an explicit roster. Creating or adding a profile through MCP requires a confirmed free model for an unbound profile. A team owner can add a named OpenRouter access to a KirOS profile by supplying the approved account ID and expected price. Before saving, the owner can call `team_kiros_models` with `workspace_id`, an unused `member_id` and `account_id` to quote that proposed KirOS access. For an existing worker, omit `account_id` to read the saved access. KiraBridge checks the exact workspace and member against the existing route before saving. The request creates neither a provider call nor a budget increase. Adding a profile uses the revision read before the request. A newer edit in KirOS requires a fresh read. Requests to create a team or add a profile return saved metadata. A terminal start and acceptance by the target session are separate actions. On macOS, the linked-team read supplies stable Accessibility identifiers for the profile row, its session tab control and the existing start button when the profile has a saved model. The start identifier binds the selected CLI, role and model. A caller reads the selected workspace and exact member ID before opening the profile’s session controls. The authorized macOS Accessibility operation can press the matching control once. KirOS checks the saved profile again before proceeding and requires the visible terminal. Read the session ID back separately. If a save or start is uncertain, read the assigned IDs before any further action. A repeated save can confirm an unchanged object while it exists. An explicit deletion changes the scope and requires a new user request.

The KirOS name button focuses the running standalone KirOS when present. Otherwise it opens the standalone app from the active versioned release. Standalone KirOS has one owner per macOS user across release folders. The retained workspace can also open inside KiraBridge. Both use the same saved teams and layouts. A worker start reuses its existing pane when possible. Before preparing and immediately before launching the CLI, the terminal must be visible in the foreground workspace.
Opening it displays the saved teams and pane slots. The target uses the existing
KirOS artwork, active-installation receipts, bundled launcher and xterm.js.
The native app verifies the active release again before each explicit CLI start. The standalone app skips console login and opens directly in KirOS.

The macOS release contains both signed native bundles under the same versioned
release: `native/KiraBridge.app` and `native/KirOS.app`. Their manifest descriptors
and complete file hashes pin both to the same source commit and architecture.
KiraBridge opens the active release's KirOS bundle directly; it does not replace
or remove a separately owned `~/Applications/KirOS.app`. A running KirOS from an
older release remains open, and its versioned release is retained until that
process exits. Rollback switches the active release pointer, leaving the previous
KirOS bundle available with it.

`python scripts/build_desktop_app.py --out /private/path/KiraBridge.app --kiros-out /private/path/KirOS.app` still builds both signed local candidates from the same commit. The workspace app has its own bundle identifier `de.netzwerkpunkt.kiros` and takes part in the same window magnet. Launching CLI panes requires the verified active KiraBridge and KirOS runtime installation.

| Control | Behavior |
| --- | --- |
| Team menu on the left | Switch teams or choose **New team**. The selector in the Family action row stays visible with either sidebar tab and in properties. Teams with matching names after trimming and case folding use numbered menu labels. Their saved names and identities are preserved. |
| Single-user mode | The empty workspace offers **Add solo worker** and **New team**. The selector lists saved solo workers. **Edit profile** changes the selected worker in place. Confirming CLI and model saves a local worker card. The card opens properties with a separate visible start action. The center workspace selector switches between single-user mode and teams. |
| Paste into a visible terminal | **⌘V** inserts clipboard text into the active terminal. Sending the input is a separate action. Multiline text requires bracketed paste support in the foreground CLI. |
| Team editor | **Add worker** adds a profile with a CLI, model and role. The model column has a fixed width. **Show costs** reveals pricing below it. Availability guidance appears next to the picker. A worker can be assigned as coordinator. **Show optional links** reveals the existing ThreadDesk and KiraBridge link fields. A running pane retains its CLI launch settings. |
| Session tabs and **New session** | Select an existing pane or start a session from a saved team profile. The start menu shows CLI, model and role. A saved empty pane starts on request when its profile has an explicit model. A profile without a model prompts the user to select one in the team editor. Closing a running pane asks before ending its child. |
| Layout | Single, automatic grid, horizontal split, vertical split or free placement. Drag split dividers to resize and drag the title and resize grip of a free pane to move or resize it. |
| Maximize and detach | Maximize one pane within the workspace or move its existing terminal to a separate KirOS window. Closing the separate window or choosing Reattach puts the same view back. |
| Session status | Shows start, process lifetime, window placement and exit/cleanup status. **Copy session ID** uses the exact KiraBridge identity when available. Model-turn readiness and completion require separate provider evidence. |
| Left sidebar | A shared team selector retains the selected KirOS team across KiraBridge and KirOS. In KiraBridge, **All agents** shows the compact agent cards. A selected team shows compact member cards with a CLI-specific border, model and role controls. Activating a member opens its properties in KirOS. The card displays the saved launch role. **Change role** opens the editor for that member. The sidebar indicates which products have links. |
| Native Bridge session proof | After a successful PTY spawn, the native owner reports the child PID and kernel birth time once. The local helper verifies the boot, PID, birth, parent and process group against the original team, member and Bridge session reservation under the KirOS registry lock. Both sidebars show an unverified process until the exact receipt matches the owned child. A changed reservation or generation cannot confirm a launch. Switching views, reattaching and refreshing never retry the report. No process identifiers or terminal data enter the web view through this check. |
| Profile status in both team sidebars | Each member card groups the selected team's panes by profile ID. It distinguishes no local session, saved layout only, starting, running, running in a separate window, closing, ended and unverified. Only the owning workspace's launch identity and lifecycle callbacks provide process evidence. Multiple panes show counts by state. The tooltip and accessibility value include the full summary. **Work unverified** stays separate because a running process cannot establish a model turn, readiness or completion. The status reads no terminal content and adds no action. |
| Right sidebar | Shows the current team setup hint or selected agent profile and recent files from the active team's work folder. Quick Look previews supported files. |
| KirOS properties | Overview shows the saved profile. Configuration opens the Team editor. Sessions lists the member's panes and offers the separate **New session** action. Communication shows whether a Team link is saved. Permissions offers access to the existing KiraBridge permissions when available. **Back to terminals** restores the workspace, including selected pane and running PTYs. |

Family decision 09.12.2026 (work plan `7bb627e45ec3`, overall design ID `d08b73529010`, provisional pending visual acceptance): left and right sidebars share one fixed width across all six apps, set to the largest width an actual sidebar needs. The center keeps 670 points, so one sidebar fits from 962 points of window width and two from about 1254 points; narrower windows collapse the panels automatically. The two KiraBridge and KirOS sidebars have a fixed width of 292 points and use the Family title-bar controls. Each workspace remembers its visibility independently. Narrow windows collapse panels as space requires. Grid and split panes share the available terminal canvas.

OpenRouter model choices use the KiraBridge route policy intersected with the
read-only TollGate `tollgate.kiros.v1` capability catalogue when that pinned MCP
peer is available. `agent_inventory` includes the source revision and freshness
in `model_catalog`; missing or stale TollGate data is not reported as live
availability. In that case the standalone local route-policy choices remain
available and the catalogue status stays explicit. Paid OpenRouter execution
uses TollGate's current official USD price rows; missing, stale, or unsupported
price data is rejected before the provider request. CLI executable/ACP model
availability and model-catalog metadata remain separate observations.
KirOS uses its green product accent for active module and session tabs.

The native collection bar supports K1, K2, and K3 for product views that provide
collection data. It stores the visible tabs and current tab independently for
each product. **Choose tabs** toggles visibility and keeps at least one tab
available. The product-opening command delegates to the existing product-window
action.
The selected tab uses the corresponding product accent. The bar stores view
preferences only. The product controls membership and access to records. The
TollGate test-home pilot continues to use its existing dashboard and navigation.

### ThreadDesk work area

The ThreadDesk header target opens the native read-only work area when the local
console is ready. Its left panel searches marked threads and boards from the
active K1–K3 collection. The middle panel reads the selected original. The right
panel lazily expands typed and authorized dependency records, including Library
file relationships. The shared title-bar controls toggle the two side panels.
Both panels have the fixed Family width (the same 292 points as the host panels)
and are not user-resizable; the dividers offer no drag area. ThreadDesk saves each
panel's visibility as a local ThreadDesk view preference. Widths chosen with
earlier releases are no longer used. The document keeps the Family center minimum
of 670 points. A narrow view hides panels automatically (one panel fits from 962
points of width, two from about 1254 points), and widening restores the chosen
visibility. The outer window and the selected record stay in place when either
panel is toggled.
**Open ThreadDesk** opens or focuses the original workspace. Opening the selected
record in that workspace is pending. Mark changes belong to ThreadDesk's original
interface. In Tauri, the same native view occupies the existing embedded
product slot. The native **Return to console** action restores the previous
console view. Both side-panel controls continue to act on ThreadDesk's own
panes while its workspace is visible. The standalone command continues to use
the registered window broker.

The authenticated console uses three read endpoints under
`/api/family/threaddesk/`. The `collection` query accepts a `slot`. The `links`
query accepts a `kind` and an exact `id`. Both accept an offset and bind subsequent
pages to the observed `workspace_id` and ordered-result `snapshot`. A changed
snapshot requires a fresh first page. The `document` query accepts an exact
thread `id`, its `workspace_id`, a `board` flag and an entry offset. It provides
bounded thread text and paged board entries. Existing operator authentication
and ThreadDesk read policy cover all three endpoints. The native view treats
responses as text and discards results from prior selections. A peer without
the product read commands shows an unavailable state with the original app
still accessible.

The macOS package records the ThreadDesk source commit in its release manifest.
Its desktop pin in `scripts/build_release.py` supplies the collection and
dependency commands. Historical CI fixtures keep their own ThreadDesk pins.

KiraBridge stores launch profiles and layout in `kiros-workspace.json` in its
resolved config directory. It saves the selected team and pane, mode, ordering,
split weights and free frames. Detach and maximize are live view states. The app
keeps one Darwin PTY and one renderer for every running pane across team, layout
and Family switches. Quitting the host ends its child processes. Relaunching the
app restores the workspace layout, with pane starts under user control. The
existing KiraBridge terminal controls continue to manage external Mac terminals.

A team works under `work/kiros/<team UUID>` in the resolved KiraBridge Family work
directory. The legacy layout uses `~/.local/share/kirabridge/work`.
The native launcher uses a configured interactive CLI profile for Codex, Claude,
Qwen, Grok Build, or the bundled KirOS chat. An explicit model uses the CLI's
native model flag. The child receives terminal bytes directly. KiraBridge issues
a session identity for a configured CLI principal and releases the identity
after the PTY child ends. Claude and Codex with bridge tools enabled get their
existing MCP connection with that identity. Other CLIs can use the credential
through the existing local client when supported. Team roles in the editor
belong to the saved launch profile. KiraBridge Team still owns message routing,
roles, and work records for a linked Team.

The `kiros_workspace` gateway is also the bridge to the portable KirOS session
host. On `prepare` it records the issued `cli#N` identity in the shared KirOS
registry (`sessions.json`) with the member id and an `owner` (`swift` for the
native surface, `python` for the headless supervisor); `end` drops the record.
The native surface keeps its own PTY. The Python host returns an existing
session for the same team member, including sessions still starting. The native
launcher reports an existing assignment in the workspace; the original holder
keeps the terminal. The shared registry treats each UUID identically in either
letter case and accepts one session claim per member. The launch behavior for
an older or missing optional KirOS registry follows the earlier release.

The one-shot Codex app-server pilot has a separate process and durable ledger.
It supports an exact addressed Team message, one verified response and ACK.
The interactive panes expose process state. Their provider turn events and
automatic Team delivery are separate integration work.

The desktop bridge accepts known section IDs, bounded agent IDs and display fields, and the light or dark theme from the main frame on the fixed loopback origin. Existing console operations and authorization govern starts, role changes, permissions, and terminal or keyboard actions.

Run the [native workspace fixture](../tests/test_kiros_workspace_ui_native.py)
for PID, pane and renderer identity across layout and window transitions, plus
the [Family header hand-off fixture](../tests/test_family_terminal_host_native.py)
for the attested launcher, cwd, native bytes and identity cleanup.

See [the window and route bridge](../integrations/desktop/main.swift), [the center controller](../integrations/desktop/FamilyCenter.swift), [the console page](../src/kirabridge/console_assets/center.html), and [the native-mode styles](../src/kirabridge/console_assets/family-console.css).

## Agent sessions

Team composition uses the KiraBridge role catalog. The selectable team roles
are coordinator and worker. Existing reviewer and observer assignments remain
readable. The housekeeper has global scope and is outside team composition.
Role selection preserves the independent CLI and model fields. Session identity
and managed session evidence are separate from membership. The catalog is
available through `kirabridge team roles [TEAM_ID]` and the KirOS facade.
See [Role profiles](ROLE-PROFILES.md) for the readback and extension contract.

For owners and coordinators, the read-only Team status includes
[Codex thread evidence](TEAM-CONTRACT.md#codex-thread-evidence) separately
from the inventory and handoff candidates. Keep the local CLI ID, provider
session and thread ID distinct. A timestamp belongs to the stored observation.
Missing values and live state remain unknown. The list adds no controls.

The [rollback-compatible observation schema](TEAM-CONTRACT.md#session-observation-rollback)
keeps the optional thread ID separately per work ID. A missing row is valid
for observations written by older versions.

**Agent sessions** (team card on Status) shows the selected team's provider observations, local CLI session
identities, and processes observed by the terminal catalog. A finished Team turn moves to
**Session archive** once the sealed Core result also establishes that its dedicated process
ended and the provider session has no current slot, open claim, or coordinator handover.
A reusable or unresolved provider session continues to appear in the workspace.
The Team view lists the latest 100 entries of each group. Earlier records remain in Team Work.

Local CLI identities remain unverified until their own native launch has a process
generation. The macOS background check archives the identity after two complete host PID
observations prove that exact generation ended. A hidden or moved terminal can still have
a live process. An inconclusive start, a failed observation, and legacy identities without
a process generation remain visible. Explicitly ended identities appear in the archive.
The archive keeps the original session IDs and leaves message and work history accessible.

### Individual workers in KiraBridge

The KiraBridge workspace shows **Einzel-Worker / Individual workers** above
the CLI launch profiles. The cards stay in the center when the browser moves
launch controls to the sidebar. The grid wraps to one column on narrow screens.
Each card is a single keyboard-accessible button. **W** identifies a standalone
worker and does not change team membership or the role of a launch profile.

The authenticated console polls `/api/control/workers` every four seconds while
the overview is visible. Overlapping console readers share one active worker
observation. Changing focus does not start another worker sweep. Connection
checks pause outside the overview. The native status and inbox pages request
team data only when visible, and only the inbox requests message bodies.
For an unlinked workspace team, the inbox offers a temporary read-only choice
from the authenticated team list. Changing workspace teams clears the choice.
The preview never sets the workspace link or its coordinator. For incomplete
terminal catalogs, the status line identifies the affected transport alongside
the selected source. Input eligibility still follows the selected source.
A single request can take up to 32 seconds, including the 29-second Mac catalog budget, two seconds for local RPC and one second for the HTTP response. It uses the existing Terminal.app session catalog,
including directly started CLIs without a team or a KiraBridge launch record.
One unambiguous window, TTY, shell PID and CLI PID identify a target. Multiple
instances of the same CLI can have separate cards. Duplicate or ambiguous views
do not establish a unique target. No session identity is issued by viewing a card.

The card identifies the CLI and tab and shows a verified assignment title,
its task ID when there is no title, or **Unknown**. Terminal text stays in the
local observer. A matching live process generation is required to associate
a saved assignment. An empty recognized composer indicates **Ready**. Supported
decision prompts show **Blocked**. **Done** requires a confirmed turn completion
or a recent completed handoff and a ready composer. Handoff completion is shown
for up to twelve seconds. Without a known state, the card shows **State not
recognised**; the session itself stays confirmed once its process generation is
proven, and the card stays usable. Only a current
adapter observation of **Working** pulses, subject to reduced-motion settings.
A running process, a busy shell or delivery alone never establishes activity.
Failed, hidden, incomplete or expired observations retain the last confirmed
state and assignment with a separate **Stand unbestätigt / Status unconfirmed**
label. A missing or unreadable individual worker affects only its own card.
Unconfirmed cards have a neutral light and no pulse. A card with a known process
generation stays usable: the server checks that exact generation before it switches
tabs. Only a card without a generation is aria-disabled and ignores activation. The console keeps cards by CLI PID
across polls and removes missing workers only after explicit process exit
evidence. The local console checks missing PIDs with signal zero after a complete
inventory. A missing process or a new kernel generation for the same PID
confirms exit. An unverified generation cannot replace the last known one. Reconnecting the desktop
restores the selected destination without replaying a previous focus request.

Activation requests `session.focus` through the authenticated local console and requires the observed CLI generation.
Core rechecks the exact worker before activating the existing tab and verifies
the front window and TTY. An unconfirmed switch is reported on the overview.
The action sends no terminal input and starts no new session.

## Terminal session catalog

Open **Tools → Terminals** on macOS or **Terminals** in the browser. Beneath the session chooser, the status line reports the catalog state and the last complete observation in local time. With a selected session it names the transport, its status, and the time of its last complete check. A missing timestamp shows as unknown. Failed or partial checks keep the previous list and selection. Entries missing from the new observation show **Stand unbestätigt / Status unconfirmed** and cannot trigger reads or input. A partial list can add newly observed sessions. Only a complete catalog removes missing entries or replaces a pane with a different process ID. Replacement clears the selection. Refreshes preserve keyboard focus and the order of surviving terminal options when window focus changes. Only the latest read for the current selection and catalog can update output or the Return cursor. Sending text or Return requires a fresh, complete observation of the selected transport. Unavailable, stale, or unverified sources keep input unavailable and preserve the draft. **Check** requests a fresh catalog. The active view refreshes on its existing polling tick after 30 seconds from receipt or on the next tick for an unavailable catalog or unconfirmed selection. Concurrent Core readers share a single native inventory. A fresh target check validates the exact TTY and shell independently before input. Existing Core permission and identity checks still govern terminal input.

The authenticated console reads `/api/control/terminals`. MCP clients can call the read-only `session_catalog` tool or `read_query` with `operation: "session.catalog"`. Both MCP calls accept optional `transport` (`terminal_app`, `tmux`, or `linux`) to observe only that source. The result includes catalog status, UTC observation times, and per-transport observations. `kirabridge terminals` is a separate maintenance command for orphaned agents and stale bindings.

On macOS, `session.close` addresses an exact `pane_id` and `expected_pid`. The default path preserves the single-tab window restriction and requires another visible window. For an explicitly authorized individual tab in a shared foreground window, include `confirm_tab_close: true` in the approved request. This mode requires a unique Terminal scripting window ID per tab, a matching physical tab group and an idle shell with no pending input or extra processes. It cannot fall back to closing a standalone window. The selected neighbor may stay in front. KiraBridge addresses the exact ID directly and checks that the target ID and TTY disappeared and all other window IDs retained their TTYs. Ambiguity prevents dispatch. Unconfirmed effects stay unknown without replay.

## Diagnostics

Grok Chat names the app connection (`grok_app`). Grok Build (CLI) names the terminal agent (`grok`). The agent cards, service list, team selection, inbox and activity log use these display names. The separate informational CLI check reports the configured executable file and any detected process. Provider sign-in stays untested. Eve names the voice context.

Workspace shows one card per verified executable local CLI family. Authenticated `/api/cli` groups runnable paths and versions under those cards. An installation found only on PATH appears with Start disabled until it has a matching configured profile. The profile selector lists runnable matching profiles, including distinct CLI and ACP profiles that share the same executable. The selector defaults to a verified profile with a supported native terminal start when one exists. ACP-only profiles remain selectable for inspection, with visible Start disabled and no launch settings. The existing `qwen` profile with the dual-mode Qwen Code CLI supports interactive start with model and approval mode, while its managed route uses ACP. A native model selection sets the configured model or CLI default for the next visible start. The server advertises and validates the choices for the selected profile, with supported effort and permission modes. A profile with a single model option shows the CLI default as fixed text. The permissions picker labels the profile/CLI-derived option and distinguishes the Codex read-only sandbox from the Claude and Qwen plan modes. Details describe configured settings. A running session’s model is only known from session-level evidence. On macOS, the local console can authorize the selected supported profile when several profiles share a direct executable. Its one-use window grant binds the profile, its configuration, and the exact command. The new Terminal window must report a new descendant process with the expected executable image and TTY before the console confirms the start. Binding still requires the existing contract for that profile. A launch without confirmed process evidence remains unconfirmed. Profiles lacking an eligible start show the reason and leave Start disabled. The details panel lists version, compatibility, interface and installations. If inventory is unavailable, the overview reports that and clears the local cards. A failed service-status read marks configured agent state as previously observed and disables Start and its options. A successful status response that omits an individual configured profile shows its status as unconfirmed and disables Start for that profile. Reload requests the service and card status. While team data reloads, the coordinator action is disabled. A failed team read removes the prior role or session and still permits launches when the service and profile data are available. Remote and manual routes use Team. A CLI-family process observation refers to a name in the session catalogue, with its executable path unknown.

The Team member rows and assignment selector display the same route evidence as Team MCP reads. A manual inbox without an authenticated receipt shows unverified receipt. The last receipt records past delivery and leaves current reachability unknown. A runnable managed CLI shows unknown provider readiness. Exact visible bindings use the latest complete transport observation for up to 30 seconds. When an existing visible-target check verifies the same binding, process generations and safe input readiness, the Team shows the time when the route was ready. The existing terminal read can also record readiness for an exact binding with previously verified process generations. A newer catalogue without generation proof or a later handoff invalidates that evidence. The Team row and assignment selector also show when active work was last checked. A sealed Core run must hold the current execution lease and have recorded a process spawn, a confirmed native turn start, or an exact native Codex acceptance receipt. Assignment still queues work under the existing Team rules, and these observations do not authorize terminal input.

On macOS, Diagnostics separates the running process from permission to start at login. A service that requires background approval shows its current state, service label and the System Settings location. Restore services leaves that approval to the user. An unavailable macOS observation is reported as unknown.

Diagnostics counts checks that need attention. Explicitly disabled services use a neutral state. Team messages checks for an authorized send and acknowledgement route in visible teams with messaging roles and identifies execution-only teams. Direct messages reports authorized sender-to-recipient directions as optional information. Both checks leave delivery untested. Restore services starts eligible installed services with their existing settings and skips services disabled by configuration or macOS. Journaled recovery restores the settings recorded before the failed activation.

Terminal access reports the explicit observation of the local terminal source when available. A complete observation with no sessions succeeds. Incomplete, stale, unavailable, and unknown observations need attention. Diagnostics names the overall catalog when it has no source observation to report.

## Desktop control roles

| Role | Appearance, state and keyboard |
| --- | --- |
| Compact command | 28-point native frame or 28-pixel web minimum, 12-point/pixel medium system text, 5-point/pixel corners, a 1-point/pixel border, and a 2-point/pixel inset focus ring. Disabled commands are subdued and cannot be activated. |
| Navigation and language | AppKit segmented controls keep one item selected. Main segments use a 25-point frame. DE and EN each have a 44-point segment. Tools uses a 28-point frame and native menu keyboard behavior. |
| KirOS card activity | An observed KirOS process keeps the card's start action disabled and points to the KirOS tab or an existing visible session. The process observation does not identify a selectable terminal or confirm a Team receiver. |
| Model, effort, and permission picker | Real HTML select controls use at least a 28-pixel layout height in embedded CLI cards. The closed value fits its control. The native menu retains the full option text and standard keyboard selection. Unavailable choices use the disabled state. |
| Agent card properties | Clicking the card or activating its title opens Overview, Configuration, Sessions, Communication, and Permissions. The title exposes expanded state. The browser tabs support arrow keys, Home and End. Escape or Close restores focus to the corresponding card control. With the native inspector open, selecting a process row can also show its context there. |
| Role controls | **Properties** opens Permissions. Setting a coordinator or handing over coordination is a separate named team action. The native solo workspace has no implicit team. The global housekeeper is described separately and receives no team grants. Active CLI cards offer the terminal selector. |
| Status | Agent sessions opens team coordination. Open terminals opens the terminal catalog. Loading and unavailable counts have distinct labels. |
| Links and restart | Voice-assistant actions are links. Service restart retains its confirmation dialog. |

The native Inbox and console use the selected workspace team's KiraBridge link.
An unlinked or inaccessible team keeps that evidence unavailable. With no selected
workspace team, the existing default Team remains in use.

Console role indicators and properties use the selected team's authenticated
roster to match a CLI profile to one active principal. The same principal scopes
sessions, communication, and coordinator actions. When several active members
share a profile, the indicators stay neutral and the Team view provides member
selection.

Console properties read the authenticated inventory and Team evidence. Configuration
and Permissions use the existing launch choices and label their scope. Sessions
lists matching Team identities and links to Terminals. Permissions links to the
existing KiraBridge permissions console. Communication reports routing
and acknowledgement metadata for matching events from the latest 50 Team messages.
Missing or unavailable observations remain visible as such.

## Accessibility observations

On macOS a bounded `accessibility.inspect` subtree can include a WKWebView's
host-owned scroll area and its contents. A verified Apple WebKit connector
within the same host window is skipped in the returned hierarchy. The
requested application retains ownership of all reported nodes and tokens.
Secure value redaction and the reported depth, node, byte, and time limits
still apply. Each native message is capped at 250 ms. A transport timeout can
re-observe the attribute once within the tree's existing deadline.

## Responsive layout

The minimum desktop content area is 820 × 600 points, and the participating outer
window frame has a Magnet minimum of 820 × 640 points, subject to the available
display area. The center reserves 670 points. The normal process and inspector
panels have fixed 292-point widths; they are not user-resizable. Their toolbar
controls toggle visibility, while automatic fitting collapses panels that do not
fit. The left panel gets the first fit opportunity; the right panel appears when
the remaining width permits it. Visibility preferences are retained, but older
saved panel-width preferences are not used.

Verify the minimum supported content area, a middle width with only the process
panel, and a 1728 × 1240-point wide window. Check DE/EN and both appearances. At
the compact size, the voice-assistant heading should start within the upper 200
points and the content width must fit the viewport. Confirm the same selected
agent, visible focus, menu selection, view restoration, and access to loading,
error, and empty states. Record the outer-frame and content dimensions separately.

## Verification and references

- Type-check AppKit with `swiftc -typecheck integrations/desktop/*.swift`.
- Run `pytest -q tests/test_desktop_builder.py tests/test_desktop_navigation_native.py tests/test_console_design.py tests/test_family_switch_host_native.py` for the desktop route policy and source contracts.
- Run `python tests/family_console_browser_probe.py` with Playwright and Chrome for the synthetic standalone and embedded fixture. The probe emits screenshots and viewport checks. For native reviews, capture the corresponding synthetic fixture with AppKit and the WKWebView content included. Attach current narrow and wide captures to the change review.
- Run `python tests/console_return_browser_probe.py --case catalog_status --case catalog_status_native` with Playwright to check catalog states, keyboard input and DE/EN in isolated browser and embedded-content fixtures.
- Compare the wide capture with the [1728 × 1240 Agent Authority reference](evidence/family-console-p1-20261126/agent-authority-reference-20261012.png). The reference supplies the Family header, compact controls, and split geometry. KiraBridge supplies its own cards and tools.
- ThreadDesk references are **KiraBridge Arbeiten** `ba619be9cbf4`, decision `06c66a448aa1`, and **Agent Authority Arbeiten** `dc7564478949`, reference `3f91e047ba0b`.

Manual KirOS input requires the selected pane and an active visible key window with the terminal or its WebKit content as first responder. Focus requests are checked. Background PTY control alone gives no proof of visible focus.

OpenRouter model choices expose configured paid routes in blocked_models with reason tollgate_required. Only verified free routes are selectable on rc88.

### Family-Programm im Showbox-Panel

Beim ersten Öffnen startet Story in beiden sichtbaren Seitenleisten. Die Frageseite wechselt.
Eine verbleibende Seite zeigt das Paar zusammen. Stopp, Pause und Fragewechsel gelten für beide
Seiten. Next Show wechselt die Folge, Shuffle die Auswahl und Autoplay den automatischen Übergang.
Unter dem Bild stehen Themenauswahl und Kapitelposition. Kein Reiter löst eine Fachaktion aus.
Bei reduzierter Bewegung erscheinen beide Texte sofort. Die Show startet dann pausiert.
Der native Handler storyChapter nimmt vom gebundenen Hauptdokument nur read und complete an.
Er liest eine lokale Kapitelkennung oder markiert den nächsten Einstieg, ohne das Ziel zu öffnen.

Das Panel `/showbox-panel` hat neben Story die Reiter Programm (Kampagnen-Player mit Kampagnenverwaltung),
Filme (Canvas-Demos in Zufallsfolge, jede Minute die nächste, Pause/zurück/weiter, bei reduzierter
Bewegung angehalten; allgemeine Demos in jeder App, Demos zu KiraBridge oder KirOS nur im eigenen Kanal),
Hilfe (durchsuchbare Liste), News (datiert, mit Quelle) und Extras (Uhr, eigene MP3). Hilfe und News
werden erst beim Öffnen des Reiters geladen. Die Module stammen unverändert aus KirasShowbox.
Kampagnen werden nur bei offenem Programm abgerufen. Quellenlinks öffnen nur Adressen unter `github.com/landjunge` im Standardbrowser. Der native Dateidialog
nimmt Kampagnen-ZIPs und eigene MP3-Dateien. Wählt jemand in der Mac-App einen Agenten, wechselt die rechte
Seite von der Showbox zu den Details.

### Showbox-Aktivhilfe im KiraBridge-Browser · Referenz

Die isolierte Browser-Referenz wird am bestehenden KiraBridge-Console-Endpunkt
mit `?showbox-help=reference` angeboten. Der Schalter **Aktivhilfe** sitzt in
der Kopfzeile. Er ist in der Referenz anfangs ausgeschaltet. Beim Einschalten
nimmt die Hilfe vorübergehend den bestehenden linken Showbox-Bereich ein.
Ein Ausschalten stellt die zuvor gewählte linke Ansicht wieder her. Beim
Wechsel aus KiraBridge wird die Hilfe geschlossen.

Die drei Schichten des vorhandenen Showbox-Renderers zeigen in der Referenz
Zweck, Bedienschritte sowie sichtbares Ergebnis und Fehlerhinweis. Die
Schichten fließen im schmalen Bereich untereinander. Die Referenz hat
keinen eigenen Feed, Medienabruf oder gespeicherten Zustandszeiger.

| Bedienelement im Host | Stabile Hilfe-ID |
| --- | --- |
| Kopfzeile, Schaltfläche Rechte | `kirabridge.header.permissions` |
| Kopfzeile, Schaltfläche Einstellungen | `kirabridge.header.settings` |
| Kopfzeile, Dienststatus (`role=status`) | `kirabridge.header.service-status` |

`showbox-active-help.mjs` führt das nach App gruppierte Hilferegister.
Der Kopfzeilen-Adapter bindet einen Eintrag nur bei einem eindeutigen
Selektor im Host-Bereich. Pointer und Fokus liefern ausschließlich ID
und Herkunft an die Hilfe. Die Fachaktionen und ihre Click-Handler
bleiben beim Host. Der Statuspunkt ist während der aktiven Hilfe per
Tab erreichbar. Verlassen ohne verbleibenden Fokus zeigt die
Standardhilfe. Die Auswahlliste in der Showbox ist ein bewusster
Aufruf für Touch und lässt sich auch per Tastatur bedienen.

Prüfung mit `node tests/showbox_active_help_browser_probe.cjs`,
vorhandener Playwright-Installation und für die Console-Fixture
geeignetem Python. Der Test verwendet die echte Console-Kopfzeile mit
synthetischem Fixture-Zustand und blockiert externe Browser-Anfragen.
Die Referenz ist als Browserpfad geprüft. Die native Desktop-Bridge
ist ein weiterer Integrationsschritt.

## RC101 desktop and observation updates

The KiraBridge File menu opens work, data and backup directories from the installed paths contract. Settings uses the same data resolver. Invalid paths and failed opens show an error. When discovery fails, retain agent identities and mark observations unknown. A later successful foreground poll may refresh discovery once. Only confirmed observations enable launch decisions.

### RC106 · Dienste, Einsatzort und Hausmeister

Der gemeinsame Header trennt Mac und Debian mit Namen, Versionshinweis und
eigenen Zuständen. Ohne Betreiberkonfiguration bleibt Debian unbekannt.
Die private Betreiberverbindung liest ausschließlich Zustand und Profilübersicht.
Eine grüne Leuchte belegt Erreichbarkeit. Sie sagt nichts über eine Jobfreigabe aus.

KirOS speichert Mac oder Server im jeweiligen Mitglied. Alte Profile bleiben lokal.
Serverprofile öffnen den Auftragsdialog und starten auch bei Fehlern kein lokales
Terminal. Die Hausmeisterauswahl liegt außerhalb der Teams und speichert Ort,
CLI und Modell als lokale Einstellung. Der Dialog zeigt die auf Debian fehlenden
Profile und Rechte. Die Wahl erteilt keine globale Sitzungsberechtigung.

Der geplante Google-Pilot umfasst 20 eingeladene Personen. Alle wählen eigene
CLIs und Budgets. Jede CLI einschließlich Kindprozessen muss innerhalb des
jeweiligen Benutzerraums bleiben. Auch umfassende Rechte im eigenen Bereich
erlauben keinen Zugriff auf das Hostsystem oder fremde Bereiche. Bis diese
Bindung nachgewiesen ist, bleibt der Serverauftrag für alle gesperrt.

### RC107 · Ortsbezeichnungen

Beide Statusleuchten, ihre Hilfetexte und VoiceOver, die Agentenwahl und das
Hausmeisterprofil verwenden „Lokal“ und „Server“ (englisch „Local“ und
„Server“). Die gespeicherten Werte bleiben `mac` und `server`.

### RC108 · Agentenaktivität

Die Leuchten „Lokal“ und „Server“ pulsieren unabhängig voneinander abwechselnd
grün und blau, wenn KiraBridge für den jeweiligen Ort einen laufenden
Agentenauftrag meldet. Jeder Farbton bleibt einen Puls lang sichtbar (1,7 s).
Der Wechsel erfolgt beim Abdunkeln. Bei reduzierter Bewegung steht die
Leuchte statisch auf Blau. VoiceOver und Hilfetext melden „Agent arbeitet“.
Der normale Bereitschaftspuls, sonstige Auftragsaktivität sowie Fehler-,
Pausen- und Wartungszustände behalten ihre Darstellung.
Der Status ist eine Momentaufnahme. Kurze Aufträge zwischen Abfragen
können unsichtbar bleiben. Offene Terminals allein lösen keinen Wechsel aus.

### Direct KirOS worker inventory

An unbound owner sees session_required for a protected profile. The saved
member quote can disclose worker_access with model, profile and tool support.
The live inventory shows verified only for a matching process, account,
executor and fresh model price. Generic paid choices remain blocked.

### Local housekeeper and server inventory

The KirOS launch bar opens a read-only Server agents sheet for confirmed
profiles on the linked host. Profile state does not establish work or ownership.
The Housekeeper sheet keeps profile selection separate from a local audit.
Enter the exact ThreadDesk ID and choose Start housekeeper. A separate local
process checks metadata under existing read permissions. The result binds the
role, process ID, thread and revision. No model, remote task or persistent
role assignment is involved.

### KirOS OpenRouter accounts

The **API profile** sheet in KirOS and the CLI support the same choices.

- **Aus 4AllPass auswählen** uses the approved public reference for the selected account. Run `kiros account choices` and then `kiros account add --account NAME --source 4allpass`. TollGate must confirm the account. The vault retains its own authorization and execution path.
- **Aus Zwischenablage übernehmen** imports the clipboard once on explicit selection. Use `kiros account add --account work --source clipboard` after copying your OpenRouter key. The key stays in the local Keychain or Linux Secret Service. The clipboard remains unchanged. Clear it manually if needed. No 4AllPass installation is required.

The profile name identifies the account. For example, an operator can configure
a separate free-only alias in the existing KiraBridge configuration and grant
that alias to the intended local or KirOS principal.

```toml
[agents.personal]
kind = "openrouter_api"
openrouter_credential_source = "kiros:openrouter:work"
openrouter_fallback_models = []
```

With this configuration active, select `kiros --api personal`. The fixed model
must be confirmed free by TollGate before use. Local import does not modify
the active daemon configuration, grant access, or enable paid dispatch.

A worker uses a separate approved profile with a single matching entry under
`openrouter_credential_routes` and an existing member lane whose accounts
mapping contains `work = "kiros:openrouter:work"`. The profile must match
the live KirOS session, generation and member. Local sources cannot use
a paid reservation while the pinned TollGate ledger accepts only environment
and vault bindings for that operation.
