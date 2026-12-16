"""Antigravity is an explicit one-shot text provider. No Google login required here."""
import json
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from flow import refine
from test_home import Pumped


class Antigravity(unittest.TestCase):
    def setUp(self):
        self.cli = refine.named("agy")

    def test_manual_only_and_default_model(self):
        with patch.object(refine, "resolve", side_effect=lambda c: c.name == "agy"):
            self.assertEqual(refine.selectable(), [self.cli])
            self.assertEqual(refine.available(), [])
            self.assertIsNone(refine.ask("hello")[0])
        argv = refine.tuned(self.cli).argv
        self.assertNotIn("--model", argv)
        argv = refine.tuned(self.cli, "gemini-4-hydrogen-high").argv
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-hydrogen-high")
        self.assertEqual(argv.count("--model"), 1)
        self.assertIn("Gemini custom", refine.tuned(self.cli, "Gemini custom").argv)
        self.assertTrue(self.cli.neutral_cwd)
        self.assertIn("--disable-slash-commands", argv)
        deny = json.loads(argv[argv.index("--settings")+1])["permissions"]["deny"]
        self.assertTrue({"command(*)", "write_file(*)", "mcp(*)"} <= set(deny))

    def test_home_can_select_antigravity_and_return_to_auto(self):
        h = Pumped(self)
        h.session.cli_model = "previous-model"
        with patch.object(refine, "resolve", side_effect=lambda c: c.name == "agy"):
            status, page = h.call("POST", "/api/agent", {"cli": "agy"})
            self.assertEqual(status, 200)
            self.assertEqual(page["agent"]["pinned"], "agy")
            self.assertEqual(page["agent"]["available"], ["agy"])
            self.assertEqual(page["agent"]["model"], "")
            settings = h.call("GET", "/api/settings")[1]
            self.assertEqual(settings["agent"]["label"], "Antigravity")
            self.assertEqual(settings["agent"]["choices"], ["auto", "agy"])
            ask = h.call("GET", "/api/ask")[1]
            self.assertEqual(ask["current"]["model"], "")
            self.assertEqual(h.call("POST", "/api/agent", {"cli": "auto"})[0], 200)
            self.assertIsNone(h.session.cli)
            self.assertEqual(h.session.cli_model, "previous-model")

    def test_multiline_stdin_and_only_the_final_answer_for_ask_and_refine(self):
        # Read the real child process input, including EOF. No prompt on argv.
        script = r'''
import json, sys
assert all("preserve" not in arg for arg in sys.argv[1:])
event, = sys.stdin.readlines()
request = json.loads(event)
assert request["event"] == "user"
assert 'preserve "A"\nB' in request["message"]["content"]
print(json.dumps({"event": "init", "init": {}}))
print(json.dumps({"event": "step_update", "step_update": {"text_delta": "partial"}}))
print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "Final text."}}))
'''
        cli = replace(self.cli, argv=(sys.executable, "-c", script, *self.cli.argv[1:]))
        with patch.object(refine, "resolve", return_value=sys.executable):
            for call in (refine.ask, lambda x, **kw: refine.refine(x, "polish", **kw)):
                self.assertEqual(call('preserve "A"\nB', cli=cli, use_acp=True),
                                 ("Final text.", "agy"))

    def test_workspace_ask_recovers_empty_success_once_with_same_model(self):
        from pathlib import Path
        cwd = str(Path(__file__).resolve().parents[1])
        empty = refine._agy_result('{"event":"result","result":{"status":"SUCCESS","response":""}}', "", 0)
        # Model three seconds spent in the first call, even on coarse system clocks.
        with patch.object(refine, "time") as clock, patch.object(refine, "_invoke") as invoke:
            clock.monotonic.return_value = 100.0

            def respond(*args, **kwargs):
                if invoke.call_count == 1:
                    clock.monotonic.return_value += 3.0
                    return empty
                return "A speech app.", ""

            invoke.side_effect = respond
            self.assertEqual(refine.ask("Describe this project in one line.", cli=self.cli,
                                        model="gemini-4-hydrogen-high", cwd=cwd),
                             ("A speech app.", "agy"))
        self.assertEqual(invoke.call_count, 2)
        for call in invoke.call_args_list:
            self.assertIn("gemini-4-hydrogen-high", call.args[0].argv)
            self.assertIn("read_file", call.args[1])
            self.assertIn(str(Path(cwd) / "README.md"), call.args[1])
            self.assertTrue(call.args[0].neutral_cwd)
        first, retry = invoke.call_args_list
        self.assertEqual(retry.kwargs["timeout"], first.kwargs["timeout"] - 3.0)

    def test_ask_grants_only_the_selected_workspace_even_outside_temp(self):
        from pathlib import Path
        cwd = str(Path(__file__).resolve().parents[1])
        with patch.object(refine, "_invoke", return_value=("Project summary.", "")) as invoke:
            refine.ask("Tell me about this project", cli=self.cli, cwd=cwd)
            cli = invoke.call_args.args[0]
            self.assertIn("--add-dir", cli.argv)
            self.assertEqual(cli.argv[cli.argv.index("--add-dir")+1], cwd)
            self.assertEqual(cli.argv.count("--add-dir"), 1)
            self.assertTrue(cli.neutral_cwd)
            self.assertEqual(cli.argv[cli.argv.index("--mode")+1], "plan")
            self.assertIn("write_file(*)", cli.argv[cli.argv.index("--settings")+1])
            refine.ask("No project", cli=self.cli)
            self.assertNotIn("--add-dir", invoke.call_args.args[0].argv)
            refine.refine("draft", "polish", cli=self.cli, cwd=cwd)
            self.assertNotIn("--add-dir", invoke.call_args.args[0].argv)

    def test_denied_read_is_actionable_and_never_retried_as_an_empty_success(self):
        stream = json.dumps({"event":"result","result":{"status":"SUCCESS",
                             "response":"","denied_actions":[{"name":"read_file","path":"private"}]}})
        result = refine._agy_result(stream, "", 0)
        with patch.object(refine, "_invoke", return_value=result) as invoke:
            answer, reason = refine.ask("Tell me about it", cli=self.cli)
        self.assertIsNone(answer)
        self.assertIn("denied", reason.lower())
        self.assertNotIn("private", reason)
        invoke.assert_called_once()

    def test_no_automatic_retry_on_auth_failure_or_rewrite(self):
        with patch.object(refine, "_invoke", return_value=(None, "login required")) as invoke:
            self.assertIsNone(refine.ask("Test", cli=self.cli)[0])
            invoke.assert_called_once()
        with patch.object(refine, "_invoke", return_value=(None, "Antigravity returned no usable answer")) as invoke:
            self.assertIsNone(refine.refine("Text", "Polish", cli=self.cli)[0])
            invoke.assert_called_once()

    def test_success_with_empty_final_field_uses_only_completed_answer(self):
        def step(kind, index, state, delta):
            return json.dumps({"event":"step_update", "step_update":{
                "step_type":kind, "step_index":index, "state":state, "text_delta":delta}})
        final = json.dumps({"event":"result", "result":{"status":"SUCCESS", "response":""}})
        thinking = step("thinking", 1, "DONE", "private")
        active = step("agent_response", 2, "ACTIVE", "Hello")
        done = step("agent_response", 2, "DONE", " world.")
        stream = "\n".join([thinking, active, done, final])
        self.assertEqual(refine._agy_result(stream, "", 0), ("Hello world.", ""))
        for bad in (stream.replace("SUCCESS","ERROR"), stream.replace(done,""),
                    stream.replace(done,step("agent_response",3,"ACTIVE","partial")),
                    stream.replace(final,""), stream.replace(final,thinking+"\n"+final)):
            self.assertIsNone(refine._agy_result(bad, "", 0)[0])
        self.assertIsNone(refine._agy_result(stream, "", 1)[0])

    def test_invalid_partial_failed_and_ambiguous_streams_cannot_be_applied(self):
        good = '{"event":"result","result":{"status":"SUCCESS","response":"ok"}}'
        for stream in ("", "plain text", "null", '{"event":"step_update"}',
                       '{"event":"result","result":{"status":"ERROR","response":"private"}}',
                       good + "\n" + good):
            text, reason = refine._agy_result(stream, "", 0)
            self.assertIsNone(text)
            self.assertNotIn("private", reason)
        self.assertIsNone(refine._agy_result(good, "failed", 1)[0])
        self.assertIn("agy login", refine._agy_result("", "authentication required", 1)[1])
