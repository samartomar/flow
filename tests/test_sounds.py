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


if __name__ == "__main__":
    unittest.main()
