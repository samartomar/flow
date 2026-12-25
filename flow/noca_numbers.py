"""Zero-LLM numbered-control overlay & non-clicking highlight helpers for NOCA.

Pure stdlib (zero new dependencies, zero network/urllib imports). Inspired by
Opensky's `numbers.js` Set-of-Mark Accessibility navigation and `point to`
coaching highlight mode.
"""

from __future__ import annotations

import difflib
import re

_POLITE_PREFIX_RE = re.compile(
    r"^(?:(?:hey|hi|ok|okay)\s+)?(?:noca|knocka|knox)?[\s,]*(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?",
    re.I,
)
_NUMBER_SHOW_PHRASES = frozenset({
    "show numbers",
    "show the numbers",
    "number controls",
    "show control numbers",
    "show badges",
    "labels on",
})
_NUMBER_HIDE_PHRASES = frozenset({
    "hide numbers",
    "hide the numbers",
    "clear numbers",
    "remove numbers",
    "close numbers",
    "labels off",
})
_CLICK_NUMBER_RE = re.compile(
    r"^(?:click|press|tap|pick|choose|select|hit)\s+(?:number\s+|#\s*)?(?P<val>[a-z0-9 -]+)$",
    re.I,
)
_POINT_RE = re.compile(
    r"^(?:point(?:\s+(?:to|at))?|highlight|show\s+me|where\s+is)\s+(?P<target>.+)$",
    re.I,
)
_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40,
}
_INTERACTIVE_ROLES = frozenset({
    "button", "checkbox", "radio", "tab", "menuitem", "menu_item", "link",
    "textfield", "text_field", "textarea", "text_area", "combobox", "combo_box",
    "popupbutton", "pop_up_button", "slider", "switch", "toggle", "togglebutton",
    "disclosuretriangle", "disclosure_triangle", "toolbarbutton", "toolbar_button",
    "cell", "dropdown", "searchfield", "search_field", "radiobutton", "radio_button",
    "hyperlink",
})
_CLICK_ACTIONS = frozenset({"press", "invoke", "click", "select", "toggle", "axpress"})


def _normalize(text: str) -> str:
    cleaned = re.sub(r"[.!?,;:]+$", "", " ".join(str(text or "").strip().split()))
    cleaned = _POLITE_PREFIX_RE.sub("", cleaned).strip()
    return " ".join(cleaned.lower().split())


def _parse_int_word(raw: str, *, max_value: int = 40) -> int | None:
    s = " ".join(str(raw or "").lower().replace("-", " ").split())
    if not s:
        return None
    if s.isdigit():
        val = int(s)
        return val if 1 <= val <= max_value else None
    if s in _ONES:
        val = _ONES[s]
        return val if 1 <= val <= max_value else None
    if s in _TENS:
        val = _TENS[s]
        return val if 1 <= val <= max_value else None
    parts = s.split()
    if len(parts) == 2 and parts[0] in _TENS and parts[1] in _ONES and _ONES[parts[1]] < 10:
        val = _TENS[parts[0]] + _ONES[parts[1]]
        return val if 1 <= val <= max_value else None
    return None


def parse_number_command(query: str, *, active: bool = False) -> dict | None:
    """Parse `'show numbers'`, `'hide numbers'`, or `'click 3'` (bare `'3'` when active)."""
    norm = _normalize(query)
    if not norm:
        return None
    if norm in _NUMBER_SHOW_PHRASES:
        return {"action": "show"}
    if norm in _NUMBER_HIDE_PHRASES:
        return {"action": "hide"}
    m = _CLICK_NUMBER_RE.match(norm)
    if m:
        val = _parse_int_word(m.group("val"))
        if val is not None:
            return {"action": "click", "number": val}
        return None
    if active:
        val = _parse_int_word(norm)
        if val is not None:
            return {"action": "click", "number": val}
    return None


def parse_point_command(query: str) -> str | None:
    """Parse non-clicking `'point to X'` / `'highlight X'` coaching requests."""
    raw = " ".join(str(query or "").strip().split())
    if not raw or len(raw) > 100:
        return None
    low_raw = raw.lower()
    if any(sep in low_raw for sep in (" and ", " then ", ";")):
        return None
    norm = _normalize(raw)
    m = _POINT_RE.match(norm)
    if not m:
        return None
    target = " ".join(m.group("target").strip().split())
    target = re.sub(r"^the\s+", "", target, flags=re.I)
    target = re.sub(r"\s+(?:button|icon|link|tab|field|control)$", "", target, flags=re.I)
    target = target.strip(" \"'?.!")
    if not target or len(target) > 60:
        return None
    return target


