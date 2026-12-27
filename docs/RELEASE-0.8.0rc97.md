# KiraBridge 0.8.0 RC97

Private installation candidate for macOS Intel. Not a public release. The previous installed RC96 remains the baseline until the candidate is verified and installed.

## Changes since RC96

- App cards display application icons; both READMEs describe the presentation.
- Tool discovery prefers exact matches, returns early progress and distinguishes acceptance, progress, failure and results.
- Terminal handoffs bind the exact current agent and tab, handle wrapped input and changing CLI renderings, and reconcile submission receipts with fresh prompt history.
- New native tabs support a single-line startup command bound to the newly created child. Existing sessions remain untouched.

## Verification

The source changes include targeted regression tests for terminal identity, tab startup, input rendering and prompt receipts. The private package must pass checksum and installation checks before the installed ChatGPT/MCP workflow is accepted. A successful code test does not establish a successful installed handoff, automatic startup after login, or full Family server acceptance.

See [installation and rollback](INSTALL-MACOS.md). The bundled Family repository pins are unchanged from RC96.
