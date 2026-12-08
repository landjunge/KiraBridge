# KiraBridge 0.8.0 RC85

This source candidate collects the changes made since RC84.

- The audit hash chain can no longer fork. `Store.audit` reads the chain head and appends in one write transaction, so a concurrent writer cannot commit in between. [PR #494](https://github.com/landjunge/KiraBridge/pull/494), [PR #495](https://github.com/landjunge/KiraBridge/pull/495)
- The console restart task keeps a strong reference until it has run.
- The live project overview, the ThreadDesk peer authentication and the KirOS window in the Family magnet are included.

The installer backs up the database before activation and preserves audit sequences and hashes. The final source commit identifies each platform artifact; GitHub Actions builds and accepts the Intel macOS artifact from `main`.
