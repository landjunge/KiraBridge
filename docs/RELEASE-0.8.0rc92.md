# KiraBridge 0.8.0 RC92

This private candidate has separate Intel Mac and Linux server packages.

## Changes since RC91

- **App cards** can be opened in the Mac app under **Tools → App cards**. The fields say
  whether an object is a file path (Finder) or an object id (other apps). Running a card
  needs KiraBridge App Adapters, which is not part of the package. See
  [App cards](APP-CARDS.md).
- **Input into Claude Code:** the background agent list and its counters below the
  input field no longer count as a changed input. A predicted next prompt, which reads
  exactly like a draft, is recognised when the inserted text replaces it; Return is then
  sent once. A typed draft survives the insertion and gets no Return.
- **Release checks:** the builds no longer compare against a fixed RC91 source tree and
  manifest hash. They require the approved commit, a clean checkout and one version in
  `release-versions.json`, `pyproject.toml` and `uv.lock`. Every deliverable state gets
  the next candidate number: `python3 scripts/release_version.py bump`.

The Mac package records the source commit and file hashes in `release.json`.
For installation requirements, see [the Mac guide](INSTALL-MACOS.md).

On a Mac whose configuration lives under `~/KiraBridge/LocalData`, pass `--config`,
`--prefix`, and for apps in `/Applications` `--system-applications --bridge-only`.
Extract the archive with `tar -xpzf` so that the signed app keeps its file modes.
