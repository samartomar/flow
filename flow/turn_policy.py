"""Linguistic turn-completeness rules and speculative app pre-launch.

Pure stdlib (zero new dependencies). Adapted from Benson's `UnfinishedSentence` and
`DirectStepFirst` ideas so Flow avoids cutting off mid-thought pauses while still
committing complete commands quickly.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Callable

_BE_FORMS = frozenset({"is", "are", "was", "were"})
_PRONOUNS = frozenset({"it", "this", "that", "these", "those", "he", "she", "they", "i", "you", "we"})
_OPENERS = frozenset({
    "because", "while", "until", "unless", "than", "whether", "without", "between",
    "including", "include", "includes", "called", "named", "titled",
})
_SAY_FORMS = frozenset({
    "say", "says", "said", "saying", "tell", "tells", "told", "telling",
    "mention", "mentions", "mentioned", "mentioning",
})
_ASKING_WORDS = frozenset({"what", "what's", "whats", "how", "how's", "why", "whatever"})
_LINKING_WORDS = frozenset({"where", "where's", "who", "who's", "when", "which"})
_BEFORE_QUESTION = frozenset({
    "me", "us", "know", "see", "out", "show", "check", "explain",
    "ask", "understand", "remember", "and", "so", "of", "about",
})
_QUESTION_STARTS = frozenset({
    "is", "are", "was", "were", "do", "does", "did", "can", "could", "would", "should", "will", "has", "have",
})
_HOLD_WORDS = frozenset({"don't", "dont", "not", "never", "didn't", "didnt"})

_TRAILING_CONTINUATION = frozenset({
    "and", "or", "but", "then", "so", "because", "while", "until", "unless", "than",
    "whether", "without", "between", "including", "include", "includes", "called",
    "named", "titled", "to", "for", "with", "into", "from", "about", "like", "of",
    "in", "on", "at", "by", "as", "if", "when", "where", "which", "who", "whose",
    "the", "a", "an", "my", "your", "this", "these", "those", "through",
})
_BARE_GUIDE_OPENERS = frozenset({
    "walk me through",
    "guide me",
    "guide me through",
    "guide me to",
    "show me how",
    "show me how to",
    "teach me",
    "teach me how",
    "teach me how to",
})
_CARRIER_WORDS = frozenset({
    "say", "tell", "write", "type", "reply", "respond", "send", "dictate", "post", "ask", "search",
})
_COMPLETE_PHRASAL_COMMANDS = frozenset({
    "scroll up", "scroll down", "page up", "page down", "go back", "go forward",
    "turn on", "turn off", "sign in", "log in", "log out", "zoom in", "zoom out",
    "volume up", "volume down", "carry on", "go on", "keep going", "go ahead", "come on",
})
_EXIT_STOP_PHRASES = frozenset({
    "stop", "stop task", "abort", "quit", "halt", "cancel", "done", "end",
    "stop listening", "end voice", "exit voice", "quit voice", "stop voice",
})
_INCOMPLETE_LEAD_VERBS = frozenset({
    "open", "launch", "start", "close", "quit", "click", "press", "tap",
    "type", "write", "search", "find", "show", "switch", "select", "delete",
    "remove", "clear", "create", "make", "send", "move", "drag", "check",
    "play", "run", "set", "change", "rename", "save", "add", "edit", "tell",
    "ask", "call", "email", "message", "copy", "paste", "read",
})
_LEADING_CONTEXT_PREPS = frozenset({
    "in", "on", "inside", "from", "using", "with", "at", "into", "onto",
    "for", "within", "under", "about",
})
_ACTION_VERBS = (
    _INCOMPLETE_LEAD_VERBS
    | _CARRIER_WORDS
    | _ASKING_WORDS
    | _QUESTION_STARTS
    | frozenset({
        "go", "navigate", "scroll", "zoom", "back", "forward", "refresh", "reload",
        "undo", "redo", "lock", "unlock", "watch", "guide", "walk", "help",
        "point", "highlight", "list", "summarize", "explain", "translate",
        "compare", "book", "buy", "order", "mute", "unmute", "pause", "resume",
        "continue", "focus", "maximize", "minimize", "hide", "exit", "stop",
        "approve", "deny", "yes", "no",
    })
)

_PRELAUNCH_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(?P<app>[a-z0-9][a-z0-9 .+-]{0,48}?)(?:\s+app)?\s+(?:and|then)\b",
    re.I,
)
_WORD_RE = re.compile(r"[a-z0-9']+")


def _tokenize(text: str) -> list[str]:
    norm = str(text or "").replace("\u2019", "'").lower()
    return _WORD_RE.findall(norm)


def ends_open(text: str) -> bool:
    """True when the last words syntactically need something after them."""
    ws = _tokenize(text)
    if len(ws) < 2:
        return False
    last = ws[-1]
    before = ws[:-1]
    tells = len(before) >= 2 and before[0] in _ASKING_WORDS and before[1] in _PRONOUNS
    asks = any(
        (w in _ASKING_WORDS and not (i == 0 and tells))
        or (w in _LINKING_WORDS and (i == 0 or before[i - 1] in _BEFORE_QUESTION))
        for i, w in enumerate(before)
    )
    if asks:
        return False
    if last in _OPENERS:
        return True
    prev = before[-1]
    if last in _BE_FORMS:
        return prev not in _PRONOUNS
    if last != "that" or ws[0] in _QUESTION_STARTS:
        return False
    if prev in _BE_FORMS:
        return len(ws) >= 4
    near = before[-4:]
    if any(w in _HOLD_WORDS for w in near):
        return False
    return any(w in _SAY_FORMS for w in near[-3:]) or (prev == "know" and "let" in near)


_DETERMINERS = frozenset({
    "the", "a", "an", "my", "your", "our", "their", "his", "her", "this", "that", "these", "those",
})


def is_verbless_context_opener(text: str) -> bool:
    """True for short verbless context phrases like 'In the Chrome browser' or 'On Slack'."""
    ws = _tokenize(text)
    if not (2 <= len(ws) <= 8):
        return False
    if ws[0] not in _LEADING_CONTEXT_PREPS:
        return False
    for i, w in enumerate(ws):
        if w in _ACTION_VERBS and (i == 0 or ws[i - 1] not in _DETERMINERS):
            return False
    return True


def is_unfinished_sentence(text: str) -> bool:
    """True when the utterance looks paused mid-thought rather than finished."""
    raw = str(text or "").strip()
    if not raw:
        return False
    if raw.endswith((",", "...", "\u2026", ":", "\u2014", "-")):
        return True
    ws = _tokenize(raw)
    if not ws:
        return False
    joined = " ".join(ws)
    if joined in _COMPLETE_PHRASAL_COMMANDS or joined in _EXIT_STOP_PHRASES:
        return False
    if joined in _BARE_GUIDE_OPENERS:
        return True
    if len(ws) >= 2 and " ".join(ws[-2:]) in _COMPLETE_PHRASAL_COMMANDS:
        return False
    if ws[-1] in _TRAILING_CONTINUATION or ws[-1] in _INCOMPLETE_LEAD_VERBS:
        return True
    if is_verbless_context_opener(raw):
        return True
    return ends_open(raw)


def is_carrier_command(text: str) -> bool:
    """True for short commands carrying dictated payload where users often pause briefly."""
    ws = _tokenize(text)
    if not ws or len(ws) > 10:
        return False
    if " ".join(ws) in _EXIT_STOP_PHRASES:
        return False
    return any(w in _CARRIER_WORDS for w in ws)


def recommended_settle_sec(
    text: str,
    *,
    base_sec: float = 0.85,
    carrier_sec: float = 1.6,
    unfinished_sec: float = 2.8,
) -> float:
    """Return adaptive settle timeout before auto-committing a voice utterance."""
    if is_unfinished_sentence(text):
        return max(base_sec, unfinished_sec)
    if is_carrier_command(text):
        return max(base_sec, carrier_sec)
    return base_sec


def fused_settle_sec(
    text: str,
    *,
    turn_prob: float | None = None,
    base_sec: float = 0.85,
    carrier_sec: float = 1.6,
    unfinished_sec: float = 2.8,
) -> float:
    """Fuse linguistic turn rules with Smart Turn v3.2 prosodic completion probability."""
    if turn_prob is None:
        return recommended_settle_sec(
            text,
            base_sec=base_sec,
            carrier_sec=carrier_sec,
            unfinished_sec=unfinished_sec,
        )
    if is_unfinished_sentence(text):
        if turn_prob >= 0.85:
            return max(carrier_sec, 2.0)
        return max(base_sec, unfinished_sec)
    ws = _tokenize(text)
    if turn_prob >= 0.72 and len(ws) >= 2:
        if is_carrier_command(text):
            return max(0.75, carrier_sec * 0.55)
        return max(0.42, base_sec * 0.50)
    if turn_prob <= 0.25:
        return max(base_sec, 1.8)
    return recommended_settle_sec(
        text,
        base_sec=base_sec,
        carrier_sec=carrier_sec,
        unfinished_sec=unfinished_sec,
    )


def recommended_hang_blocks(
    text: str,
    *,
    base_blocks: int = 9,
    carrier_blocks: int = 16,
    unfinished_blocks: int = 28,
) -> int:
    """Return adaptive SpeechGate hangover block count for live voice capture."""
    if is_unfinished_sentence(text):
        return max(base_blocks, unfinished_blocks)
    if is_carrier_command(text):
        return max(base_blocks, carrier_blocks)
    return base_blocks


def is_fast_instant_utterance(text: str) -> bool:
    """True ONLY for complete, non-compoundable zero-LLM instant commands.

    Allows dual-speed speculative voice commit (~260ms) for terminal commands like
    "scroll down", "new tab", "click 3", or "left, down, right", while explicitly
    returning False for "open <App>" / "go to <url>" so multi-clause requests like
    "Open Chrome, let's go to JB Hi-Fi" are never cut off early.
    """
    raw = " ".join(str(text or "").strip().split())
    if not raw or len(raw) > 100:
        return False
    from . import noca_numbers

    low = raw.lower().rstrip(".!?")
    if noca_numbers.parse_number_command(low, active=True) is not None:
        return True
    cmd = _get_match_instant_fn()(raw)
    if cmd is None:
        return False
    return cmd.get("kind") in {"scroll", "scroll_more", "hotkey", "volume", "key_sequence", "undo_last", "switch_task"}


_FAST_APP_LAUNCH_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|start|switch to|bring up|show)\s+(?:the\s+)?(?P<app>[a-z0-9][a-z0-9 .+-]{0,48}?)(?:\s+app)?[.!?]*$",
    re.I,
)
_FAST_APP_CLOSE_RE = re.compile(
    r"^(?:please\s+)?(?P<verb>close|quit|exit)\s+(?:the\s+)?(?P<app>[A-Za-z0-9][A-Za-z0-9 .+\-]{0,40}?)(?:\s+(?P<target>app|application|window))?[.!?]*$",
    re.I,
)
_FAST_APP_HIDE_RE = re.compile(
    r"^(?:please\s+)?hide\s+(?:the\s+)?(?P<app>[A-Za-z0-9][A-Za-z0-9 .+\-]{0,40}?)(?:\s+(?:app|application|window))?[.!?]*$",
    re.I,
)
_SPOKEN_APP_ALIASES: dict[str, str] = {
    "chrome": "Google Chrome",
    "browser": "Google Chrome",
    "settings": "System Settings",
    "system preferences": "System Settings",
    "notepad": "TextEdit",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
}
_MACOS_APP_SEARCH_DIRS: tuple[Path, ...] = (
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path.home() / "Applications",
)
_MACOS_APP_CACHE_LOCK = threading.Lock()
_MACOS_APP_CACHE: tuple[float, dict[str, str], dict[str, str]] = (0.0, {}, {})
_MACOS_APP_CACHE_TTL_S = 60.0

_INSTANT_URL_RE = re.compile(
    r"^(?:please\s+)?(?:open|go to|visit|browse(?:\s+to)?)\s+"
    r"(?P<target>(?:https?://\S+)|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?)"
    r"(?:\s+in\s+(?P<browser>safari|chrome|google chrome))?[.!?]*$",
    re.I,
)
_OPEN_AND_ACT_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(?P<app>[a-z0-9][a-z0-9 .+-]{0,48}?)(?:\s+app)?\s+(?:and|then)\s+(?P<rest>.+)$",
    re.I,
)
_INSTANT_VOLUME: dict[str, str] = {
    "volume up": "up",
    "turn up volume": "up",
    "turn up the volume": "up",
    "louder": "up",
    "volume down": "down",
    "turn down volume": "down",
    "turn down the volume": "down",
    "quieter": "down",
    "mute": "mute",
    "mute volume": "mute",
    "unmute": "unmute",
    "unmute volume": "unmute",
}
_INSTANT_HOTKEYS: dict[str, list[str]] = {
    "next tab": ["control", "tab"],
    "previous tab": ["control", "shift", "tab"],
    "prev tab": ["control", "shift", "tab"],
    "new tab": ["command", "t"],
    "close tab": ["command", "w"],
    "reopen closed tab": ["command", "shift", "t"],
    "reopen tab": ["command", "shift", "t"],
    "address bar": ["command", "l"],
    "location bar": ["command", "l"],
    "back": ["command", "["],
    "go back": ["command", "["],
    "forward": ["command", "]"],
    "go forward": ["command", "]"],
    "reload": ["command", "r"],
    "refresh": ["command", "r"],
    "refresh page": ["command", "r"],
    "find": ["command", "f"],
    "find on page": ["command", "f"],
    "search page": ["command", "f"],
    "zoom in": ["command", "equal"],
    "zoom out": ["command", "minus"],
    "reset zoom": ["command", "0"],
    "switch to tab 1": ["command", "1"],
    "switch to tab 2": ["command", "2"],
    "switch to tab 3": ["command", "3"],
    "switch to tab 4": ["command", "4"],
    "switch to tab 5": ["command", "5"],
    "switch to tab 6": ["command", "6"],
    "switch to tab 7": ["command", "7"],
    "switch to tab 8": ["command", "8"],
    "last tab": ["command", "9"],
    "switch apps": ["command", "tab"],
    "next app": ["command", "tab"],
    "select all": ["command", "a"],
    "select all text": ["command", "a"],
    "select all the text": ["command", "a"],
    "copy": ["command", "c"],
    "copy selection": ["command", "c"],
    "cut selection": ["command", "x"],
    "paste": ["command", "v"],
    "undo": ["command", "z"],
    "redo": ["command", "shift", "z"],
    "bold": ["command", "b"],
    "bold the selection": ["command", "b"],
    "italic": ["command", "i"],
    "italicize the selection": ["command", "i"],
    "underline": ["command", "u"],
    "underline the selection": ["command", "u"],
    "start of line": ["command", "left"],
    "end of line": ["command", "right"],
    "select to start of line": ["command", "shift", "left"],
    "select to end of line": ["command", "shift", "right"],
    "scroll to top": ["command", "up"],
    "scroll to the top": ["command", "up"],
    "scroll to bottom": ["command", "down"],
    "scroll to the bottom": ["command", "down"],
    "close window": ["command", "w"],
    "close this window": ["command", "w"],
    "minimize": ["command", "m"],
    "minimize window": ["command", "m"],
    "minimize this window": ["command", "m"],
    "hide window": ["command", "h"],
    "hide this window": ["command", "h"],
    "hide app": ["command", "h"],
    "save": ["command", "s"],
    "save file": ["command", "s"],
    "save document": ["command", "s"],
    "new window": ["command", "n"],
    "new note": ["command", "n"],
    "new event": ["command", "n"],
    "new email": ["command", "n"],
    "new document": ["command", "n"],
    "new folder": ["command", "shift", "n"],
}
_INSTANT_SCROLL: dict[str, tuple[str, int]] = {
    "scroll up": ("up", 5),
    "scroll down": ("down", 5),
    "scroll up a bit": ("up", 2),
    "scroll up a little": ("up", 2),
    "scroll down a bit": ("down", 2),
    "scroll down a little": ("down", 2),
    "scroll down a full page": ("down", 12),
    "scroll up a full page": ("up", 12),
    "scroll down a page": ("down", 12),
    "scroll up a page": ("up", 12),
    "page up": ("up", 12),
    "page down": ("down", 12),
}
_SCROLL_MORE_PHRASES = frozenset({
    "a little more",
    "a bit more",
    "another page",
    "another page please",
    "one more page",
})
_SWITCH_TASK_PHRASES = frozenset({
    "switch task",
    "switch tasks",
    "let's switch task",
    "lets switch task",
    "let's switch tasks",
    "lets switch tasks",
    "new task",
    "next task",
    "change task",
    "start new task",
    "start a new task",
    "fresh task",
})
_SEQ_KEY_ALIASES: dict[str, str] = {
    "left": "left",
    "right": "right",
    "up": "up",
    "down": "down",
    "enter": "return",
    "return": "return",
    "tab": "tab",
    "escape": "escape",
    "esc": "escape",
    "space": "space",
    "backspace": "backspace",
}
_SEQ_CONNECTORS = frozenset({"and", "then", "please", "go", "press", "arrow", "key", "keys"})
_SEQ_REPEATS: dict[str, int] = {"twice": 2, "2x": 2, "2": 2, "3x": 3, "3": 3}
_INSTANT_SCROLL_NUM_RE = re.compile(
    r"^(?:please\s+)?scroll\s+(?P<dir>up|down)\s+(?P<amt>\d{1,3})[.!?]*$",
    re.I,
)
_INSTANT_FOLDER_RE = re.compile(
    r"^(?:please\s+)?open\s+(?:my\s+)?(?P<folder>downloads|desktop|documents|pictures|movies|home)(?:\s+folder)?[.!?]*$",
    re.I,
)
_INSTANT_FOLDERS: dict[str, str] = {
    "downloads": "Downloads",
    "desktop": "Desktop",
    "documents": "Documents",
    "pictures": "Pictures",
    "movies": "Movies",
    "home": "",
}


def _compact_app_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _discover_macos_apps(
    search_dirs: tuple[Path, ...] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Discover installed macOS `.app` bundles dynamically via stdlib scandir."""
    global _MACOS_APP_CACHE
    use_cache = search_dirs is None
    if use_cache:
        now = time.monotonic()
        with _MACOS_APP_CACHE_LOCK:
            cached_at, cached_lower, cached_compact = _MACOS_APP_CACHE
            if cached_lower and (now - cached_at) < _MACOS_APP_CACHE_TTL_S:
                return cached_lower, cached_compact

    by_lower: dict[str, str] = {}
    by_compact: dict[str, str] = {}

    def _record(entry_name: str) -> None:
        if not entry_name.endswith(".app"):
            return
        stem = entry_name[:-4].strip()
        if not stem or stem.startswith("-"):
            return
        low = " ".join(stem.lower().split())
        compact = _compact_app_key(stem)
        by_lower.setdefault(low, stem)
        if compact:
            by_compact.setdefault(compact, stem)

    dirs = _MACOS_APP_SEARCH_DIRS if search_dirs is None else search_dirs
    for base in dirs:
        try:
            with os.scandir(base) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    if name.endswith(".app"):
                        _record(name)
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            with os.scandir(entry.path) as sub:
                                for child in sub:
                                    if child.name.endswith(".app") and not child.name.startswith("."):
                                        _record(child.name)
                    except OSError:
                        continue
        except OSError:
            continue

    if search_dirs is None:
        finder = Path("/System/Library/CoreServices/Finder.app")
        try:
            if finder.exists():
                _record(finder.name)
        except OSError:
            pass

    if use_cache:
        with _MACOS_APP_CACHE_LOCK:
            _MACOS_APP_CACHE = (time.monotonic(), by_lower, by_compact)
    return by_lower, by_compact


