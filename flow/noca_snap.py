"""Phonetic snapping for NOCA voice utterances using Flow's Double Metaphone.

Pure stdlib + `flow.phonetic.double_metaphone`. Fixes near-homophone dictation errors
for:
1. Leading wake-word artifacts ("Knox, open Notes" -> "open Notes"),
2. Short/leading NOCA control words ("stairs" -> "steer"), never inside prose payloads,
3. App-name slots after launch/switch verbs ("open face thyme" -> "open FaceTime").
"""

from __future__ import annotations

from collections.abc import Iterable
import difflib
import re

from .phonetic import double_metaphone

_WAKE_PREFIX_RE = re.compile(
    r"^(?:hey\s+)?(?:noca|noka|knocka|nocka|knox|no\s+ka|naka)[\s,.:;!?-]+(?P<rest>.+)$",
    re.I,
)
_CONTROL_TARGETS: tuple[str, ...] = ("steer", "stop", "resume", "continue", "approve", "deny")
_CONTROL_LEAD_SKIP = frozenset({"please", "ok", "okay", "hey"})
_PROSE_LEAD_VERBS = frozenset({"type", "write", "say", "tell", "reply", "respond", "dictate", "send"})

_APP_SLOT_RE = re.compile(
    r"^(?P<prefix>(?:please\s+)?(?:open|launch|start|switch to|bring up|show)\s+(?:the\s+)?)"
    r"(?P<slot>[a-z0-9][a-z0-9 .+-]{0,48}?)"
    r"(?P<suffix>(?:\s+app\b|\s+(?:and|then|to|for)\b.*|[.!?]*$))",
    re.I,
)
_GENERIC_APP_NOUNS = frozenset({
    "tab", "new tab", "link", "page", "file", "window", "document",
    "browser", "note", "new note", "email", "message", "settings", "home",
})
_DOMAIN_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$", re.I)
_WORD_RE = re.compile(r"[a-z0-9]+")


def _phonetic_match(a: str, b: str) -> bool:
    pa, aa = double_metaphone(a)
    pb, ab = double_metaphone(b)
    if not pa or not pb:
        return False
    return bool({pa, aa} & {pb, ab})


def _clean_word(word: str) -> str:
    return "".join(c for c in word.lower() if c.isalnum())


def _snap_control_word(token: str) -> str | None:
    cleaned = _clean_word(token)
    if not cleaned or cleaned in _CONTROL_TARGETS:
        return None
    best_target = ""
    best_score = 0.0
    tied = False
    for target in _CONTROL_TARGETS:
        stem = cleaned[:-1] if (len(cleaned) > 3 and cleaned.endswith("s") and not target.endswith("s")) else cleaned
        if not (_phonetic_match(cleaned, target) or _phonetic_match(stem, target)):
            continue
        ratio = max(
            difflib.SequenceMatcher(None, cleaned, target).ratio(),
            difflib.SequenceMatcher(None, stem, target).ratio(),
        )
        if ratio < 0.58:
            continue
        if ratio > best_score + 1e-6:
            best_score = ratio
            best_target = target
            tied = False
        elif abs(ratio - best_score) <= 1e-6:
            tied = True
    if not best_target or tied:
        return None
    return best_target


def _match_app_name(slot: str, app_names: list[str]) -> str | None:
    raw = " ".join(slot.strip().split())
    low = raw.lower()
    if not low or low in _GENERIC_APP_NOUNS or _DOMAIN_RE.match(raw):
        return None
    slot_compact = re.sub(r"[^a-z0-9]+", "", low)
    slot_tokens = _WORD_RE.findall(low)
    if not slot_tokens:
        return None

    for app in app_names:
        if app.lower() == low or re.sub(r"[^a-z0-9]+", "", app.lower()) == slot_compact:
            return None  # Already exact.

    best_app = ""
    best_score = 0.0
    tied = False
    for app in app_names:
        app_low = app.lower()
        app_compact = re.sub(r"[^a-z0-9]+", "", app_low)
        app_tokens = _WORD_RE.findall(app_low)
        if not app_tokens:
            continue
        ratio = difflib.SequenceMatcher(None, slot_compact, app_compact).ratio()
        all_phonetic = False
        if len(slot_tokens) == len(app_tokens):
            all_phonetic = all(_phonetic_match(st, at) for st, at in zip(slot_tokens, app_tokens))
        else:
            all_phonetic = _phonetic_match(slot_compact, app_compact)
        if all_phonetic and ratio >= 0.62:
            score = ratio + 0.15
        elif ratio >= 0.84 and slot_compact and app_compact and slot_compact[0] == app_compact[0]:
            score = ratio
        else:
            continue
        if score > best_score + 1e-6:
            best_score = score
            best_app = app
            tied = False
        elif abs(score - best_score) <= 1e-6:
            tied = True
    if not best_app or tied:
        return None
    return best_app


def snap_noca_utterance(
    text: str,
    *,
    kind: str = "task",
    app_names: Iterable[str] = (),
    window_titles: Iterable[str] = (),
) -> tuple[str, list[dict]]:
    """Snap near-homophone wake words, control words, and app names safely."""
    current = " ".join(str(text or "").strip().split())
    if not current:
        return "", []
    replacements: list[dict] = []

    # 1. Strip leading phonetic variants of the wake word when more words follow.
    wm = _WAKE_PREFIX_RE.match(current)
    if wm:
        rest = wm.group("rest").strip()
        if rest:
            replacements.append({"from": current[: wm.start("rest")].strip(), "to": "", "kind": "wake"})
            current = rest

    # 2. Control-word snapping only for approval/steer captures or short/leading commands.
    words = current.split()
    first_clean = _clean_word(words[0]) if words else ""
    if words and first_clean not in _PROSE_LEAD_VERBS and (
        kind in ("approval", "steer") or len(words) <= 3
    ):
        idx = 0
        if len(words) > 1 and first_clean in _CONTROL_LEAD_SKIP:
            idx = 1
        snapped = _snap_control_word(words[idx])
        if snapped:
            orig_tok = words[idx]
            trailing_punct = ""
            while orig_tok and not orig_tok[-1].isalnum():
                trailing_punct = orig_tok[-1] + trailing_punct
                orig_tok = orig_tok[:-1]
            replacements.append({"from": orig_tok, "to": snapped, "kind": "control"})
            words[idx] = snapped + trailing_punct
            current = " ".join(words)

    # 3. App-name slot snapping strictly after launch/switch verbs.
    names = [str(n).strip() for n in app_names if str(n).strip()]
    if names and kind == "task" and first_clean not in _PROSE_LEAD_VERBS:
        am = _APP_SLOT_RE.match(current)
        if am:
            slot = am.group("slot")
            candidate = _match_app_name(slot, names)
            if candidate:
                replacements.append({"from": slot.strip(), "to": candidate, "kind": "app"})
                current = f"{am.group('prefix')}{candidate}{am.group('suffix')}"

    return current, replacements
