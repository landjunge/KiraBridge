# KiraBridge 0.8.0 RC87

This source candidate collects the changes made since RC86.

- The macOS Family window matches the approved Build 4 layout again. KiraBridge opens at its startup size with both side panels, centered in the usable area, and leads the Family Magnet group instead of adopting a smaller stored frame. The header icons open ThreadDesk in the native work area below the Family header again, like the name buttons. The Magnet button stays centered in the toolbar, next to the window title with release version and source commit. The macOS companion build number is 5. [PR #505](https://github.com/landjunge/KiraBridge/pull/505)

The installer backs up the database before activation and preserves audit sequences and hashes. The final source commit identifies each platform artifact; GitHub Actions builds and accepts the Intel macOS artifact from `main`.
