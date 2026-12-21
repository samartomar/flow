"""Real Tk behavior for the native Flow window; no screenshots or visual acceptance."""

import functools
import os
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from flow.flow_notes import NoteStore
from flow.flow_window import FlowWindow, attach_tk
from flow.history import ANSWERED, ASKED, make_entry
from test_flow_window import Landing, session

_CHILD = os.environ.get("FLOW_WINDOW_TK_CHILD") == "1"
try:
    _ROOT = tk.Tk() if _CHILD else None
    if _ROOT is not None:
        _ROOT.withdraw()
    _ROOT_ERROR = None
except tk.TclError as error:
    _ROOT = None
    _ROOT_ERROR = error


class RealTkFlowWindowTest(unittest.TestCase):
    def setUp(self):
        if not _CHILD:
            return
        if _ROOT is None:
            self.skipTest(f"real Tk display unavailable: {_ROOT_ERROR}")
        self.root = _ROOT
        self.addCleanup(self._destroy)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = NoteStore(Path(self.tmp.name))
        self.s = session()
        self.w = FlowWindow(self.s, self.store, Landing())
        attach_tk(self.w, self.root)
        self.view = self.w.view

    def _destroy(self):
        try:
            self.view.tk.destroy()
        except tk.TclError:
            pass

    def update(self):
        self.root.update_idletasks()
        self.root.update()

    def test_hands_free_uses_same_compact_composer_without_live_models(self):
        from flow.ask_live import AskLive
        from test_ask_live import Capture
        s = self.s
        s.busy = s.agent_busy = s.free_talk = s._holding = s.talking = False
        s.opening_mic = s.capturing = False
        s.live = s.mic = s.asr = s.workspace = None
        s.lend_mic = mock.Mock(return_value="")
        s.return_mic = mock.Mock()
        s.diag = mock.Mock()
        capture = Capture()
        s.ask_live = AskLive(s, self.w, capture_factory=lambda *a, **kw: capture)
        self.w.open("conversation")
        self.view.set_capture_input("Grill me")
        self.view.widget("hands-free").invoke()
        self.view._poll_window()
        self.assertIn("go boom", self.view.widget("live-status").cget("text"))
        self.assertIsNotNone(self.view.widget("live-meter"))
        self.assertIsNone(self.view.widget("live-draft"))
        s.ask_live.completed(None, "An answer.")
        self.view._sync_live_status(s.ask_live)
        self.assertEqual(self.view.widget("recover-answer").winfo_manager(), "pack")
        s.ask_live.interrupt()
        capture.events.append(("text", "about this workspace"))
        self.view._poll_window()
        self.assertEqual(self.view.capture_input(), "Grill me about this workspace")
        capture.events.append(("text", "Stop listening."))
        self.view._poll_window()
        self.assertEqual(self.view.capture_input(), "Grill me about this workspace")
        s.ask.assert_not_called()
        s.return_mic.assert_called_once()

    def live_controller(self):
        live = self.s.ask_live = SimpleNamespace(
            enabled=False, status="", speaking=False, tick=mock.Mock(), interrupt=mock.Mock(),
            read_aloud=mock.Mock(return_value=True), available=True, has_qwen=True,
            draft="", can_handoff=False, clear_draft=mock.Mock(), handoff=mock.Mock(),
            has_amphion=False, can_reflect=False, reflection="", reflect=mock.Mock(),
        )

        def start():
            if self.w.current is None:
                self.w.open_conversation()
            live.enabled = True
            live.status = "Listening"

        def stop():
            live.enabled = False
            live.speaking = False
            live.status = ""

        live.toggle, live.stop = start, stop
        return live

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_live_toggle_tracks_voice_without_rebuilding_the_composer(self):
        live = self.live_controller()
        self.w.open()
        self.update()
        self.assertIsNotNone(self.view.widget("composer-mic"))
        self.view.widget("live-toggle").invoke()
        self.update()
        self.assertEqual(self.w.current.kind, "conversation")
        self.assertTrue(live.enabled)
        self.assertIsNone(self.view.widget("composer-mic"))
        self.assertFalse(self.w.start_conversation_dictation())
        self.assertTrue(self.w.read_aloud("Older answer"))
        live.read_aloud.assert_called_once_with("Older answer")
        entry = self.view.widget("composer-entry")
        self.view._edit_entry(None)
        entry.insert(0, "Typed question")
        live.status, live.speaking = "Speaking", True
        self.view.tk.after_cancel(self.view._tick_after)
        self.view._tick()
        self.update()
        self.assertIs(self.view.widget("composer-entry"), entry)
        self.assertEqual(self.view.widget("live-status").cget("text"), "Speaking")
        self.assertTrue(self.view.widget("stop-voice").winfo_ismapped())
        self.view.widget("stop-voice").invoke()
        live.interrupt.assert_called_once_with()
        self.assertTrue(live.enabled)
        self.view.widget("live-toggle").invoke()
        self.update()
        self.assertFalse(live.enabled)
        self.assertIsNone(self.view.widget("live-status"))
        self.assertIsNotNone(self.view.widget("composer-mic"))
        self.assertEqual(self.view.widget("composer-entry").get(), "Typed question")
        live.status = "Microphone unavailable"
        self.view.tk.after_cancel(self.view._tick_after)
        self.view._tick()
        self.assertEqual(self.view.widget("live-status").cget("text"), live.status)

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_live_switch_requires_an_agent_and_shares_space_at_large_text(self):
        live = self.live_controller()
        self.s.provider = ""
        self.w.open("conversation")
        self.assertIsNone(self.view.widget("live-toggle"))
        self.s.provider = "claude"
        self.view.set_text_scale(2.0)
        self.update()
        self.assertTrue(self.view.widget("composer-mic").winfo_ismapped())
        self.view.widget("live-toggle").invoke()
        live.status, live.speaking = "Speaking · Your request is still running", True
        self.view.tk.after_cancel(self.view._tick_after)
        self.view._tick()
        self.update()
        for name in ("live-toggle", "composer-entry", "stop-voice", "live-status"):
            widget = self.view.widget(name)
            self.assertTrue(widget.winfo_ismapped(), name)
            self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth(), name)

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_live_voice_menu_select_and_preview(self):
        live = self.live_controller()
        live.voice_choice = "qwen:ryan"
        live.choose_voice = mock.Mock()
        live.preview_voice = mock.Mock()
        live.has_amphion = live.auto_reflect = True
        live.set_auto_reflect = mock.Mock()
        self.w.open("conversation")
        self.view.widget("live-toggle").invoke()
        self.update()
        button = self.view.widget("live-voice")
        self.assertTrue(button.winfo_ismapped())
        with mock.patch.object(tk.Menu, "tk_popup"):
            button.invoke()
            menu = button.voice_menu
            menu.invoke("Serena · Qwen")
            live.choose_voice.assert_called_once_with("qwen:serena")
            menu.invoke("Preview voice")
            live.preview_voice.assert_called_once_with()
            menu.invoke("Reflect after a pause")
            live.set_auto_reflect.assert_called_once_with(False)
            live.has_qwen = False
            button.invoke()
            self.assertNotIn("Serena · Qwen", [
                button.voice_menu.entrycget(i, "label")
                for i in range(button.voice_menu.index("end") + 1)
                if button.voice_menu.type(i) == "radiobutton"
            ])

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_live_setting_updates_open_conversation_and_disabled_switch_cannot_start(self):
        live = self.live_controller()
        live.available = False
        self.w.open("conversation")
        self.update()
        self.assertIsNone(self.view.widget("live-toggle"))
        self.w.toggle_live()
        self.assertFalse(live.enabled)
        live.available = True
        self.view._poll_window()
        self.view.widget("live-toggle").invoke()
        self.assertTrue(live.enabled)
        live.available = False
        self.view._poll_window()
        self.assertFalse(live.enabled)
        self.assertIsNone(self.view.widget("live-toggle"))
        self.assertIsNone(self.view.widget("live-draft"))
        self.assertIsNotNone(self.view.widget("composer-mic"))

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_live_local_draft_updates_without_sending_or_replacing_typed_entry(self):
        live = self.live_controller()
        self.w.open("conversation")
        self.view.widget("live-toggle").invoke()
        self.update()
        entry = self.view.widget("composer-entry")
        self.view._edit_entry(None)
        entry.insert(0, "Typed separately")
        draft = self.view.widget("live-draft")
        self.assertIn("go boom", draft.get("1.0", "end-1c"))
        self.view.widget("live-handoff").invoke()
        live.handoff.assert_not_called()
        live.draft = "What if I moved the panel?"
        self.view._poll_window()
        self.assertEqual(draft.get("1.0", "end-1c"), live.draft)
        self.assertEqual(str(draft.cget("state")), "disabled")
        self.view.widget("live-handoff").invoke()
        live.handoff.assert_not_called()
        live.can_handoff = True
        self.view._poll_window()
        self.view.widget("live-handoff").invoke()
        live.handoff.assert_called_once_with()
        self.view.widget("live-clear").invoke()
        live.clear_draft.assert_called_once_with()
        live.draft, live.can_handoff = "", False
        self.view._poll_window()
        self.assertNotIn("moved", draft.get("1.0", "end-1c"))
        self.assertIs(self.view.widget("composer-entry"), entry)
        self.assertEqual(entry.get(), "Typed separately")

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_live_long_local_draft_fits_at_largest_text_size(self):
        live = self.live_controller()
        self.w.open("conversation")
        self.view.set_text_scale(2.0)
        self.view.widget("live-toggle").invoke()
        live.draft, live.can_handoff = "A long phrase. " * 220, True
        live.has_amphion = live.can_reflect = True
        live.reflection = "A long reflection. " * 8
        self.view._poll_window()
        self.update()
        draft = self.view.widget("live-draft")
        self.assertEqual(draft.get("1.0", "end-1c"), live.draft)
        self.assertLess(draft.yview()[1] - draft.yview()[0], 1.0)
        for name in ("live-clear", "live-reflect", "live-handoff", "live-toggle", "composer-entry", "live-voice"):
            widget = self.view.widget(name)
            self.assertTrue(widget.winfo_ismapped(), name)
            self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth(), name)

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_live_reflection_is_local_and_separate_from_handoff(self):
        live = self.live_controller()
        self.w.open("conversation")
        self.view.widget("live-toggle").invoke()
        self.assertIsNone(self.view.widget("live-reflect"))
        live.has_amphion = live.can_reflect = True
        live.draft = "Move the button left."
        self.view._poll_window()
        self.view.widget("live-reflect").invoke()
        live.reflect.assert_called_once_with()
        live.reflection, live.can_reflect = "What happens on a narrow screen?", False
        self.view._poll_window()
        self.update()
        self.assertTrue(self.view.widget("live-reflection").winfo_ismapped())
        self.assertIn(live.reflection, self.view.widget("live-reflection").get("1.0", "end-1c"))
        self.assertEqual(self.view.widget("live-draft").get("1.0", "end-1c"), live.draft)
        self.view.widget("live-reflect").invoke()
        live.reflect.assert_called_once_with()
        live.handoff.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_live_mic_stops_when_leaving_ask(self):
        live = self.live_controller()
        self.w.open("conversation")
        self.view.widget("live-toggle").invoke()
        self.w.minimise()
        self.assertFalse(live.enabled)
        self.w.minimise()
        self.view.widget("live-toggle").invoke()
        self.w.new_note("A note")
        self.assertFalse(live.enabled)
        self.assertIsNone(self.view.widget("live-toggle"))
        self.w.open("conversation")
        self.view.widget("live-toggle").invoke()
        self.s.conversation = "other"
        self.w.open_conversation()
        self.assertFalse(live.enabled)
        self.view.widget("live-toggle").invoke()
        self.w.close()
        self.assertFalse(live.enabled)
        live.tick.reset_mock()
        self.view.tk.after_cancel(self.view._tick_after)
        self.view._tick()
        live.tick.assert_called_once_with()
        self.w.open("conversation")
        self.view.widget("live-toggle").invoke()
        self.view.tk.destroy()
        self.assertFalse(live.enabled)

    @unittest.skipUnless(sys.platform == "darwin", "Live prototype is Mac only")
    def test_failed_poll_releases_microphone(self):
        live = self.live_controller()
        self.w.open("conversation")
        self.view.widget("live-toggle").invoke()
        self.view.tk.after_cancel(self.view._tick_after)
        live.tick.side_effect = RuntimeError("poll failed")
        with self.assertRaises(RuntimeError):
            self.view._tick()
        self.assertFalse(live.enabled)

    def test_open_selected_items_uses_one_window_one_selected_tab_and_one_editor(self):
        first = self.store.create("# First note")
        second = self.store.create("# Second note")
        self.w.open("notes", first.id)
        self.w.open("conversation")
        self.w.open("notes", second.id)
        self.update()

        self.assertIs(self.w.current.id, second.id)
        self.assertEqual(len([w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)]), 1)
        self.assertEqual(self.view.widget("note-editor").get("1.0", "end-1c").rstrip("\n"), "Second note")
        editors = [w for w in self.view.body.winfo_children() if isinstance(w, tk.Text)]
        self.assertEqual(len(editors), 1)
        self.assertFalse(self.w.activated)
        if sys.platform == "darwin":
            self.assertTrue(self.view.mac_panel)

    def test_rich_note_editor_round_trips_markdown_and_close_flushes_real_edits(self):
        source = ("# Audit\n\nAdd **audit logging**, `atomic_write`, and "
                  "[the runbook](https://example.com/runbook) to writes.\n\n"
                  "- Who reads it?\n- How long?")
        note = self.w.new_note(source)
        self.w.open("notes", note.id)
        self.update()
        editor = self.view.widget("note-editor")

        visible = editor.get("1.0", "end-1c")
        self.assertNotIn("**", visible)
        self.assertNotIn("`", visible)
        self.assertNotIn("https://example.com/runbook", visible)
        self.assertIn("• Who reads it?", visible)
        self.assertTrue(editor.tag_names("1.0"))
        self.assertEqual(self.view.note_markdown(), source)

        editor.insert("end", "\nKeep failures visible.")
        editor.edit_modified(True)
        self.w.close()
        expected = source + "\n\nKeep failures visible."
        reopened_store = NoteStore(Path(self.tmp.name))
        persisted = reopened_store.get(note.id)
        self.assertEqual(persisted.text, expected)
        self.assertEqual(persisted.path.read_text(encoding="utf-8"), expected)
        self.assertEqual([version.text for version in persisted.versions], [source, expected])
        self.w.open("notes", note.id)
        self.update()
        reopened = self.view.widget("note-editor").get("1.0", "end-1c")
        self.assertIn("Keep failures visible.", reopened)
        self.assertNotIn("**", reopened)
        self.assertNotIn("`", reopened)
        self.assertNotIn("https://example.com/runbook", reopened)
        self.assertEqual(self.view.note_markdown(), expected)

    def test_rich_note_headings_lists_and_fences_survive_close_and_reopen(self):
        source = ("# **Bold** `code` [heading](https://example.com/heading)\n"
                  "- **Item** `value` [first](https://example.com/first)\n"
                  "- [second](https://example.com/second) **tail**\n\n"
                  "```\n**literal** `code` [link](https://example.com/fenced)\n```")
        note = self.w.new_note(source)
        self.w.open("notes", note.id)
        self.update()
        editor = self.view.widget("note-editor")

        self.assertEqual(self.view.note_markdown(), source)
        editor.insert("end", "\nPersisted edit")
        editor.edit_modified(True)
        self.w.close()
        expected = source + "\n\nPersisted edit"
        reopened_store = NoteStore(Path(self.tmp.name))
        self.assertEqual(reopened_store.get(note.id).text, expected)

        self.w.open("notes", note.id)
        self.update()
        reopened = self.view.widget("note-editor")
        self.assertEqual(self.view.note_markdown(), expected)
        self.assertEqual(set(reopened._flow_links.values()), {
            "https://example.com/heading",
            "https://example.com/first",
            "https://example.com/second",
        })

    def test_note_style_preview_copy_insert_use_latest_edit(self):
        self.s.refine_writing = mock.Mock(return_value=True)
        self.w.open_refine_note("send the plan")
        self.update()
        self.view.widget("note-editor").insert("end", " now")
        self.view.widget("style-email").invoke()
        self.update()
        self.assertEqual(self.s.refine_writing.call_args.args, ("send the plan now", "email"))
        self.s.refine_writing.call_args.kwargs["complete"]("Here is the plan.", "")
        for scale in (1, 2):
            self.view.set_text_scale(scale)
            self.update()
            for key in ("note-editor", "refine-preview", "refine-accept", "refine-discard",
                        "note-copy", "note-insert", "composer-entry"):
                self.assertTrue(self.view.widget(key).winfo_ismapped(), key)
        self.view.widget("refine-accept").invoke()
        self.update()
        self.assertEqual(self.w.current_note.text, "Here is the plan.")
        self.view.widget("note-editor").insert("end", " Updated")
        with mock.patch.object(self.view, "_copy") as copy:
            self.view.widget("note-copy").invoke()
            copy.assert_called_once_with("Here is the plan. Updated")
        self.view.widget("note-insert").invoke()
        self.assertEqual(self.w.landing.calls, [("Here is the plan. Updated", 99)])

    def test_clicking_note_tab_after_conversation_returns_focus_to_current_editor(self):
        self.w.open_refine_note("first")
        self.w.open_conversation()
        self.update()
        self.view._select_tab(0)
        self.update()
        time.sleep(.04)
        self.update()
        self.assertTrue(self.w.activated)
        self.assertIs(self.view.tk.focus_get(), self.view.widget("note-editor"))

    def test_send_preview_is_exact_plain_text_and_back_restores_rich_editor(self):
        self.w.new_note("# Title\n\n- Exact **text**")
        self.w.open("notes")
        self.w.preview_send()
        self.update()
        preview = self.view.widget("send-preview")
        self.assertEqual(preview.get("1.0", "end-1c"), "# Title\n\n- Exact **text**")
        self.view.widget("back-to-editing").invoke()
        self.update()
        self.assertIsNotNone(self.view.widget("note-editor"))

    def test_drawer_has_close_add_copy_and_its_own_composer_only(self):
        self.w.new_note("# Audit")
        self.w.open("notes")
        self.w.ask_about_note("What is missing?")
        self.s.events.return_value = [SimpleNamespace(kind="reply", text="Name the reader.")]
        self.w.pump_events()
        self.update()

        self.assertIsNotNone(self.view.widget("drawer-close"))
        self.assertIsNotNone(self.view.widget("drawer-add"))
        self.assertIsNotNone(self.view.widget("drawer-copy"))
        self.assertIsNotNone(self.view.widget("drawer-composer"))
        self.assertIsNone(self.view.widget("composer"))
        self.view.widget("drawer-close").invoke()
        self.update()
        self.assertIsNotNone(self.view.widget("composer"))

    def test_large_text_history_scrolls_without_hiding_restore_or_clipping_refine(self):
        self.w.new_note("One")
        self.w.open("notes")
        for index in range(12):
            self.w.add_line_to_note(f"Change {index}")
        self.view.set_text_scale(2)
        self.w.show_versions()
        self.update()
        refine = self.view.widget("note-refine")
        self.assertEqual(refine.winfo_width(), refine.winfo_reqwidth())
        restore = self.view.widget("version-restore")
        self.assertLessEqual(restore.winfo_rooty() + restore.winfo_height(),
                             self.view.tk.winfo_rooty() + self.view.tk.winfo_height())
        history = self.view.widget("version-current").master.master
        self.assertGreater(history.winfo_height(), history.master.winfo_height())
        previous = history.winfo_children()[1]
        previous.event_generate("<Button-1>", x=2, y=2)
        self.update()
        self.assertEqual(self.w.selected_version, self.w.version_rows()[1].id)

    def test_versions_popover_marks_current_and_has_only_one_restore(self):
        # Exercise the header anchor even on Windows, where compact is the default.
        # test_compact_tools_keep_history_above_the_footer covers the other anchor.
        self.w.compact = False
        self.w.new_note("One")
        self.w.open("notes")
        self.w.type_note("Two")
        self.w.add_line_to_note("Three")
        self.w.show_versions()
        self.update()

        anchor = self.view.widget("note-versions")
        self.assertGreaterEqual(self.view.widget("versions-popover").winfo_rooty(),
                                anchor.winfo_rooty() + anchor.winfo_height())
        current = self.view.widget("version-current")
        self.assertEqual(current.cget("text"), "✓ Current")
        self.assertGreaterEqual(current.master.winfo_width() - current.winfo_x()
                                - current.winfo_reqwidth(), 10)
        self.assertIsNotNone(self.view.widget("version-restore"))
        restores = [child for child in self.view.widget("versions-popover").winfo_children()
                    if getattr(child, "text", None) == self.w.restore_label]
        self.assertEqual(len(restores), 1)

    def test_ask_scrolls_to_the_first_of_118_messages(self):
        self.s.exchanges = [make_entry(ASKED if i % 2 == 0 else ANSWERED,
                                       f"Message {i} " + "words " * 30) for i in range(118)]
        self.w.open("conversation")
        self.update()
        t = self.view.transcript
        self.assertEqual(len(t.plain), 24)
        for count in (48, 72, 96, 118):
            first = t.inner.pack_slaves()[0]
            t.canvas.yview_moveto(0)
            before = first.winfo_y() - t.canvas.canvasy(0)
            t._remember_position()
            self.update()
            self.assertEqual(len(t.plain), count)
            self.assertAlmostEqual(first.winfo_y() - t.canvas.canvasy(0), before, delta=2)
        t.canvas.yview_moveto(0)
        t._remember_position()
        self.update()
        self.assertTrue(t.plain[0].startswith("Message 0 "))
        self.assertEqual(len(set(t.plain)), 118)
        t.jump.invoke()
        self.update()
        self.assertGreater(self.view.transcript.canvas.yview()[1], .99)

    def test_follow_up_answer_is_visible_after_the_transcript_reflows(self):
        self.w.open("conversation")
        for turn in range(5):
            question = f"Where is the folder {turn}?"
            answer = f"The blue folder {turn} is on the table." + " Check the second page." * turn
            self.s.exchanges.extend([make_entry(ASKED, question), make_entry(ANSWERED, answer)])
            self.s.events.return_value = [SimpleNamespace(kind="reply", text=answer)]
            self.w.pump_events()
            self.s.events.return_value = []
            self.update()

            transcript = self.view.transcript
            texts = [w for w in transcript.inner.winfo_children() if isinstance(w, tk.Text)]
            last = texts[-1]
            self.assertIn(answer, last.get("1.0", "end"))
            self.assertTrue(last.winfo_ismapped(), turn)
            y = last.winfo_rooty() - transcript.canvas.winfo_rooty()
            self.assertGreaterEqual(y, 0, turn)
            self.assertLessEqual(y + last.winfo_height(), transcript.canvas.winfo_height(), turn)

        transcript.canvas.yview_moveto(0)
        transcript._remember_position()
        self.w.streaming = "New words " * 60
        self.w._refresh()
        self.update()
        transcript = self.view.transcript
        self.assertLess(transcript.canvas.yview()[0], .01)
        self.assertTrue(transcript.jump.winfo_ismapped())
        transcript.jump.invoke()
        self.update()
        transcript = self.view.transcript
        self.assertGreater(transcript.canvas.yview()[1], .99)
        self.assertFalse(transcript.jump.winfo_ismapped())

    def test_waiting_progress_and_batched_answer_updates(self):
        self.s.asking = True
        self.s.waited = 4.5
        self.s.exchanges = [make_entry(ASKED, "Check defaults")]
        self.w.open("conversation")
        self.update()
        self.assertIn("waiting for reply · 4 s", self.view.widget("answer-elapsed").cget("text"))
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="word " * i)
                                      for i in range(1, 51)]
        with mock.patch.object(self.w, "_refresh") as refresh:
            self.w.pump_events()
        refresh.assert_called_once()
        self.assertEqual(self.w.streaming, "word " * 50)

    def test_export_session_without_native_id(self):
        self.s.exchanges = [make_entry(ASKED, "Why?"), make_entry(ANSWERED, "**Because**.")]
        self.w.open("conversation")
        self.update()
        self.view.widget("answer-more").invoke()
        self.update()
        with mock.patch("flow.flow_window.save_download", return_value="chat.md") as save, \
                mock.patch("tkinter.messagebox.showinfo") as notice:
            self.view.widget("export-session").invoke()
            notice.assert_called_once()
        self.assertEqual(save.call_args.args[1:], (".md", b"# Flow Ask\n\n## You\n\nWhy?\n\n## Assistant\n\n**Because**.\n"))

    def test_copy_native_session_id(self):
        self.s.exchanges = [make_entry(ASKED, "Where?"),
                            make_entry(ANSWERED, "Here.", native_id="cli-session")]
        self.w.open("conversation")
        self.update()
        self.view.widget("answer-more").invoke()
        self.update()
        with mock.patch.object(self.view, "_copy") as copy:
            button = self.view.widget("copy-session")
            button.invoke()
            copy.assert_called_once_with("cli-session")
            self.assertEqual(button.itemcget(button.caption, "text"), "Session ID copied")

    def test_conversation_has_actions_more_suggestions_and_stable_streaming_stop(self):
        self.s.exchanges = [make_entry(ASKED, "Where should retry live?"),
                            make_entry(ANSWERED, "In the **scheduler**.")]
        self.s.reply = "In the **scheduler**."
        self.w.open("conversation")
        self.update()
        for name in ("use-as-prompt", "to-a-note", "keep", "answer-more"):
            self.assertIsNotNone(self.view.widget(name))
        self.assertEqual(len(self.view.widget("suggestions").winfo_children()), 2)
        self.view.widget("answer-more").invoke()
        self.update()
        self.assertIsNotNone(self.view.widget("read-aloud"))
        self.assertIsNotNone(self.view.widget("again-as"))
        self.assertNotIn("copy-session", self.view.widgets)

        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="In the")]
        self.w.pump_events()
        self.update()
        first = self.view.widget("answer-meta").winfo_reqheight()
        self.s.waited = 6.2
        self.view._update_elapsed()
        label = self.view.widget("answer-elapsed")
        self.assertIn("answering · 6 s", label.cget("text"))
        self.s.waited = 7.1
        self.view._update_elapsed()
        self.assertIn("answering · 7 s", label.cget("text"))
        self.assertIsNotNone(self.view.widget("stop-streaming"))
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="In the scheduler")]
        self.w.pump_events()
        self.update()
        self.assertEqual(self.view.widget("answer-meta").winfo_reqheight(), first)

    def test_stop_ignores_stale_partials_and_preserves_composer_and_conversation(self):
        self.s.exchanges = [make_entry(ASKED, "Where should retry live?"),
                            make_entry(ANSWERED, "In the **scheduler**.")]
        self.s.reply = "In the **scheduler**."
        self.s.stop_ask = mock.Mock(return_value=True)
        self.w.open("conversation")
        self.w.activate()
        self.update()
        entry = self.view.widget("composer-entry")
        entry.focus_force()
        self.update()
        entry.insert(0, "A follow-up I am still typing")
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="In the")]
        self.w.pump_events()
        self.update()
        selected = self.w.current

        self.view.widget("stop-streaming").invoke()
        time.sleep(0.06)
        self.update()

        self.s.stop_ask.assert_called_once_with()
        self.assertEqual(self.w.streaming, "")
        self.assertIsNone(self.view.widget("stop-streaming"))
        self.assertIs(self.w.current, selected)
        entry = self.view.widget("composer-entry")
        self.assertEqual(entry.get(), "A follow-up I am still typing")
        self.assertIs(self.view.tk.focus_get(), entry)

        self.s.events.return_value = []
        if self.view.uses_library:
            self.view.widget("composer-send").invoke()
        else:
            entry.event_generate("<Return>")
        self.s.ask.assert_called_once_with("A follow-up I am still typing")
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="A fresh answer")]
        self.w.pump_events()
        self.update()
        self.assertEqual(self.w.streaming, "A fresh answer")

    def test_reopening_a_conversation_allows_a_new_stream_after_stop(self):
        self.s.stop_ask = mock.Mock(return_value=True)
        self.w.open("conversation")
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="Old answer")]
        self.w.pump_events()
        self.update()
        self.view.widget("stop-streaming").invoke()
        self.w.close()

        self.w.open("conversation")
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="New answer")]
        self.w.pump_events()
        self.update()

        self.assertEqual(self.w.streaming, "New answer")
        self.assertIsNotNone(self.view.widget("stop-streaming"))

    def test_slash_perspective_list_keeps_question_and_marks_current(self):
        self.s.profile.perspective = "architecture"
        self.s.profile.perspective_keys = lambda: ("none", "architecture", "business")
        self.s.profile.perspective_label = lambda key: {
            "none": "No perspective", "architecture": "Architecture", "business": "Business"
        }[key]
        self.w.open("conversation")
        self.update()
        entry = self.view.widget("composer-entry")
        entry.focus_force()
        self.update()
        entry.insert(0, "/")
        entry.event_generate("<KeyRelease>", keysym="slash")
        self.update()

        self.assertEqual(self.view.widget("composer-entry").get(), "/")
        self.assertEqual(self.view.widget("perspective-current").cget("text"), "✓")
        self.view.widget("perspective-business").invoke()
        self.s.select_perspective.assert_called_once_with("business")

    def test_ask_mic_click_stays_on_through_mode_events_and_releases_on_second_click(self):
        from flow.flow_window import PillLanding
        s = self.s
        s.mode = "dictate"
        pill = SimpleNamespace(session=s, _press_talking=False, _click_utterance=False)

        def toggle(mode):
            self.assertEqual(mode, "converse")
            s.mode = mode
            pill._press_talking = pill._click_utterance = not pill._press_talking

        pill._toggle_capture = mock.Mock(side_effect=toggle)
        self.w.landing = PillLanding(pill)
        self.w.open("conversation")
        self.update()
        mic = self.view.widget("composer-mic")
        mic.event_generate("<ButtonPress-1>", x=10, y=10)
        s.events.return_value = [SimpleNamespace(kind="mode", text="converse")]
        self.w.pump_events()
        s.events.return_value = []
        self.assertTrue(mic.winfo_exists())
        mic.event_generate("<ButtonRelease-1>", x=10, y=10)
        self.assertTrue(pill._press_talking)
        self.assertEqual(mic.itemcget("stop", "state"), "normal")
        self.view.refresh()
        self.update()
        mic = self.view.widget("composer-mic")
        mic.event_generate("<ButtonPress-1>", x=10, y=10)
        mic.event_generate("<ButtonRelease-1>", x=10, y=10)
        self.assertFalse(pill._press_talking)
        self.assertEqual(pill._toggle_capture.call_count, 2)
        self.assertEqual(mic.itemcget("stop", "state"), "hidden")

    def test_ask_mic_hold_and_shortcut_share_the_recording_state(self):
        self.w.landing.ask_recording = False
        self.w.landing.start_ask = lambda: setattr(self.w.landing, "ask_recording", True)
        self.w.landing.stop_ask = lambda: setattr(self.w.landing, "ask_recording", False)
        self.w.open("conversation")
        self.update()
        mic = self.view.widget("composer-mic")
        mic.event_generate("<ButtonPress-1>", x=10, y=10)
        self.assertTrue(self.w.landing.ask_recording)
        mic.pressed_at -= 1
        mic.event_generate("<ButtonRelease-1>", x=10, y=10)
        self.assertFalse(self.w.landing.ask_recording)
        self.w.landing.ask_recording = True
        mic.sync()
        self.assertEqual(mic.itemcget("stop", "state"), "normal")
        self.w.landing.ask_recording = False
        mic.sync()
        self.assertEqual(mic.itemcget("stop", "state"), "hidden")

    def test_no_agent_shows_question_and_disables_composer(self):
        self.s.provider = ""
        self.s.cli = None
        self.s.exchanges = [make_entry(ASKED, "Keep this question visible")]
        self.w.open("conversation")
        self.update()
        self.assertIn("Keep this question visible", self.view.transcript_text())
        self.assertEqual(self.view.widget("composer-entry").cget("state"), "disabled")
        home = mock.Mock()
        self.s.home = home
        self.view.widget("choose-agent").invoke()
        home.open.assert_called_once_with("settings", section="agent")
        home.open_settings.assert_not_called()

    def test_job_files_and_minimised_strip_are_real_native_states(self):
        option = SimpleNamespace(id="allow", label="Go ahead")
        question = SimpleNamespace(title="Ready to change 3 files",
                                   detail="`scheduler.py` `worker.py` `tests/test_retry.py`",
                                   options=(option,))
        self.s.jobs.jobs = [SimpleNamespace(num=1, question=question)]
        self.w.open("conversation")
        self.update()
        self.assertEqual(len(self.view.widget("job-files").winfo_children()), 3)
        self.w.minimise()
        self.update()
        self.assertEqual(self.view.tk.winfo_reqheight(), 44)
        self.assertIsNotNone(self.view.widget("restore-window"))
        self.view.widget("restore-window").invoke()
        self.update()
        self.assertFalse(self.w.minimised)

    def test_streaming_redraw_preserves_composer_text_focus_and_new_turns(self):
        self.s.exchanges = [make_entry(ASKED, "First question")]
        self.w.open("conversation")
        self.update()
        self.w.activate()
        self.update()
        entry = self.view.widget("composer-entry")
        entry.focus_force()
        self.update()
        entry.insert(0, "A follow-up I am still typing")
        self.s.exchanges.append(make_entry(ANSWERED, "First answer"))
        self.s.reply = "First answer"
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="In the")]
        self.w.pump_events()
        self.update()

        self.assertIn("First answer", self.view.transcript_text())
        self.assertEqual(self.view.widget("composer-entry").get(), "A follow-up I am still typing")
        self.assertIs(self.view.tk.focus_get(), self.view.widget("composer-entry"))

    def test_unfocused_primary_action_becomes_secondary_without_losing_contrast(self):
        self.s.exchanges = [make_entry(ANSWERED, "Use this")]
        self.s.reply = "Use this"
        self.w.open("conversation")
        self.update()
        action = self.view.widget("use-as-prompt")
        self.assertEqual(action.fill, self.view.palette["sheet"])
        self.assertEqual(action.foreground, self.view.palette["ink"])
        self.w.activate()
        self.update()
        self.assertEqual(self.view.widget("use-as-prompt").fill, self.view.palette["primary"])

    def test_empty_draft_and_windows_caption_have_their_drawn_structure(self):
        self.w.compact = True
        # The full-height caption layout needs a monitor tall enough to fit it.
        screen = (0, 0, 1280, 900)
        self.enterContext(mock.patch("flow.flow_window_tk._pointer_monitor",
                                     return_value=(screen, screen)))
        self.view._placed = False
        self.store.create("A recent note")
        self.w.conversations = mock.Mock()
        self.w.conversations.list.return_value = [{"conv": "recent-conv", "title": "Recent Ask"}]
        self.w.open()
        self.update()
        self.assertIsNotNone(self.view.widget("composer"))
        self.assertIn("Recent", [child.cget("text") for child in self.view.body.winfo_children()[0].winfo_children()
                                 if isinstance(child, tk.Label)])

        self.s.draft.text = "Held words"
        self.w.expand_draft()
        self.w.open("notes")
        self.update()
        subtitles = [child.cget("text") for child in self.view.widget("note-title").master.winfo_children()]
        self.assertIn("From the held draft", subtitles)
        self.assertIsNone(self.view.widget("send-preview"))

        self.w.windows = True
        self.view.refresh()
        self.update()
        for name in ("windows-min", "windows-max", "windows-close"):
            self.assertIsNotNone(self.view.widget(name))
        self.assertEqual(self.view.tk.winfo_height(), 640)

    def test_job_see_changes_is_available_with_only_a_go_ahead_agent_option(self):
        option = SimpleNamespace(id="allow", label="Go ahead")
        question = SimpleNamespace(title="Ready to change 1 file",
                                   detail="`worker.py`\n\nMove retry and add coverage.", options=(option,))
        self.s.jobs.jobs = [SimpleNamespace(num=3, question=question)]
        self.w.open("conversation")
        self.update()
        self.view.widget("job-see-changes").invoke()
        self.update()
        self.assertIn("Move retry and add coverage.", self.view.widget("job-changes").cget("text"))
        self.s.answer_job.assert_not_called()

    def test_answer_overflow_handles_first_click_and_keyboard_at_double_text_size(self):
        self.s.exchanges = [make_entry(ASKED, "Where?"), make_entry(ANSWERED, "Here.")]
        self.s.reply = "Here."
        self.w.open("conversation")
        self.view.set_text_scale(2)
        self.update()
        for key in ("use-as-prompt", "to-a-note", "keep", "answer-more", "composer-entry"):
            button = self.view.widget(key)
            self.assertTrue(button.winfo_ismapped(), key)
            self.assertGreater(button.winfo_width(), 18, key)
        more = self.view.widget("answer-more")
        more.event_generate("<ButtonPress-1>", x=8, y=8)
        self.update()
        more.event_generate("<ButtonRelease-1>", x=8, y=8)
        self.update()
        self.assertTrue(self.w.activated)
        self.assertTrue(self.view.widget("read-aloud").winfo_ismapped())
        more = self.view.widget("answer-more")
        more.focus_force()
        self.update()
        more.event_generate("<Return>")
        self.update()
        self.assertIsNone(self.view.widget("read-aloud"))

    @unittest.skipUnless(sys.platform == "darwin", "Mac visible work area")
    def test_notes_composer_clears_the_dock_on_a_short_display(self):
        screen = (0, 0, 1147, 753)
        work = (0, 35, 1147, 688)
        with mock.patch("flow.flow_window_tk._pointer_monitor", return_value=(screen, work)):
            self.view._placed = False
            self.w.new_note("Short display")
            self.w.open("notes")
            for scale in (1, 2):
                self.view.set_text_scale(scale)
                self.update()
                field = self.view.widget("composer-entry")
                self.assertTrue(field.winfo_ismapped())
                self.assertGreaterEqual(self.view.tk.winfo_rooty(), work[1])
                self.assertLess(self.view.composer.winfo_rooty() + self.view.composer.winfo_height(),
                                work[3])
                self.assertLessEqual(self.view.tk.winfo_rooty() + self.view.tk.winfo_height(),
                                     work[3])

    def test_native_footer_and_drawer_actions_remain_visible_at_both_text_scales(self):
        self.w.new_note("A note")
        self.w.open("notes")
        for scale in (1, 2):
            self.view.set_text_scale(scale)
            self.w.preview_send()
            self.update()
            self.assertTrue(self.view.widget("back-to-editing").winfo_ismapped())
            self.assertTrue(self.view.widget("composer-entry").winfo_ismapped())
            self.w.back_to_editing()
            self.w.ask_about_note("What is missing?")
            self.s.events.return_value = [SimpleNamespace(kind="reply", text="An audit trail.")]
            self.w.pump_events()
            self.s.events.return_value = []
            self.update()
            for key in ("drawer-add", "drawer-close", "drawer-copy", "composer-entry"):
                self.assertTrue(self.view.widget(key).winfo_ismapped(), key)
            self.w.close_ask_drawer()

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_compact_theme_tracks_shared_profile_without_losing_drafts(self):
        from flow import theme
        from flow.profile import Profile

        # Exercise the full redraw while keeping this test window offscreen.
        self.enterContext(mock.patch.object(self.view.tk, "deiconify"))
        profile = self.s.profile = Profile(Path(self.tmp.name) / "profile.json")
        profile.theme = "light"
        self.w.compact = self.w.visible = self.w.activated = True
        self.w.new_note()
        self.view.widget("note-editor").insert("1.0", "Unsaved text")
        self.view.widget("toggle-theme").invoke()
        self.assertIs(self.view.palette, theme.DARK)
        self.assertEqual(self.w.current_note.text, "Unsaved text")
        saved = Profile(profile.path)
        saved.load()
        self.assertEqual(saved.theme, "dark")

        self.view.widget("library-ask").invoke()
        self.view._edit_entry()
        self.view.widget("composer-entry").insert(0, "A draft question")
        profile.theme = "light"
        self.view._poll_window()
        self.assertIs(self.view.palette, theme.LIGHT)
        self.view.widget("toggle-theme").invoke()
        self.view.widget("toggle-theme").invoke()
        self.assertEqual(profile.theme, "light")
        self.assertEqual(self.view.widget("composer-entry").get(), "A draft question")
        self.s.ask.assert_not_called()
        self.view.set_text_scale(2)
        canvas = self.view.header
        bounds = canvas.bbox("toggle-theme")
        self.assertGreater(bounds[0], canvas.bbox("library-ask")[2])
        self.assertLess(bounds[2], canvas.bbox("toggle-compact")[0])

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_library_sizes_sidebar_editor_and_independent_composers(self):
        self.w.compact = False
        screen = (0, 0, 1280, 900)
        self.enterContext(mock.patch("flow.flow_window_tk._pointer_monitor", return_value=(screen, screen)))
        self.view._placed = False
        self.w.open("notes")
        self.update()
        self.assertIsNone(self.view.widget("composer-entry"))
        self.view.widget("new-library-item").invoke()
        self.update()
        self.assertEqual(self.view.tk.winfo_width(), 1080)
        self.assertTrue(self.view.library.frame.winfo_ismapped())
        editor = self.view.widget("note-editor")
        editor.insert("1.0", "Remember this")
        self.view.widget("toggle-sidebar").invoke()
        self.update()
        self.assertFalse(self.view.library.frame.winfo_ismapped())
        self.assertEqual(self.w.current_note.text, "Remember this")
        self.view.widget("library-ask").invoke()
        self.update()
        self.view._edit_entry()
        self.view.widget("composer-entry").insert(0, "A follow-up")
        self.view.widget("library-notes").invoke()
        self.update()
        self.assertNotIn("A follow-up", self.view.widget("composer-entry").get())
        self.view.widget("library-ask").invoke()
        self.update()
        self.assertEqual(self.view.widget("composer-entry").get(), "A follow-up")
        self.view.widget("toggle-compact").invoke()
        self.update()
        self.assertEqual(self.view.tk.winfo_width(), 460)
        self.view.widget("toggle-sidebar").invoke()
        self.update()
        self.assertTrue(self.view.library.frame.winfo_ismapped())
        self.assertFalse(self.view.pane.winfo_ismapped())
        self.view.widget("library-back").invoke()
        self.update()
        self.assertEqual(self.view.widget("composer-entry").get(), "A follow-up")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_note_dictation_appends_to_edits_and_saves_only_on_finish(self):
        self.w.begin_capture("notes")
        self.w.append_dictation("One.")
        self.view.widget("capture-input").insert("end", " Typed.")
        self.w.append_dictation("Two.")
        self.assertEqual(self.view.capture_input(), "One. Typed. Two.")
        self.assertFalse(self.store.list())
        self.w.finish_note_dictation()
        self.w.end_capture()
        self.assertEqual(self.w.current_note.text, "One. Typed. Two.")
        self.assertFalse(self.w.current.choose_style)
        self.w.begin_capture("notes")
        self.w.append_dictation("Cancelled.")
        self.w.end_capture()
        self.assertEqual(len(self.store.list()), 1)

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_recording_preview_keeps_old_note_and_finishes_without_empty_note(self):
        self.w.open_refine_note("Original")
        self.w.begin_capture("notes")
        self.update()
        self.assertIsNone(self.view.widget("note-editor"))
        self.assertTrue(self.view.widget("capture-status").winfo_ismapped())
        self.w.landing.stop_notes = mock.Mock()
        self.view.widget("capture-stop").invoke()
        self.w.landing.stop_notes.assert_called_once()
        self.w.finishing_capture()
        self.update()
        self.assertIsNone(self.view.widget("capture-stop"))
        self.assertIn("Finishing", self.view.widget("capture-status").cget("text"))
        self.w.end_capture()
        self.update()
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(self.view.widget("note-editor").get("1.0", "end-1c"), "Original")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_each_pause_updates_the_input_without_submitting_or_repeating(self):
        from flow.session import Draft
        self.s.draft = Draft()
        for mode in ("notes", "ask"):
            with self.subTest(mode=mode):
                self.w.begin_capture(mode)
                self.update()
                def field():
                    return self.view.widget("capture-input" if mode == "notes" else "composer-entry")

                def value():
                    return field().get("1.0", "end-1c") if mode == "notes" else field().get()

                self.assertIsNotNone(field())
                if mode == "ask":
                    self.view._edit_entry()
                field().insert("end", "Typed")
                self.w.update_capture("First phrase.")
                self.assertEqual(value(), "Typed First phrase.")
                self.w.update_capture("First phrase.")
                self.assertEqual(value(), "Typed First phrase.")
                field().insert("end", " More")
                self.w.toggle_compact()
                self.update()
                self.w.update_capture("First phrase. Second phrase.")
                self.assertEqual(value(), "Typed First phrase. More Second phrase.")
                self.assertFalse(self.store.list())
                self.s.ask.assert_not_called()
                self.w.finishing_capture()
                self.update()
                self.s.draft.set("First phrase. Second phrase. Last.")
                self.w.commit_capture()
                self.assertEqual(self.s.draft.text, "Typed First phrase. More Second phrase. Last.")
                self.s.draft.clear()
                self.w.end_capture()
                self.update()

    @unittest.skipUnless(sys.platform == "win32", "Windows capture opens without activation")
    def test_windows_capture_waits_for_a_click_to_focus_and_keeps_live_hidden(self):
        self.live_controller()
        for mode, field in (("notes", "capture-input"), ("ask", "composer-entry")):
            with self.subTest(mode=mode):
                self.w.begin_capture(mode)
                self.update()
                self.assertFalse(self.w.activated)
                self.assertTrue(self.view.no_activate)
                self.assertIsNone(self.view.widget("live-toggle"))
                self.assertIsNotNone(self.view.widget("toggle-compact"))
                self.view.widget(field).event_generate("<ButtonPress-1>", x=4, y=4)
                self.update()
                self.assertTrue(self.w.activated)
                self.assertFalse(self.view.no_activate)
                self.w.preview_dictation("First")
                self.w.append_dictation("Final")
                self.assertEqual(self.view.capture_input(), "Final")
                self.w.end_capture()
        self.s.ask.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "Mac capture takes focus")
    def test_live_capture_focus_corrections_and_typed_suffix(self):
        def wait_focus(key_name):
            deadline = time.monotonic() + 0.3
            while time.monotonic() < deadline:
                self.view.tk.after(25, self.view.tk.quit)
                self.view.tk.mainloop()
                if self.view.tk.focus_get() is self.view.widget(key_name):
                    return
            self.assertIs(self.view.tk.focus_get(), self.view.widget(key_name))

        for mode, key in (("notes", "capture-input"), ("ask", "composer-entry")):
            self.w.begin_capture(mode)
            self.update()
            wait_focus(key)
            field = self.view.widget(key)
            self.view.refresh()
            self.update()
            field = self.view.widget(key)
            self.assertIs(self.view.tk.focus_get(), field)
            self.w.preview_dictation("On Tuesday")
            self.assertEqual(self.view.capture_input(), "On Tuesday")
            field.insert("end", " Typed")
            self.w.preview_dictation("On Tuesday morning")
            self.w.append_dictation("On Thursday morning.")
            self.assertEqual(self.view.capture_input(), "On Thursday morning. Typed")
            self.w.preview_dictation("Noise")
            self.w.preview_dictation("")
            self.assertEqual(self.view.capture_input(), "On Thursday morning. Typed")
            self.w.finishing_capture()
            if mode == "notes":
                self.w.finish_note_dictation()
            self.w.end_capture()
            self.update()
            target = "note-editor" if mode == "notes" else key
            wait_focus(target)
        self.s.ask.assert_not_called()

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_expanded_typing_survives_a_prediction_change(self):
        from flow.home.editor import editor_action
        self.s.home = SimpleNamespace(flow_window=self.w, open=mock.Mock(return_value=""))
        self.w.compact = True
        self.w.begin_capture("ask")
        self.w.preview_dictation("Tuesday")
        self.w.toggle_compact()
        before = editor_action(self.w, {})
        self.w.preview_dictation("Thursday")
        after = editor_action(self.w, dict(before, action="edit", base="Tuesday", value="Tuesday at noon"))
        self.assertEqual(after["text"], "Thursday at noon")
        self.w.append_dictation("Thursday morning")
        self.assertEqual(self.view.capture_input(), "Thursday morning at noon")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_ask_capture_corrections_replace_the_spoken_tail(self):
        self.w.open("conversation")
        self.view._edit_entry()
        self.view.widget("composer-entry").insert(0, "Before")
        self.w.begin_capture("ask")
        self.w.update_capture("Tuesday")
        self.w.update_capture("Thursday")
        self.assertEqual(self.view.widget("composer-entry").get(), "Before Thursday")
        self.w.end_capture()
        self.update()
        self.assertEqual(self.view.widget("composer-entry").get(), "Before")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_recorded_question_is_editable_until_send_is_clicked(self):
        self.w.compact = True
        self.w.begin_capture("ask")
        self.update()
        self.assertEqual(int(self.view.widget("composer-entry")["height"]), 4)
        self.w.append_dictation("First.")
        self.view.widget("composer-entry").insert("end", " Typed.")
        self.w.append_dictation("Next.")
        self.w.end_capture()
        self.update()
        field = self.view.widget("composer-entry")
        self.assertEqual(field.get(), "First. Typed. Next.")
        field.focus_force()
        self.update()
        field.icursor("end")
        field.event_generate("<Return>")
        self.update()
        self.assertEqual(field.get(), "First. Typed. Next.\n")
        self.view._ask_question("Suggestion")
        self.s.ask.assert_not_called()
        self.s.ask.return_value = ""
        self.view.widget("composer-send").invoke()
        self.s.ask.assert_called_once_with("First. Typed. Next.\nSuggestion")
        self.assertEqual(self.view.capture_input(), "")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_expand_chat_keeps_recording_and_wrapped_draft(self):
        from flow.home.editor import editor_action
        self.s.home = SimpleNamespace(flow_window=self.w, open=mock.Mock(return_value=""))
        self.w.compact = True
        self.w.begin_capture("ask")
        phrase = "Continue composing the question. " * 24
        self.w.update_capture(phrase.strip())
        self.update()
        entry = self.view.widget("composer-entry")
        self.assertEqual(int(entry["height"]), 9)
        self.w.toggle_compact()
        self.update()
        self.s.home.open.assert_called_once_with("ask", section="editor")
        self.assertFalse(self.view.tk.winfo_ismapped())
        state = editor_action(self.w, {})
        self.assertEqual(state["text"], phrase.strip())
        self.w.update_capture(phrase + "Next thought.")
        self.assertEqual(editor_action(self.w, {})["text"], phrase + "Next thought.")
        editor_action(self.w, dict(state, action="compact"))
        self.update()
        self.assertTrue(self.view.tk.winfo_ismapped())
        self.assertEqual(self.w.capture_mode, "ask")
        self.assertEqual(self.view.capture_input(), phrase + "Next thought.")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_expand_note_edits_same_document_and_rejects_stale_write(self):
        from flow.home.editor import editor_action
        self.s.home = SimpleNamespace(flow_window=self.w, open=mock.Mock(return_value=""))
        self.w.open_refine_note("Original")
        self.w.compact = True
        self.w.toggle_compact()
        self.update()
        self.s.home.open.assert_called_once_with("notes", section="editor")
        self.assertFalse(self.view.tk.winfo_ismapped())
        state = editor_action(self.w, {})
        edit = dict(state, action="edit", base="Original", value="Revised")
        self.assertEqual(editor_action(self.w, edit)["text"], "Revised")
        with self.assertRaises(ValueError):
            editor_action(self.w, dict(edit, value="Stale"))
        editor_action(self.w, dict(state, action="compact"))
        self.assertEqual(self.w.current_note.text, "Revised")
        self.assertTrue(self.w.activated)
        self.view.tk.after(80, self.view.tk.quit)
        self.view.tk.mainloop()
        self.assertIs(self.view.tk.focus_get(), self.view.widget("note-editor"))

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_capture_banner_preserves_mic_until_hold_release(self):
        def start():
            self.w.landing.ask_recording = True
            self.w.begin_capture("ask")

        self.w.landing.ask_recording = False
        self.w.landing.start_ask = start
        self.w.landing.stop_ask = mock.Mock()
        self.w.open("conversation")
        self.update()
        mic = self.view.widget("composer-mic")
        mic.event_generate("<ButtonPress-1>", x=10, y=10)
        self.update()
        self.assertTrue(self.view.widget("capture-status").winfo_ismapped())
        self.assertTrue(mic.winfo_exists())
        mic.pressed_at -= 1
        mic.event_generate("<ButtonRelease-1>", x=10, y=10)
        self.w.landing.stop_ask.assert_called_once()

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_capture_blocks_typed_and_suggested_questions_without_losing_text(self):
        self.w.begin_capture("ask")
        self.update()
        self.view._edit_entry()
        self.view.widget("composer-entry").insert(0, "Keep my draft")
        self.view._composer_changed()
        with mock.patch.object(self.w, "ask", return_value="") as ask:
            for submit in (lambda: self.view._ask_entry(""), lambda: self.view._ask_question("Suggestion")):
                self.assertEqual(submit(), "Finish recording first")
                self.assertIn("Finish recording first", self.view.widget("capture-status").cget("text"))
                self.assertEqual(self.view.widget("composer-entry").get(), "Keep my draft")
                self.assertEqual(self.w.composer_text, "Keep my draft")
            ask.assert_not_called()
        self.w.end_capture()
        self.update()
        self.assertEqual(self.view.widget("composer-entry").get(), "Keep my draft")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_notes_shortcut_resumes_and_hides_without_losing_editor_or_target(self):
        note = self.w.new_note("Draft", target=41, target_app="Mail")
        self.w.open_notes_shortcut()
        self.assertTrue(self.w.compact)
        self.update()
        editor = self.view.widget("note-editor")
        editor.focus_force()
        self.update()
        self.assertTrue(self.w.activated)
        editor.insert("end", " continued")
        editor.edit_separator()
        self.view.flush_note()
        self.update()
        self.assertEqual(self.store.get(note.id).text, "Draft continued")
        self.assertIs(self.view.widget("note-editor"), editor)
        editor.edit_undo()
        self.assertEqual(editor.get("1.0", "end-1c"), "Draft")
        self.w.open_notes_shortcut()
        self.assertFalse(self.w.visible)
        self.w.open_notes_shortcut()
        self.update()
        self.assertTrue(self.w.visible)
        self.assertEqual(self.w.current.id, note.id)
        self.assertEqual(self.w.current.target, 41)
        self.assertEqual(self.store.get(note.id).text, "Draft")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_compact_inline_formatting_survives_reopen(self):
        self.w.compact = True
        note = self.w.new_note("Tomorrow before lunch")
        self.w.open_notes_shortcut()
        self.update()
        widget = self.view.widget
        editor = widget("note-editor")
        widget("note-format").invoke()
        for start, end, tag in ((0, 8, "italic"), (16, 21, "underline")):
            editor.tag_remove("sel", "1.0", "end")
            editor.tag_add("sel", f"1.{start}", f"1.{end}")
            widget("format-" + tag).invoke()
        self.view.flush_note()
        expected = "*Tomorrow* before <u>lunch</u>"
        self.assertEqual(self.store.get(note.id).text, expected)
        self.w.open_note(note.id)
        self.update()
        self.assertEqual(self.view.note_markdown(), expected)
        self.assertIn("italic", widget("note-editor").tag_names("1.0"))
        self.assertIn("underline", widget("note-editor").tag_names("1.16"))

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_compact_checklist_roundtrip(self):
        self.w.compact = True
        note = self.w.new_note("Orbit\nConfirm room")
        self.w.open_notes_shortcut()
        self.update()
        widget = self.view.widget
        editor = widget("note-editor")
        widget("note-format").invoke()
        self.update()
        self.assertTrue(widget("format-task").winfo_ismapped())
        widget("format-task").invoke()
        self.update()
        self.view.flush_note()
        self.assertEqual(self.store.get(note.id).text, "Orbit\n- [ ] Confirm room")
        self.assertEqual(widget("note-words").cget("text"), "3 words")
        x, y, width, height = editor.bbox("2.0")
        editor.event_generate("<Motion>", x=x+1, y=y+1)
        self.update()
        editor.event_generate("<Button-1>", x=x+1, y=y+1)
        self.update()
        self.view.flush_note()
        self.assertEqual(self.store.get(note.id).text, "Orbit\n- [x] Confirm room")
        self.w.open_note(note.id)
        self.update()
        self.assertIn("completed", widget("note-editor").tag_names("2.3"))

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_compact_transform_suggestions_follow_selection_and_result(self):
        self.s.home = SimpleNamespace(api=mock.Mock())
        api = self.s.home.api
        api.preview_transform.return_value = {"text":"Hello team,"}
        self.w.compact = True
        note = self.w.new_note("Hi team, please check the plan.\n- Confirm room\n- Buy milk")
        self.w.open_notes_shortcut()
        self.update()
        widget = self.view.widget
        editor = widget("note-editor")
        widget("note-transforms").invoke()
        self.update()
        self.assertTrue(widget("transform-professional").winfo_ismapped())
        editor.tag_add("sel", "2.0", "3.end")
        self.update()
        self.assertTrue(widget("transform-checklist").winfo_ismapped())
        editor.tag_remove("sel", "1.0", "end")
        editor.tag_add("sel", "1.0", "1.8")
        self.update()
        api.preview_transform.assert_not_called()
        widget("transform-professional").invoke()
        self.view.tk.after(200, self.view.tk.quit)
        self.view.tk.mainloop()
        self.assertEqual(api.preview_transform.call_args.args[0]["text"], "Hi team,")
        self.assertEqual(editor.get(*editor.tag_ranges("sel")), "Hello team,")
        self.assertTrue(widget("transform-friendly").winfo_ismapped())
        self.assertEqual(self.store.get(note.id).text, note.text.replace("Hi team,", "Hello team,"))

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_compact_custom_instruction_keeps_selection(self):
        self.s.home = SimpleNamespace(api=mock.Mock())
        api = self.s.home.api
        api.preview_transform.return_value = {"text":"Friday"}
        self.w.compact = True
        note = self.w.new_note("Confirm room by Thursday please")
        self.w.open_notes_shortcut()
        self.update()
        widget = self.view.widget
        editor = widget("note-editor")
        editor.tag_add("sel", "1.16", "1.24")
        widget("note-transforms").invoke()
        self.update()
        widget("transform-refresh").invoke()
        self.update()
        self.assertTrue(widget("transform-professional").winfo_ismapped())
        prompt = widget("transform-instructions")
        prompt.focus_set()
        prompt.insert(0, "Move it one day later")
        self.update()
        widget("transform-submit").invoke()
        prompt.delete(0, "end")
        prompt.insert(0, "Next instruction")
        self.view.tk.after(190, self.view.tk.quit)
        self.view.tk.mainloop()
        request = api.preview_transform.call_args.args[0]
        self.assertEqual(request["instructions"], "Move it one day later")
        self.assertEqual(prompt.get(), "Next instruction")
        self.assertEqual(request["text"], "Thursday")
        self.assertEqual(self.store.get(note.id).text, "Confirm room by Friday please")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_compact_transform_whole_or_selection_guard(self):
        self.s.home = SimpleNamespace(api=mock.Mock())
        api = self.s.home.api
        api.preview_transform.return_value = {"text": "updated"}
        self.w.compact = True
        note = self.w.new_note("First original last")
        self.w.open_notes_shortcut()
        self.update()
        widget = self.view.widget
        editor = widget("note-editor")
        editor.tag_add("sel", "1.6", "1.14")
        widget("note-transforms").invoke()
        self.update()
        self.assertTrue(widget("transform-polish").winfo_ismapped())
        widget("transform-polish").invoke()
        self.view.tk.after(180, self.view.tk.quit)
        self.view.tk.mainloop()
        self.assertEqual(api.preview_transform.call_args.args[0]["text"], "original")
        self.assertEqual(self.store.get(note.id).text, "First updated last")
        editor.tag_remove("sel", "1.0", "end")
        widget("transform-concise").invoke()
        editor.insert("end", " newer")
        self.view.tk.after(180, self.view.tk.quit)
        self.view.tk.mainloop()
        self.view.flush_note()
        self.assertEqual(self.store.get(note.id).text, "First updated last newer")
        widget("transform-list").invoke()
        self.view.tk.after(180, self.view.tk.quit)
        self.view.tk.mainloop()
        self.assertEqual(self.store.get(note.id).text, "updated")
        self.assertEqual(self.store.get(note.id).versions[-2].text, "First updated last newer")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_compact_workspace_switch_transfers_unsent_question(self):
        self.w.compact = True
        self.s.workspace = None
        def switch(path):
            self.s.workspace = path
            self.s.conversation = "second"
            self.s.exchanges = []
            return True
        self.s.set_workspace = switch
        self.w.open("conversations")
        self.update()
        self.view.set_capture_input("Draft question")
        self.assertIsNotNone(self.view.widget("workspace"))
        with mock.patch("tkinter.messagebox.askokcancel", return_value=False):
            self.view._change_workspace(self.w.current, "", self.tmp.name)
        self.assertIsNone(self.s.workspace)
        self.assertEqual(self.w.current.id, "conv-live")
        self.assertEqual(self.view.capture_input(), "Draft question")
        with mock.patch("tkinter.messagebox.askokcancel", return_value=True):
            self.view._change_workspace(self.w.current, "", self.tmp.name)
        self.update()
        self.assertEqual(self.w.current.id, "second")
        self.assertEqual(self.view.capture_input(), "Draft question")
        self.assertNotIn(("conversation", "conv-live"), self.w.composer_drafts)

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_compact_sidebar_keeps_note_and_ask_draft(self):
        self.w.compact = True
        first = self.w.new_note("First")
        self.w.open_notes_shortcut()
        self.view.widget("new-library-item").invoke()
        self.update()
        second = self.w.current
        self.view.widget("note-editor").insert("end", "Second")
        self.view._edit_entry()
        self.view.widget("composer-entry").insert(0, "Ask about second")
        self.assertIsNone(self.view.widget("close-note-tab"))
        self.w.select_library_item(first.id)
        self.update()
        self.assertEqual(self.w.current.id, first.id)
        self.assertIsNone(self.view.widget("note-tab-" + second.id))
        self.assertEqual(self.store.get(second.id).text, "Second")
        self.w.open_note(second.id)
        self.update()
        self.assertIsNone(self.view.widget("note-tab-" + second.id))
        self.assertEqual(self.view.widget("composer-entry").get(), "Ask about second")

    def test_compact_tools_keep_history_above_the_footer(self):
        self.w.compact = True
        self.w.new_note("One")
        self.w.open_notes_shortcut()
        self.w.type_note("Two")
        self.update()
        widget = self.view.widget
        editor = widget("note-editor")
        for name in ("note-search", "new-library-item", "note-refine", "note-insert"):
            action = widget(name)
            self.assertTrue(action.winfo_ismapped())
            self.assertLess(action.winfo_rootx(), editor.winfo_rootx())
        for name in ("note-copy", "note-delete", "note-versions"):
            action = widget(name)
            self.assertTrue(action.winfo_ismapped())
            self.assertGreaterEqual(action.winfo_rooty(), editor.winfo_rooty() + editor.winfo_height())
        widget("note-refine").invoke()
        self.update()
        choices = [button for key, button in self.view.widgets.items() if key.startswith("style-")]
        self.assertTrue(choices)
        for button in choices:
            self.assertEqual(button.winfo_width(), button.winfo_reqwidth())
        widget("note-versions").invoke()
        self.update()
        history = widget("versions-popover")
        self.assertGreater(history.winfo_rooty(), self.view.tk.winfo_rooty())
        self.assertLessEqual(history.winfo_rooty() + history.winfo_height(), widget("note-versions").winfo_rooty())

    def test_note_sidebar_find_and_return_from_compact_search(self):
        self.w.compact = True
        first = self.w.new_note("One")
        self.w.open_notes_shortcut()
        self.view.widget("new-library-item").invoke()
        self.update()
        self.view.widget("note-editor").insert("end", "Two")
        self.w.select_library_item(first.id)
        self.update()
        self.assertEqual(self.w.current_note.text, "One")
        self.view.widget("note-search").invoke()
        self.update()
        self.assertIs(self.view.tk.focus_get(), self.view.widget("library-search"))
        self.view.widget("library-search").insert(0, "Two")
        self.update()
        self.view.widget("library-search").event_generate("<Return>")
        self.update()
        self.assertEqual(self.w.current_note.text, "Two")
        self.assertIs(self.view.tk.focus_get(), self.view.widget("note-editor"))

    def test_sidebar_search_keeps_focus_in_compact_and_expanded_library(self):
        self.w.compact = False
        self.w.open_refine_note("Draft")
        self.w.activate()
        self.update()
        self.view.widget("note-editor").focus_force()
        self.update()
        self.assertIs(self.view.tk.focus_get(), self.view.widget("note-editor"))
        for compact in (False, True):
            if compact:
                self.w.toggle_compact()
                self.w.toggle_sidebar()
                self.update()
            self.view.widget("library-search").focus_force()
            self.update()
            self.assertIs(self.view.tk.focus_get(), self.view.widget("library-search"))

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "Desktop library")
    def test_a_newly_selected_note_does_not_inherit_previous_scroll_and_caret(self):
        lines = "\n".join(f"Line {i}" for i in range(180))
        first = self.store.create("First\n" + lines)
        second = self.store.create("Second\n" + lines)
        self.w.open("notes", second.id)
        self.w.activate()
        self.update()
        editor = self.view.widget("note-editor")
        editor.focus_force()
        editor.mark_set("insert", "90.0")
        editor.yview_moveto(.6)
        self.update()
        self.assertGreater(editor.yview()[0], .5)
        self.w.select_library_item(first.id)
        self.update()
        current = self.view.widget("note-editor")
        self.assertEqual(current.yview()[0], 0)
        self.assertNotEqual(current.index("insert"), "90.0")

    def test_text_scale_200_changes_real_font_metrics_without_changing_window_width(self):
        self.w.new_note("Readable at twice the size")
        self.w.open("notes")
        self.update()
        width = self.view.tk.winfo_width()
        before = self.view.widget("note-title").cget("font")
        self.view.set_text_scale(2.0)
        self.update()
        after = self.view.widget("note-title").cget("font")
        self.assertNotEqual(before, after)
        self.assertEqual(self.view.text_scale, 2.0)
        self.assertEqual(self.view.tk.winfo_width(), width)
        self.assertGreater(self.view.widget("note-editor").winfo_reqheight(), 24)

    def test_non_activating_actions_never_steal_focus_and_insert_note_single_rebuild(self):
        self.s.exchanges = [make_entry(ASKED, "Q"), make_entry(ANSWERED, "Use this")]
        self.s.reply = "Use this"
        self.w.open("conversation")
        self.update()
        self.assertFalse(self.w.activated)
        with mock.patch.object(self.w, "activate") as act:
            self.view.widget("use-as-prompt").invoke()
            act.assert_not_called()
        self.assertFalse(self.w.activated)
        self.assertIsNone(self.view._focus_after)

        self.w.new_note("Send me")
        self.w.open("notes")
        self.update()
        self.w.activated = False
        with mock.patch.object(self.w, "activate") as act, \
                mock.patch.object(self.w, "_sync", wraps=self.w._sync) as sync, \
                mock.patch.object(self.view, "refresh", wraps=self.view.refresh) as extra_refresh:
            self.view.widget("note-insert").invoke()
            act.assert_not_called()
            self.assertEqual(sync.call_count, 1)
            self.assertEqual(extra_refresh.call_count, 0)
        self.assertFalse(self.w.activated)
        self.assertIsNone(self.view._focus_after)

    def test_markdown_headings_code_lang_overlapping_spans_and_note_tools_transforms(self):
        source = ("## Heading two\n### Heading three\n\n"
                  "```python\nx = 1\n```\n\n"
                  "**<u>both</u> bold**")
        note = self.w.new_note(source)
        self.w.open("notes", note.id)
        self.update()
        self.assertEqual(self.view.note_markdown(), source)

        # Preserve non-conflicting inline tags (bold + underline) via NoteTools.
        self.s.home = SimpleNamespace(api=mock.Mock())
        self.w.compact = True
        self.w.open_notes_shortcut()
        self.update()
        editor = self.view.widget("note-editor")
        editor.replace("1.0", "end", "Hello world")
        editor.tag_remove("sel", "1.0", "end")
        editor.tag_add("sel", "1.0", "1.8")
        self.view.widget("format-bold").invoke()
        editor.tag_remove("sel", "1.0", "end")
        editor.tag_add("sel", "1.4", "1.11")
        self.view.widget("format-underline").invoke()
        self.assertIn("bold", editor.tag_names("1.5"))
        self.assertIn("underline", editor.tag_names("1.5"))
        self.view.flush_note()
        self.assertEqual(self.store.get(note.id).text, "**Hell<u>o wo</u>**<u>rld</u>")

        # Selection replace renders Markdown and custom label is truncated to <= 80 chars.
        self.s.home.api.preview_transform.return_value = {"text": "- [ ] Item one\n- [ ] Item two"}
        editor.tag_remove("sel", "1.0", "end")
        editor.tag_add("sel", "1.0", "1.end")
        self.view.widget("note-transforms").invoke()
        self.update()
        tools = editor._flow_note_tools
        long_name = "Very " * 20 + "Long Transform Name"
        tools.transform({"name": long_name, "instructions": "Checklist", "rules": []}, "checklist")
        self.view.tk.after(180, self.view.tk.quit)
        self.view.tk.mainloop()
        self.assertIn("☐ Item one", editor.get("1.0", "end-1c"))
        self.assertEqual(self.store.get(note.id).text, "- [ ] Item one\n- [ ] Item two")

        editor.tag_remove("sel", "1.0", "end")
        self.s.home.api.preview_transform.return_value = {"text": "Final body"}
        tools.transform({"name": long_name, "instructions": "Rewrite", "rules": []})
        self.view.tk.after(180, self.view.tk.quit)
        self.view.tk.mainloop()
        latest_label = self.store.get(note.id).versions[-1].label
        self.assertLessEqual(len(latest_label), 80)
        self.assertEqual(self.store.get(note.id).text, "Final body")

    def test_notice_bar_flush_error_dictation_undo_and_destroy_cancels_afters(self):
        self.w.new_note("Initial")
        self.w.open("notes")
        self.update()
        self.w.notice = "Something needs attention"
        self.view.refresh()
        self.update()
        self.assertEqual(self.view.widget("notice-text").cget("text"), "Something needs attention")
        self.view.widget("notice-dismiss").invoke()
        self.update()
        self.assertEqual(self.w.notice, "")
        self.assertIsNone(self.view.widget("notice-text"))

        # Dictated flush preserves _editor widget identity and undo stack.
        editor = self.view.widget("note-editor")
        editor.focus_force()
        self.update()
        self.assertTrue(self.view.insert_dictation("spoken"))
        self.assertIs(self.view.widget("note-editor"), editor)
        editor.edit_undo()
        self.assertEqual(editor.get("1.0", "end-1c"), "Initial")

        # Save failure sets Save failed status instead of leaving Saving…
        editor.insert("end", " broken")
        editor.edit_modified(True)
        with mock.patch.object(self.w, "type_note", side_effect=OSError("disk full")):
            self.view._flush_editor()
        if self.view.widget("note-saved") is not None:
            self.assertEqual(self.view.widget("note-saved").cget("text"), "Save failed")
        self.assertIn("disk full", self.w.notice)

        # Destroy cancels all tracked after handles.
        self.view._restore_focus_after = self.view.tk.after(5000, lambda: None)
        self.view._plan_after = self.view.tk.after_idle(lambda: None)
        self.view.tk.destroy()
        self.assertIsNone(self.view._tick_after)
        self.assertIsNone(self.view._restore_focus_after)
        self.assertIsNone(self.view._plan_after)

    def test_streaming_partial_updates_in_place_without_rebuilding_tree_or_library(self):
        self.s.exchanges = [make_entry(ASKED, "Explain")]
        self.w.open("conversation")
        self.update()
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="First chunk")]
        self.w.pump_events()
        self.update()
        stream_widget = self.view.transcript.streaming_widget
        self.assertIsNotNone(stream_widget)
        lib_mock = mock.Mock()
        if self.view.library is not None:
            self.enterContext(mock.patch.object(self.view.library, "refresh", lib_mock))
        self.s.events.return_value = [SimpleNamespace(kind="window_partial", text="First chunk second chunk")]
        self.w.pump_events()
        self.update()
        self.assertIs(self.view.transcript.streaming_widget, stream_widget)
        self.assertIn("First chunk second chunk", stream_widget.get("1.0", "end-1c"))
        lib_mock.assert_not_called()

    def test_in_home_skips_tk_rebuild_and_versions_popover_pages_large_history(self):
        self.w.new_note("v0")
        for i in range(1, 36):
            self.store.update(self.w.current.id, f"v{i}", "You said")
        self.w.compact = False
        self.w.open("notes")
        self.w.show_versions()
        self.update()
        pop = self.view.widget("versions-popover")
        # Initial batch caps at 30 rows + 1 "Show older versions" button.
        inner_children = pop.winfo_children()[0].winfo_children()[0].winfo_children()[0].winfo_children()
        # More cleanly: check count of version rows via canvas inner frame.
        frames = [w for w in self.view.widget("version-current").master.master.winfo_children()
                  if isinstance(w, tk.Frame)]
        self.assertEqual(len(frames), 30)
        self.w.show_versions()

        self.w.in_home = True
        with mock.patch.object(self.view, "_show_note") as show_note:
            self.w.type_note("Edited in Home")
            show_note.assert_not_called()


