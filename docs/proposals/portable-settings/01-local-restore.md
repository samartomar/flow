# Export and restore preferences and dictionary in Settings

## What to build

Transfer supported personalization between two local installations without signing in. Preview both sides and apply the chosen changes through the same validation used by Settings.

## Acceptance criteria

- [ ] Inventory existing defaults and classify every preference. Round-trip the parent allowlist and separately selected dictionary terms and correction pairs. Verify Dictate substitutions after restart.
- [ ] Preserve existing false, empty and disabled values on upgrade. Missing fields leave installed choices alone. Show unsupported values and keep Chords, Shortcuts and hardware local in both OS directions.
- [ ] Show categories, counts, exclusions and changed values before applying. Allow cancellation and local choices. Reject malformed and unsupported versions without partial writes.
- [ ] Inspect the versioned file for excluded fields, sensitive configuration and unselected text. Test offline transfer through Settings on disposable profiles.

[Ticket #70](https://github.com/samartomar/flow/issues/70) · [Parent spec](README.md) · No blockers
