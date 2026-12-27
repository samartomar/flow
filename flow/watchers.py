"""Lightweight zero-LLM screen/window watchers with Privacy Shield enforcement.

Pure stdlib with zero network imports. Polls only window titles / AX text hashes at a
gentle interval (default 5s) and notifies once when the target state flips.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
import uuid
from typing import Callable

_CLEAR_RE = re.compile(
    r"^(?:stop watching|cancel watch(?:ers?)?|clear watch(?:ers?)?|stop all watch(?:ers?)?)[.!?]*$",
    re.IGNORECASE,
)
_LIST_RE = re.compile(
    r"^(?:what are you watching|list watch(?:ers?)?|active watch(?:ers?)?)[.!?]*$",
    re.IGNORECASE,
)
_NOTIFY_RE = re.compile(
    r"^(?:tell me|let me know|notify me|alert me)\s+when\s+(?P<cond>.+?)[.!?]*$",
    re.IGNORECASE,
)
_WATCH_APP_RE = re.compile(
    r"^watch\s+(?P<target>this window|the\s+window|my\s+screen|[a-z0-9][a-z0-9 ._-]{0,40}?)(?:\s+for\s+(?P<cond>.+?))?[.!?]*$",
    re.IGNORECASE,
)

_COMPLETION_WORDS: tuple[str, ...] = (
    "done",
    "finish",
    "finished",
    "complete",
    "completed",
    "pass",
    "passed",
    "passing",
    "green",
    "ready",
    "succeed",
    "succeeded",
    "success",
    "fail",
    "failed",
    "error",
    "merged",
    "deployed",
    "built",
)

_PROGRESS_WORDS: tuple[str, ...] = (
    "running",
    "building",
    "compiling",
    "pending",
    "in progress",
    "downloading",
    "uploading",
    "loading",
    "testing",
    "queued",
)


def parse_watch_command(query: str) -> dict | None:
    """Parse a spoken watcher command (`add`, `list`, `clear`) or return `None`."""
    raw = " ".join(str(query or "").strip().split())
    if not raw or len(raw) > 200:
        return None
    if _CLEAR_RE.match(raw):
        return {"action": "clear"}
    if _LIST_RE.match(raw):
        return {"action": "list"}
    m = _NOTIFY_RE.match(raw)
    if m:
        cond = m.group("cond").strip()
        if cond:
            return {"action": "add", "target_app": "", "condition": cond, "raw": raw}
    m = _WATCH_APP_RE.match(raw)
    if m:
        tgt = m.group("target").strip()
        cond = (m.group("cond") or "change").strip()
        app_hint = "" if tgt.lower() in ("this window", "the window", "my screen") else tgt
        return {"action": "add", "target_app": app_hint, "condition": cond, "raw": raw}
    return None


def _hash_state(title: str, text: str) -> str:
    payload = f"{title.strip()}\n{text.strip()}".encode("utf-8", errors="replace")
    return hashlib.sha256(payload).hexdigest()


def _wanted_keywords(condition: str) -> list[str]:
    low = str(condition or "").lower()
    if not low or low in ("change", "changes", "it changes", "anything changes"):
        return []
    hits = [w for w in _COMPLETION_WORDS if re.search(rf"\b{re.escape(w)}\b", low)]
    if "finish" in low or "done" in low or "complete" in low:
        for extra in ("done", "finished", "complete", "completed", "succeeded", "passed", "ready"):
            if extra not in hits:
                hits.append(extra)
    return hits


def _present_words(words: tuple[str, ...] | list[str], haystack: str) -> set[str]:
    low = haystack.lower()
    found: set[str] = set()
    for w in words:
        if " " in w:
            if w in low:
                found.add(w)
        elif re.search(rf"\b{re.escape(w)}\b", low):
            found.add(w)
    return found


class ScreenWatcherManager:
    """Thread-safe manager for zero-LLM background window state watchers."""

    def __init__(
        self,
        *,
        probe_fn: Callable[[str, str], tuple[str, str] | None] | None = None,
        on_trigger: Callable[[dict, str], None] | None = None,
        privacy_check_fn: Callable[[str, str], bool] | None = None,
        window_meta_fn: Callable[[str, str], tuple[str, str] | None] | None = None,
        poll_interval: float = 5.0,
        max_watchers: int = 5,
        max_age_sec: float = 1800.0,
    ) -> None:
        self._probe_fn = probe_fn
        self._on_trigger = on_trigger
        self._privacy_check_fn = privacy_check_fn
        self._window_meta_fn = window_meta_fn
        self._poll_interval = max(0.2, float(poll_interval))
        self._max_watchers = max(1, int(max_watchers))
        self._max_age_sec = max(10.0, float(max_age_sec))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._watchers: dict[str, dict] = {}
        self._thread: threading.Thread | None = None

    def _is_blocked(self, app_name: str, title: str) -> bool:
        if not callable(self._privacy_check_fn):
            return False
        try:
            return bool(self._privacy_check_fn(app_name, title))
        except Exception:
            return True

    def add(
        self,
        *,
        label: str,
        root_id: str,
        app_name: str,
        condition: str,
        baseline_title: str = "",
        baseline_text: str = "",
    ) -> dict:
        if self._is_blocked(app_name, baseline_title):
            raise ValueError(f"Privacy Shield blocked watching {app_name or 'this window'}.")
        if callable(self._window_meta_fn):
            try:
                meta = self._window_meta_fn(str(root_id or ""), str(app_name or ""))
            except Exception:
                meta = None
            if meta is not None:
                cur_app, cur_title = meta
                if self._is_blocked(cur_app or app_name, cur_title):
                    raise ValueError(f"Privacy Shield blocked watching {cur_app or app_name or 'this window'}.")
        combined = f"{baseline_title}\n{baseline_text}"
        entry = {
            "id": uuid.uuid4().hex[:8],
            "label": str(label or condition or app_name or "Window").strip()[:120],
            "root_id": str(root_id or ""),
            "app_name": str(app_name or ""),
            "baseline_title": str(baseline_title or ""),
            "condition": str(condition or "change").strip()[:120],
            "baseline_hash": _hash_state(baseline_title, baseline_text),
            "baseline_progress": sorted(_present_words(_PROGRESS_WORDS, combined)),
            "wanted_keywords": _wanted_keywords(condition),
            "created_at": time.monotonic(),
        }
        with self._lock:
            if len(self._watchers) >= self._max_watchers:
                oldest = min(self._watchers.values(), key=lambda w: w["created_at"])
                self._watchers.pop(oldest["id"], None)
            self._watchers[entry["id"]] = entry
            self._ensure_thread()
        return self._public(entry)

    def _public(self, entry: dict) -> dict:
        return {
            "id": entry["id"],
            "label": entry["label"],
            "app_name": entry["app_name"],
            "condition": entry["condition"],
        }

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [self._public(w) for w in self._watchers.values()]

    def remove(self, watcher_id: str) -> bool:
        with self._lock:
            return self._watchers.pop(str(watcher_id or ""), None) is not None

    def clear(self) -> int:
        with self._lock:
            count = len(self._watchers)
            self._watchers.clear()
            return count

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._watchers.clear()

    def _ensure_thread(self) -> None:
        if self._probe_fn is None:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="flow-watchers")
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            with self._lock:
                if not self._watchers:
                    return
            self.check_once()

    def _condition_met(self, entry: dict, title: str, text: str) -> str | None:
        digest = _hash_state(title, text)
        if digest == entry["baseline_hash"]:
            return None
        wanted: list[str] = entry["wanted_keywords"]
        combined = f"{title}\n{text}"
        if not wanted:
            return f"{entry['app_name'] or 'Window'} updated."
        newly_present = _present_words(wanted, combined)
        if newly_present:
            # Prefer specific words when matched.
            word = sorted(newly_present)[0]
            return f"{entry['app_name'] or 'Window'} is now {word}."
        base_prog = set(entry["baseline_progress"])
        if base_prog:
            cur_prog = _present_words(sorted(base_prog), combined)
            cleared = base_prog - cur_prog
            if cleared:
                return f"{entry['app_name'] or 'Window'} finished ({sorted(cleared)[0]} cleared)."
        return None

    def check_once(self) -> list[tuple[dict, str]]:
        """Run one synchronous poll across active watchers; return triggered `(watcher, msg)`."""
        if not callable(self._probe_fn):
            return []
        now = time.monotonic()
        with self._lock:
            items = list(self._watchers.values())
        triggered: list[tuple[dict, str]] = []
        for entry in items:
            if now - entry["created_at"] >= self._max_age_sec:
                with self._lock:
                    self._watchers.pop(entry["id"], None)
                continue
            if self._is_blocked(entry["app_name"], entry.get("baseline_title", "")):
                continue
            if callable(self._window_meta_fn):
                try:
                    meta = self._window_meta_fn(entry["root_id"], entry["app_name"])
                except Exception:
                    continue
                if meta is not None:
                    cur_app, cur_title = meta
                    if self._is_blocked(cur_app or entry["app_name"], cur_title):
                        continue
            try:
                sample = self._probe_fn(entry["root_id"], entry["app_name"])
            except Exception:
                continue
            if sample is None:
                continue
            title, text = sample
            if self._is_blocked(entry["app_name"], title):
                continue
            msg = self._condition_met(entry, title, text)
            if msg:
                with self._lock:
                    self._watchers.pop(entry["id"], None)
                pub = self._public(entry)
                triggered.append((pub, msg))
                if callable(self._on_trigger):
                    try:
                        self._on_trigger(pub, msg)
                    except Exception:
                        pass
        return triggered
