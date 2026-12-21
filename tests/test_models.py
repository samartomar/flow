"""Home model catalog, progress and acceleration."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow.home import models  # noqa: E402


class TestCatalog(unittest.TestCase):
    def test_only_parakeet_builds_are_downloadable(self):
        self.assertEqual(set(models.SPECS), {spec.name for spec in models.BY_VARIANT.values()})
        self.assertIn("v2-int8", models.BY_VARIANT)
        self.assertIn("int8", models.BY_VARIANT)


class TestTheStallRule(unittest.TestCase):
    def test_no_bytes_is_slow_at_exactly_fifteen_seconds_not_before(self):
        clock = [0.0]
        job = models.Download(models.PARAKEET_V2_INT8.name, total=1000, clock=lambda: clock[0])
        clock[0] = 14.999
        self.assertFalse(job.public()["slow"])
        clock[0] = 15.0
        page = job.public()
        self.assertTrue(page["slow"])
        self.assertEqual(page["actions"], ["keep_going", "pause"])

    def test_projected_completion_is_slow_only_beyond_ten_minutes(self):
        clock = [0.0]
        job = models.Download(models.PARAKEET_V2_INT8.name, total=1000, clock=lambda: clock[0])
        clock[0] = 100.0
        job.progress(500, 1000)
        self.assertFalse(job.public()["slow"])
        clock[0] = 200.0
        job.progress(200, 1000)
        self.assertTrue(job.public()["slow"])
        self.assertGreater(job.public()["projected_seconds"], 600)

    def test_a_slow_download_can_be_kept_going_without_changing_its_bytes(self):
        clock = [0.0]
        job = models.Download(models.PARAKEET_V2_INT8.name, total=1000, clock=lambda: clock[0])
        clock[0] = 15.0
        self.assertTrue(job.public()["slow"])
        job.keep_going()
        page = job.public()
        self.assertFalse(page["slow"])
        self.assertEqual(page["state"], "running")
        self.assertEqual(page["done"], 0)


if __name__ == "__main__":
    unittest.main()


class TestAMacNamesItsGpu(unittest.TestCase):
    """On a Mac the page names the Apple GPU (Parakeet's Metal build runs on it) and gives
    no "video memory" figure: an Apple GPU shares the machine's memory."""

    IOREG = '''+-o AGXAcceleratorG17X  <class AGXAcceleratorG17X, id 0x1000004d4>
    {
      "gpu-core-count" = 20
      "model" = "Apple M5 Pro"
      "IOClass" = "AGXAcceleratorG17X"
    }
'''

    def ask(self, stdout="", side_effect=None):
        done = mock.Mock(stdout=stdout)
        with mock.patch.object(models, "_GPU", None), \
                mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(models.subprocess, "run",
                                  return_value=done, side_effect=side_effect) as run:
            got = models.gpu()
        return got, run

    def test_the_chip_its_cores_and_metal_and_no_memory_figure(self):
        got, run = self.ask(self.IOREG)
        self.assertEqual(got, {"name": "Apple M5 Pro, 20-core GPU, Metal", "memory_mb": None})
        self.assertEqual(run.call_args[0][0][0], "/usr/sbin/ioreg")  # never nvidia-smi on a Mac

    def test_an_intel_mac_or_a_failed_query_is_no_gpu(self):
        self.assertIsNone(self.ask("")[0])
        self.assertIsNone(self.ask(side_effect=OSError("no ioreg"))[0])

    @unittest.skipUnless(sys.platform == "darwin", "the real registry is a Mac's")
    def test_this_mac_answers(self):
        with mock.patch.object(models, "_GPU", None):
            got = models._apple_gpu()
        if got:
            self.assertIn("Metal", got["name"])
            self.assertIsNone(got["memory_mb"])
