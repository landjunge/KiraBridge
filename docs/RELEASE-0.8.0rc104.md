# KiraBridge 0.8.0rc104

Private macOS release candidate for the KiraBridge and KirOS desktop update.

- The desktop apps share the updated Family header, app status icons and sidebar controls.
- German desktop search distinguishes opening and quitting an app, closing a terminal and taking a screenshot. Direct tool names respect the current principal's permissions.
- Native read templates include the arguments object. Cached templates may omit it when the operation accepts empty arguments. Read batches support bridge_epoch and queue_catalog. Catalog entries describe direct read limits and selected phase deadlines.
- File writes validate the 1 MiB UTF-8 limit before dispatch. Short contention can clear before a terminal read fails. Desktop input has separate lock and effect deadlines.
- Terminal.app allows closing its only verified idle shell with confirm_last_window. Use confirm_tab_close separately for a shared window. A bound idle agent draft accepts left, backspace or delete with submit=false. A key receipt confirms dispatch only. No uncertain input is replayed.
- The installer recognizes the existing directory link to the same private configuration directory when updating the two ThreadDesk paths. It preserves app targets and permissions. An already stale registration still needs owner review.

The dependency commits remain those of RC103.

| Dependency | Commit |
|---|---|
| ThreadDesk | `3473639e38f52021b3e294c7af42673e43f8eda5` |
| KirOS | `af5890075525392df757e5d4067cac62fd965278` |
| TollGate | `67315dda5134027fb5ce1d2268ddbcbdd996a098` |

[macOS installation](INSTALL-MACOS.md)
