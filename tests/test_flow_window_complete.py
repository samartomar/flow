"""Behavior required by the fourteen drawn Flow-window states."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from flow.flow_notes import NoteStore, YOU_SAID
from flow.flow_window import FlowWindow
from flow.history import ANSWERED, ASKED, make_entry
from test_flow_window import Canvas, Landing, session


class CompleteWindowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = NoteStore(Path(self.tmp.name))

    def window(self, s=None):
        return FlowWindow(s or session(), self.store, Landing())

    def conversation(self, s=None):
        w = self.window(s)
        w.open_conversation()
        return w

    def test_answer_overflow_is_separate_from_the_three_drawn_peer_actions(self):
        answer = "Move retry into the scheduler"
        w = self.conversation(session(exchanges=[make_entry(ANSWERED, answer)]))
        self.assertEqual([a[0] for a in w.answer_actions(answer)[:3]],
                         ["Use as prompt", "To a note", "Keep"])
        self.assertFalse(w.more_open)
        w.toggle_more()
        self.assertTrue(w.more_open)
        self.assertEqual([a[0] for a in w.answer_actions(answer)[3:]],
                         ["Read aloud", "Again as"])

    def test_slash_opens_perspectives_with_the_current_perspective_checked_and_selection_retains_text(self):
        s = session()
        s.profile.perspective = "architecture"
        s.profile.perspective_keys = lambda: ("none", "architecture", "business")
        s.profile.perspective_label = lambda key: {
            "none": "No perspective", "architecture": "Architecture", "business": "Business"
        }[key]
        w = self.conversation(s)

        w.update_composer("/")

        self.assertTrue(w.perspectives_open)
        self.assertEqual(w.composer_text, "/")
        rows = w.perspective_rows()
        self.assertEqual([row.label for row in rows], ["No perspective", "Architecture", "Business"])
        self.assertEqual([row.current for row in rows], [False, True, False])
        w.choose_perspective("business")
        s.select_perspective.assert_called_once_with("business")
        self.assertFalse(w.perspectives_open)
        self.assertEqual(w.composer_text, "/")

    def test_finished_conversation_offers_drawn_follow_up_suggestions(self):
        w = self.conversation(session(exchanges=[make_entry(ASKED, "Where should retry live?"),
                                                make_entry(ANSWERED, "In the scheduler")]))
        self.assertEqual(w.suggestions(),
                         ["What breaks if the worker crashes?", "Write the test first"])
        w.streaming = "In the"
        self.assertEqual(w.suggestions(), [])

    def test_note_drawer_has_independent_answer_actions_and_close(self):
        s = session()
        w = self.window(s)
        w.new_note("# Audit\nWho reads this?")
        w.ask_about_note("What is missing?")
        s.events.return_value = [SimpleNamespace(kind="reply", text="Name the reader and retention.")]
        w.pump_events()

        self.assertEqual(w.drawer_answer, "Name the reader and retention.")
        w.add_drawer_answer_to_note()
        self.assertIn("Name the reader and retention.", w.current_note.text)
        self.assertEqual(w.current_note.versions[-1].label, "Ask added a line")
        w.close_ask_drawer()
        self.assertFalse(w.ask_drawer)
        self.assertEqual(w.drawer_answer, "")

    def test_versions_mark_current_select_one_restore_target_and_restore_it(self):
        w = self.window()
        first = w.new_note("Spoken words", YOU_SAID)
        w.type_note("Typed words")
        w.add_line_to_note("Asked words")
        current = w.current_note.versions[-1]

        w.show_versions()
        rows = w.version_rows()
        self.assertEqual([row.current for row in rows], [True, False, False])
        self.assertEqual(w.selected_version, first.versions[0].id)
        self.assertNotEqual(current.id, w.selected_version)
        w.select_version(w.current_note.versions[1].id)
        self.assertEqual(w.restore_label, "Restore " + w.version_rows()[1].time)

        w.restore_selected_version()
        self.assertEqual(w.current_note.text, "Typed words")
        self.assertFalse(w.versions_open)

    def test_job_view_extracts_file_chips_without_changing_approval_contract(self):
        option = SimpleNamespace(id="allow", label="Go ahead")
        question = SimpleNamespace(
            title="Ready to change 3 files",
            detail="Move `scheduler.py` and `worker.py`; add `tests/test_retry.py`.",
            options=(option, SimpleNamespace(id="diff", label="See the changes")),
        )
        job = SimpleNamespace(num=4, question=question)
        w = self.conversation(session(jobs=SimpleNamespace(jobs=[job])))

        view = w.job_view(job)

        self.assertEqual(view.files, ("scheduler.py", "worker.py", "tests/test_retry.py"))
        self.assertEqual([option.label for option in view.options],
                         ["See the changes", "Go ahead"])
        w.answer_job(4, "allow")
        w.session.answer_job.assert_called_once_with(4, "allow")

    def test_version_snippets_distinguish_edits_after_a_shared_title(self):
        w = self.window()
        w.new_note("Long title" * 10)
        w.add_line_to_note("First addition")
        w.add_line_to_note("Second addition")
        current, previous, _ = w.version_rows()
        self.assertIn("Second addition", current.snippet)
        self.assertIn("First addition", previous.snippet)

    def test_held_age_starts_with_first_words_and_resets_after_clear(self):
        from unittest.mock import patch
        from flow.session import Draft

        draft = Draft()
        w = self.window(session(draft=draft))
        with patch("time.monotonic", return_value=10):
            draft.append("First")
        with patch("time.monotonic", return_value=132):
            draft.append("More")
            w.expand_draft()
            self.assertEqual(w.current.subtitle, "From the draft held 2 min ago")
            draft.set("New draft")
            w.expand_draft()
            self.assertEqual(w.current.subtitle, "From the held draft")

    def test_expand_draft_marks_its_origin_without_a_second_banner(self):
        s = session()
        s.draft.text = "Look at the skipped final batch"
        w = self.window(s)
        w.expand_draft()
        self.assertEqual(w.current.title, "Draft for Terminal")
        self.assertEqual(w.current.subtitle, "From the held draft")
        self.assertEqual(w.current_note.versions[-1].label, YOU_SAID)

    def test_real_refresh_syncs_new_session_turns_into_the_selected_conversation(self):
        s = session(exchanges=[make_entry(ASKED, "First question")])
        w = self.conversation(s)
        s.exchanges.append(make_entry(ANSWERED, "First answer"))
        s.reply = "First answer"
        s.events.return_value = [SimpleNamespace(kind="reply", text="First answer")]

        w.pump_events()

        self.assertEqual([entry["text"] for entry in w.current_exchanges],
                         ["First question", "First answer"])
        self.assertEqual(w.current.answer, "First answer")

    def test_native_open_never_selects_an_item_of_the_other_kind(self):
        w = self.window()
        note = w.new_note("Only the note")
        conversation = w.open_conversation()

        w.open("notes", conversation.id)
        self.assertEqual(w.current.kind, "conversation")
        self.assertIs(w.current, conversation)
        w.open("conversations", note.id)
        self.assertIs(w.current, conversation)

    def test_job_see_changes_discloses_the_agent_plan_without_approving_it(self):
        option = SimpleNamespace(id="allow", label="Go ahead")
        question = SimpleNamespace(title="Ready to change 1 file",
                                   detail="The complete plan and diff", options=(option,))
        job = SimpleNamespace(num=7, question=question)
        w = self.conversation(session(jobs=SimpleNamespace(jobs=[job])))

        self.assertEqual(w.show_job_changes(7), "The complete plan and diff")
        self.assertTrue(w.job_changes_open)
        w.session.answer_job.assert_not_called()
        self.assertEqual(w.show_job_changes(7), "")
        self.assertFalse(w.job_changes_open)

    def test_switching_tabs_closes_transient_overlays_and_keeps_only_the_selected_item(self):
        w = self.window()
        note = w.new_note("The one note")
        w.ask_drawer = True
        w.versions_open = True
        conversation = w.open_conversation()
        w.more_open = True
        w.update_composer("/")

        w.open("notes", note.id)
        self.assertIs(w.current.id, note.id)
        self.assertFalse(w.ask_drawer)
        self.assertFalse(w.versions_open)
        self.assertFalse(w.perspectives_open)
        w.open("conversations", conversation.id)
        self.assertIs(w.current, conversation)
        self.assertFalse(w.more_open)
        canvas = Canvas()
        w.draw(canvas)
        self.assertNotIn("The one note\n", str(canvas.texts))


if __name__ == "__main__":
    unittest.main()
