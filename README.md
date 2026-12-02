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
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc83/KiraBridge-macOS-Intel.dmg" title="KiraBridge-macOS-Intel.dmg herunterladen / download"><img src="assets/readme/download-macos-intel.svg" alt="Download macOS Intel 0.8.0rc83" width="190" height="52"></a>
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/v0.8.0rc83/KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip" title="KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip herunterladen / download"><img src="assets/readme/download-windows.svg" alt="Download Windows 0.8.0rc83" width="190" height="52"></a>
  &nbsp;
  <img src="assets/readme/download-linux-desktop.svg" alt="Linux Desktop: In Vorbereitung / Coming soon" width="190" height="52">
  &nbsp;
  <a href="https://github.com/landjunge/KiraBridge/releases/download/linux-v0.8.0rc83/KiraBridge-0.8.0rc83-Linux-x86_64.tar.gz" title="KiraBridge-0.8.0rc83-Linux-x86_64.tar.gz herunterladen / download"><img src="assets/readme/download-debian-server.svg" alt="Download Debian Server 0.8.0rc83" width="190" height="52"></a>
</p>
<!-- AUTO-DOWNLOADS:END -->

The buttons link to published installers from the latest eligible desktop release and the separate Debian Server release track. Successful macOS builds on `main` store temporary artifacts in GitHub Actions. While Windows shows **Coming soon**, no public installer is available here. The Windows setup guide is for users who already have a package. [macOS builds on main](https://github.com/landjunge/KiraBridge/actions/workflows/macos-build-main.yml) · [Windows setup](docs/WINDOWS-SETUP.md)

<sub>macOS DMG builds: not notarized by Apple. On first launch, macOS may require approval in System Settings → Privacy & Security. The existing macOS archive is not a DMG.</sub>

<p align="center"><strong>Talk to your AI. KiraBridge connects your voice to direct computer control.</strong></p>


## Benefits

KiraBridge connects an authorized ChatGPT chat, including voice, to tools on your
own computer. Ask it to work on files in a project, run an allowed command or
hand work to a configured terminal agent. You choose the scope and approval
rules. The local console shows requests, messages and results.

## Features

The opt-in macOS TollGate pilot uses a signed helper and an isolated test home to show the dashboard below the shared header. KiraBridge and its KirOS terminal keep their existing state when switching views. Visible acceptance with the genuine dashboard is pending. [Pilot setup and ownership](docs/UI-SCHEMA.md#layout-and-ownership)

| Status | What you can use |
| --- | --- |
| Available | The macOS Intel release supports desktop setup and authorized local computer control. Debian x86_64 runs the headless MCP service with authenticated access, user-service installation and rollback. Capabilities depend on the host and the requested grant. |
| Available in configured source setups | The current macOS Workspace groups voice, CLI cards and the Team inbox. Asked "is there a message for us?", ChatGPT reads the newest messages for you and itself aloud, newest first. KiraBridge can hand work to bound Codex and Grok Build terminals. The source includes ACP adapters for Claude, Grok, Qwen and OpenCode. Each adapter has its own setup, provider requirements and session checks. ThreadDesk and the other family tools are optional. Agent cards show which settings apply to the next start and which profile states need a fresh check. On macOS, a selected supported profile can start from its card when several profiles share a CLI executable. |
| Experimental | Newer source builds and Windows packages are candidates with their own test evidence. Completion Events require a configured callback and a verified subscription. An accepted webhook alone establishes delivery to that endpoint. |
| Planned | Wider platform coverage and additional agent adapters are tracked separately from released packages. |

The current source keeps up to 5,000 active diagnostic entries. It archives the
oldest entries first and removes archived payloads after seven days. Routine MCP
health successes stay out of durable storage. The existing audit chain retains
proof of expired ranges. [Diagnostic retention and upgrade details](docs/DIAGNOSTICS-20261018.md#begrenzung-rotation-und-aufbewahrung)

The current development source includes a pinned KirOS CLI. The sixth
family target opens the terminal chat in an app-owned terminal when the active
installation and launcher are verified. The session stays open when you switch
views. Two tabs under the header switch between the KiraBridge workspace and
the embedded KirOS session; in the KirOS tab the right column lists the newest
files in the KirOS work folder with a Quick Look preview.
KirOS is the fourth CLI; its model calls run through `openrouter_api`.
The agent kind `kiros` delivers work only into the visible KirOS session: the
text appears at an empty `kiros>` prompt, and KirOS answers the sender.
Each CLI session can get its own session id such as `claude#2` (`session_issue`,
owner only). A CLI started with that credential file speaks as this session; team
messages can name a session, and a reply reaches only the session that asked.
A card start issues the session automatically and hands the CLI only the file path.
In the development source, **Tools → Agent sessions** archives sessions once
their process end is verified. Reusable and unresolved sessions stay visible.
Archived sessions retain their IDs and history. [Session lifecycle](docs/UI-SCHEMA.md#agent-sessions)
An `openrouter_api` request can choose one model from the reviewed list;
`agent_inventory` lists these models and the agent's file tools.
The KirOS card starts KirOS visibly in its work folder, with a model from that
list and file tools on or off; a running KirOS session is never started twice.
The card reports an observed KirOS process and points to the KirOS tab or an
existing visible session.
The macOS development package and the Windows offline package built from
source bundle TollGate. KiraBridge checks its budget
before an agent run and records the reported cost after the run. A daily limit
you set in TollGate can block a run.
[Desktop behavior](docs/UI-SCHEMA.md) · [KirOS facade](docs/KIROS-API.md)

## Downloads

The download buttons list the published installers by platform. Debian Server
has its own release track and runs headless. A platform marked **Coming soon**
has no installer in the selected public release.
[Releases and checksums](https://github.com/landjunge/KiraBridge/releases)

Automatic macOS builds on `main` provide temporary GitHub Actions artifacts
for development and testing. Public installers are attached to a GitHub
Release. [Platform evidence and build history](docs/README-REFERENCE.md)

## Installation

1. **Install or update.** If your download is a DMG, open it, drag `KiraBridge.app`
   to `Applications` and launch it. Otherwise download and fully extract
   `KiraBridge-macos.tar.gz`, then run `sh ./install.sh --desktop
   --require-visible-terminal` from the extracted `KiraBridge` directory in a
   separate Terminal window. Follow its confirmation. Preserve running agent
   sessions.
2. **Open the app.** The installer updates the service and desktop app together.
   Open `KiraBridge.app` in `~/Applications`. Existing settings and credentials
   remain; the installer creates a rollback backup.
   In the current source, desktop updates also refresh the linked ChatGPT Events
   sender path and keep its separate MCP 2 runtime and existing tunnel settings.
   The development source also supports an [optional private MCP 2 socket](integrations/chat-events/README.md#optionaler-privater-http-transport).
3. **Connect your chat.** Follow the [ChatGPT connection guide](docs/CHATGPT.md#english-connect-then-confirm-the-actual-task).
   Start by asking it to read a small file from an allowed folder. Approve the
   request if asked, then check the result in your chat.

The macOS desktop installer in the development source shows the Family folder
it prepares. The default is `~/Library/Application Support/KiraBridge Family/KiraBridge`.
Existing data stays in place. [Family path details](docs/README-REFERENCE.md#installation)

- **macOS Intel:** use the released package and its setup guide. Check the app
  or `kirabridge status` for the running version. [macOS installation](docs/INSTALL-EN.md)
- **Debian x86_64:** install the separately published archive as your regular
  user. Follow the checksums, user-service and rollback steps. [Debian Server installation](docs/INSTALL-LINUX-SERVER.md)
- **Windows:** use the setup guide if you already have a Windows package.
  [Windows setup](docs/WINDOWS-SETUP.md)

## Documentation

- [ChatGPT connection and first verification](docs/CHATGPT.md#english-connect-then-confirm-the-actual-task)
  In the development source, `operation_catalog(overview=true)` lists permitted operations,
  MCP routes and provider availability. Runtime readiness is `not_probed`. For an exact argument
  schema, use `operation_catalog(operations=["file.read"], compact=true)` in a separate call.
  [Find operations and schemas](docs/CHATGPT.md#find-the-operation-and-its-schema--operation-und-schema-finden)
- [Terminal and desktop UI](docs/UI-SCHEMA.md) · [CLI version inventory](docs/CLI-VERSION-INVENTORY.md)
- [Native Codex root binding](docs/NATIVE-CODEX-BINDING.md). The development source
  supports an explicit pin for the managed Codex 0.173.0 host.
- [Technical reference, release history and platform evidence](docs/README-REFERENCE.md)

## License

[Netzwerkpunkt Personal Use License 1.0](LICENSE)
