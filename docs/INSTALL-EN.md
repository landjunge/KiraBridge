# Install and update KiraBridge

[Deutsch](INSTALL-DE.md) · [README](../README.md)

This guide covers the public macOS Intel release. Choose a published Intel
release with the macOS archive and checksums from [README](../README.md) or
[GitHub Releases](https://github.com/landjunge/KiraBridge/releases). Use the
requirements in the notes for the release you choose.

## Requirements

Regular user without sudo, Python 3.11 and uv 0.11.6 available in Terminal,
and Internet access to GitHub and PyPI. The optional CLI download uses an
authenticated GitHub CLI (`gh`). Historical installation evidence covers
macOS 15.7.4 on Intel. Check the selected release's notes for supported
macOS versions and architecture. An iMac model year alone does not establish
OS support.
The app is ad-hoc signed, without Apple notarization. No global Gatekeeper or
TCC changes or forced package-manager, compiler or Python installation are
made. Set up agent and provider accounts separately. Keep credentials out
of commands, logs and Git.

## Install or update

1. Download **KiraBridge-macos.tar.gz** and its SHA-256 checksum from the
   same published Intel release. Verify the archive before fully extracting
   it. Use the included `SHA256SUMS` entry or the archive's `.sha256` file.
2. Start the installer **once**. Double-click **KiraBridge.command**.
   In Terminal, type **y** (**j** for the German prompt) and press Return.
   Pressing Return alone cancels.
   **Only if the file is missing from the package**, run `install.sh`
   instead as described below in a separate Terminal window. Leave active
   sessions running.
3. The installer updates the service and desktop app together, with a rollback
   backup. After success, open `KiraBridge.app` in `~/Applications`.

This archive includes the app/service payload; Python and uv remain prerequisites.
Provide Python 3.11 and uv 0.11.6 in Terminal first.
The installer does not connect a ChatGPT account automatically. Only if that
connection is missing, run `~/.local/bin/kirabridge chatgpt setup --language en`
in your local Terminal and follow the [connection guide](CHATGPT.md).

After installation or updates, open Overview → ChatGPT → Check return channel. Browser and desktop share one pairing. See [setup and repair](CHATGPT-RETURN.md) (German).

To download and verify the same archive with GitHub CLI, set
`release_tag` to the exact tag of your chosen Intel release. Replace the
placeholder on the first line before running the commands.

```sh
release_tag='REPLACE_WITH_PUBLISHED_RELEASE_TAG'
download_dir=$(mktemp -d) &&
  gh release download "$release_tag" -R landjunge/KiraBridge -D "$download_dir" \
    -p 'KiraBridge-macos.tar.gz' -p 'KiraBridge-macos.tar.gz.sha256' &&
  (cd "$download_dir" &&
    shasum -a 256 -c KiraBridge-macos.tar.gz.sha256 &&
    tar -xzf KiraBridge-macos.tar.gz)
```

Continue only after checksum verification and extraction succeed. In the
directory containing the extracted `KiraBridge` folder (`cd "$download_dir"`
if you used the CLI), run:

```sh
sh KiraBridge/install.sh --desktop --require-visible-terminal --language en --motion full
```

`--motion reduced` disables motion. These presentation switches are not
claimed supported by older archives. The hashed stdlib renderer is optional;
real progress, errors and prompts take priority. Unknown terminal capabilities
fall back to static Unicode/plain text. Human graphics never enter MCP or statusJSON.

`--preserve-aux-services` keeps auxiliary services running, including the
ChatGPT tunnel and its HTTP gateway. Without `--desktop`, the flag requires a
healthy installed Core and an upgrade with identical runtime and dependency
files. Core restarts during the switch. With `--desktop`, the flag updates
only the app and approval console after the exact package release is already
running and healthy. Rollback uses the recorded scope without the flag.

Reuse one confirmed owned visible work/install window. Verify front window,
selected tab, TTY and current process identities before activation. Never type
into a live Codex/Grok session and never substitute a hidden terminal.
Finished Terminal windows ("[Process completed]") are ignored by this check:
their tab keeps an old TTY name that macOS may reuse, so only live tabs can match.

Fresh installation creates user-owned state. The versioned updater preserves
configuration, credentials, rights, Whiteboards, database and user files, checks
idle/ownership/integrity, and keeps a recovery record. Busy work, foreign services
and changed definitions stop activation. Unknown work is never blindly replayed.
Exception from RC46: in an existing `[threaddesk]` section (started with
`-m threaddesk.ui.mcp_stdio`), `source_root` and `command` then point at the bundled
library `install/shared/threaddesk-<pin>/src` and the release's Python. `rollback`
restores exactly these two values unless someone changed them since.

TollGate ships with the desktop package too. The installer puts the pinned TollGate
wheel (`TOLLGATE` in `scripts/build_release.py`) into the release venv with
`--no-deps`, imports `tollgate.agent_gate` and `tollgate.usage_ledger` offline and
records the package fingerprint in `release.json`. Before each agent run KiraBridge
asks TollGate's budget gate; afterwards it books the run's reported cost in TollGate's
ledger (consumer = agent name). Only a daily budget you set
(`consumer_envelopes.<agent>.max_usd_day` in TollGate) can refuse a run. A package pin
in `[workflow_control]` takes precedence over the release fingerprint.
The Windows offline package (`scripts/build_windows_standalone.py --tollgate-repo`)
ships TollGate as source and records its fingerprint in `provenance.json`;
`Install.cmd`/`Update.cmd` check it and the import before switching.

KirOS is part of the desktop package. The installer puts the pinned KirOS wheel
(`KIROS` in `scripts/build_release.py`) into the release venv with `--no-deps`
and checks it offline with `import kirabridge.kiros_api` and `kiros --version`.
A failed check stops preparation before activation. The workflow
`.github/workflows/kiros-pin.yml` keeps the pin current: KirOS CI starts it after each green
KirOS main push (hourly as a fallback), and it takes the newest KirOS main commit with green KirOS CI, builds and checks the wheel like the
installer, runs the KirOS tests against this KiraBridge and then Verify (Linux and Windows, no
hosted macOS), and merges only after that. A machine still gets the new version with its next KiraBridge update. If `~/.local/bin/kiros` is free
or already managed by KiraBridge, the launcher follows the KiraBridge release through
updates and rollback. An independent executable or symlink stays in place. To use the
bundled CLI, run the path shown at the end of installation, under
`~/.local/share/kirabridge/install/releases/<version>-<source-12>/source/.venv/bin/kiros`.
The current main-source candidate also pins a signed standalone `KirOS.app` in
the same versioned release and opens it directly from the KiraBridge Family
header. Published RC84 predates this addition. It does not replace a separately
owned `~/Applications/KirOS.app`; a running older KirOS app and its release
remain intact until that process exits.

The launchd user service continues when Terminal/browser windows close; login,
logout, sleep and shutdown are distinct. Presentation does not own the daemon.

## macOS package for the app and service

Open **Apple menu → About This Mac** to check for an Intel processor or Apple silicon.
Choose the matching PKG in the [download bar](../README.md) and get its
`.sha256` file from the same release. Verify the checksum before opening the package.

### Keep RC113 for recovery

To retain a way back to RC113, save the package for your processor with the
installation receipt and transaction backup before an update. Use just the
matching command block in a fresh directory. These commands download and verify
files without changing the installed version. For recovery, see
[Status, errors and rollback](#status-errors-and-rollback).

**[RC113 · Intel](https://github.com/landjunge/KiraBridge/releases/tag/macos-0.8.0rc113-intel)**

```sh
gh release download macos-0.8.0rc113-intel -R landjunge/KiraBridge -D intel-rc113 \
  -p 'KiraBridge-macOS-Intel.pkg' -p 'KiraBridge-macOS-Intel.pkg.sha256'
(cd intel-rc113 && shasum -a 256 -c KiraBridge-macOS-Intel.pkg.sha256)
```

**[RC113 · Apple Silicon](https://github.com/landjunge/KiraBridge/releases/tag/macos-0.8.0rc113-arm64)**

```sh
gh release download macos-0.8.0rc113-arm64 -R landjunge/KiraBridge -D arm64-rc113 \
  -p 'KiraBridge-macOS-AppleSilicon.pkg' -p 'KiraBridge-macOS-AppleSilicon.pkg.sha256'
(cd arm64-rc113 && shasum -a 256 -c KiraBridge-macOS-AppleSilicon.pkg.sha256)
```

### Installation

To install the version you chose, double-click its verified PKG.
The unsigned package needs administrator authorization to stage its files in
`/Library/Application Support/KiraBridge Installer/<commit>`.
The installer verifies its embedded release again. A visible Terminal installs
the app in `/Applications` and the local service, preserving the separate KirOS app.
Requires macOS 15 or 26, Python 3.11 and uv 0.11.6. Locked Python
dependencies may require internet access. Both apps use ad hoc signatures.
There is no Apple notarization.

### Earlier Intel versions

For comparison with the previous Intel release, you can keep a separate copy of RC111.

```sh
gh release download macos-0.8.0rc111-intel -R landjunge/KiraBridge -D intel-rc111 \
  -p 'KiraBridge-macOS-Intel.pkg' -p 'KiraBridge-macOS-Intel.pkg.sha256'
(cd intel-rc111 && shasum -a 256 -c KiraBridge-macOS-Intel.pkg.sha256)
```

The older RC84 DMG provides the desktop-only variant. The previous Intel archive
remains available separately for reproducibility. These commands only download
the listed files. Use the rollback procedure below to recover a prior installation.

```sh
gh release download macos-0.8.0rc110-intel -R landjunge/KiraBridge -D intel-rc110 \
  -p 'KiraBridge-macos.tar.gz' -p 'KiraBridge-macos.tar.gz.sha256'
gh release download v0.8.0rc84 -R landjunge/KiraBridge -D intel-rc84 \
  -p 'KiraBridge-macOS-Intel.dmg' -p 'KiraBridge-macOS-Intel.dmg.sha256'
```

To build the [RC111 package](RELEASE-0.8.0rc111.md) with pinned Git sources on an Intel Mac, use these commands.

```sh
python3.11 scripts/build_release.py --out dist/intel --atlas-repo "$ATLAS_REPO" --adapters-repo "$ADAPTERS_REPO"
python3.11 scripts/build_installer_pkg.py --archive dist/intel/KiraBridge-macos.tar.gz --out dist/KiraBridge-macOS-Intel.pkg
```

## Status, errors and rollback

On macOS 13 or later, run `~/.local/bin/kirabridge doctor --live` after a login failure to identify services that require approval. A running process or an enabled launchctl job does not establish permission to start at login. Review background activity in **System Settings → General → Login Items & Extensions** for the services you use. The bridge, approval service and ChatGPT tunnel have separate service definitions. After login the ChatGPT tunnel waits up to 24 hours for its local MCP service. “Running, but not connected” means the process is active but the connection is not ready. Check diagnostics again after approval. At the next regular login verify the dispatcher and the connection from ChatGPT.

`~/.local/bin/kirabridge status` reads the responding version and service state.
`python3.11 KiraBridge/installer/install.py status` also reports the installed commit.
Only after active work is resolved, the operator can restart using
`launchctl kickstart -k gui/$(id -u)/com.kirabridge.bridge`, then read status again.

Logs: `~/.local/share/kirabridge/install/logs/`. Versioned runtimes/backups:
`~/.local/share/kirabridge/install/`. Configuration/credentials:
`~/.config/kirabridge/`. The updater does not rewrite shell profiles or PATH.

Use the retained package and transaction backup for
`python3.11 KiraBridge/installer/install.py rollback --bundle KiraBridge --require-visible-terminal`
(the same package that was installed; without `--bundle` the desktop step aborts).
Do not replace new results
with an old database backup. A responding previous daemon proves recovery; a
restored pointer or timeout does not. [Actual focused rollback evidence and
original failure](https://github.com/landjunge/KiraBridge/blob/307004e5b2e4285c19e8d7544bedf45b28297a0b/docs/RC14-ROLLBACK-20261026.md).

For BUSY, inspect the stated jobs; do not kill sessions or empty queues blindly. Queued receiver jobs whose handoff is `unknown` (or that were withdrawn) are reported as skipped unknown reservations, do not block, and are never resent.
For visibility changes, check the owned window instead of using another agent.
For checksum failure, stop and reacquire the authorized original. For a GitHub HTTP 403 or 404,
check the tag, asset name and GitHub CLI authentication. Preserve foreign services/ports. A readiness timeout
is a failure requiring logs and transaction review, never a success message.

## Historical Intel evidence

[RC49](https://github.com/landjunge/KiraBridge/releases/tag/v0.8.0rc49) was
published on November 12, 2026, from source commit `edc4429`. The
[November 7 evidence](evidence/readme-current-20261107.json) also records
the separately installed RC40 source build at `d12838a`.

For isolated Intel upgrade and rollback checks, fetch the RC59 baseline
archive and its checksum into an empty directory and verify the archive before use.

```sh
gh release download v0.8.0rc59 -R landjunge/KiraBridge \
  -p 'KiraBridge-macos.tar.gz' -p 'KiraBridge-macos.tar.gz.sha256' &&
  shasum -a 256 -c KiraBridge-macos.tar.gz.sha256
```

## Known limitations in RC36

RC36 fixes window creation with minimized Terminal windows, but its subsequent
native checks reproduced a tab-switch failure. Later local RC37–RC40 repairs are
not included in RC36. See the [RC36 report](TERMINAL-MINIMIZED-RC36-20261104.md)
and [subsequent recovery](TERMINAL-RECOVERY-20261104.md).
Interactive agent menus such as `/resume` are not equivalent to ordinary work
prompts; use the agent's own Terminal when its menu is needed.

Apple Silicon, other macOS versions and other platforms have not been validated
by the Intel release tests. A received or approved request is not yet a finished
task; inspect an uncertain result before resubmitting it. Saved results do not
automatically wake an inactive chat. Availability in every chat or voice mode is
not guaranteed. [Release details and evidence](evidence/readme-current-20261107.json).

## If macOS blocks the app

The app has no Apple notarization. Check that the download is from the linked
release and matches `SHA256SUMS`; if it does not match, stop. If macOS blocks
an app you have verified and trust, use its per-app approval in System Settings →
Privacy & Security, if offered. Do not disable Gatekeeper globally. [Apple’s instructions](https://support.apple.com/en-us/102445).

## Other platforms and optional integrations

The separate [Windows setup development preview](WINDOWS-SETUP-20261104.md)
provides a limited keyboard/window/MCP package, not current macOS feature parity
or a Windows service installer. Windows/installer and Linux/Debian server work is
in progress. Older published Linux artifacts do not establish acceptance of that
current server work. The source contains a separate Linux installer; its packaging
and native acceptance are independent of this Intel macOS guide.
ThreadDesk and vendor integrations are optional, not core installation requirements.

[macOS contract](https://github.com/landjunge/KiraBridge/blob/307004e5b2e4285c19e8d7544bedf45b28297a0b/docs/INSTALL-MACOS.md) · [Team operation](TEAM-ORCHESTRATION.md) ·
[ChatGPT setup](CHATGPT.md) · [RC36 release notes](https://github.com/landjunge/KiraBridge/blob/v0.8.0rc36/docs/RELEASE-0.8.0rc36.md).
