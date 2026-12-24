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

Targeted tests and lint. Import and status computation with App Atlas 6296433 and App
Adapters 7fd4b36: 54 packages, 889 actions; 572 carried, 317 tested once. The 269 tool
actions reported under RC94 show as carried because the tool fingerprint changed. No photo,
Mail or Safari action was run through KiraBridge. With App Atlas
d930330 (PR #7, not merged) the same check gives 269 reported, 303 carried and 317 tested
once; tool evidence is matched per tool. Installed native acceptance of the new views, of a PhotoKit run and
of the app-access dialog is open.
