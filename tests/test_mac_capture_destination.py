"""The Mac click-to-record surface shows its destination before speech."""
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from flow.flow_notes import NoteStore
from flow.flow_window import FlowWindow, PillLanding
from flow.session import CONVERSE, DICTATE, REFINE, Event
from test_ui_compact import pill


class TestCaptureDestination(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch("flow.ui_compact.sys.platform", "darwin"))
        self.enterContext(mock.patch("flow.sounds.capture"))
        self.p = p = pill(mode=DICTATE, paste_target=42)
        p.session.flow_window = self.window = mock.Mock()
        self.window.refine_focused_note.return_value = False
        p.session.profile = SimpleNamespace(kinds={}, refine_fallback="notes")
        p.session.target_app = "Mail"
        p.session.provider = "codex"
        p.session.agent_busy = False
        p.session.talk_start.return_value = True
        p.session.talk_end.return_value = False
        p.session.toggle_mode.side_effect = lambda to: setattr(p.session, "mode", to)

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
        p.session.draft.text = "What changed?"
        p._pump_send()
        self.window.open.assert_called_once_with("conversation")
        p.session.send.assert_called_once_with()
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
        s.send.side_effect = lambda: s.exchanges.append({"kind": "asked", "text": question})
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
        s.draft.text = question
        p._pump_send()
        self.assertEqual(window.capture_mode, "")
        self.assertFalse(window.capture_finishing)
        self.assertEqual(window.current.id, "original")
        self.assertEqual(window.current.title, question)
        window.switch_library("notes")
        self.assertEqual(window.library_mode, "notes")

    def test_shortcut_keeps_note_destination_until_final_decode(self):
        p = self.p
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["refine_once"]
        p._drain_hotkeys()
        self.window.begin_capture.assert_called_once_with("notes")
        self.window.open_refine_note.assert_not_called()
        p.session.busy = True
        p._drain_hotkeys()
        self.window.finishing_capture.assert_called_once_with()
        self.window.end_capture.assert_not_called()
        p.paste_target = 43
        p.session.target_app = "Code"
        p.session.profile.kinds = {"code": "email"}
        p.session.busy = False
        p.session.draft.text = p.session.take_note_draft.return_value = "The plan"
        p._pump_send()
        self.window.open_refine_note.assert_called_once_with(
            "The plan", target=42, target_app="Mail")
        self.window.end_capture.assert_called_once_with()
        p.session.send.assert_not_called()

    def test_visible_note_destination_cannot_turn_into_direct_paste(self):
        p = self.p
        p.session.profile.kinds = {"mail": "email"}
        p._holds_here = mock.Mock(return_value=True)
        p._activate_capsule(REFINE)
        self.window.begin_capture.assert_called_once_with("notes")
        p._holds_here.return_value = False
        p.session.draft.text = p.session.take_note_draft.return_value = "A draft"
        p._activate_capsule(REFINE)
        p._pump_send()
        self.window.open_refine_note.assert_called_once_with("A draft")
        p.session.send.assert_not_called()

    def test_cancel_silence_and_device_loss_never_save_empty_notes(self):
        for finish in ("cancel", "silence", "device loss"):
            with self.subTest(finish=finish):
                self.window.reset_mock()
                p = self.p
                p._activate_capsule(REFINE)
                self.window.begin_capture.assert_called_once_with("notes")
                if finish == "cancel":
                    p._cancel()
                elif finish == "silence":
                    p._activate_capsule(REFINE)
                else:
                    p.session.events.return_value = [Event("disarm", "lost")]
                    p._pump_events()
                self.window.finishing_capture.assert_not_called()
                self.window.end_capture.assert_called_once_with()
                self.window.open_refine_note.assert_not_called()
                self.assertEqual(p.session.mode, DICTATE)

    def test_configured_app_and_clipboard_do_not_open_or_close_windows(self):
        for kinds, fallback in (({"mail": "email"}, "notes"), ({}, "clipboard"), ({}, "direct")):
            with self.subTest(kinds=kinds, fallback=fallback):
                p = self.p
                p.session.profile.kinds = kinds
                p.session.profile.refine_fallback = fallback
                p._activate_capsule(REFINE)
                self.assertTrue(p._press_talking)
                p._cancel()
                self.window.begin_capture.assert_not_called()
                self.window.end_capture.assert_not_called()

    def test_refused_start_and_live_do_not_switch_windows(self):
        p = self.p
        p.session.talk_start.return_value = False
        p._activate_capsule(CONVERSE)
        p._activate_capsule(REFINE)
        p.session.ask_live = SimpleNamespace(enabled=True)
        p._activate_capsule(CONVERSE)
        self.window.stop_live.assert_called_once_with()
        self.window.begin_capture.assert_not_called()
        self.window.end_capture.assert_not_called()
        self.assertEqual(p.session.mode, DICTATE)
