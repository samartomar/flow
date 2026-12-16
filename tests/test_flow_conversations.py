"""Flow-window conversations, streaming actions, jobs and History consent."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from flow.flow_window import ConversationStore, FlowWindow  # noqa: E402
from flow.flow_notes import NoteStore  # noqa: E402
from flow.history import ANSWERED, ASKED, History, make_entry  # noqa: E402
from test_flow_window import Canvas, Landing, session  # noqa: E402


class TestConversationConsent(unittest.TestCase):
    def test_kept_conversations_resume_only_while_history_is_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.jsonl"
            profile = SimpleNamespace(history="keep", history_days=30)
            history = History(path, profile)
            entries = [make_entry(ASKED, "Where does retry live?", conv="conv-1"),
                       make_entry(ANSWERED, "In the scheduler", conv="conv-1")]
            for entry in entries:
                history.keep(entry)
            self.assertTrue(history.flush())
            store = ConversationStore(history)

            self.assertEqual(store.list()[0]["conv"], "conv-1")
            restored = session()
            restored.resume = mock.Mock(return_value="")
            self.assertEqual(store.resume(restored, "conv-1"), "")
            args = restored.resume.call_args.args
            self.assertEqual(args[0], "conv-1")
            self.assertEqual([e["text"] for e in args[1]],
                             ["Where does retry live?", "In the scheduler"])

            profile.history = "off"
            off = History(path, profile)
            off_store = ConversationStore(off)
            self.assertEqual(off_store.list(), [])
            self.assertEqual(off_store.resume(session(), "conv-1"),
                             "that conversation is not kept while History is off")
            self.assertFalse(path.exists())


class TestSessionStreaming(unittest.TestCase):
    def test_spoken_ask_stays_in_one_window_after_shortcut_restores_dictate(self):
        from test_ask_stream import session as real_session
        from flow.session import CONVERSE, DICTATE

        s = real_session()
        self.addCleanup(s.close)
        s.flow_window = mock.Mock()
        s.mode = CONVERSE
        s._ask_op = 7
        s.toggle_mode(to=DICTATE)
        s._partial_reply(7, False, "First")
        s._ask_result = (7, ("First response", "local"), ())
        s._pump_ask()
        events = [(ev.kind, ev.text) for ev in s.events()
                  if ev.kind in ("window_partial", "answer", "reply_partial", "reply")]
        self.assertEqual(events, [("window_partial", "First"), ("answer", "First response")])
        self.assertEqual(s.exchanges[-1]["text"], "First response")

    def test_ask_with_a_window_does_not_open_a_second_recording_panel(self):
        from test_ui_compact import panel_pill
        from flow.session import CONVERSE

        p = panel_pill(mode=CONVERSE, panel_flows=True)
        p.session.flow_window = mock.Mock()
        p._talk_start()
        self.assertTrue(p._press_talking)
        self.assertFalse(p._panel_open)

    def test_typed_ask_streams_to_the_window_not_the_pill_card(self):
        from test_ask_stream import session as real_session

        s = real_session()
        s.flow_window = mock.Mock()

        def start(question, typed=False):
            s._ask_op = 1
            s._partial_reply(1, typed, "The first words")

        with mock.patch.object(s, "_provider", return_value="claude"), \
                mock.patch.object(s, "_start_ask", side_effect=start):
            self.assertEqual(s.ask("Stream this"), "")
        self.assertEqual([(e.kind, e.text) for e in s.events()],
                         [("window_partial", "The first words")])
        offered = s.flow_window.offer_event.call_args.args[0]
        self.assertEqual((offered.kind, offered.text), ("window_partial", "The first words"))
        s.close()


class TestPillConversationHome(unittest.TestCase):
    def test_answer_events_stay_in_the_flow_window_when_it_exists(self):
        from test_ui_compact import panel_pill
        from flow.session import CONVERSE

        p = panel_pill(mode=CONVERSE, panel_flows=False)
        p.session.flow_window = mock.Mock()
        p._open_panel = mock.Mock()
        p.session.events.return_value = [SimpleNamespace(kind="reply", text="Answer")]
        p._pump_events()
        p._open_panel.assert_not_called()
        self.assertNotEqual(p._panel_result, "Answer")

    def test_landed_refine_still_uses_the_pill_when_the_flow_window_exists(self):
        from test_ui_compact import panel_pill
        from flow.session import REFINE

        p = panel_pill(mode=REFINE, panel_flows=False)
        p.session.flow_window = mock.Mock()
        p._landing = (99, "raw words")
        p._land = mock.Mock()
        p.session.events.return_value = [SimpleNamespace(kind="reply", text="Refined words")]
        p._pump_events()
        p._land.assert_called_once_with("Refined words")

    def test_releasing_an_ask_hold_opens_its_conversation_without_activating_it(self):
        from test_ui_compact import panel_pill
        from flow.session import CONVERSE, State

        p = panel_pill(State.LISTENING, mode=CONVERSE, panel_flows=False)
        p.session.flow_window = mock.Mock()
        p.session.talk_end.return_value = True
        p._talk_end(send=True)
        p.session.flow_window.open.assert_not_called()
        p.session.draft.text = p.session.take_note_draft.return_value = "follow up"
        p.session.busy = False
        p._pump_send()
        p.session.send.assert_not_called()
        p.session.flow_window.begin_capture.assert_called_once_with("ask")
        p.session.flow_window.append_dictation.assert_called_once_with("follow up")
        p.session.flow_window.end_capture.assert_called_once_with()

    def test_draft_trigger_in_ask_mode_only_populates_the_composer(self):
        from test_ui_compact import panel_pill
        from flow.session import CONVERSE

        p = panel_pill(mode=CONVERSE)
        p.session.flow_window = mock.Mock()
        p.session.draft.text = p.session.take_note_draft.return_value = "Which files?"
        p._send(submit=True)
        p.session.flow_window.append_dictation.assert_called_once_with("Which files?")
        p.session.send.assert_not_called()
        p.session.ask.assert_not_called()


class TestConversationActions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = NoteStore(Path(self.tmp.name))

    def window(self, s=None, landing=None):
        return FlowWindow(s or session(), self.store, landing=landing or Landing())

    def test_refine_card_does_not_replace_the_open_conversations_answer(self):
        s = session()
        w = self.window(s)
        s.flow_window = w
        w.open_conversation()
        w.offer_event(SimpleNamespace(kind="answer", text="Ask result"))
        w.offer_event(SimpleNamespace(kind="reply", text="Refine result"))
        w.pump_events()
        self.assertEqual(w.current_answer, "Ask result")

    def test_streaming_answer_arrives_in_the_conversation_with_all_actions(self):
        s = session(exchanges=[make_entry(ASKED, "Where does retry live?")])
        w = self.window(s)
        w.open_conversation()
        s.events.return_value = [SimpleNamespace(kind="reply_partial", text="## Retry\n- Move it")]

        w.pump_events()
        self.assertEqual(w.streaming, "## Retry\n- Move it")
        canvas = Canvas()
        w.draw(canvas)
        self.assertIn("Move it", str(canvas.texts))
        self.assertIn("Stop", str(canvas.texts))
        s.stop_ask = mock.Mock(return_value=True)
        self.assertTrue(w.stop_streaming())
        s.stop_ask.assert_called_once_with()

        s.events.return_value = [SimpleNamespace(kind="reply", text="## Retry\n- Move it")]
        s.reply = "Use this as the prompt"
        w.pump_events()
        self.assertEqual(w.streaming, "")
        canvas = Canvas()
        w.draw(canvas)
        for action in ("Use as prompt", "To a note", "Keep", "Read aloud", "Again as"):
            self.assertIn(action, str(canvas.texts))

    def test_answer_actions_create_notes_speak_and_ask_through_another_perspective(self):
        answer = "A finished answer"
        s = session(exchanges=[make_entry(ASKED, "The question"),
                               make_entry(ANSWERED, answer)])
        s.reply = answer
        s.speaker = mock.Mock()
        w = self.window(s)
        conversation = w.open_conversation()

        note = w.to_note(answer)
        self.assertEqual(note.text, answer)
        self.assertEqual(note.versions[0].label, "Ask added a line")
        self.assertEqual(w.current.kind, "note")
        w.current = conversation
        kept = w.keep(answer)
        self.assertEqual(kept.text, answer)
        self.assertIs(w.current, conversation)
        self.assertTrue(w.read_aloud(answer))
        s.speaker.say.assert_called_once_with(answer)
        s.ask.return_value = ""
        self.assertEqual(w.again_as("business"), "")
        s.select_perspective.assert_called_once_with("business")
        s.ask.assert_called_once_with("The question")

    def test_conversation_composer_mic_uses_an_ask_hold(self):
        landing = Landing()
        landing.start_ask = mock.Mock()
        landing.stop_ask = mock.Mock()
        w = self.window(landing=landing)
        w.open_conversation()
        self.assertTrue(w.start_conversation_dictation())
        landing.start_ask.assert_called_once_with()
        w.stop_conversation_dictation()
        landing.stop_ask.assert_called_once_with()

    def test_ask_drawer_sends_the_current_note_as_context(self):
        s = session()
        w = self.window(s)
        w.new_note("# Audit\n\nWho reads the log?")
        s.ask.return_value = ""

        self.assertEqual(w.ask_about_note("How long is it kept?"), "")

        asked = s.ask.call_args.args[0]
        self.assertIn("How long is it kept?", asked)
        self.assertIn("# Audit\n\nWho reads the log?", asked)
        self.assertTrue(w.ask_drawer)
        s.events.return_value = [SimpleNamespace(kind="window_partial", text="Ninety days")]
        w.pump_events()
        self.assertEqual(w.answer, "Ninety days")

    def test_refine_as_prompt_uses_the_agent_and_lands_as_a_note_version(self):
        s = session()
        s.refine_writing = mock.Mock(return_value=True)
        w = self.window(s)
        note = w.new_note("make the rollback safe")
        self.assertTrue(w.refine_current_note())
        s.refine_writing.assert_called_once_with(note.text, "prompt")
        s.events.return_value = [SimpleNamespace(kind="reply", text="Make the rollback safe.")]
        w.pump_events()
        self.assertEqual(w.current_note.text, "Make the rollback safe.")
        self.assertEqual(w.current_note.versions[-1].label, "Refine as a prompt")

    def test_agent_job_and_go_ahead_are_part_of_the_conversation(self):
        option = SimpleNamespace(id="allow", label="Go ahead")
        question = SimpleNamespace(title="Ready to change 3 files",
                                   detail="Move retry and add its test", options=(option,))
        job = SimpleNamespace(num=4, state="needs you", question=question,
                              title="Move the retry", text="", doing="")
        s = session(jobs=SimpleNamespace(jobs=[job]))
        w = self.window(s)
        w.open_conversation()

        canvas = Canvas()
        w.draw(canvas)
        self.assertIn("Ready to change 3 files", str(canvas.texts))
        self.assertIn("Move retry and add its test", str(canvas.texts))
        self.assertIn("Go ahead", str(canvas.texts))
        self.assertTrue(w.answer_job(4, "allow"))
        s.answer_job.assert_called_once_with(4, "allow")


if __name__ == "__main__":
    unittest.main()
