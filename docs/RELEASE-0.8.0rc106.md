# KiraBridge 0.8.0rc106

Private macOS candidate. KirOS adds per-member location preferences and a
separate housekeeper profile. Fixes Claude subscription catalog detection and
distinguishes a mismatched TollGate installation from an empty model list.

The shared header checks each KiraBridge independently. The operator can opt in
by placing server.json in the private family-link directory under the runtime
state directory (permissions 0600 and 0700 respectively). The keys are alias
(an existing SSH host with a verified host key) and python (the absolute Python
path of the installed Debian staging release). No credentials are packaged.
The read-only probe sends neither user tasks nor prompts.

Server CLI access is planned for every invited user. Account-bound execution,
shared charging, remote result publication and live role activation are not
enabled by this release. Selecting a server profile never runs it locally.
