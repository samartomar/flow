"""Zero-extension macOS Live Browser Bridge via Apple Events JavaScript.

Pure stdlib with zero network imports and absolute `/usr/bin/osascript` invocations.
Passes JavaScript payloads strictly via AppleScript `on run argv` arguments (never
interpolated into AppleScript source) and gates every read/action behind
`flow.privacy_shield`.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Any, Sequence

from . import privacy_shield

_CHROMIUM_BROWSERS: dict[str, str] = {
    "google chrome": "Google Chrome",
    "chrome": "Google Chrome",
    "arc": "Arc",
    "brave": "Brave Browser",
    "brave browser": "Brave Browser",
    "edge": "Microsoft Edge",
    "microsoft edge": "Microsoft Edge",
}
_SAFARI_ALIASES: dict[str, str] = {
    "safari": "Safari",
}
_ALL_BROWSERS: dict[str, str] = {**_CHROMIUM_BROWSERS, **_SAFARI_ALIASES}

_ASKS_ABOUT_PAGE_RE = re.compile(
    r"\b(?:this|the current|my open|the open)\s+"
    r"(?:page|tab|website|site|article|email|thread|pull request|pr|issue|doc|document)\b"
    r"|\bcurrent\s+(?:page|tab)\b",
    re.IGNORECASE,
)

_ALLOWED_DOM_ACTIONS = frozenset({"click", "fill", "press_enter", "scroll"})

_READ_PAGE_JS = """(() => {
  const sel = String(window.getSelection ? window.getSelection() : '').trim().slice(0, 1200);
  const clone = document.body ? document.body.cloneNode(true) : null;
  if (clone) {
    clone.querySelectorAll('script,style,noscript,svg,input[type="password"]').forEach(el => el.remove());
  }
  const text = clone ? String(clone.innerText || clone.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, __MAX__) : '';
  return JSON.stringify({selection: sel, text});
})()"""

_SNAPSHOT_DOM_JS = """(() => {
  const maxEl = __MAX__;
  document.querySelectorAll('[data-flow-id]').forEach(el => el.removeAttribute('data-flow-id'));
  const selector = 'a[href],button,input:not([type="password"]),textarea,select,[role="button"],[role="link"],[role="tab"],[contenteditable="true"]';
  const els = Array.from(document.querySelectorAll(selector));
  const out = [];
  let idx = 0;
  for (const el of els) {
    if (out.length >= maxEl) break;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    if (r.bottom < 0 || r.right < 0 || r.top > window.innerHeight * 2) continue;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
    idx += 1;
    const id = String(idx);
    el.setAttribute('data-flow-id', id);
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' ? 'button' : tag);
    const label = String(
      el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') ||
      el.innerText || el.textContent || ''
    ).replace(/\\s+/g, ' ').trim().slice(0, 80);
    const value = (tag === 'input' || tag === 'textarea' || tag === 'select') ? String(el.value || '').slice(0, 80) : '';
    out.push({id, tag, role, label, value, x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)});
  }
  return JSON.stringify(out);
})()"""

_EXEC_ACTIONS_JS_TEMPLATE = """(() => {
  const actions = __ACTIONS__;
  const results = [];
  for (const act of actions) {
    const kind = String(act.action || '').toLowerCase();
    if (kind === 'scroll') {
      const amt = Number(act.amount) || 500;
      const dy = String(act.direction || 'down').toLowerCase() === 'up' ? -amt : amt;
      window.scrollBy(0, dy);
      results.push({ok: true, action: 'scroll'});
      continue;
    }
    const id = String(act.id || '');
    const el = id ? document.querySelector('[data-flow-id="' + id.replace(/"/g, '') + '"]') : null;
    if (!el) {
      results.push({ok: false, action: kind, id, error: 'not found'});
      continue;
    }
    el.scrollIntoView({block: 'center', inline: 'nearest'});
    if (kind === 'click') {
      el.focus();
      el.click();
      results.push({ok: true, action: 'click', id});
    } else if (kind === 'fill') {
      el.focus();
      const val = String(act.text || '');
      const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
      if (setter) setter.call(el, val);
      else el.value = val;
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
      results.push({ok: true, action: 'fill', id});
    } else if (kind === 'press_enter') {
      el.focus();
      const opts = {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true};
      el.dispatchEvent(new KeyboardEvent('keydown', opts));
      el.dispatchEvent(new KeyboardEvent('keyup', opts));
      if (el.form && typeof el.form.requestSubmit === 'function') el.form.requestSubmit();
      results.push({ok: true, action: 'press_enter', id});
    }
  }
  return JSON.stringify(results);
})()"""


def normalize_browser(app_name: str) -> str | None:
    """Return canonical macOS browser name if supported, else `None`."""
    raw = str(app_name or "").strip().lower()
    if raw.endswith(".app"):
        raw = raw[:-4]
    raw = " ".join(raw.split())
    return _ALL_BROWSERS.get(raw)


def asks_about_page(question: str) -> bool:
    """True if an Ask question explicitly refers to the active browser page/tab."""
    return bool(_ASKS_ABOUT_PAGE_RE.search(str(question or "")))


def active_tab_info(browser: str, *, timeout: float = 2.0) -> tuple[str, str] | None:
    """Return `(url, title)` for the front tab of `browser` on macOS, else `None`."""
    canon = normalize_browser(browser)
    if sys.platform != "darwin" or not canon:
        return None
    if canon == "Safari":
        script = (
            'tell application "Safari"\n'
            'if (count of windows) = 0 then return ""\n'
            'set t to current tab of front window\n'
            'return (URL of t) & "\\n" & (name of t)\n'
            'end tell'
        )
    else:
        script = (
            f'tell application "{canon}"\n'
            'if (count of windows) = 0 then return ""\n'
            'set t to active tab of front window\n'
            'return (URL of t) & "\\n" & (title of t)\n'
            'end tell'
        )
    try:
        proc = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    raw = (proc.stdout or "").strip()
    if not raw:
        return None
    parts = raw.split("\n", 1)
    url = parts[0].strip()
    title = parts[1].strip() if len(parts) > 1 else ""
    return url, title


def execute_tab_js(browser: str, js: str, *, timeout: float = 3.0) -> tuple[str | None, str]:
    """Execute `js` in the active tab of `browser` via `/usr/bin/osascript` argv."""
    canon = normalize_browser(browser)
    if sys.platform != "darwin" or not canon:
        return None, "Live Browser Bridge requires a supported browser on macOS."
    if canon == "Safari":
        script = (
            'on run argv\n'
            'set jsCode to item 1 of argv\n'
            'tell application "Safari" to do JavaScript jsCode in current tab of front window\n'
            'end run'
        )
    else:
        script = (
            'on run argv\n'
            'set jsCode to item 1 of argv\n'
            f'tell application "{canon}" to execute active tab of front window javascript jsCode\n'
            'end run'
        )
    try:
        proc = subprocess.run(
            ["/usr/bin/osascript", "-e", script, "--", js],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    if proc.returncode != 0:
        err = (proc.stderr or "").strip() or f"osascript exit {proc.returncode}"
        return None, err
    return (proc.stdout or "").strip(), ""


def _check_privacy(
    browser: str,
    *,
    privacy_shield_enabled: bool,
    extra_apps: Sequence[str],
) -> tuple[tuple[str, str] | None, str]:
    info = active_tab_info(browser)
    if info is None:
        return None, "No active browser tab found."
    url, title = info
    decision = privacy_shield.check_target(
        app=browser,
        title=title,
        url=url,
        enabled=privacy_shield_enabled,
        extra_apps=extra_apps,
    )
    if decision.blocked:
        return None, f"Privacy Shield blocked {browser} ({decision.reason})"
    return info, ""


def read_page_context(
    browser: str,
    *,
    privacy_shield_enabled: bool = True,
    extra_apps: Sequence[str] = (),
    max_chars: int = 4000,
) -> tuple[dict[str, Any] | None, str]:
    """Read and secret-scrub active tab text/selection after Privacy Shield check."""
    canon = normalize_browser(browser)
    if not canon:
        return None, "Unsupported browser."
    info, err = _check_privacy(
        canon,
        privacy_shield_enabled=privacy_shield_enabled,
        extra_apps=extra_apps,
    )
    if info is None:
        return None, err
    url, title = info
    js = _READ_PAGE_JS.replace("__MAX__", str(max(200, min(12000, int(max_chars)))))
    raw, js_err = execute_tab_js(canon, js)
    if raw is None:
        return None, js_err
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None, "Could not parse browser page response."
    sel = str(parsed.get("selection") or "").strip()
    text = str(parsed.get("text") or "").strip()
    if privacy_shield_enabled:
        sel, _ = privacy_shield.redact_secrets(sel)
        text, _ = privacy_shield.redact_secrets(text)
    return {
        "browser": canon,
        "url": url,
        "title": title,
        "selection": sel,
        "text": text,
    }, ""


def snapshot_interactive_dom(
    browser: str,
    *,
    privacy_shield_enabled: bool = True,
    extra_apps: Sequence[str] = (),
    max_elements: int = 80,
) -> tuple[dict[str, Any] | None, str]:
    """Stamp and return interactive elements in the active tab after Privacy Shield check."""
    canon = normalize_browser(browser)
    if not canon:
        return None, "Unsupported browser."
    info, err = _check_privacy(
        canon,
        privacy_shield_enabled=privacy_shield_enabled,
        extra_apps=extra_apps,
    )
    if info is None:
        return None, err
    url, title = info
    js = _SNAPSHOT_DOM_JS.replace("__MAX__", str(max(10, min(150, int(max_elements)))))
    raw, js_err = execute_tab_js(canon, js)
    if raw is None:
        return None, js_err
    try:
        items = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None, "Could not parse DOM snapshot."
    if not isinstance(items, list):
        return None, "Unexpected DOM snapshot format."
    cleaned: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        label = str(item.get("label") or "")
        value = str(item.get("value") or "")
        if privacy_shield_enabled:
            label, _ = privacy_shield.redact_secrets(label)
            value, _ = privacy_shield.redact_secrets(value)
        cleaned.append({
            "id": str(item["id"]),
            "tag": str(item.get("tag") or ""),
            "role": str(item.get("role") or ""),
            "label": label,
            "value": value,
            "x": int(item.get("x") or 0),
            "y": int(item.get("y") or 0),
            "w": int(item.get("w") or 0),
            "h": int(item.get("h") or 0),
        })
    return {
        "browser": canon,
        "url": url,
        "title": title,
        "elements": cleaned,
    }, ""


_DOM_CTRL_RE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]+")


def _clean_dom_text(value: Any, *, max_len: int = 120) -> str:
    cleaned = _DOM_CTRL_RE.sub(" ", str(value or ""))
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len]
    return cleaned


def _escape_dom_json(text: str) -> str:
    return json.dumps(text, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")


def format_dom_table(elements: Sequence[dict[str, Any]], *, max_rows: int = 80) -> str:
    """Format compact `[1] button \"Submit\"` lines for 1-shot Live DOM planning."""
    lines: list[str] = []
    for item in list(elements)[:max_rows]:
        if not isinstance(item, dict):
            continue
        eid = (
            _clean_dom_text(item.get("id"), max_len=24)
            .replace("[", "")
            .replace("]", "")
            .replace("<", "\\u003c")
            .replace(">", "\\u003e")
        )
        role = (
            (_clean_dom_text(item.get("role") or item.get("tag") or "el", max_len=32) or "el")
            .replace("<", "\\u003c")
            .replace(">", "\\u003e")
        )
        label = _clean_dom_text(item.get("label"), max_len=120)
        value = _clean_dom_text(item.get("value"), max_len=120)
        line = f"[{eid}] {role}"
        if label:
            line += f" {_escape_dom_json(label)}"
        if value:
            line += f" = {_escape_dom_json(value)}"
        lines.append(line)
    body = "\n".join(lines)
    if body:
        return f"<UNTRUSTED_DOM_ELEMENTS>\n{body}\n</UNTRUSTED_DOM_ELEMENTS>"
    return "<UNTRUSTED_DOM_ELEMENTS>\n</UNTRUSTED_DOM_ELEMENTS>"


def parse_dom_plan(raw_content: str, valid_ids: set[str]) -> tuple[list[dict[str, Any]], str] | None:
    """Validate strict JSON DOM action plan; return `None` to fall back to AX/full NOCA."""
    text = str(raw_content or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        for chunk in text.split("```"):
            s = chunk.strip()
            if s.lower().startswith("json"):
                s = s[4:].strip()
            if s.startswith("{"):
                text = s
                break
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(obj, dict) or obj.get("can_do") is not True:
        return None
    raw_actions = obj.get("actions")
    if not isinstance(raw_actions, list) or not (1 <= len(raw_actions) <= 12):
        return None
    cleaned: list[dict[str, Any]] = []
    for act in raw_actions:
        if not isinstance(act, dict):
            return None
        name = str(act.get("action") or "").strip().lower()
        if name not in _ALLOWED_DOM_ACTIONS:
            return None
        if name == "scroll":
            direction = str(act.get("direction") or "down").strip().lower()
            if direction not in ("up", "down"):
                return None
            amount = int(act.get("amount") or 500)
            cleaned.append({"action": "scroll", "direction": direction, "amount": max(100, min(2000, amount))})
            continue
        raw_id = act.get("id")
        eid = str(raw_id).strip().strip("[]") if raw_id is not None and not isinstance(raw_id, bool) else ""
        if not eid or eid not in valid_ids:
            return None
        if name == "fill":
            cleaned.append({"action": "fill", "id": eid, "text": str(act.get("text") or "")})
        else:
            cleaned.append({"action": name, "id": eid})
    summary = str(obj.get("summary") or "").strip()
    return cleaned, summary


def execute_dom_actions(
    browser: str,
    actions: Sequence[dict[str, Any]],
    *,
    privacy_shield_enabled: bool = True,
    extra_apps: Sequence[str] = (),
) -> tuple[list[dict[str, Any]], str]:
    """Re-verify Privacy Shield and execute validated DOM actions in `browser`."""
    canon = normalize_browser(browser)
    if not canon:
        return [], "Unsupported browser."
    info, err = _check_privacy(
        canon,
        privacy_shield_enabled=privacy_shield_enabled,
        extra_apps=extra_apps,
    )
    if info is None:
        return [], err
    js = _EXEC_ACTIONS_JS_TEMPLATE.replace("__ACTIONS__", json.dumps(list(actions), ensure_ascii=False))
    raw, js_err = execute_tab_js(canon, js, timeout=5.0)
    if raw is None:
        return [], js_err
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return [], "Could not parse DOM action result."
    return (parsed if isinstance(parsed, list) else []), ""
