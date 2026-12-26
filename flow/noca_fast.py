"""Zero-LLM real-time compound desktop commands for Flow NOCA.

Pure stdlib (zero new dependencies, zero network imports). Executes common human
desktop tasks in <80–350 ms without waiting on an LLM round-trip:
- `open_url`: `"open Chrome and go to github.com"`, `"in Safari visit apple.com"`
- `open_and_search`: `"open Chrome and search for weather"`, `"google pytest"`
- `app_type` / `app_hotkey`: `"open Calculator and press 7, 8, and nine"`,
  `"open Notes and type buy milk"` (explicitly refuses Terminal/shell apps)
- `exact_ax_click`: `"click Save"`, `"press Sign In"` (unique AX match only)
"""

from __future__ import annotations

from pathlib import Path
import re
import urllib.parse

_DIGIT_WORDS: dict[str, str] = {
    "zero": "0",
    "oh": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
}
_CALC_OP_MAP: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bmultiplied\s+by\b", re.I), " * "),
    (re.compile(r"\bdivided\s+by\b", re.I), " / "),
    (re.compile(r"\bplus\b", re.I), " + "),
    (re.compile(r"\bminus\b", re.I), " - "),
    (re.compile(r"\btimes\b", re.I), " * "),
    (re.compile(r"\bover\b", re.I), " / "),
    (re.compile(r"\bequals?\b", re.I), " = "),
    (re.compile(r"\bpoint\b|\bdot\b", re.I), "."),
    (re.compile(r"\bpercent\b", re.I), "%"),
)
_CALC_TOKEN_RE = re.compile(r"^[0-9+\-*/=.()%]+$")

_BROWSER_ALIASES: dict[str, str] = {
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "safari": "Safari",
    "arc": "Arc",
    "brave": "Brave Browser",
    "brave browser": "Brave Browser",
    "firefox": "Firefox",
    "edge": "Microsoft Edge",
    "microsoft edge": "Microsoft Edge",
}

_BLOCKED_SHELL_APPS = frozenset({
    "terminal",
    "iterm",
    "iterm2",
    "warp",
    "alacritty",
    "kitty",
    "hyper",
    "wezterm",
    "rio",
    "ghostty",
})

_KNOWN_HOTKEYS: dict[str, list[str]] = {
    "new tab": ["command", "t"],
    "close tab": ["command", "w"],
    "reopen tab": ["command", "shift", "t"],
    "refresh": ["command", "r"],
    "reload": ["command", "r"],
    "copy": ["command", "c"],
    "paste": ["command", "v"],
    "cut": ["command", "x"],
    "select all": ["command", "a"],
    "undo": ["command", "z"],
    "redo": ["command", "shift", "z"],
    "find": ["command", "f"],
    "save": ["command", "s"],
    "enter": ["return"],
    "return": ["return"],
    "escape": ["escape"],
    "esc": ["escape"],
    "space": ["space"],
    "tab": ["tab"],
}

_OPEN_URL_RE = re.compile(
    r"^(?:please\s+)?(?:(?:open|launch|switch\s+to|in)\s+(?:the\s+)?(?P<browser>[a-z][a-z ]{1,24}?)\s+(?:and\s+|then\s+|,\s*)?)"
    r"(?:go\s+to|open|visit|navigate\s+to|load)\s+(?P<target>\S+?)[.!?]*$",
    re.I,
)
_OPEN_SEARCH_RE = re.compile(
    r"^(?:please\s+)?(?:(?:open|launch|switch\s+to|in)\s+(?:the\s+)?(?P<browser>[a-z][a-z ]{1,24}?)\s+(?:and\s+|then\s+|,\s*)?)"
    r"(?:search(?:\s+google|\s+the\s+web)?\s+for|google|look\s+up)\s+(?P<query>.+?)[.!?]*$",
    re.I,
)
_BARE_SEARCH_RE = re.compile(
    r"^(?:please\s+)?(?:search\s+(?:google|the\s+web)\s+for|google)\s+(?P<query>.+?)[.!?]*$",
    re.I,
)
_OPEN_AND_TYPE_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|switch\s+to|in)\s+(?:the\s+)?(?P<app>[a-z0-9][a-z0-9 .+-]{0,36}?)"
    r"(?:\s+app)?(?:\s+and|\s+then|,)?\s+(?:press|type|enter|write|hit|calculate|compute|solve|do)\s+(?P<payload>.+?)[.!?]*$",
    re.I,
)
_EXACT_AX_CLICK_RE = re.compile(
    r"^(?:please\s+)?(?:click|press|tap|hit)\s+(?:on\s+)?(?:the\s+)?(?P<target>[a-z0-9][a-z0-9 _.-]{0,40}?)(?:\s+button)?[.!?]*$",
    re.I,
)
_DEICTIC_TARGETS = frozenset({
    "it", "that", "this", "there", "here", "one", "button", "link", "item",
    "that button", "this button", "that link", "this link", "that item", "this item",
})
_DOMAIN_LIKE_RE = re.compile(r"^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$", re.I)


