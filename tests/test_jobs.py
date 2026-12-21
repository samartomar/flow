"""Hand-off jobs: plan, then ask (decisions.md 2026-12-04, "Companions").

"go do it" hands the task to an agent working in the background. It plans read-only,
stops, and changes nothing until the plan is approved; after that, anything else it
wants comes back as a question. Driven against `fake_acp_agent.py`, which shows its plan
the two ways the real agents were measured doing it: as a permission request to leave
plan mode (claude, Kimi), or as the end of a turn (codex, opencode).
"""

import json
import os
import tempfile
import threading
import time
import unittest

import flow.jobs as jobs
from test_acp import ARGV

#: The modes an agent offers, as claude offered them on 2026-12-04.
CLAUDE_MODES = [{"id": "mode", "category": "mode", "currentValue": "auto", "options": [
    {"value": v} for v in ("default", "acceptEdits", "plan", "auto", "bypassPermissions")]}]
#: ...and as codex did.
CODEX_MODES = [{"id": "mode", "category": "mode", "currentValue": "agent", "options": [
    {"value": v} for v in ("read-only", "workspace-write", "agent", "agent-full-access")]}]


class Harness(unittest.TestCase):
    plan = "turn"
    modes = CODEX_MODES
    extra: dict = {}

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="flow-jobs-test-")
        self.log = os.path.join(self.dir, "log.jsonl")
        self.env = {"FAKE_ACP_LOG": self.log, "FAKE_ACP_PLAN": self.plan,
                    "FAKE_ACP_CONFIG": json.dumps(self.modes), **self.extra}
        self.seen = []
        self.changed = threading.Condition()
        self.jobs = jobs.Jobs(self._on_change, resolver=lambda name: ARGV,
                              env=lambda name: {**os.environ, **self.env})
        self.addCleanup(self.jobs.shutdown)

    def _on_change(self, job):
        with self.changed:
            self.seen.append(job.state)
            self.changed.notify_all()

    def until(self, job, state, timeout=15):
        end = time.monotonic() + timeout
        with self.changed:
            while job.state != state:
                left = end - time.monotonic()
                if left <= 0:
                    self.fail(f"job is {job.state} ({job.reason}), not {state}")
                self.changed.wait(left)

    def requests(self, method=None):
        if not os.path.exists(self.log):
            return []
        rows = []
        with open(self.log, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass  # the fake is still writing this line: read it next time
        return [r for r in rows if method is None or r["method"] == method]

    def logged(self, method, timeout=15):
        """`method`'s rows once the fake has written one. A job that is turned down
        stops as soon as Flow replies, before the fake has read the reply and logged it
        (failed that way on CI, 2026-12-06)."""
        end = time.monotonic() + timeout
        while not (rows := self.requests(method)):
            if time.monotonic() >= end:
                self.fail(f"the agent never logged {method}")
            time.sleep(0.02)
        return rows

    def modes_set(self):
        return [r["params"]["value"] for r in self.requests("session/set_config_option")]

    def hand_off(self, task="fix the hotkey test"):
        return self.jobs.start("claude", task, "the hotkey test", self.dir)


class TestAPlanThatEndsTheTurn(Harness):
    """codex and opencode: the plan is the turn's answer."""

    def test_it_plans_read_only_and_waits_for_you(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.assertEqual(self.modes_set(), ["read-only"])
        self.assertEqual(job.question.detail, "PLAN: step one, then step two")
        self.assertEqual([o.label for o in job.question.options], [jobs.GO, jobs.NOT])
        prompt = self.requests("session/prompt")[0]["params"]["prompt"][0]["text"]
        self.assertIn("fix the hotkey test", prompt)
        self.assertIn("change nothing until the plan is approved", prompt)
        self.assertEqual(self.jobs.waiting(), [job])
        self.assertEqual(self.jobs.working(), 0)

    def test_go_ahead_moves_it_to_editing_and_it_finishes(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.assertTrue(self.jobs.answer(job.num, "go"))
        self.until(job, jobs.DONE)
        self.assertEqual(self.modes_set(), ["read-only", "workspace-write"],
                         "never agent-full-access")
        self.assertIn("DONE", job.text)
        prompts = self.requests("session/prompt")
        self.assertEqual(prompts[1]["params"]["prompt"][0]["text"], jobs.APPROVED)

    def test_not_this_ends_it_with_nothing_changed(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.jobs.answer(job.num, "not")
        self.until(job, jobs.STOPPED)
        self.assertEqual(self.modes_set(), ["read-only"])
        self.assertEqual(len(self.requests("session/prompt")), 1)

    def test_an_answer_that_is_not_on_the_card_is_refused(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.assertFalse(self.jobs.answer(job.num, "agent-full-access"))
        self.assertFalse(self.jobs.answer(99, "go"))
        self.assertEqual(job.state, jobs.NEEDS_YOU)


class TestAPlanThatAsksToLeavePlanMode(Harness):
    """claude and Kimi: the plan arrives as a permission request, held open."""

    plan = "permission"
    modes = CLAUDE_MODES

    def test_the_request_is_held_and_its_plan_is_on_the_card(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        q = job.question
        self.assertTrue(q.plan)
        self.assertEqual(q.detail, "PLAN: step one, then step two")
        self.assertEqual([o.id for o in q.options], ["exit-plan-default", "reject"],
                         "bypassing permissions is never offered")
        self.assertEqual(self.requests("plan_answer"), [], "nobody has answered yet")

    def test_go_ahead_approves_it_and_moves_to_accepting_edits(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.jobs.answer(job.num, "exit-plan-default")
        self.until(job, jobs.DONE)
        answer = self.requests("plan_answer")[0]["result"]["outcome"]
        self.assertEqual(answer, {"outcome": "selected", "optionId": "exit-plan-default"})
        self.assertEqual(self.modes_set(), ["plan", "acceptEdits"])

    def test_not_this_turns_the_plan_down_and_ends_the_job(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.jobs.answer(job.num, "reject")
        self.until(job, jobs.STOPPED)
        self.assertEqual(self.logged("plan_answer")[0]["result"]["outcome"]["optionId"],
                         "reject")
        self.assertEqual(self.modes_set(), ["plan"])


class TestAfterTheGoAhead(Harness):
    """Anything outside the plan comes back as a question."""

    extra = {"FAKE_ACP_EDIT_ASK": "1"}

    def test_a_command_it_wants_to_run_needs_you_again(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.jobs.answer(job.num, "go")
        self.until(job, jobs.NEEDS_YOU)
        q = job.question
        self.assertFalse(q.plan)
        self.assertIn("Run npm test", q.title)
        self.assertEqual(q.detail, "npm test")
        self.jobs.answer(job.num, "allow")
        self.until(job, jobs.DONE)
        self.assertEqual(self.requests("permission_answer")[0]["result"]["outcome"]["optionId"],
                         "allow")

    def test_stopping_it_while_it_asks_tells_the_agent_no_and_ends_it(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.jobs.answer(job.num, "go")
        self.until(job, jobs.NEEDS_YOU)
        self.assertTrue(self.jobs.stop(job.num))
        self.assertEqual(job.state, jobs.STOPPED)
        deadline = time.monotonic() + 5
        while not self.requests("permission_answer") and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.requests("permission_answer")[0]["result"]["outcome"],
                         {"outcome": "cancelled"})


class TestWhatIsRefused(Harness):
    def test_an_agent_with_no_read_only_mode_is_not_handed_anything(self):
        self.env["FAKE_ACP_CONFIG"] = "[]"
        job = self.hand_off()
        self.until(job, jobs.FAILED)
        self.assertIn("no read-only mode", job.reason)
        self.assertEqual(self.requests("session/prompt"), [])

    def test_an_agent_that_refuses_read_only_is_not_handed_anything(self):
        self.env["FAKE_ACP_REFUSE"] = "mode"
        job = self.hand_off()
        self.until(job, jobs.FAILED)
        self.assertIn("would not stay read-only", job.reason)
        self.assertEqual(self.requests("session/prompt"), [])

    def test_an_agent_with_no_route_fails_saying_so(self):
        j = jobs.Jobs(lambda job: None, resolver=lambda name: None)
        job = j.start("claude", "x", "x", self.dir)
        deadline = time.monotonic() + 5
        while job.open and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(job.state, jobs.FAILED)
        self.assertIn("no ACP route", job.reason)


class TestTheCardsOptions(unittest.TestCase):
    def test_kimi_asking_a_question_offers_every_answer(self):
        raw = [{"optionId": "q0", "name": "Separate paragraph", "kind": "allow_once"},
               {"optionId": "q1", "name": "Same paragraph", "kind": "allow_once"},
               {"optionId": "skip", "name": "Skip", "kind": "reject_once"}]
        self.assertEqual([o.id for o in jobs._options(raw)], ["q0", "q1", "skip"])

    def test_options_that_stop_the_agent_asking_are_never_offered(self):
        raw = [{"optionId": "exit-plan-auto", "name": "Yes, and use auto mode",
                "kind": "allow_always"},
               {"optionId": "yolo", "name": "Yolo", "kind": "allow_once"},
               {"optionId": "no", "name": "No", "kind": "reject_once"}]
        self.assertEqual([o.id for o in jobs._options(raw)], ["no"])

    def test_allow_always_is_never_promoted_when_no_allow_once_exists(self):
        raw = [{"optionId": "always", "name": "Proceed", "kind": "allow_always"},
               {"optionId": "no", "name": "No", "kind": "reject_once"}]
        self.assertEqual([o.id for o in jobs._options(raw)], ["no"])

    def test_the_plan_is_read_from_wherever_the_agent_put_it(self):
        self.assertEqual(jobs._text_of({"rawInput": {"plan": " the plan "}}), "the plan")
        kimi = {"content": [{"type": "content", "content": {"type": "text", "text": "P"}},
                            {"type": "diff", "path": "README.md", "oldText": "a",
                             "newText": "a\nb"}]}
        self.assertIn("P", jobs._text_of(kimi))
        self.assertIn("README.md", jobs._text_of(kimi))


class TestJobSafetyAndConcurrency(Harness):
    def test_mode_without_read_only_value_fails_closed(self):
        self.env["FAKE_ACP_CONFIG"] = json.dumps([
            {"id": "mode", "category": "mode", "currentValue": "auto",
             "options": [{"value": "auto"}, {"value": "acceptEdits"}]}])
        job = self.hand_off()
        self.until(job, jobs.FAILED)
        self.assertIn("no read-only mode", job.reason)
        self.assertEqual(self.requests("session/prompt"), [])

    def test_answer_is_rejected_once_job_is_closed(self):
        job = self.hand_off()
        self.until(job, jobs.NEEDS_YOU)
        self.assertTrue(self.jobs.stop(job.num))
        self.assertFalse(self.jobs.answer(job.num, "go"))

    def test_stop_before_turn_closes_agent(self):
        started = threading.Event()
        release = threading.Event()
        closed = threading.Event()

        class SlowAgent:
            def __init__(self, *a, **kw):
                pass
            def start(self):
                started.set()
                release.wait(5)
                raise jobs.acp.AgentError("stopped")
            def close(self):
                closed.set()
                release.set()

        with unittest.mock.patch.object(jobs.acp, "Agent", SlowAgent):
            job = self.jobs.start("claude", "task", "title", self.dir)
            self.assertTrue(started.wait(5))
            self.assertTrue(self.jobs.stop(job.num))
            self.assertTrue(closed.wait(5))
            self.assertEqual(job.state, jobs.STOPPED)

    def test_asked_rejects_when_closed_or_no_options(self):
        j = jobs.Job(1, "claude", "task", "title", self.dir)
        agent = unittest.mock.Mock()
        j._agent = agent
        j.state = jobs.STOPPED
        self.jobs._asked(j, {"id": 77, "params": {"toolCall": {"title": "Run"},
                                                  "options": [{"optionId": "a", "name": "A", "kind": "allow_once"}]}})
        agent.reply.assert_called_once_with(77, {"outcome": {"outcome": "cancelled"}})
        agent.reply.reset_mock()
        j.state = jobs.WORKING
        self.jobs._asked(j, {"id": 78, "params": {"toolCall": {"title": "Run"}, "options": []}})
        agent.reply.assert_called_once_with(78, {"outcome": {"outcome": "cancelled"}})

    def test_permission_plan_approval_switches_mode_before_reply_and_fails_cleanly_if_no_edit_mode(self):
        j = jobs.Job(1, "claude", "task", "title", self.dir)
        j.state = jobs.NEEDS_YOU
        j._options = [{"id": "mode", "category": "mode", "currentValue": "plan",
                       "options": [{"value": "plan"}]}]
        j._sid = "s1"
        agent = unittest.mock.Mock()
        j._agent = agent
        j.question = jobs.Question("plan", "detail",
                                   (jobs.Option("go", "Go", "allow_once"),), True, rid=42)
        with self.jobs._lock:
            self.jobs.jobs.append(j)
        self.jobs.answer(1, "go")
        self.assertEqual(j.state, jobs.FAILED)
        agent.reply.assert_called_once_with(42, {"outcome": {"outcome": "cancelled"}})

    def test_followup_permission_during_reply_is_not_overwritten_to_working(self):
        j = jobs.Job(1, "claude", "task", "title", self.dir)
        j.state = jobs.NEEDS_YOU
        j.question = jobs.Question(
            "Ask", "detail", (jobs.Option("allow", "Allow", "allow_once"),), False, rid=10
        )

        def reply_triggers_next_ask(rid, result):
            # Simulate agent immediately sending a follow-up permission request before reply returns.
            self.jobs._asked(j, {
                "id": 11,
                "params": {
                    "toolCall": {"title": "Run second command"},
                    "options": [{"optionId": "allow2", "name": "Allow", "kind": "allow_once"}],
                },
            })

        agent = unittest.mock.Mock()
        agent.reply.side_effect = reply_triggers_next_ask
        j._agent = agent
        with self.jobs._lock:
            self.jobs.jobs.append(j)
        self.assertTrue(self.jobs.answer(1, "allow"))
        self.assertEqual(j.state, jobs.NEEDS_YOU)
        self.assertIsNotNone(j.question)
        self.assertEqual(j.question.rid, 11)

    def test_non_switch_tool_with_plan_in_title_is_not_classified_as_plan(self):
        j = jobs.Job(1, "claude", "task", "title", self.dir)
        j.state = jobs.WORKING
        j._agent = unittest.mock.Mock()
        self.jobs._asked(j, {
            "id": 55,
            "params": {
                "toolCall": {
                    "title": "read LOOP_PLAN.md",
                    "kind": "execute",
                    "rawInput": {"command": "cat LOOP_PLAN.md"},
                },
                "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}],
            },
        })
        self.assertIsNotNone(j.question)
        self.assertFalse(j.question.plan)

        self.jobs._asked(j, {
            "id": 56,
            "params": {
                "toolCall": {
                    "title": "Read PLAN.md",
                    "kind": "read",
                    "rawInput": {"path": "PLAN.md"},
                },
                "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}],
            },
        })
        self.assertIsNotNone(j.question)
        self.assertFalse(j.question.plan)

    def test_failed_to_edit_mode_cancels_rid_and_fails_without_entering_edit_phase(self):
        j = jobs.Job(1, "claude", "task", "title", self.dir)
        j.state = jobs.NEEDS_YOU
        j._options = [{"id": "mode", "category": "mode", "currentValue": "plan",
                       "options": [{"value": "plan"}, {"value": "acceptEdits"}]}]
        j._sid = "s1"
        agent = unittest.mock.Mock()
        agent.request.side_effect = jobs.acp.AgentError("mode switch failed")
        j._agent = agent
        j.question = jobs.Question(
            "plan", "detail", (jobs.Option("go", "Go", "allow_once"),), True, rid=43
        )
        with self.jobs._lock:
            self.jobs.jobs.append(j)
        self.assertTrue(self.jobs.answer(1, "go"))
        self.assertEqual(j.state, jobs.FAILED)
        self.assertEqual(j.phase, "plan")
        self.assertTrue(j._stop.is_set())
        agent.reply.assert_called_once_with(43, {"outcome": {"outcome": "cancelled"}})

    def test_update_caps_job_text_at_output_max_chars(self):
        j = jobs.Job(1, "claude", "task", "title", self.dir)
        big = "x" * (jobs.acp.OUTPUT_MAX_CHARS + 200)
        self.jobs._update(j, {"params": {"update": {"sessionUpdate": "agent_message_chunk",
                                                    "content": {"type": "text", "text": big}}}})
        self.jobs._update(j, {"params": {"update": {"sessionUpdate": "agent_message_chunk",
                                                    "content": {"type": "text", "text": "more"}}}})
        self.assertEqual(len(j.text), jobs.acp.OUTPUT_MAX_CHARS)


if __name__ == "__main__":
    unittest.main()
