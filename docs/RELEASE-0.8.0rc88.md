# KiraBridge 0.8.0 RC88

This source candidate collects the changes made since RC87.

- The KirOS entry in the Tauri Dock opens KirOS through the Family broker and shows a "not installed/registered" notice when the broker reports it missing. The macOS companion build number is 6. [PR #507](https://github.com/landjunge/KiraBridge/pull/507)

The installer backs up the database before activation and preserves audit sequences and hashes. The final source commit identifies each platform artifact; GitHub Actions builds and accepts the Intel macOS artifact from `main`.
