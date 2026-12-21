"""Saying "go do it" in Ask (decisions.md 2026-12-04, "Companions").

The session's half of hand-off jobs: what the task is, which agent gets it, what is
refused out loud, and that a job's news reaches the surfaces. The job itself is
`tests/test_jobs.py`'s; here `Jobs.start` is a fake that only records.
"""

import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import flow.jobs as jobs
from flow.edits import plan
from flow.session import CONVERSE, Session
from test_ask_stream import FakeAsr, FakeMic

HERE = tempfile.gettempdir()


class TheVerb(unittest.TestCase):
    def test_go_do_it_is_heard_whole_and_only_whole(self):
        for said in ("go do it", "Go do it.", "okay, go ahead and do it",
                     "go fix it please", "hand it off", "hand that over now."):
            self.assertEqual(plan(said, "").kind, "handoff", said)
        for said in ("go do it yourself if it matters", "hand it off to the night shift",
                     "do it", "go ahead and do it the old way"):
            self.assertNotEqual(plan(said, "").kind, "handoff", said)


class Handing(unittest.TestCase):
    def setUp(self):
        self.s = Session(asr=FakeAsr(), mic=FakeMic())
        self.s.toggle_mode(to=CONVERSE)
        self.s._refine_cwd = HERE
        self.s.set_workspace_trusted(HERE, True)
        self.started = []

        def start(agent, task, title, cwd, model="", effort=""):
            job = jobs.Job(len(self.started) + 1, agent, task, title, cwd)
            self.started.append(job)
            return job

        self.s.jobs = mock.Mock(start=mock.Mock(side_effect=start),
                                can_run=lambda name: name in ("claude", "kimi"))
        patch = mock.patch("flow.session.available",
                           return_value=[SimpleNamespace(name="codex"),
                                         SimpleNamespace(name="kimi")])
        patch.start()
        self.addCleanup(patch.stop)

    def notes(self):
        return [e.text for e in self.s.events() if e.kind == "note"]

    def answered(self, question="why does the fallback key not register",
                 answer="It is only tried at startup.", agent="claude"):
        self.s._last_question, self.s.reply, self.s._reply_agent = question, answer, agent


class TestWhatIsHanded(Handing):
    def test_the_exchange_on_screen_goes_to_the_agent_that_answered_it(self):
        self.answered()
        self.s._route("go do it")
        job = self.started[0]
        self.assertEqual(job.agent, "claude")
        self.assertIn("why does the fallback key not register", job.task)
        self.assertIn("It is only tried at startup.", job.task)
        self.assertEqual(job.cwd, HERE)
        self.assertTrue(any("handed to claude" in n and "asks before changing" in n
                            for n in self.notes()))

    def test_a_held_draft_is_the_task_and_leaves_the_draft(self):
        self.answered()
        self.s.draft.set("add a test for the fallback key")
        self.s._route("go do it")
        self.assertEqual(self.started[0].task, "add a test for the fallback key")
        self.assertEqual(self.s.draft.text, "")

    def test_an_answer_from_an_agent_with_no_route_goes_to_one_that_has(self):
        self.answered(agent="codex")
        self.s._route("go do it")
        self.assertEqual(self.started[0].agent, "kimi")

    def test_a_long_question_is_titled_by_its_first_words(self):
        self.answered(question="one two three four five six seven eight nine ten")
        self.s.hand_off()
        self.assertEqual(self.started[0].title, "one two three four five six seven eight...")


class TestWhatIsRefused(Handing):
    def test_nothing_asked_yet(self):
        self.assertFalse(self.s.hand_off())
        self.assertTrue(any("ask something first" in n for n in self.notes()))
        self.assertEqual(self.started, [])

    def test_no_project_folder(self):
        self.answered()
        self.s._refine_cwd = None
        self.assertFalse(self.s.hand_off())
        self.assertTrue(any("project folder" in n for n in self.notes()))

    def test_no_agent_reachable_over_acp(self):
        self.answered()
        self.s.jobs.can_run = lambda name: False
        self.assertFalse(self.s.hand_off())
        self.assertTrue(any("needs an agent over ACP" in n for n in self.notes()))

    def test_untrusted_workspace_is_refused(self):
        self.answered()
        self.s.set_workspace_trusted(HERE, False)
        self.assertFalse(self.s.hand_off())
        self.assertEqual(self.started, [])
        errors = [e.text for e in self.s.events() if e.kind == "error"]
        self.assertTrue(any("Trust this workspace" in e for e in errors))


class TestTheNewsReachesTheSurfaces(Handing):
    def test_needing_you_finishing_and_failing_are_each_said(self):
        self.s.events()  # the mode switch's own note
        job = jobs.Job(1, "claude", "t", "the hotkey test", HERE)
        job.state = jobs.NEEDS_YOU
        job.question = jobs.Question("claude's plan for the hotkey test", "PLAN", (), True)
        self.s._job_changed(job)
        job.state, job.question = jobs.DONE, None
        self.s._job_changed(job)
        job.state, job.reason = jobs.FAILED, "claude over ACP stopped"
        self.s._job_changed(job)
        events = self.s.events()
        notes = [e.text for e in events if e.kind == "note"]
        self.assertEqual(notes, ["claude needs you: claude's plan for the hotkey test",
                                 "claude finished: the hotkey test",
                                 "the hotkey test: claude over ACP stopped"])
        self.assertEqual([e.text for e in events if e.kind == "job"], ["1", "1", "1"])

    def test_the_cards_answer_goes_to_the_job(self):
        self.s.jobs.answer = mock.Mock(return_value=True)
        self.assertTrue(self.s.answer_job(1, "go"))
        self.s.jobs.answer.assert_called_once_with(1, "go")

    def test_closing_flow_ends_the_jobs(self):
        self.s.close()
        self.s.jobs.shutdown.assert_called_once()


if __name__ == "__main__":
    unittest.main()
