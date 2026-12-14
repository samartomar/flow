"""The click-to-record surface shows its destination before speech."""
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from flow.flow_notes import NoteStore
from flow.flow_window import FlowWindow, PillLanding
from flow.session import CONVERSE, DICTATE, REFINE, Event, State
from flow.ui_compact import PTT_PASTE_WAIT_SEC
from test_ui_compact import pill


class TestCaptureDestination(unittest.TestCase):
    platform = "darwin"

    def setUp(self):
        self.enterContext(mock.patch("flow.ui_compact.sys.platform", self.platform))
        self.enterContext(mock.patch("flow.sounds.capture"))
        self.p = p = pill(mode=DICTATE, paste_target=42)
        p.session.flow_window = self.window = mock.Mock()
        self.window.begin_capture.side_effect = lambda mode: setattr(self.window, "capture_mode", mode)
        p.session.worker.results_waiting = False
        p.session.draft.revision = 0
        p.session.profile = SimpleNamespace(kinds={}, refine_fallback="notes")
        p.session.target_app = "Mail"
        p.session.provider = "codex"
        p.session.agent_busy = False
        p.session.talk_start.return_value = True
        p.session.talk_end.return_value = False
        p.session.toggle_mode.side_effect = lambda to: setattr(p.session, "mode", to)

    def test_handsfree_previews_only_in_the_active_editor(self):
        p = self.p
        p.panel_flows = False
        for mode in (CONVERSE, REFINE):
            p._activate_capsule(mode)
            p.session.events.return_value = [Event("partial", "Checking")]
            p._pump_events()
            self.window.preview_dictation.assert_called_once_with("Checking")
            self.window.append_dictation.assert_not_called()
            p.session.send.assert_not_called()
            p.session.ask.assert_not_called()
            p.session.events.return_value = [Event("draft", "")]
            p._pump_events()
            self.window.preview_dictation.assert_called_with("")
            self.window.reset_mock()
            p._cancel()

    def test_pill_opens_compact_even_after_expanding_the_previous_capture(self):
        p = self.p
        p.session.history = None
        p.session.conversation, p.session.exchanges, p.session.reply = "original", [], ""
        window = p.session.flow_window = FlowWindow(
            p.session, NoteStore(self.enterContext(tempfile.TemporaryDirectory())), PillLanding(p))
        for mode in (CONVERSE, REFINE):
            with self.subTest(mode=mode):
                window.compact = False
                p._activate_capsule(mode)
                self.assertTrue(window.visible)
                self.assertTrue(window.compact)
                self.assertFalse(window.sidebar_visible)
                window.toggle_compact()
                self.assertFalse(window.compact)
                p._cancel()

    def test_ask_opens_before_the_first_word_and_keeps_its_destination_until_send(self):
        p = self.p
        p._activate_capsule(CONVERSE)
        self.window.begin_capture.assert_called_once_with("ask")
        p.session.send.assert_not_called()
        p.session.busy = True
        p._activate_capsule(CONVERSE)
        self.assertFalse(p._press_talking)
        self.window.finishing_capture.assert_called_once_with()
        self.window.end_capture.assert_not_called()
        p.session.busy = False
        p.session.draft.revision += 1
        p.session.draft.text = p.session.take_note_draft.return_value = "What changed?"
        p._pump_send()
        self.window.append_dictation.assert_called_once_with("What changed?")
        self.window.finish_note_dictation.assert_not_called()
        p.session.ask.assert_not_called()
        p.session.send.assert_not_called()
        self.window.end_capture.assert_called_once_with()
        self.assertEqual(p.session.mode, DICTATE)

    def test_changing_chats_during_decode_cannot_redirect_a_question(self):
        p = self.p
        s = p.session
        s.history = None
        s.conversation, s.exchanges, s.reply = "original", [], ""
        store = NoteStore(self.enterContext(tempfile.TemporaryDirectory()))
        window = s.flow_window = FlowWindow(s, store, PillLanding(p))
        question = "Which file?"
        window.append_dictation = mock.Mock()
        p._activate_capsule(CONVERSE)
        s.busy = True
        window.stop_capture()
        self.assertFalse(window.ask_recording)
        self.assertTrue(window.capture_finishing)
        window.new_library_item()
        s.new_conversation.assert_not_called()
        window.switch_library("notes")
        self.assertEqual(window.library_mode, "ask")
        s.busy = False
        s.draft.revision += 1
        s.draft.text = s.take_note_draft.return_value = question
        p._pump_send()
        self.assertEqual(window.capture_mode, "")
        self.assertFalse(window.capture_finishing)
        self.assertEqual(window.current.id, "original")
        window.append_dictation.assert_called_once_with(question)
        s.ask.assert_not_called()
        s.send.assert_not_called()
        window.switch_library("notes")
        self.assertEqual(window.library_mode, "notes")

    def test_slow_final_keeps_notes_edits_after_the_external_paste_deadline(self):
        p = self.p
        s = p.session
        s.history = None
        s.conversation, s.exchanges, s.reply = "original", [], ""
        store = NoteStore(self.enterContext(tempfile.TemporaryDirectory()))
        window = s.flow_window = FlowWindow(s, store, PillLanding(p))
        window.view = mock.Mock()
        window.view.capture_input.return_value = ""
        window.view.set_capture_input.side_effect = lambda text: setattr(
            window.view.capture_input, "return_value", text)
        p._activate_capsule(REFINE)
        s.state, s.busy = State.DRAFT, False
        s.draft.revision += 1
        s.draft.text = s.take_note_draft.return_value = "First."
        p._pump_handsfree()
        self.assertEqual(window.view.capture_input(), "First.")
        window.view.capture_input.return_value += " Typed."
        s.busy = True
        window.stop_capture()
        p._send_since -= PTT_PASTE_WAIT_SEC + 1
        p._pump_send()
        p._pump_click_utterance()
        self.assertTrue(window.capture_finishing)
        s.busy = False
        s.draft.revision += 1
        s.draft.text = s.take_note_draft.return_value = "Last."
        p._pump_send()
        self.assertEqual(window.current_note.text, "First. Typed. Last.")
        self.assertFalse(window.capture_mode)
        s.send.assert_not_called()

    def test_ask_hold_finishes_on_release_and_keeps_a_slow_result_in_the_composer(self):
        p = self.p
        p._toggle_capture(CONVERSE, hold=True)
        p.session.busy = True
        p._talk_end(send=True)
        self.window.finishing_capture.assert_called_once_with()
        p._send_since -= PTT_PASTE_WAIT_SEC + 1
        p._pump_send()
        self.window.end_capture.assert_not_called()
        p.session.busy = False
        p.session.draft.revision += 1
        p.session.draft.text = p.session.take_note_draft.return_value = "Which file?"
        p._pump_send()
        self.window.append_dictation.assert_called_once_with("Which file?")
        self.window.end_capture.assert_called_once_with()
        p.session.ask.assert_not_called()
        p.session.send.assert_not_called()

    def test_ask_shortcut_and_hold_only_populate_the_composer(self):
        p = self.p
        p.session.busy = False
        p.hotkeys = mock.Mock()
        for start, stop in (("ask_once", "ask_once"), ("ask", "ask-end")):
            p.session.draft.text = ""
            p.hotkeys.drain.return_value = [start]
            p._drain_hotkeys()
            self.assertEqual(p.session.mode, DICTATE)
            self.assertEqual(self.window.capture_mode, "ask")
            if start == "ask_once":
                p.session.state = State.DRAFT
                for phrase in ("First.", "Second."):
                    p.session.draft.revision += 1
                    p.session.draft.text = p.session.take_note_draft.return_value = phrase
                    p._pump_handsfree()
                    self.assertTrue(p._handsfree)
            p.session.draft.revision += 1
            p.session.draft.text = p.session.take_note_draft.return_value = "Tail."
            p.hotkeys.drain.return_value = [stop]
            p._drain_hotkeys()
            p._pump_send()
            self.assertIsNone(p._click_window)
        self.assertEqual(self.window.append_dictation.call_args_list,
                         [mock.call(t) for t in ("First.", "Second.", "Tail.", "Tail.")])
        p.session.ask.assert_not_called()
        p.session.send.assert_not_called()

    def test_shortcut_dictates_each_pause_into_notes_and_keeps_the_tail(self):
        p = self.p
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["refine_once"]
        p._drain_hotkeys()
        self.window.begin_capture.assert_called_once_with("notes")
        p.session.start.assert_called_once()
        p.session.talk_start.assert_not_called()
        self.assertEqual(p.session.mode, DICTATE)
        p.session.state = State.DRAFT
        p.session.busy = False
        for phrase in ("First", "Second"):
            p.session.draft.revision += 1
            p.session.draft.text = p.session.take_note_draft.return_value = phrase
            p._pump_click_utterance()
            p._pump_handsfree()
            self.assertTrue(p._handsfree)
        p._drain_hotkeys()
        p.session.pause.assert_called_once_with(finish=True)
        p.session.busy = True
        p._pump_send()
        self.window.end_capture.assert_not_called()
        p.session.busy = False
        p.session.draft.revision += 1
        p.session.draft.text = p.session.take_note_draft.return_value = "Last"
        p._pump_send()
        self.assertEqual(self.window.append_dictation.call_args_list,
                         [mock.call(s) for s in ("First", "Second", "Last")])
        self.window.finish_note_dictation.assert_called_once_with()
        self.window.end_capture.assert_called_once_with()
        p.session.send.assert_not_called()

    def test_hold_uses_dictate_and_releases_into_notes(self):
        p = self.p
        p._split_press = REFINE
        p._press_at = 0
        p._pump_press()
        p.session.talk_start.assert_called_once()
        self.assertEqual(p.session.mode, DICTATE)
        p.session.draft.revision = 1
        p.session.draft.text = p.session.take_note_draft.return_value = "A draft"
        p.session.busy = False
        p._on_release()
        p._pump_send()
        self.window.append_dictation.assert_called_once_with("A draft")
        p.session.talk_end.assert_called_once()
        p.session.start.assert_not_called()
        p.session.send.assert_not_called()

    def test_release_collects_a_finished_decode_waiting_for_the_next_frame(self):
        p = self.p
        p._toggle_capture(REFINE, compact=True, hold=True)
        p.session.busy = False
        p.session.worker.results_waiting = True
        p._talk_end(send=True)
        self.window.finishing_capture.assert_called_once_with()
        p._pump_send()
        self.window.end_capture.assert_not_called()
        p.session.worker.results_waiting = False
        p.session.draft.revision = 1
        p.session.draft.text = p.session.take_note_draft.return_value = "Last phrase"
        p._pump_send()
        self.window.append_dictation.assert_called_once_with("Last phrase")
        self.window.finish_note_dictation.assert_called_once()
        self.window.end_capture.assert_called_once()

    def test_configured_app_and_clipboard_still_dictate_in_notes(self):
        for kinds, fallback in (({"mail": "email"}, "notes"), ({}, "clipboard"), ({}, "direct")):
            with self.subTest(kinds=kinds, fallback=fallback):
                p = self.p
                self.window.reset_mock()
                p.session.profile.kinds = kinds
                p.session.profile.refine_fallback = fallback
                p._activate_capsule(REFINE)
                self.assertTrue(p._handsfree)
                self.window.begin_capture.assert_called_once_with("notes")
                p._cancel()
                self.window.end_capture.assert_called_once_with()
                self.assertFalse(p._handsfree)

    def test_refused_start_and_live_do_not_switch_windows(self):
        p = self.p
        p.session.start.side_effect = RuntimeError("mic unavailable")
        p.session.talk_start.return_value = False
        p._activate_capsule(CONVERSE)
        p._activate_capsule(REFINE)
        p.session.ask_live = SimpleNamespace(enabled=True)
        p._activate_capsule(CONVERSE)
        self.window.stop_live.assert_called_once_with()
        self.window.begin_capture.assert_not_called()
        self.window.end_capture.assert_not_called()
        self.assertEqual(p.session.mode, DICTATE)


class TestWindowsCaptureDestination(TestCaptureDestination):
    platform = "win32"
