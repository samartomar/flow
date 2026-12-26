"""Exercise playback with fake microphone blocks and a disposable Downloads folder."""
import base64
import io
import os
import threading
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

    def test_failed_deletion_keeps_text_and_playback_available_for_retry(self):
        app = Pumped(self, KEEP)
        h = app.session.history
        h.set_playback(True)
        entry = h.add(DICTATED, "private draft", playback=(h.playback_epoch, b"ab"))
        h.flush()
        with mock.patch.object(Path, "replace", side_effect=PermissionError("locked")):
            for action in ("delete", "clear"):
                status, page = app.call("/api/history/" + action, {"id": entry["id"]})
                self.assertEqual(status, 503)
                self.assertIn("try again", page["error"])
                self.assertEqual(h.get(entry["id"])["text"], "private draft")
                self.assertEqual(h.audio(entry["id"]), b"ab")
                self.assertEqual(h.newest["id"], entry["id"])
        self.assertEqual(app.call("/api/history/delete", {"id": entry["id"]})[0], 200)
        self.assertIsNone(h.audio(entry["id"]))
        self.assertEqual(lines(h), [])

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

    def test_switching_editors_during_one_recording_keeps_the_session_together(self):
        s, history = session(self)
        run = object()
        s.target_app = "Notes"
        s.delivered("One", handsfree_run=run)
        s.target_app = "TextEdit"
        s.delivered("two", handsfree_run=run)
        row, = history.entries()
        self.assertEqual(row["text"], "One two")
        self.assertEqual(row["app"], "multiple apps")

    def test_refused_pin_keeps_the_pending_suffix_and_one_history_entry(self):
        s, h = session(self)
        run = object()
        s.delivered("Sent.", handsfree_run=run)
        for phrase in ("First.", "Second."):
            s.delivered(phrase, "not pasted: no focused editable element",
                        pinned=True, handsfree_run=run)
        self.assertEqual(s.last_handed, "First. Second.")
        entry, = h.entries()
        self.assertEqual(entry["text"], "Sent. First. Second.")
        self.assertEqual(entry["last_phrase"], len(s.last_handed))
        self.assertEqual(entry["how"], "mixed")

    def test_history_only_pauses_share_a_recording(self):
        s, history = session(self)
        run = object()
        for text in ("One", "two"):
            s.delivered(text, local="kept", handsfree_run=run)
        s.delivered("Three", local="kept", handsfree_run=object())
        self.assertEqual([e["text"] for e in history.entries()], ["Three", "One two"])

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

    def test_restart_recovers_only_the_outstanding_part_of_a_recording(self):
        s, h = session(self)
        run = object()
        s.delivered("Already pasted.", handsfree_run=run)
        s.delivered("Recovered.", handsfree_run=run, local="kept")
        s.recovered_handoff("Recovered.")
        for phrase in ("Still here.", "And this."):
            s.delivered(phrase, handsfree_run=run, local="kept")
        self.assertEqual(s.last_handed, "Still here. And this.")
        h.flush()
        restarted, _ = session(self)
        restarted.history = History(h.path, h.profile)
        self.addCleanup(restarted.history.flush)
        row, = restarted.history.entries()
        self.assertEqual(row["text"], "Already pasted. Recovered. Still here. And this.")
        self.assertEqual(restarted.last_handed, s.last_handed)

    def test_restart_limits_pending_words_to_the_retained_history(self):
        s, h = session(self)
        run = object()
        s.delivered("Deleted.", handsfree_run=run, local="kept")
        self.assertTrue(h.remove(h.entries()[0]["id"]))
        for phrase in ("One.", "Two."):
            s.delivered(phrase, handsfree_run=run, local="kept")
        h.flush()
        restarted, _ = session(self)
        restarted.history = History(h.path, h.profile)
        self.addCleanup(restarted.history.flush)
        restarted.history.flush()
        self.assertEqual(restarted.last_handed, "One. Two.")
        self.assertEqual(restarted.history.newest["last_phrase"], len("One. Two."))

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
        h.flush()
        reopened = History(h.path, h.profile)
        self.addCleanup(reopened.flush)
        self.assertEqual(reopened.playable_ids(), {older["id"], newer["id"]})
        self.assertEqual(reopened.audio(older["id"]), b"\xff\x3f")
        self.assertEqual(reopened.audio(newer["id"]), b"\x01\xc0")
        if os.name == "posix":
            wav_path = h.audio_dir / f"{newer['id']}.wav"
            self.assertEqual(wav_path.stat().st_mode & 0o777, 0o600)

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

    def test_handsfree_burst_coalesces_rewrites_and_flushes_cleanly(self):
        h = kept(self)
        run = object()
        with mock.patch.object(h, "_rewrite", wraps=h._rewrite) as rewrite_spy:
            for i in range(5):
                h.add(DICTATED, f"Phrase {i}.", handsfree_run=run, how="pasted")
            h.flush()
        self.assertLessEqual(rewrite_spy.call_count, 2)
        reopened = History(h.path, h.profile)
        self.addCleanup(reopened.flush)
        row, = reopened.entries()
        self.assertEqual(row["text"], "Phrase 0. Phrase 1. Phrase 2. Phrase 3. Phrase 4.")

    def test_revise_phrase_cut_syncs_run_parts_and_single_rewrite_on_take_back(self):
        from flow import history

        h = kept(self)
        run = object()
        with mock.patch.object(history, "MAX_TEXT", 12):
            a = h.add(DICTATED, "hello", handsfree_run=run, how="pasted")
            b = h.add(DICTATED, "world!", handsfree_run=run, how="pasted")
            h.revise(b["id"], text="universe!")
            h.flush()
            self.assertEqual(len(h.get(a["id"])["text"]), 12)
            # Subsequent take-back should use synchronized _run_parts lengths and flush cleanly.
            with mock.patch.object(h, "_rewrite", wraps=h._rewrite) as rewrite_spy:
                h.revise(b["id"], how="taken back")
                h.flush()
                self.assertEqual(rewrite_spy.call_count, 1)
            entries = h.entries()
            self.assertEqual(entries[1]["text"], "hello")
            self.assertEqual(entries[0]["how"], "taken back")

    def test_audio_does_not_block_on_ops_queue(self):
        h = kept(self)
        h.set_playback(True)
        entry = h.add(DICTATED, "words", playback=(h.playback_epoch, b"ab"))
        h.flush()
        gate = threading.Event()
        h._ops.put((gate.wait, (), None))
        try:
            self.assertEqual(h.audio(entry["id"]), b"ab")
        finally:
            gate.set()
            h.flush()

    def test_refined_entries_persist_audio_and_support_playback(self):
        from flow.history import REFINED

        app = Pumped(self, KEEP)
        h = app.session.history
        app.call("/api/history/playback", {"enabled": True})
        pcm = b"\x00\x01\x00\x02\x00\x03\x00\x04"
        entry = h.add(
            REFINED,
            "Polished text.",
            heard="raw text",
            cli="local",
            secs=0.5,
            playback=(h.playback_epoch, pcm),
        )
        h.flush()
        reopened = History(h.path, h.profile)
        self.addCleanup(reopened.flush)
        self.assertIn(entry["id"], reopened.playable_ids())
        self.assertEqual(reopened.audio(entry["id"]), pcm)
        status, audio_res = app.call("/api/history/audio", {"id": entry["id"]})
        self.assertEqual(status, 200)
        wave_bytes = base64.b64decode(audio_res["wav"])
        with wave.open(io.BytesIO(wave_bytes)) as wav:
            self.assertEqual(wav.readframes(4), pcm)
        status, heard = app.call("/api/history/heard", {"id": entry["id"]})
        self.assertEqual(status, 200)
        self.assertTrue(heard["playable"])

    def test_audio_prunes_after_seven_days_and_deletes_on_off_sweep(self):
        h = kept(self)
        h.set_playback(True)
        old = h.add(
            DICTATED,
            "old phrase",
            at=time.time() - 8 * 86400,
            playback=(h.playback_epoch, b"\x01\x02\x03\x04"),
        )
        fresh = h.add(
            DICTATED,
            "fresh phrase",
            at=time.time() - 2 * 86400,
            playback=(h.playback_epoch, b"\x05\x06\x07\x08"),
        )
        h.flush()
        self.assertFalse((h.audio_dir / f"{old['id']}.wav").exists())
        self.assertTrue((h.audio_dir / f"{fresh['id']}.wav").exists())

        # Simulate stale 8-day-old WAV file on disk at startup scan.
        old_wav = h.audio_dir / "deadbeef0001.wav"
        old_wav.write_bytes((h.audio_dir / f"{fresh['id']}.wav").read_bytes())
        stale_ts = time.time() - 8 * 86400
        os.utime(old_wav, (stale_ts, stale_ts))
        reopened = History(h.path, h.profile)
        self.addCleanup(reopened.flush)
        self.assertFalse(old_wav.exists())
        self.assertIn(fresh["id"], reopened.playable_ids())

        # Choosing OFF sweeps remaining WAV files on launch.
        h.profile.history = "off"
        swept = History(h.path, h.profile)
        self.addCleanup(swept.flush)
        self.assertFalse((h.audio_dir / f"{fresh['id']}.wav").exists())
