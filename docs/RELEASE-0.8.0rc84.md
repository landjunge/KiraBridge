# KiraBridge 0.8.0 RC84

This source candidate brings the three retention changes into one versioned build.

- Operators can archive acknowledged messages with confirmed delivery. Pending Team delivery stays in the queue. [PR #448](https://github.com/landjunge/KiraBridge/pull/448)
- The active diagnostic store keeps up to 5,000 entries. The dispatcher archives the oldest first and expires archived payloads after seven days. The audit verifier checks the original records and the receipts for expired ranges. [PR #449](https://github.com/landjunge/KiraBridge/pull/449)
- The dispatcher archives an agent session once it has verified that the process ended. The archive retains the session identity and its routing history. [PR #450](https://github.com/landjunge/KiraBridge/pull/450)

The installer backs up the schema-2 database before activation. The migration to schema 3 preserves audit sequences and hashes. After migration, a rollback requires a runtime that can open schema 3 and keeps the live database. [Diagnostic retention and upgrade](DIAGNOSTICS-20261018.md#begrenzung-rotation-und-aufbewahrung)

The final source commit identifies each platform artifact. GitHub Actions builds the Intel macOS artifact from `main`. Public download buttons track published release assets, including the separately built Debian and Windows packages.
