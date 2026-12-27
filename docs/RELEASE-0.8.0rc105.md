# KiraBridge 0.8.0rc105

Private macOS release candidate. The native application guard now distinguishes the
TollGate desktop backend from an interactive agent. The existing TollGate installation
and the dependency revisions from RC104 remain unchanged.

This applies only to the installed TollGateHost in /Applications/TollGate.app with
a valid matching code identifier and one direct non-terminal Python child under the
current user. The guard checks the configured interpreter, including its macOS
framework launcher, and the exact isolated backend_host.py invocation. It verifies
the process identities and descendant set again before admitting the app action.
Missing proof, a different command, or additional protected children retain the
guarded route. No child is signalled directly.

For this check alone the native worker runs /bin/ps for the candidate PID with a
fixed argument list and a one-second timeout. It compares the command locally.
It never requests the process environment or includes command text in receipts,
process inventories or diagnostic logs. The generic process and signal rules are
unchanged.

[macOS installation](INSTALL-MACOS.md)
