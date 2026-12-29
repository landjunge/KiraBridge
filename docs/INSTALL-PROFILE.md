# KiraBridge installation profile on macOS and Debian

Run the installer as the account that owns the service. Use Python 3.11 or later.
From a verified package containing this change, inspect the profile without starting
a service or creating a lock.

```sh
python3 -IB installer/install.py profile
```

Supply the same service type and explicit paths as the original installation for a
custom profile. On Linux, add `--ref` with the full package commit to check the
runtime destination. A successful profile lookup alone does not verify a running
service.

## Directory rules

- The macOS desktop belongs in `/Applications/KiraBridge.app`. A matching binary
  in a versioned runtime can serve background operations. Check the parent PID,
  arguments and binary digest before treating it as another UI.
- New default profiles use `KiraBridge Family/KiraBridge` under the user's
  Application Support directory on macOS or XDG data home on Linux. Use
  `program` for installation records, `config` for settings and credentials,
  `data` for SQLite and `state` for local state. Documents are for user work.
- Preserve existing paths until an explicit migration. On macOS the historical
  config and data aliases can resolve to the owner's private
  `~/KiraBridge/LocalData/config` and `~/KiraBridge/LocalData/runtime`.
  On Debian check both the historical share prefix and the install directory
  next to the configuration. The recorded launcher can be in the profile's bin
  directory. A release under a staging directory may be live.
- Check the unique installation record, user, modes, service, launcher, configuration
  and data references before preparation and again under the installation lock.
  Normalize the approved macOS runtime alias in historical backup records before
  checking containment. A changed launcher digest alone still permits status and
  standalone preparation. Installation, rollback and the Linux bootstrap profile
  check enforce the recorded digest. Service and path checks always apply.
  A conflict requires review. Never guess a replacement account, create a second
  database to repair a missing profile or change shared parent permissions.
- Linux bootstrap checks the profile before setup. A new default runtime goes in
  `packages/<commit>` below its installation prefix. Repeating the current commit
  reuses its recorded release only if the destination passes validation. A writable
  ancestor can prevent reuse even when the profile itself is private.
  Standalone preparation uses an explicit staging directory or a separate cache
  and does not activate a profile.

## Verification and recovery

Before an approved switch, verify the live service PID, source digest, open SQLite
file and all consumers including tunnels and terminal sessions. Retain the old
release, receipt, launcher and service definition. Take a private SQLite online
backup and verify integrity on the copy. Save configuration and credentials
privately and check that they remained unchanged during the snapshot. Never
publish these files. If writes or sessions would be interrupted, defer switching.

For a scheduled installation use the verified package's regular entry point.
Preserve the visible Terminal requirement for macOS. Compare the authenticated
service status with the expected release, configuration and source digest after
each change. A normal rollback uses the installer rollback action with the same
profile arguments and restores the previous program while keeping current data.
Check schema and queue compatibility first. Never overwrite an active database
with the snapshot. Verify the restored service and terminals before proceeding.

Run `python3 -m unittest discover -s tests -p test_profile_binding.py` for the
offline fixture cycle. It exercises fresh setup, repeat, update, rollback and
update again with a retained SQLite row and synthetic credentials. Services and
package dependencies are simulated. The Linux shell test uses a stub runtime.
These tests do not authorize a live switch.