_ORIG_DISCOVER_MACOS_APPS = _discover_macos_apps


def _get_discover_apps_fn() -> Callable[..., tuple[dict[str, str], dict[str, str]]]:
    noca_mod = sys.modules.get("flow.noca")
    if noca_mod is not None:
        fn = getattr(noca_mod, "_discover_macos_apps", None)
        if callable(fn) and fn is not _ORIG_DISCOVER_MACOS_APPS:
            return fn
    return _discover_macos_apps


def list_installed_macos_apps(*, search_dirs: tuple[Path, ...] | None = None) -> list[str]:
    """Return sorted unique display names of discovered installed macOS apps."""
    by_lower, _by_compact = _get_discover_apps_fn()(search_dirs=search_dirs)
    return sorted(set(by_lower.values()))


def resolve_macos_app(
    name: str,
    *,
    search_dirs: tuple[Path, ...] | None = None,
) -> str | None:
    """Resolve a spoken or written app name to an installed macOS `.app` stem."""
    low = " ".join(str(name or "").strip().lower().split())
    if not low or low.startswith("-"):
        return None
    compact = _compact_app_key(low)
    by_lower, by_compact = _get_discover_apps_fn()(search_dirs=search_dirs)
    hit = by_lower.get(low) or (by_compact.get(compact) if compact else None)
    if hit:
        return None if str(hit).startswith("-") else hit
    alias = _SPOKEN_APP_ALIASES.get(low)
    if alias:
        alias_low = " ".join(alias.lower().split())
        alias_compact = _compact_app_key(alias)
        res = by_lower.get(alias_low) or (by_compact.get(alias_compact) if alias_compact else None)
        if res and not str(res).startswith("-"):
            return res
    return None


