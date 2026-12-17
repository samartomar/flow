# Sign in with Google and sync manually or once daily

## What to build

Connect an optional Google account in Settings and use the local transfer preview to move preferences and dictionary to a second computer. Show account, category choices, last success, pending changes, errors and disconnect.

## Acceptance criteria

- [ ] Exercise browser sign-in with PKCE and Drive app-data access. Keep tokens in OS credential storage. Verify cancel, declined consent, expiration and reconnection without losing edits.
- [ ] In a simulated account, Sync Now transfers only approved categories. First connection previews both copies and waits for approval. Stop safely on concurrent changes until reconciliation is available.
- [ ] Daily sync defaults off. Test enabled, overdue restart, manual success, offline launch and overlapping requests with a controlled clock. No edit-triggered sync or catch-up loop.
- [ ] Sign-out stops work and preserves local use. Switching accounts cannot reuse queued edits, snapshots or credentials. Inspect logs and profile for sensitive material.
- [ ] Document desktop client configuration and verify the same sign-in and disconnect flow on native Windows and macOS before release.

[Ticket #71](https://github.com/samartomar/flow/issues/71) · [Parent spec](README.md) · Blocked by #70
