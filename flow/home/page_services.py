"""Cohesive page services behind Home's public API router."""

from __future__ import annotations

from . import api as _api
from .services import SERVICES
from .services.today import TodayService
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
