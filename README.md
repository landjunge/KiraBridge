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

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/design/wordmarks/KiraBridge-dark.svg"><img src="assets/design/wordmarks/KiraBridge-light.svg" alt="KiraBridge" width="312"></picture></p>

<!-- AUTO-DOWNLOADS:START -->
<p align="center">
  <img src="assets/readme/download-macos-apple-silicon.svg" alt="macOS Apple Silicon: In Vorbereitung / Coming soon" width="190" height="52">
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc84/KiraBridge-macOS-Intel.dmg" title="KiraBridge-macOS-Intel.dmg herunterladen / download"><img src="assets/readme/download-macos-intel.svg" alt="Download macOS Intel 0.8.0rc84" width="190" height="52"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc83/KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip" title="KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip herunterladen / download"><img src="assets/readme/download-windows.svg" alt="Download Windows 0.8.0rc83" width="190" height="52"></a>
  &nbsp;
  <img src="assets/readme/download-linux-desktop.svg" alt="Linux Desktop: In Vorbereitung / Coming soon" width="190" height="52">
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/linux-v0.8.0rc83/KiraBridge-0.8.0rc83-Linux-x86_64.tar.gz" title="KiraBridge-0.8.0rc83-Linux-x86_64.tar.gz herunterladen / download"><img src="assets/readme/download-debian-server.svg" alt="Download Debian Server 0.8.0rc83" width="190" height="52"></a>
</p>
<!-- AUTO-DOWNLOADS:END -->

**Intel Mac:** The DMG button installs only the desktop app. For the app **and** the KiraBridge service, use `KiraBridge-macos.tar.gz` from the Intel release and follow the setup steps below.

