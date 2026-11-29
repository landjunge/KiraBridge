# E2E acceptance evidence

KiraBridge tracks two independently versioned perspectives. The user perspective needs an observed terminal or desktop workflow. The ChatGPT perspective needs evidence from the real ChatGPT host, including tool discovery, addressed delivery, acknowledgement, delegation and completion. The current probe scripts contribute narrower evidence to those perspectives.

| Existing script | What its summary can establish |
| --- | --- |
| `scripts/accept_e2e_user_perspective.py` | Local operator MCP probes and sample catalog resolution. By default the desktop stays untouched. Explicit `--interactive` adds a visible terminal tool invocation and a clipboard round trip. A terminal tool receipt provides its own evidence tier. An independently observed user workflow needs separate evidence. |
| `scripts/accept_e2e_chatgpt_perspective.py` | Direct MCP as the configured `chatgpt` principal. The script checks the mailbox and recipient routing with tagged direct notes and attempts acknowledgement. It uses the local daemon rather than the ChatGPT host. Acknowledged notes remain in the journal. The separately recorded third-principal isolation probe may be skipped. |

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

## Release runner integration

An authorized release runner can create an isolated candidate environment after package verification, record the verified release identity and target in `context.json`, and invoke the authorized product probes. Pass the resulting private summaries to the collector and store the normalized report with the acceptance artifact. Keep histories per target and isolation scope. The existing package workflows stay independent of this collector. This change adds no trigger, product intake, or release gate.

To extend the collector, register a product adapter in `ADAPTERS`. It takes a perspective and optional evidence path and returns the version, explicit evidence scope for every check, provenance and normalized metrics. New evidence tiers need their own product-specific parser and proof. The KiraBridge legacy adapter deliberately leaves real ChatGPT-host and visible-user workflow checks as `not_run`. See [the current adapter and comparison rules](../scripts/run_e2e_perspectives.py).

## Storage/data-growth audit

`scripts/accept_storage_growth_audit.py` is a separate read-only report. It records sizes of KiraBridge data, config, logs, releases and backups, notable database row counts and a snapshot of the shared family directory layout. Cleanup is a separate operator decision.

```sh
python3 scripts/accept_storage_growth_audit.py --output docs/evidence/storage-audit-$(date +%Y%m%d%H%M%S)
```