_ORIG_RESOLVE_MACOS_APP = resolve_macos_app


def _get_resolve_app_fn(resolve_app_fn: Callable[..., str | None] | None = None) -> Callable[..., str | None]:
    if resolve_app_fn is not None:
        return resolve_app_fn
    noca_mod = sys.modules.get("flow.noca")
    if noca_mod is not None:
        fn = getattr(noca_mod, "resolve_macos_app", None)
        if callable(fn) and fn is not _ORIG_RESOLVE_MACOS_APP:
            return fn
    return resolve_macos_app


def parse_key_sequence(query: str) -> list[str] | None:
    """Parse 2–12 spoken navigation keys (e.g. 'left, down, left, up, and then right')."""
    raw = str(query or "").strip().lower()
    if not raw or len(raw) > 120:
        return None
    cleaned = re.sub(r"[,;.!?]+", " ", raw)
    cleaned = re.sub(r"\bthree\s+times\b", "3x", cleaned)
    cleaned = re.sub(r"\btwo\s+times\b", "2x", cleaned)
    tokens = cleaned.split()
    if not tokens:
        return None
    keys: list[str] = []
    for tok in tokens:
        if tok in _SEQ_CONNECTORS:
            continue
        if tok in _SEQ_REPEATS:
            if not keys:
                return None
            count = _SEQ_REPEATS[tok]
            keys.extend([keys[-1]] * (count - 1))
            if len(keys) > 12:
                return None
            continue
        mapped = _SEQ_KEY_ALIASES.get(tok)
        if mapped is None:
            return None
        keys.append(mapped)
        if len(keys) > 12:
            return None
    return keys if len(keys) >= 2 else None


