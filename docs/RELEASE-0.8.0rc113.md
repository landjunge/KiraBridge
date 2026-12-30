# KiraBridge 0.8.0rc113

## App cards in ChatGPT

Use `appcard_select` to find the relevant card, see its functions and obtain
the package SHA-256. Resolve ambiguous matches before acting. Supply an exact
card ID and action ID to check a function's parameters. The package digest
identifies the selected version. Permissions are checked separately.

Submit one `appcard_batch` order for all steps on that card, without a step count limit.
Use a new task ID and idempotency key per step. Actions can repeat. Set `after` to earlier task
IDs when sequence matters. Use `bind` to take parameters from a successful
earlier result. Only explicitly independent Apple event reads with concrete
targets can overlap, up to three at a time and subject to available workers.
Writes run sequentially.

Inspect every receipt and `unsubmitted`. A failure, pending approval or
uncertain result stops subsequent groups. Already admitted work may finish.
This is not an atomic transaction. Never replay a group after an uncertain
response. Inspect the original task IDs. Older clients can continue using
`read_query`, `action_request` and the existing Finder getter option.

## Catalog

A process-local index supports compact discovery. On macOS, the HTTP service
starts warming it in the background. `appcard.find` supports compact catalog
results. `appcard.describe` with just a card ID pages through actions using
limit and offset. With an action ID it returns action details.
The optional `expected_package_sha256` on `appcard.run` guards against a
changed package between selection and dispatch.

## Intel installation

Use the verified Intel PKG for this version. Check its checksum before opening
it. The installation target remains /Applications and the user service.
This change introduces no database migration. It does not publish an installer
or establish live ChatGPT-to-app latency.
