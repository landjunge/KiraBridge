<!-- readme-header-v1: Kopf nach ThreadDesk docs/contracts/readme-header-v1.md. Nicht von Hand umgestalten; scripts/readme_header.py apply/check verwenden. -->

<p align="center"><strong>English</strong> &nbsp;|&nbsp; <a href="README.de.md">Deutsch</a></p>

<p align="center">
  <img src="assets/readme/normalized/KiraBridge-large.svg" alt="KiraBridge" width="256" height="256">
</p>

<p align="center">
  <a href="https://github.com/landjunge/ThreadDesk#readme" title="ThreadDesk"><img src="assets/readme/normalized/ThreadDesk-small.svg" alt="ThreadDesk" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/4AllPass#readme" title="4AllPass"><img src="assets/readme/normalized/4AllPass-small.svg" alt="4AllPass" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/TollGate#readme" title="TollGate"><img src="assets/readme/normalized/TollGate-small.svg" alt="TollGate" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/AgentAuthority#readme" title="Agent Authority"><img src="assets/readme/normalized/Agent-Authority-small.svg" alt="Agent Authority" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/BlockDesign#readme" title="BlockDesign"><img src="assets/readme/normalized/BlockDesign-small.svg" alt="BlockDesign" width="48" height="48"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KirOS#readme" title="KirOS"><img src="assets/readme/normalized/KirOS-small.svg" alt="KirOS" width="48" height="48"></a>
</p>

<!-- README-MEDIA:START -->
## Screenshots

Actual macOS screenshots from 26 December 2026. Image previews open the full-size originals. The screenshots will be replaced as the UI is updated.

_More screenshots of the current UI will follow._

<!-- README-MEDIA:END -->


<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/design/wordmarks/KiraBridge-dark.svg"><img src="assets/design/wordmarks/KiraBridge-light.svg" alt="KiraBridge" width="312"></picture></p>

<!-- AUTO-DOWNLOADS:START -->
<p align="center">
  <a href="https://github.com/landjunge/KiraBridge/releases/download/macos-0.8.0rc115-arm64/KiraBridge-macOS-AppleSilicon.pkg" title="macOS Apple Silicon 0.8.0rc115 · PKG — KiraBridge-macOS-AppleSilicon.pkg herunterladen / download"><img src="assets/readme/download-macos-apple-silicon.svg" alt="Download macOS Apple Silicon 0.8.0rc115 · PKG" width="190" height="52"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/macos-0.8.0rc115-intel/KiraBridge-macOS-Intel.pkg" title="macOS Intel 0.8.0rc115 · PKG — KiraBridge-macOS-Intel.pkg herunterladen / download"><img src="assets/readme/download-macos-intel.svg" alt="Download macOS Intel 0.8.0rc115 · PKG" width="190" height="52"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc115/KiraBridge-0.8.0rc115-Windows-x86_64-Standalone.zip" title="KiraBridge-0.8.0rc115-Windows-x86_64-Standalone.zip herunterladen / download"><img src="assets/readme/download-windows.svg" alt="Download Windows 0.8.0rc115" width="190" height="52"></a>
  &nbsp;
  <img src="assets/readme/download-linux-desktop.svg" alt="Linux Desktop: In Vorbereitung / Coming soon" width="190" height="52">
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/linux-v0.8.0rc115/KiraBridge-0.8.0rc115-Linux-x86_64.tar.gz" title="KiraBridge-0.8.0rc115-Linux-x86_64.tar.gz herunterladen / download"><img src="assets/readme/download-debian-server.svg" alt="Download Debian Server 0.8.0rc115" width="190" height="52"></a>
</p>
<!-- AUTO-DOWNLOADS:END -->

