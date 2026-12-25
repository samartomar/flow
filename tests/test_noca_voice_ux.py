"""Unit tests for NOCA Phase 1 (turn_policy + pre-launch), Phase 2 (noca_snap), and Phase 3 (Pause + Resume)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from flow import noca, noca_overlay, noca_snap, turn_policy
from flow.ui_compact import CompactPill, NOCA_PARTIAL_STABLE_SEC, NOCA_QUIET_BLOCKS


class TurnPolicyTest(unittest.TestCase):
    def test_unfinished_sentence_detects_continuations_and_open_clauses(self):
        # Trailing punctuation & continuations
        self.assertTrue(turn_policy.is_unfinished_sentence("open Calendar and"))
        self.assertTrue(turn_policy.is_unfinished_sentence("search for"))
        self.assertTrue(turn_policy.is_unfinished_sentence("open Notes,"))
        self.assertTrue(turn_policy.is_unfinished_sentence("rename the file called"))
        self.assertTrue(turn_policy.is_unfinished_sentence("the problem is"))
        self.assertTrue(turn_policy.is_unfinished_sentence("tell Anna that"))
        self.assertTrue(turn_policy.is_unfinished_sentence("one of the issues is that"))
        self.assertTrue(turn_policy.is_unfinished_sentence("wait..."))

        # Complete questions, answers, and short phrasal commands stay fast
        self.assertFalse(turn_policy.is_unfinished_sentence("open Calendar"))
        self.assertFalse(turn_policy.is_unfinished_sentence("what is that"))
        self.assertFalse(turn_policy.is_unfinished_sentence("show me where it is"))
        self.assertFalse(turn_policy.is_unfinished_sentence("yes it is"))
        self.assertFalse(turn_policy.is_unfinished_sentence("don't say that"))
        self.assertFalse(turn_policy.is_unfinished_sentence("scroll down"))
        self.assertFalse(turn_policy.is_unfinished_sentence("volume up"))
        self.assertFalse(turn_policy.is_unfinished_sentence("go back"))
        self.assertFalse(turn_policy.is_unfinished_sentence("keep going"))
        self.assertFalse(turn_policy.is_unfinished_sentence("stop"))
        self.assertTrue(turn_policy.is_unfinished_sentence("Open"))
        self.assertTrue(turn_policy.is_unfinished_sentence("Please open"))
        self.assertTrue(turn_policy.is_unfinished_sentence("Click"))
        self.assertFalse(turn_policy.is_unfinished_sentence("scroll down"))

    def test_carrier_commands_and_adaptive_timings(self):
        self.assertTrue(turn_policy.is_carrier_command("send a message"))
        self.assertTrue(turn_policy.is_carrier_command("type hello world"))
        self.assertTrue(turn_policy.is_carrier_command("search for flights"))
        self.assertFalse(turn_policy.is_carrier_command("open Notes"))
        self.assertFalse(turn_policy.is_carrier_command("stop"))

        self.assertEqual(turn_policy.recommended_settle_sec("open Notes", base_sec=0.85), 0.85)
        self.assertGreater(turn_policy.recommended_settle_sec("type hello", base_sec=0.85), 0.85)
        self.assertGreater(
            turn_policy.recommended_settle_sec("open Notes and", base_sec=0.85),
            turn_policy.recommended_settle_sec("type hello", base_sec=0.85),
        )
        self.assertEqual(turn_policy.recommended_hang_blocks("open Notes", base_blocks=9), 9)
        self.assertGreater(turn_policy.recommended_hang_blocks("open Notes and", base_blocks=9), 9)

    def test_match_prelaunch_app_uses_dynamic_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "Applications"
            apps.mkdir()
            (apps / "Calendar.app").mkdir()
            (apps / "FaceTime.app").mkdir()
            dirs = (apps,)
            self.assertEqual(turn_policy.match_prelaunch_app("open Calendar and check tomorrow", search_dirs=dirs), "Calendar")
            self.assertEqual(turn_policy.match_prelaunch_app("please launch face time then", search_dirs=dirs), "FaceTime")
            self.assertIsNone(turn_policy.match_prelaunch_app("open Calendar", search_dirs=dirs))
            self.assertIsNone(turn_policy.match_prelaunch_app("open MissingApp and search", search_dirs=dirs))


class NocaSnapTest(unittest.TestCase):
    def test_wake_word_strip_and_control_word_snapping(self):
        text, reps = noca_snap.snap_noca_utterance("Knox, open Notes")
        self.assertEqual(text, "open Notes")
        self.assertEqual(reps[0]["kind"], "wake")

        text2, reps2 = noca_snap.snap_noca_utterance("Knocka open Calendar")
        self.assertEqual(text2, "open Calendar")
        self.assertEqual(reps2[0]["kind"], "wake")

        # Control word snapping for standalone / lead utterances
        text3, reps3 = noca_snap.snap_noca_utterance("stairs", kind="task")
        self.assertEqual(text3, "steer")
        self.assertEqual(reps3[0]["kind"], "control")

        text4, _reps4 = noca_snap.snap_noca_utterance("stair to the right", kind="steer")
        self.assertEqual(text4, "steer to the right")

        # Prose payloads must NEVER be mangled!
        text5, reps5 = noca_snap.snap_noca_utterance("type walk up the stairs", kind="task")
        self.assertEqual(text5, "type walk up the stairs")
        self.assertEqual(reps5, [])

    def test_app_slot_snapping_respects_domains_and_generic_nouns(self):
        apps = ["Calendar", "FaceTime", "Contacts", "Notes", "Safari", "TextEdit"]
        text, reps = noca_snap.snap_noca_utterance("open face thyme", app_names=apps)
        self.assertEqual(text, "open FaceTime")
        self.assertEqual(reps[0]["kind"], "app")

        text2, _ = noca_snap.snap_noca_utterance("launch calender and check today", app_names=apps)
        self.assertEqual(text2, "launch Calendar and check today")

        # Exact match, domains, and generic nouns stay untouched.
        for unchanged in ("open Notes", "open amazon.co.in", "open new tab", "open file", "type open calender"):
            out, out_reps = noca_snap.snap_noca_utterance(unchanged, app_names=apps)
            self.assertEqual(out, unchanged)
            self.assertEqual(out_reps, [])

        # Dissimilar first letter must not snap "notebook" to "Font Book".
        out_nb, reps_nb = noca_snap.snap_noca_utterance("Open notebook.", app_names=["Font Book", "Notes", "TextEdit"])
        self.assertEqual(out_nb, "Open notebook.")
        self.assertEqual(reps_nb, [])


class PauseAndResumeTest(unittest.TestCase):
    def test_is_resume_phrase(self):
        for yes in ("continue", "Resume", "keep going", "ok please carry on", "noca, pick up where you left off", "go ahead"):
            self.assertTrue(noca.is_resume_phrase(yes), yes)
        for no in ("stop", "open Notes", "search for continue buttons", ""):
            self.assertFalse(noca.is_resume_phrase(no), no)

    def test_manager_pause_and_resume_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=True, noca_talkback=False,
                noca_continuous=True, noca_debug_log=True,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            with mgr._lock:
                mgr._task = {
                    "task_id": "t-pause",
                    "query": "Fill out the form",
                    "status": "running",
                    "steps": [
                        {"id": "s1", "label": "Open form", "status": "completed"},
                        {"id": "s2", "label": "Type email", "status": "active"},
                    ],
                    "auto_approve_run": True,
                }
            paused_snap = mgr.pause_task(reason="mouse_move")
            self.assertEqual(paused_snap["task"]["status"], "paused")
            self.assertIn("Resume", paused_snap["task"]["action_label"])
            self.assertIsNotNone(mgr._paused_context)
            self.assertEqual(mgr._paused_context["completed_steps"], ["Open form"])

            with mock.patch.object(mgr, "start_task", return_value={"ok": True}) as start_mock:
                mgr.resume_paused_task()
            start_mock.assert_called_once()
            sent_query = start_mock.call_args.args[0]
            self.assertIn("Fill out the form", sent_query)
            self.assertIn("Re-check the current screen before acting.", sent_query)
            self.assertIn("Open form", sent_query)
            self.assertIsNone(mgr._paused_context)

            # Second resume without a paused task raises cleanly.
            with self.assertRaises(RuntimeError):
                mgr.resume_paused_task()

            # Repeated pause/resume cycles never stack the pause NOTE.
            with mgr._lock:
                mgr._paused_context = {
                    "task_id": "t-stack",
                    "query": (
                        "Open Notes\n\nNOTE: The user paused to use the mouse, then asked you to continue. "
                        "Re-check the current screen before acting.\n\n"
                        "NOTE: The user paused to use the mouse, then asked you to continue. "
                        "Re-check the current screen before acting."
                    ),
                    "completed_steps": [],
                    "auto_approve": True,
                    "paused_at": time.monotonic(),
                }
            with mock.patch.object(mgr, "start_task", return_value={"ok": True}) as start_mock2:
                mgr.resume_paused_task()
            deduped = start_mock2.call_args.args[0]
            self.assertEqual(deduped.count("NOTE: The user paused to use the mouse"), 1)
            self.assertTrue(deduped.startswith("Open Notes\n\nNOTE:"))

            # Resuming a bare filler query fails cleanly instead of hitting the LLM.
            with mgr._lock:
                mgr._paused_context = {
                    "task_id": "t-filler",
                    "query": "Okay.",
                    "completed_steps": [],
                    "auto_approve": True,
                    "paused_at": time.monotonic(),
                }
            with self.assertRaisesRegex(RuntimeError, "Nothing to resume"):
                mgr.resume_paused_task()

    def test_overlay_controller_dispatches_pause_and_resume_events(self):
        events: list[tuple[str, str]] = []
        ctrl = noca_overlay.NocaOverlayController(
            enabled=True,
            on_pause=lambda r: events.append(("pause", r)),
            on_resume=lambda: events.append(("resume", "")),
        )

        class FakeProc:
            def __init__(self, lines):
                self.stdout = iter(lines)

        ctrl._read_loop(FakeProc([
            json.dumps({"event": "paused", "reason": "mouse_move"}) + "\n",
            json.dumps({"event": "resume_clicked"}) + "\n",
        ]))
        self.assertEqual(events, [("pause", "mouse_move"), ("resume", "")])

        sent: list[dict] = []
        ctrl._ensure_started = lambda: True  # type: ignore[method-assign]
        ctrl._send = sent.append  # type: ignore[method-assign]
        ctrl.update_state(active=True, status="paused", query="Open Notes")
        self.assertFalse(sent[-1]["glow"])
        self.assertFalse(sent[-1]["takeover_enabled"])
        self.assertEqual(sent[-1]["status"], "paused")

    def test_pill_pause_resume_and_unfinished_sentence_hold(self):
        states = []
        calls = []
        said = []
        fake_overlay = SimpleNamespace(update_state=lambda **kw: states.append(kw), hide=lambda: None)
        task_state = {"task": {"task_id": "t1", "status": "running", "query": "Open Notes"}}

        def fake_pause(reason="mouse"):
            calls.append(("pause", reason))
            task_state["task"] = {"task_id": "t1", "status": "paused", "query": "Open Notes", "action_label": 'Paused — click Resume or say "continue"'}
            return task_state

        def fake_resume():
            calls.append(("resume", ""))
            task_state["task"] = {"task_id": "t1", "status": "planning", "query": "Open Notes"}
            return task_state

        mgr = SimpleNamespace(
            snapshot=lambda: task_state,
            pause_task=fake_pause,
            resume_paused_task=fake_resume,
        )
        pill = SimpleNamespace(
            _noca_continuous_active=True,
            _noca_continuous_handled="t1:running",
            _hold_words="",
            _noca_manager=lambda: mgr,
            _uses_native_noca_hud=lambda: True,
            _ensure_noca_overlay=lambda: fake_overlay,
            _hide_noca_overlay=lambda: None,
            _noca_pill_frame=lambda: None,
            _log_noca=lambda *_a, **_kw: None,
            _say=said.append,
            _sync_noca_card=lambda force=False: None,
            _sync_noca_overlay=lambda m, t: CompactPill._sync_noca_overlay(pill, m, t),
        )
        CompactPill._handle_noca_overlay_pause(pill, "mouse_move")
        self.assertEqual(calls, [("pause", "mouse_move")])
        self.assertTrue(pill._noca_continuous_active)
        self.assertEqual(states[-1]["status"], "paused")
        self.assertFalse(states[-1]["glow"])

        CompactPill._handle_noca_overlay_resume(pill)
        self.assertEqual(calls[-1], ("resume", ""))
        self.assertEqual(states[-1]["status"], "planning")

        # Unfinished sentence holds on Path 1 until extended settle window passes.
        finished = []
        now = time.monotonic()
        draft = SimpleNamespace(text="open Calendar and", revision=1)
        gate = SimpleNamespace(speaking=False, quiet_blocks=0)
        session = SimpleNamespace(
            speaking=False, busy=False, draft=draft, gate=gate,
            worker=SimpleNamespace(results_waiting=False),
        )
        pill_voice = SimpleNamespace(
            session=session,
            _noca_capture="task",
            _noca_continuous_capture=True,
            _noca_continuous_active=True,
            _press_talking=True,
            _send_pending=False,
            _draft_at_hold="",
            _hold_words="open Calendar and",
            _noca_last_draft_rev=1,
            _noca_draft_changed_at=now - (NOCA_PARTIAL_STABLE_SEC + 0.1),
            _noca_partial_text="open calendar and",
            _noca_partial_since=now - (NOCA_PARTIAL_STABLE_SEC + 0.1),
            _noca_prelaunched_app="",
            _noca_listen_since=now,
            _noca_was_speaking=False,
            _noca_speak_ended_at=0.0,
            _noca_manager=lambda: None,
            _finish_noca_continuous_capture=lambda send=False, speculative_text="": finished.append(send),
        )
        with mock.patch("flow.ui_compact.time.monotonic", return_value=now):
            CompactPill._pump_noca_continuous(pill_voice)
        self.assertEqual(finished, [])
        self.assertGreater(NOCA_QUIET_BLOCKS, 0)

        # Once the extended unfinished-sentence window elapses, it commits cleanly.
        pill_voice._noca_draft_changed_at = now - 3.0
        with mock.patch("flow.ui_compact.time.monotonic", return_value=now):
            CompactPill._pump_noca_continuous(pill_voice)
        self.assertEqual(finished, [True])

        # Path 1 holds bare leading verb ("Open") and carrier commands ("type hello") until settle elapses.
        for phrase in ("Open", "type hello"):
            held_fin: list[bool] = []
            pv = SimpleNamespace(
                session=SimpleNamespace(
                    speaking=False, busy=False,
                    draft=SimpleNamespace(text=phrase, revision=2),
                    gate=SimpleNamespace(speaking=False, quiet_blocks=0),
                    worker=SimpleNamespace(results_waiting=False),
                ),
                _noca_capture="task",
                _noca_continuous_capture=True,
                _noca_continuous_active=True,
                _press_talking=True,
                _send_pending=False,
                _draft_at_hold="",
                _hold_words=phrase,
                _noca_last_draft_rev=2,
                _noca_draft_changed_at=now - 0.5,
                _noca_partial_text=phrase.lower(),
                _noca_partial_since=now - 0.5,
                _noca_prelaunched_app="",
                _noca_listen_since=now,
                _noca_was_speaking=False,
                _noca_speak_ended_at=0.0,
                _noca_manager=lambda: None,
                _finish_noca_continuous_capture=lambda send=False, speculative_text="": held_fin.append(send),
            )
            with mock.patch("flow.ui_compact.time.monotonic", return_value=now):
                CompactPill._pump_noca_continuous(pv)
            self.assertEqual(held_fin, [], phrase)


if __name__ == "__main__":
    unittest.main()
