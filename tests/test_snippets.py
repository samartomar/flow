"""Spoken phrases expand only on the dictation path and remain local."""

import unittest
from unittest.mock import patch

from flow import snippets
from flow.lexicon import Lexicon
from flow.session import Session, CONVERSE, REFINE
from test_home import Pumped
from test_session import FakeMic, FakeTranscriber


class Snippets(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.path = self.h.folder / "lexicon.txt"
        recognizer = FakeTranscriber([])
        recognizer.lexicon = Lexicon(self.path)
        self.s = Session(asr=recognizer, mic=FakeMic())
        self.addCleanup(self.s.close)
        self.entry = {"phrase": "my sign off", "text": "Best regards,\nAlex <&>."}

    def post(self, action="add", **fields):
        return self.h.call("POST", "/api/dictate/snippet", {"action": action, **fields})

    def test_hot_reload_and_stale_window(self):
        status, page = self.post(**self.entry)
        self.assertEqual(status, 200)
        self.assertEqual(page["snippets"], [self.entry])
        self.assertFalse(self.path.exists())
        self.assertEqual(self.post(phrase="My  sign off.", text="changed")[0], 400)
        self.s._route("My sign off.")
        self.assertEqual(self.s.send(), self.entry["text"])
        updated = dict(self.entry, text="go boom")
        self.assertEqual(self.post("edit", previous=self.entry, **updated)[0], 200)
        self.s._route("My sign off!")
        self.assertEqual(self.s.send(dictate=True), "go boom")
        self.assertEqual(self.post("delete", previous=self.entry)[0], 400)
        self.assertEqual(self.post("delete", previous=updated)[1]["snippets"], [])
        self.s._route("My sign off.")
        self.assertEqual(self.s.send(), "My sign off.")

    def test_no_expansion_in_sentence_or_ask_or_refine(self):
        self.assertEqual(self.post(**self.entry)[0], 200)
        self.s.draft.set("My sign off.")
        self.assertEqual(self.s.send(), "My sign off.")
        self.s._route("Review my sign off.")
        self.assertEqual(self.s.send(), "Review my sign off.")
        for mode, name in ((CONVERSE, "_start_ask"), (REFINE, "_start_refine")):
            self.s.mode = mode
            self.s._route("My sign off.")
            with patch.object(self.s, name) as start:
                self.assertEqual(self.s.send(), "")
                self.assertNotIn("Best regards", str(start.call_args))
                self.assertIn("My sign off.", str(start.call_args))

    def test_bad_sidecar_preserves_dictation_and_original_file(self):
        damaged = snippets.path_for(self.path)
        damaged.write_text("malformed")
        self.assertEqual(self.post(**self.entry)[0], 400)
        self.s._route("My sign off.")
        self.assertEqual(self.s.send(), "My sign off.")
        self.assertEqual(damaged.read_text(), "malformed")

    def test_validation(self):
        for value in ("", "a"*4001, "\x00", "bad\x7fdel", "bad\x80c1", "bad\x9fc1"):
            self.assertEqual(self.post(phrase="my phrase", text=value)[0], 400)
        self.h.home.lexicon_path = None
        self.assertEqual(self.post(**self.entry)[0], 400)

    def test_cache_hit_and_invalidation_and_thread_isolation(self):
        self.assertEqual(self.post(phrase="api key", text="sk-secret-value")[0], 200)
        snippets._CACHE.clear()
        # Expand twice; second hit skips JSON parse when file mtime/size are unchanged.
        with patch("flow.snippets.json.loads", wraps=snippets.json.loads) as loads:
            self.assertEqual(snippets.expand(self.path, "api key"), "sk-secret-value")
            self.assertEqual(snippets.expand(self.path, "api key"), "sk-secret-value")
            self.assertEqual(loads.call_count, 1)
        # Editing invalidates the cache immediately.
        self.assertEqual(
            self.post("edit", previous={"phrase": "api key", "text": "sk-secret-value"},
                      phrase="api key", text="sk-updated")[0], 200)
        self.assertEqual(snippets.expand(self.path, "api key"), "sk-updated")

        # Spoken snippet keeps unexpanded text in thread and survives mode round-trip.
        self.s._route("api key")
        self.s.toggle_mode(to=CONVERSE)
        from flow.session import DICTATE
        self.s.toggle_mode(to=DICTATE)
        self.assertEqual(self.s.send(), "sk-updated")
        self.assertEqual(self.s.thread.last, "api key")

    def test_undo_restores_the_origin_of_the_saved_text(self):
        self.assertEqual(self.post(**self.entry)[0], 200)
        self.s._route("My sign off.")
        self.s._route("change off to of")
        self.assertEqual(self.s.draft.text, "My sign of.")
        self.assertTrue(self.s.undo_edit())
        self.assertEqual(self.s.send(), self.entry["text"])

        self.s._route("My sign off.")
        self.s.draft.set("Rewritten text.")
        self.s._route("undo")
        self.assertEqual(self.s.send(), self.entry["text"])

        self.s.paste_draft("My sign off.")
        self.s._route("change off to of")
        self.s._route("undo")
        self.assertEqual(self.s.send(), "My sign off.")

    def test_snippet_expansion_preserved_across_hand_edit_and_local_edit_but_not_non_speech(self):
        self.assertEqual(self.post(**self.entry)[0], 200)

        # 1. Dictate -> begin_edit -> commit_edit -> send expands.
        self.s._route("My sign of.")
        self.assertEqual(self.s.begin_edit(), "My sign of.")
        self.s.commit_edit("My sign off.")
        self.assertEqual(self.s.send(), self.entry["text"])

        # 2. begin_edit on empty draft -> commit_edit -> send does NOT expand.
        self.assertEqual(self.s.begin_edit(), "")
        self.s.commit_edit("My sign off.")
        self.assertEqual(self.s.send(), "My sign off.")

        # 3. paste_draft -> begin_edit -> commit_edit -> send does NOT expand.
        self.assertEqual(self.s.paste_draft("My sign of."), "")
        self.assertEqual(self.s.begin_edit(), "My sign of.")
        self.s.commit_edit("My sign off.")
        self.assertEqual(self.s.send(), "My sign off.")

        # 4. Dictate -> spoken local edit -> send expands.
        self.s._route("My sign of.")
        self.s._route("change of to off")
        self.assertEqual(self.s.draft.text, "My sign off.")
        self.assertEqual(self.s.send(), self.entry["text"])

    def test_sec22_snippets_enforce_private_permissions_and_refuse_symlinks(self):
        import os
        import tempfile
        from pathlib import Path
        from flow import snippets

        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp) / "flow_dir"
            lex = sub / "lexicon.txt"
            snippets.change(lex, {"action": "add", "phrase": "hi", "text": "hello"})
            snip_file = snippets.path_for(lex)
            if os.name == "posix":
                self.assertEqual(sub.stat().st_mode & 0o777, 0o700)
                self.assertEqual(snip_file.stat().st_mode & 0o777, 0o600)

            target = Path(tmp) / "real.json"
            target.write_text("{}", encoding="utf-8")
            snip_file.unlink()
            snip_file.symlink_to(target)
            with self.assertRaises(OSError):
                snippets.read(lex)
