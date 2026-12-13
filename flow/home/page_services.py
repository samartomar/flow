"""Cohesive page services behind Home's public API router."""

from __future__ import annotations

from . import api as _api
from .services import SERVICES
from .services.today import TodayService
from .services.onboarding import OnboardingService
from .services.settings import SettingsService


@SERVICES.register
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

@SERVICES.register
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

@SERVICES.register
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

@SERVICES.register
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
