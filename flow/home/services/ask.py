"""Ask Home and conversation actions behind Home's public API router."""

from .. import api as _api
from . import SERVICES


def _home_when(at: float, now: float) -> str:
    days_ago = _api._days_ago(at, now)
    if days_ago <= 0:
        return time.strftime("%H:%M", time.localtime(at))
    if days_ago == 1:
        return "Yesterday"
    day = time.localtime(at)
    return f"{day.tm_mday} {time.strftime('%b', day)}"


@SERVICES.register
class AskService:
    METHODS = ('ask_page', 'ask_question', 'ask_new', 'ask_continue', 'ask_delete', '_answer', 'ask_note', 'ask_wrap', 'ask_say')

    def __init__(self, api) -> None:
        self.api = api

    def ask_page(self, body: dict) -> dict:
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
        live["turns"] = sum(e["kind"] == ASKED for e in live["exchanges"])
        live["when"] = _home_when(live["exchanges"][-1]["at"], now) if live["exchanges"] else ""
        live["exchanges"] = [_entry_view(e, now) for e in live["exchanges"]]
        live["workspace_leaf"] = _leaf(live["workspace"])
        live["ws_leaf"] = live["workspace_leaf"]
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
        lens_page = _lenses(self.api.profile)
        for lens in lens_page["lenses"]:
            drawn = {"architecture": ("Architect", "How it fits together, and what it touches."),
                     "business": ("Sceptic", "What could go wrong, and what was assumed."),
                     "none": ("Plain", "Short and direct.")}.get(lens["key"])
            if drawn:
                lens["label"], lens["summary"] = drawn
            else:
                lens["summary"] = lens["instructions"]
        selected = next((lens["label"] for lens in lens_page["lenses"]
                         if lens["key"] == lens_page["selected"]), "Plain")
        live["lens"] = selected
        history = {"choice": h.choice, "keeping": h.keeping, "days": h.days,
                   "paused": h.paused}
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
            "conversations": {"current": live, "count": 1 + len(past),
                              "past": [{**c, "ws_leaf": _leaf(c["ws"]), "turns": c["asked"],
                                        "when": _home_when(c["last"], now)} for c in past]},
            "lenses": lens_page,
            "history": history,
            "project": {"current": live["workspace"],
                        "recent": list(getattr(self.api.profile, "workspaces", []) or [])
                        if self.api.profile is not None else []},
            "shortcuts": self.api._shortcut_names(),
            "cli": live["cli"],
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


globals().update({name: value for name, value in vars(_api).items()
                  if name not in {"Api", "_page_services"}})
