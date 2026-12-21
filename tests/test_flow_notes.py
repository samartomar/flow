"""The Flow window's portable Markdown notes and their labelled versions."""

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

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

    def test_list_ignores_non_hex_markdown_files(self):
        note = self.store.create("Valid note")
        (Path(self.tmp.name) / "README.md").write_text("# Readme", encoding="utf-8")
        (Path(self.tmp.name) / "not-hex-name.md").write_text("Other", encoding="utf-8")
        notes = self.store.list()
        self.assertEqual([n.id for n in notes], [note.id])

    def test_non_list_and_corrupt_sidecar_is_backed_up_and_markdown_preserved(self):
        note = self.store.create("Important text")
        sidecar = note.path.with_suffix(".versions.json")
        sidecar.write_text('{"not": "a list"}', encoding="utf-8")
        loaded = self.store.get(note.id)
        self.assertEqual(loaded.text, "Important text")
        self.assertFalse(sidecar.exists())
        backups = list(Path(self.tmp.name).glob(f"{note.id}.versions.json.corrupt*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), '{"not": "a list"}')

    def test_write_writes_md_before_versions_and_delete_unlinks_md_first(self):
        order = []
        note = self.store.create("Initial")
        orig_replace = os.replace
        with mock.patch("flow.flow_notes.os.replace", side_effect=lambda src, dst: (
            order.append(Path(dst).suffix), orig_replace(src, dst)
        )):
            self.store.update(note.id, "Updated", YOU_SAID)
        self.assertEqual(order, [".md", ".json"])

        unlink_order = []
        orig_unlink = Path.unlink

        def track_unlink(self_path, *args, **kwargs):
            unlink_order.append(self_path.suffix)
            return orig_unlink(self_path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", track_unlink):
            self.store.delete(note.id)
        self.assertEqual(unlink_order, [".md", ".json"])

    def test_symlinks_rejected_and_directory_permissions_restricted(self):
        folder = Path(self.tmp.name) / "restricted"
        store = NoteStore(folder)
        note = store.create("Secret")
        if os.name == "posix":
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            self.assertEqual(note.path.stat().st_mode & 0o777, 0o600)

        outside = Path(self.tmp.name) / "outside.md"
        outside.write_text("pwned", encoding="utf-8")
        bad_id = "ab" * 12
        try:
            os.symlink(outside, folder / f"{bad_id}.md")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        with self.assertRaises(OSError):
            store.get(bad_id)
        with self.assertRaises(OSError):
            store.delete(bad_id)
        self.assertEqual([n.id for n in store.list()], [note.id])

        link_dir = Path(self.tmp.name) / "link_notes"
        os.symlink(folder, link_dir, target_is_directory=True)
        with self.assertRaises(OSError):
            NoteStore(link_dir).list()

    def test_revision_cache_and_rapid_typed_coalescing(self):
        start_rev = self.store.revision
        note = self.store.create("Base", YOU_TYPED)
        self.assertGreater(self.store.revision, start_rev)
        rev1 = self.store.revision

        # First typed edit after create preserves initial version -> 2 versions.
        n1 = self.store.update(note.id, "Base one", YOU_TYPED)
        self.assertEqual(len(n1.versions), 2)
        # Rapid subsequent typed edits coalesce into version[-1].
        n2 = self.store.update(note.id, "Base one two", YOU_TYPED)
        n3 = self.store.update(note.id, "Base one two three", YOU_TYPED)
        self.assertEqual(len(n3.versions), 2)
        self.assertEqual(n3.versions[0].text, "Base")
        self.assertEqual(n3.versions[1].text, "Base one two three")

        # Non-typed version is never coalesced away.
        n4 = self.store.update(note.id, "Spoken", YOU_SAID)
        self.assertEqual(len(n4.versions), 3)

        # Cached list() avoids re-reading unchanged files.
        listed_a = self.store.list()
        with mock.patch("flow.flow_notes._read_text_nofollow", side_effect=AssertionError("should use cache")):
            listed_b = self.store.list()
        self.assertEqual(listed_a, listed_b)
        self.assertGreater(self.store.revision, rev1)

        # Concurrent updates stay serialized without losing data.
        errors = []
        def writer(idx):
            try:
                self.store.update(note.id, f"Concurrent {idx}", YOU_SAID)
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=writer, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(self.store.get(note.id).versions), 9)

    def test_sec23_delete_removes_corrupt_version_sidecars(self):
        note = self.store.create("hello")
        quarantine = self.store.folder / f"{note.id}.versions.json.corrupt-123"
        quarantine.write_text("bad json", encoding="utf-8")
        other = self.store.folder / "other.versions.json.corrupt-123"
        other.write_text("keep", encoding="utf-8")
        self.store.delete(note.id)
        self.assertFalse(quarantine.exists())
        self.assertTrue(other.exists())


if __name__ == "__main__":
    unittest.main()
