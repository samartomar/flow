"""How many Backspaces take a paste back: the one rule both platforms count by.

Moved out of `inject.py` (2026-12-09, Mac parity slice 1) because `inject.py` binds
`user32` at import and cannot load on a Mac, and the Mac's take-back has to count
exactly as Windows does: the rule refuses whenever one Backspace might take a different
amount than one character, and that is the property worth keeping identical.
`inject` re-exports both names, so nothing that imported them from there changed.
"""

from __future__ import annotations

import unicodedata

#: The most a correction may take back in one go — the length at which Claude Code
#: turns a paste into a "[Pasted text]" placeholder (more than 800 characters), which a
#: count of Backspaces cannot see into. Every correctable paste is held under it.
TAKE_BACK_MAX = 800


def backspaces(text: str) -> int | None:
    """How many Backspaces take `text` back out of the window it was pasted into, or
    None when no count can be trusted.

    One per character, and one per line break however the window stored it — an edit
    control keeps "\\r\\n" and a browser "\\n", and one Backspace takes either. None for
    what one count cannot fit: a character outside the Basic Multilingual Plane (an
    emoji is one Backspace in a browser and two in an old edit control), a combining
    mark or a joiner (one Backspace may take the mark or the whole letter), a tab (a
    terminal completes on it), and a carriage return on its own.
    """
    count = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\r":
            if text[i + 1:i + 2] != "\n":
                return None
            i += 1
        elif (ch == "\t" or ord(ch) > 0xFFFF or unicodedata.combining(ch)
              or ch in "\u200d\ufe0e\ufe0f"):
            return None
        count += 1
        i += 1
    return count
