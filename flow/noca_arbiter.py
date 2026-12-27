"""Pure-stdlib task arbiter, target yield policy, and undo journal for NOCA.

Zero external dependencies and zero network imports (`urllib`, `http.client`, `socket`).
"""

from __future__ import annotations

import re
import threading

STOP = 100
USER_INPUT = 50
PAUSE_BTN = 40
STEER = 30
VOICE_SOFT = 20

_SIGNAL_PRIORITIES: dict[str, int] = {
    "stop": STOP,
    "user_input": USER_INPUT,
    "pause_btn": PAUSE_BTN,
    "pause": PAUSE_BTN,
    "steer": STEER,
    "voice_soft": VOICE_SOFT,
}

_FILLER_RE = re.compile(r"[^a-z0-9']+")
_FILLER_TOKENS = frozenset({"um", "uh", "hmm", "hm", "ah", "er", "erm", "mm", "mmm", "uhhuh", "mhm"})


def _clean_utterance(text: str | None) -> str:
    return str(text or "").strip()


def _is_filler_utterance(text: str) -> bool:
    cleaned = _FILLER_RE.sub(" ", text.lower()).strip()
    if not cleaned:
        return True
    tokens = cleaned.split()
    return all(tok in _FILLER_TOKENS for tok in tokens)


class TargetYieldPolicy:
    """Tracks consecutive passive yields outside the target window with bounded backoff."""

    BACKOFF_SCHEDULE: tuple[float, ...] = (3.0, 6.0, 12.0)

    def __init__(self) -> None:
        self._consecutive_yields = 0

    @property
    def consecutive_yields(self) -> int:
        return self._consecutive_yields

    def record_yield(self, in_target_app: bool) -> float | None:
        """Return auto-resume backoff delay in seconds, or None when manual resume is required."""
        if in_target_app:
            return None
        self._consecutive_yields += 1
        if self._consecutive_yields > len(self.BACKOFF_SCHEDULE):
            return None
        return self.BACKOFF_SCHEDULE[self._consecutive_yields - 1]

    def reset(self) -> None:
        self._consecutive_yields = 0


class TaskArbiter:
    """Thread-safe priority coordinator for voice holds, takeovers, stops, and steers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._voice_soft_held = False
        self._pending: tuple[int, str, str] | None = None
        self._yield_policy = TargetYieldPolicy()

    def hold_voice_soft(self) -> None:
        with self._lock:
            self._voice_soft_held = True

    def release_voice_soft(
        self,
        transcript: str | None = None,
        *,
        is_stop_fn=None,
        is_pause_fn=None,
    ) -> str:
        """Release a soft voice hold and classify the transcript.

        Returns one of ``"resume"``, ``"stop"``, ``"pause"``, or ``"steer"``.
        Empty and filler utterances return ``"resume"`` without resetting state.
        """
        raw = _clean_utterance(transcript)
        with self._lock:
            self._voice_soft_held = False
        if not raw or _is_filler_utterance(raw):
            return "resume"
        if callable(is_stop_fn) and bool(is_stop_fn(raw)):
            self.signal("stop", raw)
            return "stop"
        if callable(is_pause_fn) and bool(is_pause_fn(raw)):
            self.signal("pause_btn", raw)
            return "pause"
        self.signal("steer", raw)
        return "steer"

    def signal(self, kind: str, payload: str = "") -> None:
        key = str(kind or "").strip().lower()
        prio = _SIGNAL_PRIORITIES.get(key, VOICE_SOFT)
        with self._lock:
            if self._pending is None or prio >= self._pending[0]:
                self._pending = (prio, key, str(payload or ""))

    def should_pause_next_step(self) -> bool:
        with self._lock:
            return self._voice_soft_held or self._pending is not None

    def pop_pending(self) -> tuple[str, str] | None:
        with self._lock:
            if self._pending is None:
                return None
            _prio, kind, payload = self._pending
            self._pending = None
            return (kind, payload)

    def record_takeover(self, in_target_app: bool) -> float | None:
        with self._lock:
            return self._yield_policy.record_yield(in_target_app)

    def reset_yield(self) -> None:
        with self._lock:
            self._yield_policy.reset()

    def clear(self) -> None:
        with self._lock:
            self._voice_soft_held = False
            self._pending = None
            self._yield_policy.reset()


class ActionUndoJournal:
    """Thread-safe bounded LIFO journal for deterministic non-secret undo steps."""

    def __init__(self, *, max_entries: int = 25) -> None:
        self._max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._entries: list[dict] = []

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def _append_locked(self, entry: dict) -> None:
        self._entries.append(entry)
        if len(self._entries) > self._max_entries:
            del self._entries[: len(self._entries) - self._max_entries]

    def record_field_edit(
        self,
        app: str,
        root_id: str,
        ref: str,
        before_text: str,
        after_text: str,
        *,
        is_secret: bool = False,
    ) -> None:
        if is_secret:
            return
        with self._lock:
            self._append_locked({
                "kind": "field_edit",
                "app": str(app or ""),
                "root_id": str(root_id or ""),
                "ref": str(ref or ""),
                "before_text": str(before_text or ""),
                "after_text": str(after_text or ""),
            })

    def record_app_switch(self, from_app: str, to_app: str) -> None:
        with self._lock:
            self._append_locked({
                "kind": "app_switch",
                "from_app": str(from_app or ""),
                "to_app": str(to_app or ""),
            })

    def peek(self) -> dict | None:
        with self._lock:
            return dict(self._entries[-1]) if self._entries else None

    def pop(self) -> dict | None:
        with self._lock:
            return dict(self._entries.pop()) if self._entries else None

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def build_undo_step(self, current_text: str | None = None) -> dict | None:
        """Build a safe undo descriptor for the top journal entry without clobbering user edits."""
        entry = self.peek()
        if entry is None:
            return None
        kind = entry.get("kind")
        if kind == "field_edit":
            if current_text != entry.get("after_text"):
                return None
            return {
                "kind": "field_restore",
                "app": entry["app"],
                "root_id": entry["root_id"],
                "ref": entry["ref"],
                "text": entry["before_text"],
            }
        if kind == "app_switch":
            return {
                "kind": "app_restore",
                "app": entry["from_app"],
            }
        return None
