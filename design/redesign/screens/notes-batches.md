# Settings, pages, first run, menu bar, notification area, notifications: review log

## Drawn
- **settings/** (14): Every day · microphone picker · languages · shortcuts · recorder listening and refused · speech, and speech downloading · agent and projects · project picker · this Mac · your data · update ready · Every day at 1024.
- **pages/** (19): History (default, search, no results, What Flow heard, loading, 1024) · Notes (and empty) · Dictate (corrections, add a correction, things you can say, your voice, 1024) · Refine (results, tune and edit, 1024) · Ask (and 1024).
- **firstrun/** (15): welcome · permissions (asking, not in the list, done) · keys (waiting, lit) · mic (heard, busy, silent) · languages · practice (empty, landed, refined) · history · done.
- **os/** (11): health-light legend · Mac menus (ready, needs you, stopped) · Mac notifications (needs you, fixed) · Windows menus (ready, needs you, stopped) · tooltip · Windows toast.

## Reviewer pass 1 (fresh subagent, 56 files): 51 failed. What I did
**Fixed: content that contradicted itself.**
- Notes count: the badge says 4 and shows 4, and the empty state has no badge.
- "6 of 64 pairs".
- The search highlights its matches, the counts follow the search, and the header says "2 matches".
- The project search filters.
- "Show the pill" is ticked in every menu.
- The quit times now fall before the clock (16:58 against 17:02).
- Speech says "your voice never leaves", which agrees with the privacy line.
- AirPods are "Not connected" when the built-in mic is chosen.
- The silent mic shows a flat meter.
- The practice step no longer claims a download finished.
- What Flow heard no longer claims a correction exists while offering to create it.
- Home shows 7 rows at both widths.

**Fixed: layout bugs.**
- The Settings body is no longer clipped at the top, and its lists fade at the bottom to show they scroll.
- The microphone popover no longer covers the Change buttons.
- The Languages page has a way back.
- The Paste last menu item is aligned.

**Fixed: controls and copy.**
- No plain-text buttons: Back, Skip setup, Cancel, Use other keys, Show all, Add an app, New lens and Not this one are all real buttons.
- Toggles no longer repeat their value in the row.
- "Use anyway" became secondary, and the recorder's warning is amber, not red.
- The permissions step always has a way forward. So does practice ("Skip practice").
- One home for each setting:
  - keys live only in Shortcuts;
  - accuracy lives on the Dictate page (Settings › Speech links there);
  - the agent is in Settings, and the project is on Ask.
- The Hindi line uses one wording everywhere.

**Fixed: rationale and plumbing removed.**
- Removed: "Flow can’t be steered…", "and it’s measured", "History keeps 30 days", "For when…", "3 samples on this Mac", "background part", "1.5 s", Show in Finder, GPU.
- File paths are gone from the first view.

**Fixed: menus follow the platforms.**
- Mac: a "Settings… ⌘," item. Problems are a plain first row with an icon and a word, with no tinted cards. The "works again" message is a notification, not a popover.
- Windows menus now match the Mac's: a status row, plus Microphone and Pause.

**Rejected:**
- **"Green as the only accent".** The meaning colours were approved at Gate 3.
- **"Switches should be checkboxes".** Switches are the approved system component.
- **"The practice terminal is decorative mono".** It shows the real terminal the words land in.
- **"Parakeet is plumbing".** The 12-10 decision shows the active build by name. It now sits under "Recognition: on this Mac".