def match_fast_app_launch(
    query: str,
    *,
    search_dirs: tuple[Path, ...] | None = None,
    resolve_app_fn: Callable[..., str | None] | None = None,
) -> str | None:
    """Return canonical macOS app name ONLY for clean single-app launch requests."""
    text = " ".join(str(query or "").strip().split())
    if not text:
        return None
    m = _FAST_APP_LAUNCH_RE.match(text)
    if not m:
        return None
    raw_app = m.group("app").strip()
    if not raw_app or raw_app.startswith("-"):
        return None
    app = _get_resolve_app_fn(resolve_app_fn)(raw_app, search_dirs=search_dirs)
    if not app or str(app).startswith("-"):
        return None
    return app


def match_fast_app_close(
    query: str,
    *,
    search_dirs: tuple[Path, ...] | None = None,
    resolve_app_fn: Callable[..., str | None] | None = None,
) -> tuple[str, bool] | None:
    """Return `(canonical_app, window_only)` for clean single-app close/quit requests."""
    text = " ".join(str(query or "").strip().split())
    if not text:
        return None
    m = _FAST_APP_CLOSE_RE.match(text)
    if not m:
        return None
    raw_app = m.group("app").strip()
    if not raw_app or raw_app.startswith("-"):
        return None
    if raw_app.lower() in ("tab", "this tab", "window", "this window", "it", "this", "that"):
        return None
    app = _get_resolve_app_fn(resolve_app_fn)(raw_app, search_dirs=search_dirs)
    if not app or str(app).startswith("-"):
        return None
    target = (m.group("target") or "").strip().lower()
    return app, (target == "window")


