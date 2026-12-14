"""Exercise playback with fake microphone blocks and a disposable Downloads folder."""
import base64
import io
import os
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

    def test_handsfree_pauses_share_one_history_entry(self):
        from test_ui_compact import panel_pill

        s, h = session(self)
        h.set_playback(True)
        p = panel_pill(armed=False)
        p.session = s
        p._mic_reserved = lambda: False
        pasted = []

        def paste(text, typed=False):
            pasted.append(text)
            p._handed_over(text)

        p._deliver = paste
        with mock.patch.object(s, "start"):
            p._toggle()
            for text, sample in [("First phrase.", .5), ("Second phrase.", -.5)]:
                s._route(text, record=self.capture(s, sample))
                if sample < 0:
                    # The last phrase settles after the user pressed Stop.
                    p._handsfree = False
                    p._handsfree_tail = p._send_pending = True
                    p._pump_send()
                else:
                    p._pump_handsfree()
            self.assertEqual(pasted, ["First phrase.", "Second phrase."])
            entry, = h.entries()
            self.assertEqual(entry["text"], "First phrase. Second phrase.")
            self.assertEqual(entry["words"], 4)
            self.assertEqual(h.audio(entry["id"]), b"\xff\x3f\x01\xc0")
            self.assertEqual(h.get(entry["id"]), entry)
            self.assertEqual(h.entries(query="Second"), [entry])
            p._toggle()
            s._route("Next session.", record=self.capture(s, .25))
            p._land_handsfree()
            self.assertEqual(len(h.entries()), 2)
            reopened = History(h.path, h.profile)
            self.addCleanup(reopened.flush)
            self.assertEqual(reopened.entries()[1]["text"], entry["text"])
            self.assertTrue(h.remove(entry["id"]))
            self.assertEqual([e["text"] for e in h.entries()], ["Next session."])

    def test_home_and_history_share_one_replayable_handsfree_row(self):
        app = Pumped(self, KEEP)
        h = app.session.history
        run = object()
        app.call("/api/history/playback", {"enabled": True})
        for phrase, pcm in [("First.", b"ab"), ("Next.", b"cd")]:
            h.add(DICTATED, phrase, handsfree_run=run, how="pasted", app="Notes",
                  playback=(h.playback_epoch, pcm))
        h.flush()
        _, home = app.call("/api/home", method="GET")
        _, page = app.call("/api/history/list")
        self.assertEqual(home["stats"]["today_count"], 1)
        for row, in (home["recent"], page["entries"]):
            self.assertEqual(row["text"], "First. Next.")
            self.assertTrue(row["playable"])
        self.assertEqual(len(lines(h)), 1)
        body = {"id": home["recent"][0]["id"]}
        data = app.call("/api/history/audio", body)[1]
        with wave.open(io.BytesIO(base64.b64decode(data["wav"]))) as wav:
            self.assertEqual(wav.readframes(wav.getnframes()), b"abcd")

    def test_restart_pastes_only_the_last_handoff(self):
        s, h = session(self)
        run = object()
        for phrase in ("First.", "Last."):
            h.add(DICTATED, phrase, handsfree_run=run, how="pasted")
        h.flush()
        s.history = History(h.path, h.profile)
        s.history.entries()
        self.assertEqual(s.last_handed, "Last.")

    def test_partial_playback_and_deletion_during_handsfree(self):
        h = kept(self)
        run = object()
        first = h.add(DICTATED, "Before playback", handsfree_run=run)
        h.set_playback(True)
        h.add(DICTATED, "After playback", handsfree_run=run, playback=(h.playback_epoch, b"ab"))
        self.assertFalse(h.audio(first["id"]))
        self.assertTrue(h.remove(first["id"]))
        h.add(DICTATED, "After deletion", handsfree_run=run, playback=(h.playback_epoch, b"cd"))
        row, = h.entries()
        self.assertEqual(row["text"], "After deletion")
        self.assertEqual(h.audio(row["id"]), b"cd")

    def test_handsfree_voice_edits_change_only_the_intended_phrase(self):
        h = kept(self)
        run = object()
        first, second = [h.add(DICTATED, text, handsfree_run=run, how="pasted")
                         for text in ("One.", "Two.")]
        h.revise(second["id"], text="Updated second.")
        self.assertEqual(h.get(first["id"])["text"], "One. Updated second.")
        self.assertEqual(h.get(first["id"])["how"], "pasted, then changed")
        h.revise(second["id"], how="taken back")
        withdrawn, active = h.entries()
        self.assertEqual((withdrawn["how"], withdrawn["text"]), ("taken back", "Updated second."))
        self.assertEqual(active["text"], "One.")
        h.add(DICTATED, "Three.", handsfree_run=run, how="pasted")
        h.revise(first["id"], text="Updated first.")
        self.assertEqual(h.get(first["id"])["text"], "Updated first. Three.")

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
        h.set_playback(False)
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
                # Windows permissions are inherited ACLs, not Unix mode bits.
                if os.name == "posix":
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
        self.assertIsNotNone(h.playback_epoch)
        self.assertFalse(h.playable_ids())
