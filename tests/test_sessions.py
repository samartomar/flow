"""Ask talks to the session already open for the project (decisions.md 2026-12-04).

`flow.sessions` finds it; `flow.acp` reopens it with its history; the session routes a
question to it, waits while it is busy, and asks a side chat - saying so - when it
cannot be reached. No real agent and no real `claude agents` run here.
"""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import flow.acp as acp
import flow.sessions as sessions
from flow.sessions import Open
from flow.session import CONVERSE, Session
from test_acp import ARGV, FakeAgent
from test_ask_stream import FakeAsr, FakeMic, pump

HERE = tempfile.gettempdir()

#: What `claude agents --json --all` printed on 2026-12-04, trimmed to five kinds of row.
CLAUDE_JSON = json.dumps([
    {"id": "b1", "kind": "background", "state": "working", "sessionId": "bg-working",
     "cwd": HERE, "name": "a job", "startedAt": 300},
    {"id": "b2", "kind": "background", "state": "done", "sessionId": "bg-done",
     "cwd": HERE, "name": "finished", "startedAt": 400},
    {"kind": "interactive", "status": "idle", "sessionId": "term-idle", "cwd": HERE,
     "name": "the hotkey bug", "startedAt": 100, "pid": 1},
    {"kind": "interactive", "status": "busy", "sessionId": "term-busy", "cwd": HERE,
     "name": "the release", "startedAt": 200, "pid": 2},
    {"kind": "interactive", "status": "idle", "sessionId": "elsewhere", "cwd": "C:/other",
     "name": "another project", "startedAt": 500, "pid": 3},
])


class TestFindingIt(unittest.TestCase):
    def test_open_sessions_are_terminals_and_working_background_agents(self):
        found = {s.session_id: s for s in sessions.parse_claude(CLAUDE_JSON)}
        self.assertEqual(set(found), {"bg-working", "term-idle", "term-busy", "elsewhere"})
        self.assertTrue(found["bg-working"].busy)
        self.assertFalse(found["term-idle"].busy)
        self.assertTrue(found["term-busy"].busy)

    def test_bad_output_is_no_sessions(self):
        self.assertEqual(sessions.parse_claude("not json"), [])
        self.assertEqual(sessions.parse_claude("{}"), [])

    def test_the_project_folder_decides_and_an_idle_one_wins(self):
        finders = {"claude": lambda: sessions.parse_claude(CLAUDE_JSON)}
        got = sessions.find(HERE, ["claude"], finders)
        self.assertEqual(got.session_id, "term-idle")
        self.assertIsNone(sessions.find("C:/nowhere", ["claude"], finders))
        self.assertIsNone(sessions.find(None, ["claude"], finders))

    def test_of_busy_ones_the_latest_wins(self):
        rows = [r for r in json.loads(CLAUDE_JSON) if r["sessionId"] != "term-idle"]
        finders = {"claude": lambda: sessions.parse_claude(json.dumps(rows))}
        self.assertEqual(sessions.find(HERE, ["claude"], finders).session_id, "term-busy")

    def test_an_agent_without_a_finder_has_no_sessions(self):
        self.assertIsNone(sessions.find(HERE, ["codex"], {"claude": lambda: []}))

    def test_folders_compare_the_way_windows_does(self):
        self.assertTrue(sessions.same_dir(HERE, HERE + os.sep))
        if os.name == "nt":
            self.assertTrue(sessions.same_dir(HERE.upper(), HERE.lower()))


class TestReopeningIt(FakeAgent):
    def test_the_question_is_asked_inside_the_existing_session(self):
        out, reason, _ = self.ask("what now", session_id="term-idle")
        self.assertEqual(out, "ANSWER: WHAT NOW", "its replayed history is not the answer")
        loads = [r for r in self.requests() if r["method"] == "session/load"]
        self.assertEqual(loads[0]["params"]["sessionId"], "term-idle")
        prompts = [r for r in self.requests() if r["method"] == "session/prompt"]
        self.assertEqual(prompts[0]["params"]["sessionId"], "term-idle")
        self.assertNotIn("session/new", self.methods())


def open_session(busy=False, sid="term-idle"):
    return Open("claude", sid, HERE, busy, "interactive", "the hotkey bug", 100.0)


class Routed(unittest.TestCase):
    def setUp(self):
        self.s = Session(asr=FakeAsr(), mic=FakeMic())
        self.s.use_acp = True
        self.s._refine_cwd = HERE
        self.calls = []
        from types import SimpleNamespace
        patch = mock.patch("flow.session.available",
                           return_value=[SimpleNamespace(name="claude")])
        patch.start()
        self.addCleanup(patch.stop)
        for p in (mock.patch("flow.session.BUSY_POLL_SEC", 0.05),):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, found, answers):
        def fake(question, **kw):
            self.calls.append(kw)
            return answers.pop(0)

        self.s.toggle_mode(to=CONVERSE)
        self.s.draft.set("why does the fallback key not register")
        with mock.patch("flow.session.ask", side_effect=fake), \
                mock.patch("flow.sessions.find", side_effect=found):
            self.s.send()
            return pump(self.s, lambda ev: any(e.kind in ("reply", "error") for e in ev), 5)


class TestRouting(Routed):
    def test_an_idle_session_hears_the_question(self):
        events = self.ask([open_session()], [("It is tried only at startup.", "claude")])
        self.assertEqual(self.calls[0]["session_id"], "term-idle")
        self.assertEqual(self.calls[0]["cli"].name, "claude")
        notes = [e.text for e in events if e.kind == "note"]
        self.assertTrue(any("your claude session" in n and "terminal" in n for n in notes), notes)
        self.assertIn("It is tried only at startup.", [e.text for e in events if e.kind == "reply"])

    def test_no_session_means_a_side_chat_as_before(self):
        self.ask([None], [("an answer", "claude")])
        self.assertEqual(self.calls[0].get("session_id", ""), "")

    def test_a_busy_session_is_waited_for_and_said_so(self):
        events = self.ask([open_session(busy=True), open_session(busy=True), open_session()],
                          [("done now", "claude")])
        self.assertEqual(self.calls[0]["session_id"], "term-idle")
        notes = [e.text for e in events if e.kind == "note"]
        self.assertTrue(any("working" in n and "when it is done" in n for n in notes), notes)

    def test_a_session_that_cannot_be_reached_hands_over_to_a_side_chat_out_loud(self):
        events = self.ask([open_session()], [(None, "claude would not load that session"),
                                             ("side answer", "claude")])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1].get("session_id", ""), "")
        notes = [e.text for e in events if e.kind == "note"]
        self.assertTrue(any("side chat" in n and "would not load" in n for n in notes), notes)

    def test_without_acp_nothing_is_looked_up(self):
        self.s.use_acp = False
        found = mock.Mock(return_value=open_session())
        self.ask(found, [("an answer", "claude")])
        found.assert_not_called()


if __name__ == "__main__":
    unittest.main()
