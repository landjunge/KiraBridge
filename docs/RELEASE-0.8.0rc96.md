# KiraBridge 0.8.0 RC96

Source candidate. Not installed or published.

## Changes since RC95

- Agent sessions and the other places are reachable directly from **Tools** again (web and Mac
  app); worker status, agent names and the session count are corrected.
- Logic control: target track by number and name without the pointer, stepwise volume and pan
  with readback.
- App cards: card reads run as tasks again, compound word search, read-only Terminal card,
  and read-only Logic project files (`macos.logic`) through the App Atlas reader.
  `missing_files` only probes paths inside the permitted folders.

## Verification so far

Targeted tests, lint and the GitHub checks of pull requests 573 and 574. App Atlas 01c8d0f:
56 packages, 901 actions ([package checksums](appcards-rc96.sha256)). The new Logic write
paths have not been accepted against a real Logic project. Native acceptance on an installed
RC96 is open.
