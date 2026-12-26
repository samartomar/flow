"""History service behind Home's public API router."""

from __future__ import annotations

import base64
import io
import re
import time
import wave

from ... import SAMPLE_RATE, stats
from ...clean import TOKEN_LOGPROB_MIN, WORD_CONF_MIN
from ...exports import save_download
from ...history import (
    ASKED,
    DAYS as HISTORY_DAYS,
    DICTATED,
    DICTATION,
    HANDED,
    KEEP,
    OFF,
    REFINED,
    SET_ASIDE,
    NullHistory,
    answers_by_question,
    matches,
)
from ...session import RECENT_ANSWERED, RECENT_ASKED
from ..api import (
    HISTORY_PAGE,
    ApiError,
    _day,
    _entry_view,
    _leaf,
    _midnight,
)
from . import SERVICES, call_mutating


class HistoryService:
    METHODS = ('history_audio', 'history_export_audio', 'history_playback', '_history', 'history_page', '_history_view', '_memory_entry', 'history_recover', 'history_heard', 'history_choice', 'history_days', 'history_pause', 'history_delete', 'history_clear', 'history_fix')

    def __init__(self, api) -> None:
        self.api = api

    def _history(self):
        history = getattr(self.api.session, "history", None)
        return history if history is not None else NullHistory()

    def history_page(self, body: dict) -> dict:
        """What was handed over and set aside, newest first — when it is kept.

        One read of every dictation entry, filtered here rather than on the writer: the
        counts under the filter buttons and "today" both need the unfiltered list, and a
        second trip through the writer's queue would be the same copy twice.
        """
        h = self.api._history()
        kind = body.get("kind") if body.get("kind") in HISTORY_FILTERS else "all"
        query = body.get("query") if isinstance(body.get("query"), str) else ""
        query = " ".join(query.split())[:200]
        now = time.time()
        snapshot = h.entries() if h.choice == KEEP else []
        answers = answers_by_question(snapshot)
        everything = [e for e in snapshot if e["kind"] in HISTORY_FILTERS["all"]]
        # Searches include rejected fragments. In the default feed they
        # stay under Unclear speech, separate from the recording.
        filters = HISTORY_FILTERS if query else {**HISTORY_FILTERS, "all": (*HANDED, ASKED)}
        wanted = filters[kind]
        matched = [e for e in everything if matches(e, query)]
        shown = [e for e in matched if e["kind"] in wanted]
        count_source = matched if query and matched else everything

        playable = h.playable_ids()

        def view(entry):
            result = _entry_view(entry, now)
            result["playable"] = entry["id"] in playable
            if entry["kind"] == ASKED and entry.get("ws"):
                result["workspace"] = _leaf(entry["ws"])
            if entry["id"] in answers:
                result["answer"] = answers[entry["id"]]
            return result

        groups = []
        for index, entry in enumerate(shown):
            day = _day(entry["at"], now)
            if not groups or groups[-1]["day"] != day:
                groups.append({"day": day, "count": 0, "entries": []})
            groups[-1]["count"] += 1
            if index < HISTORY_PAGE:
                groups[-1]["entries"].append(view(entry))
        midnight = _midnight(now)
        today = [e for e in everything if e["at"] >= midnight and e["kind"] in HANDED]
        profile = self.api.profile
        reading = stats.read(trace=self.api.home.trace_path, profile=profile.path) \
            if profile is not None else stats.Reading()
        hotkeys = self.api.home.hotkeys
        return {
            "profile": profile is not None,
            "playback_enabled": h.playback_epoch is not None,
            "choice": h.choice,
            "keeping": h.keeping,
            "paused": h.paused,
            "days": h.days,
            "day_choices": list(HISTORY_DAYS),
            "error": h.error,
            "unreadable": h.unreadable,
            "path": str(h.path) if h.path else "",
            "kind": kind,
            "query": query,
            "counts": {k: sum(1 for e in count_source if e["kind"] in kinds)
                       for k, kinds in filters.items()},
            "entries": [view(e) for e in shown[:HISTORY_PAGE]],
            "groups": groups,
            "match_count": len(shown),
            "total_count": len(everything),
            "more": max(0, len(shown) - HISTORY_PAGE),
            "today": {"words": reading.today.words, "pastes": len(today)},
            "paste_last": ((getattr(hotkeys, "chosen", {}) or {}).get("paste_last", "")
                           if hotkeys is not None else ""),
            "lexicon": self.api._lexicon_path() is not None,
        }

    def _history_view(self, body: dict) -> dict:
        """The page again, with the filter the request was made under."""
        return self.api.history_page({"kind": body.get("kind"), "query": body.get("query")})

    def _memory_entry(self, entry_id) -> dict | None:
        if not isinstance(entry_id, str):
            return None
        match = re.fullmatch(r"memory-(\d+)", entry_id)
        if match is None:
            return None
        index = int(match.group(1))
        recent = self.api._call(lambda: list(getattr(self.api.session, "recent", [])))
        if index >= len(recent):
            return None
        kind, text = recent[index]
        return {"id": entry_id, "kind": kind, "text": text}

    def history_recover(self, body: dict) -> dict:
        entry_id = body.get("id")
        entry = self.api._memory_entry(entry_id)
        if entry is None:
            entry = self.api._history().get(entry_id) if isinstance(entry_id, str) else None
        if entry is None:
            raise ApiError("that entry is gone", 404)
        surface = self.api.home.surface
        if surface is None or not callable(getattr(surface, "_paste_last", None)):
            raise ApiError("Paste it from the pill while Flow is running")
        text = entry["text"]
        call_mutating(self.api, lambda: surface._paste_last(text=text))
        return self.api._history_view(body)

    def history_playback(self, body: dict) -> dict:
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            raise ApiError("Choose whether to enable playback.")
        self.api._need_profile()
        h = self.api._history()

        def apply():
            if enabled and not h.keeping:
                raise ApiError("Turn on History and resume it first.")
            if h.profile is not None:
                h.set_playback(enabled)
            return {"enabled": enabled}

        result = call_mutating(self.api, apply)
        self.api._save()
        return result

    def _recording(self, body):
        entry_id = body.get("id")
        h = self.api._history()
        pcm = h.audio(entry_id) if isinstance(entry_id, str) else None
        entry = h.get(entry_id) if pcm else None
        if not entry or entry["kind"] not in HANDED:
            raise ApiError("Recording unavailable.", 404)
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
            out.writeframes(pcm)
        return entry["at"], buffer.getvalue()

    def history_audio(self, body: dict) -> dict:
        _, wav = self._recording(body)
        return {"wav": base64.b64encode(wav).decode("ascii")}

    def history_export_audio(self, body: dict) -> dict:
        at, wav = self._recording(body)
        stem = time.strftime("Flow-%Y%m%d-%H%M%S", time.localtime(at))
        try:
            return {"name": save_download(stem, ".wav", wav)}
        except OSError as exc:
            raise ApiError("Could not save the recording in Downloads.") from exc

    def history_heard(self, body: dict) -> dict:
        entry_id = body.get("id")
        entry = self.api._memory_entry(entry_id)
        if entry is None:
            entry = self.api._history().get(entry_id) if isinstance(entry_id, str) else None
        if entry is None:
            raise ApiError("that entry is gone", 404)
        heard = entry.get("heard") or entry["text"]
        corrected = entry.get("corrected") or heard
        words = []
        for item in entry.get("word_scores", []):
            gate = TOKEN_LOGPROB_MIN if item["scale"] == "token" else WORD_CONF_MIN
            words.append({**item, "unsure": item["score"] < gate})
        return {"id": entry["id"], "heard": heard, "corrected": corrected,
                "landed": entry["text"], "words": words,
                "playable": entry["id"] in self.api._history().playable_ids(),
                "lexicon": self.api._lexicon_path() is not None}

    def history_choice(self, body: dict) -> dict:
        """Keep, or stop keeping. Only ever from a press — nothing else sets this.

        "Off" deletes what was kept, because "Don't keep it" is a promise about the
        disk and not only about the future: a file of last month's words left behind
        by somebody who chose off would be the opposite of what they chose. The page
        asks before it sends this.
        """
        choice = body.get("choice")
        if choice not in (KEEP, OFF):
            raise ApiError("choose to keep history, or not")
        profile = self.api._need_profile()
        h = self.api._history()

        def apply() -> bool:
            profile.history = choice
            return profile.save()

        # Delete first, then save "off". The other order kept the file for good when the
        # save timed out on the bridge (which still runs it later) or the delete failed:
        # once "off" is saved every History method returns early, so nothing tried again.
        # Failing this way round leaves "keep" with nothing kept, which a press retries;
        # `History._sweep` covers whatever still slips past (decisions.md 2026-11-08).
        if choice == OFF and not h.forget():
            raise ApiError(h.error or "could not delete the history file")
        if choice == OFF:
            for name in ("accuracy.json", "accuracy.tmp"):
                try:
                    (profile.path.parent / name).unlink(missing_ok=True)
                except OSError as exc:
                    raise ApiError("could not delete accuracy history") from exc
        if not self.api._call(apply):
            raise ApiError("could not save settings")
        h.paused = False
        return self.api.history_page({})

    def history_days(self, body: dict) -> dict:
        days = body.get("days")
        if isinstance(days, bool) or days not in HISTORY_DAYS:
            raise ApiError("keep history for 7, 30 or 90 days")
        profile = self.api._need_profile()

        def apply() -> bool:
            profile.history_days = days
            return profile.save()

        if not self.api._call(apply):
            raise ApiError("could not save settings")
        return self.api._history_view(body)

    def history_pause(self, body: dict) -> dict:
        """Stop keeping until resumed or until Flow quits. The choice is untouched."""
        h = self.api._history()
        h.paused = bool(body.get("paused"))
        if h.paused and h.profile is not None:
            h.clear_playback()
        return self.api._history_view(body)

    def history_delete(self, body: dict) -> dict:
        entry_id = body.get("id")
        memory = self.api._memory_entry(entry_id)
        if memory is not None:
            index = int(entry_id.rsplit("-", 1)[1])

            def remove() -> bool:
                recent = self.api.session._recent
                position = len(recent) - 1 - index
                if position < 0 or recent[position][1] != memory["text"]:
                    return False
                del recent[position]
                return True

            if not call_mutating(self.api, remove):
                raise ApiError("that entry is already gone")
            return self.api._history_view(body)
        try:
            if not isinstance(entry_id, str) or not self.api._history().remove(entry_id):
                raise ApiError("that entry is already gone")
        except OSError as exc:
            raise ApiError("could not delete that entry - try again", 503) from exc
        return self.api._history_view(body)

    def history_clear(self, body: dict) -> dict:
        """Every dictation entry. Conversations are the Conversations page's to delete."""
        try:
            self.api._history().clear(DICTATION)
        except OSError as exc:
            raise ApiError("could not clear history - try again", 503) from exc

        def clear_recent() -> None:
            recent = getattr(self.api.session, "_recent", None)
            if recent is None:
                return
            kept = [item for item in recent if item[0] in (RECENT_ASKED, RECENT_ANSWERED)]
            recent.clear()
            recent.extend(kept)

        call_mutating(self.api, clear_recent)
        return self.api._history_view(body)

    def history_fix(self, body: dict) -> dict:
        """Fix a word here, or add a correction after the person confirms it.

        The correction goes through `lexicon.append_pair`, the Voice page's own door, so
        every rule that guards the file guards it here too; it is written before the
        entry is changed, so a refused correction leaves the entry as it was.
        """
        h = self.api._history()
        entry_id, wrong, right = body.get("id"), body.get("wrong"), body.get("right")
        if not all(isinstance(v, str) for v in (entry_id, wrong, right)):
            raise ApiError("say what Flow wrote, and what you said")
        wrong, right = " ".join(wrong.split()), " ".join(right.split())
        if not wrong or not right:
            raise ApiError("say what Flow wrote, and what you said")
        if wrong == right:
            raise ApiError("those are the same words")
        memory = self.api._memory_entry(entry_id)
        entry = memory if memory is not None else h.get(entry_id)
        if entry is None or (memory is None and entry["kind"] not in (*HANDED, SET_ASIDE)):
            raise ApiError("that entry is gone", 404)
        pattern = re.compile(r"(?<!\w)" + re.escape(wrong) + r"(?!\w)", re.IGNORECASE)
        landed_match = pattern.search(entry["text"])
        if not landed_match and not any(pattern.search(entry.get(key, ""))
                                       for key in ("heard", "corrected")):
            raise ApiError(f"“{wrong}” is not in this entry")
        if body.get("always") and body.get("confirmed") is not True:
            from ...lexicon import _unwritable

            why = _unwritable(wrong) or _unwritable(right)
            if why:
                raise ApiError(why)
            return {"confirmation": f"Always write {wrong} as {right}?",
                    "id": entry_id, "wrong": wrong, "right": right}
        if body.get("always"):
            from ...lexicon import append_pair

            why = append_pair(self.api._writable_lexicon(), wrong, right)
            if why:
                raise ApiError(why)
        # A function, not a string: `right` is the user's text, and a replacement
        # string would read its backslashes as group references.
        corrected = pattern.sub(lambda _m: right, entry["text"]) if landed_match else entry["text"]
        if memory is not None:
            index = int(entry_id.rsplit("-", 1)[1])

            def fix_memory() -> bool:
                recent = self.api.session._recent
                position = len(recent) - 1 - index
                if position < 0 or recent[position][1] != memory["text"]:
                    return False
                recent[position] = (recent[position][0], corrected)
                return True

            if not call_mutating(self.api, fix_memory):
                raise ApiError("that entry is gone", 404)
            return self.api._history_view(body)
        if not h.update(entry_id, text=corrected, fixed=True):
            raise ApiError("that entry is gone", 404)
        return self.api._history_view(body)


HISTORY_FILTERS = {
    "all": (*DICTATION, ASKED),
    "dictated": (DICTATED,),
    "refined": (REFINED,),
    "asked": (ASKED,),
    "set_aside": (SET_ASIDE,),
}
SERVICES.register(HistoryService)
