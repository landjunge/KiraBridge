# KiraBridge 0.8.0rc115

## Run Logic Pro commands by name

Agents can search Logic Pro's own commands and run one by name. Searching opens
no window, and a confirmed command takes about two to three seconds including the
task. Commands that delete, record or replace need a separate action. If nothing
visibly changes, the task ends as failed with `sent_not_confirmed`. Check Logic
before sending the command again.

This covers Logic Pro 12.2 (build 6644) with the German interface. Commands
without a key need a one-time setup, see the
[guide (German)](https://github.com/landjunge/KiraBridge-App-Atlas/blob/main/docs/LOGIC-KEYS.md).
139 of 2,173 commands are in areas the adapter does not support.

## Cards from GitHub and personal drafts

- `kirabridge appcards github` imports the published App Atlas cards after
  checking packages, checksums and evidence. Cards that need a newer KiraBridge
  are skipped, and the rest are imported. No restart is needed.
- `appcard.personal` gives each agent its own card drafts and notes. Only saved
  drafts survive a restart. Drafts are never executed.

## Packages

All four packages come from the same commit. The Windows ZIP is built and tested
in the [Windows package workflow](../.github/workflows/windows-package.yml): it
installs the RC83 package on native Windows, updates to the new one, starts it,
rolls back and uninstalls. No database or profile migration is required.
The packages are not signed by Apple or Microsoft.
