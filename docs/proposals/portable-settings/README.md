# Portable Flow preferences and dictionary with Google Drive

## Problem Statement

After tuning Flow, I have to rebuild my dictionary and preferences on another computer. Copying my profile can expose private data or break device-specific settings. I want one deliberate way to transfer personalization and an optional daily sync.

## Solution

In Settings, preview and transfer a portable file offline or sign in with Google to use a private Flow app-data space in my Drive. Offer **Sync Now** and an optional daily sync. Let me see what changed, resolve disagreements and restore a working copy. Flow keeps working without an account.

## User Stories

1. As a new user, I want existing defaults so I can dictate immediately.
2. As an existing user, I want upgrades to preserve my choices so I can start without migrating manually.
3. As an offline user, I want file export and import so I can switch computers without a cloud account.
4. As a dictionary user, I want my terms and corrections transferred so I do not retrain Flow.
5. As a writer, I want my supported writing style and language choices to follow me so my setup feels familiar.
6. As a Mac and Windows user, I want Chords and Shortcuts to stay local so both keyboards work.
7. As a user with different microphones, I want each device to keep its input and calibration so recording still works.
8. As a privacy-conscious user, I want to inspect and exclude dictionary text so private vocabulary stays local.
9. As a Google user, I want limited Drive access so my other files stay outside Flow.
10. As a returning user, I want a first-sync preview so neither computer silently replaces the other.
11. As a traveler, I want Sync Now so I can transfer edits on demand.
12. As a daily user, I want optional daily sync so changes travel without constant polling.
13. As an offline editor, I want independent edits merged so neither device loses work.
14. As a user with conflicting edits, I want to compare both values so a wrong clock cannot decide for me.
15. As a user resetting a preference, I want to choose the affected devices so I understand the effect.
16. As a dictionary user, I want deleted entries to stay deleted so a stale machine cannot resurrect them.
17. As a user with a damaged backup, I want a known-good copy so I can recover without reinstalling.
18. As a user switching accounts, I want separate sync state so personal choices cannot leak to a work account.
19. As a signed-out user, I want Dictate, Refine and Ask to continue so a network failure never blocks work.
20. As a user checking Settings, I want the last success and a useful next action so I know when changes have reached Drive.

## Implementation Decisions

- Use one versioned, validated transfer format and one preview and apply path. Include theme, cleanup level, supported languages, built-in writing and answer style selections, and separately selectable user dictionary terms and correction pairs. Use existing dictionary identity and normalization. Show a sample and counts before including private text. Exclude comments, generated vocabulary and custom instructions.
- Preserve the existing light theme, light cleanup, Prompt writing style and default answer style on a fresh profile. Inventory defaults against both platforms. Missing data leaves an existing choice intact. Only genuinely absent settings use current local defaults. Keep explicit false, empty and disabled values. An upgrade alone never uploads data.
- Only allow listed fields. Skip unsupported platform choices with a reason. Never transfer raw profiles, credentials, account tokens, permissions, Chords, Shortcuts, microphones, calibration, paths, per-app overrides, agent settings, sessions, history, Notes or recordings. New fields remain local pending review.
- Use installed-app Google authorization in the system browser with PKCE and Drive app-data access only. Use OS credential storage and stable account identity. Never log payloads or tokens. No passphrase or device pairing. Explain Drive storage and sign-out before consent.
- Start with manual sync. Daily sync is off by default. When enabled, attempt once per 24 hours while running or once at next launch if overdue. Persist the attempt per account and device. A manual success resets the interval. Never overlap runs, replay missed days or synchronize on each edit. Leave errors and conflicts for Settings without interrupting recording. Sign-out cancels pending work, clears credentials and keeps local settings. Switching accounts requires a fresh preview.
- On first connection, merge distinct dictionary entries and preview differing values before writing. Track a common base and revisions per setting and dictionary entry. Merge independent changes, coalesce identical edits and require a choice for divergent values or delete versus edit. Guard remote publication against concurrent updates, re-read after races and make retry idempotent. Device clocks never decide which edit wins.
- Offer local reset or explicit reset everywhere. A local reset stays device-only until the user opts back in for that value. A shared reset records deletion so each device applies its own default. Retain deletion markers across offline returns. Never infer deletion from an omitted field.
- Validate before applying. Stage profile and dictionary together and recover interrupted writes on restart. Keep one last-known-good local snapshot per account until replaced by the next successful apply or explicitly removed. Preview recovery and require confirmation. Reject corrupt or newer unsupported data without overwriting either good copy.

## Testing Decisions

Exercise user-visible outcomes through Settings with disposable profiles, a simulated Drive account and two clients. Follow existing Settings service, profile round-trip and dictionary correction tests. Compare exported data and behavior after restart, including Dictate substitutions. Verify both platform directions, failure and cancellation paths, clock skew, concurrent writes, deletion and recovery. Check native macOS and Windows sign-in and credential storage before release. Automated tests must work without real credentials.

## Out of Scope

Continuous sync, Notes and version history, audio recovery, custom prompts, microphone behavior changes, a Flow cloud service and changes to Ask session storage.

## Further Notes

Deliver as one release after all three tickets pass. Start with local transfer, then Google Drive, then combined conflicts and recovery. A shared Google desktop OAuth client must be configured for release. Keep live credentials out of issues and fixtures.

## Implementation order

[Spec #69](https://github.com/samartomar/flow/issues/69) tracks these dependent tickets.

1. [Local transfer #70](https://github.com/samartomar/flow/issues/70) can start immediately.
2. [Google Drive #71](https://github.com/samartomar/flow/issues/71) depends on #70.
3. [Conflicts and recovery #72](https://github.com/samartomar/flow/issues/72) depends on #71.
