"""CLI checks must never reach desktop capture, even on a regression."""

import contextlib
import io
import runpy
import sys
import unittest
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "compact_shots.py"


class CompactShotsCliTest(unittest.TestCase):
    def check_exit(self, *args, code):
        output = io.StringIO()
        with (mock.patch.object(sys, "argv", [str(SCRIPT), *args]),
              mock.patch.dict(sys.modules, {"tkinter": None, "shots": None}),
              contextlib.redirect_stdout(output), contextlib.redirect_stderr(output),
              self.assertRaises(SystemExit) as result):
            runpy.run_path(str(SCRIPT), run_name="__main__")
        self.assertEqual(result.exception.code, code)
        self.assertIn("--legacy-panels", output.getvalue())

    def test_help_before_gui_imports(self):
        self.check_exit("--help", code=0)

    def test_requires_explicit_opt_in(self):
        self.check_exit(code=2)
        self.check_exit("--out", "captures", code=2)
        self.check_exit("--legacy", code=2)

    def test_rejects_unknown_flags_and_missing_output(self):
        self.check_exit("--legacy-panels", "--unknown", code=2)
        self.check_exit("--legacy-panels", "--out", code=2)
