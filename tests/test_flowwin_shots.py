import sys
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


if __name__ == "__main__":
    unittest.main()