def _node_label(node: dict) -> str:
    for field in ("name", "description", "value", "text", "title"):
        raw = node.get(field)
        if isinstance(raw, dict) and raw.get("status") == "present":
            val = str(raw.get("value") or "").strip()
            if val:
                return val
        elif isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _node_rect(node: dict) -> list[float] | None:
    b = node.get("bounds")
    if not isinstance(b, dict):
        return None
    try:
        x, y, w, h = float(b["x"]), float(b["y"]), float(b["width"]), float(b["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return [x, y, w, h]


def _is_interactive_node(node: dict, name: str, actions: list[str]) -> bool:
    role = re.sub(r"[^a-z_]+", "", str(node.get("role") or "").lower())
    action_low = {str(a).lower() for a in actions}
    if action_low & _CLICK_ACTIONS:
        return True
    if role in _INTERACTIVE_ROLES:
        return True
    return bool(name and node.get("clickable") is True)


def layout_number_badges(outline: list[dict], *, limit: int = 36) -> list[dict]:
    """Lay out non-overlapping numbered badges beside interactive AX controls."""
    raw_items: list[dict] = []
    seen_rects: list[tuple[float, float, float, float]] = []
    for node in outline:
        if not isinstance(node, dict):
            continue
        ref = str(node.get("ref") or "").strip()
        rect = _node_rect(node)
        if not ref or rect is None:
            continue
        x, y, w, h = rect
        if w < 10 or h < 10:
            continue
        actions = [str(a) for a in (node.get("actions") or []) if a]
        name = _node_label(node)
        if not _is_interactive_node(node, name, actions):
            continue
        dup = False
        for sx, sy, sw, sh in seen_rects:
            if abs(x - sx) <= 8 and abs(y - sy) <= 8 and abs(w - sw) <= 8 and abs(h - sh) <= 8:
                dup = True
                break
        if dup:
            continue
        seen_rects.append((x, y, w, h))
        raw_items.append({
            "ref": ref,
            "role": str(node.get("role") or ""),
            "name": name,
            "actions": actions,
            "rect": [round(x, 1), round(y, 1), round(w, 1), round(h, 1)],
            "cx": round(x + w / 2.0, 1),
            "cy": round(y + h / 2.0, 1),
        })

    raw_items.sort(key=lambda it: (int(it["rect"][1] // 8), it["rect"][0]))
    placed_points: list[tuple[float, float]] = []
    badges: list[dict] = []
    badge_half = 13.0
    for item in raw_items:
        x, y, w, h = item["rect"]
        mid_y = y + h / 2.0
        mid_x = x + w / 2.0
        candidates = [
            (max(badge_half + 2, x - badge_half - 4), mid_y),
            (x + w + badge_half + 4, mid_y),
            (mid_x, y + h + badge_half + 3),
            (mid_x, max(badge_half + 2, y - badge_half - 3)),
            (x + badge_half, y + badge_half),
        ]
        chosen = candidates[-1]
        for px, py in candidates:
            if all(abs(px - ox) >= 30.0 or abs(py - oy) >= 28.0 for ox, oy in placed_points):
                chosen = (px, py)
                break
        placed_points.append(chosen)
        badges.append({
            "n": len(badges) + 1,
            "bx": round(chosen[0], 1),
            "by": round(chosen[1], 1),
            "cx": item["cx"],
            "cy": item["cy"],
            "rect": item["rect"],
            "ref": item["ref"],
            "role": item["role"],
            "name": item["name"],
            "actions": item["actions"],
        })
        if len(badges) >= limit:
            break
    return badges


def match_ax_control_by_name(outline: list[dict], target: str) -> dict | None:
    """Find the best matching AX node with valid bounds for non-clicking highlight."""
    goal = " ".join(re.findall(r"[a-z0-9]+", str(target or "").lower()))
    if not goal:
        return None
    goal_words = goal.split()
    best: tuple[float, dict] | None = None
    for node in outline:
        if not isinstance(node, dict):
            continue
        rect = _node_rect(node)
        if rect is None:
            continue
        label = _node_label(node)
        if not label:
            continue
        cand = " ".join(re.findall(r"[a-z0-9]+", label.lower()))
        if not cand:
            continue
        cand_words = set(cand.split())
        score = 0.0
        if cand == goal:
            score = 3.0
        elif all(w in cand_words for w in goal_words):
            # Prefer tighter matches when multiple nodes contain the target word.
            score = 2.0 + (len(goal_words) / max(len(cand_words), 1)) * 0.5
        else:
            ratio = difflib.SequenceMatcher(None, goal, cand).ratio()
            if ratio >= 0.78:
                score = ratio
        if score <= 0:
            continue
        x, y, w, h = rect
        role = str(node.get("role") or "").lower()
        if role in _INTERACTIVE_ROLES:
            score += 0.15
        info = {
            "ref": str(node.get("ref") or ""),
            "role": str(node.get("role") or ""),
            "name": label,
            "rect": [round(x, 1), round(y, 1), round(w, 1), round(h, 1)],
            "cx": round(x + w / 2.0, 1),
            "cy": round(y + h / 2.0, 1),
        }
        if best is None or score > best[0]:
            best = (score, info)
    return best[1] if best is not None else None
