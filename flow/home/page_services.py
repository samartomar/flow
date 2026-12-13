"""Cohesive page services behind Home's public API router."""

from __future__ import annotations

from . import api as _api
from .services import SERVICES


class TodayService:
    METHODS = ('home_receipt', 'home_page', '_receipt_items', '_receipt_summary', '_history_state', '_shortcut_names')

    def __init__(self, api) -> None:
        self.api = api

    def home_receipt(self, _body: dict) -> dict:
        return {**self.api._receipt_summary(), "items": self.api._receipt_items()}

    def home_page(self, _body: dict) -> dict:
        s = self.api.session
        profile = self.api.profile

        def read() -> dict:
            asr = getattr(s, "asr", None)
            lexicon = getattr(asr, "lexicon", None)
            try:
                terms = len(lexicon.terms()) if lexicon is not None else 0
                corrections = len(lexicon.pairs()) if lexicon is not None else 0
            except Exception:
                terms = corrections = 0
            names = getattr(asr, "names", None)
            engine = getattr(asr, "engine", "whisper")
            return {
                "read_aloud": "unavailable" if getattr(s, "speaker", None) is None else
                              "off" if getattr(s, "muted", True) else "on",
                "recent": [{"kind": role, "text": text}
                           for role, text in list(getattr(s, "recent", []))[:8]],
                "workspace": getattr(s, "workspace", None),
                "cli": getattr(s, "provider", "") or "",
                "mic": getattr(getattr(s, "mic", None), "device_name", "") or "",
                "loaded": bool(getattr(asr, "loaded", False)),
                "loading": bool(getattr(asr, "loading", False)),
                # The Speech model row's name, which reads ", on the CPU" after it: an
                # engine with no tier names (Parakeet, Apple's) is named as itself.api.
                "final": names[1] if isinstance(names, tuple)
                else ENGINE_NAMES.get(engine, ""),
                "backend": getattr(asr, "device", "") if engine == "parakeet" else "",
                "engine": engine,
                "device": getattr(asr, "device", "") if asr is not None else "",
                "terms": terms,
                "corrections": corrections,
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
            }

        live = self.api._call(read)
        calibrated = bool(profile is not None and profile.calibrated)
        first_run = self.api.home.firstrun.public() if self.api.home.firstrun is not None else {
            "steps": [], "current": "done", "records": [], "last": None}
        latest = {row["step"]: row for row in first_run["records"]}
        older_profile = not latest and bool(profile is not None and profile.welcomed)

        def proved(step: str) -> bool:
            return latest.get(step, {}).get("outcome") == "passed"

        tuned = ""
        if calibrated and profile.calibrated_at:
            tuned = time.strftime("%d %b", time.localtime(profile.calibrated_at))
        setup = [
            {"id": "mic", "title": "Microphone",
             "done": proved("mic") or older_profile and bool(live["mic"]),
             "detail": live["mic"] or "no microphone found", "page": "settings"},
            {"id": "model", "title": "Speech model", "done": live["loaded"],
             "detail": (_loaded_detail(live) if live["loaded"]
                        else "loading" if live["loading"] else "not loaded yet"),
             "page": "models"},
            {"id": "agent", "title": "Ask and Refine", "done": bool(live["cli"]),
             "detail": (f"{live['cli']} found on {HERE}" if live["cli"]
                        else "install claude or codex to ask questions and refine prompts"),
             "page": "models"},
            {"id": "workspace", "title": "A workspace for Ask", "done": bool(live["workspace"]),
             "detail": live["workspace"] or "the project folder answers are about",
             "page": "settings"},
            {"id": "voice", "title": "Tune Flow to your voice", "done": calibrated,
             "detail": f"tuned {tuned}" if tuned else "60 seconds of reading aloud",
             "page": "voice"},
            {"id": "words", "title": "Fix the names Flow mishears",
             "done": live["corrections"] > 0,
             "detail": (f"{live['corrections']} correction"
                        + ("" if live["corrections"] == 1 else "s") if live["corrections"]
                        else 'say "change X to Y", or add a correction on Dictate'),
             "page": "dictate"},
            {"id": "permissions", "title": "Permissions",
             "done": proved("permissions") or older_profile,
             "detail": "checked during the first run", "page": "settings"},
            {"id": "languages", "title": "Languages you speak",
             "done": proved("languages") or older_profile and bool(getattr(profile, "languages", ())),
             "detail": "your answer is saved, but does not narrow detection yet",
             "page": "settings"},
            {"id": "history", "title": "History",
             "done": proved("history") or older_profile and getattr(profile, "history", None) is not None,
             "detail": "your keeping choice from the first run", "page": "history"},
        ]
        # Both paths passed, never defaulted: the files this session actually uses, which
        # under a test or the demo are not the ones in the user's home folder.
        reading = stats.read(trace=self.api.home.trace_path, profile=profile.path) \
            if profile is not None else stats.Reading()
        today, life = reading.today, reading.life
        saved = max(0, round(today.words / stats.TYPING_WPM - today.ms / 60000))
        now = time.time()
        h = self.api._history()
        if h.choice == KEEP:
            recent = [_entry_view(e, now) for e in h.entries(HISTORY_FILTERS["all"])
                      if e["at"] >= _midnight(now)][:7]
            for row in recent:
                row["side"] = "ask" if row["kind"] == ASKED else "dictate"
        else:
            recent = []
            for index, item in enumerate(live["recent"]):
                side = "ask" if item["kind"] in (RECENT_ASKED, RECENT_ANSWERED) else "dictate"
                recent.append({"id": f"memory-{index}", "side": side,
                               "kind": item["kind"], "text": item["text"],
                               "outcome": "asked" if side == "ask" else "dictated",
                               "recover": False})
        snapshot = build_snapshot(s, self.api.home.surface)
        return {
            "stats": {
                "today_words": today.words,
                "today_minutes": round(today.ms / 60000, 1),
                "saved_minutes": saved,
                "typing_wpm": stats.TYPING_WPM,
                "since": (time.strftime("%H:%M", time.localtime(today.since))
                          if today.since else None),
                "all_words": life.words if life.counted else None,
            },
            "read_aloud": live["read_aloud"],
            "setup": setup,
            "first_run": first_run,
            "recent": recent,
            "mode": live["mode"],
            "workspace": live["workspace"],
            "cli": live["cli"],
            "shortcuts": self.api._shortcut_names(),
            "history": self.api._history_state(),
            "receipt": self.api._receipt_summary(),
            "running": snapshot["health"] != "stopped",
            "health": snapshot["health"],
            "accuracy": accuracy_summary(self.api.home),
            "day_one": not recent,
            "model": snapshot["model"],
            "agent_available": bool(live["cli"]),
            "tips": ([] if not recent else [{
                "id": "fix-word", "title": "Fix a word by saying it",
                "text": "Hold the keys and say “change cube control to kubectl”.",
            }]),
        }

    def _receipt_items(self) -> list[dict]:
        now = time.time()
        midnight = _midnight(now)
        h = self.api._history()
        entries = h.entries((REFINED, ASKED)) if h.choice == KEEP else \
            list(getattr(self.api.session, "egress", []))
        items = []
        for e in entries:
            agent = e.get("cli", "")
            if e["at"] < midnight or not agent:
                continue
            if e["kind"] == ASKED:
                text = e["text"]
                kind = "audio" if e.get("via") == "live" else "question"
            else:
                text = e.get("corrected") or e.get("heard") or e["text"]
                kind = "refine"
            items.append({"id": e["id"], "at": e["at"],
                          "agent": "OpenAI" if kind == "audio" else AGENT_NAMES.get(agent, agent),
                          "kind": kind, "text": text})
        return items

    def _receipt_summary(self) -> dict:
        items = self.api._receipt_items()
        audio = sum(item["kind"] == "audio" for item in items)
        texts = len(items) - audio
        agents: dict[str, int] = {}
        for item in items:
            if item["kind"] != "audio":
                agents[item["agent"]] = agents.get(item["agent"], 0) + 1
        audio_line = (f"Your audio never left {HERE}." if not audio else
                      f"{audio} audio question{'' if audio == 1 else 's'} went to OpenAI.")
        text_line = (f"{texts} text{'' if texts == 1 else 's'} went to "
                     + ", ".join(agents) + ".") if texts else "No texts left " + HERE + "."
        return {"texts": texts, "audio": audio,
                "agents": [{"name": name, "texts": count} for name, count in agents.items()],
                "sentence": audio_line + " " + text_line}

    def _history_state(self) -> dict:
        """What the other pages say about History: whether it keeps, and for how long."""
        h = self.api._history()
        return {"choice": h.choice, "keeping": h.keeping, "days": h.days,
                "paused": h.paused}

    def _shortcut_names(self) -> dict:
        """The keys the Home page names for each side, as they registered here."""
        hotkeys = self.api.home.hotkeys
        chord = getattr(hotkeys, "chord", None) if hotkeys is not None else None
        ask = getattr(hotkeys, "ask_chord", None) if hotkeys is not None else None
        return {
            "dictate": chord.describe() if chord is not None else "",
            "gesture": getattr(chord, "gesture", "") if chord is not None else "",
            # Ask's own hold (decisions.md 2026-09-23, "Ask's own hold"), as it
            # installed this launch — "" when it is off or its hook was refused.
            "ask": ask.describe() if ask is not None else "",
            # Whether a Type paste can be corrected by voice this launch: that
            # watches the keyboard through a chord's hook, so with no chord it
            # cannot (decisions.md 2026-09-23, "Correcting a Type paste").
            "corrects": getattr(hotkeys, "hook", None) is not None
            if hotkeys is not None else False,
            "toggle": (getattr(hotkeys, "chosen", {}) or {}).get("toggle", "")
            if hotkeys is not None else "",
            "mode": (getattr(hotkeys, "chosen", {}) or {}).get("mode", "")
            if hotkeys is not None else "",
            "paste_last": (getattr(hotkeys, "chosen", {}) or {}).get("paste_last", "")
            if hotkeys is not None else "",
            "rewrite": (getattr(hotkeys, "chosen", {}) or {}).get("rewrite", "")
            if hotkeys is not None else "",
        }

