"""Flow-owned capture sounds are short, valid, and silent unless explicitly enabled."""

import sys
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import sounds  # noqa: E402
from flow.profile import Profile  # noqa: E402


class TestCaptureSounds(unittest.TestCase):
    def test_default_off_on_both_platform_shapes_and_opt_in_plays_each_tone(self):
        profile = Profile(Path("/nonexistent/profile.json"))
        player = mock.Mock()
        self.assertFalse(profile.sounds)
        self.assertFalse(sounds.capture("start", profile, player))
        player.assert_not_called()
        profile.sounds = True
        self.assertTrue(sounds.capture("start", profile, player))
        self.assertTrue(sounds.capture("stop", profile, player))
        self.assertEqual([call.args[0].name for call in player.call_args_list],
                         ["start.wav", "stop.wav"])

    def test_generated_wavs_are_short_mono_tones(self):
        for name in ("start.wav", "stop.wav"):
            with self.subTest(name=name):
                with wave.open(str(sounds.ASSETS / name), "rb") as audio:
                    self.assertEqual(audio.getnchannels(), 1)
                    self.assertEqual(audio.getsampwidth(), 2)
                    self.assertLess(audio.getnframes() / audio.getframerate(), 0.2)
                    self.assertGreater(audio.getnframes(), 100)

    def test_unsupported_platform_returns_false_and_macos_reaps_afplay(self):
        profile = Profile(Path("/nonexistent/profile.json"))
        profile.sounds = True
        with mock.patch.object(sounds.sys, "platform", "linux"):
            self.assertFalse(sounds.capture("start", profile))

        proc = mock.Mock()
        with mock.patch.object(sounds.sys, "platform", "darwin"), \
                mock.patch.object(sounds.subprocess, "Popen", return_value=proc) as popen:
            self.assertTrue(sounds.capture("start", profile))
        popen.assert_called_once()
        # Give the daemon reaper thread a moment to call proc.wait().
        for _ in range(50):
            if proc.wait.called:
                break
            import time
            time.sleep(0.01)
        proc.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
