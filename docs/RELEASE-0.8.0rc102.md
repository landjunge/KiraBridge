# KiraBridge 0.8.0 RC102

Private Intel macOS source candidate for the existing KiraBridge installation. This note does not claim that a package has been built or installed.

- Preserves RC101 and its follow-up terminal, agent discovery, Finder, ChatGPT return-channel and website-card fixes.
- Integrates the Family Showbox program, story, films, help, news and extras; choosing an agent reveals its regular details.
- Includes the authorized private MarketRadar source channel for already-read public LapStore offers. It is off by default; the separate Atlas service, private principal binding and token must be configured and live-accepted before use. No purchase or private mail transfer is included.

The package is pinned to the reviewed candidate sources (not mutable branches):

| Dependency | Commit |
|---|---|
| ThreadDesk | `cc5d41a73218bb733d0173522e3bc9afc9225fe3` |
| KirOS | `9d5e0aa688bc6a44964fe015025b4cb1fcedfd43` |
| TollGate | `67315dda5134027fb5ce1d2268ddbcbdd996a098` |

These pins define the bundled KiraBridge dependencies. Separate Family desktop products and the private MarketRadar service have their own acceptance boundaries. No new public release is implied. See [installation and rollback](INSTALL-MACOS.md).
