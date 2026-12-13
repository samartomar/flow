import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import flowwin_shots


class FlowWindowCapturePlanTest(unittest.TestCase):
    def test_fw_matrix_has_equivalent_variants_and_explicit_native_blockers(self):
        cases = flowwin_shots.capture_cases("darwin")

        self.assertEqual(len(cases), 168)
        self.assertEqual({case["row"] for case in cases}, {f"FW{number:02d}" for number in range(1, 15)})
        mac = [case for case in cases if case["platform"] == "macos"]
        self.assertEqual(len(mac), 156)
        self.assertEqual({case["theme"] for case in mac}, {"light", "dark", "system"})
        self.assertEqual({case["text_scale"] for case in mac}, {100, 200})
        self.assertEqual({case["device_scale"] for case in mac}, {1, 2})
        self.assertTrue(all(case["native_size"] == (460, 44) for case in mac if case["row"] == "FW13"))
        self.assertTrue(all(case["native_size"] == (460, 640) for case in mac if case["row"] != "FW13"))
        self.assertTrue(all(case["blocked"] for case in mac if case["device_scale"] == 1))
        self.assertTrue(all(not case["blocked"] for case in mac if case["device_scale"] == 2))
        windows = [case for case in cases if case["platform"] == "windows"]
        self.assertEqual(len(windows), 12)
        self.assertTrue(all(case["row"] == "FW14" and case["blocked"] for case in windows))
        self.assertTrue(all("Windows" in case["reason"] for case in windows))


class FlowWindowCaptureRunTest(unittest.TestCase):
    def test_missing_native_capture_is_failure_and_blocked_reference_is_preserved(self):
        cases = [
            {"id": "FW01-macos-light-100-2x", "row": "FW01", "blocked": False},
            {"id": "FW14-windows-light-100-2x", "row": "FW14", "blocked": True,
             "reason": "Windows-only native capture is unavailable on macOS."},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            result = flowwin_shots.run_walk(
                out, cases,
                reference=lambda case, path: path.write_bytes(b"reference"),
                production=lambda case, path: None,
                compare=lambda case: self.fail("missing production must not be compared"),
                argv=["--out", str(out)],
            )
            manifest = json.loads((out / "run-manifest.json").read_text())
            references_exist = all(Path(case["reference_png"]).is_file() for case in manifest["cases"])

        self.assertEqual(result, 1)
        self.assertEqual(manifest["summary"]["captured_pairs"], 0)
        self.assertEqual(manifest["summary"]["fail"], 1)
        self.assertEqual(manifest["summary"]["unverified"], 1)
        self.assertIn("missing production", manifest["cases"][0]["reason"])
        self.assertTrue(references_exist)
        self.assertEqual(manifest["cases"][1]["status"], "unverified")

    def test_state_exception_is_failure_and_zero_captures_never_passes(self):
        cases = [{"id": "FW02-macos-dark-200-2x", "row": "FW02", "blocked": False}]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)

            def broken_state(_case, _path):
                raise RuntimeError("stream did not stop")

            result = flowwin_shots.run_walk(
                out, cases,
                reference=lambda case, path: path.write_bytes(b"reference"),
                production=broken_state,
                compare=lambda case: None,
                argv=[],
            )
            manifest = json.loads((out / "run-manifest.json").read_text())

        self.assertEqual(result, 1)
        self.assertEqual(manifest["summary"]["captured_pairs"], 0)
        self.assertEqual(manifest["cases"][0]["status"], "fail")
        self.assertIn("RuntimeError: stream did not stop", manifest["cases"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
