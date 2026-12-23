# KiraBridge 0.8.0 RC89

This source candidate centralizes the package version and pinned ThreadDesk, KirOS and TollGate commits in `src/kirabridge/release-versions.json`. macOS, Linux and Windows packaging, package-contract checks and the KirOS pin workflow consume the validated source. The KirOS update workflow changes only its repository entry and preserves the other pins.

The `pyproject.toml` project version and `uv.lock` package version are synchronized with the source file. Previous-release rollback coverage for RC88 remains in the installer tests.
