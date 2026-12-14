"""Exercise playback with fake microphone blocks and a disposable Downloads folder."""
import base64
import io
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

from flow import SAMPLE_RATE
from flow.history import DICTATED, KEEP, History
from test_history import Pumped, kept, lines, session


class Playback(unittest.TestCase):
    def capture(self, s, sample):
        s.mic._blocks = [np.array([sample], dtype=np.float32)]
        gate = mock.Mock(speaking=True, last_level_db=-18, last_threshold_db=-32)
        gate.push.return_value = (True, False)
        gate.take_preroll.return_value = []
        with mock.patch.object(s, "gate", gate), mock.patch.object(s.worker, "submit_final"):
            s._pump_audio()
            s._finalise()
        return s._sent[-1]

    def test_same_words_are_bound_to_their_own_audio_not_the_latest_capture(self):
        s, h = session(self)
        h.set_playback(True)
        first, second = self.capture(s, .5), self.capture(s, -.5)
        for record in (first, second):
            s._route("team lunch", record=record)
            s.delivered(s.send(dictate=True))
        newer, older = h.entries()
        self.assertEqual(h.audio(older["id"]), b"\xff\x3f")
        self.assertEqual(h.audio(newer["id"]), b"\x01\xc0")
        self.assertNotIn("playback", str(lines(h)))
        self.assertEqual(History(h.path, h.profile).playable_ids(), set())

    def test_delayed_opt_in_edits_and_unrelated_handovers_get_no_audio(self):
        s, h = session(self)
        before = self.capture(s, .25)
        h.set_playback(True)
        s._route("first phrase", record=before)
        s.delivered(s.send(dictate=True))
        record = self.capture(s, .5)
        h.set_playback(False)
        h.set_playback(True)
        s._route("second phrase", record=record)
        s.delivered(s.send(dictate=True))
        s._route("third phrase", record=self.capture(s, .75))
        s.draft.set("edited")
        s.delivered(s.send(dictate=True))
        s._route("fourth phrase", record=self.capture(s, .2))
        original = s.send(dictate=True)
        s.delivered("unrelated")
        s.delivered(original)
        self.assertFalse(h.playable_ids())

    def test_two_utterances_in_one_draft_keep_their_order(self):
        s, h = session(self)
        h.set_playback(True)
        s._route("The first part", record=self.capture(s, .5))
        s._route("and another part", record=self.capture(s, -.5))
        s.delivered(s.send(dictate=True))
        entry, = h.entries()
        self.assertEqual(h.audio(entry["id"]), b"\xff\x3f\x01\xc0")
        h.forget()
        h.set_playback(True)
        self.assertFalse(h.playable_ids())

    def test_bounded_eviction_and_deletion(self):
        h = kept(self)
        h.set_playback(True)
        with mock.patch("flow.history.PLAYBACK_BYTES", 4):
            ids = [h.add(DICTATED, "words", playback=(h.playback_epoch, b"ab"))["id"] for _ in range(3)]
        self.assertEqual(h.playable_ids(), set(ids[1:]))
        h.remove(ids[1])
        self.assertEqual(h.playable_ids(), {ids[2]})
        h.clear([DICTATED])
        self.assertFalse(h.playable_ids())

    def test_only_explicit_playback_and_export_can_retrieve_a_wav(self):
        app = Pumped(self, KEEP)
        h = app.session.history
        enable = "/api/history/playback"
        self.assertEqual(app.call(enable, {"enabled": "true"})[0], 400)
        self.assertEqual(app.call(enable, {"enabled": True}), (200, {"enabled": True}))
        pcm = b"\x00\x01\x00\x02"
        for at in (time.time() - 86400, time.time()):
            entry = h.add(DICTATED, "words", at=at, playback=(h.playback_epoch, pcm))
        body = {"id": entry["id"], "path": "/ignored"}
        _, home = app.call("/api/home", method="GET")
        self.assertTrue(home["recent"][0]["playable"])
        self.assertTrue(home["earlier"][0]["entries"][0]["playable"])
        _, page = app.call("/api/history/list")
        self.assertTrue(page["playback_enabled"])
        self.assertTrue(page["entries"][0]["playable"])
        self.assertNotIn("wav", page["entries"][0])
        wave_bytes = base64.b64decode(app.call("/api/history/audio", body)[1]["wav"])
        with wave.open(io.BytesIO(wave_bytes)) as wav:
            self.assertEqual(wav.getframerate(), SAMPLE_RATE)
            self.assertEqual(wav.readframes(2), pcm)
        downloads = app.folder / "Downloads"
        downloads.mkdir()
        with mock.patch.object(Path, "home", return_value=app.folder):
            for _ in range(2):
                name = app.call("/api/history/export-audio", body)[1]["name"]
                self.assertEqual((downloads / name).read_bytes(), wave_bytes)
                self.assertEqual((downloads / name).stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(list(downloads.iterdir())), 2)
            for endpoint in ("audio", "export-audio"):
                self.assertEqual(app.call("/api/history/" + endpoint, {"id": "unknown"})[0], 404)
        app.call(enable, {"enabled": False})
        app.call(enable, {"enabled": True})
        self.assertEqual(app.call("/api/history/audio", body)[0], 404)

    def test_requires_active_history(self):
        app = Pumped(self)
        action = "/api/history/playback"
        self.assertEqual(app.call(action, {"enabled": True})[0], 400)
        app.call("/api/history/choice", {"choice": KEEP})
        app.call(action, {"enabled": True})
        h = app.session.history
        h.add(DICTATED, "words", playback=(h.playback_epoch, b"ab"))
        app.call("/api/history/pause", {"paused": True})
        self.assertEqual(app.call(action, {"enabled": True})[0], 400)
        app.call("/api/history/pause", {"paused": False})
        self.assertIsNone(h.playback_epoch)
        self.assertFalse(h.playable_ids())
