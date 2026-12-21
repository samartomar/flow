"""Ask talks to the session already open for the project (decisions.md 2026-12-04).

`flow.sessions` finds it; `flow.acp` reopens it with its history; the session routes a
question to it, waits while it is busy, and asks a side chat - saying so - when it
cannot be reached. No real agent and no real `claude agents` run here.
"""

import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import flow.sessions as sessions
from flow.sessions import Open
from flow.session import CONVERSE, Session
from test_acp import FakeAgent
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
        import tempfile
        from pathlib import Path
        from flow.profile import Profile
        self._tmp = tempfile.TemporaryDirectory(prefix="flow-sessions-test-")
        self.addCleanup(self._tmp.cleanup)
        profile = Profile(Path(self._tmp.name) / "profile.json")
        profile.history = "keep"
        profile.acp = True
        self.s = Session(asr=FakeAsr(), mic=FakeMic(), profile=profile)
        self.s._refine_cwd = HERE
        self.s.set_workspace_trusted(HERE, True)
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
            self.s._start_ask("why does the fallback key not register", live_task=True)
            return pump(self.s, lambda ev: any(e.kind in ("reply", "error") for e in ev), 5)


class TestRouting(Routed):
    def test_regular_workspace_ask_does_not_copy_an_unrelated_terminal(self):
        self.s.toggle_mode(to=CONVERSE)
        self.s.draft.set("why does the fallback key not register")
        with mock.patch("flow.session.ask", return_value=("reply", "claude")) as ask, \
                mock.patch("flow.sessions.find") as find:
            self.s.send()
            pump(self.s, lambda ev: not self.s.asking)
            find.assert_not_called()
            self.assertFalse(ask.call_args.kwargs["conversation"].native_id)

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

    def test_untrusted_workspace_or_history_off_never_looks_up_open_session(self):
        found = mock.Mock(return_value=open_session())
        self.s.set_workspace_trusted(HERE, False)
        self.ask(found, [("an answer", "claude")])
        found.assert_not_called()
        self.s.set_workspace_trusted(HERE, True)
        self.s.profile.history = "off"
        self.ask(found, [("an answer", "claude")])
        found.assert_not_called()


class TestChoosingWhileItIsBusy(Routed):
    """The card's other two answers to a busy session (decisions.md 2026-12-04)."""

    def ask_choosing(self, choice, answers):
        def fake(question, **kw):
            self.calls.append(kw)
            return answers.pop(0) if answers else (None, "claude was cancelled")

        self.s.toggle_mode(to=CONVERSE)
        self.s.draft.set("why does the fallback key not register")
        busy = mock.Mock(return_value=open_session(busy=True, sid="term-busy"))
        events, chose = [], []
        with mock.patch("flow.session.ask", side_effect=fake),                 mock.patch("flow.sessions.find", busy):
            self.s._start_ask("why does the fallback key not register", live_task=True)
            end = time.monotonic() + 5
            while time.monotonic() < end:
                self.s.pump_results()
                events += self.s.events()
                if self.s.waiting_on is not None and not chose:
                    chose.append(self.s.choose_busy(choice))
                if any(e.kind in ("reply", "error") for e in events):
                    break
                if choice == "wait" and chose and time.monotonic() > end - 4.5:
                    break  # half a second of waiting is the whole claim
                time.sleep(0.01)
            # Ended inside the patches, so no question thread outlives this test and
            # reads the next one's fakes - which is how this test first made another flaky.
            self.s._ask_stop.set()
            for t in threading.enumerate():
                if t.name == "ask":
                    t.join(5)
        return events, chose

    def test_the_card_hears_which_session_is_busy_and_when_the_wait_ends(self):
        events, _ = self.ask_choosing("side", [("side answer", "claude")])
        busy = [e.text for e in events if e.kind == "busy"]
        self.assertEqual(busy, ["claude	the hotkey bug", ""])
        self.assertIsNone(self.s.waiting_on)

    def test_side_chat_asks_one_now_without_the_session(self):
        events, chose = self.ask_choosing("side", [("side answer", "claude")])
        self.assertEqual(chose, [True])
        self.assertEqual(self.calls[0].get("session_id", ""), "")
        self.assertIn("side answer", [e.text for e in events if e.kind == "reply"])

    def test_copy_anyway_asks_the_busy_session_and_says_what_it_cannot_know(self):
        events, _ = self.ask_choosing("copy", [("copy answer", "claude")])
        self.assertEqual(self.calls[0]["session_id"], "term-busy")
        notes = [e.text for e in events if e.kind == "note"]
        self.assertTrue(any("copy of your claude session" in n and "will not know" in n
                            for n in notes), notes)

    def test_wait_changes_nothing_and_nothing_is_chosen_without_a_wait(self):
        self.assertFalse(self.s.choose_busy("side"), "no question is waiting")
        events, chose = self.ask_choosing("wait", [])
        self.assertEqual(chose, [True])
        self.assertTrue(all(c.get("session_id", "") == "" for c in self.calls),
                        "the busy session was never asked")
        self.assertTrue(any(e.kind == "busy" and e.text for e in events))


class TestSessionsSecurityAndConcurrency(unittest.TestCase):
    def test_ask_copy_rejects_invalid_opencode_session_id(self):
        api = mock.Mock()
        out, reason = sessions.ask_copy("opencode", "../admin", "q", timeout=5, api=api)
        self.assertIsNone(out)
        self.assertIn("copy", reason)
        api.assert_not_called()

    def test_find_runs_finders_concurrently_with_shared_deadline(self):
        slow_release = threading.Event()

        def slow():
            slow_release.wait(2.0)
            return []

        def fast():
            return [Open("claude", "s1", HERE, False, "interactive", "fast", 100.0)]

        with mock.patch.object(sessions, "LOOKUP_SEC", 0.15):
            t0 = time.monotonic()
            got = sessions.find(HERE, ["codex", "claude"], {"codex": slow, "claude": fast})
            elapsed = time.monotonic() - t0
        slow_release.set()
        self.assertIsNotNone(got)
        self.assertEqual(got.session_id, "s1")
        self.assertLess(elapsed, 0.8)

    def test_claude_sessions_and_opencode_api_use_root_cwd_and_sanitized_env(self):
        done = mock.Mock(returncode=0, stdout="{}")
        with mock.patch("flow.refine.resolve", return_value="/usr/bin/fake"), \
                mock.patch.dict(os.environ, {"GITHUB_TOKEN": "secret", "GIT_DIR": "/repo"}):
            run = mock.Mock(return_value=done)
            sessions.claude_sessions(run=run)
            kw = run.call_args.kwargs
            self.assertEqual(kw["cwd"], os.path.abspath(os.sep))
            self.assertNotIn("GITHUB_TOKEN", kw["env"])
            self.assertNotIn("GIT_DIR", kw["env"])
            run.reset_mock()
            sessions._opencode_api("GET", "/api/session", run=run)
            kw2 = run.call_args.kwargs
            self.assertEqual(kw2["cwd"], os.path.abspath(os.sep))
            self.assertNotIn("GITHUB_TOKEN", kw2["env"])
            self.assertNotIn("GIT_DIR", kw2["env"])


if __name__ == "__main__":
    unittest.main()
