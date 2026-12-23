# KiraBridge 0.8.0 RC91

This private candidate has separate Intel Mac and Linux server packages.

- The Intel Mac builder reads the ThreadDesk, KirOS and TollGate revisions from
  `src/kirabridge/release-versions.json`. It includes ThreadDesk source and
  builds the KirOS and TollGate wheels from those revisions.
- The Linux server target uses the KirOS revision from the same manifest.
  Its archive includes the KirOS wheel and the Chat Events setup script,
  server, project metadata, lockfile and README.
- The bridge declares `pypdf` as a runtime dependency for the ThreadDesk PDF
  worker. The Linux package check verifies the dependency in the project
  metadata and lockfile.

The Mac package records the source commit and file hashes in `release.json`.
For installation requirements, see [the Mac guide](INSTALL-MACOS.md).
