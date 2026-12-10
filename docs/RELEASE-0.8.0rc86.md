# KiraBridge 0.8.0 RC86

This source candidate collects the changes made since RC85.

- The audit hash chain can no longer fork. `Store.audit` reads the chain head and appends in one write transaction, so a concurrent writer cannot commit in between. [PR #494](https://github.com/landjunge/KiraBridge/pull/494), [PR #495](https://github.com/landjunge/KiraBridge/pull/495)
- Unexpected MCP tool failures (`internal_error`) now log the exception type and location, so the cause can be found without reproducing the call. [PR #498](https://github.com/landjunge/KiraBridge/pull/498)
- The macOS Tauri host stack is integrated on current `main`, including the native Showbox from `main`. [PR #503](https://github.com/landjunge/KiraBridge/pull/503)

The installer backs up the database before activation and preserves audit sequences and hashes. The final source commit identifies each platform artifact; GitHub Actions builds and accepts the Intel macOS artifact from `main`.
