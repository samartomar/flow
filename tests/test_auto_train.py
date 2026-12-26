from __future__ import annotations

import math
import struct
import tempfile
import time
import unittest
from pathlib import Path

from flow import SAMPLE_RATE, auto_train
from flow.audio import SpeechGate
from flow.history import DICTATED, KEEP, History
from flow.profile import Profile
from test_history import Pumped


def _tone_pcm(seconds: float, db: float) -> bytes:
    amp = min(32767, max(1, int(round(32767 * (10 ** (db / 20.0))))))
    n = int(SAMPLE_RATE * seconds)
    return struct.pack(
        f"<{n}h",
        *[int(round(amp * math.sin(2.0 * math.pi * 220.0 * i / SAMPLE_RATE))) for i in range(n)],
    )


def _setup(test: unittest.TestCase) -> tuple[History, Profile, Path]:
    folder = Path(test.enterContext(tempfile.TemporaryDirectory()))
    profile = Profile(folder / "profile.json")
    profile.history = KEEP
    profile.history_days = 7
    profile.keep_audio_session = True
    hist = History(folder / "history.jsonl", profile)
    test.addCleanup(hist.flush)
    return hist, profile, folder


class AutoTrainTests(unittest.TestCase):
    def test_calibrates_room_voice_and_updates_live_gate(self):
        hist, profile, _folder = _setup(self)
        pcm = _tone_pcm(3.0, -64.0) + _tone_pcm(9.0, -22.0)
        hist.add(
            DICTATED,
            "Testing calibration audio",
            playback=(hist.playback_epoch, pcm),
            word_scores=[
                {"word": "testing", "score": -0.25, "scale": "token"},
                {"word": "calibration", "score": -0.35, "scale": "token"},
            ],
        )
        hist.flush()
        gate = SpeechGate()
        receipt = auto_train.run(hist, profile, gate=gate, device="Built-in Mic")
        self.assertTrue(receipt["calibration_updated"])
        self.assertEqual(receipt["clips"], 1)
        self.assertGreaterEqual(receipt["speech_sec"], 8.0)
        self.assertTrue(profile.calibrated)
        self.assertEqual(profile.calibrated_device, "Built-in Mic")
        self.assertAlmostEqual(gate.floor_db, profile.floor_db, places=1)
        self.assertLess(profile.floor_db, -55.0)
        self.assertGreater(profile.speech_db, -30.0)
        self.assertEqual(profile.confidence, -0.25)

    def test_blends_with_existing_calibration_on_same_device(self):
        hist, profile, _folder = _setup(self)
        profile.record_calibration(-60.0, -20.0, -0.3, device="Studio Mic")
        pcm = _tone_pcm(3.0, -50.0) + _tone_pcm(9.0, -10.0)
        hist.add(DICTATED, "Blend test", playback=(hist.playback_epoch, pcm))
        hist.flush()
        receipt = auto_train.run(hist, profile, device="Studio Mic")
        self.assertTrue(receipt["calibration_updated"])
        self.assertTrue(-59.5 < profile.floor_db < -50.5)
        self.assertTrue(-19.5 < profile.speech_db < -10.5)

    def test_mines_fixes_without_double_counting_and_flags_low_confidence(self):
        hist, profile, folder = _setup(self)
        lex = folder / "lexicon.txt"
        lex.write_text("knownterm\n", encoding="utf-8")
        now = time.time()
        low_scores = [
            {"word": "kuberneetes", "score": -1.4, "scale": "token"},
            {"word": "knownterm", "score": -1.5, "scale": "token"},
        ]
        for i in range(3):
            hist.add(
                DICTATED,
                "Deploy to Kubernetes cluster",
                heard="Deploy to cube cuttle cluster",
                fixed=True,
                at=now - (30 - i),
                word_scores=low_scores,
            )
        hist.flush()

        first = auto_train.run(hist, profile, lexicon_path=lex, now=now)
        self.assertEqual(first["pairs_learned"], 3)
        self.assertEqual(profile.pairs.get("cube cuttle -> Kubernetes"), 3)
        self.assertIn("kuberneetes", first["low_confidence"])
        self.assertNotIn("knownterm", first["low_confidence"])

        second = auto_train.run(hist, profile, lexicon_path=lex, now=now + 60)
        self.assertEqual(second["pairs_learned"], 0)
        self.assertEqual(profile.pairs.get("cube cuttle -> Kubernetes"), 3)

    def test_is_due_cadence(self):
        hist, profile, _folder = _setup(self)
        now = time.time()
        self.assertFalse(auto_train.is_due(profile, hist, now=now))

        pcm = _tone_pcm(0.2, -30.0)
        for i in range(9):
            hist.add(DICTATED, f"clip {i}", at=now - 100 + i, playback=(hist.playback_epoch, pcm))
        hist.flush()
        self.assertFalse(auto_train.is_due(profile, hist, now=now))

        hist.add(DICTATED, "clip 9", at=now - 10, playback=(hist.playback_epoch, pcm))
        hist.flush()
        self.assertTrue(auto_train.is_due(profile, hist, now=now))

        profile.auto_train_last = {"at": now - 6 * 86400}
        self.assertFalse(auto_train.is_due(profile, hist, now=now))
        profile.auto_train_last = {"at": now - 7 * 86400 - 1}
        self.assertTrue(auto_train.is_due(profile, hist, now=now))

        profile.auto_train = False
        self.assertFalse(auto_train.is_due(profile, hist, now=now))

    def test_profile_persists_auto_train_fields(self):
        _hist, profile, _folder = _setup(self)
        profile.auto_train = False
        profile.auto_train_last = {
            "at": 123.5,
            "mined_until": 120.0,
            "clips": 4,
            "speech_sec": 12.3,
            "calibration_updated": True,
            "pairs_learned": 1,
            "low_confidence": ["foo"],
            "summary": "Updated tuning.",
        }
        self.assertTrue(profile.save())
        reloaded = Profile(profile.path)
        self.assertIs(reloaded.auto_train, False)
        self.assertEqual(reloaded.auto_train_last["clips"], 4)
        self.assertEqual(reloaded.auto_train_last["low_confidence"], ["foo"])
        self.assertEqual(reloaded.faults, [])

    def test_home_api_auto_train_toggle_and_run(self):
        app = Pumped(self, KEEP)
        h = app.session.history
        h.add(DICTATED, "Hello world", playback=(h.playback_epoch, _tone_pcm(0.5, -28.0)))
        h.flush()

        status, settings = app.call("/api/settings", method="GET")
        self.assertEqual(status, 200)
        self.assertTrue(settings["auto_train"]["enabled"])
        self.assertEqual(settings["auto_train"]["retention_days"], 7)
        self.assertEqual(settings["auto_train"]["clips"], 1)

        status, bad = app.call("/api/voice/auto-train", {"action": "toggle", "enabled": "yes"})
        self.assertEqual(status, 400)
        self.assertIn("error", bad)

        status, toggled = app.call("/api/voice/auto-train", {"action": "toggle", "enabled": False})
        self.assertEqual(status, 200)
        self.assertEqual(toggled, {"enabled": False})
        self.assertIs(app.profile.auto_train, False)

        status, ran = app.call("/api/voice/auto-train", {"action": "run", "page": "dictate"})
        self.assertEqual(status, 200)
        self.assertEqual(ran["receipt"]["clips"], 1)
        self.assertIn("auto_train", ran["voice"])


if __name__ == "__main__":
    unittest.main()