**macOS** · Choose the button for your Mac’s processor and verify its SHA-256 checksum in [GitHub Releases](https://github.com/landjunge/KiraBridge/releases) before opening it. [Installation guide](docs/INSTALL-EN.md)

<!-- family-discovery-v1 -->
## The KiraBridge Family

**Work with AI through natural language. Your ideas, your decisions, your tasks.**

KiraBridge grew out of the wish to describe an idea or a task in natural language and have AI help carry it out on a computer. Our current focus is on ChatGPT, which makes this kind of direct spoken or written conversation possible. KiraBridge connects that conversation with computer programs, websites, computers and AI agents. Additional connections, such as Grok, are being prepared and tested.

Tell ChatGPT about an idea. Through KiraBridge, ChatGPT can save it in [ThreadDesk](https://github.com/landjunge/ThreadDesk) and find it again later. If you want, ChatGPT can develop it into a plan. At your request, it can hand the resulting tasks to specific AI agents in [KirOS](https://github.com/landjunge/KirOS). The agents can work through the plan and report progress and results in ThreadDesk. For software projects, ThreadDesk can also compare the local and GitHub development states.

You can ask ChatGPT to set up individual agents, workers or teams of different AI command-line tools in KirOS. Through KiraBridge, ChatGPT can read their work status and tell you who is working on what, what is finished and where help is needed. You decide when to record an idea, develop a plan, assign work or ask for an update.

ChatGPT can call individual functions directly through KiraBridge. App cards describe the available methods and their prerequisites. Practical comparisons help us find a fast, reliable way to complete each task. The current focus is macOS, with Windows support for this approach planned.

[App Atlas](https://github.com/landjunge/KiraBridge-App-Atlas#readme) is our development and testing tool for cards for desktop applications and websites. The website catalogue includes marketplaces such as Kleinanzeigen, eBay, Quoka and Reverb; social media and communication services such as YouTube, Instagram, Telegram and Discord; as well as creative and development services such as Suno, Google Flow, OpenRouter and GitHub. Supported workflows may include finding offers, preparing listings and other site-specific actions at your request. Coverage and test status differ by website; the cards respect the available interfaces and platform rules.

See the [intermediate live MCP card benchmark](https://github.com/landjunge/KiraBridge-App-Atlas/blob/main/docs/benchmark-kira-mcp-2027-01-02/README.md) for measured RC118 calls, their timing and the limits of the evidence. It is not a public-release or all-cards acceptance result.

The six Family tools remain usable independently. Their closer cooperation is being developed and tested on desktop and server: [4AllPass](https://github.com/landjunge/4AllPass) manages protected access, [TollGate](https://github.com/landjunge/TollGate) manages model costs and budgets, and [Agent Authority](https://github.com/landjunge/AgentAuthority) makes agent activity and evidence reviewable. The complete Family workflow is not yet a production-ready public release.

The [development version of card search](docs/ATLAS-SEARCH-WINDOWS.md) distinguishes local drafts from published listings. If a change remains unconfirmed, the card points to the check needed before proceeding.

The [overlay in development](docs/ATLAS-CARD-SELECTION.md) checks whether the pointer can reach the visible part of a control. For example, buttons clipped by a category bar lose their outlines. ChatGPT can also check up to eight independent card actions for missing prerequisites in one request without running them.

The [development version of card feedback](docs/ATLAS-CARD-SELECTION.md#erfahrung-pro-schritt) shows which routes have been tested and where evidence is missing. ChatGPT can report a failed step alongside a successful workaround. Local feedback never grants approval.

Expanding and testing cards is a separate development area. Developers are welcome to use Atlas and the [App Adapters](https://github.com/landjunge/KiraBridge-App-Adapters-Public) tools to develop new cards and improve existing ones. Support of any kind is welcome: ideas, programming, practical tests, bug reports and suggestions for improvement.

### App cards and native Codex Computer Use compared

How long does a task take with KiraBridge cards over MCP and with native Codex mouse and keyboard control (CUA)? Both runs on the same Mac produced the archive copy. Only the card run moved the main note to its destination.

![KiraBridge RC114 vs Codex Computer Use. Finder 7.274 s vs at least 210.410 s; eBay 20.655 s vs 281.998 s.](https://raw.githubusercontent.com/landjunge/KiraBridge-App-Atlas/eb862094bcd50811be65ee0c61a55d1ffb61af43/docs/benchmark-2026-12-30/times-rc114.en.svg)

On 30 December 2026, KiraBridge RC114 took **7.274 seconds for all 37 Finder steps in one batch** (byte-identical archive copy) and **20.655 seconds for nine eBay card calls**. The elapsed-time ratios against the documented Computer Use runs are at least 28.93× and 13.65× respectively (96.54% and 92.68% less time). CUA outcomes and verification coverage differ; the eBay CUA run includes a browser switch and did not complete the mock auction. There is no combined ratio.

[Timings, individual tasks and calculations](https://github.com/landjunge/KiraBridge-App-Atlas/blob/main/docs/benchmark-2026-12-30/README.md)

<details>
<summary>Technical details for the current development state</summary>

In KirOS, **Server agents** lists profiles from the connected server. Under **Housekeeper**, enter a ThreadDesk ID and start a local read-only check of metadata conflicts, project and mirror links. It runs without a model or a persistent role assignment. The local check has a 60-second timeout.

In **KirOS → API profile**, select an approved 4AllPass account or import a key from the clipboard into the local OS store. The [OpenRouter setup guide](docs/UI-SCHEMA.md#kiros-openrouter-accounts) covers the two CLI commands, profile routing and budget limits.

Terminal prompt checks now share one deadline, including wrapped Codex lines. A stalled MCP tool list retires its connection without resending the request. Check the original receipt before deciding whether to submit new work.

For a protected KirOS text turn on macOS, KiraBridge checks the live session and asks the [one-shot issuer](scripts/issuer_bundle/README.md) to sign the accepted task. Approve the request in 4AllPass within 30 seconds of acceptance. The fixed free route allows 4096 UTF-8 bytes and 128 output tokens, with tools and fallback disabled. Missing settlement leaves the outcome unconfirmed. Check the original receipt before starting another task.

Authorized team members can use `team_kiros_sessions` to see sessions on the selected host, including separate instances of the same CLI. The read-only view reports process observations. On a Mac, older KirOS windows can be matched by their original session launch marker while that Bridge session remains active. Work status requires a separate team receipt. The Events connector can send signed progress, blocker and completion reports for an explicitly bound TeamWork assignment to its authorized chat. See [the return path setup](integrations/chat-events/README.md#direkter-rückruf-für-einen-gezielten-teamauftrag).

</details>

- [KirOS](https://github.com/landjunge/KirOS#readme): Standalone CLI and visible agent sessions.
- [ThreadDesk](https://github.com/landjunge/ThreadDesk#readme): Project decisions and handoff context.
- [TollGate](https://github.com/landjunge/TollGate#readme): Model routing and budget controls.
- [4AllPass](https://github.com/landjunge/4AllPass#readme): Local password vault.
- [AgentAuthority](https://github.com/landjunge/AgentAuthority#readme): Read-only agent activity and evidence.
- [KirasShowbox](https://github.com/landjunge/KirasShowbox#readme): Self-hosted previews and embeds.

**Contribute:** [See open tasks and report issues](https://github.com/landjunge/KiraBridge/issues).

**Good first issues:** [Check the Intel Mac first run](https://github.com/landjunge/KiraBridge/issues/521) · [Clarify connecting ChatGPT](https://github.com/landjunge/KiraBridge/issues/522).

<details>
<summary>Download and installation guidance</summary>

Both RC113 macOS packages include 163 public cards with 1,166 actions, the search index and matching adapters. Personal cards and receipts stay separate. Availability depends on app versions, permissions and device state.


The buttons link to published installers from the latest eligible desktop release and the separate Debian Server release track. Intel packages are built on an Intel Mac. Approved Apple Silicon packages use GitHub Actions. The published Windows x64 preview is a standalone ZIP. Use the Windows setup guide below for installation. [macOS builds on main](https://github.com/landjunge/KiraBridge/actions/workflows/macos-arm-pkg.yml) · [Windows setup](docs/WINDOWS-SETUP.md)



<sub>The Mac packages have no Apple notarization. Verify the source and checksum. Gatekeeper may block the installer.</sub>

<p align="center"><strong>Talk to your AI. KiraBridge connects your voice to direct computer control.</strong></p>


### Which download do I need?

- **macOS PKG** · Choose an installer marked PKG for Intel or Apple Silicon and double-click it. The visible Terminal installs the app in `/Applications` and the local service. Requires Python 3.11 and uv 0.11.6.
- **Archive and older versions** · The older RC84 DMG contains only the desktop app. The [macOS guide](docs/INSTALL-EN.md) also explains installation from `KiraBridge-macos.tar.gz`.
- **Windows x64:** Extract the Windows ZIP and double-click `Einrichtung-starten.cmd` to open the setup wizard. [Windows setup](docs/WINDOWS-SETUP.md)
- **Debian Server x64:** Use the separate server download and follow the [Debian server guide](docs/INSTALL-LINUX-SERVER.md).

[Connect ChatGPT](docs/CHATGPT.md) after installation. Downloading or installing KiraBridge does not connect your account.

**Development after RC101** · Open Overview → ChatGPT → Check return channel for [shared browser and desktop setup and repair](docs/CHATGPT-RETURN.md) (German). Confirm delivery using the receipt and code in the chosen chat. [Verification notes](docs/ui/rc101-followup/README.md) also cover agent status, tmux, terminal colors and the three Finder folders in the File menu. These changes are not in the published downloads.

Historical development note: [RC103](docs/RELEASE-0.8.0rc103.md) incorporated the canonical Family installation and KirOS launcher ownership fixes.

The [updated card search](docs/APP-CARDS.md) (German, development version) routes questions about active agents, ThreadDesk and TollGate directly to the relevant tools. It identifies missing marketplace cards by name.

**Installer in this source tree.** On macOS and Debian, run `python3 installer/install.py profile` with Python 3.11 or later to inspect the installation directory without writing to it. Updates retain the current profile and stop on conflicting paths. [Directory rules and rollback verification](docs/INSTALL-PROFILE.md)

</details>

## You speak. Your AI team gets to work.

**One conversation. Multiple AI agents. One shared project.**

Imagine talking to ChatGPT in live voice mode, naturally, without having to enter complicated commands. Develop an idea, discuss a project or explain what you want to achieve. This time, the work does not end with a reply in the chat.

With KiraBridge, your AI can work with your computer, organize information, create development plans and delegate tasks to other AI agents. While you are already thinking about your next idea, your AI team can work on putting it into practice.

## Your voice becomes the interface

KiraBridge connects ChatGPT to your computer, your servers and a family of specialized tools. Speak naturally to read and edit authorized files, operate supported applications, run permitted commands, organize projects and delegate tasks. You decide what your AI is allowed to do.

## An entire AI team instead of a single assistant

KiraBridge connects configured terminal agents such as Codex, Claude and Qwen through shared messaging channels. Agents can communicate, exchange tasks and report results.

<details>
<summary>How the team hands off work</summary>

The development version attempts direct delivery once. On Mac, KiraBridge checks the selected terminal tab before pasting and again before pressing Return. A busy or mismatched target gets no later delivery. Success, failure and uncertain outcomes stay in history. Reading history never sends or acknowledges a message. Only the addressed recipient can acknowledge a message with the matching receipt once KiraBridge has recorded the start of input. Replies and task completion are tracked separately. The E2E report tracks history separately. A history check provides no evidence of delivery, acknowledgement or a chat wake-up. If the outcome is unclear, check task status and do not resend until non-acceptance is confirmed.

In a separately managed Codex session, KiraBridge reserves the receipt first. The adapter normally signals the start of input with `turn.started`. The reserved receipt alone cannot authorize an acknowledgement.

For `kiros team codex-once`, the addressed KirOS session can claim a new question or work request sent directly to it once within 30 seconds. KiraBridge checks the team and message IDs, both active sessions, the SHA-256 hash of the UTF-8 body, the revision and a single-use nonce. The send status `offered` indicates availability. Only `newly_claimed` authorizes KirOS to start a new turn. Acknowledgement remains separate.

History reads and resending with the same key cannot create another offer. KiraBridge never polls for messages to start work. Restarting the daemon invalidates open offers. A claim stays consumed even if the response is lost.

To return team replies automatically to a local Codex coordinator, set `visible_handoffs.codex_return` to pair the authenticated CLI session (`host_session`, for example `codex#2`) with the bound Codex thread UUID (`thread_id`). Only a new request from that exact session can trigger a direct return. Without the assignment or session authentication, the reply stays in history.

KiraBridge attempts to send identical reply text back to Codex only once per request (`reply_to`). A new idempotency key creates a separate history entry without triggering another send, even while the first attempt is pending or its outcome is unknown. A second user entry during log writer verification leaves input acceptance unconfirmed.

For a visible terminal, the CLI process itself must write the thread log. A shared daemon alone cannot establish that link. If KiraBridge detects another user input or a turn transition after pasting, it skips Return. The pasted text may remain as a draft. Only a matching native turn receipt or a fresh matching user entry in the bound Codex log confirms input acceptance. Acknowledgement and completion remain separate. Earlier messages are never replayed.

**Historical RC95 development note:** app cards, Apple apps, terminals and keyboard have their own views with a way back, in the web console and in the Mac app. Diagnostics and the activity log belong to Status. Agent properties show the configured model, sandbox, granted tools and the rights of the bound KiraBridge account. In [app cards](docs/APP-CARDS.md) (in German) you describe what you want to do in German or English, check the values without running anything, then run the action; MCP clients use `appcard.find`, `appcard.describe` and `appcard.preflight`. Cards for Apple Photos also need App Atlas and App Adapters with PhotoKit support and a helper app built on this Mac; the card names what is missing and never asks for the Photos permission on its own. A fully visible Claude Code app-access dialog can also be [steered explicitly](docs/CLAUDE-APP-DIALOG.md) (in German); KiraBridge never approves on its own, and acceptance against a real dialog is still open.

**RC97** combines discovery of tools and app actions. Each operation lists the call and required inputs or points to its exact schema. An app card marked `not_probed` still needs an availability check. New progress can end a wait on an active task early.

**Since RC96:** in the Mac app the **Tools** menu leads directly to Workspace, app cards, Apple apps, terminals, agent sessions, keyboard, diagnostics and the activity log again; in the web console the tab is called **Agent sessions**. A worker card with a proven process stays usable even when its screen state is not recognised, and the Status tile counts agent sessions in Terminal instead of active profile services. [Logic control](docs/LOGIC-CONTROL.md) (in German): `track_number` with the track name selects the target track without the pointer, also when an instrument name occurs twice; volume and pan move step by step and are read back; the mixer is opened when needed. These new write paths are tested with synthetic tracks and are not yet accepted against a real Logic project. Cards for Logic project files read tempo, key, time signature and the track list without operating Logic. Card search splits German compounds such as “Dateigröße” and finds both the file length and the space it occupies on disk.

In development, use `tool_search` for permitted operations and app actions. Try “send agent prompt”, “task progress” or “error cause”. Check app availability with `appcard.describe`. For `read_query` with `task.observe`, set `return_on_event=true` for early progress. Reuse the same `task_id` and pass the previous `next_after` as `events_after`.

If the connection is missing after Mac login, use `kirabridge doctor --live` to check [background service approval](docs/INSTALL-EN.md#status-errors-and-rollback). macOS may require approval for the next login even while a service is running. In the development version, diagnostics still show these reminders. The installation log omits them and continues to show errors.

In development, use `session_catalog` and `session_read` to identify a running Terminal.app agent. Send the exact text with `session_prompt`, using the pane ID, shell PID and agent PID. Read `prompt_delivery` on the same task to distinguish insertion, Return and an observed agent response. An existing draft stays editable until you confirm the combined text with `session_enter`. Use `terminal_control` for direct shell commands.

**Atlas overlay for Chrome, source only, not built or installed yet:** an extension with a visible on/off switch puts the control overlay on Kleinanzeigen in your normal Chrome, with the sign-in you already have. Switched off, the AI has no access; during sign-in and payment it pauses by itself. Page maps remember controls and their places, never content. Tested on a made-up practice site; on the real one so far the connection, page maps and filling the form, not publishing. Details: [Atlas overlay](docs/CHROME-OVERLAY.md) (in German).

**Discord cards, accepted in private test versions, not released:** open Discord or a saved channel in Chrome, check a message and lay it ready on the clipboard, read the public service status. Discord forbids overlays and automated accounts, so KiraBridge neither reads messages nor sends; the person pastes and sends. Details: [Discord cards](docs/DISCORD.md) (in German).

**Website cards for Reverb, Suno, OpenRouter, YouTube, Telegram, Facebook, TikTok, Instagram, GitHub, Reddit, LinkedIn, AliExpress, Alibaba, Amazon, Refurbed, Back Market, Rebuy, LapStore and buyZOXS, source only, not yet built or accepted in ChatGPT:** open pages and searches, check texts and lay them ready, name limits and costs. OpenRouter's model prices, public GitHub repositories and three status pages are read directly. For shops they explain condition grades, warranty and returns. `angebote.suchen` returns real offers with condition, total price and link, currently from LapStore and from Kleinanzeigen saved searches; it names every marketplace that may not be read. KiraBridge sends, publishes, generates and pays nothing there. Details: [Website cards](docs/WEBSITE-KARTEN.md) (in German).

**Private MarketRadar handoff (source only):** when explicitly configured for the authenticated profile, marketplace search forwards already-read public LapStore offers over a signed private loopback channel and returns the confirmed assessment and import status. The search remains usable if the connection fails. No private search-mail data is sent, and unknown camera, battery and basic functions stay unconfirmed. Not installed or live-accepted yet. [Configuration](docs/WEBSITE-KARTEN.md#privater-marketradar-kanal-quellstand).

**Quoka cards, source only, not yet built or accepted in ChatGPT:** open a page, an ad or a search by section and town, check an ad's text for links and contact data and lay it ready, name costs and rules. KiraBridge reads nothing on Quoka and neither publishes, sends nor pays. Details: [Quoka cards](docs/QUOKA.md) (in German).

**eBay cards, accepted in a private test build, not released:** open a page, an item or a filtered search, lay texts ready, remind the person of their limit before an auction ends, and practise an automatic bid on a made-up auction. eBay forbids AI bots, so KiraBridge reads nothing there and neither bids nor buys. Details: [eBay cards](docs/EBAY.md) (in German).

**KiraBridge browser, source only, not built or installed yet:** a visible browser window of its own with codes on the controls, for Kleinanzeigen first: draft ads, fill in the form, manage your own ads, draft replies, rate hits from saved-search mails. Signing in and every publication remain a click by the person in the browser. Tested on a made-up practice site; the form and management pages of the real site are not yet accepted. Details: [KiraBridge browser](docs/BROWSER.md) (in German).

**Terminal reliability (source version, not yet installed):** Automatic worker scans share a single background sweep, pause during direct terminal reads and back off when a scan cannot finish. Interrupted scans do not mark a worker as closed. An explicitly requested idle-tab close first verifies the exact selected Terminal tab, its unchanged shell process and an empty prompt; active agents and neighbouring tabs must remain untouched. Live verification on macOS is still pending.

In the development version, worker cards retain the last confirmed state when a terminal scan is interrupted. Check that the session is currently confirmed before handing off work. See [Mac app controls](docs/MAC-APP-CONTROLS.md) for each app’s prerequisites. When [routing models](docs/MODEL-ROUTER.md), a fixed choice stays fixed. If it is unavailable, the router does not switch models. Automatic free routing requires confirmed zero prices for both input and output.

Use `message get <ID>` to read an authorized record. For an automatic reply, look up `processing.reply_id` on the original request and read that ID directly. `message receive` never redelivers history. An uncertain send still returns a CLI error when the same key is used again.

In the RC91 development version, opening message history leaves acknowledgements unchanged. Direct delivery gets one attempt.

Assign the coordinator role to an agent to organize your AI team. The coordinator distributes tasks and brings results together. The role is not inherently tied to a particular provider; available combinations depend on your setup and supported interfaces.

The [central role catalog](docs/ROLE-PROFILES.md) defines coordinator, worker and housekeeper duties independently of CLI and model. KirOS can use it for team composition. Actual permissions continue to follow the configured grants.

For a short team overview, call `team_work_list` with `compact=true` and
`limit` from 1 to 100 (default 50). The response contains `work` and
`truncated`. Open assignments come first, newest first in each group.
`after` filters by sequence number. Bodies, results and raw evidence stay out
of the snapshot. Only recorded numeric usage and budget values appear.
Omit `compact` for the usual cursor-based list.

Use `team-work/codex` to filter authorized queue entries by assignee.
For addressed work, `queue_entry` includes the assignment's `assignee_session`
in the detail. Queue summaries keep the principal as the target. A manual
claim changes the project's resume phase once the work is linked to a project.
Elapsed time alone leaves the phase unchanged.

To address one active manual window, set `assignee_session` on
`team_work_create` or use `team assign TEAM codex "Review" --assignee-session 'codex#2'`.
Use the Bridge session ID belonging to the assignee. Only that authenticated
window in the original generation can claim the work. Other windows cannot
extend the claimed work via `parent_id`. The board remains shared. This starts
no CLI. Omitting the field preserves the existing inbox and retry keys.
On downgrade to `ac9f33c8`, queued and claimed targeted work must wait
for an upgrade before it can be claimed or completed.

An existing Codex window (`existing_native_codex_root`) or Claude Code window
(`separate_managed_session`) can also claim one explicitly addressed assignment.
Each step rechecks CLI authorization, the unchanged profile and the session.
A model pin, worker routing, local tool requests or MCP grants exclude this
path. Omit the target to keep the configured automatic dispatch.

The team console shows the **Target session** on the work card.
Assignment alone sends no inbox message and starts no worker. Only a claim
for this assignment proves receipt. Claim and
complete addressed work in that CLI window. The console offers these actions
only for your own unaddressed manual work with write access and no CLI binding.

Before `team_work_create`, `team_work_claim`, `team_work_progress`,
`team_work_complete` or `team_coordinator_handoff`, the bundled KirOS CLI
checks the existing `session_whoami` response.
Proceed only if `team_expected_sender_v1` is the JSON boolean `true`.
Older servers may silently ignore unknown arguments. No extra call is needed.
Pass only `principal` and `session` from that response in `expected_sender`
alongside `request`. Keep an explicit `null` for a sessionless caller.
The gateway compares both fields with the authenticated caller on each
write, including retries. A mismatch stops the call before any team action.
The check grants no rights and leaves idempotency unchanged. Older clients
can omit `expected_sender`.

Claim manual CLI work with `team_work_claim` first. Only the same authenticated
Bridge session can then report progress, complete the work or retrieve a
receipt by retrying. Another window of the same worker has its own session.
Ending or archiving the session or clearing the team session invalidates the
binding. A new idempotency key cannot transfer the assignment.

For automatic work, the CLI session must already be linked to the executing
thread at dispatch. Without that proof the task continues without CLI reports.
Use a new key for each update and reuse it for an identical retry.

```sh
kirabridge --principal "$WORKER" team progress "$TEAM" "$WORK" "Waiting for review" --blocked --key "$WORK-step-1"
kirabridge --principal "$WORKER" team progress "$TEAM" "$WORK" "Review complete" --key "$WORK-step-2"
kirabridge --principal "$WORKER" team work "$TEAM" --compact
```

MCP exposes the same operation as `team_work_progress(request)`. The compact
board shows the latest `progress` entry. A temporary blocker clears on the
next progress report. Both reports leave the task running. [Request fields](docs/TEAM-CONTRACT.md#worker-progress)

For addressed work in `accepted_manual`, `team_work_get` can include
`progress_evidence`. It identifies the latest verified worker report by
`seq`, `status` (`progress` or `blocked`), `worker_session`,
`session_generation` and `principal`. It contains no summary or history.
After a role change, a fresh report is required. A report alone cannot
establish whether the worker is active now.

With `team.coordinator_resume=false`, a new TeamWork assignment can notify
the Codex coordinator that created it. The authenticated session must match
`visible_handoffs.codex_return` at creation and delivery. A new `blocked`,
`failed` or `completed` outcome triggers one immediate attempt through the
existing Codex input channel, subject to the sender’s grants. Only the work
reference and event status are sent. A changed binding or uncertain receipt
ends the attempt. For unaddressed work a busy channel also ends the attempt.

For a new assignment to a specific Codex or Claude CLI, a claim records
receipt only. The first verified `progress` report signals the reported
start of work (`started`). Later reports signal `progress`. A `blocked`
report always signals a blocker, even before work starts. Each start,
progress report, blocker and final result gets one direct attempt per
`work_id`, `event_seq` and bound Codex destination. This requires no
Kira or Dot binding. The bridge rechecks team revision, active roles, grants,
identities and generations of both sessions just before input. Two Codex
windows must have distinct sessions.

One writer handles closely spaced reports in event order, even when a
blocker and completion arrive together. A report describes its own event.
Check `team_work_get` for current status before acting on a blocker.
Pending attempts live only in memory and expire 30 seconds after submission.
There is no retry or catch-up after restart.

For a targeted assignment with a verified chat subscription, call
`completion_event_status` with its `subscription_id` on the originating host.
Each event shows the send attempt, HTTP response and authenticated payload
receipt separately. A claim confirms acceptance only. A receipt cannot prove
that the intended chat woke up or displayed the message.

With `team.coordinator_resume` and completion notices enabled, a blocker or
completion wakes the automated delegator once per notice. For pinned
Continuation tasks, a blocker only informs the bound coordinator. Further
work stays on hold until a completed assignment passes the matching review.

In development, the opt-in Workplan Loop continues an unfinished plan in the same supported CLI session when ThreadDesk confirms the plan status and the CLI is ready. [Workplan Loop](docs/WORKPLAN-LOOP.md)


</details>

You do not have to operate every terminal yourself or pass on every task individually.

**Focus on your goals. Your AI team handles the division of work.**

## ThreadDesk – Turn conversations into knowledge

KirOS workers can read task context and record progress with verifiable ThreadDesk receipts. See [worker packages and protected access](docs/DIRECT-WORKER.md).

A good idea should not get lost in a chat history. With [ThreadDesk](https://github.com/landjunge/ThreadDesk), KiraBridge gains a shared knowledge and project environment.

While talking to ChatGPT, you can:

- Create new threads and whiteboards.
- Collect ideas and connect them.
- Develop concepts and development plans.
- Organize existing projects.
- Document decisions and progress.
- Prepare tasks for your AI agents.

Your agents can read shared whiteboards, retrieve development plans, work on tasks and document their results. This creates a growing knowledge network that you and your AI agents can build on together.

In the development source, the optional ThreadDesk read proxy can combine local thread-field and whiteboard-entry search in one bounded request. Results report per-source coverage and may be incomplete.

## Your ideas are not tied to a location

Out and about when an idea strikes? Pick up your smartphone and talk to ChatGPT.

With a configured and reachable server environment, you can work with ThreadDesk, capture ideas, create threads and develop projects even when your computer at home is switched off. With synchronization configured and working, you can later continue at your workstation using the updated knowledge base.

**Your computer can be off. Your ideas do not have to wait.**

## A family of tools working together

- **KiraBridge:** Computer control, communication and collaboration between ChatGPT, computers, servers and AI agents.
- **[ThreadDesk](https://github.com/landjunge/ThreadDesk):** Connected knowledge, ideas, projects, whiteboards, development plans and decisions.
- **[4AllPass](https://github.com/landjunge/4AllPass):** Protected management of credentials and API keys, separate from agent work.
- **[TollGate](https://github.com/landjunge/TollGate):** Budgets, usage and spending limits for AI agents. Its central family catalog is in development; KiraBridge's OpenRouter model metadata and paid-price checks use the read-only TollGate MCP catalog when available.
- **[Agent Authority](https://github.com/landjunge/AgentAuthority):** Traceability of agent activities, responsibilities and evidence of work.
- **[KirOS](https://github.com/landjunge/KirOS):** The workspace in development for organizing agent teams and starting their terminal sessions.
- **[BlockDesign](https://github.com/landjunge/BlockDesign):** A standalone layout editor, not one of the six core Family apps. Integration is not confirmed.

## The Janitor – Keep your growing knowledge organized

As ideas, projects and agents multiply, keeping everything organized becomes increasingly important. That is why we are developing a cross-product Janitor.

It is intended to regularly review project structures, identify related topics, uncover duplication and contradictions, and examine development plans for missing connections. You should not have to review every whiteboard yourself. The Janitor supports organization and proposes improvements; decisions and approvals remain under your control.

## Who is KiraBridge for?

- **Developers:** Organize projects, coordinate AI agents and delegate development tasks.
- **Independent professionals and businesses:** Simplify workflows, connect information and structure projects.
- **Project managers:** Bring tasks, decisions and progress together.
- **Creatives and researchers:** Develop ideas, organize knowledge and prepare complex projects.
- **Home users:** Simplify digital tasks using natural language.
- **People with limited access to conventional controls:** Explore alternative ways to operate a computer.

**Tracking a team assignment in this source version.** Keep the full `work_id` when you switch windows. Check the recipient, acceptance and completion separately. A session can display a task before a worker has accepted it. For upgrades and rollback, compare the source commit and bundled component revisions as well as the version number.

## Desktop and Server

### KiraBridge Desktop

Connect ChatGPT to your workstation. Use authorized files, supported applications, local tools and configured terminal agents.

In the current macOS source, KiraBridge keeps a visible command’s confirmed exit code even if it cannot read the window afterward. It reports the screen read error separately.

In the development version, the ThreadDesk dashboard has two distinct tool names: `td_dashboard` for the original interface and `td_command_dashboard` for the command with workspace and arguments. At call time the bridge requests only the schema it needs.

Both tabs in each Showbox sidebar share the available width equally.

### KiraBridge Server

Run KiraBridge on a Debian server independently of your desktop computer. The server edition runs without a graphical interface and provides authenticated MCP interfaces for supported server-side tasks. Together with a configured ThreadDesk server environment, it lets you work with your shared knowledge base while away from your workstation.

The RC91 Linux x86_64 server package includes the KirOS command line, Chat Events files and PDF reader dependency. The [RC91 release notes](docs/RELEASE-0.8.0rc91.md) describe the source candidate. Download links above refer to published builds.

### Showbox campaign panels — development source

In development source, the Showboxes add Films (a random demo every minute: general ones and the app's own), Help, News and Extras next to campaigns. Published installers do not include this yet. This includes the KirOS panel.

The standalone console source can display optional campaigns in the left and right side panels. Campaign feeds are read without console credentials; an imported ZIP is validated and stored locally for its product and side. A compatible native Family host can load the same player through the local `/showbox-panel` route. In the source of the native KiraBridge app, each side panel offers an optional Showbox tab directly under the header; the settings let you hide it per side. The helper in the published RC84 build does not yet contain that route, so these controls must not be assumed available until a matching helper build is validated and released.


## Your AI. Your rules.

KiraBridge uses defined permissions, authenticated connections and traceable workflows. You decide which tools, files and actions are available to your AI. Messages and results can be traced in the local console. Each product retains its own responsibilities.

## Availability and development status

Depending on platform, configuration and permissions, available capabilities include local computer control, MCP communication, messaging channels, agent coordination and collaboration with ThreadDesk. The shared KirOS session environment, cross-product Janitor and additional integrations are at various stages of development and testing. The technical references document the current capabilities.

<details>
<summary>Features in development</summary>

The desktop release candidate uses the package and repository pins recorded in [the machine-readable release version source](src/kirabridge/release-versions.json). Release tooling and package-contract checks read that file on macOS, Linux and Windows. The Windows parity ZIP includes this file in its checksummed inventory so the extracted runtime can load its version.
The bundled ThreadDesk source handles legacy work references in sync checkpoints and keeps invalid pending operations available for reconciliation.

ThreadDesk uses the KiraBridge runtime’s `pypdf` package for PDF imports. During preparation, the installer checks that the release interpreter can import `PdfReader` without opening a document.

KiraBridge uses the local TollGate budget gate and usage ledger. Both work without a running TollGate web server. To use the web interface, set up the server separately with its own dependencies.

An authorized ChatGPT connection can read the local accounting budget through KiraBridge. Submit `tollgate.budget.status` with empty arguments via `task_request`, then read the result with `task_get`. This requires the `tollgate.budget.status` capability and a compatible, fingerprint-approved TollGate package. The read does not create alerts. With the separate `tollgate.budget.set_policy` capability, submit a policy update for a global, provider, account or project scope. Limits are integer USD microdollars. Read the resulting policy through the status operation.

The separately granted `tollgate.admission.status` and `tollgate.admission.set_frozen` operations read and change the local TollGate gateway admission setting. The write takes a boolean `frozen` and verifies the stored setting. An environment override takes precedence. The result describes the local runtime and does not attest traffic admission in another process with a different environment.

For macOS navigation, `accessibility.inspect_metadata` reads control labels, roles and actions without requesting AXValue. Pass the exact target, element token, worker identity and element revision to `accessibility.press_metadata` for one AXPress. Read the resulting view to verify the app acted. Labels and descriptions still come from the target app.

The `fourallpass_vault_status` MCP read takes the PID and start time from `apps.list`. It uses the registered 4AllPass installation and the existing automatic metadata-read permission. It returns `locked`, `unlocked` or `unknown` from the visible header indicator. The native read restricts the snapshot to the named header and navigation controls and skips the vault contents.

To lock that vault, request `fourallpass.vault.lock` with the same PID and start time. The separately granted operation uses the current Lock button and reports success after observing the locked indicator. An uncertain reply does not trigger a repeat press. An older helper must be updated before it can verify this Lock control.

To show the registered desktop app, request `fourallpass.show`. It submits one open request and gives the desktop time to start its local core before confirming a window for the same process. An uncertain receipt never triggers another open. The caller needs the capabilities for `fourallpass.show`, `apps.launch` and `windows.list`, and its allowed filesystem roots must include the registered app bundle. An existing scoped installation keeps its configured rights on update.

For navigation in an already unlocked vault, request `fourallpass.section.open` for `entries`, `browser`, `access` or `settings`. The receipt confirms which section opened. Choosing a section never triggers an action inside it.

KirOS displays the last stored balance for the exact saved OpenRouter access under the model field. If TollGate cannot verify that account's snapshot, the display identifies that same account as unavailable.

For one configured KirOS worker, call `tollgate.worker_budget.status` with its workspace and member IDs. The separately granted `tollgate.worker_budget.set_limit` takes the returned `binding` as `expected_binding` and an absolute limit in USD microdollars. TollGate retains the worker's existing spend and rejects increases unless `authorize_increase` is explicitly set. This sets a workflow budget without changing the provider's account balance. If the configured access mapping changes, read the worker budget again before approving an update.

The team owner can pass `workspace_id` and `member_id` to `team_kiros_models` to read model prices and the balance for that member's linked access. The response omits credential references and keys. For a managed KirOS worker, the team owner can pass that `workspace_revision`, the current `access_binding` and the selected model's exact `pricing` as `expected_revision`, `expected_access_binding` and `expected_pricing` to `team_kiros_set_model`. An accepted change is picked up on the worker's next turn without starting a session.

For paid OpenRouter turns from a registered KirOS worker, the operator can map the existing worker ID under `workflow_control.openrouter_workers` to an existing TollGate project, workflow and consumer. Set the exact KirOS workspace and KiraBridge profile, plus allowed TollGate account IDs and their local environment references. The authenticated session, its process generation, the saved model and access, and the TollGate reservation must agree before sending. Set the budget in TollGate. Changing the saved model or access keeps the same budget lane. The managed KirOS launch passes the configured API profile explicitly and refuses a mismatch between the saved access and the model route.

The Hausmeister review uses the existing ThreadDesk order ID and prompt. If ThreadDesk confirms that it could not book a job, KiraBridge returns those values for the explicit KirOS order. KiraBridge requires the exact operator-bound Hausmeister session and the same order ID at admission and execution.

When KiraBridge records usage for a verified team assignment, it passes the work ID to a compatible TollGate recorder. Older recorders still receive one booking without the reference. The ID comes from the sealed assignment. Prompts and provider responses cannot supply it.

The Agent Authority observation export includes the work ID for an owned task only when the sealed request still matches and the reader has team read access and active membership. The reference identifies the assignment. It does not authenticate the exported event or prove completion.

Keep each returned `source_id` in a separate segment directory. Exports with visible team references use `kb-work-` and older projections use `kb-audit-`. If visibility changes, start a separate collection. A lost booking response is reported as unknown and never retried automatically.

The current macOS development source packages a separately pinned **KirOS.app** beside KiraBridge in the versioned release; the published RC84 predates this addition. In the updated candidate, the **KirOS** icon opens that window; both native apps participate in the centered title-bar magnet, and teams and layouts reopen from disk. The installer preserves any independently installed KirOS app and running KirOS sessions. The macOS installer also preserves independently verified native CLI launches across the Bridge service update; it does not close their terminals. Active Bridge-managed delivery or unverified work remains a separate condition. The Debian installer does not run macOS LaunchAgent checks.
In the development source, the macOS installer prepares the KiraBridge folder
under the Family root reported by `kirabridge paths`. The default is
`~/Library/Application Support/KiraBridge Family/KiraBridge`; existing folders
and data remain in place.
Running terminals keep the same session through team switches, splits,
resizing and detaching. The team sidebar shows the roster and links, and the
result sidebar previews files from the team's work folder. On macOS, new KirOS
work folders are under `~/Documents/KiraBridge Family/KirOS/` and isolated
OpenCode state is under `~/Library/Application Support/KiraBridge Family/KirOS/`.
Existing folders stay on disk. The sidebar can still show the previous team
folder until a new one has been created.

In the macOS development version, **Codex original** is available in
**Side by side** and **Grid**. Check both the thread and session IDs and
choose **Show original** only for your own session. Only then does the
view read the latest turn and show public assistant progress and answers.
With six terminals side by side, a separate row opens below them. Focus,
order, column widths and dividers stay in place. Closing the view restores
the full terminal height.

The [selector](docs/UI-SCHEMA.md#kiros-original) uses the existing local
`visible_handoffs.native_codex` binding. No extra JSON file is required.
**Unknown** means the binding or current turn could not be verified.
The view saves no transcript and starts no session.
The read-only view accepts a turn up to 8 MiB. Larger responses leave the view in the unknown state.

In KirOS and KiraBridge, each team profile shows the state of its sessions in
this workspace. Multiple sessions are counted by process state. A saved layout
alone shows no running process. **Work unverified** means the process status
cannot tell you whether the model is working. The display reads no terminal
input or output.
[Workspace controls and verification](docs/UI-SCHEMA.md#kiros-team-workspace)

After a native terminal starts, KiraBridge reports its process ID and
kernel-verified process generation to KirOS once. For a running session,
`started` records the kernel process birth time and `reserved_at` keeps the
original reservation time. A slow launch or delayed report therefore leaves
the process age accurate. The report applies only
to the reserved team, profile and Bridge session. If the binding changes or
verification fails, the sidebar shows the process as unverified. Switching
views never resends the report or starts another session.

KiraBridge removes a session from the KirOS registry only when the daemon
returns the exact session ID and `ended: true`. A timeout, a different ID or
`ended: false` leaves the entry in place. If launch preparation fails after
identity verification, only the responsible host requests cleanup, once.

If another owner claims the team member between issuance and registration,
KiraBridge requests release of only the newly issued ID. The other session
stays registered. An unconfirmed release stops the launch without a retry.

When a CLI process that KiraBridge started has already exited with code 0,
KiraBridge checks its process session twice. Two complete checks that find
no members let cleanup finish without a third scan. If a child appears
between checks, KiraBridge verifies group ownership again before acting and
checks the session afterward. Incomplete evidence leaves cleanup unconfirmed.
The time limits stay the same.

On macOS, KiraBridge uses libproc to list PIDs and checks session and group
IDs for each process. It reads detailed identity data only for the caller,
the target session and all members of its groups. This needs no extra
privileges. Missing required data or an identity change leaves cleanup
unconfirmed (`process_cleanup_unknown`). Other systems keep using `/bin/ps`.

In the Mac development build, click the **ThreadDesk** name or icon in the
header to open the full app at `/Applications/ThreadDesk.app`. If it is already
running, its window comes forward. KiraBridge keeps your current view.
Double-clicking the icon still checks for updates.
[ThreadDesk navigation](docs/UI-SCHEMA.md#threaddesk-work-area)


</details>

<details>
<summary>Download and setup details</summary>

Local paid execution requires macOS, a pinned reservation contract and an unambiguous worker account. Catalog hosts cannot change local budget limits.

For textutil conversions with an explicit output file, a missing result returns textutil_output_missing even when the command exits successfully.

The sips width and height actions only create a report when the requested dimension is a positive pixel count. Missing dimensions return image_dimension_unavailable.

After a successful cmp comparison, KiraBridge verifies that the new report is a regular, empty file. Prefix comparisons cover only the requested bytes.

For plutil extraction and type queries, KiraBridge checks array indices in readable XML, binary and JSON property lists up to 8 MiB before invoking the tool. Invalid indices return invalid_plist_array_index without output.

Spotlight file reports check the name or byte count against the source before writing a new file. Missing or stale metadata produces an error.

Simulator cards can export device states with `simctl list -j devices`. The chosen JSON file includes local names, IDs and paths.

Logic Pro track selection recognises muted tracks. If two tracks share a name, supply the track number as well, even if only one is muted.

Since RC115, agents can find Logic Pro commands and run them by name through the key commands currently set in Logic. Commands that delete, record or replace need a separate action. If nothing visibly changes, the result says so (`sent_not_confirmed`); check Logic before repeating. Logic Pro 12.2 with German interface only. Searching opens no window and a command takes about a second. Commands without a key get their own code once ([guide, German](https://github.com/landjunge/KiraBridge-App-Atlas/blob/main/docs/LOGIC-KEYS.md)).

Agents can also keep their own editable card drafts and notes (`appcard.personal`), separate for each agent. Only saved drafts survive a restart, and drafts are never executed. See [app cards (German)](docs/APP-CARDS.md).

The live card reads the displayed track number when adding a track. Deletion requires a unique name, matching number and a single verified selection. Mute is checked on the track header. With Cycle active the playhead can return to bar 1 independently of the left locator. Marker edits reuse one temporary marker list for the checks before and after the edit. Close an existing marker list first.

**Update App Atlas from GitHub.** On macOS or Windows, run `kirabridge appcards github`
to check and activate the published cards for this computer. Use `--commit` with the full
Atlas main commit to require a specific revision. The running service picks up the verified
catalog on its next lookup. No new permissions or rebuild are needed for compatible cards.
Cards that need a newer KiraBridge are skipped and reported.
For a sequence, separate requests with “then” in `appcard_select` and review each suggestion.
See the [import and verification guide](docs/APP-CARDS.md) (German).

**App cards — tried privately since RC94.** Card packages from KiraBridge App Atlas can be
imported, listed and run: in the Mac app under **Tools → App cards**, in the console, or with the `appcard.run`
operation, under the normal KiraBridge permissions. App actions need the separate KiraBridge
App Adapters library; system tools need the App Atlas runner. New card versions can be taken
over from a chosen folder. In source only, with an App Atlas that ships `pathway`: `appcard.run`
also takes `app` and `intent`, accepts object names, and reads a change back before calling it
confirmed; changing or deleting always needs a named target. For Finder reads a unique file name is
enough, and card calls are prepared noticeably faster. The Mac app also lists Finder and Dock as running apps.
For built-in apps such as TextEdit, ColorSync Utility and System Events, KiraBridge checks the bundle ID and version at the standard system path before asking Spotlight.
System Events checks newly created files and folders at their destination. After a rename or move, it checks that the original item reached the new path.
With the A2M companion card, ChatGPT can save a list of MIDI note events from a 48 kHz mono or stereo WAV file up to 30 seconds long. The helper uses a separate offline Audio Unit instance and requires the Swift toolchain. Gate threshold, input gain and velocity gain apply only to that conversion.
For Ableton Live 12 sets the offline companion reports track and scene counts and the manual tempo. A tempo change creates a separate set, preserving tempo automation. Opening the result in Live requires independent verification.
On macOS, `apps.quit` requests a graceful quit once and briefly checks the same process for termination. If `termination_confirmed` is false, check the process again. A save dialog can keep the app open.
The Agent Authority companion uses the installed engine to inspect a selected local directory of JSON observations or JSONL workflow events. It writes one new text, JSON or HTML report. Reports do not authenticate the claims they describe.
The ALCOM companion reads Unity and package versions from a selected project using vrc-get 1.9.2. It creates a new JSON file without updating repositories or changing the project.
Waves CODEX can look up the label and range of a parameter ID in its installed V15 table without starting audio.

Waves CR8 Sampler can look up the label and range of a parameter ID in its installed V15 table without starting audio.

CrossOver lists a single CAB archive with its verified local cabextract without extracting files or starting Wine.

CueMix FX can look up an exact page and field in the local TouchOSC layout without sending messages.

Cursor can use its bundled ripgrep to find TODO and FIXME lines or Git conflict markers in a selected file and save numbered matches.

DaVinci Resolve can check the structure and RGB row counts of local Cube LUTs without opening a project.

Disk Utility can report DMG format, sector count and logical size using hdiutil without mounting the image.

djay Pro can list matching bundled MIDI controller profiles and their mapping counts without starting playback.

Electric Grand 80 can read local Waves V15 parameter scales without starting audio.

Electric200 can read local Waves V15 parameter scales without starting audio.

Electric88 can read local Waves V15 parameter scales without starting audio.

Waves Element reports numeric ranges, omitted mappings and missing scales from its installed Element2 parameter table.

Eos Family Welcome Screen can report all hint variants of a local fixture default without opening a show or sending OSC.

EZmix can set and verify four percentages on an isolated Toontrack AU 2.2.4 instance. It leaves live mixes untouched.

FL Studio 20 can inspect local FLP headers without opening a session. Its bundle version supplies the missing short version.

Flow Motion can read local Waves V15 parameter scales without starting audio.

GarageBand can report tempo, meter, key, sample rate and track count from a selected MetaData.plist.

GitHub Desktop can summarize per-file changes in a local patch without applying it.

Waves Grand Rhapsody reports numeric ranges and missing scales from its installed GrandRhapsody parameter table.

Grapher can look up an installed 2D or 3D equation template by name and save the raw expression.

Waves GTR 3.5 reports numeric ranges and missing scales from its installed V15 parameter table.

Waves GTRSolo 3.5 reports numeric ranges and missing scales from its installed V15 parameter table.

Heat Up 3 can set and verify four normalized Master ADSR percentages on an isolated Initial Audio AU 3.6.3 instance. It leaves live mixes untouched.

HTML5 and CSS QuickLook Guide can read one or all local lesson durations from MP4 headers without playback.

Hybrid reads VST ranges, units and defaults by number or unique name from the installed component.

Hype4 can report container IDs and linked scripts in exported HTML without running JavaScript.

iControls Pro Mapper reports all four layers from a mapping file without MIDI transfers.

IDLE checks UTF-8 module syntax and indentation offline using the system Python parser in 3.8 grammar mode without executing the module.

iMazing reports title, domain and field count from a bundled profile manifest without opening backups or installing profiles.

iMovie reads scene size, duration, nominal frame rate and NTSC flag from Motion templates offline.

IntroMate reports the duration of one or all built-in movie effects without playback.

iTerm reads built-in preset colors without opening a shell or changing any profiles.

RX 12 inspects XML presets and JSON module chains without starting the audio engine.

Keka-compatible XZ compression uses the system tool. Unpack a single stream up to 16 MiB per input and output to a new file.

KieselWesen can export node IDs and weighted edges from a run without including event history.

LyricsX counts leading LRC and LRCX timestamps, duplicates and backwards jumps without exposing text.

MAMP compares upload and POST limits in a php.ini file without starting services.

Motion Designer reports the duration of one or all built-in movie effects without playback.

MovieMator Video Editor inspects MLT timelines and internal source references without opening media.

MPC Beats checks MIDI Learn assignments in XMM files without sending device messages.

MPC Expansion Builder checks XML identifiers and file names without following paths.

Mylio checks for seven XMP fields without returning any values or opening images.

Notability counts files, PDFs and image folder entries in .note archives without extracting them.

OrbStack reads status, version or the first help line for a known command from a verified orbctl build. Machine operations are excluded.

Waves OVox reports numeric ranges and missing scales from its installed V15 parameter table.

Waves PRS Archon reports numeric ranges and missing scales from its installed V15 parameter table.

Waves PRS Dallas reports numeric ranges and missing scales from its installed V15 parameter table.

Waves PRS V9 reports numeric ranges and missing scales from its installed V15 parameter table.

QLMarkdown converts basic Markdown to an HTML fragment without links or embedded images. Input is limited to 256 KiB.

Shapr3D counts files, drawing and preview entries in local .shapr archives up to 32 MiB without extracting content.

Waves StudioVerse Instruments reports numeric ranges and missing scales from its installed V15 parameter table.

Suspicious Package reads signature status and component information from flat .pkg files using spkg.

TabifyIndents converts leading tabs and spaces at widths 2, 4 or 8 in a fresh UTF-8 file. Leading whitespace inside multiline strings also changes.

Time Machine reports the exclusion status of one file in a new text file. This does not confirm an existing backup.

Unity Hub verifies the required editor from ProjectVersion.txt without launching or installing it.

Velvet reads parameter ranges and defaults from the installed Audio Unit table by number or exact name.

VideoEraser counts catalog entries by name in the local effect or motion table, using effect:Transition or motion:Transition.

Visual Studio Code uses bundled ripgrep to find TODO, FIXME and Git conflict markers with line numbers in a single file.

VLC reads media duration in milliseconds from a temporary copy of a local WAV, FLAC, MP4 or MOV up to 512 MiB without playback.

VMware Fusion compares two declared capacity fields in a local monolithicSparse VMDK without mounting the disk.

CodeCows can search the installed catalog for a line of text and write numbered matches to a new file without touching the clipboard.

Chess can check coordinate moves from a text file and save the final board with the installed Sjeng engine. No game window opens.

Carbon Copy Cloner can report logical and allocated bytes for a local file. The card checks both values against the filesystem without starting backup tasks.

CapCut supports centered PNG crops in 9:16, 16:9 and 1:1 using installed templates and macOS sips. Each crop requires a new output file.

BOSS TONE STUDIO for RC can check local PCM WAV files for RC compatibility and convert them to 44.1 kHz PCM16. The card does not write to a device.

Boop provides ten local transformations for JSON, Markdown, URL components and line editing. Input is a UTF-8 file up to 1 MiB.

The Books card creates local EPUB files with navigation from German UTF-8 text. It leaves the library unchanged.

Blender exports boxes and cylinders as new OBJ files from an empty scene. The card works offline with integer dimensions between 1 and 1000 Blender units.

beaTunes5 reads local WAV headers without opening a library. The adapter uses the installed beaTunes runtime and the Java compiler from Android Studio 2020.3.

Automator filters nonempty UTF-8 lines by prefix, inclusion or exclusion using the built-in paragraph action. The card cannot execute supplied workflows.

The local Fusion 360 report counts stream pairs and PNG previews in supported F3D archives up to 64 MiB. It does not validate geometry.

The Audacity card reports the build and Qt version and checks Nyquist initialization with the built-in self-test. Both diagnostics write new text files.

AnyTrans 8.9 can use its bundled FFmpeg to save a local WAV file as a new 16 kHz, 16-bit mono WAV file without connecting a mobile device.

Antigravity IDE can use its bundled ripgrep to find TODO and FIXME lines or Git conflict markers in a single file. Matches and line numbers go to a new file. No report is created on an empty result.

The Android Studio card lists JAR or APK entries and reports public declarations from a compiled Java class using the bundled JDK. Each command writes a new text file without launching the project.

**RC114 source.** After Finder duplicates a file, KiraBridge compares the single new file with the unchanged source. For a new Notes note it reads back the ID, folder and body. A batch continues only on confirmation. If the check fails, inspect the original task before taking further action. KiraBridge never repeats the write automatically.

**App cards in the RC113 source.** Ask for the file name, size and modification date together. ChatGPT can use `appcard_select` to find the card and its functions, then send all steps for that card in one `appcard_batch` order, including a 37-step sequence or a larger job. Independent property reads can overlap. Later steps can use earlier results. Each step retains its own permissions and receipt. Check the original task IDs after an interruption.

For compact catalog results use `appcard.find` with `compact=true`. With a card ID alone, `appcard.describe` lists functions using `limit` and `offset`. Add an action ID for live details. Use the returned `package_sha256` as `expected_package_sha256` on individual `appcard.run` requests to detect package changes.

**Finder in RC113.** When `action_request` offers `finder_reads`, you can request multiple independent file or folder properties in one call. Give each request an absolute path, its own task ID and its own idempotency key. KiraBridge checks permissions for each request and stops if approval is pending or a step fails. Check `results` and `unsubmitted` before continuing.

KiraBridge verifies a nonempty Finder comment against the stored text and the identity of the file or folder.

Finder checks newly created folders at the destination path. For renames and moves on the same volume, KiraBridge also checks file identity. If the result is `not_confirmed`, inspect the destination before issuing another command.

With Atlas installed, `appcard.find` also accepts German app names. Use `app="Erinnerungen"` and `query="Erinnerung erstellen"` to find actions for reminders with or without a due date.

For Calendar, search with `appcard.find`, `app="Kalender"` and `query="Ereignis erstellen"` to find
`script.make.event`. Supply the calendar name as `container`, the title as `summary` and ISO 8601
timestamps as `start` and `end`. The check uses the returned event UID in the target calendar.
If you see `not_confirmed`, first use `script.exists.event` with the calendar name as `calendar`
and the UID as `object`. Creating the event again can leave a duplicate.

Notes can be created, found, read, appended to, replaced, renamed, moved and deleted by title. With the Notes text card in RC113, you can also create and rename folders, list their notes, view accounts and attachment names, and remove an empty folder by ID and matching name.
See the [app card guide](docs/APP-CARDS.md) for details. Each app and result in the list starts with the icon of the installed app; system tools share one symbol, and a placeholder with the initial stands in when no icon is available (not installed yet).

## Downloads

The rc88 adapter has no account-bound TollGate dispatcher. Paid OpenRouter models are blocked even when a price limit is configured.

**Private test builds:** An installed development build may be newer than the public downloads. Private packages are not public releases.

- **macOS Intel and Apple Silicon** · [PKG installers for the app and service](docs/INSTALL-EN.md) are available for both architectures.
- **Debian x86_64:** Separately published server packages.
- **Windows:** Experimental packages with their own test evidence.
- **Linux Desktop** · Coming soon.

[Releases and checksums](https://github.com/landjunge/KiraBridge/releases)

## Getting started

1. Install KiraBridge on your computer or server.
2. Set up the connection to ChatGPT.
3. Define the permissions you want to grant.
4. Start with a small task, such as reading a file from an authorized folder.
5. Expand your workspace with additional agents and tools.

### Installation guides

- [macOS](docs/INSTALL-EN.md)
- [Debian Server](docs/INSTALL-LINUX-SERVER.md)
- [Windows](docs/WINDOWS-SETUP.md)
- [Connect ChatGPT](docs/CHATGPT.md)

</details>

## Technical documentation

Input-only completion reports submitted. It does not confirm work or a reply. OpenRouter progress distinguishes preparation, attempt and HTTP acceptance.

Manual workers must claim an assignment before completing it. If you claim through a CLI session, complete the work from that same active session. An archived session can still acknowledge earlier deliveries. Linked KirOS members require a registry that supports exclusive claims.

- [Technical reference and platform evidence](docs/README-REFERENCE.md)
- [Terminal and desktop interface](docs/UI-SCHEMA.md)
- [CoreMIDI](docs/COREMIDI.md) and [MIDI routing and virtual MCU control](docs/MIDI-ROUTER-MCU.md) (German, optional MIDI backend)
- [CLI version inventory](docs/CLI-VERSION-INVENTORY.md)
- [Local hardware adapters and Soundcraft Ui24R controls](docs/HARDWARE-ADAPTERS.md) (development)
- [Native Codex binding](docs/NATIVE-CODEX-BINDING.md)
- [Codex progress and final replies over MCP Events (experimental, isolated Debian test)](integrations/chat-events/README.md)
- [Diagnostics and retention](docs/DIAGNOSTICS-20261018.md)

KirOS checks the selected terminal and the active input field before forwarding manual input.

## License

[Netzwerkpunkt Personal Use License 1.0](LICENSE)

---

**You bring the ideas. Your AI helps you turn them into reality.**

KiraBridge – Your voice. Your knowledge. Your AI team.
