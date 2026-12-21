"""Ask Home and conversation actions behind Home's public API router."""

from __future__ import annotations

import time

from ... import answer_styles, perspectives
from ...history import ANSWERED, ASKED
from ...session import DICTATE
from ...voice_turn import trigger_words
from .. import api as _api
from ..api import (
    HERE,
    MAX_QUESTION_CHARS,
    MODE_KEYS,
    ApiError,
    _ask_choices,
    _entry_view,
    _leaf,
    _when,
)
from . import SERVICES, call_mutating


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
            route = _api.agents.config(s, chat=True)
            notes = getattr(s, "notes", None)
            window = getattr(self.api.home, "flow_window", None) or getattr(s, "flow_window", None)
            return {
                "unsent": window.unsent_questions() if window else {},
                "conv": getattr(s, "conversation", ""),
                "exchanges": [dict(e) for e in getattr(s, "exchanges", [])],
                "asking": bool(getattr(s, "asking", False)),
                "workspace": getattr(s, "workspace", None),
                "hands_free_enter": trigger_words(s)[1],
                "hands_free": vars(s).get("ask_live") is not None,
                "cli": getattr(route["cli"], "name", None) or getattr(s, "provider", "") or "",
                "effort": route["effort"],
                "model": route["model"],
                "notes": len(notes) if notes is not None else 0,
                "speaker": getattr(s, "speaker", None) is not None,
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
            }

        live = self.api._call(read)
        drafts = live.pop("unsent")
        current_draft = drafts.pop(live["conv"], "")
        if current_draft and not live["exchanges"]:
            live["draft"] = current_draft
        now = time.time()
        live["title"] = next((e["text"] for e in live["exchanges"] if e["kind"] == ASKED), "")
        live["turns"] = sum(e["kind"] == ASKED for e in live["exchanges"])
        live["when"] = _home_when(live["exchanges"][-1]["at"], now) if live["exchanges"] else ""
        live["exchanges"] = [_entry_view(e, now) for e in live["exchanges"]]
        live["workspace_leaf"] = _leaf(live["workspace"])
        live["ws_leaf"] = live["workspace_leaf"]
        kept = h.conversations()
        past = [c for c in kept if c["conv"] != live["conv"]]
        for row in past:
            drafts.pop(row["conv"], None)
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
        choices = {}
        for catalog in (answer_styles, perspectives):
            group = catalog.FIELD + "s"
            page = choices[group] = _ask_choices(self.api.profile, catalog)
            live[catalog.FIELD] = next(row["label"] for row in page[group]
                                       if row["key"] == page["selected"])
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
            "conversations": {"current": live, "count": 1 + len(past) + len(drafts),
                              "saved": len(kept),
                              "drafts": [{"conv": key, "draft": value} for key, value in drafts.items()],
                              "past": [{**c, "ws_leaf": _leaf(c["ws"]), "turns": c["asked"],
                                        "when": _home_when(c["last"], now)} for c in past]},
            **choices,
            "history": history,
            "project": {"current": live["workspace"],
                        "recent": list(getattr(self.api.profile, "workspaces", []) or [])
                        if self.api.profile is not None else [],
                        "trusted": list(getattr(self.api.profile, "trusted_workspaces", []) or [])
                        if self.api.profile is not None else []},
            "shortcuts": self.api._shortcut_names(),
            "hands_free": live["hands_free"],
            "hands_free_enter": live["hands_free_enter"],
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
        why = call_mutating(self.api, lambda: self.api.session.ask(text))
        if why:
            raise ApiError(why)
        return self.api.ask_page({})

    def ask_new(self, _body: dict) -> dict:
        call_mutating(self.api, self.api.session.new_conversation)
        return self.api.ask_page({})

    def ask_continue(self, body: dict) -> dict:
        conv = body.get("conv")
        entries = self.api._history().conversation(conv) if isinstance(conv, str) else []
        if not entries:
            raise ApiError("that conversation is no longer kept", 404)
        why = call_mutating(self.api, lambda: self.api.session.resume(conv, entries))
        if why:
            raise ApiError(why)
        return self.api.ask_page({})

    def ask_delete(self, body: dict) -> dict:
        conv = body.get("conv")
        if not isinstance(conv, str) or not conv:
            raise ApiError("name the conversation to delete")
        window = getattr(self.api.home, "flow_window", None) or getattr(self.api.session, "flow_window", None)
        if window is not None:
            if body.get("confirmed") is not True:
                raise ApiError("confirm deleting that conversation")
            try:
                call_mutating(self.api, lambda: window.delete_library_item("conversation", conv))
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
            return self.api.ask_page({})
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
        if not call_mutating(self.api, lambda: self.api.session.keep_note(text, question=question)):
            raise ApiError("could not keep that note")
        return self.api.ask_page({"conv": body.get("conv")})

    def ask_wrap(self, body: dict) -> dict:
        s = self.api.session

        def wrap() -> tuple[int, str, str]:
            held = len(s.notes)
            if not held:
                raise ApiError("nothing kept yet - press Keep note under an answer first")
            if not s.wrap_up(pill=False):
                raise ApiError("could not write the notes - they are still kept")
            return held, s.reply, getattr(s, "wrapped_to", "")

        held, doc, path = call_mutating(self.api, wrap)
        page = self.api.ask_page({"conv": body.get("conv")})
        page["wrapped"] = {"doc": doc, "path": path, "count": held}
        return page

    def ask_say(self, body: dict) -> dict:
        s = self.api.session
        if body.get("stop"):
            call_mutating(self.api, s.stop_speaking)
            return self.api.ask_page({"conv": body.get("conv")})
        speaker = getattr(s, "speaker", None)
        if speaker is None:
            raise ApiError(f"no voice on {HERE} - answers are shown and not read")
        text, _question = self.api._answer(body)
        self.api._say(speaker, text)
        return self.api.ask_page({"conv": body.get("conv")})
