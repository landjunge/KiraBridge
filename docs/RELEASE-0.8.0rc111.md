# KiraBridge 0.8.0rc111 · Intel macOS

The Intel disk image contains **KiraBridge installieren.app**. A double-click
checks the embedded archive contents and starts the visible local installer
for KiraBridge.app in `/Applications` and the user service. It leaves the
standalone KirOS app in place. Requires Intel macOS 15 or 26, Python 3.11
and uv 0.11.6. Locked Python dependencies may be downloaded. Ad hoc signatures,
no Apple notarization. Verify the SHA-256 before opening the image.

The [build inputs](../src/kirabridge/appcards/bundle.json) identify the exact
[Atlas](https://github.com/landjunge/KiraBridge-App-Atlas/commit/d2cccd2d570d5ea293af8b34f1b7c4b0a5e31768)
and [public adapters](https://github.com/landjunge/KiraBridge-App-Adapters-Public/commit/80c5baa0615ee89783fd4a526f8c29a761e29f73).
Set `ATLAS_REPO` and `ADAPTERS_REPO` to local Git checkouts containing these
objects and use the [Intel build commands](INSTALL-EN.md). Both inputs are
required for the bundled build. Standard source wheels can still use their
own separately managed card sources.

The service wheel includes 163 public Mac packages, their hash-bound search
descriptions, execution adapters and the card navigation engine. Local cards
retain their receipts and take precedence on version ties. Exact website steps,
mask reachability checks and per-user technical feedback are described in the
[card selection guide](ATLAS-CARD-SELECTION.md). No permissions are added.
A packaged card does not certify execution on a particular device.
No production installation, new benchmarks or independent native Windows or
Linux desktop acceptance is claimed here.
