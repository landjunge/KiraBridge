# E2E acceptance evidence

KiraBridge tracks two independently versioned perspectives. The user perspective needs an observed terminal or desktop workflow. The ChatGPT perspective needs evidence from the real ChatGPT host, including tool discovery, addressed delivery, acknowledgement, delegation and completion. The current probe scripts contribute narrower evidence to those perspectives.

| Existing script | What its summary can establish |
| --- | --- |
| `scripts/accept_e2e_user_perspective.py` | Local operator MCP probes and sample catalog resolution. By default the desktop stays untouched. Explicit `--interactive` adds a visible terminal tool invocation and a clipboard round trip. A terminal tool receipt provides its own evidence tier. An independently observed user workflow needs separate evidence. |
| `scripts/accept_e2e_chatgpt_perspective.py` | Direct MCP as the configured `chatgpt` principal. The script checks the mailbox and recipient routing with tagged direct notes and attempts acknowledgement. It uses the local daemon rather than the ChatGPT host. Acknowledged notes remain in the journal. If the third principal cannot connect, isolation remains unknown and the suite exits with status 1. Delivery and acknowledgement are still reported separately. |

Both original scripts keep their `--output` entry point. They target the running daemon using the selected local configuration and may create audit records. The ChatGPT-principal script writes test notes. Use the original probes only within the test environment and scope authorized for that run. `--interactive` additionally acts on the terminal and clipboard. The operator needs to confirm the owned visible test context before running it. Use an isolated daemon, test principals and private raw output when collecting evidence for a release candidate.

## Collect and compare reports

`scripts/run_e2e_perspectives.py` reads existing `summary.json` files locally. It invokes no tools, network services or acceptance scripts. Keep each suite's raw files in its private evidence directory. The normalized report contains stable check IDs, statuses and the source summary digests. It omits raw requests, message bodies, credentials and source paths.

Supply a context file describing the environment that produced the evidence. Use `fixture`, `isolated` or `installed` for `scope`. Keep a stable target label within one comparison history. Unknown release fields can be omitted. Release metadata is provided by the caller, typically from the verified release manifest and artifact digest. Here is an isolated context without a release artifact:

```json
{
  "environment": {"target": "mac-intel", "os": "darwin", "architecture": "x86_64", "scope": "isolated"},
  "versions": {"python": "3.11.14"}
}
```

```sh
python3 scripts/run_e2e_perspectives.py \
  --context /path/to/context.json \
  --user-summary /path/to/user/summary.json \
  --chatgpt-summary /path/to/chatgpt/summary.json \
  --output /path/to/private-history/run-001
```

Either summary can be omitted. Its perspective remains in `report.json` with checks recorded as `not_run`. The report includes optional `release.version`, `release.source_commit`, `release.artifact_sha256`, and versions of the components measured. `recorded_at` is the report import time. The runner converts measured duration to milliseconds and counts checks by status. Tool calls, logical steps and performance limits stay `null` when the summaries provide no measurement.

The runner compares with the latest compatible sibling report by default. A repeated artifact, or the same source commit when an artifact comparison is unavailable, is labeled `within_release`. Use `--previous` with a specific earlier release's `report.json` to compare across repeated runs of a release. Schema, product and environment must match. Each perspective also needs the same version. Regressions and recoveries require two observations of the same check through the same evidence tier. A missing, skipped or unknown observation is a coverage change. Numeric deltas require matching coverage and two measurements. Changes in check outcome are recorded in the report. The command's exit status concerns successful report creation.

## Visible macOS Terminal pilot

Use an authorized, observable macOS desktop and the interpreter from the verified release. Set `$release` to the release directory, `$source_commit` to its full installed source SHA, and `$pilot_output` to a fresh private path. Run from the source checkout containing this script:

```sh
"$release/source/.venv/bin/python" -I scripts/accept_visible_terminal.py \
  --pilot --root "$pilot_output" --expected-package-root "$release" \
  --expected-source-commit "$source_commit"
```

The in-process Bridge uses private state. It sends one harmless command through `terminal.visible` in one newly owned Terminal window. The command writes its TTY to a private file and prints a unique marker. Terminal metadata, a fresh on-screen Core Graphics observation, the independent display readback and command TTY are checked against the same window. The marker stays visible briefly for an on-site observer. Cleanup closes only the exact idle test window and independently verifies absence of its logical window, TTY, on-screen surface and shell process. If ownership or completion is uncertain, use the checkpoint evidence before any further action. The pilot sends no test messages and makes no clipboard change. The original multi-window harness remains a separate mode.

Use a collector context with `environment.scope` set to `isolated`, the observed macOS architecture, and `release.source_commit` pinned to the same full installed SHA. Import the resulting `evidence.json` independently or with either legacy summary:

