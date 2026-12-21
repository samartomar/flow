"""The Agent Client Protocol layer (decisions.md 2026-12-04, "Companions").

Refine and Ask used to start a fresh CLI process for every call (6.4 s measured for a
one-line rewrite with `claude -p`). Over ACP one agent process stays warm and a session
is ready before it is needed. These tests drive `flow.acp` against `fake_acp_agent.py`,
a stand-in that speaks the protocol; no real agent CLI is ever started here.
"""

import base64
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import flow.acp as acp
import flow.refine as refine_mod
from flow.refine import Cli

FAKE = str(Path(__file__).resolve().parent / "fake_acp_agent.py")
ARGV = (sys.executable, FAKE)


class FakeAgent(unittest.TestCase):
    """A pool whose agents are the fake, with a log of every request it received."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="flow-acp-test-")
        self.log = os.path.join(self.dir, "log.jsonl")
        self.env = {
            "FAKE_ACP_LOG": self.log,
            "FAKE_ACP_CONFIG": json.dumps([option("mode", "mode", "read-only", ["read-only"])]),
        }
        self.pool = acp.Pool(lambda name: ARGV, env=self._env)

    def _env(self, name):
        return {**os.environ, **self.env}

    def tearDown(self):
        self.pool.shutdown()

    def requests(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def methods(self):
        return [r["method"] for r in self.requests()]

    def ask(self, text="make it short", **kw):
        kw.setdefault("timeout", 10)
        return self.pool.invoke("claude", text, cwd=self.dir, **kw)


class TestAnAgentAnswers(FakeAgent):
    def test_the_answer_is_the_streamed_text_joined(self):
        out, reason, retry = self.ask("make it short")
        self.assertEqual(out, "ANSWER: MAKE IT SHORT")
        self.assertEqual(reason, "")
        self.assertFalse(retry)

    def test_it_says_hello_once_and_opens_a_session_in_the_folder_asked_for(self):
        self.ask()
        news = [r for r in self.requests() if r["method"] == "session/new"]
        self.assertEqual(self.methods()[0], "initialize")
        self.assertEqual(news[0]["params"]["cwd"], self.dir)
        self.assertEqual(news[0]["params"]["mcpServers"], [])


class TestTheProcessStaysWarm(FakeAgent):
    def test_two_calls_are_answered_by_one_process(self):
        self.ask("one")
        self.ask("two")
        pids = {r["pid"] for r in self.requests()}
        self.assertEqual(len(pids), 1)
        self.assertEqual(self.methods().count("initialize"), 1)

    def test_voice_session_is_scoped_to_one_conversation(self):
        from flow.voice_workspace import Conversation
        voice = Conversation()
        self.ask("one", conversation=voice)
        self.ask("two", conversation=voice)
        self.ask("rewrite")
        self.ask("new conversation", conversation=Conversation())
        ids = [r["params"]["sessionId"] for r in self.requests() if r["method"] == "session/prompt"]
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(len(set(ids)), 3)

    def test_every_call_gets_a_fresh_session_so_one_rewrite_never_sees_another(self):
        self.ask("one")
        self.ask("two")
        prompts = [r["params"]["sessionId"] for r in self.requests()
                   if r["method"] == "session/prompt"]
        self.assertEqual(len(set(prompts)), 2)

    def test_the_next_session_is_opened_before_it_is_needed(self):
        self.ask("one")
        deadline = time.time() + 5
        while time.time() < deadline and self.methods().count("session/new") < 2:
            time.sleep(0.05)
        self.assertEqual(self.methods().count("session/new"), 2,
                         "a spare session is opened as soon as one is used")


class TestTheAnswerStreams(FakeAgent):
    def test_each_chunk_is_reported_with_the_answer_so_far(self):
        self.env["FAKE_ACP_CHUNKS"] = "4"
        seen = []
        out, _, _ = self.ask("first sentence. " + "grow " * 40, on_chunk=seen.append)
        self.assertGreaterEqual(len(seen), 3)
        self.assertEqual(seen[-1], out)
        for a, b in zip(seen, seen[1:]):
            self.assertTrue(b.startswith(a), "each report extends the last")

    def test_rapid_tiny_chunks_are_throttled(self):
        self.env["FAKE_ACP_CHUNKS"] = "20"
        seen = []
        out, _, _ = self.ask("alpha beta gamma delta epsilon zeta", on_chunk=seen.append)
        self.assertEqual(seen[-1], out)
        self.assertLess(len(seen), 5)

    def test_a_listener_that_raises_does_not_cost_the_answer(self):
        def boom(_):
            raise RuntimeError("the surface went away")
        out, _, _ = self.ask("still", on_chunk=boom)
        self.assertEqual(out, "ANSWER: STILL")


class TestStoppingAndWaiting(FakeAgent):
    def test_a_cancel_stops_the_turn_and_says_so(self):
        self.env["FAKE_ACP_DELAY"] = "0.3"
        self.env["FAKE_ACP_CHUNKS"] = "20"
        cancel = threading.Event()
        threading.Timer(0.5, cancel.set).start()
        t = time.monotonic()
        out, reason, retry = self.ask(cancel=cancel)
        self.assertIsNone(out)
        self.assertIn("cancelled", reason)
        self.assertFalse(retry)
        self.assertLess(time.monotonic() - t, 3)
        self.assertIn("session/cancel", self.methods())

    def test_a_turn_past_its_time_is_cancelled_and_named(self):
        self.env["FAKE_ACP_DELAY"] = "0.4"
        self.env["FAKE_ACP_CHUNKS"] = "20"
        out, reason, retry = self.ask(timeout=1)
        self.assertIsNone(out)
        self.assertIn("timed out after 1s", reason)
        self.assertFalse(retry, "a slow agent is not retried as a one-shot: that doubles the wait")
        self.assertIn("session/cancel", self.methods())


class TestFailures(FakeAgent):
    def test_an_agent_that_will_not_start_hands_the_call_back_to_the_cli(self):
        self.env["FAKE_ACP_CRASH"] = "start"
        out, reason, retry = self.ask()
        self.assertIsNone(out)
        self.assertTrue(retry)
        self.assertIn("claude", reason)

    def test_an_agent_that_dies_mid_answer_is_replaced_next_time(self):
        self.env["FAKE_ACP_CRASH"] = "prompt"
        out, reason, retry = self.ask()
        self.assertIsNone(out)
        self.assertTrue(retry)
        self.env["FAKE_ACP_CRASH"] = ""
        out, _, _ = self.ask("again")
        self.assertEqual(out, "ANSWER: AGAIN")


class TestWhatTheAgentAsksFor(FakeAgent):
    def test_a_permission_request_is_declined(self):
        """Refine and Ask are read-only, as `--safe-mode` and codex's read-only sandbox
        made them before: an agent asking to run something is told no."""
        self.env["FAKE_ACP_PERMIT"] = "1"
        out, _, _ = self.ask()
        self.assertEqual(out, "ANSWER: MAKE IT SHORT")
        answer = [r for r in self.requests() if r["method"] == "permission_answer"][0]
        self.assertEqual(answer["result"], {"outcome": {"outcome": "cancelled"}})


class TestModelAndEffort(FakeAgent):
    def test_the_effort_asked_for_is_chosen_from_what_the_agent_offers(self):
        self.env["FAKE_ACP_MODELS"] = "gpt-astra[xhigh],gpt-astra[low],gpt-sol[low]"
        self.ask(effort="low")
        sets = [r["params"] for r in self.requests() if r["method"] == "session/set_model"]
        self.assertEqual(sets[0]["modelId"], "gpt-astra[low]")

    def test_a_named_model_wins_and_keeps_the_effort(self):
        self.env["FAKE_ACP_MODELS"] = "gpt-astra[xhigh],gpt-astra[low],gpt-sol[low]"
        self.ask(model="gpt-sol", effort="low")
        sets = [r["params"] for r in self.requests() if r["method"] == "session/set_model"]
        self.assertEqual(sets[0]["modelId"], "gpt-sol[low]")

    def test_nothing_is_set_when_the_agent_offers_no_models(self):
        self.ask(effort="low")
        self.assertNotIn("session/set_model", self.methods())

    def test_choose_model(self):
        offered = ["a[xhigh]", "a[low]", "b[low]", "plain"]
        self.assertEqual(acp.choose_model(offered, "a[xhigh]", "", "low"), "a[low]")
        self.assertEqual(acp.choose_model(offered, "a[xhigh]", "plain", "low"), "plain")
        self.assertIsNone(acp.choose_model(offered, "a[low]", "", "low"))
        self.assertIsNone(acp.choose_model(offered, "a[xhigh]", "missing", "low"))


def option(cid, category, current, values):
    return {"id": cid, "category": category, "currentValue": current, "type": "select",
            "options": [{"value": v, "name": v} for v in values]}


#: As claude-agent-acp 0.114.0 offered them on 2026-12-04.
CLAUDE_OPTIONS = [option("model", "model", "default", ["default", "opus", "sonnet", "haiku"]),
                  option("effort", "thought_level", "default", ["default", "low", "high", "max"]),
                  option("mode", "mode", "auto", ["default", "acceptEdits", "plan", "auto"])]


class TestSettingsByCategory(FakeAgent):
    def test_choose_config_reads_categories_not_vendor_names(self):
        picks = dict(acp.choose_config(CLAUDE_OPTIONS, "", "low"))
        self.assertEqual(picks, {"effort": "low", "mode": "plan"})
        kimi = [option("thinking", "thought_level", "max", ["low", "high", "max"])]
        self.assertEqual(acp.choose_config(kimi, "", "low"), [("thinking", "low")])
        codex = [option("mode", "mode", "agent", ["read-only", "workspace-write", "agent"])]
        self.assertEqual(acp.choose_config(codex, "", "low"), [("mode", "read-only")])
        copilot = [option("mode", "mode", "x#agent", ["x#agent", "x#plan", "x#autopilot"])]
        self.assertEqual(acp.choose_config(copilot, "", "low"), [("mode", "x#plan")])

    def test_a_named_model_is_set_and_an_unknown_one_is_left_alone(self):
        self.assertIn(("model", "sonnet"), acp.choose_config(CLAUDE_OPTIONS, "sonnet", "low"))
        self.assertNotIn("model", dict(acp.choose_config(CLAUDE_OPTIONS, "gpt-9", "low")))

    def test_the_session_is_made_read_only_and_low_effort_before_it_answers(self):
        self.env["FAKE_ACP_CONFIG"] = json.dumps(CLAUDE_OPTIONS)
        out, _, _ = self.ask(effort="low")
        self.assertTrue(out.startswith("ANSWER"))
        sets = [(r["params"]["configId"], r["params"]["value"]) for r in self.requests()
                if r["method"] == "session/set_config_option"]
        self.assertEqual(sorted(sets), [("effort", "low"), ("mode", "plan")])
        last_set = max(i for i, m in enumerate(self.methods()) if m == "session/set_config_option")
        self.assertLess(last_set, self.methods().index("session/prompt"))

    def test_an_agent_that_will_not_go_read_only_is_not_asked(self):
        self.env["FAKE_ACP_CONFIG"] = json.dumps(CLAUDE_OPTIONS)
        self.env["FAKE_ACP_REFUSE"] = "mode"
        out, reason, retry = self.ask()
        self.assertIsNone(out)
        self.assertIn("read-only", reason)
        self.assertTrue(retry, "the one-shot CLI, which is read-only by its flags, may still answer")
        self.assertNotIn("session/prompt", self.methods())

    def test_a_refused_model_is_not_mistaken_for_a_refused_mode(self):
        self.env["FAKE_ACP_CONFIG"] = json.dumps(CLAUDE_OPTIONS)
        self.env["FAKE_ACP_REFUSE"] = "model"
        out, reason, retry = self.ask(model="sonnet")
        self.assertIsNone(out)
        self.assertTrue(retry)
        self.assertIn("selected model", reason)
        self.assertNotIn("session/prompt", self.methods())

    def test_a_refused_effort_costs_nothing(self):
        self.env["FAKE_ACP_CONFIG"] = json.dumps(CLAUDE_OPTIONS)
        self.env["FAKE_ACP_REFUSE"] = "effort"
        out, _, _ = self.ask()
        self.assertTrue(out.startswith("ANSWER"))


class TestTheCleanProfile(unittest.TestCase):
    def test_claude_starts_without_the_users_hooks_and_settings(self):
        """Measured 2026-12-04: with the user's settings, claude's session took 4.0 s to
        open and its answer began with a hook's notice; without them, 0.7 s and none."""
        self.assertEqual(acp.ROUTES["claude"].meta,
                         {"claudeCode": {"options": {"settingSources": []}}})

    def test_every_measured_agent_has_a_route(self):
        self.assertEqual(set(acp.ROUTES), {"claude", "codex", "kiro-cli", "copilot",
                                           "opencode", "kimi"})


