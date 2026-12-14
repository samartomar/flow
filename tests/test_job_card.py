"""A hand-off job on the pill (decisions.md 2026-12-04, "Companions").

The pill's half of "plan, then ask": the ring turns amber while a job needs you, the
card comes up with the plan unless you are talking, Go ahead and Not this answer it,
and a tap opens the job that is waiting. The jobs here are real `flow.jobs.Job`s set by
hand; no agent runs.
"""

import unittest
from unittest import mock

import flow.jobs as jobs
import flow.ui_compact as uc
from flow.session import CONVERSE, State
from test_ui_compact import panel_pill


def waiting_job(num=1, plan=True):
    job = jobs.Job(num, "claude", "fix the hotkey test", "the hotkey test", "C:/p")
    job.state = jobs.NEEDS_YOU
    options = (jobs.Option("exit-plan-default", "Yes, manually approve edits", "allow_once"),
               jobs.Option("reject", "No, keep planning", "reject_once"))
    job.question = jobs.Question("claude's plan for the hotkey test",
                                 "1. find the chord\n2. add the test", options, plan, 7)
    return job


def card_pill(*held):
    p = panel_pill(mode=CONVERSE, panel_flows=False)
    p.lite = False
    p.session.state = State.IDLE
    p.session.jobs = jobs.Jobs(lambda job: None, resolver=lambda name: None)
    p.session.jobs.jobs.extend(held)
    p._open_panel = mock.Mock(side_effect=lambda: setattr(p, "_panel_open", True))
    p._close_panel = mock.Mock(side_effect=lambda: setattr(p, "_panel_open", False))
    p._say = mock.Mock()
    return p


def news(p, num=1):
    p.session.events.return_value = [mock.Mock(kind="job", text=str(num))]
    p._pump_events()


class TestItComesUp(unittest.TestCase):
    def test_a_job_that_needs_you_brings_up_its_plan(self):
        p = card_pill(waiting_job())
        news(p)
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_mode, uc.JOB)
        self.assertIn("1. find the chord", p._panel_heard)
        self.assertIn("Claude Code waits for you.", p._panel_heard)
        self.assertEqual(p._panel_result, "")
        spec = p._spec()
        self.assertTrue(spec["send"] and spec["decline"])
        self.assertFalse(p._can_edit())
        p._say.assert_called_with("claude needs you")

    def test_not_while_you_are_talking_and_the_ring_says_so_instead(self):
        p = card_pill(waiting_job())
        p.session.state = State.LISTENING
        news(p)
        self.assertFalse(p._panel_open)
        p.session.state = State.IDLE
        p.armed = False
        self.assertEqual(p._ring_colour(), uc.RECOVER)

    def test_not_over_an_answer_you_are_reading(self):
        p = card_pill(waiting_job())
        p._panel_open, p._panel_mode, p._panel_result = True, CONVERSE, "an answer"
        news(p)
        self.assertEqual(p._panel_result, "an answer")

    def test_a_tap_opens_the_job_that_is_waiting(self):
        p = card_pill(waiting_job())
        p._cycle_mode = mock.Mock()
        p._toggle_landing = mock.Mock()
        p._tap()
        self.assertEqual(p._panel_mode, uc.JOB)
        p._cycle_mode.assert_not_called()
        p._toggle_landing.assert_not_called()


class TestItIsAnswered(unittest.TestCase):
    def test_go_ahead_is_the_agents_first_option(self):
        p = card_pill(waiting_job())
        news(p)
        p._panel_send()
        p.session.answer_job.assert_called_once_with(1, "exit-plan-default")

    def test_see_the_plan_opens_the_agents_detail(self):
        p = card_pill(waiting_job())
        news(p)
        layout = p._panel_layout()
        x1, y1, x2, y2 = p._card_action_rects(layout.footer_y)["job_plan"]
        p._panel_click(mock.Mock(x=p.dev((x1 + x2) // 2), y=p.dev((y1 + y2) // 2)))
        self.assertIn("2. add the test", p._panel_result)
        p.session.answer_job.assert_not_called()

    def test_a_job_at_work_shows_no_buttons(self):
        job = waiting_job()
        job.state, job.question, job.doing = jobs.WORKING, None, "Edit README.md"
        p = card_pill(job)
        p._show_job(job)
        self.assertEqual(p._panel_result, "Edit README.md")
        self.assertFalse(p._spec()["send"])
        p._panel_send()
        p.session.answer_job.assert_not_called()


class TestItFinishes(unittest.TestCase):
    def test_a_finished_job_shows_what_it_did(self):
        job = waiting_job()
        job.state, job.question, job.text = jobs.DONE, None, "Added the test; 41 pass."
        p = card_pill(job)
        news(p)
        self.assertEqual(p._panel_result, "Added the test; 41 pass.")
        self.assertEqual(p._panel_heard, "claude - the hotkey test - done")
        p._say.assert_called_with("claude finished a job")

    def test_a_session_without_jobs_draws_and_taps_as_before(self):
        p = panel_pill(mode=CONVERSE)
        self.assertEqual(p._jobs_waiting(), [])
        self.assertIsNone(p._job_shown())


if __name__ == "__main__":
    unittest.main()
