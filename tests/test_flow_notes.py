"""The Flow window's portable Markdown notes and their labelled versions."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow.flow_notes import (  # noqa: E402
    ASK_LINE, REFINE_PROMPT, NoteStore, YOU_SAID, YOU_TYPED,
)
from flow.history import History  # noqa: E402


class TestMarkdownNotes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = NoteStore(Path(self.tmp.name))

    def test_creating_a_note_writes_markdown_and_its_first_labelled_version(self):
        note = self.store.create("# Release plan\n\n- Test the rollback\n", YOU_SAID)

        self.assertEqual(note.title, "Release plan")
        self.assertEqual(note.path.read_text(encoding="utf-8"),
                         "# Release plan\n\n- Test the rollback\n")
        self.assertEqual(note.path.parent, Path(self.tmp.name))
        self.assertEqual(note.path.suffix, ".md")
        sidecar = note.path.with_suffix(".versions.json")
        versions = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["label"], "You said")
        self.assertEqual(versions[0]["text"], note.text)
        self.assertIsInstance(versions[0]["at"], float)

    def test_typing_adds_a_version_and_restart_reads_the_note_back(self):
        note = self.store.create("First words", YOU_SAID)
        changed = self.store.update(note.id, "First words, typed further", YOU_TYPED)

        reopened = NoteStore(Path(self.tmp.name)).get(note.id)
        self.assertEqual(reopened.text, "First words, typed further")
        self.assertEqual([v.label for v in reopened.versions],
                         ["You said", "You typed"])
        self.assertEqual(changed.versions[-1].id, reopened.versions[-1].id)

    def test_restore_replaces_the_markdown_and_keeps_the_whole_version_trail(self):
        note = self.store.create("You said this", YOU_SAID)
        note = self.store.update(note.id, "A prompt", REFINE_PROMPT)
        note = self.store.update(note.id, "A prompt\nAsk's line", ASK_LINE)
        wanted = note.versions[0]

        restored = self.store.restore(note.id, wanted.id)

        self.assertEqual(restored.text, "You said this")
        self.assertEqual(restored.path.read_text(encoding="utf-8"), wanted.text)
        self.assertEqual(len(restored.versions), 4)
        self.assertEqual(restored.versions[-1].label, YOU_SAID)
        self.assertEqual(restored.versions[-1].restored_from, wanted.id)
        self.assertEqual([v.text for v in restored.versions[:3]],
                         [v.text for v in note.versions])

    def test_turning_history_off_does_not_delete_explicit_notes(self):
        note = self.store.create("This writing is deliberate", YOU_TYPED)
        profile = SimpleNamespace(history="off", history_days=30)
        history = History(Path(self.tmp.name) / "history.jsonl", profile)

        self.assertFalse(history.keeping)
        self.assertTrue(note.path.is_file())
        self.assertEqual(NoteStore(Path(self.tmp.name)).get(note.id).text,
                         "This writing is deliberate")
        self.assertEqual(list(Path(self.tmp.name).glob(".*.tmp*")), [])


if __name__ == "__main__":
    unittest.main()
