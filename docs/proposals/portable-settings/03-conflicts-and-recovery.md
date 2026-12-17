# Reconcile offline edits, resets and damaged backups

## What to build

Make manual and daily sync converge safely across two devices. In Settings, review conflicts, choose reset scope and restore a working snapshot after a bad transfer.

## Acceptance criteria

- [ ] Two simulated clients merge disjoint edits and dictionary additions despite clock skew. Equal edits converge. Same-key conflicts and edit versus delete retain both choices until resolved.
- [ ] A racing remote write triggers re-read and reconciliation. Repeat the same sync after a lost response without duplicate entries or lost changes.
- [ ] Distinguish missing, disabled, local reset and reset everywhere. Verify local-only choices survive sync and a stale client cannot revive shared deletions.
- [ ] Reject corrupt, truncated and future-version data without replacing good data. Simulate interruption between profile and dictionary writes and verify a coherent restart.
- [ ] Preview and confirm restoration of the previous working snapshot. Check account isolation and explicit removal. Run the full Settings journey in both platform directions.

[Ticket #72](https://github.com/samartomar/flow/issues/72) · [Parent spec](README.md) · Blocked by #71
