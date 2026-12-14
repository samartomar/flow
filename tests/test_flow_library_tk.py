"""Exercise the native Mac sidebar in its own Tk process."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest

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
        older = store.create("Planning\nSend the roadmap to Maya")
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
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