def _real_tk_in_subprocess(method):
    @functools.wraps(method)
    def run(self):
        if _CHILD:
            return method(self)
        env = os.environ.copy()
        env["FLOW_WINDOW_TK_CHILD"] = "1"
        root = str(Path(__file__).resolve().parent.parent)
        env["PYTHONPATH"] = os.pathsep.join((root, str(Path(__file__).parent, ), env.get("PYTHONPATH", "")))
        result = subprocess.run(
            [sys.executable, "-m", "unittest", f"test_flow_window_tk.RealTkFlowWindowTest.{method.__name__}"],
            cwd=Path(__file__).parent, env=env, capture_output=True, text=True, timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
    return run


for _name in tuple(vars(RealTkFlowWindowTest)):
    if _name.startswith("test_"):
        setattr(RealTkFlowWindowTest, _name, _real_tk_in_subprocess(vars(RealTkFlowWindowTest)[_name]))


if __name__ == "__main__":
    unittest.main()


class ClipboardDelegationTest(unittest.TestCase):
    def test_flow_window_copy_routes_through_ui_copy_to_clipboard(self):
        from flow import flow_window_tk

        view = flow_window_tk.TkFlowWindow.__new__(flow_window_tk.TkFlowWindow)
        view.tk = mock.Mock()
        view.window = mock.Mock()
        with mock.patch.object(flow_window_tk, "_copy_to_clipboard", return_value="") as copy:
            view._copy("copied note")
        copy.assert_called_once_with(view.tk, "copied note")
        self.assertEqual(view.window.notice, "Copied")
