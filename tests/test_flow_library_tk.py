"""Exercise the native Mac sidebar in its own Tk process."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from unittest import mock

from flow.flow_notes import NoteStore
from flow.flow_window import FlowWindow, attach_tk
from test_flow_window import Landing, session


@unittest.skipUnless(sys.platform == "darwin", "Mac library only")
class LibrarySidebarTest(unittest.TestCase):
    def test_saved_search_edit_and_navigation(self):
        if __name__ != "__main__":
            root = Path(__file__).resolve().parents[1]
            result = subprocess.run(
                [sys.executable, __file__], cwd=root, env=dict(os.environ, PYTHONPATH=str(root)),
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"No Tk display: {error}")
        self.addCleanup(root.destroy)
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda _, exc, tb: errors.append(exc)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = NoteStore(folder.name)
        older = store.create("Planning\n" + "Discuss product details. " * 8 + "Send the roadmap to Maya")
        current = store.create("Current note")
        window = FlowWindow(session(), store, Landing())
        attach_tk(window, root)
        window.open("notes", current.id)
        root.update()
        widget = window.view.widget
        field = widget("library-search")
        field.event_generate("<Button-1>", x=4, y=4)
        root.update()
        widget("note-editor").insert("end", " revised")
        field.insert(0, "MAYA")
        root.update()

        def labels():
            rows = widget("library-list")
            return [rows.itemcget(item, "text") for item in rows.find_all()
                    if rows.type(item) == "text"]

        self.assertIn("Planning", labels())
        self.assertTrue(any("Maya" in label for label in labels()))
        self.assertNotIn("Current note", labels())
        field.focus_force()
        root.update()
        field.event_generate("<Return>")
        root.update()
        self.assertEqual(window.current.id, older.id)
        self.assertEqual(store.get(current.id).text, "Current note revised")
        window.switch_library("ask")
        root.update()
        self.assertEqual(widget("library-search").get(), "")
        self.assertNotIn("Planning", labels())
        # A draft has no History entry. The new-chat button must not strand it.
        draft_id = window.current.id
        window.view.set_capture_input("A question I haven't sent")
        window.session.new_conversation.side_effect = lambda: setattr(window.session, "conversation", "fresh")
        window.new_library_item()
        root.update()
        self.assertEqual(window.view.capture_input(), "")
        drafts = [row for row in window.library_items() if row["id"] == draft_id]
        self.assertEqual([row["text"] for row in drafts], ["A question I haven't sent"])
        window.select_library_item(draft_id)
        root.update()
        self.assertEqual(window.view.capture_input(), "A question I haven't sent")
        self.assertEqual(window.session.conversation, draft_id)
        self.assertFalse(window.session.exchanges)
        window.session.ask.assert_not_called()
        window.new_library_item()
        root.update()
        window.delete_library_item("conversation", draft_id)
        self.assertNotIn(draft_id, [row["id"] for row in window.library_items()])
        window.switch_library("notes")
        root.update()
        self.assertEqual(widget("library-search").get(), "MAYA")
        widget("library-new").invoke()
        root.update()
        self.assertEqual(widget("library-search").get(), "")
        self.assertEqual(window.current_note.text, "")
        self.assertEqual(len(store.list()), 3)
        window.toggle_compact()
        window.toggle_sidebar()
        root.update()
        self.assertTrue(widget("library-back").winfo_ismapped())
        widget("library-back").invoke()
        root.update()
        self.assertTrue(widget("note-editor").winfo_ismapped())
        self.assertTrue(widget("note-delete").winfo_ismapped())
        with mock.patch("flow.flow_library_tk.messagebox.askyesno", return_value=False) as confirm:
            widget("note-delete").invoke()
            confirm.assert_called_once()
            self.assertEqual(len(store.list()), 3)
        window.toggle_compact()
        root.update()
        widget("library-search").insert(0, "Maya")
        root.update()
        self.assertNotIn("Untitled note", labels())
        window.begin_capture("notes")
        window.open_refine_note("Friday demo", target=22, target_app="Mail")
        window.end_capture()
        root.update()
        self.assertEqual(widget("library-search").get(), "")
        self.assertIn("Friday demo", labels())
        # A long library can scroll all the way to an older note. A click
        # must map from the visible row to the matching saved document.
        for index in range(14):
            store.create(f"Sample {index}")
        window.session.profile.theme = "dark"
        window.open("notes")
        root.update()
        rows = widget("library-list")
        rail = widget("library-scrollbar")
        self.assertTrue(rail.winfo_ismapped())
        self.assertEqual(rail["bg"], window.palette["sheet-sunken"])
        rows.yview_moveto(0)
        root.update()
        rows.event_generate("<MouseWheel>", delta=-1)
        root.update()
        self.assertGreater(rows.yview()[0], 0)
        rows.focus_force()
        root.update()
        rows.event_generate("<Down>")
        root.update()
        self.assertEqual(rows.yview()[0], 0)
        rail.event_generate("<Button-1>", x=5, y=5)
        rail.event_generate("<B1-Motion>", x=5, y=rail.winfo_height() - 1)
        rail.event_generate("<ButtonRelease-1>", x=5, y=rail.winfo_height() - 1)
        root.update()
        self.assertIn("Planning", labels())
        item = next(i for i in rows.find_all() if rows.type(i) == "text" and
                    rows.itemcget(i, "text") == "Planning")
        _, y = rows.coords(item)
        rows.event_generate("<Button-1>", x=24, y=round(y - rows.canvasy(0)))
        root.update()
        self.assertEqual(window.current.id, older.id)
        self.assertIn("Delete", labels())
        library = window.view.library
        index = next(i for i, row in enumerate(library._rows) if row.item["id"] == older.id)
        with mock.patch("flow.flow_library_tk.messagebox.askyesno", side_effect=[False, True]):
            library._delete(index)
            self.assertTrue(older.path.exists())
            widget("note-delete").invoke()
            root.update()
        self.assertFalse(older.path.exists())
        self.assertTrue(current.path.exists())
        self.assertEqual(errors, [])


class TestLibrarySidebarUnit(unittest.TestCase):
    def test_windows_wheel_delta_bisect_hit_hover_fill_and_scaled_delete_hitbox(self):
        from flow.flow_library_tk import LibrarySidebar, _Row

        lib = LibrarySidebar.__new__(LibrarySidebar)
        lib.ask = False
        lib._selected = None
        lib._hovered = -1
        lib._rows = [
            _Row({"id": "a", "title": "A", "text": "", "at": 1}, 0, 172, "", ""),
            _Row({"id": "b", "title": "B", "text": "", "at": 2}, 172, 344, "", ""),
        ]
        lib._row_bottoms = [172, 344]
        lib._bg_items = {0: 10, 1: 11}
        lib.canvas = mock.Mock()
        lib.canvas.winfo_width.return_value = 300
        lib.canvas.canvasy.side_effect = lambda y: y
        lib.view = mock.Mock(text_scale=2.0, palette={"selected": "#eee"})

        # Windows ±120 delta normalizes to 1 unit.
        lib._wheel(mock.Mock(num=0, delta=-120))
        lib.canvas.yview_scroll.assert_called_with(1, "units")
        lib._wheel(mock.Mock(num=0, delta=240))
        lib.canvas.yview_scroll.assert_called_with(-2, "units")

        # bisect _hit
        self.assertEqual(lib._hit(mock.Mock(y=10)), 0)
        self.assertEqual(lib._hit(mock.Mock(y=200)), 1)
        self.assertEqual(lib._hit(mock.Mock(y=400)), -1)

        # Hover updates only row background fill without c.delete("all")
        lib._hover(mock.Mock(type=tk.EventType.Motion, y=200))
        lib.canvas.delete.assert_not_called()
        lib.canvas.itemconfigure.assert_called_with(11, fill="#eee")

        # Scaled delete hit box at text_scale=2.0 (width 66*2=132 -> x >= 168)
        lib._delete = mock.Mock()
        lib._open = mock.Mock()
        lib._click(mock.Mock(x=180, y=65 * 2.0))
        lib._delete.assert_called_once_with(0)
        lib._open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