def _clean_url(raw: str) -> str | None:
    target = str(raw or "").strip().rstrip(".,;:")
    if not target or target.startswith("-") or any(c.isspace() or ord(c) < 32 for c in target):
        return None
    if not _DOMAIN_LIKE_RE.match(target):
        return None
    if target.lower().startswith(("http://", "https://")):
        return target
    return f"https://{target}"


def _resolve_browser(raw: str | None) -> str | None:
    key = " ".join(str(raw or "").strip().lower().split())
    if not key:
        return None
    return _BROWSER_ALIASES.get(key)


def normalize_calculator_keys(raw: str) -> str | None:
    """Convert spoken Calculator input like `'7, 8, and nine'` to `'789'`."""
    text = str(raw or "").strip().lower().rstrip(".!?")
    if not text:
        return None
    if text in ("clear", "all clear", "ac", "c"):
        return "c"
    for pat, repl in _CALC_OP_MAP:
        text = pat.sub(repl, text)
    # Remove spoken list separators.
    text = text.replace(",", " ")
    tokens = [tok for tok in text.split() if tok not in ("and", "then", "key", "keys", "number", "numbers")]
    if not tokens:
        return None
    out: list[str] = []
    for tok in tokens:
        if tok in _DIGIT_WORDS:
            out.append(_DIGIT_WORDS[tok])
        elif _CALC_TOKEN_RE.match(tok):
            out.append(tok)
        else:
            return None
    joined = "".join(out)
    return joined if joined and _CALC_TOKEN_RE.match(joined) else None


def match_fast_compound_command(
    query: str,
    *,
    search_dirs: tuple[Path, ...] | None = None,
) -> dict | None:
    """Match zero-LLM compound human commands for instant execution."""
    raw = " ".join(str(query or "").strip().split())
    if not raw or len(raw) > 160:
        return None

    m = _OPEN_URL_RE.match(raw)
    if m:
        browser = _resolve_browser(m.group("browser"))
        url = _clean_url(m.group("target"))
        if browser and url:
            return {"kind": "open_url", "browser": browser, "url": url}

    m = _OPEN_SEARCH_RE.match(raw)
    if m:
        browser = _resolve_browser(m.group("browser"))
        q = m.group("query").strip()
        if browser and q:
            enc = urllib.parse.quote_plus(q)
            return {"kind": "open_url", "browser": browser, "url": f"https://www.google.com/search?q={enc}", "query": q}

    m = _BARE_SEARCH_RE.match(raw)
    if m:
        q = m.group("query").strip()
        if q:
            enc = urllib.parse.quote_plus(q)
            return {"kind": "open_url", "browser": "Google Chrome", "url": f"https://www.google.com/search?q={enc}", "query": q}

    m = _OPEN_AND_TYPE_RE.match(raw)
    if m:
        from . import noca

        app_raw = m.group("app").strip()
        payload = m.group("payload").strip()
        if app_raw and payload:
            resolved = noca.resolve_macos_app(app_raw, search_dirs=search_dirs)
            if not resolved and app_raw.lower() in _BROWSER_ALIASES:
                resolved = _BROWSER_ALIASES[app_raw.lower()]
            if resolved:
                app_key = resolved.lower()
                if any(b in app_key for b in _BLOCKED_SHELL_APPS):
                    return None
                if app_key == "calculator":
                    calc = normalize_calculator_keys(payload)
                    if calc:
                        if (
                            re.search(r"\b(?:calculate|compute|solve)\b", raw, re.I)
                            and any(op in calc for op in "+-*/")
                            and "=" not in calc
                        ):
                            calc += "="
                        return {"kind": "app_type", "app": "Calculator", "text": calc, "submit": False}
                    return None
                hk = _KNOWN_HOTKEYS.get(payload.lower())
                if hk is not None:
                    return {"kind": "app_hotkey", "app": resolved, "keys": list(hk)}
                return {"kind": "app_type", "app": resolved, "text": payload, "submit": False}

    low = raw.lower()
    if any(sep in low for sep in (" and ", " then ", ";", ",")):
        return None
    m = _EXACT_AX_CLICK_RE.match(raw)
    if m:
        target = " ".join(m.group("target").strip().split())
        t_low = target.lower()
        if not target or t_low in _DEICTIC_TARGETS or t_low.isdigit():
            return None
        if t_low.startswith("number "):
            return None
        return {"kind": "exact_ax_click", "target": target}

    return None
