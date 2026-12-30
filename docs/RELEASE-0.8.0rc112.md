# KiraBridge 0.8.0rc112

## Finder on macOS

KiraBridge now prepares the selected action without ranking unrelated actions or
loading browser cards on the desktop path. It checks the current package bytes
before reusing validation and refreshes the selected feedback document. The
worker signals completion so observers can check the durable result sooner.

When the advertised schema supports `finder_reads`, use `action_request` with
one Finder getter in `request` and up to 19 independent additional requests in
`finder_reads`. Each uses `appcard.run`, card `macos.com.apple.finder`,
a `get.file.*` or `get.folder.*` property, an absolute `params.object` path,
a separate task ID and a separate idempotency key. Keep writes and dependent
steps separate. The combined requests must fit in 64 KiB.

Each task still has its own authorization, approval and execution record.
Read `results` in order and check `unsubmitted`. A pending approval, failure,
observation deadline or response budget can stop the group. Inspect existing
task IDs before continuing. Never replay a group after an uncertain response.

## Intel package

Verify the distributed PKG checksum before installation. The existing installer
targets /Applications and the user service, retaining user profiles and local
cards. This version keeps the existing Family, Atlas and adapter pins.
Loopback measurements use a synthetic adapter. Actual ChatGPT and Finder
latency requires separate measurement on the installed system.
