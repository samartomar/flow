"""The same workspace contract applies before any provider runs."""
import tempfile
import unittest
from pathlib import Path
import sys
from unittest.mock import patch

_TESTS = str(Path(__file__).resolve().parent)
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)

from cli_env import cli_on_path
from flow import agents, refine
from flow.voice_workspace import Conversation, _MAX_SKILL_DEPTH, ask_input


class VoiceWorkspace(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "AGENTS.md").write_text("See docs/team.md", encoding="utf-8")
        (self.root / "docs").mkdir()
        (self.root / "docs/team.md").write_text("Use short routes.", encoding="utf-8")
        skill = self.root / ".agents/skills/grill-me/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("Ask about the route first.", encoding="utf-8")

    def test_settings_interview_defers_to_workspace_skills(self):
        q = "Grill me about saving settings with Google across Windows and Mac."
        self.assertEqual(ask_input(q, self.root), q)
        self.assertIn("Grill Me:", ask_input(q, self.root / "docs"))
        self.assertIn("Grill Me:", ask_input("I have an idea to discuss", self.root / "docs"))
        (self.root / ".git").mkdir()
        self.assertEqual(ask_input(q, self.root / "docs"), q)
        for text in ("Yes", "Does Grill Me work?", "Group the remaining questions."):
            self.assertEqual(ask_input(text, self.root / "docs"), text)

    def test_ask_input_bounds_ancestor_traversal_depth(self):
        deep = self.root
        for i in range(_MAX_SKILL_DEPTH + 3):
            deep = deep / f"d{i}"
        deep.mkdir(parents=True)
        q = "Grill me about this deep directory."
        self.assertIn("Grill Me:", ask_input(q, deep))

    def test_workspace_turns_use_native_planners_and_session_ids(self):
        from flow.voice_stream import planner_args
        for name, planner, resume in (("claude", "plan", "--resume"),
                                      ("agy", "plan", "--conversation"),
                                      ("kiro-cli", "kiro_planner", "--resume-id")):
            voice = Conversation(native_id="session-id", provider=name)
            q = "Which settings already have defaults?" * 500
            with cli_on_path(name), patch.object(refine, "_run", return_value=("a" * 10000, "")) as run:
                answer, _ = refine.ask(q, cli=refine.named(name), conversation=voice,
                                       context=["old"], cwd=str(self.root), use_acp=True)
                self.assertEqual(len(answer), 10000)
                args = run.call_args.args[0].argv
                self.assertIn(planner, args)
                self.assertEqual(args[args.index(resume) + 1], "session-id")
                self.assertEqual(run.call_args.args[2], q)
                self.assertEqual(Path(run.call_args.kwargs["cwd"]), self.root)
                voice.implementing = True
                self.assertNotIn(planner, planner_args(name, voice))
                self.assertIn("session-id", planner_args(name, voice))

    def test_codex_plan_and_handoff_use_same_thread(self):
        with cli_on_path("codex"), patch("flow.codex_daemon.Daemon") as factory:
            d = factory.return_value.__enter__.return_value
            d.call.side_effect = lambda *a, **kw: {"thread": {"id": "saved"}, "model": "m"}
            voice = Conversation()
            for mode, method in (("plan", "thread/start"), ("default", "thread/resume")):
                voice.implementing = mode == "default"
                d.next_note.side_effect = [
                    {"method": "item/completed", "params": {"item": {"type": "plan", "text": "proposal"}}},
                    {"method": "turn/completed", "params": {"turn": {"status": "completed"}}}]
                answer, _ = refine.ask("Discuss", cli=refine.named("codex"), conversation=voice,
                                       cwd=str(self.root))
                self.assertEqual(answer, "proposal")
                self.assertEqual(factory.call_args.kwargs["cwd"], str(self.root))
                start, turn = d.call.call_args_list[-2:]
                self.assertEqual(start.args[0], method)
                if voice.implementing:
                    self.assertEqual(start.args[1]["threadId"], "saved")
                self.assertEqual(turn.args[1]["collaborationMode"]["mode"], mode)
                self.assertEqual(turn.args[1]["input"], [{"type": "text", "text": "Discuss"}])

    def test_first_public_word_can_paint_before_sentence_end(self):
        from flow.voice_stream import AnswerStream
        seen = []
        stream = AnswerStream("claude", seen.append)
        stream.line('{"type":"stream_event","event":{"delta":{"type":"text_delta","text":"Existing"}}}')
        self.assertEqual(seen, ["Existing"])

    def test_inherited_git_paths_dont_redirect_ask(self):
        from dataclasses import replace
        for name in agents.NAMES:
            cli = replace(refine.named(name), conversation=Conversation())
            env = refine._agent_env(cli, {"Git_Dir": "/other", "GIT_WORK_TREE": "/other"})
            self.assertNotIn("Git_Dir", env)
            self.assertNotIn("GIT_WORK_TREE", env)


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


