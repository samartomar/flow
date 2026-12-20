import json
import time
import unittest
from unittest.mock import patch

from flow import agents, refine
from flow.agent_catalog import Catalog, models
from flow.profile import Profile
from test_converse import session
from test_home import Pumped


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.s = self.h.session
        installed = patch.object(refine, "resolve", return_value="/local/cli")
        installed.start()
        self.addCleanup(installed.stop)

    def save(self, **params):
        status, result = self.h.call("POST", "/api/agents/preferences", params)
        self.assertEqual(status, 200, result)
        return result

    def test_restart_and_isolation(self):
        self.save(cli="codex", model="gpt-test", effort="high")
        self.save(cli="claude", model="opus", effort="medium")
        profile = Profile(self.h.folder / "profile.json")
        self.assertTrue(profile.load())
        s = session(profile=profile)
        self.assertEqual(s.cli.name, "claude")
        self.assertEqual(agents.config(s)["model"], "opus")
        s.exchanges = [{"kind":"asked","text":"First","cli":"claude"},
                       {"kind":"answered","text":"First answer","cli":"codex"}]
        self.assertEqual(agents.config(s, chat=True)["model"], "gpt-test")
        self.assertEqual(agents.config(s, chat=True)["effort"], "high")
        self.assertEqual(agents.config(s, chat=True)["cli"].name, "codex")
        s.new_conversation()
        self.assertEqual(agents.config(s, chat=True)["cli"].name, "claude")

    def test_default_change_preserves_the_current_conversation(self):
        self.save(cli="claude")
        self.s.exchanges = [{"kind":"answered","text":"Prior answer","cli":"claude"}]
        old = self.s.conversation
        self.save(cli="codex")
        self.assertEqual(self.s.conversation, old)
        self.assertEqual(self.s.exchanges[0]["text"], "Prior answer")
        self.assertEqual(agents.config(self.s, chat=True)["cli"].name, "claude")
        self.assertEqual(agents.config(self.s)["cli"].name, "codex")

    def test_followup_keeps_original_agent_and_context_until_new_conversation(self):
        from flow.session import CONVERSE
        s = session(profile=self.h.profile)
        s.toggle_mode(to=CONVERSE)
        agents.update(s, {"cli":"codex", "model":"gpt-test"})
        with patch("flow.session.ask", return_value=("First reply", "codex")) as call:
            s.draft.set("First question")
            s.send()
            s.wait_idle(timeout=5)
            s.draft.set("Follow up")
            agents.update(s, {"cli":"claude", "model":"opus"})
            s.send()
            s.wait_idle(timeout=5)
            self.assertEqual(call.call_args.kwargs["cli"].name, "codex")
            self.assertEqual(call.call_args.kwargs["model"], "gpt-test")
            self.assertIn("First question", str(call.call_args.kwargs["context"]))
            self.assertIn("Follow up", str(call.call_args.args))
            s.new_conversation()
            s.draft.set("New topic")
            s.send()
            s.wait_idle(timeout=5)
            self.assertEqual(call.call_args.kwargs["cli"].name, "claude")
            self.assertEqual(call.call_args.kwargs["model"], "opus")
            self.assertFalse(call.call_args.kwargs["context"])

    def test_auto_uses_each_candidates_own_model(self):
        self.save(provider="codex", model="gpt-test")
        self.save(provider="claude", model="opus")
        with patch.object(refine, "available", return_value=[refine.named(n) for n in ("codex","claude")]), \
             patch.object(refine, "_call", side_effect=[(None, "failed"), ("done", "")]) as call:
            refine.ask("hello", **agents.config(self.s, chat=True))
            self.assertEqual([c.args[1] for c in call.call_args_list], ["gpt-test", "opus"])

    def test_reject_invalid_and_busy_without_mutation(self):
        self.s.asking = True
        for params in [{"provider":"agy","task":"jobs"}, {"cli":"codex"},
                       {"provider":"claude","model":"--bad"}, {"provider":"other"}]:
            self.assertEqual(self.h.call("POST", "/api/agents/preferences", params)[0], 400)
        self.assertFalse(self.h.profile.agents)
        self.assertEqual(self.h.call("POST", "/api/agents/login", {"provider":"other"})[0], 400)

    def test_sign_in_runs_once_and_never_returns_account_output(self):
        catalog = Catalog()
        self.addCleanup(catalog.close)
        def run(name, args, **kwargs):
            return 0, "private account information"
        with patch.object(catalog, "run", side_effect=run) as launch:
            catalog.read(login="claude")
            for _ in range(200):
                if not catalog.active:
                    break
                time.sleep(.01)
            data = catalog.read()
            self.assertEqual(data["claude"]["status"], "connected")
            self.assertNotIn("private", json.dumps(data))
            self.assertEqual(sum(bool(c.kwargs.get("login")) for c in launch.call_args_list), 1)

    def test_reset_to_cli_default_omits_model_argument(self):
        for name, model in (("agy", "gemini-4-hydrogen-high"), ("kiro-cli", "auto")):
            self.save(cli=name, model=model)
            self.assertIn(model, refine.tuned(**agents.config(self.s)).argv)
            self.save(provider=name, model="")
            self.assertNotIn("--model", refine.tuned(**agents.config(self.s)).argv)
            self.assertEqual(self.h.profile.agents["models"][name], "")
            self.assertNotIn("--effort", refine.tuned(**agents.config(self.s)).argv)

    def test_catalog_rejects_oversized_rpc_line_and_reaps_group(self):
        with patch("flow.refine.resolve", return_value="/codex"), \
                patch("flow.agent_catalog.subprocess.Popen") as launch, \
                patch("flow.refine._kill_tree") as kill:
            child = launch.return_value
            child.stdout.readline.return_value = "x" * (1024 * 1024 + 1)
            with self.assertRaises(OSError):
                Catalog().run("codex", ["app-server"], rpc=True)
            child.stdout.readline.assert_called_once_with(1024 * 1024 + 1)
            kill.assert_called_with(child)
            child.wait.assert_called_once()

    def test_model_formats(self):
        data = [{"model":"one","supportedReasoningEfforts":[{"reasoningEffort":"high"}]},
                {"model":"two","hidden":True}]
        self.assertEqual(models("codex",json.dumps({"result":{"data":data}})), {"one":["high"]})
        self.assertEqual(models("kiro-cli",'{"models":[{"model_name":"one"}]}'), {"one":[]})
        self.assertIn("Gemini 4 Hydrogen",models("agy","  * Gemini 4 Hydrogen"))

    def test_catalog_skips_non_json_and_non_dict_rpc_lines(self):
        import io
        with patch("flow.refine.resolve", return_value="/codex"), \
                patch("flow.agent_catalog.subprocess.Popen") as launch, \
                patch("flow.refine._kill_tree"):
            child = launch.return_value
            child.stdout = io.StringIO('banner\nnull\n{"id": 1}\n{"id": 2, "result": {"data": []}}\n')
            child.wait.return_value = 0
            code, line = Catalog().run("codex", ["app-server"], rpc=True)
            self.assertEqual(code, 0)
            self.assertIn('"id": 2', line)

    def test_catalog_queues_login_when_check_is_already_active(self):
        import threading
        catalog = Catalog()
        self.addCleanup(catalog.close)
        first_started = threading.Event()
        release_first = threading.Event()
        seen_login = []

        def fake_run(name, args, **kwargs):
            seen_login.append((name, bool(kwargs.get("login"))))
            if not kwargs.get("login") and len(seen_login) == 1:
                first_started.set()
                release_first.wait(2)
            return 0, ""

        with patch.object(catalog, "run", side_effect=fake_run):
            catalog.read(refresh="claude")
            self.assertTrue(first_started.wait(2))
            catalog.read(login="claude")
            release_first.set()
            for _ in range(200):
                if not catalog.active:
                    break
                time.sleep(0.01)
        self.assertTrue(any(login for name, login in seen_login if name == "claude"))
