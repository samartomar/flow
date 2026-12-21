"""The landing checks shared by the pill and the Flow window (R9/R16)."""

from __future__ import annotations

import re

NOT_PASTED = "not_pasted"
SECURE_INPUT = "secure_input"
_CODES = {NOT_PASTED, SECURE_INPUT}

# Strip NUL, ESC (prevents bracketed-paste breakout and OSC 52), C1 CSI, DEL,
# and other C0 control characters while preserving tab (\t), LF (\n), and CR (\r).
_UNSAFE_CONTROLS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x9b]")

WEB_TERMINAL_TITLE_RE = re.compile(
    r"\b(codespaces|cloud shell|jupyterlab|ttyd|webminal|wetty|gotty|proxmox.*console|xterm\.js)\b",
    re.IGNORECASE,
)

_UNBRACKETED_SHELL_TITLE_RE = re.compile(
    r"(?:^|[\s\-:\\/|>])(?:command prompt|cmd(?:\.exe)?|python(?:\.exe)?(?:\s+[\d.]+)?|ipython|node(?:\.exe|\.js)?|irb|sqlite3?)(?:$|[\s\-:\\/|<(])"
    r"|\b(?:sh|dash|cmd|python[0-9.]*|node|sqlite3|irb|lua|psql|mysql|cu|telnet)\b",
    re.IGNORECASE,
)
_BASH_RE = re.compile(r"\bbash\b", re.IGNORECASE)
_BRACKETED_SHELL_RE = re.compile(r"\b(?:zsh|fish)\b", re.IGNORECASE)


def strip_unsafe_controls(text: str) -> str:
    """Remove unsafe terminal/control characters while preserving tab, LF, and CR."""
    if not text:
        return text
    return _UNSAFE_CONTROLS_RE.sub("", text)


def is_web_terminal_title(title: str) -> bool:
    """Return True when a browser window title indicates a web terminal."""
    return bool(title) and bool(WEB_TERMINAL_TITLE_RE.search(title))


def is_unbracketed_shell_title(title: str, *, include_bash: bool = False) -> bool:
    """Return True when a terminal window title indicates an unbracketed shell/REPL."""
    if not title:
        return False
    if _UNBRACKETED_SHELL_TITLE_RE.search(title):
        return True
    if include_bash and _BASH_RE.search(title) and not _BRACKETED_SHELL_RE.search(title):
        return True
    return False


def check(probe, target=None) -> str:
    """Return a provable target refusal, or "" when the OS cannot tell.

    A probe answers a failure code, False for a known non-editable target,
    True for an editable one, or None when its evidence is inconclusive.
    Exceptions are inconclusive too: landing checks must never strand words
    merely because an accessibility probe failed.
    """
    if not callable(probe):
        return ""
    try:
        answer = probe(target)
    except Exception:
        return ""
    if answer is False:
        return NOT_PASTED
    if answer is True or answer is None:
        return ""
    return answer if isinstance(answer, str) and answer in _CODES else ""
