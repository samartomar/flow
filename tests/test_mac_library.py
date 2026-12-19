"""Library navigation uses real notes, with no desktop or microphone."""
import tempfile
import unittest
from unittest.mock import Mock

from test_flow_window import session
from flow.flow_notes import NoteStore
from flow.flow_window import FlowWindow, PillLanding


class Library(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = NoteStore(folder.name)
        self.s = session()
        self.w = FlowWindow(self.s, self.store)

    def test_native_notes_shortcut_and_capture_use_home(self):
        self.s.home = Mock(flow_window=self.w)
        self.s.home.open.return_value = ""
        self.w.native_notes = True
        self.store.create("Selected")
        self.w.open_notes_shortcut()
        self.assertTrue(self.w.in_home)
        self.s.home.open.assert_called_once_with("notes", section="editor")
        self.s.home.open.reset_mock()
        self.w.in_home = False
        self.w.begin_capture("notes")
        self.assertTrue(self.w.in_home)
        self.assertEqual(self.w.capture_mode, "notes")
        self.s.home.open.assert_called_once_with("notes", section="editor")

    def test_shared_note_question_and_append(self):
        from flow.home.editor import editor_action
        self.w.in_home = True
        note = self.store.create("Original")
        self.w.open("notes", note.id)
        body = dict(id=note.id, mode="notes", capture="")
        editor_action(self.w, dict(body, action="ask-note", value="Summarize"))
        self.assertIn("Original", self.s.ask.call_args.args[0])
        self.w.current.drawer_answer = "Summary"
        self.assertEqual(editor_action(self.w, body)["noteAnswer"], "Summary")
        result = editor_action(self.w, dict(body, action="append-answer"))
        self.assertEqual(result["text"], "Original\nSummary")
        self.assertEqual(result["noteAnswer"], "")

    def test_edit_order_and_selected_note_survive_a_trip_to_ask(self):
        first = self.store.create("First")
        second = self.store.create("Second")
        self.store.update(first.id, "First\nRevised")
        self.w.open("notes")
        self.assertEqual(self.w.current.id, first.id)
        self.assertEqual([i["id"] for i in self.w.library_items()], [first.id, second.id])
        self.w.select_library_item(second.id)
        self.w.switch_library("ask")
        self.assertEqual(self.w.library_mode, "ask")
        self.assertEqual([i["id"] for i in self.w.library_items()], [self.s.conversation])
        self.w.switch_library("notes")
        self.assertEqual(self.w.current.id, second.id)

    def test_preview_and_cancel_do_not_create_an_empty_note(self):
        self.w.begin_capture("notes")
        self.assertTrue(self.w.visible)
        self.assertEqual(self.w.capture_mode, "notes")
        self.w.end_capture()
        self.assertEqual(self.store.list(), [])
        self.w.begin_capture("notes")
        self.w.open_refine_note("Capture", target=42, target_app="Demo")
        self.w.end_capture()
        self.assertEqual(self.w.capture_mode, "")
        self.assertEqual(self.w.current.target, 42)
        self.assertEqual(len(self.store.list()), 1)

    def test_ask_capture_opens_first_then_uses_the_real_question(self):
        self.w.begin_capture("ask")
        self.assertTrue(self.w.visible)
        self.w.end_capture()
        self.s.exchanges.append({"kind": "asked", "text": "Where is it?"})
        self.w.open("conversation")
        self.assertEqual(self.w.current.title, "Where is it?")
        self.assertEqual(self.w.library_items()[0]["title"], "Where is it?")

    def test_compact_library_closes_on_open_and_keeps_expanded_preference(self):
        note = self.store.create("One")
        self.w.compact = False
        self.w.toggle_compact()
        self.assertFalse(self.w.sidebar_visible)
        self.w.toggle_sidebar()
        self.assertTrue(self.w.sidebar_visible)
        self.w.select_library_item(note.id)
        self.assertFalse(self.w.sidebar_visible)
        self.w.toggle_compact()
        self.assertTrue(self.w.sidebar_visible)

    def test_new_chat_clears_answer_and_does_not_destroy_note(self):
        self.s.exchanges = [{"kind": "asked", "text": "old"}]
        self.s.reply = "old reply"
        def fresh():
            self.s.conversation = "fresh"
            self.s.exchanges = []
            self.s.reply = ""
        self.s.new_conversation.side_effect = fresh
        self.w.switch_library("ask")
        self.w.new_library_item()
        self.assertEqual(self.w.current.id, "fresh")
        self.assertEqual(self.w.answer, "")
        self.w.switch_library("notes")
        self.assertIsNone(self.w.current)

    def test_home_cannot_redirect_pending_speech(self):
        note = self.store.create("Old")
        self.w.begin_capture("ask")
        self.w.finishing_capture()
        self.assertEqual(self.w.ask("Typed too early"), "Finish recording first")
        self.s.ask.assert_not_called()
        self.w.open("notes", note.id)
        self.assertTrue(self.w.capture_finishing)
        self.assertEqual(self.w.current.id, self.s.conversation)
        self.w.end_capture()
        self.w.open("notes", note.id)
        self.assertEqual(self.w.current.id, note.id)

    def test_cleared_chats_stay_out_of_search(self):
        self.s.exchanges = [{"kind": "asked", "text": "First question"}]
        self.w.open_conversation()
        self.s.conversation = "other"
        self.s.exchanges = []
        self.w.open_conversation()
        self.assertEqual([row["id"] for row in self.w.library_items()], ["other"])

    def test_old_search_result_cannot_switch_to_a_removed_thread(self):
        self.s.exchanges = [{"kind": "asked", "text": "First question"}]
        old = self.w.open_conversation()
        self.s.conversation = "second"
        self.s.exchanges = []
        active = self.w.open_conversation()
        self.w.conversations = Mock()
        self.w.conversations.resume.return_value = "Conversation removed"
        with self.assertRaisesRegex(ValueError, "removed"):
            self.w.select_tab(old)
        self.assertIs(self.w.current, active)
        self.assertEqual(self.s.conversation, "second")

    def test_capture_stop_only_finishes_the_active_take(self):
        pill = Mock(_click_utterance=True, _press_talking=True)
        pill.session.mode = "dictate"
        pill._click_window = self.w
        self.w.landing = PillLanding(pill)
        self.w.begin_capture("notes")
        self.w.stop_capture()
        pill._toggle_capture.assert_called_once_with("refine")