class TestShutdown(FakeAgent):
    def test_shutdown_ends_the_agent_process(self):
        self.ask()
        agent = self.pool._agents["claude"]
        self.pool.shutdown()
        self.assertIsNotNone(agent.proc.poll())


class TestRefineUsesItWhenAsked(unittest.TestCase):
    """`refine._call` asks the warm agent first when `use_acp`, else the one-shot CLI."""

    def setUp(self):
        ro = json.dumps([option("mode", "mode", "read-only", ["read-only"])])
        self.pool = acp.Pool(lambda name: ARGV, env=lambda n: {**os.environ, "FAKE_ACP_CONFIG": ro})
        patcher = mock.patch.object(acp, "POOL", self.pool)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.pool.shutdown)

    def call(self, cli, **kw):
        return refine_mod._call(cli, "", "low", "hello", timeout=10,
                                cwd=tempfile.gettempdir(), **kw)

    def test_off_unless_asked_so_nothing_changes_for_a_caller_that_does_not(self):
        with mock.patch.object(refine_mod, "_invoke", return_value=("cli", "")) as run:
            out, _ = self.call(Cli("claude", ("claude", "-p")))
        self.assertEqual(out, "cli")
        run.assert_called_once()

    def test_asked_the_answer_comes_from_the_agent(self):
        with mock.patch.object(refine_mod, "_invoke") as run:
            out, reason = self.call(Cli("claude", ("claude", "-p")), use_acp=True)
        self.assertEqual(out, "ANSWER: HELLO")
        run.assert_not_called()

    def test_an_agent_that_cannot_start_falls_back_to_the_one_shot(self):
        broken = acp.Pool(lambda name: (sys.executable, "-c", "import sys; sys.exit(2)"),
                          env=lambda n: dict(os.environ))
        self.addCleanup(broken.shutdown)
        with mock.patch.object(acp, "POOL", broken),                 mock.patch.object(refine_mod, "_invoke", return_value=("from the cli", "")) as run:
            out, _ = self.call(Cli("claude", ("claude", "-p")), use_acp=True)
        self.assertEqual(out, "from the cli")
        run.assert_called_once()

    def test_chunks_reach_the_caller_of_ask(self):
        seen = []
        with mock.patch.object(refine_mod, "available", return_value=[Cli("claude", ("claude",))]):
            answer, who = refine_mod.ask("what is up", cli=Cli("claude", ("claude", "-p")),
                                         timeout=10, use_acp=True, on_chunk=seen.append)
        self.assertTrue(seen)
        self.assertIn("WHAT IS UP", seen[-1])
        self.assertIn("WHAT IS UP", answer)

    def test_a_cli_with_no_route_goes_straight_to_the_one_shot(self):
        with mock.patch.object(refine_mod, "_invoke", return_value=("cli", "")) as run:
            out, _ = self.call(Cli("gemini", ("gemini",)), use_acp=True)
        self.assertEqual(out, "cli")
        run.assert_called_once()

    def test_the_session_takes_it_from_the_profile_and_is_off_without_one(self):
        from flow.profile import Profile
        from flow.session import Session

        path = Path(tempfile.mkdtemp(prefix="flow-acp-profile-")) / "profile.json"
        self.assertFalse(Profile(path).acp, "off until Ask streams its answers")
        self.assertFalse(Session(asr=None, mic=None, profile=Profile(path)).use_acp)
        self.assertFalse(Session(asr=None, mic=None).use_acp)
        on = Profile(path)
        on.acp = True
        on.save()
        self.assertTrue(Session(asr=None, mic=None, profile=Profile(path)).use_acp)


