"""Linguistic turn-completeness rules and speculative app pre-launch.

Pure stdlib (zero new dependencies). Adapted from Benson's `UnfinishedSentence` and
`DirectStepFirst` ideas so Flow avoids cutting off mid-thought pauses while still
committing complete commands quickly.
"""

from __future__ import annotations

from pathlib import Path
import re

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
    from . import noca, noca_numbers

    low = raw.lower().rstrip(".!?")
    if noca_numbers.parse_number_command(low, active=True) is not None:
        return True
    cmd = noca.match_instant_command(raw)
    if cmd is None:
        return False
    return cmd.get("kind") in {"scroll", "scroll_more", "hotkey", "volume", "key_sequence", "undo_last", "switch_task"}


def match_prelaunch_app(
    partial_text: str,
    *,
    search_dirs: tuple[Path, ...] | None = None,
) -> str | None:
    """Return canonical installed macOS app name for early `'open <App> and ...'` pre-launch."""
    text = " ".join(str(partial_text or "").strip().split())
    if not text:
        return None
    m = _PRELAUNCH_RE.match(text)
    if not m:
        return None
    from . import noca

    return noca.resolve_macos_app(m.group("app"), search_dirs=search_dirs)
