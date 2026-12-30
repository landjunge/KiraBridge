# KiraBridge 0.8.0rc114

## Confirm Finder and Notes changes before continuing an order

Finder file duplication now checks for one new regular file in the same allowed
directory. The source must retain its identity and contents. The copy must have
a distinct identity and match byte for byte. Ambiguous changes stop the order.

For a new Apple Notes note, KiraBridge uses the returned ID to read its identity,
folder and body through the selected card. Existence alone cannot confirm
the contents. Unavailable reads, mismatches and unrecognized formatting leave
the write unconfirmed.

Both checks run after a single write. Each following step retains its own
authorization. If an order stops, check the original task IDs before acting.
Never replay an uncertain write. No database or profile migration is required.
