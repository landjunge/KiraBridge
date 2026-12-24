# KiraBridge 0.8.0 RC94

Private candidate, not an installed release until official package verification.

## Changes since RC93

- One successful native run with matching evidence is shown as **tested once**,
  separately from carried, repeatedly tested and signed evidence.
- Apple event terminology accepts digits after the first letter. The reviewed
  Atlas translator is used with typed values, including for legacy cards when
  Atlas is installed; version 2 additionally binds the translator fingerprint.
- Bound Claude input can accept a one-line suggestion with Right, then verifies
  the same composer before a single Return. A standalone bound Right is also
  available without submission.
- A clipped single-line Claude draft may be submitted only after the native
  transport proves the entire payload from overlapping visible head and tail
  rows with stable permission mode and process identity. Unknown frames remain
  unsubmitted; no blind retries. The live proof is still required.

## Verification so far

Offline catalog: 36 packages, 800 actions; 269 reported, 303 carried, 228 tested
once. All 531 Apple translation plans agree with Atlas 409c70f for typed sample
inputs. No app actions were repeated for this comparison. Targeted unit tests
and lint passed; installed native acceptance remains separate.
