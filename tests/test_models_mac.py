"""The Models page's GPU row on a Mac: Metal's own speed, said as measured on the M5 Pro
rather than under the GTX 1070 the other rows were measured on. Built on
`test_home_engine`'s page fixture, so it reads the same `/api/models` payload."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_home_engine import PKG, _Case  # noqa: E402


class TestTheGpuRowOnAMac(_Case):
    def rows(self):
        return {r["name"]: r for r in self.page()["models"]}

    def test_metal_carries_its_own_speed_and_says_where_it_was_measured(self):
        self.state["backend"] = ("metal", "")
        self.state["gpu"] = True
        row = self.rows()[PKG]
        self.assertEqual(row["errors"], 14.5)
        self.assertEqual(row["speed"], 100.0)  # 1 / 0.010, Metal on an M5 Pro
        self.assertEqual(row["speed_basis"], "an M5 Pro")
        self.assertEqual(row["backend"], "Metal")

    def test_cuda_still_carries_no_basis(self):
        self.state["backend"] = ("cuda", "")
        self.state["gpu"] = True
        self.assertEqual(self.rows()[PKG]["speed_basis"], "")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
