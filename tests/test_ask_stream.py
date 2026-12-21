"""Ask shows its answer as it arrives (decisions.md 2026-12-04, "Companions").

Over ACP the agent reports its answer in pieces; the session turns each into a
`reply_partial` event for the surface, tied to the question that asked for it, and the
finished answer still arrives as the `reply` it always was. A question that has been
dropped - a new conversation, or quitting - is told to stop, and its pieces stop with it.
"""

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from flow.session import CONVERSE, Session


class FakeMic:
    level_db = -60.0

    def start(self) -> None: ...

    def stop(self) -> None: ...

    @property
    def active(self) -> bool:
        return True

    def restart(self) -> None: ...

    def drain(self):
        return []


class FakeAsr:
    def load(self, final=None) -> None: ...

    def text(self, audio, *, final=False, hotwords="") -> str:
        return ""


def session() -> Session:
    return Session(asr=FakeAsr(), mic=FakeMic())


def pump(s: Session, until, limit: float = 3.0) -> list:
    seen = []
    end = time.monotonic() + limit
    while time.monotonic() < end:
        s.pump_results()
        seen += s.events()
        if until(seen):
            break
        time.sleep(0.01)
    return seen


def ask_with(s: Session, fake):
    s.toggle_mode(to=CONVERSE)
    s.draft.set("what does this error mean")
    with mock.patch("flow.session.ask", side_effect=fake):
        s.send()
        return pump(s, lambda ev: any(e.kind in ("reply", "error") for e in ev))


class TestThePiecesComeFirst(unittest.TestCase):
    def test_partials_arrive_in_order_and_then_the_answer(self):
        def fake(question, **kw):
            for piece in ("It means", "It means the port", "It means the port is taken."):
                kw["on_chunk"](piece)
            return "It means the port is taken.", "claude"

        events = ask_with(session(), fake)
        kinds = [(e.kind, e.text) for e in events if e.kind in ("reply_partial", "reply")]
        self.assertEqual(kinds, [("reply_partial", "It means"),
                                 ("reply_partial", "It means the port"),
                                 ("reply_partial", "It means the port is taken."),
                                 ("reply", "It means the port is taken.")])

    def test_ask_is_given_the_session_choice_of_acp_and_a_place_for_pieces(self):
        import tempfile
        from flow.profile import Profile
        got = {}

        def fake(question, **kw):
            got.update(kw)
            return "ok", "claude"

        with tempfile.TemporaryDirectory() as folder:
            profile = Profile(Path(folder) / "profile.json")
            profile.history = "keep"
            profile.acp = True
            s = Session(asr=FakeAsr(), mic=FakeMic(), profile=profile)
            ask_with(s, fake)
            self.assertTrue(got["use_acp"])
            self.assertTrue(callable(got["on_chunk"]))
            profile.history = "off"
            ask_with(s, fake)
            self.assertFalse(got["use_acp"])


class TestADroppedQuestionStops(unittest.TestCase):
    def test_a_new_conversation_tells_the_agent_to_stop_and_its_pieces_go_unshown(self):
        s = session()
        started, release = threading.Event(), threading.Event()
        seen_cancel = {}

        def fake(question, **kw):
            started.set()
            release.wait(2)
            seen_cancel["set"] = kw["cancel"].is_set()
            kw["on_chunk"]("a stale piece")
            return None, "claude was cancelled"

        s.toggle_mode(to=CONVERSE)
        s.draft.set("what is this")
        with mock.patch("flow.session.ask", side_effect=fake):
            s.send()
            self.assertTrue(started.wait(2))
            s.new_conversation()
            release.set()
            events = pump(s, lambda ev: False, limit=0.5)
        self.assertTrue(seen_cancel["set"], "the dropped question's stop was raised")
        self.assertNotIn("reply_partial", [e.kind for e in events])

    def test_quitting_stops_it_too(self):
        s = session()
        started, release = threading.Event(), threading.Event()
        seen = {}

        def fake(question, **kw):
            started.set()
            release.wait(2)
            seen["set"] = kw["cancel"].is_set()
            return None, "cancelled"

        s.toggle_mode(to=CONVERSE)
        s.draft.set("what is this")
        with mock.patch("flow.session.ask", side_effect=fake):
            s.send()
            self.assertTrue(started.wait(2))
            s.close()
            release.set()
            time.sleep(0.2)
        self.assertTrue(seen["set"])


class TestTheCardGrows(unittest.TestCase):
    """The compact pill's answer card shows the pieces, then the finished answer."""

    def pill(self, *events, landing=None):
        from test_ui_compact import panel_pill
        from flow.session import CONVERSE as ASK

        p = panel_pill(mode=ASK, panel_flows=False)
        p._landing = landing
        p.session.events.return_value = [mock.Mock(kind=k, text=t) for k, t in events]
        p._open_panel = mock.Mock(side_effect=lambda: setattr(p, "_panel_open", True))
        p._pump_events()
        return p

    def test_the_first_words_open_the_card(self):
        p = self.pill(("reply_partial", "It means"))
        self.assertEqual(p._panel_result, "It means")
        p._open_panel.assert_called_once()

    def test_later_pieces_grow_it_and_the_answer_replaces_them(self):
        p = self.pill(("reply_partial", "It means"), ("reply_partial", "It means the port"),
                      ("reply", "It means the port is taken."))
        self.assertEqual(p._panel_result, "It means the port is taken.")
        partials = self.pill(("reply_partial", "It means"), ("reply_partial", "It means the port"))
        self.assertEqual(partials._open_panel.call_count, 1, "opened once, on the first words")

    def test_a_refine_that_lands_shows_no_pieces(self):
        p = self.pill(("reply_partial", "half a rewrite"), landing=(123, "what was said"))
        self.assertNotEqual(p._panel_result, "half a rewrite")
        p._open_panel.assert_not_called()

    def test_answer_stream_caps_text_and_result_at_output_max_chars(self):
        import json as _json
        from flow import voice_stream

        seen = []
        stream = voice_stream.AnswerStream("claude", seen.append)
        big = "a" * (voice_stream.OUTPUT_MAX_CHARS + 100)
        stream.line(_json.dumps({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": big}}}))
        stream.line(_json.dumps({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "tail"}}}))
        stream.line(_json.dumps({"type": "result", "result": big}))
        self.assertEqual(len(stream.text), voice_stream.OUTPUT_MAX_CHARS)
        self.assertEqual(len(stream.result), voice_stream.OUTPUT_MAX_CHARS)


if __name__ == "__main__":
    unittest.main()
