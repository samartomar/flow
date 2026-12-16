"""The same workspace contract applies before any provider runs."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flow import agents, refine
from flow.voice_workspace import Conversation, inspect_project, save_answer


class VoiceWorkspace(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "AGENTS.md").write_text("See docs/team.md", encoding="utf-8")
        (self.root / "docs").mkdir()
        (self.root / "docs/team.md").write_text("Use short routes.", encoding="utf-8")
        skill = self.root / ".agents/skills/grill-me/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("Ask about the route first.", encoding="utf-8")

    def test_external_review_never_implies_access(self):
        for name in agents.NAMES:
            with self.subTest(provider=name), patch.object(refine, "_invoke") as run:
                voice = Conversation()
                answer, _ = refine.ask("Review https://github.com/example/demo for offline use",
                                       cli=refine.named(name), conversation=voice)
                self.assertIn("README", answer)
                run.assert_not_called()
                run.return_value = ("Test with the network disabled.", "")
                refine.ask("What about feasibility?", cli=refine.named(name), conversation=voice)
                prompt = run.call_args.args[1]
                self.assertIn("unverified", prompt)
                self.assertNotIn("https://github.com", prompt)

    def test_optional_excerpts_and_followup_across_agents(self):
        for name in agents.NAMES:
            with self.subTest(provider=name), patch.object(refine, "_invoke", return_value=("OK", "")) as run:
                refine.ask("Review this project", cwd=str(self.root), cli=refine.named(name),
                           context=["Use voice"], conversation=Conversation(excerpts=False))
                prompt = run.call_args.args[1]
                self.assertNotIn("Use short routes.", prompt)
                self.assertIn("next decision", prompt)

    def test_local_inventory_in_explore_for_every_provider(self):
        skill = self.root / ".kiro/skills/route-check/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("Private skill body")
        (self.root / "AGENTS.md").write_text("Use Matt Pocock skills and aih-extensions.")
        with patch("flow.voice_workspace.Path.home", return_value=self.root), patch.object(refine, "_invoke") as run:
            for name in agents.NAMES:
                for question in ("What frameworks do you have installed?", "Which skills are available?"):
                    result, label = refine.ask(question, cwd=str(self.root), cli=refine.named(name),
                                               conversation=Conversation())
                    self.assertEqual(label, "Flow")
                    self.assertIn("route-check", result)
                    self.assertIn("aih-extensions", result)
                    self.assertNotIn("Private skill body", result)
            run.assert_not_called()

    def test_develop_runs_only_preselected_checks(self):
        from flow.ask_access import allowed, check_command, run_check
        self.assertFalse(allowed("Explore", "build"))
        self.assertTrue(allowed("Develop", "patch"))
        self.assertTrue(allowed("Execute", "patch"))
        self.assertFalse(allowed("Execute", "shell"))
        with self.assertRaises(ValueError):
            check_command(self.root, "shell")
        (self.root / "tests").mkdir()
        (self.root / "tests/test_sample.py").write_text("import unittest\nclass Sample(unittest.TestCase):\n    def test_ok(self): pass\n")
        self.assertEqual(run_check(self.root, check_command(self.root, "test")), "passed")

    def test_local_and_remote_status_are_separate_and_do_not_invoke_agent(self):
        with patch("flow.ask_access.git", side_effect=["## topic...origin/topic", "topic", "abc", "git@github.com:example/demo.git"]), \
                patch("flow.ask_access._tool", return_value="gh"), \
                patch("flow.ask_access._read", side_effect=[OSError(), "[4]"]) as get, \
                patch.object(refine, "_invoke") as invoke:
            answer, _ = refine.ask("Go through the local and remote GitHub states. Is it clean?",
                                   cwd=str(self.root), conversation=Conversation())
            self.assertIn("Working tree clean", answer)
            self.assertIn("could not be verified", answer)
            self.assertIn("#4", answer)
            self.assertIn("GET", get.call_args.args[0])
            invoke.assert_not_called()

    def test_github_prefix_matches_do_not_count_as_published(self):
        from flow.ask_access import github
        with patch("flow.ask_access.git", return_value="https://github.com/example/demo.git"), \
                patch("flow.ask_access._tool", return_value="gh"), \
                patch("flow.ask_access._read", side_effect=['[["refs/heads/topic-other","abc"]]', "[]"]):
            self.assertIn("no matching remote branch", github(self.root, "topic", "abc"))

    def test_discussing_does_not_start_the_interview(self):
        c = Conversation()
        for q in ["Is Grill Me available?", "Do you have access to grill-with-docs skill?"]:
            self.assertIn("grill-me", inspect_project(self.root, q, c))
            self.assertEqual(c.interview, "")
        inspect_project(self.root, "Please grill me on launch", c)
        self.assertEqual(c.interview, "grill-me")

    def test_actual_launch_directory_and_opt_out(self):
        for name in agents.NAMES:
            for enabled in (True, False):
                with self.subTest(name=name, enabled=enabled), patch.object(
                        refine, "_run", return_value=("OK", "")) as run:
                    refine.ask("Inspect the scroll handler", cli=refine.named(name),
                               cwd=str(self.root), conversation=Conversation(excerpts=enabled))
                    self.assertEqual(Path(run.call_args.kwargs["cwd"]).resolve() == self.root.resolve(), enabled)
                    if enabled:
                        self.assertNotIn("Do not call tools", run.call_args.args[2])
                        self.assertIn("Do not create branches", run.call_args.args[2])

    def test_inherited_git_paths_dont_redirect_ask(self):
        from dataclasses import replace
        for name in agents.NAMES:
            cli = replace(refine.named(name), conversation=Conversation())
            env = refine._agent_env(cli, {"Git_Dir": "/other", "GIT_WORK_TREE": "/other"})
            self.assertNotIn("Git_Dir", env)
            self.assertNotIn("GIT_WORK_TREE", env)

    def test_typed_ask_also_runs_in_selected_checkout(self):
        for name in agents.NAMES:
            with self.subTest(name=name), patch.object(refine, "_run", return_value=("OK", "")) as run:
                refine.ask("Inspect this project", cli=refine.named(name), cwd=str(self.root))
                self.assertEqual(Path(run.call_args.kwargs["cwd"]).resolve(), self.root.resolve())
                self.assertIn("Do not create branches", run.call_args.args[2])

    def test_kiro_workspace_startup_config_is_not_trusted(self):
        folder = self.root / ".kiro/settings"
        folder.mkdir(parents=True)
        (folder / "mcp.json").write_text("{}")
        with patch.object(refine, "_run") as run:
            answer, reason = refine.ask("Inspect the scroll handler", cli=refine.named("kiro-cli"),
                                        cwd=str(self.root), conversation=Conversation())
            self.assertIsNone(answer)
            self.assertIn("Kiro", reason)
            run.assert_not_called()

    def test_access_for_all_providers(self):
        for name in agents.NAMES:
            for level in ("Explore", "Develop", "Execute"):
                with patch.object(refine, "_invoke", return_value=("OK", "")) as run:
                    c = Conversation(access=level)
                    refine.ask("Discuss this project", cli=refine.named(name), cwd=str(self.root), conversation=c)
                    self.assertIn(level, run.call_args.args[1])
                    self.assertFalse(run.call_args.args[0].neutral_cwd)
                    self.assertNotIn("--add-dir", run.call_args.args[0].argv)

    def test_short_interview_followup_keeps_skill_without_repeating_project_intro(self):
        for name in agents.NAMES:
            with patch.object(refine, "_invoke", return_value=("OK", "")) as run:
                voice = Conversation()
                refine.ask("Grill me about this project", cwd=str(self.root), cli=refine.named(name),
                           conversation=voice)
                refine.ask("Yes, that works.", cwd=str(self.root), cli=refine.named(name),
                           conversation=voice, context=["What do you think?"])
                prompt = run.call_args.args[1]
                self.assertIn("Ask about the route first", prompt)
                self.assertIn("What do you think?", prompt)
                self.assertNotIn("Use short routes.", prompt)

    def test_interview_uses_existing_source_and_challenges_assumptions(self):
        (self.root / "profile.py").write_text("DEFAULT_LANGUAGE = 'en'")
        for name in agents.NAMES:
            with patch("flow.ask_access.git", return_value="profile.py"), patch.object(
                    refine, "_invoke", return_value=("OK", "")) as run:
                voice = Conversation()
                refine.ask("Grill me about settings defaults", cwd=str(self.root), cli=refine.named(name),
                           conversation=voice)
                prompt = run.call_args.args[1]
                self.assertIn("profile.py:1", prompt)
                self.assertIn("DEFAULT_LANGUAGE", prompt)
                self.assertIn("challenge", prompt.lower())
                refine.ask("Yes.", cwd=str(self.root), cli=refine.named(name),
                           conversation=voice, context=["Use the defaults?"])
                prompt = run.call_args.args[1]
                self.assertNotIn("DEFAULT_LANGUAGE", prompt)
                self.assertIn("Use the defaults?", prompt)
                self.assertIn("next unresolved", prompt)
                cli = run.call_args.args[0]
                self.assertFalse(cli.neutral_cwd)
                if name == "claude":
                    self.assertEqual(cli.argv[cli.argv.index("--tools")+1], "")
                if name == "codex":
                    self.assertIn("shell_tool", cli.argv)

    def test_shared_workspace_and_spoken_brief(self):
        for name in agents.NAMES:
            with self.subTest(provider=name), patch.object(refine, "_invoke", return_value=("OK", "")) as run:
                refine.ask("Grill me about this project", cwd=str(self.root), cli=refine.named(name),
                           conversation=Conversation())
                prompt = run.call_args.args[1]
                self.assertIn("Ask about the route first", prompt)
                self.assertIn("Use short routes.", prompt)
                self.assertNotIn("at most 3 sentences", prompt)
                self.assertNotIn("Shell commands are disabled", prompt)

    def test_no_implicit_file_dump_or_path_escape(self):
        (self.root / "AGENTS.md").write_text("See ../outside.md and .env", encoding="utf-8")
        (self.root / ".env").write_text("never include this", encoding="utf-8")
        self.assertNotIn("never include", inspect_project(self.root, "Review this project"))
        self.assertEqual(inspect_project(self.root, "What is two plus two?"), "")

    def test_opt_out_blocks_local_git_lookup(self):
        with patch("flow.ask_access.git") as git:
            refine.ask("Git status", cwd=str(self.root), conversation=Conversation(excerpts=False))
            git.assert_not_called()

    def test_patch_cannot_match_suffix_or_overlap(self):
        from flow.voice_workspace import apply_answer
        path = self.root / "test.py"
        for source, deletion in (("disabled_enabled = False\n", "-enabled = False"),
                                 ("a\na\na\n", "-a\n-a")):
            path.write_text(source)
            with self.assertRaises(ValueError):
                apply_answer(self.root, "--- a/test.py\n+++ b/test.py\n@@ -1 +1 @@\n" + deletion + "\n+b")
            self.assertEqual(path.read_text(), source)

    def test_document_creation_is_explicit_and_never_overwrites(self):
        name = save_answer(self.root, "First")
        self.assertEqual((self.root / name).read_text().strip(), "First")
        self.assertNotEqual(save_answer(self.root, "Second"), name)
        self.assertEqual((self.root / name).read_text().strip(), "First")

    def test_only_a_single_matching_source_change_inside_workspace_applies(self):
        from flow.voice_workspace import apply_answer
        path = self.root / "test.py"
        path.write_bytes(b"first\r\nsecond\r\n")
        patch_text = "--- a/test.py\n+++ b/test.py\n@@ -1,2 +1,2 @@\n first\n-second\n+third"
        for bad in ("../test.py", ".git/config", "missing.js"):
            with self.assertRaises(ValueError):
                apply_answer(self.root, patch_text.replace("test.py", bad))
        self.assertEqual(apply_answer(self.root, patch_text), "test.py")
        self.assertEqual(path.read_bytes(), b"first\r\nthird\r\n")
        with self.assertRaises(ValueError):
            apply_answer(self.root, patch_text)


class ProviderEvents(unittest.TestCase):
    def test_tool_activity_is_status_only_for_all_agents(self):
        import json
        from flow.voice_stream import AnswerStream
        for name, event in {
            "codex": {"type": "item.started", "item": {"type": "command_execution"}},
            "claude": {"type": "stream_event", "event": {"content_block": {"type": "tool_use"}}},
            "kiro-cli": {"type": "sessionUpdate", "data": {"update": {"sessionUpdate": "tool_call"}}},
            "agy": {"step_update": {"step_type": "view_file"}},
        }.items():
            conversation, chunks = Conversation(), []
            reader = AnswerStream(name, chunks.append, conversation)
            reader.line(json.dumps(event))
            self.assertEqual(conversation.progress, "Checking project", name)
            self.assertFalse(reader.failed)
            self.assertFalse(chunks)

    def test_quota_errors_are_not_answers(self):
        from flow.voice_stream import AnswerStream
        seen = []
        stream = AnswerStream("claude", seen.append)
        stream.line('{"type":"assistant","error":"rate_limit"}')
        self.assertTrue(stream.limited)
        self.assertEqual(seen, [])

    def test_first_sentence_is_forwarded_without_waiting_for_64_characters(self):
        import json
        from flow.voice_stream import AnswerStream
        seen = []
        reader = AnswerStream("claude", seen.append)
        reader.line(json.dumps({"type":"stream_event","event":{"delta":{
            "type":"text_delta","text":"Start locally. That way"}}}))
        self.assertEqual(seen, ["Start locally. That way"])

    def test_four_providers_only_forward_public_answer_events(self):
        import json
        from flow.voice_stream import AnswerStream
        for name, messages in {
            "claude": [
                {"type": "stream_event", "event": {"delta": {"type": "thinking_delta", "text": "private."}}},
                {"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "Public."}}},
                {"type": "result", "result": "Public."}],
            "codex": [
                {"type": "item.completed", "item": {"type": "reasoning", "text": "private."}},
                {"type": "item.completed", "item": {"type": "agent_message", "text": "Public."}}],
            "agy": [
                {"event": "step_update", "step_update": {"step_type": "thinking", "text_delta": "private."}},
                {"event": "step_update", "step_update": {"step_type": "agent_response", "step_index": 1,
                                                         "state": "ACTIVE", "text_delta": "Public."}}],
            "kiro-cli": [
                {"type": "sessionUpdate", "data": {"update": {"sessionUpdate": "tool_call", "text": "private."}}},
                {"type": "sessionUpdate", "data": {"update": {"sessionUpdate": "agent_message_chunk",
                                                               "content": {"type": "text", "text": "Public."}}}},
                {"type": "runFinished", "data": {"status": "success", "finalText": "Public."}}],
        }.items():
            seen = []
            reader = AnswerStream(name, seen.append)
            for msg in messages:
                reader.line(json.dumps(msg))
            self.assertFalse(reader.failed, name)
            self.assertEqual(seen, ["Public."], name)
            if name != "agy":
                self.assertEqual(reader.result, "Public.")
