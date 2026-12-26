"""Tests for the Writing styles upgrade: fast HTTP backend, Bullets, Email sign-off, and Tune clauses."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
import unittest
from unittest import mock

from flow import kinds, noca, refine
from flow.home.services import refine as refine_service


class WritingStylesUpgradeTest(unittest.TestCase):
    def test_fast_style_rewrite_only_runs_when_opted_in(self):
        plain = SimpleNamespace(noca_endpoint="", noca_model="", noca_enabled=False, cleanup_level="light")
        self.assertFalse(noca._has_fast_model_opt_in(plain))
        self.assertEqual(noca.fast_style_rewrite("hi", plain), (None, ""))

        opted = SimpleNamespace(noca_endpoint="", noca_model="", noca_enabled=False, cleanup_level="smart")
        self.assertTrue(noca._has_fast_model_opt_in(opted))

        body = json.dumps({"choices": [{"message": {"content": "Hi team,\nMoved to Thursday."}}]}).encode()

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with (
            mock.patch.object(
                noca,
                "pick_smart_cleanup_model",
                return_value=({"id": "llama-3.3-70b-versatile", "base_url": "https://api.groq.com/openai/v1"}, "gk"),
            ),
            mock.patch("urllib.request.urlopen", return_value=_Resp(body)),
        ):
            text, label = noca.fast_style_rewrite("Rewrite this", opted)
            self.assertEqual(text, "Hi team,\nMoved to Thursday.")
            self.assertTrue(label)

    def test_refine_uses_fast_profile_and_falls_back_to_cli(self):
        opted = SimpleNamespace(noca_endpoint="http://127.0.0.1:18870/v1", noca_model="local-q", cleanup_level="light")
        with (
            mock.patch.object(noca, "fast_style_rewrite", return_value=("\"Hi team.\"", "local-q")),
            mock.patch.object(refine, "_invoke_any", side_effect=AssertionError("should not spawn CLI")),
        ):
            out, note = refine.refine("tell team hi", "", polish=True, kind=kinds.EMAIL, fast_profile=opted)
            self.assertEqual(out, "Hi team.")
            self.assertEqual(note, "local-q")

        # Falls back cleanly to agent CLI when fast model returns nothing.
        fake_cli = SimpleNamespace(name="claude")
        with (
            mock.patch.object(noca, "fast_style_rewrite", return_value=(None, "")),
            mock.patch.object(refine, "_invoke_any", return_value=("Hi team from CLI.", "", fake_cli)) as inv,
        ):
            out, note = refine.refine("tell team hi", "", polish=True, kind=kinds.EMAIL, fast_profile=opted)
            self.assertEqual(out, "Hi team from CLI.")
            self.assertEqual(note, "claude")
            inv.assert_called_once()

        # Falls back cleanly when fast model balloons with commentary.
        with (
            mock.patch.object(noca, "fast_style_rewrite", return_value=("x" * 2000, "local-q")),
            mock.patch.object(refine, "_invoke_any", return_value=("Short result.", "", fake_cli)) as inv,
        ):
            out, note = refine.refine("hi", "", polish=True, kind=kinds.TIDY, fast_profile=opted)
            self.assertEqual(out, "Short result.")
            self.assertEqual(note, "claude")
            inv.assert_called_once()

    def test_email_brief_does_not_force_thanks_without_name(self):
        body = refine.brief(kinds.EMAIL, "release moved to Friday", "")
        self.assertNotIn("'Thanks,'", body)
        self.assertIn("only if the speaker dictated one or a name is provided", body)
        self.assertIn("and no name after it", body)

        signed = refine.brief(kinds.EMAIL, "release moved to Friday", "Samar Tomar")
        self.assertIn("followed by the name Samar Tomar on a line of its own", signed)

    def test_refine_service_has_bullets_example_and_updated_tune_clause(self):
        self.assertIn("bullets", refine_service.SAMPLE_EXAMPLES)
        self.assertIn("request or point", refine_service.TUNE_CLAUSES["separate"])
        self.assertNotIn("ask on its own line", refine_service.TUNE_CLAUSES["separate"])


if __name__ == "__main__":
    unittest.main()
