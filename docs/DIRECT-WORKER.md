# KirOS and ThreadDesk direct worker

Use the release metadata in `src/kirabridge/release-versions.json` for both
systems. The macOS release includes the pinned desktop components. The
Linux server bundle includes the KirOS wheel. For a separate direct CLI
environment, build the shared supplement from the same commit.

```sh
python3 -I scripts/build_direct_addon.py --out "$OUT" --kiros-repo "$KIROS" --threaddesk-repo "$THREADDESK"
python3 -I scripts/build_direct_addon.py --verify "$ARCHIVE"
```

Check the published archive digest before extracting. Follow the enclosed
staging instructions in an empty private directory. Staging leaves services,
active sessions, credentials and principal configuration alone. Keep the
previous directory for rollback. The server requires its own authorized
KirOS principal. A package does not confer access.

The ThreadDesk peer validates worker context, status and event receipts.
Reconcile an ambiguous write by its operation ID. Never resubmit it blindly.
The KirOS controller checks the saved member and the current model quote.
A running worker must independently prove its session and process generation.

## Protected executor contract

Only a trusted host can supply `Bridge(..., vault_executor=...)`. The shipped
default has no executor. Existing macOS owner and housekeeper operations
are out of scope. An account reference alone cannot enable execution.

* Synchronous `available(grant=..., model=...)` must attest the exact account,
  workflow, actor and model without a provider request or credential export.
* Asynchronous `send` receives the same grant, principal, task_id, session_id,
  model, body, request_hash, turn and attempt_id. Verify all bindings, enforce
  stop and limits, reject duplicate attempts and send only to the fixed
  OpenRouter chat endpoint. Reject fallback and secret echoes. Return only
  bounded authenticated response bytes including exact model and cost.
* For paid calls the existing macOS TollGate ledger reserves the ceiling
  before dispatch and settles from provider evidence. Debian retains its
  catalog role. No generic paid picker or alternative key lookup is enabled.
  Unknown outcomes require reconciliation. Never retry a dispatched attempt.