def match_fast_app_hide(
    query: str,
    *,
    search_dirs: tuple[Path, ...] | None = None,
    resolve_app_fn: Callable[..., str | None] | None = None,
) -> str | None:
    """Return canonical macOS app name for clean `hide <App>` requests."""
    text = " ".join(str(query or "").strip().split())
    if not text:
        return None
    m = _FAST_APP_HIDE_RE.match(text)
    if not m:
        return None
    raw_app = m.group("app").strip()
    if not raw_app or raw_app.startswith("-"):
        return None
    if raw_app.lower() in ("window", "this window", "app", "this app", "it", "this", "that"):
        return None
    app = _get_resolve_app_fn(resolve_app_fn)(raw_app, search_dirs=search_dirs)
    if not app or str(app).startswith("-"):
        return None
    return app


def match_instant_command(
    query: str,
    *,
    resolve_app_fn: Callable[..., str | None] | None = None,
) -> dict | None:
    """Match DeskDive-style zero-LLM instant desktop/browser commands."""
    raw = " ".join(str(query or "").strip().split())
    if not raw or len(raw) > 120:
        return None
    seq_keys = parse_key_sequence(raw)
    if seq_keys is not None:
        return {"kind": "key_sequence", "keys": seq_keys}
    if len(raw) > 100:
        return None
    low = raw.lower()
    if any(sep in low for sep in (" and ", " then ", ";", ",")):
        return None
    app = match_fast_app_launch(raw, resolve_app_fn=resolve_app_fn)
    if app and not str(app).startswith("-"):
        return {"kind": "open_app", "app": app}
    close_hit = match_fast_app_close(raw, resolve_app_fn=resolve_app_fn)
    if close_hit is not None:
        close_app, window_only = close_hit
        return {"kind": "close_app", "app": close_app, "window_only": window_only}
    hide_app = match_fast_app_hide(raw, resolve_app_fn=resolve_app_fn)
    if hide_app:
        return {"kind": "hide_app", "app": hide_app}
    url_m = _INSTANT_URL_RE.match(raw)
    if url_m:
        target = url_m.group("target").strip()
        if (
            not target
            or target.startswith("-")
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in target)
        ):
            return None
        url = target if target.lower().startswith(("http://", "https://")) else f"https://{target}"
        if url.startswith("-"):
            return None
        browser_raw = (url_m.group("browser") or "").strip().lower()
        if browser_raw.startswith("-"):
            return None
        browser = "Safari" if browser_raw == "safari" else "Google Chrome"
        if browser.startswith("-"):
            return None
        return {"kind": "open_url", "url": url, "browser": browser}
    phrase = low.rstrip(".!?")
    if phrase in ("undo that", "undo last", "undo last action", "revert that", "scratch that"):
        return {"kind": "undo_last"}
    if phrase in _INSTANT_VOLUME:
        return {"kind": "volume", "op": _INSTANT_VOLUME[phrase]}
    if phrase in _INSTANT_HOTKEYS:
        return {"kind": "hotkey", "keys": list(_INSTANT_HOTKEYS[phrase]), "label": phrase}
    if phrase in _INSTANT_SCROLL:
        direction, amount = _INSTANT_SCROLL[phrase]
        return {"kind": "scroll", "direction": direction, "amount": amount}
    sm = _INSTANT_SCROLL_NUM_RE.match(raw)
    if sm:
        direction = sm.group("dir").lower()
        raw_amt = int(sm.group("amt"))
        # Accept either wheel-step counts (1..25) or pixel-like numbers (e.g. 400 -> ~6 steps).
        steps = raw_amt if raw_amt <= 25 else max(2, min(25, round(raw_amt / 60)))
        return {"kind": "scroll", "direction": direction, "amount": steps}
    fm = _INSTANT_FOLDER_RE.match(raw)
    if fm:
        key = fm.group("folder").lower()
        return {"kind": "open_folder", "folder": key}
    if phrase in _SCROLL_MORE_PHRASES:
        return {"kind": "scroll_more", "amount": 12} if "page" in phrase else {"kind": "scroll_more"}
    if phrase in _SWITCH_TASK_PHRASES:
        return {"kind": "switch_task"}
    return None


_ORIG_MATCH_INSTANT_COMMAND = match_instant_command


def _get_match_instant_fn() -> Callable[..., dict | None]:
    noca_mod = sys.modules.get("flow.noca")
    if noca_mod is not None:
        fn = getattr(noca_mod, "match_instant_command", None)
        if callable(fn) and fn is not _ORIG_MATCH_INSTANT_COMMAND:
            return fn
    return match_instant_command


def match_prelaunch_app(
    partial_text: str,
    *,
    search_dirs: tuple[Path, ...] | None = None,
    resolve_app_fn: Callable[..., str | None] | None = None,
) -> str | None:
    """Return canonical installed macOS app name for early `'open <App> and ...'` pre-launch."""
    text = " ".join(str(partial_text or "").strip().split())
    if not text:
        return None
    m = _PRELAUNCH_RE.match(text)
    if not m:
        return None
    raw_app = m.group("app").strip()
    if not raw_app or raw_app.startswith("-"):
        return None
    app = _get_resolve_app_fn(resolve_app_fn)(raw_app, search_dirs=search_dirs)
    if not app or str(app).startswith("-"):
        return None
    return app
