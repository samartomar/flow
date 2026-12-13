"""Cohesive page services behind Home's public API router."""

from __future__ import annotations

from . import api as _api
from .services import SERVICES
from .services.today import TodayService
from .services.onboarding import OnboardingService
from .services.ask import AskService
from .services.settings import SettingsService


from .services.history import HistoryService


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