**Published downloads:** macOS Intel **0.8.0rc84**, Windows x64 **0.8.0rc83**, Debian Server x64 **0.8.0rc83**. The source on `main` is currently **0.8.0rc88**; that is not a published installer. See [GitHub Releases](https://github.com/landjunge/KiraBridge/releases) for packages and checksums.

The buttons link to published installers from the latest eligible desktop release and the separate Debian Server release track. Successful macOS builds on `main` store temporary artifacts in GitHub Actions. The published Windows x64 preview is a standalone ZIP. Use the Windows setup guide below for installation. [macOS builds on main](https://github.com/landjunge/KiraBridge/actions/workflows/macos-build-main.yml) · [Windows setup](docs/WINDOWS-SETUP.md)

<sub>macOS DMG builds: not notarized by Apple. On first launch, macOS may require approval in System Settings → Privacy & Security. The existing macOS archive is not a DMG.</sub>

<p align="center"><strong>Talk to your AI. KiraBridge connects your voice to direct computer control.</strong></p>


### Which download do I need?

- **Intel Mac, desktop app only:** Use the **macOS Intel** DMG button above. It does not install the KiraBridge service.
- **Intel Mac, desktop app and service:** Download `KiraBridge-macos.tar.gz` and its SHA-256 checksum from the [same Intel release](https://github.com/landjunge/KiraBridge/releases/tag/v0.8.0rc84). Verify the archive and follow the [macOS installation guide](docs/INSTALL-EN.md) to run the included installer.
- **Windows x64:** Extract the Windows ZIP and double-click `Einrichtung-starten.cmd` to open the setup wizard. [Windows setup](docs/WINDOWS-SETUP.md)
- **Debian Server x64:** Use the separate server download and follow the [Debian server guide](docs/INSTALL-LINUX-SERVER.md).

[Connect ChatGPT](docs/CHATGPT.md) after installation. Downloading or installing KiraBridge does not connect your account.

<!-- family-discovery-v1 -->
## The KiraBridge Family

**Say what needs doing. Let several AI CLIs work on one task.**

Give KiraBridge a task in ChatGPT by voice or text. In KirOS, you can build a team from CLIs like Codex and Claude and choose one to coordinate the others, even across providers. The coordinator splits the work, assigns parts to the other CLIs, and brings their results together. KirOS manages the terminal sessions and shows them side by side, so you don't have to guess which of three Codex windows belongs to your task.

ThreadDesk is the team's shared memory: it keeps ideas, decisions and progress together. If another agent takes over, it can see what has already been tried and where to pick up.

The tools can be used separately. Together, they aim to make the whole task traceable: which session took it on, what access was approved, what it cost, and what evidence supports the result. That's where 4AllPass, TollGate and Agent Authority fit in. With KiraBridge, you can reach the tools by voice and also operate functions you have authorized on your computer.

We're still building this. Each repository explains what you can try today and what is still in development. Testers, bug reports and contributions are welcome.

- [KirOS](https://github.com/landjunge/KirOS#readme): Standalone CLI and visible agent sessions.
- [ThreadDesk](https://github.com/landjunge/ThreadDesk#readme): Project decisions and handoff context.
- [TollGate](https://github.com/landjunge/TollGate#readme): Model routing and budget controls.
- [4AllPass](https://github.com/landjunge/4AllPass#readme): Local password vault.
- [AgentAuthority](https://github.com/landjunge/AgentAuthority#readme): Read-only agent activity and evidence.
- [KirasShowbox](https://github.com/landjunge/KirasShowbox#readme): Self-hosted previews and embeds.

**Contribute:** [See open tasks and report issues](https://github.com/landjunge/KiraBridge/issues).

**Good first issues:** [Check the Intel Mac first run](https://github.com/landjunge/KiraBridge/issues/521) · [Clarify connecting ChatGPT](https://github.com/landjunge/KiraBridge/issues/522).

## You speak. Your AI team gets to work.

**One conversation. Multiple AI agents. One shared project.**

Imagine talking to ChatGPT in live voice mode, naturally, without having to enter complicated commands. Develop an idea, discuss a project or explain what you want to achieve. This time, the work does not end with a reply in the chat.

With KiraBridge, your AI can work with your computer, organize information, create development plans and delegate tasks to other AI agents. While you are already thinking about your next idea, your AI team can work on putting it into practice.

## Your voice becomes the interface

KiraBridge connects ChatGPT to your computer, your servers and a family of specialized tools. Speak naturally to read and edit authorized files, operate supported applications, run permitted commands, organize projects and delegate tasks. You decide what your AI is allowed to do.

## An entire AI team instead of a single assistant

KiraBridge connects configured terminal agents such as Codex, Claude and Qwen through shared messaging channels. Agents can communicate, exchange tasks and report results.

In the development version, KiraBridge checks the selected Mac terminal tab again before pasting and pressing Return. An acknowledgement confirms that the recipient received the message. A reply and task completion are tracked separately. If the outcome is unclear, check the task status. Do not send the same message again without confirming it was not accepted.

In the RC91 development version, opening message history leaves acknowledgements unchanged. Direct delivery gets one attempt.

Assign the coordinator role to an agent to organize your AI team. The coordinator distributes tasks and brings results together. The role is not inherently tied to a particular provider; available combinations depend on your setup and supported interfaces.

The [central role catalog](docs/ROLE-PROFILES.md) defines coordinator, worker and housekeeper duties independently of CLI and model. KirOS can use it for team composition. Actual permissions continue to follow the configured grants.

In development, the opt-in Workplan Loop continues an unfinished plan in the same supported CLI session when ThreadDesk confirms the plan status and the CLI is ready. [Workplan Loop](docs/WORKPLAN-LOOP.md)

You do not have to operate every terminal yourself or pass on every task individually.

**Focus on your goals. Your AI team handles the division of work.**

## ThreadDesk – Turn conversations into knowledge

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
- **[TollGate](https://github.com/landjunge/TollGate):** Budgets, usage and spending limits for AI agents.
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

## Desktop and Server

### KiraBridge Desktop

Connect ChatGPT to your workstation. Use authorized files, supported applications, local tools and configured terminal agents.

In the current macOS source, KiraBridge keeps a visible command’s confirmed exit code even if it cannot read the window afterward. It reports the screen read error separately.

In the development version, the ThreadDesk dashboard has two distinct tool names: `td_dashboard` for the original interface and `td_command_dashboard` for the command with workspace and arguments. At call time the bridge requests only the schema it needs.

In the RC91 Mac app, a colored stripe helps you match a ThreadDesk entry to its links and document title. Both tabs in each Showbox sidebar share the available width equally.

### KiraBridge Server

Run KiraBridge on a Debian server independently of your desktop computer. The server edition runs without a graphical interface and provides authenticated MCP interfaces for supported server-side tasks. Together with a configured ThreadDesk server environment, it lets you work with your shared knowledge base while away from your workstation.

The RC91 Linux x86_64 server package includes the KirOS command line, Chat Events files and PDF reader dependency. The [RC91 release notes](docs/RELEASE-0.8.0rc91.md) describe the source candidate. Download links above refer to published builds.

### Showbox campaign panels — development source

The standalone console source can display optional campaigns in the left and right side panels. Campaign feeds are read without console credentials; an imported ZIP is validated and stored locally for its product and side. A compatible native Family host can load the same player through the local `/showbox-panel` route. In the source of the native KiraBridge app, each side panel offers an optional Showbox tab directly under the header; the settings let you hide it per side. The installed RC84 helper does not yet contain that route, so these controls must not be assumed available until a matching helper build is validated and released.

## Your AI. Your rules.

KiraBridge uses defined permissions, authenticated connections and traceable workflows. You decide which tools, files and actions are available to your AI. Messages and results can be traced in the local console. Each product retains its own responsibilities.

## Availability and development status

Depending on platform, configuration and permissions, available capabilities include local computer control, MCP communication, messaging channels, agent coordination and collaboration with ThreadDesk. The shared KirOS session environment, cross-product Janitor and additional integrations are at various stages of development and testing. The technical references document the current capabilities.

The current macOS development source packages a separately pinned **KirOS.app** beside KiraBridge in the versioned release; the published RC84 predates this addition. In the updated candidate, the **KirOS** icon opens that window; both native apps participate in the centered title-bar magnet, and teams and layouts reopen from disk. The installer preserves any independently installed KirOS app and running KirOS sessions.
In the development source, the macOS installer prepares the KiraBridge folder
under the Family root reported by `kirabridge paths`. The default is
`~/Library/Application Support/KiraBridge Family/KiraBridge`; existing folders
and data remain in place.
Running terminals keep the same session through team switches, splits,
resizing and detaching. The team sidebar shows the roster and links, and the
result sidebar previews files from the team's work folder.
[Workspace controls and verification](docs/UI-SCHEMA.md#kiros-team-workspace)

The macOS development source also provides a read-only **ThreadDesk** work area
for marked threads, whiteboards and their visible dependencies. It requires a
compatible ThreadDesk connection. The full ThreadDesk app remains available
from the work area. [ThreadDesk work area](docs/UI-SCHEMA.md#threaddesk-work-area)

## Downloads

The rc88 adapter has no account-bound TollGate dispatcher. Paid OpenRouter models are blocked even when a price limit is configured.

**Private test builds:** An installed development build may be newer than the public downloads. Private packages are not public releases.

- **macOS Intel:** Published desktop packages.
- **Debian x86_64:** Separately published server packages.
- **Windows:** Experimental packages with their own test evidence.
- **macOS Apple Silicon and Linux Desktop:** Coming soon.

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

## Technical documentation

Input-only completion reports submitted. It does not confirm work or a reply. OpenRouter progress distinguishes preparation, attempt and HTTP acceptance.

Manual workers must claim an assignment before completing it. If you claim through a CLI session, complete the work from that same active session. An archived session can still acknowledge earlier deliveries. Linked KirOS members require a registry that supports exclusive claims.

- [Technical reference and platform evidence](docs/README-REFERENCE.md)
- [Terminal and desktop interface](docs/UI-SCHEMA.md)
- [CoreMIDI](docs/COREMIDI.md) and [MIDI routing and virtual MCU control](docs/MIDI-ROUTER-MCU.md) (German, optional MIDI backend)
- [CLI version inventory](docs/CLI-VERSION-INVENTORY.md)
- [Native Codex binding](docs/NATIVE-CODEX-BINDING.md)
- [Codex progress and final replies over MCP Events (experimental)](integrations/chat-events/README.md)
- [Diagnostics and retention](docs/DIAGNOSTICS-20261018.md)

KirOS checks the selected terminal and the active input field before forwarding manual input.

## License

[Netzwerkpunkt Personal Use License 1.0](LICENSE)

---

**You bring the ideas. Your AI helps you turn them into reality.**

KiraBridge – Your voice. Your knowledge. Your AI team.
