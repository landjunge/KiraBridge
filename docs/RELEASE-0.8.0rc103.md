# KiraBridge 0.8.0 RC103

Private Intel macOS source candidate for the existing Family installation. No package or live installation is implied by this note.

- Preserves [RC102](RELEASE-0.8.0rc102.md), including Family Showbox/story, terminal/return-channel fixes and the private MarketRadar channel.
- Incorporates the reviewed canonical Family application installation and KirOS launcher ownership lifecycle from `4b2ed4e32832ecaabdd2172c22229c97eb536ae4`.
- Updates the exact ThreadDesk dependency to the reviewed current Family header source, including six decoded original icons and removal of confusing collection controls from the visible UI. Existing collection data and APIs remain intact.

The package is pinned to exact source commits (not mutable branches):

| Dependency | Commit |
|---|---|
| ThreadDesk | `3473639e38f52021b3e294c7af42673e43f8eda5` |
| KirOS | `af5890075525392df757e5d4067cac62fd965278` |
| TollGate | `67315dda5134027fb5ce1d2268ddbcbdd996a098` |

Separate Family desktop artifacts and the private Atlas/MarketRadar service require their own acceptance. Existing user data and rights must remain intact; no public release is implied. See [installation and rollback](INSTALL-MACOS.md).
