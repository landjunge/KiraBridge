# KiraBridge 0.8.0 RC95

Source candidate. Not built, installed or published.

## Changes since RC94

- App cards: German and English search, `appcard.find`, `appcard.describe` and
  `appcard.preflight`; companion texts from App Atlas are matched by action digest.
- Own views with a way back for app cards, Apple apps, terminals and keyboard, in the
  web console and the Mac app; diagnostics and activity log under Status.
- PhotoKit card routes (`adapter`, `macos.photos`) with strict validation, read-only
  helper check, no permission request and no retry. See [APP-CARDS.md](APP-CARDS.md).
- Claude Code's app-access dialog can be steered explicitly
  ([CLAUDE-APP-DIALOG.md](CLAUDE-APP-DIALOG.md)).

## Verification so far

Targeted tests and lint. Status computation on real packages: 37 packages, 812 actions;
269 reported, 303 carried, 240 tested once (12 of them Photos) with Atlas 409c70f plus
`photokit.py` and `execpath.py` from d0006dd and App Adapters 7fd4b36. No photo action was
run through KiraBridge. Installed native acceptance of the new views, of a PhotoKit run and
of the app-access dialog is open.