class HistoryService:
    METHODS = ('_history', 'history_page', '_history_view', '_memory_entry', 'history_recover', 'history_heard', 'history_choice', 'history_days', 'history_pause', 'history_delete', 'history_clear', 'history_fix')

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
        everything = h.entries(HISTORY_FILTERS["all"]) if h.choice == KEEP else []
        wanted = HISTORY_FILTERS[kind]
        shown = [e for e in everything if e["kind"] in wanted and matches(e, query)]
        midnight = _midnight(now)
        today = [e for e in everything if e["at"] >= midnight and e["kind"] in HANDED]
        profile = self.api.profile
        reading = stats.read(trace=self.api.home.trace_path, profile=profile.path) \
            if profile is not None else stats.Reading()
        hotkeys = self.api.home.hotkeys
        return {
            "profile": profile is not None,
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
            "counts": {k: sum(1 for e in everything if e["kind"] in kinds)
                       for k, kinds in HISTORY_FILTERS.items()},
            "entries": [_entry_view(e, now) for e in shown[:HISTORY_PAGE]],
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
        self.api._call(lambda: surface._paste_last(text=text))
        return self.api._history_view(body)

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
                    raise ApiError(f"could not delete accuracy history: {exc}")
        if not self.api._call(apply):
            raise ApiError(f"could not save {profile.path}")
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
            raise ApiError(f"could not save {profile.path}")
        return self.api._history_view(body)

    def history_pause(self, body: dict) -> dict:
        """Stop keeping until resumed or until Flow quits. The choice is untouched."""
        self.api._history().paused = bool(body.get("paused"))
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

            if not self.api._call(remove):
                raise ApiError("that entry is already gone")
            return self.api._history_view(body)
        if not isinstance(entry_id, str) or not self.api._history().remove(entry_id):
            raise ApiError("that entry is already gone")
        return self.api._history_view(body)

    def history_clear(self, body: dict) -> dict:
        """Every dictation entry. Conversations are the Conversations page's to delete."""
        self.api._history().clear(DICTATION)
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
        if not pattern.search(entry["text"]):
            raise ApiError(f"“{wrong}” is not in this entry")
        if body.get("always") and body.get("confirmed") is not True:
            from ..lexicon import _unwritable

            why = _unwritable(wrong) or _unwritable(right)
            if why:
                raise ApiError(why)
            return {"confirmation": f"Always write {wrong} as {right}?",
                    "id": entry_id, "wrong": wrong, "right": right}
        if body.get("always"):
            from ..lexicon import append_pair

            why = append_pair(self.api._writable_lexicon(), wrong, right)
            if why:
                raise ApiError(why)
        # A function, not a string: `right` is the user's text, and a replacement
        # string would read its backslashes as group references.
        corrected = pattern.sub(lambda _m: right, entry["text"])
        if memory is not None:
            index = int(entry_id.rsplit("-", 1)[1])

            def fix_memory() -> bool:
                recent = self.api.session._recent
                position = len(recent) - 1 - index
                if position < 0 or recent[position][1] != memory["text"]:
                    return False
                recent[position] = (recent[position][0], corrected)
                return True

            if not self.api._call(fix_memory):
                raise ApiError("that entry is gone", 404)
            return self.api._history_view(body)
        h.update(entry_id, text=corrected, fixed=True)
        return self.api._history_view(body)

class WritingService:
    METHODS = ('dictate_page', 'dictate_correction', 'chain_test', '_lexicon_path', '_writable_lexicon', 'voice_page', 'add_word', 'remove_word', 'add_correction', 'remove_correction', 'learned', 'tune', 'check', 'refine_page', '_refresh_style_keys', 'set_refine_key', 'run_refine')

    def __init__(self, api) -> None:
        self.api = api

    def dictate_page(self, _body: dict) -> dict:
        from .voice import accuracy_measurements

        page = self.api.voice_page({})
        dictionary = page["dictionary"]
        counts = {key.casefold(): value for key, value in
                  (getattr(self.api.profile, "pairs", {}) or {}).items()} \
            if self.api.profile is not None else {}
        pairs = [{"wrong": row["wrong"], "right": row["right"],
                  "used": counts.get(f"{row['wrong']} -> {row['right']}".casefold(), 0),
                  "source": "You added it"}
                 for row in dictionary["corrections"]]
        chain = getattr(self.api.home.voice, "chain", None)
        chain_public = chain.public() if chain is not None else {
            "state": "idle", "error": "",
            "steps": [{"name": name, "state": "waiting", "detail": ""}
                      for name in ("Microphone", "Hearing", "Corrections", "Landing")],
        }
        return {
            "corrections": {
                "enabled": dictionary["enabled"], "pairs": pairs,
                "learned": dictionary["learned"], "used": dictionary["used"],
                "legacy_lines": len(dictionary["terms"]), "cap": dictionary["cap"],
            },
            "commands": page["commands"], "send": page["send"],
            "voice": {"tune": page["tune"], "check": page["check"],
                      "history": accuracy_measurements(self.api.home),
                      "accuracy": accuracy_summary(self.api.home)},
            "chain": chain_public,
        }

    def dictate_correction(self, body: dict) -> dict:
        from ..lexicon import append_pair

        wrong, right = body.get("wrong"), body.get("right")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("a correction is what Flow writes, and what to write instead")
        why = append_pair(self.api._writable_lexicon(), wrong, right)
        if why:
            raise ApiError(why)
        return self.api.dictate_page({})

    def chain_test(self, body: dict) -> dict:
        action = body.get("action")
        task = self.api.home.voice.chain
        if action == "start":
            self.api.home.voice.listen.stop()
            busy = self.api.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start(practice=body.get("practice") is True)
            if why:
                raise ApiError(why)
        elif action == "cancel":
            task.cancel()
        else:
            raise ApiError("the action is start or cancel")
        return self.api.dictate_page({})

    def _lexicon_path(self) -> Path | None:
        """The dictionary file this session reads, or None when `--no-lexicon` turned it
        off — in which case nothing on the page may write to one."""
        from ..lexicon import NUL_PATH

        path = self.api.home.lexicon_path
        if path is None or Path(path) == NUL_PATH:
            return None
        return Path(path)

    def _writable_lexicon(self) -> Path:
        path = self.api._lexicon_path()
        if path is None:
            raise ApiError("the dictionary is off for this launch (--no-lexicon)")
        return path

    def voice_page(self, _body: dict) -> dict:
        from ..help import COMMANDS
        from ..lexicon import MAX_TERMS, entries

        path = self.api._lexicon_path()
        terms: list[str] = []
        corrections: list[tuple[str, str]] = []
        exists = False
        if path is not None:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
                exists = True
            except OSError:
                text = ""
            terms, corrections = entries(text)
        profile = self.api.profile
        declared = {w.lower() for w, _r in corrections}

        def read() -> dict:
            if profile is None:
                return {"learned": [], "last": None}
            rows = []
            for wrong, right, times in profile.learned_pairs():
                key = f"{wrong.lower()} -> {right}"
                status = ("fixed" if wrong.lower() in declared
                          else "declined" if key in profile.dismissed else "offer")
                rows.append({"wrong": wrong, "right": right, "times": times, "status": status})
            last = None
            if profile.calibrated:
                last = {"floor_db": profile.floor_db, "speech_db": profile.speech_db,
                        "gap_db": round(profile.speech_db - profile.floor_db, 1),
                        "confidence": profile.confidence,
                        "at": (time.strftime("%d %b %Y", time.localtime(profile.calibrated_at))
                               if profile.calibrated_at else ""),
                        "device": profile.calibrated_device or ""}
            return {"learned": rows, "last": last}

        live = self.api._call(read)
        s = self.api.session
        # A name the check offered and the person then added is not offered twice.
        check = self.api.home.voice.check.public()
        known = {t.lower() for t in terms}
        check["offers"] = [w for w in check["offers"] if w.lower() not in known]
        for score in check["scores"]:
            score["offer"] = [w for w in score["offer"] if w.lower() not in known]
        return {
            "dictionary": {
                "enabled": path is not None,
                "exists": exists,
                "path": str(path) if path is not None else "",
                "terms": terms,
                "corrections": [{"wrong": w, "right": r} for w, r in corrections],
                "used": len(terms) + len(corrections),
                "cap": MAX_TERMS,
                "learned": live["learned"],
            },
            "tune": {**self.api.home.voice.tune.public(), "last": live["last"],
                     "profile": profile is not None},
            "check": check,
            "commands": [{"say": say, "does": does} for say, does, _route in COMMANDS],
            "send": {"word": s.send_words[0], "enter_word": s.send_words[1],
                     "pastes": bool(getattr(s, "pastes", True))},
        }

    def add_word(self, body: dict) -> dict:
        from ..lexicon import append_term

        term = body.get("term")
        if not isinstance(term, str):
            raise ApiError("type a word first")
        why = append_term(self.api._writable_lexicon(), term)
        if why:
            raise ApiError(why)
        return self.api.voice_page({})

    def remove_word(self, body: dict) -> dict:
        from ..lexicon import remove_entry

        term = body.get("term")
        if not isinstance(term, str) or not term.strip():
            raise ApiError("name the word to remove")
        why = remove_entry(self.api._writable_lexicon(), term=term)
        if why:
            raise ApiError(why)
        return self.api.voice_page({})

    def add_correction(self, body: dict) -> dict:
        from ..lexicon import append_pair

        wrong, right = body.get("wrong"), body.get("right")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("a correction is what Flow hears, and what to write instead")
        why = append_pair(self.api._writable_lexicon(), wrong, right)
        if why:
            raise ApiError(why)
        return self.api.voice_page({})

    def remove_correction(self, body: dict) -> dict:
        from ..lexicon import remove_entry

        wrong = body.get("wrong")
        if not isinstance(wrong, str) or not wrong.strip():
            raise ApiError("name the correction to remove")
        why = remove_entry(self.api._writable_lexicon(), wrong=wrong)
        if why:
            raise ApiError(why)
        return self.api.voice_page({})

    def learned(self, body: dict) -> dict:
        """What to do with a pair Flow learned from the person's fixes.

        `fix` declares it — one arrow line appended to the dictionary, the same act as
        the draft menu's offer. `never` stops the offer and keeps the learned spelling
        listened for (`dismiss_pair` — asking is what needed consent, biasing never did).
        `forget` unlearns it: the count goes, and the bias with it.
        """
        from ..lexicon import append_pair

        wrong, right, action = body.get("wrong"), body.get("right"), body.get("action")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("name the pair")
        profile = self.api._need_profile()
        if action == "fix":
            why = append_pair(self.api._writable_lexicon(), wrong, right)
            if why:
                raise ApiError(why)
        elif action == "never":
            self.api._call(lambda: profile.dismiss_pair(wrong, right))
            self.api._save()
        elif action == "forget":
            if not self.api._call(lambda: profile.forget_pair(wrong, right)):
                raise ApiError("Flow had not learned that one")
            self.api._save()
        else:
            raise ApiError("the action is fix, never or forget")
        return self.api.voice_page({})

    def tune(self, body: dict) -> dict:
        """Tuning Flow to this voice: start, finish ("done reading"), cancel."""
        task = self.api.home.voice.tune
        action = body.get("action")
        if action == "start":
            # The first run's microphone test is a meter and nothing else; a tuning
            # asked for ends it rather than being refused by it.
            self.api.home.voice.listen.stop()
            busy = self.api.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start()
            if why:
                raise ApiError(why)
        elif action == "finish":
            task.finish()
        elif action == "cancel":
            task.cancel()
        else:
            raise ApiError("the action is start, finish or cancel")
        return self.api.voice_page({})

    def check(self, body: dict) -> dict:
        """The accuracy check: start, record the current sentence, stop it, cancel."""
        task = self.api.home.voice.check
        action = body.get("action")
        if action == "start":
            self.api.home.voice.listen.stop()
            busy = self.api.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start()
        elif action == "record":
            why = task.record()
        elif action == "stop":
            task.stop()
            why = ""
        elif action == "cancel":
            task.cancel()
            why = ""
        else:
            raise ApiError("the action is start, record, stop or cancel")
        if why:
            raise ApiError(why)
        return self.api.voice_page({})

    def refine_page(self, _body: dict) -> dict:
        writing = _writing(self.api.profile)
        shortcuts = getattr(self.api.profile, "style_shortcuts", {}) \
            if self.api.profile is not None else {}
        results = {
            "prompt": "Tell the team the release moves to Thursday: the decode bug isn’t fixed yet.\nAsk who can pair on it tomorrow.",
            "email": "Hi team,\n\nThe release is moving to Thursday because the decode bug isn’t fixed yet. Could someone pair with me on it tomorrow?\n\nThanks",
            "message": "heads up: release slips to Thursday, decode bug isn’t fixed yet. anyone free to pair tomorrow?",
            "tidy": "The release is slipping to Thursday because the decode bug isn’t fixed yet. Can you tell the team and ask who can pair on it tomorrow?",
        }
        styles = [{**row, "result": results.get(row["key"],
                   f"See how {row['label']} writes the sentence with Preview."),
                   "shortcut": shortcuts.get(row["key"]) or None}
                  for row in writing["styles"]]
        return {**writing, "styles": styles,
                "sample": "so the release is slipping to thursday because uh the decode bug isn’t fixed yet, can you let the team know and ask if anyone can pair on it tomorrow",
                "apps": _app_rows(self.api.profile)}

    def _refresh_style_keys(self) -> None:
        from ..shortcuts import DEFAULT_BINDINGS, with_style_keys

        hotkeys = self.api.home.hotkeys
        if hotkeys is None:
            return
        table = getattr(hotkeys, "shortcuts", None)
        if table is not None:
            table.bindings = with_style_keys(DEFAULT_BINDINGS, self.api.profile.style_shortcuts)
            table.register()
        elif callable(getattr(hotkeys, "rebind_styles", None)):
            hotkeys.rebind_styles(self.api.profile.style_shortcuts)

    def set_refine_key(self, body: dict) -> dict:
        from ..recorder import validate

        profile = self.api._need_profile()
        key, shortcut = body.get("key"), _shortcut(body)
        if key not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if not isinstance(shortcut, str):
            raise ApiError("record a shortcut, or leave it unbound")
        shortcut = shortcut.strip().lower()
        if shortcut:
            result = validate(shortcut, owned=self.api._owned_bindings())
            if not result["accepted"]:
                raise ApiError(result["reason"])
            shortcut = result["binding"]

        def apply() -> None:
            table = dict(profile.style_shortcuts)
            if shortcut:
                table[key] = shortcut
            else:
                table.pop(key, None)
            profile.style_shortcuts = table

        self.api._call(apply)
        self.api._save()
        self.api._refresh_style_keys()
        return self.api.refine_page({})

    def run_refine(self, body: dict) -> dict:
        style = body.get("style")
        if style not in self.api._need_profile().style_keys():
            raise ApiError("that is not one of your styles")
        self.api._call(lambda: self.api.session.rewrite_last(style))
        return self.api.refine_page({})

class AskService:
    METHODS = ('ask_page', 'ask_question', 'ask_new', 'ask_continue', 'ask_delete', '_answer', 'ask_note', 'ask_wrap', 'ask_say')

    def __init__(self, api) -> None:
        self.api = api

    def ask_page(self, body: dict) -> dict:
        """The conversation on screen — always, from memory — and the kept ones.

        `conv` names a kept conversation to show instead of the live one: read-only
        until somebody carries it on (`ask_continue`), because asking into it means
        making it the thread the pill asks into as well.
        """
        s = self.api.session
        h = self.api._history()

        def read() -> dict:
            notes = getattr(s, "notes", None)
            return {
                "conv": getattr(s, "conversation", ""),
                "exchanges": [dict(e) for e in getattr(s, "exchanges", [])],
                "asking": bool(getattr(s, "asking", False)),
                "workspace": getattr(s, "workspace", None),
                "cli": getattr(s, "provider", "") or "",
                "effort": getattr(s, "cli_effort", "") or "",
                "model": getattr(s, "cli_model", "") or "",
                "notes": len(notes) if notes is not None else 0,
                "speaker": getattr(s, "speaker", None) is not None,
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
            }

        live = self.api._call(read)
        now = time.time()
        live["title"] = next((e["text"] for e in live["exchanges"] if e["kind"] == ASKED), "")
        live["exchanges"] = [_entry_view(e, now) for e in live["exchanges"]]
        live["workspace_leaf"] = _leaf(live["workspace"])
        past = [c for c in h.conversations() if c["conv"] != live["conv"]]
        viewing = None
        conv = body.get("conv")
        if isinstance(conv, str) and conv and conv != live["conv"]:
            entries = h.conversation(conv)
            if entries:
                asked = [e for e in entries if e["kind"] == ASKED]
                ws = next((e["ws"] for e in asked if e.get("ws")), "")
                viewing = {"conv": conv, "title": asked[0]["text"] if asked else "",
                           "ws": ws, "ws_leaf": _leaf(ws),
                           "when": _when(entries[0]["at"], now),
                           "exchanges": [_entry_view(e, now) for e in entries]}
        return {
            "current": live,
            "past": [{"conv": c["conv"], "title": c["title"], "when": _when(c["last"], now),
                      "ws": c["ws"], "ws_leaf": _leaf(c["ws"]), "asked": c["asked"]}
                     for c in past],
            "viewing": viewing,
            "choice": h.choice,
            "keeping": h.keeping,
            "days": h.days,
            "profile": self.api.profile is not None,
            "conversations": {"current": live,
                              "past": [{**c, "ws_leaf": _leaf(c["ws"]),
                                        "when": _when(c["last"], now)} for c in past]},
            "lenses": _lenses(self.api.profile),
            "project": {"current": live["workspace"],
                        "recent": list(getattr(self.api.profile, "workspaces", []) or [])
                        if self.api.profile is not None else []},
            "open_surface": "flow-window",
        }

    def ask_question(self, body: dict) -> dict:
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ApiError("type a question first")
        if len(text) > MAX_QUESTION_CHARS:
            raise ApiError(f"that is {len(text):,} characters - keep a question under "
                           f"{MAX_QUESTION_CHARS:,}")
        why = self.api._call(lambda: self.api.session.ask(text))
        if why:
            raise ApiError(why)
        return self.api.ask_page({})

    def ask_new(self, _body: dict) -> dict:
        self.api._call(self.api.session.new_conversation)
        return self.api.ask_page({})

    def ask_continue(self, body: dict) -> dict:
        conv = body.get("conv")
        entries = self.api._history().conversation(conv) if isinstance(conv, str) else []
        if not entries:
            raise ApiError("that conversation is no longer kept", 404)
        why = self.api._call(lambda: self.api.session.resume(conv, entries))
        if why:
            raise ApiError(why)
        return self.api.ask_page({})

    def ask_delete(self, body: dict) -> dict:
        conv = body.get("conv")
        if not isinstance(conv, str) or not conv:
            raise ApiError("name the conversation to delete")
        if conv == self.api._call(lambda: getattr(self.api.session, "conversation", "")):
            raise ApiError("that is the conversation on screen - start a new one first")
        if not self.api._history().remove_conversation(conv):
            raise ApiError("that conversation is already gone")
        return self.api.ask_page({})

    def _answer(self, body: dict) -> tuple[str, str]:
        """The answer `body` names and the question it answered, from the live
        conversation or from the kept one the page is showing."""
        entry_id, conv = body.get("id"), body.get("conv")
        pool = self.api._call(lambda: [dict(e) for e in getattr(self.api.session, "exchanges", [])])
        if not any(e["id"] == entry_id for e in pool) and isinstance(conv, str) and conv:
            pool = self.api._history().conversation(conv)
        for i, e in enumerate(pool):
            if e["id"] == entry_id and e["kind"] == ANSWERED and e["text"]:
                question = next((q["text"] for q in reversed(pool[:i])
                                 if q["kind"] == ASKED), "")
                return e["text"], question
        raise ApiError("that answer is not here any more", 404)

    def ask_note(self, body: dict) -> dict:
        text, question = self.api._answer(body)
        if not self.api._call(lambda: self.api.session.keep_note(text, question=question)):
            raise ApiError("could not keep that note")
        return self.api.ask_page({"conv": body.get("conv")})

    def ask_wrap(self, body: dict) -> dict:
        s = self.api.session
        held = self.api._call(lambda: len(s.notes))
        if not held:
            raise ApiError("nothing kept yet - press Keep note under an answer first")
        if not self.api._call(lambda: s.wrap_up(pill=False)):
            raise ApiError("could not write the notes - they are still kept")
        doc, path = self.api._call(lambda: (s.reply, getattr(s, "wrapped_to", "")))
        page = self.api.ask_page({"conv": body.get("conv")})
        page["wrapped"] = {"doc": doc, "path": path, "count": held}
        return page

    def ask_say(self, body: dict) -> dict:
        """Read one answer aloud, on request — typed questions are not read on their
        own. `stop` cuts whatever is being said short."""
        s = self.api.session
        if body.get("stop"):
            self.api._call(s.stop_speaking)
            return self.api.ask_page({"conv": body.get("conv")})
        speaker = getattr(s, "speaker", None)
        if speaker is None:
            raise ApiError(f"no voice on {HERE} - answers are shown and not read")
        text, _question = self.api._answer(body)
        self.api._say(speaker, text)
        return self.api.ask_page({"conv": body.get("conv")})

class OnboardingService:
    METHODS = ('start_page', '_mac_link', '_mac_access', 'start_access', '_send_word', 'start_listen', 'start_mic', '_gpu_first_run', '_gpu_model', 'start_models', 'start_step', 'start_done')

    def __init__(self, api) -> None:
        self.api = api

    def start_page(self, _body: dict) -> dict:
        """The eight proofs, their live state, local records and the model send-off."""
        from ..audio import input_devices

        s = self.api.session
        profile = self.api.profile

        def read() -> dict:
            mic = getattr(s, "mic", None)
            asr = getattr(s, "asr", None)
            names = getattr(asr, "names", None) if asr is not None else None
            last = None
            if profile is not None and profile.calibrated:
                last = {"floor_db": profile.floor_db, "speech_db": profile.speech_db,
                        "gap_db": round(profile.speech_db - profile.floor_db, 1)}
            return {
                "mic": getattr(mic, "device_name", "") or "",
                "names": names if isinstance(names, tuple) and len(names) == 2 else None,
                "loaded": bool(getattr(asr, "loaded", False)),
                "engine": getattr(asr, "engine", "whisper"),
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
                "last": last,
                "lent": getattr(s, "mic_on_loan", "") or "",
                "target_app": getattr(s, "target_app", "") or "",
            }

        live = self.api._call(read)
        if self.api.home.firstrun is not None:
            self.api.home.firstrun.refresh(s)
        speech = self.api.home.models.snapshot()
        rows = {m["name"]: m for m in speech["models"]}
        partial, final = live["names"] or (speech["automatic"]["partial"],
                                           speech["automatic"]["final"])

        def model(name: str) -> dict:
            row = rows.get(name) or {"name": name, "installed": True, "size_text": "",
                                     "speed": None, "download": None}
            return {"name": name, "installed": bool(row.get("installed")),
                    "size_text": row.get("size_text", ""), "speed": row.get("speed"),
                    "download": row.get("download")}

        tiers = {"partial": model(partial), "final": model(final)}
        # The smaller pair — the CPU's own defaults — offered where the recommendation
        # is something bigger: "short on space or time" (the canvas's step 3).
        from ..asr import default_models
        from .models import complete

        small = default_models("cpu")
        alternative = None
        if final not in small and all(n in BY_NAME for n in small):
            missing = sum(BY_NAME[n].size for n in small if not complete(BY_NAME[n].repo))
            alternative = {"partial": small[0], "final": small[1],
                           "size_text": human(missing) if missing else ""}
        if alternative:
            for tier in tiers.values():
                download = tier.get("download") or {}
                if download.get("slow"):
                    download["actions"] = [*download.get("actions", []), "smaller"]
        page = {
            "profile": profile is not None,
            "first_run": self.api.home.firstrun.public() if self.api.home.firstrun is not None else {
                "steps": [], "current": "done", "records": [], "last": None},
            "lite": bool(self.api.home.lite),
            "target_app": live["target_app"],
            "keys": self.api._shortcut_names(),
            "mode": live["mode"],
            "mic": {"current": live["mic"], "devices": input_devices(),
                    "chosen": getattr(profile, "mic_device", None) if profile else None,
                    "listen": self.api.home.voice.listen.public(), "lent": live["lent"]},
            "model": {
                **tiers,
                "ready": tiers["partial"]["installed"] and tiers["final"]["installed"],
                "downloading": any((t["download"] or {}).get("state") == "running"
                                   for t in tiers.values()),
                "loaded": live["loaded"],
                "loading": speech["loading"],
                "device": speech["device"],
                "gpu": speech["gpu"],
                "measured_on": speech["measured_on"],
                "alternative": alternative,
            },
            "tune": {**self.api.home.voice.tune.public(), "last": live["last"],
                     "profile": profile is not None},
            "history": {**self.api._history_state(), "path": str(self.api._history().path or "")},
            "languages": self.api._languages(),
            "writing": self.api.refine_page({}),
            "practice": self.api.home.voice.chain.public(),
            # The send word, so step 5 can name the word this profile actually uses. The
            # onboarding sentence reads it rather than hardcoding "send": it is a setting
            # with a tested preset list behind it, and telling somebody to say a word they
            # changed teaches them the wrong one on their first evening. Read through
            # getattr off the live session for the same reason `settings()` does - the
            # session carries the resolved pair, the profile only the stored half.
            "send": {"word": self.api._send_word()},
            # Under Flow.app: the three Mac permissions, as the app reports them, for the
            # first run's own step (Mac parity slice 4). None anywhere else.
            "mac_access": self.api._mac_access(),
        }
        if getattr(self.api.home, "build_choices", ()):
            key = self.api.home.default_build
            row = rows[BY_VARIANT[key].name]
            builds = self.api._call(self.api._speech_builds)
            loaded = bool(live["loaded"]) and builds["active"] == key
            status = builds["switch"] or {}
            single = model(row["name"])
            smaller = BY_VARIANT["int8"] if key != "int8" and "int8" in self.api.home.build_choices \
                else None
            page["model"] = {
                "partial": single, "final": single, "single": True,
                "ready": row["installed"] and status.get("state") not in ("downloading", "failed"),
                "loaded": loaded, "loading": status.get("state") in ("waiting", "loading"),
                "downloading": status.get("state") == "downloading",
                "alternative": {"partial": smaller.name, "final": smaller.name,
                                "size_text": human(smaller.size)} if smaller else None,
                "device": row["backend"].lower() if key == "gpu" else "cpu",
                "gpu": speech["gpu"], "measured_on": speech["measured_on"],
                "switch": status,
            }
            if smaller and (single["download"] or {}).get("slow"):
                single["download"]["actions"] = [*single["download"]["actions"], "smaller"]
        elif self.api._gpu_first_run():
            page["model"] = self.api._gpu_model(live, speech)
        return page

    @staticmethod
    def _mac_link():
        if sys.platform != "darwin":
            return None
        from .. import mac_app  # noqa: PLC0415

        return mac_app.current

    def _mac_access(self) -> dict | None:
        link = self.api._mac_link()
        access = getattr(link, "access", None)
        return dict(access) if isinstance(access, dict) else None

    def start_access(self, body: dict) -> dict:
        """Ask Flow.app to ask macOS for one permission, or to relaunch Flow."""
        from .. import mac_app  # noqa: PLC0415

        which = body.get("which")
        link = self.api._mac_link()
        if link is None:
            raise ApiError("Only Flow.app asks for Mac permissions")
        if which == "relaunch":
            link.emit("relaunch")
        elif which in mac_app.ACCESS:
            link.emit("ask", which)
        else:
            raise ApiError("Unknown permission")
        return self.api.start_page({})

    def _send_word(self) -> str:
        """The word that ends a hands-free utterance, defaulting to the shipped one.

        `SEND_WORD` is the fallback rather than a display of it: a first run with no
        profile still has to tell the truth, and the shipped default is the word that is
        actually going to work.
        """
        from ..edits import SEND_WORD

        words = getattr(self.session, "send_words", None)
        if isinstance(words, (tuple, list)) and words and isinstance(words[0], str):
            return words[0]
        return SEND_WORD

    def start_listen(self, body: dict) -> dict:
        """The microphone test: start listening, or stop."""
        task = self.api.home.voice.listen
        action = body.get("action")
        if action == "start":
            busy = self.api.home.voice.busy()
            if busy and not task.busy:
                raise ApiError(busy)
            why = task.start()
            if why:
                raise ApiError(why)
        elif action == "stop":
            task.stop()
        else:
            raise ApiError("the action is start or stop")
        return self.api.start_page({})

    def start_mic(self, body: dict) -> dict:
        """Choose the microphone from the first run, with the test listening to it after.

        The test is stopped — its stream closed — before the switch, because a switch
        refreshes PortAudio and that is only safe with no stream open (`Mic.use`).
        """
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise ApiError("a microphone is named by its name")
        task = self.api.home.voice.listen
        was_listening = task.busy
        task.stop()
        if not self.api._call(lambda: self.api.session.set_microphone(name or None)):
            raise ApiError("the microphone did not change - the note on the pill says why")
        if was_listening:
            task.start()
        return self.api.start_page({})

    def _gpu_first_run(self) -> bool:
        """Whether this launch's model step is Parakeet's GPU build and not Whisper's pair.

        `Home.gpu_auto` is `--engine auto`'s own answer for the launch, and a person who has
        since said no (`_cancel_download`, or choosing Whisper) has a saved "whisper" and
        gets Whisper's step back. Nothing here re-derives the precedence.
        """
        saved = getattr(self.api.profile, "engine", "") if self.api.profile is not None else ""
        return bool(self.api.home.gpu_auto) and saved in ("", "parakeet")

    def _gpu_model(self, live: dict, speech: dict) -> dict:
        """`start_page`'s model step on a PC where Parakeet's GPU build is the engine.

        One model does the preview and the pasted words, so the page draws one line
        (`single`). Its download is the job the background fetch started - read, never
        started a second time - and "ready" is the build being installed. The smaller
        alternative is the CPU Whisper pair, as everywhere else.
        """
        from .. import parakeet
        from ..asr import default_models
        from .models import PARAKEET_GPU, complete

        row = next(m for m in speech["models"] if m["name"] == PARAKEET_GPU.name)
        job = self.api.home.models.downloads.jobs().get(PARAKEET_GPU.name)
        shown = {"name": PARAKEET_GPU.name, "installed": bool(row["installed"]),
                 "size_text": row["size_text"], "speed": row["speed"],
                 "download": row["download"]}
        small = default_models("cpu")
        missing = sum(BY_NAME[n].size for n in small if not complete(BY_NAME[n].repo))
        return {
            "partial": shown, "final": shown, "single": True,
            "ready": shown["installed"],
            "downloading": job is not None and job.state == "running",
            "loaded": bool(live["loaded"]) and live["engine"] == "parakeet",
            "loading": speech["loading"],
            "device": parakeet.gpu_backend()[0] or speech["device"],
            "gpu": speech["gpu"],
            "measured_on": speech["measured_on"],
            "alternative": {"partial": small[0], "final": small[1],
                            "size_text": human(missing) if missing else ""},
        }

    def start_models(self, body: dict) -> dict:
        """Get the speech models ready: the ones this PC will use, or the smaller pair.

        "download" fetches whichever of the session's own models are missing — without
        pinning them, so a later GPU still gets what suits it — and warms the session
        once they are all here. "smaller" is a choice, and is saved as one, through the
        Models page's own route. "cancel" stops what is downloading.
        """
        action = body.get("action")
        if action in ("pause", "resume", "keep"):
            name = body.get("name")
            if name not in SPECS:
                raise ApiError("name the model download")
            changed = (self.api.home.models.downloads.pause(name) if action == "pause"
                       else self.api.home.models.downloads.resume(name) if action == "resume"
                       else self.api.home.models.downloads.keep_going(name))
            if not changed:
                raise ApiError("that download is not in a state for this action")
            return self.api.start_page({})
        if getattr(self.api.home, "build_choices", ()):
            if action == "download":
                self.api._call(lambda: self.api.home.stage_build(self.api.home.default_build))
            elif action == "smaller" and self.api.home.default_build != "int8" \
                    and "int8" in self.api.home.build_choices:
                self.api._call(lambda: self.api.home.stage_build("int8"))
            elif action == "cancel":
                self.api._call(self.api.home.cancel_build)
            else:
                raise ApiError("the action is download, a validated smaller build or cancel")
            return self.api.start_page({})
        names = self.api._call(lambda: getattr(getattr(self.api.session, "asr", None), "names", None))
        names = names if isinstance(names, tuple) else ()
        from .models import PARAKEET_GPU, complete

        if self.api._gpu_first_run() and action in ("download", "cancel"):
            # Parakeet's GPU build is this launch's model: the same download the background
            # fetch started (`start` returns the running job rather than a second one), with
            # the same switch when it lands. Whisper's `warm` is not this engine's business.
            if action == "download":
                from .. import parakeet

                if parakeet.model_present("gpu"):
                    warm = getattr(self.api.session, "warm", None)
                    if callable(warm):
                        self.api._call(warm)
                else:
                    self.api.home.models.downloads.start(PARAKEET_GPU, then_use="engine")
            else:
                self.api._cancel_download(PARAKEET_GPU)
            return self.api.start_page({})
        if action == "download":
            missing = [BY_NAME[n] for n in names if n in BY_NAME and not complete(BY_NAME[n].repo)]
            if missing:
                self.api.home.warm_when_ready = True
                for spec in missing:
                    self.api.home.models.downloads.start(spec)
            else:
                warm = getattr(self.api.session, "warm", None)
                if callable(warm):
                    self.api._call(warm)
        elif action == "smaller":
            from ..asr import default_models

            partial, final = default_models("cpu")
            if self.api._gpu_first_run():
                # Asking for the smaller Whisper pair declines the Parakeet build, the way
                # cancelling its download does.
                self.api._cancel_download(PARAKEET_GPU)
                self.api._remember_whisper()
            self.api.model_use({"partial": partial, "final": final})
        elif action == "cancel":
            self.api.home.warm_when_ready = False
            for name in names:
                if name in BY_NAME:
                    self.api.home.models.downloads.cancel(name)
        else:
            raise ApiError("the action is download, smaller or cancel")
        return self.api.start_page({})

    def start_step(self, body: dict) -> dict:
        records = self.api.home.firstrun
        if records is None:
            raise ApiError("the first run needs a profile")
        step, action = body.get("step"), body.get("action")
        if step != records.public()["current"]:
            raise ApiError("finish the first-run steps in order")

        def failed(code: str) -> dict:
            records.record(step, "failed", code)
            return self.api.start_page({})

        if action == "skip":
            records.record(step, "skipped")
        elif step == "welcome" and action == "continue":
            records.record(step, "passed")
        elif step == "permissions" and action == "verify":
            access = self.api._mac_access()
            if sys.platform == "darwin" and not access_all(access):
                return failed("permission_off")
            records.record(step, "passed")
        elif step == "keys" and action == "pressed":
            expected = self.api._shortcut_names()["dictate"]
            if not expected or _key_name(_shortcut(body)) != _key_name(expected):
                return failed("key_mismatch")
            records.record(step, "passed")
        elif step == "mic" and action == "verify":
            from ..audio import input_devices

            listen = self.api.home.voice.listen
            error = listen.error.lower()
            if not input_devices():
                return failed("mic_gone")
            if "busy" in error or "in use" in error or "another app" in error:
                return failed("mic_busy")
            if listen.state == "failed":
                return failed("mic_open_failed")
            if not listen.heard:
                return failed("mic_silent")
            records.record(step, "passed")
        elif step == "languages" and action == "save":
            self.api.set_languages({"selected": body.get("selected")})
            records.record(step, "passed")
        elif step == "style" and action == "choose":
            key = body.get("key")
            self.api.set_writing({"default": key})
            app = body.get("app")
            if app is not None:
                if not isinstance(app, str) or not app.strip():
                    raise ApiError("name the app this style is for")
                self.api.set_app({"exe": app, "kind": key})
            records.record(step, "passed")
        elif step == "practice" and action == "land":
            chain = self.api.home.voice.chain.public()
            if chain["state"] != "done" or not chain["practice"]:
                return failed("practice_not_landed")
            records.record(step, "landed")
        elif step == "practice" and action == "refine":
            if records.public()["last"].get("outcome") != "landed":
                return failed("practice_not_landed")
            task = self.api.home.voice.chain
            key = body.get("key")
            if key not in self.api._need_profile().style_keys():
                raise ApiError("that is not one of your styles")
            def complete(text, error):
                task.refined(text, error)
                if text is not None:
                    records.record(step, "passed")
                else:
                    records.record(step, "failed", "practice_refine_failed")

            started = self.api._call(lambda: task.refine(key, complete))
            if not started:
                return failed("practice_refine_failed")
        elif step == "history" and action == "choose":
            self.api.history_choice({"choice": body.get("choice")})
            records.record(step, "passed")
        else:
            raise ApiError("that is not an action for this first-run step")
        return self.api.start_page({})

    def start_done(self, body: dict) -> dict:
        """The first run is over — finished or skipped. It does not open again.

        Whatever the steps left listening is stopped: a first run closed half-way
        through a tuning must not keep the pill's microphone.
        """
        profile = self.api._need_profile()
        self.api.home.voice.listen.stop()
        self.api.home.voice.tune.cancel()
        self.api.home.voice.chain.cancel()
        if body.get("skipped") is True and self.api.home.firstrun is not None:
            self.api.home.firstrun.skip_remaining()

        def apply() -> bool:
            profile.welcomed = True
            return profile.save()

        if not self.api._call(apply):
            raise ApiError(f"could not save {profile.path}")
        return self.api.start_page({})

class SettingsService:
    METHODS = ('settings', '_speech_card', '_owned_bindings', 'recorder_validate', '_refresh_hold', 'record_shortcut', '_recorded_value', '_assign_recorded', 'settings_build', 'report_preview', 'set_this_mac', 'set_mic_order', '_languages', 'set_languages', 'set_theme', 'set_mic', 'set_gesture', 'set_hotkey', 'set_chord', 'set_ask_chord', 'set_send', 'set_workspace', 'add_workspace', '_switch_workspace', 'forget_workspace', 'set_read_answers', 'set_warm', 'set_check_update', 'set_flows', 'set_app', '_styles_changed', 'set_style', 'new_style', 'set_lens', 'new_lens', 'set_writing', 'update')

    def __init__(self, api) -> None:
        self.api = api

    def settings(self, _body: dict) -> dict:
        from ..audio import input_devices

        s = self.api.session
        profile = self.api.profile
        hotkeys = self.api.home.hotkeys
        chord = getattr(hotkeys, "chord", None) if hotkeys is not None else None
        ask_chord = getattr(hotkeys, "ask_chord", None) if hotkeys is not None else None

        def read() -> dict:
            mic = getattr(s, "mic", None)
            return {
                "current": getattr(mic, "device_name", "") or "",
                "last_silent_blocks": getattr(self.api.home.surface, "last_silent_blocks", None),
                # A device index with no name behind it came from `--device`: the page
                # says so, because that is the one choice this page did not make.
                "flag": (getattr(mic, "pinned", None) is not None
                         and not getattr(mic, "want", None)),
                "workspace": getattr(s, "workspace", None),
                "agent": getattr(s, "provider", "") or "",
                "read_answers": not bool(getattr(s, "muted", True)),
            }

        live = self.api._call(read)
        chosen = getattr(hotkeys, "chosen", {}) if hotkeys is not None else {}
        overrides = getattr(profile, "hotkeys", {}) if profile is not None else {}
        table = getattr(hotkeys, "shortcuts", None) if hotkeys is not None else None
        notes = dict(getattr(table, "clashes", {}) or {})
        for action in getattr(table, "voiceover", ()) or ():
            notes[action] = ("off while VoiceOver runs: it uses Control+Option, and Flow "
                             "gives those keys back until it stops")
        rows = [{"action": action, "label": label, "shortcut": chosen.get(action, ""),
                 "override": overrides.get(action, "") if isinstance(overrides.get(action), str)
                 else "", "note": notes.get(action, "")}
                for action, label in HOTKEY_LABELS.items()]
        mic_order = list(getattr(profile, "mic_order", []) or []) if profile is not None else []
        devices = input_devices()
        if live["current"] and all(dev["name"] != live["current"] for dev in devices):
            devices.append({"index": -1, "name": live["current"], "default": True})
        devices.sort(key=lambda dev: (mic_order.index(dev["name"])
                                      if dev["name"] in mic_order else len(mic_order),
                                      not dev.get("default", False), dev["name"]))
        listen = self.api.home.voice.listen.public()
        paths = {
            "settings": str(profile.path.parent) if profile is not None else "",
            "trace": str(Path(self.api.home.trace_path).parent) if self.api.home.trace_path else "",
            "lexicon": str(self.api.home.lexicon_path or ""),
        }
        return {
            "mic": {
                "devices": [{**dev, "level_db": listen.get("level_db", -90)
                             if dev["name"] == (listen.get("device") or live["current"]) else -90,
                             "listening": listen.get("state") == "listening"
                             and dev["name"] == (listen.get("device") or live["current"])}
                            for dev in devices],
                "order": mic_order,
                "listen": listen,
                "current": live["current"],
                "chosen": getattr(profile, "mic_device", None) if profile is not None else None,
                "flag": live["flag"],
                "last_silent_blocks": live["last_silent_blocks"],
            },
            "shortcuts": {
                "available": hotkeys is not None,
                "lite": bool(self.api.home.lite),
                "chord": {
                    "keys": getattr(profile, "chord", "") if profile is not None else "",
                    "active": chord is not None,
                    "describe": chord.describe() if chord is not None else "",
                    "gesture": getattr(chord, "gesture", None)
                    or (getattr(profile, "gesture", "hold") if profile is not None else "hold"),
                },
                "ask_chord": {
                    "keys": getattr(profile, "ask_chord", "") if profile is not None else "",
                    "active": ask_chord is not None,
                    "describe": ask_chord.describe() if ask_chord is not None else "",
                },
                "hotkeys": rows,
            },
            "send": {
                "word": s.send_words[0],
                "enter_word": s.send_words[1],
                "presets": list(SEND_WORD_PRESETS),
                "pastes": bool(getattr(s, "pastes", True)),
            },
            "workspaces": {
                "current": live["workspace"],
                "recent": list(getattr(profile, "workspaces", []) or []) if profile else [],
            },
            "ask": {"read_answers": live["read_answers"],
                    "speaks": getattr(s, "speaker", None) is not None},
            "startup": {
                "warm": bool(getattr(profile, "warm", True)) if profile else True,
                # Read the same way `warm` is - through getattr, defaulting to the safe
                # answer when there is no profile at all, which is what a demo or a
                # `--no-profile` launch hands this page. Off is the answer that can
                # never be wrong about somebody's privacy.
                "check": bool(getattr(profile, "check_update", False)) if profile else False,
            },
            # No "design" and no "classic" here since 2026-11-23: Flow has one pill
            # (decisions.md, "One surface"), so the page has no Design row to draw, no
            # Classic panel to size or place, and no route for either.
            # Whether Refine and Ask raise a panel while you talk (the earlier flow).
            "flows": {"panel": bool(getattr(profile, "panel_flows", False)) is True
                      if profile is not None else False},
            "apps": _app_rows(profile),
            "writing": _writing(profile),
            "style_shortcuts": dict(getattr(profile, "style_shortcuts", {}) or {}) if profile else {},
            "lenses": _lenses(profile),
            "paths": paths,
            "profile": profile is not None,
            "theme": getattr(profile, "theme", "light") if profile is not None else "light",
            "version": version(),
            "history": self.api._history_state(),
            "languages": self.api._languages(),
            "recorder": {"undo": getattr(self.api.home, "recorder_undo_token", None)},
            "speech_model": self.api._speech_card(),
            "agent": {"current": live["agent"],
                      "label": AGENT_NAMES.get(live["agent"], live["agent"] or "None"),
                      "choices": ["auto"] + [c.name for c in _api.available()]},
            "projects": {"current": live["workspace"],
                         "recent": list(getattr(profile, "workspaces", []) or []) if profile else []},
            "updates": {"version": version(),
                        "ready": getattr(self.api.home, "update_ready", None) or _update_ready(),
                        "check": bool(getattr(profile, "check_update", False)) if profile else False},
            "this_mac": {
                "sounds": bool(getattr(profile, "sounds", False)) if profile else False,
                "pause_media": bool(getattr(profile, "pause_media", False)) if profile else False,
                "ignored_apps": list(getattr(profile, "ignored_apps", []) or []) if profile else [],
                "sound_files": ["start.wav", "stop.wav"],
            },
        }

    def _speech_card(self) -> dict:
        asr = getattr(self.api.session, "asr", None)
        engine = getattr(asr, "engine", "") or ""
        variant = getattr(asr, "variant", "") or getattr(self.api.profile, "speech_build", "") \
            if self.api.profile is not None else getattr(asr, "variant", "") or ""
        names = getattr(asr, "names", ()) if engine == "whisper" else ()
        active = variant or (names[-1] if names else ENGINE_NAMES.get(engine, engine or "Speech model"))
        spec = BY_VARIANT.get(variant)
        choices = list(getattr(self.api.home, "build_choices", ()) or ())
        return {"active": active, "engine": engine,
                "state": "loading" if getattr(asr, "loading", False)
                else "ready" if getattr(asr, "loaded", False) else "not loaded",
                "size_text": human(spec.size) if spec is not None else "",
                "choices": choices if len(choices) >= 2 else [],
                "show_selector": len(choices) >= 2}

    def _owned_bindings(self) -> list[str]:
        profile = self.api.profile
        if profile is None:
            return []
        return [profile.chord, profile.ask_chord,
                *getattr(profile, "hotkeys", {}).values(),
                *getattr(profile, "style_shortcuts", {}).values()]

    def recorder_validate(self, body: dict) -> dict:
        from ..recorder import validate

        action = body.get("action", "")
        return validate(_shortcut(body), platform=body.get("platform"),
                        owned=self.api._owned_bindings(),
                        allow_modifier_only=action in ("dictate", "ask"))

    def _refresh_hold(self, action: str) -> bool:
        if action not in ("dictate", "ask"):
            return True
        hotkeys = self.api.home.hotkeys
        if hotkeys is None:
            return True
        from ..recorder import BUTTONS

        shortcut = self.api._recorded_value(action)
        attr = "chord" if action == "dictate" else "ask_chord"
        previous = getattr(hotkeys, attr, None)
        ask = action == "ask"
        if shortcut in BUTTONS:
            from ..buttons import button_hold

            new = button_hold(hotkeys.presses, shortcut, ask=ask)
            new.start()
        elif sys.platform == "darwin":
            from ..keys_mac import MacChord, parse_chord

            mods, _why = parse_chord(shortcut)
            if mods is None:
                return False
            new = MacChord(hotkeys.presses, mods, gesture="hold", action="ask" if ask else "talk",
                           end_action="ask-end" if ask else "talk-end",
                           break_action="ask-break" if ask else "talk-break",
                           toggle_action="ask-toggle" if ask else "toggle")
            new.installed = True
        else:
            from ..hotkey import ASK_ACTIONS, Chord, parse_chord

            mods, _why = parse_chord(shortcut)
            if mods is None:
                return False
            options = ASK_ACTIONS if ask else {"gesture": getattr(self.api.profile, "gesture", "hold")}
            new = Chord(hotkeys.presses, mods, **options)
            if not new.start():
                return False
        setattr(hotkeys, attr, new)
        mouse = getattr(hotkeys, "button_hook", None)
        if mouse is not None:
            mouse.listeners = [listener for listener in mouse.listeners if listener is not previous]
            if shortcut in BUTTONS:
                mouse.listeners.append(new)
        if previous is not None:
            previous.stop()
        return True

    def record_shortcut(self, body: dict) -> dict:
        import secrets

        from ..recorder import validate

        profile = self.api._need_profile()
        if "undo" in body:
            token = body.get("undo")
            previous = getattr(self.api.home, "recorder_undo", {}).get(token)
            if previous is None:
                raise ApiError("that recording has already been undone or is too old")
            action, shortcut = previous

            def restore() -> None:
                self.api._assign_recorded(action, shortcut)

            self.api._call(restore)
            self.api._save()
            if not self.api._refresh_hold(action):
                raise ApiError("the previous hold could not be restored; restart Flow to use it")
            self.api.home.recorder_undo.pop(token, None)
            self.api.home.recorder_undo_token = None
            self.api._refresh_style_keys()
            return self.api.settings({})
        action = body.get("action")
        if action not in ("dictate", "ask", *HOTKEY_LABELS) \
                and not str(action).startswith("style:"):
            raise ApiError("record the Dictate or Ask hold, a Flow shortcut, or a style key")
        result = validate(_shortcut(body), owned=self.api._owned_bindings(),
                          allow_modifier_only=action in ("dictate", "ask"))
        if not result["accepted"]:
            return {**self.api.settings({}), "recorder": {"undo": None, **result}}
        previous = self.api._recorded_value(action)

        def apply() -> None:
            self.api._assign_recorded(action, result["binding"])

        self.api._call(apply)
        self.api._save()
        if not self.api._refresh_hold(action):
            self.api._call(lambda: self.api._assign_recorded(action, previous))
            self.api._save()
            raise ApiError("that hold could not start; the previous one is still active")
        token = secrets.token_urlsafe(18)
        if not hasattr(self.api.home, "recorder_undo"):
            self.api.home.recorder_undo = {}
        self.api.home.recorder_undo = {token: (action, previous)}
        self.api.home.recorder_undo_token = token
        self.api._refresh_style_keys()
        page = self.api.settings({})
        page["recorder"].update(result)
        return page

    def _recorded_value(self, action: str) -> str:
        if action == "dictate":
            return self.api.profile.chord
        if action == "ask":
            return self.api.profile.ask_chord
        if action in HOTKEY_LABELS:
            return getattr(self.api.profile, "hotkeys", {}).get(action, "")
        return getattr(self.api.profile, "style_shortcuts", {}).get(action.split(":", 1)[1], "")

    def _assign_recorded(self, action: str, shortcut: str) -> None:
        if action == "dictate":
            self.api.profile.chord = shortcut
        elif action == "ask":
            self.api.profile.ask_chord = shortcut
        elif action in HOTKEY_LABELS:
            table = dict(self.api.profile.hotkeys)
            if shortcut:
                table[action] = shortcut
            else:
                table.pop(action, None)
            self.api.profile.hotkeys = table
        else:
            key = action.split(":", 1)[1]
            if key not in self.api.profile.style_keys():
                raise ApiError("that is not one of your styles")
            table = dict(self.api.profile.style_shortcuts)
            if shortcut:
                table[key] = shortcut
            else:
                table.pop(key, None)
            self.api.profile.style_shortcuts = table

    def settings_build(self, body: dict) -> dict:
        self.api.model_build(body)
        return self.api.settings({})

    def report_preview(self, _body: dict) -> dict:
        from .report import build

        return {"text": build(self.api.home, self.api._mac_access()), "previewed": True}

    def set_this_mac(self, body: dict) -> dict:
        profile = self.api._need_profile()
        ignored = body.get("ignored_apps", getattr(profile, "ignored_apps", []))
        if not isinstance(ignored, list) or len(ignored) > 64 \
                or any(not isinstance(app, str) or not app.strip() or len(app) > 80
                       or "/" in app or "\\" in app for app in ignored):
            raise ApiError("name the apps Flow ignores, one at a time")

        def apply() -> None:
            if "sounds" in body:
                profile.sounds = bool(body["sounds"])
            if "pause_media" in body:
                profile.pause_media = bool(body["pause_media"])
            profile.ignored_apps = list(dict.fromkeys(app.strip().lower() for app in ignored))

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_mic_order(self, body: dict) -> dict:
        names = body.get("names")
        if not isinstance(names, list) or len(names) > 32 \
                or any(not isinstance(name, str) or not name.strip() for name in names) \
                or len(set(names)) != len(names):
            raise ApiError("order the microphones by name, without duplicates")
        profile = self.api._need_profile()
        self.api._call(lambda: setattr(profile, "mic_order", list(names)))
        self.api._save()
        return self.api.settings({})

    def _languages(self) -> dict:
        selected = list(getattr(self.api.profile, "languages", languages.CODES)) \
            if self.api.profile is not None else list(languages.CODES)
        return {
            "choices": [{"code": code, "name": name, "selected": code in selected}
                        for code, name in languages.CHOICES],
            "selected": selected,
            "narrows_detection": languages.NARROWS_DETECTION,
            "note": languages.NARROWING_NOTE,
            "unsupported": languages.UNSUPPORTED_NOTE,
        }

    def set_languages(self, body: dict) -> dict:
        selected = body.get("selected")
        if not isinstance(selected, list) or not selected \
                or any(code not in languages.CODES for code in selected) \
                or len(set(selected)) != len(selected):
            raise ApiError("choose one or more of the 25 languages")
        profile = self.api._need_profile()
        self.api._call(lambda: setattr(profile, "languages",
                                   [code for code in languages.CODES if code in selected]))
        self.api._save()
        return self.api.settings({})

    def set_theme(self, body: dict) -> dict:
        theme = body.get("theme")
        if theme not in ("light", "dark", "system"):
            raise ApiError("the theme is light, dark or system")
        profile = self.api._need_profile()
        self.api._call(lambda: setattr(profile, "theme", theme))
        self.api._save()
        return self.api.settings({})

    def set_mic(self, body: dict) -> dict:
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise ApiError("a microphone is named by its name")
        if not self.api._call(lambda: self.api.session.set_microphone(name or None)):
            raise ApiError("the microphone did not change - the note on the pill says why")
        return self.api.settings({})

    def set_gesture(self, body: dict) -> dict:
        gesture = body.get("gesture")
        if gesture not in ("hold", "toggle"):
            raise ApiError("the gesture is hold or toggle")
        chord = getattr(self.api.home.hotkeys, "chord", None) if self.api.home.hotkeys else None
        profile = self.api._need_profile()

        def apply() -> None:
            # The same one-line change `ui.Pill._gesture_menu` makes: the hook reads the
            # attribute on every key event, so assigning it is the whole switch.
            if chord is not None:
                chord.gesture = gesture
            profile.gesture = gesture

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_hotkey(self, body: dict) -> dict:
        action = body.get("action")
        shortcut = _shortcut(body)
        if action not in HOTKEY_LABELS:
            raise ApiError("there is no shortcut by that name")
        if not isinstance(shortcut, str):
            raise ApiError("a shortcut is written like ctrl+alt+space")
        shortcut = shortcut.strip().lower()
        profile = self.api._need_profile()
        if shortcut:
            parse = _hotkey_module("parse")
            if parse is not None:
                binding, why = parse(shortcut)
                if binding is None:
                    raise ApiError(f"{shortcut}: {why}")

        def apply() -> None:
            table = dict(profile.hotkeys)
            if shortcut:
                table[action] = shortcut
            else:
                table.pop(action, None)
            profile.hotkeys = table

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_chord(self, body: dict) -> dict:
        keys = body.get("keys", "")
        if not isinstance(keys, str):
            raise ApiError(f"the chord is written like {CHORD_EXAMPLE}")
        keys = keys.strip().lower()
        profile = self.api._need_profile()
        if keys:
            parse_chord = _hotkey_module("parse_chord")
            if parse_chord is not None:
                mods, why = parse_chord(keys)
                if mods is None:
                    raise ApiError(f"{keys}: {why}")
                ask, _why = parse_chord(getattr(profile, "ask_chord", "") or "")
                if ask is not None and ask == mods:
                    raise ApiError(f"{keys}: those are the Ask keys - one press would "
                                   "start both")

        def apply() -> None:
            profile.chord = keys

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_ask_chord(self, body: dict) -> dict:
        """Ask's keys, as `set_chord` sets the talk keys: judged by `parse_chord`, empty
        for off, applied at the next start. The talk keys' own shape is refused — one
        press would start both holds."""
        keys = body.get("keys", "")
        if not isinstance(keys, str):
            raise ApiError(f"the Ask keys are written like {ASK_CHORD_EXAMPLE}")
        keys = keys.strip().lower()
        profile = self.api._need_profile()
        if keys:
            parse_chord = _hotkey_module("parse_chord")
            if parse_chord is not None:
                mods, why = parse_chord(keys)
                if mods is None:
                    raise ApiError(f"{keys}: {why}")
                talk, _why = parse_chord(getattr(profile, "chord", "") or "")
                if talk is not None and talk == mods:
                    raise ApiError(f"{keys}: those are the talk keys - one press would "
                                   "start both")

        def apply() -> None:
            profile.ask_chord = keys

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_send(self, body: dict) -> dict:
        word = body.get("word")
        profile = self.api._need_profile()
        # The presets only, as the menu offers: each passed the 0-of-580 corpus gate that
        # "boom" did (`edits.SEND_WORD_PRESETS`), and a word typed into a box cannot be
        # measured before it is live. A word already set by hand is kept, not refused.
        if word not in SEND_WORD_PRESETS and word != profile.send_word:
            raise ApiError("choose one of the listed words - each was tested so it does not "
                           "fire by accident")

        def apply() -> None:
            profile.send_word = word
            profile.send_enter_word = enter_word(word)

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_workspace(self, body: dict) -> dict:
        path = body.get("path")
        if path is not None and not isinstance(path, str):
            raise ApiError("a workspace is a folder path")
        if path and not Path(path).is_dir():
            raise ApiError(f"{path} is not a folder on {HERE}")
        self.api._switch_workspace(path or None)
        return self.api.settings({})

    def add_workspace(self, body: dict) -> dict:
        path = body.get("path")
        if path in (None, ""):
            path = pick_folder()
            if not path:
                return self.api.settings({})
        if not isinstance(path, str) or not Path(path).is_dir():
            raise ApiError(f"{path} is not a folder on {HERE}")
        self.api._switch_workspace(path)
        return self.api.settings({})

    def _switch_workspace(self, path: str | None) -> None:
        """Move Ask to `path`, or say that it stayed.

        `Session.set_workspace` answers False both for the folder it is already in, which
        is no refusal at all, and for a switch it refused — the folder has gone, or an
        answer is still in flight — with a note on the pill saying which. Only the second
        is an error here: the page must not report a change that the next question will
        not be grounded in.
        """
        from ..profile import path_key

        s = self.api.session

        def switch() -> bool:
            return bool(s.set_workspace(path)) or \
                path_key(getattr(s, "workspace", None)) == path_key(path)

        if not self.api._call(switch):
            raise ApiError("the workspace did not change - the note on the pill says why")

    def forget_workspace(self, body: dict) -> dict:
        path = body.get("path")
        profile = self.api._need_profile()
        from ..profile import path_key

        def apply() -> None:
            profile.workspaces = [w for w in profile.workspaces if path_key(w) != path_key(path)]

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_read_answers(self, body: dict) -> dict:
        """Whether Ask's answers are read aloud (decisions.md 2026-11-24). Off by
        default; the same switch as the Voice page's mute, remembered in the profile."""
        want = bool(body.get("on"))
        s = self.api.session
        if getattr(s, "speaker", None) is None:
            raise ApiError(f"spoken replies are not available on {HERE}")
        self.api._call(lambda: s.toggle_speech() if (not bool(s.muted)) != want else None)
        return self.api.settings({})

    def set_warm(self, body: dict) -> dict:
        profile = self.api._need_profile()
        want = bool(body.get("on"))

        def apply() -> None:
            profile.warm = want

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_check_update(self, body: dict) -> dict:
        """Turn the startup update check on or off, and save it.

        A separate handler from `set_warm` rather than another key on it, because the two
        are not the same kind of setting and the difference is the whole reason this one
        defaults off: `warm` decides whether this machine spends CPU, and `check` decides
        whether it opens a connection to somebody else's. Saving it is the moment the
        promise changes, so it goes through `_call` like any other write rather than
        being applied to the object behind the bridge's back.

        Takes effect on the next launch, and says so in the page text rather than here:
        the thread is started in `__main__` before this page can exist, so nothing this
        handler does can reach the check that already ran or not run.
        """
        profile = self.api._need_profile()
        want = bool(body.get("on"))

        def apply() -> None:
            profile.check_update = want

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_flows(self, body: dict) -> dict:
        """Turn the earlier panel flow on or off, now: the pill on screen is told as
        well as the profile, so the next hold is already the flow that was chosen."""
        profile = self.api._need_profile()
        panel = body.get("panel")
        if not isinstance(panel, bool):
            raise ApiError("say true or false")
        surface = self.api.home.surface
        session = self.api.session

        def apply() -> None:
            profile.panel_flows = panel
            # Only a surface that has the flow is told. The shipped surface has no
            # such attribute and keeps its own.
            if surface is not None and hasattr(type(surface), "panel_flows"):
                surface.panel_flows = panel
                session.refine_says_more = panel
                session.refine_lands = not panel

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_app(self, body: dict) -> dict:
        """One program's two settings: the kind Refine writes there, and an extra
        instruction for it. Each is changed only when the request names it, so the
        page's kind picker cannot wipe an instruction and the reverse.

        An instruction that is absent keeps its old meaning - remove the entry - only
        when no kind is named either, which is the request every caller made before
        kinds existed.
        """
        profile = self.api._need_profile()
        exe = str(body.get("exe") or "").strip().lower()
        text = body.get("instruction")
        kind = body.get("kind")
        if not exe.endswith(".exe") or len(exe) > 80 or "\\" in exe or "/" in exe:
            raise ApiError("name the program as its file is called, like code.exe")
        if text is not None and (not isinstance(text, str) or len(text) > 400):
            raise ApiError("keep the instruction to a sentence or two")
        if kind is not None and kind not in ("", kinds.AUTO) and not kinds.valid(kind):
            raise ApiError("that is not one of your styles")

        def apply() -> None:
            if text is not None or kind is None:
                table = dict(profile.apps)
                if text and text.strip():
                    table[exe] = text.strip()
                else:
                    table.pop(exe, None)
                profile.apps = table
            if kind is not None:
                chosen = dict(getattr(profile, "kinds", {}) or {})
                if kinds.valid(kind):
                    chosen[exe] = kind
                else:
                    # "" and "auto" both mean: let Flow work it out from the window.
                    chosen.pop(exe, None)
                profile.kinds = chosen

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def _styles_changed(self) -> None:
        """A style was added, renamed or deleted: every caller of `kinds` sees it now."""
        kinds.register(getattr(self.api.profile, "styles", None))

    def set_style(self, body: dict) -> dict:
        """Change one style (decisions.md 2026-11-24): its instructions, a built-in back
        to the original, one of yours renamed, or one of yours deleted.

        A deleted style that was selected, or chosen for a program, falls back to Prompt
        there, as `kinds.resolve` would read it anyway - said by the page, not guessed.
        """
        profile = self.api._need_profile()
        key = body.get("key")
        text, name = body.get("instructions"), body.get("name")
        if key not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if text is not None and (not isinstance(text, str) or not text.strip()
                                 or len(text) > STYLE_MAX):
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        builtin = key in kinds.ORDER
        if name is not None:
            if builtin:
                raise ApiError("a built-in style keeps its name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > kinds.NAME_MAX:
                raise ApiError(f"give it a name of at most {kinds.NAME_MAX} characters")
        if body.get("delete") and builtin:
            raise ApiError("a built-in style cannot be deleted - put it back to the original")

        def apply() -> None:
            if body.get("delete"):
                profile.styles = [e for e in profile.styles if e["key"] != key]
                profile.kinds = {exe: k for exe, k in profile.kinds.items() if k != key}
                profile.style_used.pop(key, None)
                if profile.refine_kind == key:
                    profile.refine_kind = kinds.PROMPT
                return
            if builtin:
                edits = dict(profile.style_edits)
                if body.get("reset"):
                    edits.pop(key, None)
                elif text is not None:
                    edits[key] = text.strip()
                profile.style_edits = edits
                return
            for entry in profile.styles:
                if entry["key"] == key:
                    if text is not None:
                        entry["instructions"] = text.strip()
                    if name is not None:
                        entry["name"] = " ".join(name.split())

        self.api._call(apply)
        self.api._styles_changed()
        self.api._save()
        return self.api.settings({})

    def new_style(self, body: dict) -> dict:
        """A style of your own: a name you can pick it by, and instructions."""
        profile = self.api._need_profile()
        name, text = body.get("name"), body.get("instructions")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > kinds.NAME_MAX:
            raise ApiError(f"give it a name of at most {kinds.NAME_MAX} characters")
        if not isinstance(text, str) or not text.strip() or len(text) > STYLE_MAX:
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        if len(profile.styles) >= STYLES_MAX:
            raise ApiError(f"that is {STYLES_MAX} styles already - delete one first")
        clean = " ".join(name.split())
        if any(e["name"].lower() == clean.lower() for e in profile.styles) or any(
                kinds.KINDS[k].label.lower() == clean.lower() for k in kinds.ORDER):
            raise ApiError("there is a style with that name already")
        base = key = kinds.custom_key(clean)
        n = 2
        while key in profile.style_keys():
            key = f"{base}-{n}"
            n += 1

        def apply() -> None:
            profile.styles = [*profile.styles,
                              {"key": key, "name": clean, "instructions": text.strip()}]

        self.api._call(apply)
        self.api._styles_changed()
        self.api._save()
        return self.api.settings({})

    def set_lens(self, body: dict) -> dict:
        """Select a lens, change its instructions, put a built-in back, or rename or
        delete one of yours (decisions.md 2026-11-24). No lens has nothing to change."""
        profile = self.api._need_profile()
        key = body.get("key")
        text, name = body.get("instructions"), body.get("name")
        if key not in profile.lens_keys():
            raise ApiError("that is not one of your lenses")
        builtin = key in lenses.BUILT_IN
        if key == lenses.NONE and (text is not None or body.get("reset") or name is not None
                                   or body.get("delete")):
            raise ApiError("No lens is the plain answer - there is nothing to change")
        if text is not None and (not isinstance(text, str) or not text.strip()
                                 or len(text) > lenses.TEXT_MAX):
            raise ApiError(f"a lens needs instructions, at most {lenses.TEXT_MAX} characters")
        if name is not None:
            if builtin:
                raise ApiError("a built-in lens keeps its name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > lenses.NAME_MAX:
                raise ApiError(f"give it a name of at most {lenses.NAME_MAX} characters")
        if body.get("delete") and builtin:
            raise ApiError("a built-in lens cannot be deleted - put it back to the original")

        def apply() -> None:
            if body.get("select"):
                profile.lens = key
            if body.get("delete"):
                profile.lenses = [e for e in profile.lenses if e["key"] != key]
                profile.lens_used.pop(key, None)
                if profile.lens == key:
                    profile.lens = lenses.NONE
                return
            if builtin:
                edits = dict(profile.lens_edits)
                if body.get("reset"):
                    edits.pop(key, None)
                elif text is not None:
                    edits[key] = text.strip()
                profile.lens_edits = edits
                return
            for entry in profile.lenses:
                if entry["key"] == key:
                    if text is not None:
                        entry["instructions"] = text.strip()
                    if name is not None:
                        entry["name"] = " ".join(name.split())

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def new_lens(self, body: dict) -> dict:
        """A lens of your own: a name and how to look at a question."""
        profile = self.api._need_profile()
        name, text = body.get("name"), body.get("instructions")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > lenses.NAME_MAX:
            raise ApiError(f"give it a name of at most {lenses.NAME_MAX} characters")
        if not isinstance(text, str) or not text.strip() or len(text) > lenses.TEXT_MAX:
            raise ApiError(f"a lens needs instructions, at most {lenses.TEXT_MAX} characters")
        if len(profile.lenses) >= STYLES_MAX:
            raise ApiError(f"that is {STYLES_MAX} lenses already - delete one first")
        clean = " ".join(name.split())
        taken = [profile.lens_label(k).lower() for k in profile.lens_keys()]
        if clean.lower() in taken:
            raise ApiError("there is a lens with that name already")
        base = key = lenses.custom_key(clean)
        n = 2
        while key in profile.lens_keys():
            key = f"{base}-{n}"
            n += 1

        def apply() -> None:
            profile.lenses = [*profile.lenses,
                              {"key": key, "name": clean, "instructions": text.strip()}]

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def set_writing(self, body: dict) -> dict:
        """What Refine writes when no program's own entry decides it, and the name an
        email is signed with."""
        profile = self.api._need_profile()
        default, name = body.get("default"), body.get("name")
        if default is not None and default not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if name is not None and (not isinstance(name, str) or len(name.strip()) > NAME_MAX):
            raise ApiError(f"keep the name under {NAME_MAX} characters")

        def apply() -> None:
            if default is not None:
                profile.refine_kind = default
            if name is not None:
                profile.name = " ".join(name.split())

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def update(self, _body: dict) -> dict:
        line, ran = check_update()
        return {"line": line, "ran": ran}

class FlowWindowService:
    METHODS = ('open_flow_window',)

    def __init__(self, api) -> None:
        self.api = api

    def open_flow_window(self, body: dict) -> dict:
        tab = body.get("tab")
        item = body.get("item", "")
        if tab not in ("notes", "conversations") or not isinstance(item, str):
            raise ApiError("choose Notes or Conversations")
        window = getattr(self.api.home, "flow_window", None)
        if window is None:
            raise ApiError("the Flow window is not available in this session")
        self.api._call(lambda: window.open(tab, item))
        return {"ok": True}

# Home's API imports this module after its utility namespace is complete.
globals().update({name: value for name, value in vars(_api).items()
                  if name not in {"Api", "_page_services"}})

for _service in (TodayService, HistoryService, WritingService, AskService,
                 OnboardingService, SettingsService, FlowWindowService):
    SERVICES.register(_service)
