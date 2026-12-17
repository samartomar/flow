"""First-run GPU setup uses the English build until the user chooses otherwise."""

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_first_run import Pumped  # noqa: E402

from flow.home.models import BY_VARIANT, Download  # noqa: E402


class TestEnglishGpuSetup(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.h.session.asr.loaded = False
        self.h.home.build_choices = ("v2-gpu", "gpu")
        self.h.home.default_build = self.h.home.requested_build = "v2-gpu"
        self.job = Download(BY_VARIANT["v2-gpu"].name, done=123, total=1000,
                            then_use="build", cancel=threading.Event())
        self.h.home.models.downloads._jobs[self.job.name] = self.job
        for name, answer in (("model_present", False), ("gpu_backend", ("cuda", ""))):
            self.enterContext(mock.patch("flow.parakeet." + name, return_value=answer))

    def test_setup_shows_the_running_download_and_reuses_it(self):
        step = self.h.call("/api/start", method="GET")[1]["model"]
        self.assertTrue(step["downloading"])
        self.assertEqual(step["final"]["name"], self.job.name)
        self.assertEqual(step["final"]["download"]["done"], 123)
        with mock.patch("flow.parakeet.fetch") as fetch:
            self.assertEqual(self.h.call("/api/start/models", {"action": "download"})[0], 200)
            fetch.assert_not_called()
        self.assertEqual(self.h.home.models.downloads.jobs(), {self.job.name: self.job})

    def test_cancelling_setup_saves_no_preference(self):
        self.assertEqual(self.h.call("/api/start/models", {"action": "cancel"})[0], 200)
        self.assertTrue(self.job.cancel.is_set())
        self.assertFalse(self.h.home.requested_build)
        self.assertFalse(self.h.profile.speech_build)

    def test_failed_download_waits_for_retry_on_the_same_build(self):
        self.job.state = "failed"
        self.job.error = "offline"
        with mock.patch.object(self.h.home.models.downloads, "start") as start:
            step = self.h.call("/api/start", method="GET")[1]["model"]
            self.assertEqual(step["switch"]["reason"], "offline")
            start.assert_not_called()
            self.h.call("/api/start/models", {"action": "download"})
            start.assert_called_once_with(BY_VARIANT["v2-gpu"], then_use="build", repair=False)
        self.assertFalse(self.h.profile.speech_build)