if __name__ == "__main__":
    unittest.main()


class TestAPicture(FakeAgent):
    """A screenshot goes in the prompt as an ACP image block (decisions.md 2026-12-04)."""

    def setUp(self):
        super().setUp()
        self.png = os.path.join(self.dir, "screen.png")
        with open(self.png, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\nfake")

    def prompt_blocks(self):
        return [r["params"]["prompt"] for r in self.requests()
                if r["method"] == "session/prompt"][-1]

    def test_it_follows_the_words_as_an_image_block(self):
        out, _reason, _retry = self.ask("what is this error", image=self.png)
        self.assertEqual(out, "ANSWER: WHAT IS THIS ERROR")
        text, picture = self.prompt_blocks()
        self.assertEqual(text, {"type": "text", "text": "what is this error"})
        self.assertEqual(picture["type"], "image")
        self.assertEqual(picture["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(picture["data"]), b"\x89PNG\r\n\x1a\nfake")

    def test_an_agent_that_takes_no_pictures_is_not_asked_blind(self):
        self.env["FAKE_ACP_NO_IMAGE"] = "1"
        out, reason, retry = self.ask("what is this error", image=self.png)
        self.assertIsNone(out)
        self.assertIn("does not take pictures", reason)
        self.assertTrue(retry, "its one-shot may still take one")
        self.assertNotIn("session/prompt", self.methods())

    def test_without_a_picture_the_prompt_is_the_words_alone(self):
        self.ask("make it short")
        self.assertEqual(self.prompt_blocks(), [{"type": "text", "text": "make it short"}])


class TestSecurityAndConcurrency(FakeAgent):
    def test_fails_closed_when_config_options_have_no_read_only_mode(self):
        for cfg in ([], [option("mode", "mode", "auto", ["auto", "acceptEdits"])]):
            with self.subTest(cfg=cfg):
                self.env["FAKE_ACP_CONFIG"] = json.dumps(cfg)
                out, reason, retry = self.ask("hello")
                self.assertIsNone(out)
                self.assertTrue(retry)
                self.assertIn("read-only", reason)
                self.assertNotIn("session/prompt", self.methods())

    def test_pool_agent_serializes_concurrent_startup(self):
        starts = []
        gate = threading.Event()
        real_start = acp.Agent.start

        def slow_start(agent_self):
            starts.append(agent_self)
            gate.wait(2)
            return real_start(agent_self)

        with mock.patch.object(acp.Agent, "start", slow_start):
            results = []
            t1 = threading.Thread(target=lambda: results.append(self.pool._agent("claude")))
            t2 = threading.Thread(target=lambda: results.append(self.pool._agent("claude")))
            t1.start()
            t2.start()
            time.sleep(0.05)
            gate.set()
            t1.join(5)
            t2.join(5)
        self.assertEqual(len(starts), 1)
        self.assertEqual(len(results), 2)
        self.assertIs(results[0], results[1])

    def test_agent_close_is_idempotent_and_wakes_waiters(self):
        self.ask("hi")
        agent = self.pool._agents["claude"]
        agent.close()
        agent.close()
        self.assertIsNotNone(agent.proc)
        self.assertFalse(agent.alive)
        with self.assertRaises(acp.AgentError):
            agent.response(99999, 0.1)

    def test_take_ignores_non_dict_and_response_allows_null_error(self):
        agent = acp.Agent("claude", ARGV, {}, {})
        agent._take("null\n")
        agent._take("[1, 2, 3]\n")
        agent._take('{"id": 7, "error": null, "result": {"ok": true}}\n')
        self.assertEqual(agent.response(7, 0.1), {"ok": True})

    def test_resolve_route_rejects_untrusted_cwd_executable(self):
        cwd_exe = os.path.join(os.getcwd(), "claude-agent-acp")
        with mock.patch("flow.refine._which", return_value=cwd_exe):
            self.assertIsNone(acp.resolve_route("claude"))

    def test_invoke_and_prewarm_with_none_cwd_use_neutral_cwd(self):
        out, reason, retry = self.pool.invoke("claude", "hello", timeout=10, cwd=None)
        self.assertEqual((out, reason, retry), ("ANSWER: HELLO", "", False))
        self.pool.prewarm("claude", None)
        deadline = time.time() + 5
        while time.time() < deadline and self.methods().count("session/new") < 2:
            time.sleep(0.05)
        cwds = [r["params"]["cwd"] for r in self.requests() if r["method"] == "session/new"]
        expected = os.path.realpath(refine_mod._neutral_cwd())
        self.assertTrue(cwds)
        for used in cwds:
            self.assertEqual(os.path.realpath(used), expected)
            if os.path.realpath(os.getcwd()) != expected:
                self.assertNotEqual(os.path.realpath(used), os.path.realpath(os.getcwd()))

    def test_start_refuses_unsafe_cmd_shim_args_before_spawning(self):
        agent = acp.Agent("claude", ("C:/npm/claude-agent-acp.cmd", "--bad&calc"), {}, {})
        with mock.patch("flow.acp.subprocess.Popen") as popen:
            with self.assertRaisesRegex(acp.AgentError, "unsafe"):
                agent.start()
        popen.assert_not_called()

    def test_read_kills_process_and_fails_closed_on_oversized_line(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.stdout = mock.Mock()
        proc.stdout.readline.return_value = "x" * (acp._MAX_LINE_BYTES + 2)
        agent = acp.Agent("claude", ARGV, {}, {})
        agent.proc = proc
        with mock.patch("flow.refine._kill_tree") as kill_tree:
            agent._read()
        kill_tree.assert_called_once_with(proc)
        self.assertIn("max line size", agent._dead)

    def test_timed_out_request_adds_rid_to_ignored_and_discards_late_reply(self):
        agent = acp.Agent("claude", ARGV, {}, {})
        agent.send_request = mock.Mock(return_value=42)
        agent.response = mock.Mock(return_value=None)
        with self.assertRaises(acp.AgentError):
            agent.request("initialize", {}, 0.1)
        self.assertIn(42, agent._ignored)
        agent._take('{"id": 42, "result": {"late": true}}\n')
        self.assertNotIn(42, agent._responses)
        self.assertNotIn(42, agent._ignored)

    def test_pool_invoke_caps_streaming_chunks_at_output_max_chars(self):
        agent = mock.Mock()
        agent.alive = True
        agent.prompt_caps = {}
        sess = {
            "sessionId": "s1",
            "configOptions": [{"id": "mode", "category": "mode", "currentValue": "read-only",
                               "options": [{"value": "read-only"}]}],
        }
        agent.warm.return_value = sess
        agent.new_session.return_value = sess
        agent.take_session.return_value = sess
        listeners = {}
        agent.listen.side_effect = lambda sid, fn: listeners.__setitem__(sid, fn)

        def send_req(method, params):
            cb = listeners["s1"]
            big = "a" * (acp.OUTPUT_MAX_CHARS + 500)
            cb({"params": {"update": {"sessionUpdate": "agent_message_chunk",
                                      "content": {"type": "text", "text": big}}}})
            cb({"params": {"update": {"sessionUpdate": "agent_message_chunk",
                                      "content": {"type": "text", "text": "extra"}}}})
            return 1

        agent.send_request.side_effect = send_req
        agent.response.return_value = {"stopReason": "end_turn"}
        pool = acp.Pool(lambda _n: ARGV)
        pool._agent = mock.Mock(return_value=agent)
        out, reason, retry = pool.invoke("claude", "hello", timeout=5, cwd=self.dir)
        self.assertEqual((reason, retry), ("", False))
        self.assertEqual(len(out), acp.OUTPUT_MAX_CHARS)