```sh
python3 scripts/run_e2e_perspectives.py --context "$context_file" \
  --visible-terminal-evidence "$pilot_output/evidence.json" --output "$report_output"
```

The importer checks the raw proof against the declared source and environment. Only a complete window, exit, readback and cleanup chain passes `visible_terminal_workflow`. Partial or inconsistent proof stays `unknown`. Keep the raw evidence private. The collector records its digest and check status. User perspective version 2 recognizes this proof. The visible desktop and real ChatGPT-host checks still need their own evidence.

## Release runner integration

After an explicitly authorized acceptance run, collect its original package archive
and JSON evidence. Use the full source commit and the archive SHA-256 from the
verified release download in the context. For an Intel package from main, the
existing [fetch script](../scripts/fetch_release.py) downloads the exact GitHub-built
archive and verifies `SHA256SUMS`. Set `environment.scope` to `isolated` for the
isolated acceptance harnesses, and use a stable target per runner and platform.

```sh
python3 scripts/run_e2e_perspectives.py \
  --context "$context_file" --release-artifact "$package_archive" \
  --release-evidence "$original_evidence_json" --output "$report_output"
```

The collector hashes the archive and reads its bundled release manifest in place.
It checks the source commit, version and platform against the context. The
archive is never extracted or executed. Omit `--release-evidence` when only a
verified package exists, as with the automatic main build. The result is
`missing`. An explicit failed run with matching identity is `fail`. Incomplete
or unbound evidence is `unknown`.

| Existing input | Package acceptance |
| --- | --- |
| Native Linux `accept_linux_server.py` JSON | Matches the tested archive and source through the recorded candidate runtime. A pass requires the apply, rollback, reapply and cleanup evidence. An early abort with no matching candidate readback stays `unknown` because the same JSON also lists the predecessor archive. |
| Native macOS `macos-package.yml` evidence | The local archive harness records the tested candidate's full `source_commit` and `archive_sha256` after package preflight. Older evidence missing this binding stays `unknown`. The separate `--release-download` mode also stays `unknown` when its bootstrap provides no receipt for the downloaded archive. When present in an original historical record, the per-archive `artifact_sha256` map can supply the hash. |
| `release_smoke.py` JSON | Records isolated package smoke for the matched archive. Ubuntu container userspace and host-level smoke have separate comparison scopes. Native service-manager acceptance comes from the native harness. |

The manual [macOS package acceptance workflow](../.github/workflows/macos-package.yml)
collects the report after isolated launchd acceptance produces its evidence.
Each runner's existing artifact carries the archive, raw evidence and
`accept-ci-rc15/normalized/report.json`. The report step also collects evidence
left by a failed acceptance and preserves that job's original result.

The [release candidate workflow](../.github/workflows/release-candidate.yml)
with `target=linux-x64` attempts to include `normalized/report.json` in the Linux candidate artifact after its
successful Ubuntu container smoke on the Debian runner. The format is
`kirabridge.package-smoke.container`. Native Linux acceptance uses the existing
authorized [`accept_linux_server.py`](../scripts/accept_linux_server.py) run on a systemd
host. Pass the exact `--candidate` archive and its `--root/evidence.json` to the
collector above. For `--resume-update`, import the corresponding
`evidence-resume.json`.

The report records the package digest and original acceptance JSON digest
separately. Raw files stay private. Package acceptance comparisons use matching
evidence formats. A missing run, incomplete result or change of scope is a
coverage change. Add original `--user-summary`, `--chatgpt-summary` and
`--visible-terminal-evidence` when available. Their digests remain tied to their
individual checks. The visible Terminal pilot binds to its observed installed
source commit. Unbound legacy summaries remain in their existing tiers. Package
acceptance alone leaves both perspectives unobserved. Real ChatGPT-host evidence
still needs its own proof contract. This entry point reads files after a run and
adds no workflow trigger or release gate.

To extend the collector, register a product adapter in `ADAPTERS`. It takes a perspective and optional evidence path and returns the version, explicit evidence scope for every check, provenance and normalized metrics. New evidence tiers need a product-specific parser and proof. Legacy summaries leave real ChatGPT-host and visible-user workflow checks as `not_run`. See [the current adapter and comparison rules](../scripts/run_e2e_perspectives.py).

## Storage/data-growth audit

`scripts/accept_storage_growth_audit.py` is a separate read-only report. It records sizes of KiraBridge data, config, logs, releases and backups, notable database row counts and a snapshot of the shared family directory layout. Cleanup is a separate operator decision.

```sh
python3 scripts/accept_storage_growth_audit.py --output docs/evidence/storage-audit-$(date +%Y%m%d%H%M%S)
```