class WorkspaceTrustAndRetention(unittest.TestCase):
    def test_untrusted_planners_and_history_off_isolate_and_disable_persistence(self):
        from flow.voice_stream import planner_args

        untrusted = Conversation(trusted=False, keep_history=False)
        claude_args = planner_args("claude", untrusted)
        self.assertIn("--safe-mode", claude_args)
        self.assertIn("--no-session-persistence", claude_args)
        self.assertIn("plan", claude_args)

        kiro_args = planner_args("kiro-cli", Conversation(trusted=False, implementing=True))
        self.assertIn("--trust-tools=", kiro_args)

        trusted = Conversation(trusted=True, keep_history=True, implementing=True)
        self.assertNotIn("--safe-mode", planner_args("claude", trusted))
        self.assertNotIn("--no-session-persistence", planner_args("claude", trusted))
        self.assertNotIn("--trust-tools=", planner_args("kiro-cli", trusted))

        with tempfile.TemporaryDirectory() as ws, cli_on_path("codex"), \
                patch("flow.codex_daemon.Daemon") as factory:
            d = factory.return_value.__enter__.return_value
            d.call.side_effect = lambda *a, **kw: {"thread": {"id": "tid-1"}, "model": "m"}
            d.next_note.side_effect = [
                {"method": "item/completed", "params": {"item": {"type": "plan", "text": "plan"}}},
                {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
            ]
            conv = Conversation(workspace=ws, trusted=False, keep_history=False)
            ans, _ = refine.ask("Check", cli=refine.named("codex"), conversation=conv, cwd=ws)
            self.assertEqual(ans, "plan")
            start_params = d.call.call_args_list[0].args[1]
            self.assertEqual(start_params["sandbox"], "read-only")
            self.assertEqual(start_params["approvalPolicy"], "never")
            self.assertEqual(start_params["config"], {
                "features.hooks": False,
                "features.apps": False,
                "project_doc_max_bytes": 0,
            })
            self.assertTrue(start_params["ephemeral"])
            self.assertEqual(conv.native_id, "")

            d.call.reset_mock()
            d.next_note.side_effect = [
                {"method": "item/agentMessage/delta", "params": {"threadId": "tid-1", "delta": "done"}},
                {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
            ]
            conv_trusted = Conversation(workspace=ws, trusted=True, keep_history=True, implementing=True)
            ans2, _ = refine.ask("Edit", cli=refine.named("codex"), conversation=conv_trusted, cwd=ws)
            self.assertEqual(ans2, "done")
            start_trusted = d.call.call_args_list[0].args[1]
            self.assertNotIn("config", start_trusted)
            self.assertNotIn("ephemeral", start_trusted)
            self.assertEqual(conv_trusted.native_id, "tid-1")

    def test_session_gates_implement_acp_prewarm_and_live_task_screen_capture(self):
        from flow.profile import Profile
        from flow.session import CONVERSE, Session
        from test_ask_stream import FakeAsr, FakeMic, pump

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ws = root / "repo"
            ws.mkdir()
            profile = Profile(root / "profile.json")
            profile.acp = True
            profile.history = "off"
            s = Session(asr=FakeAsr(), mic=FakeMic(), profile=profile, refine_cwd=str(ws))
            self.addCleanup(s.close)
            s.toggle_mode(to=CONVERSE)

            with patch("flow.session.ask") as ask_mock:
                s._start_ask("apply patch", implement=True)
                ask_mock.assert_not_called()
            errors = [e.text for e in s.events() if e.kind == "error"]
            self.assertTrue(any("Trust this workspace" in err for err in errors))

            with patch("flow.acp.POOL.prewarm") as prewarm:
                s._prewarm()
                prewarm.assert_not_called()

            with patch.object(s, "_picture_if_asked") as pic, \
                    patch("flow.session.ask", return_value=("ok", "claude")) as ask_mock:
                s._start_ask("describe error", typed=False, live_task=True)
                pump(s, lambda _: not s.asking)
                pic.assert_not_called()
                self.assertFalse(ask_mock.call_args.kwargs["use_acp"])

            profile.history = "keep"
            self.assertTrue(s.set_workspace_trusted(str(ws), True))
            self.assertTrue(s.is_workspace_trusted(str(ws)))
            with patch("flow.session.ask", return_value=("ok", "claude")) as ask_mock:
                s._start_ask("explain")
                pump(s, lambda _: not s.asking)
                self.assertTrue(ask_mock.call_args.kwargs["use_acp"])
                self.assertTrue(ask_mock.call_args.kwargs["conversation"].trusted)
                self.assertTrue(ask_mock.call_args.kwargs["conversation"].keep_history)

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

    def test_explicit_json_null_fields_do_not_fail_stream_and_agy_result_clears_progress(self):
        import json
        from flow.voice_stream import AnswerStream

        conv = Conversation(progress="Checking project")
        seen = []
        agy = AnswerStream("agy", seen.append, conv)
        agy.line(json.dumps({"event": "step_update", "step_update": None}))
        self.assertFalse(agy.failed)
        agy.line(json.dumps({"event": "result", "result": None}))
        self.assertFalse(agy.failed)
        self.assertEqual(conv.progress, "")

        for provider, payload in (
            ("claude", {"type": "stream_event", "event": None, "message": None}),
            ("claude", {"type": "assistant", "message": {"content": None}}),
            ("claude", {"type": "assistant", "message": {"content": [None, {"type": "tool_use", "name": "ExitPlanMode", "input": None}]}}),
            ("kiro-cli", {"type": "sessionUpdate", "data": {"update": None}}),
            ("kiro-cli", {"type": "sessionUpdate", "data": {"update": {"sessionUpdate": "agent_message_chunk", "content": None}}}),
            ("codex", {"type": "item.started", "item": None}),
            ("codex", {"type": "item.completed", "item": {"type": "agent_message", "text": None}}),
        ):
            stream = AnswerStream(provider, seen.append, Conversation())
            stream.line(json.dumps(payload))
            self.assertFalse(stream.failed, (provider, payload))

    def test_stray_non_json_stdout_is_ignored_without_failing_stream(self):
        import json
        from flow.voice_stream import AnswerStream

        seen = []
        stream = AnswerStream("claude", seen.append, Conversation())
        stream.line("warning: debug banner on stdout")
        self.assertFalse(stream.failed)
        stream.line(json.dumps({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "Hello"}}}))
        self.assertFalse(stream.failed)
        self.assertEqual(seen, ["Hello"])
