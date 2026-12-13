"""The Notes index, its persistent store, and native Flow-window routing."""

import tempfile
import unittest
from pathlib import Path

from flow.flow_notes import ASK_LINE, NoteStore, YOU_TYPED
from test_home import Pumped


class TestNotesApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = NoteStore(Path(self.tmp.name) / "notes")
        self.pumped = Pumped(self)
        self.pumped.home.note_store = self.store

    def test_index_reads_real_notes_with_history_off_without_changing_content(self):
        self.pumped.profile.history = "off"
        original = [
            "# Audit logging prompt\n\nAdd audit logging to every write path.",
            "# Standup\n\nDone: retry moved into the scheduler.",
            "# Release note, 0.9\n\nFlow now hears 25 languages.",
            "# Kept: retry in the scheduler\n\nPut it in the scheduler.",
        ]
        notes = [self.store.create(text, ASK_LINE if i == 3 else YOU_TYPED)
                 for i, text in enumerate(original)]

        status, payload = self.pumped.call("GET", "/api/notes")

        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 4)
        self.assertEqual([row["title"] for row in payload["notes"]], [
            "Audit logging prompt", "Standup", "Release note, 0.9",
            "Kept: retry in the scheduler",
        ])
        self.assertEqual(payload["notes"][0]["id"], notes[0].id)
        self.assertEqual(payload["notes"][0]["excerpt"],
                         "Add audit logging to every write path.")
        self.assertEqual(payload["notes"][3]["label"], "From Ask")
        self.assertEqual([NoteStore(self.store.folder).get(note.id).text
                          for note in notes], original)


if __name__ == "__main__":
    unittest.main()
