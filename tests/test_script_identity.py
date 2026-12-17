"""Exercise the measurement entrypoints without requiring a model or microphone."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from flow import parakeet
from scripts import live_check, parakeet_bench


class TestMeasurements(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_english_gpu_bench_records_the_measured_build_and_backend(self):
        variant = parakeet.VARIANTS["v2-gpu"]
        (self.root / "manifest-edacc.jsonl").write_text(
            '{"wav":"clip.wav","ref":"hello","group":"test"}\n')
        args = ["bench", "v2-gpu", "--backend", "metal", "--model-dir", str(self.root)]
        with (mock.patch.object(sys, "argv", args),
              mock.patch.object(parakeet_bench, "BENCH", self.root),
              mock.patch.object(parakeet_bench, "sha256", return_value=variant.files[0].sha256),
              mock.patch.object(parakeet_bench, "load_wav", return_value=[0] * 16000),
              mock.patch.object(parakeet, "load_model") as load,
              mock.patch.object(parakeet, "decode_full", return_value=("hello", None, 0.9))):
            parakeet_bench.main()
        result = json.loads((self.root / "results-parakeet-v2-gpu-metal.json").read_text())
        self.assertEqual(result["identity"]["models"],
                         {"parakeet-v2-gpu-metal": f"{variant.repo}@{variant.revision}"})
        self.assertEqual(result["summary"]["quality"], "mean_word_conf")
        load.return_value.stop.assert_called_once()

    def test_live_check_records_the_recognizer_used_during_capture(self):
        asr = parakeet.make_transcriber("v2-int8")
        with (mock.patch.object(sys, "argv", ["live_check", "--stage", "C"]),
              mock.patch.object(live_check, "OUT", self.root),
              mock.patch.object(live_check, "default_transcriber", side_effect=[asr]),
              mock.patch.object(live_check, "stage_c", return_value={}) as capture):
            live_check.main()
        self.assertIn(asr, capture.call_args.args)
        identity = json.loads((self.root / "live-check.json").read_text())["identity"]
        self.assertIn(["engine", "parakeet-v2-int8"], identity["model"])
        self.assertEqual(identity["device"], "cpu")

    def test_learning_checks_an_approved_correction_without_touching_user_files(self):
        from scripts import selfdrive

        reports = []

        def report(name, ok, detail=""):
            self.assertTrue(ok, f"{name}: {detail}")
            reports.append(detail)

        with (mock.patch.object(selfdrive, "CACHE", self.root),
              mock.patch.object(selfdrive, "Driver") as driver):
            session = driver.return_value.session
            driver.return_value.speak.side_effect = lambda *_: session.profile.learn_pair(
                "sameer", "Samir")
            selfdrive.scenario_learning(report)
        self.assertIn("Call Samir today.", reports)
