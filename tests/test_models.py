"""The Whisper rows of Flow Home's model list download the commit the decode path loads.

`tests/test_home.py` covers the page; this is only the pin, which has to agree across two
modules that never call each other: `home.models` downloads, `asr` loads. A download at one
commit and a load at another would fetch three gigabytes and then fetch them again.
"""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import asr  # noqa: E402
from flow.home import models  # noqa: E402

WHISPER = [s for s in (*models.CATALOG, *models.RETIRED) if s.engine == "whisper"]


class TestEveryWhisperRowIsPinned(unittest.TestCase):
    def test_every_whisper_spec_has_a_full_commit_hash(self):
        self.assertTrue(WHISPER)
        for spec in WHISPER:
            with self.subTest(name=spec.name):
                self.assertRegex(spec.revision, r"^[0-9a-f]{40}$")

    def test_and_it_is_the_commit_the_load_path_asks_for(self):
        for spec in WHISPER:
            with self.subTest(name=spec.name):
                self.assertEqual(asr.whisper_revision(spec.name), spec.revision)
                self.assertEqual(asr.WHISPER_PINS[spec.name][0], spec.repo)

    def test_the_parakeet_rows_carry_no_hub_revision(self):
        # Parakeet's commit lives in `parakeet.VARIANTS`; its `repo` here is a folder name.
        for spec in models.PARAKEET_SPECS:
            self.assertEqual(spec.revision, "")


class TestTheDownloadIsPinned(unittest.TestCase):
    def test_snapshot_download_receives_the_specs_revision(self):
        spec = models.BY_NAME["base.en"]
        finished = threading.Event()
        d = models.Downloader(on_done=lambda _job: finished.set())
        with mock.patch("huggingface_hub.snapshot_download") as snap:
            d.start(spec)
            self.assertTrue(finished.wait(2))
        self.assertEqual(snap.call_args.args[0], spec.repo)
        self.assertEqual(snap.call_args.kwargs["revision"], spec.revision)

    def test_pause_leaves_the_whisper_prefix_for_the_same_snapshot_to_resume(self):
        spec = models.BY_NAME["base.en"]
        with tempfile.TemporaryDirectory() as tmp:
            partial = Path(tmp) / "model.bin.incomplete"
            partial.write_bytes(b"abcd")
            d = models.Downloader()
            progressed = threading.Event()

            def pause_after_four(*_args, **kwargs):
                bar = kwargs["tqdm_class"](desc="Reconstructing model", total=10)
                bar.update(4)
                progressed.set()
                deadline = time.monotonic() + 2
                while not d.jobs()[spec.name].pause_requested and time.monotonic() < deadline:
                    time.sleep(0.005)
                bar.update(1)

            with mock.patch("huggingface_hub.snapshot_download", side_effect=pause_after_four):
                job = d.start(spec)
                self.assertTrue(progressed.wait(2))
                self.assertTrue(d.pause(spec.name))
                self.assertTrue(job.finished.wait(2))
            self.assertEqual(job.state, "paused")
            self.assertEqual(job.done, 4)
            self.assertEqual(partial.read_bytes(), b"abcd")

            # huggingface_hub 1.x resumes its .incomplete files by default. The contract
            # here is that Flow hands the untouched prefix back to the same pinned snapshot.
            with mock.patch("huggingface_hub.snapshot_download") as resumed:
                second = d.resume(spec.name)
                self.assertTrue(second.finished.wait(2))
            self.assertEqual(resumed.call_args.args[0], spec.repo)
            self.assertEqual(resumed.call_args.kwargs["revision"], spec.revision)
            self.assertEqual(partial.read_bytes(), b"abcd")

    def test_a_finished_copy_is_looked_for_at_the_pinned_commit(self):
        # A download by commit hash writes no `refs/main`, so the default lookup would
        # report the model the page just fetched as missing.
        spec = models.BY_NAME["small.en"]
        with mock.patch("huggingface_hub.try_to_load_from_cache",
                        return_value="x/model.bin") as look:
            self.assertTrue(models.complete(spec.repo))
        self.assertEqual(look.call_args.kwargs["revision"], spec.revision)


class TestTheStallRule(unittest.TestCase):
    def test_no_bytes_is_slow_at_exactly_fifteen_seconds_not_before(self):
        clock = [0.0]
        job = models.Download("large-v3", total=1000, clock=lambda: clock[0])
        clock[0] = 14.999
        self.assertFalse(job.public()["slow"])
        clock[0] = 15.0
        page = job.public()
        self.assertTrue(page["slow"])
        self.assertEqual(page["actions"], ["keep_going", "pause"])

    def test_projected_completion_is_slow_only_beyond_ten_minutes(self):
        clock = [0.0]
        job = models.Download("large-v3", total=1000, clock=lambda: clock[0])
        clock[0] = 100.0
        job.progress(500, 1000)
        self.assertFalse(job.public()["slow"])
        clock[0] = 200.0
        job.progress(200, 1000)
        self.assertTrue(job.public()["slow"])
        self.assertGreater(job.public()["projected_seconds"], 600)

    def test_a_slow_download_can_be_kept_going_without_changing_its_bytes(self):
        clock = [0.0]
        job = models.Download("large-v3", total=1000, clock=lambda: clock[0])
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
        self.assertEqual(run.call_args[0][0][0], "ioreg")  # never nvidia-smi on a Mac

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
