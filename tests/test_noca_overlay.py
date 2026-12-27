"""Unit tests for NOCA overlay event parsing, per-role config routing, replan steering, takeover, and voice hardening."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from flow import noca, noca_overlay
from flow.ui_compact import CompactPill, NOCA_PARTIAL_STABLE_SEC, NOCA_SPEAK_TAIL_SEC


def _init_tasks_db(db_path: Path, task_id: str, *, status: str = "running", plan: dict | None = None, used: int = 3) -> None:
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, query TEXT NOT NULL, mode TEXT NOT NULL, "
        "status TEXT NOT NULL, plan TEXT NOT NULL DEFAULT '[]', used_requests INTEGER NOT NULL DEFAULT 0, "
        "revision INTEGER NOT NULL DEFAULT 0, final TEXT, owner TEXT)"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS steps (task_id TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL, "
        "result TEXT NOT NULL, PRIMARY KEY(task_id, id, revision))"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, "
        "kind TEXT NOT NULL, payload TEXT NOT NULL)"
    )
    con.execute(
        "INSERT OR REPLACE INTO tasks(id, query, mode, status, plan, used_requests) VALUES(?,?,?,?,?,?)",
        (task_id, "Open Calculator and compute 789 + 146", "sequential", status, json.dumps(plan or {}), used),
    )
    con.commit()
    con.close()


def _append_event(db_path: Path, task_id: str, kind: str, payload: dict) -> None:
    con = sqlite3.connect(db_path)
    con.execute(
        "INSERT INTO events(task_id, kind, payload) VALUES(?,?,?)",
        (task_id, kind, json.dumps(payload)),
    )
    con.commit()
    con.close()


def _mark_step_completed(db_path: Path, task_id: str, step_id: str, revision: int = 1) -> None:
    con = sqlite3.connect(db_path)
    con.execute(
        "INSERT OR REPLACE INTO steps(task_id, id, revision, result) VALUES(?,?,?,?)",
        (task_id, step_id, revision, json.dumps({"status": "completed"})),
    )
    con.commit()
    con.close()


class NocaOverlayTrackerTest(unittest.TestCase):
    def test_checklist_and_ax_ref_batch_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tasks.sqlite3"
            plan = {
                "steps": [
                    {"id": "launch_calculator", "profile": "terminal_use"},
                    {"id": "enter_expression", "profile": "computer_use"},
                    {"id": "verify_result", "profile": "computer_use"},
                ]
            }
            _init_tasks_db(db, "t1", status="running", plan=plan, used=4)
            _mark_step_completed(db, "t1", "launch_calculator", revision=2)
            _append_event(db, "t1", "progress", {"started_steps": ["enter_expression"]})
            _append_event(db, "t1", "audit", {
                "phase": "executor", "step_id": "enter_expression", "event": "tool_finished",
                "tool": "accessibility", "call_id": "c-ax",
                "result": {
                    "ok": True,
                    "data": {
                        "state": {
                            "header": {"state_id": "s-ax-1"},
                            "outline": [
                                {
                                    "ref": "@e1", "role": "window",
                                    "name": {"status": "present", "value": "Calculator"},
                                    "bounds": {"x": 0.0, "y": 100.0, "width": 230.0, "height": 400.0},
                                    "focused": False,
                                },
                                {
                                    "ref": "@e20", "role": "button",
                                    "name": {"status": "present", "value": "7"},
                                    "bounds": {"x": 10.0, "y": 200.0, "width": 50.0, "height": 40.0},
                                    "focused": False,
                                },
                                {
                                    "ref": "@e21", "role": "button",
                                    "name": {"status": "present", "value": "8"},
                                    "bounds": {"x": 65.0, "y": 200.0, "width": 50.0, "height": 40.0},
                                    "focused": False,
                                },
                            ],
                        }
                    },
                },
            })
            _append_event(db, "t1", "audit", {
                "phase": "executor", "step_id": "enter_expression", "event": "tool_started",
                "tool": "computer_action", "call_id": "c-act-1",
                "arguments": {
                    "state_id": "s-ax-1",
                    "actions": [
                        {"action": "press", "target": {"ref": "@e20"}},
                        {"action": "press", "target": {"ref": "@e21"}},
                    ],
                },
            })

            tracker = noca_overlay.NocaOverlayTracker()
            snap = tracker.poll(db, "t1")
            self.assertIsNotNone(snap)
            self.assertEqual([s["status"] for s in snap["steps"]], ["completed", "active", "pending"])
            self.assertEqual(snap["steps"][0]["label"], "Launch calculator")
            self.assertEqual(len(snap["actions"]), 1)
            cue = snap["actions"][0]
            self.assertEqual(cue["kind"], "press")
            self.assertEqual(cue["x"], 35.0)
            self.assertEqual(cue["y"], 220.0)
            self.assertEqual(cue["rect"], [10.0, 200.0, 50.0, 40.0])
            self.assertEqual(cue["label"], 'Press "7"')
            self.assertEqual(len(cue["sequence"]), 2)
            self.assertEqual(cue["sequence"][1]["x"], 90.0)

            # Second poll with no new events returns empty actions list (incremental cursor).
            snap2 = tracker.poll(db, "t1")
            self.assertEqual(snap2["actions"], [])

    def test_visual_grid_transform_region_focused_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tasks.sqlite3"
            _init_tasks_db(db, "t2", status="running", used=2)
            _append_event(db, "t2", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_finished",
                "tool": "computer", "call_id": "c-shot",
                "result": {
                    "ok": True,
                    "data": {
                        "state": {
                            "header": {"state_id": "s-vis-1"},
                            "geometry": {
                                "image_width_px": 2000,
                                "image_height_px": 1000,
                                "display_scale": 2.0,
                                "capture_to_desktop_transform": {
                                    "a": 0.5, "b": 0.0, "c": 0.0, "d": 0.5, "tx": 0.0, "ty": 0.0,
                                },
                            },
                        }
                    },
                },
            })
            # 1) capture_px point on 0..1000 grid -> (1000, 500) px -> (500, 250) desktop
            _append_event(db, "t2", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_started",
                "tool": "computer_action", "call_id": "c-pt",
                "arguments": {
                    "state_id": "s-vis-1",
                    "actions": [{"action": "click", "target": {"point": {"space": "capture_px", "x": 500, "y": 500}}}],
                },
            })
            # 2) region target
            _append_event(db, "t2", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_started",
                "tool": "computer_action", "call_id": "c-reg",
                "arguments": {
                    "state_id": "s-vis-1",
                    "actions": [{"action": "click", "target": {"region": {
                        "space": "desktop_px", "x": 100, "y": 200, "width": 80, "height": 40, "anchor": "center",
                    }}}],
                },
            })
            # 3) window bounds + focused typing
            _append_event(db, "t2", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_finished",
                "tool": "accessibility", "call_id": "c-win",
                "result": {
                    "ok": True,
                    "data": {
                        "roots": [{
                            "root_id": "r1", "focused": True, "active": True,
                            "bounds": {"x": 200.0, "y": 100.0, "width": 400.0, "height": 300.0},
                        }]
                    },
                },
            })
            _append_event(db, "t2", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_started",
                "tool": "computer_action", "call_id": "c-type",
                "arguments": {
                    "state_id": "s-ax-missing",
                    "actions": [{"action": "type_text", "target": {"focused": True}, "text": "Hello"}],
                },
            })
            # 4) tool_finished fallback with desktop_coordinates when tool_started wasn't emitted
            _append_event(db, "t2", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_finished",
                "tool": "computer_action", "call_id": "c-fb",
                "result": {
                    "ok": True,
                    "data": {
                        "results": [{
                            "action": "click",
                            "execution": {"desktop_coordinates": {"x": 321, "y": 654}},
                        }]
                    },
                },
            })

            snap = noca_overlay.NocaOverlayTracker().poll(db, "t2")
            self.assertEqual(len(snap["actions"]), 5)
            pt_cue, reg_cue, win_move_cue, type_cue, fb_cue = snap["actions"]
            self.assertEqual(win_move_cue["kind"], "move")
            self.assertEqual((pt_cue["x"], pt_cue["y"]), (500.0, 250.0))
            self.assertEqual((reg_cue["x"], reg_cue["y"]), (140.0, 220.0))
            self.assertEqual(reg_cue["rect"], [100.0, 200.0, 80.0, 40.0])
            self.assertEqual(type_cue["label"], "Type text")
            self.assertEqual((type_cue["x"], type_cue["y"]), (400.0, 250.0))
            self.assertEqual((fb_cue["x"], fb_cue["y"]), (321.0, 654.0))


class NocaRoleConfigTest(unittest.TestCase):
    def test_resolve_role_models_routes_separate_fast_model_only(self):
        splash_vision = {
            "id": "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K",
            "base_url": "http://127.0.0.1:18870/v1",
            "context_window": 131072,
            "vision": True,
            "source": "splash",
            "reasoning_efforts": ["low", "medium", "high"],
        }
        same_splash_small = {
            "id": "spark-x2.6-4b",
            "base_url": "http://127.0.0.1:18870/v1",
            "context_window": 65536,
            "vision": False,
            "source": "splash",
        }
        ollama_small = {
            "id": "qwen3-4b:q4_k",
            "base_url": "http://127.0.0.1:11434/v1",
            "context_window": 32768,
            "vision": False,
            "source": "ollama",
        }

        # Guardrail: same Splash broker port MUST NOT split roles (prevents model eviction!).
        same_port_routes = noca.resolve_role_models(splash_vision, [splash_vision, same_splash_small])
        self.assertEqual(set(m["id"] for m in same_port_routes.values()), {splash_vision["id"]})

        # Distinct endpoint fast model IS routed to planner / terminal_use / browser_use.
        split_routes = noca.resolve_role_models(splash_vision, [splash_vision, same_splash_small, ollama_small])
        self.assertEqual(split_routes["computer_use"]["id"], splash_vision["id"])
        self.assertEqual(split_routes["vision"]["id"], splash_vision["id"])
        self.assertEqual(split_routes["default"]["id"], splash_vision["id"])
        self.assertEqual(split_routes["planner"]["id"], ollama_small["id"])
        self.assertEqual(split_routes["terminal_use"]["id"], ollama_small["id"])
        self.assertEqual(split_routes["browser_use"]["id"], ollama_small["id"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ca = root / "ca.pem"
            ca.write_text("ca", encoding="utf-8")
            cfg = root / "agent.toml"
            noca.write_agent_config(cfg, root / "state", ca, splash_vision, role_models=split_routes)
            body = cfg.read_text(encoding="utf-8")
            self.assertIn('[models.terminal_use]\nmodel = "qwen3-4b:q4_k"', body)
            self.assertIn('[models.computer_use]\nmodel = "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K"', body)
            self.assertIn("stream = true", body)
            self.assertIn("request_timeout_seconds = 180", body)
            self.assertIn("context_compaction_tokens = 91422", body)


class NocaReplanAndVoiceTest(unittest.TestCase):
    def test_replan_task_retries_invalid_state_and_resumes_awaiting_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "creds").mkdir(parents=True)
            (root / "creds" / "service-auth-token").write_text("tok\n", encoding="utf-8")
            mgr = noca.NocaManager(root=root)
            mgr._task = {
                "task_id": "flow-steer1",
                "query": "open calculator",
                "status": "awaiting_input",
                "auto_approve_run": True,
                "pending_request": {"id": "req-1"},
                "revision": 1,
            }
            calls = []
            resumed = threading.Event()

            def fake_ctrl(args, _token, timeout=15.0):
                calls.append(args)
                if len(calls) == 1:
                    return {"ok": False, "error": {"code": "invalid_control_state", "message": "planning"}}
                return {"ok": True, "data": {}}

            def fake_spawn(task_id, args, *, auto_approve_run):
                calls.append(("spawn", task_id, args, auto_approve_run))
                resumed.set()

            with (
                mock.patch.object(mgr, "_run_control_cli", side_effect=fake_ctrl),
                mock.patch.object(mgr, "_spawn_loop", side_effect=fake_spawn),
                mock.patch.object(noca.time, "sleep", return_value=None),
            ):
                mgr.replan_task("Use Notes instead")
                self.assertTrue(resumed.wait(timeout=2.0))

            self.assertEqual(calls[0][:4], ["replan", "--task-id", "flow-steer1", "--message"])
            self.assertEqual(calls[1], ["replan", "--task-id", "flow-steer1", "--message", "Use Notes instead"])
            self.assertEqual(calls[2], ("spawn", "flow-steer1", ["resume", "--task-id", "flow-steer1"], True))

    def test_spoken_feedback_and_echo_suppression(self):
        self.assertEqual(
            noca.format_spoken_feedback("step", "launch_calculator_app_and_focus_window_now_please"),
            "launch_calculator_app_and_focus_window_now_please",
        )
        self.assertEqual(
            noca.format_spoken_feedback("step", "one two three four five six seven eight nine ten"),
            "one two three four five six seven eight",
        )
        self.assertEqual(
            noca.format_spoken_feedback("result", "Opened `/Users/samar/tmp/note.txt` and **typed** Hello. Everything verified."),
            "Opened note.txt and typed Hello. Everything verified.",
        )
        self.assertTrue(noca.is_tts_echo("approve or deny this action", "Approve or deny this action.", 0.5))
        self.assertFalse(noca.is_tts_echo("approve or deny this action", "Approve or deny this action.", 8.0))
        self.assertFalse(noca.is_tts_echo("stop", "Say approve, approve all, deny, or stop.", 0.4))
        self.assertFalse(noca.is_tts_echo("open calculator", "Task completed.", 0.3))
        self.assertGreaterEqual(NOCA_SPEAK_TAIL_SEC, 0.5)

    def test_draft_stability_fallback_and_escape_takeover_and_steer(self):
        # 1) Path 3: final draft settled under room noise while gate stays open -> auto-sends.
        sent = []
        pill = SimpleNamespace(
            _noca_capture="task",
            _noca_continuous_capture=True,
            _noca_continuous_active=True,
            _press_talking=True,
            _send_pending=False,
            _hold_words="",
            _draft_at_hold="",
            _noca_last_draft_rev=1,
            _noca_listen_since=time.monotonic(),
            _noca_draft_changed_at=time.monotonic() - (NOCA_PARTIAL_STABLE_SEC + 0.1),
            _noca_partial_text="",
            _noca_partial_since=None,
            _noca_was_speaking=False,
            _noca_speak_ended_at=0.0,
            session=SimpleNamespace(
                speaking=False,
                busy=True,
                draft=SimpleNamespace(revision=1, text="open textedit"),
                gate=SimpleNamespace(speaking=True),
                worker=SimpleNamespace(results_waiting=False),
            ),
            _finish_noca_continuous_capture=lambda send: sent.append(send),
        )
        CompactPill._pump_noca_continuous(pill)
        self.assertEqual(sent, [True])

        # 2) Escape aborts active NOCA task even when mic is NOT capturing.
        events = []
        mgr = SimpleNamespace(
            snapshot=lambda: {"busy": True},
            stop_task=lambda: events.append("stop_task"),
        )
        esc_pill = SimpleNamespace(
            transform_job=None,
            _dictation_target=None,
            _clear_landing=lambda: None,
            _press_talking=False,
            _click_utterance=False,
            _noca_continuous_active=False,
            _noca_manager=lambda: mgr,
            _stop_noca_continuous=lambda msg="": events.append(("stop_cont", msg)),
            _hide_noca_overlay=lambda: events.append("hide_overlay"),
            _sync_noca_card=lambda force=False: events.append(("sync", force)),
            _close_panel=lambda: events.append("close_panel"),
        )
        CompactPill._cancel(esc_pill)
        self.assertEqual(events, [("stop_cont", "NOCA stopped"), "stop_task", "hide_overlay", ("sync", False)])

        # 3) Steer voice utterance calls mgr.replan_task instead of start_task.
        steer_calls = []
        steer_mgr = SimpleNamespace(
            talkback=True,
            replan_task=lambda msg: steer_calls.append(("replan", msg)),
            stop_task=lambda: steer_calls.append("stop"),
            snapshot=lambda: {"busy": True},
        )
        steer_pill = SimpleNamespace(
            _send_pending=True,
            _ask_pending=False,
            _send_since=None,
            _click_window=None,
            _handsfree_tail=False,
            _noca_capture="steer",
            _noca_reply_request_id="",
            _noca_continuous_capture=True,
            _noca_continuous_active=True,
            _noca_last_spoken="",
            _noca_speak_ended_at=0.0,
            _noca_was_speaking=False,
            _noca_notice="",
            panel_flows=True,
            session=SimpleNamespace(
                busy=False,
                worker=SimpleNamespace(results_waiting=False),
                speaker=SimpleNamespace(say=lambda t: steer_calls.append(("say", t))),
            ),
            _take_noca_utterance=lambda: "use notes instead",
            _restore_click_mode=lambda: None,
            _noca_manager=lambda: steer_mgr,
            _sync_noca_card=lambda force=False: None,
            _stop_noca_continuous=lambda msg="": steer_calls.append(("stop_cont", msg)),
            _hide_noca_overlay=lambda: steer_calls.append("hide"),
        )
        CompactPill._pump_send(steer_pill)
        self.assertEqual(steer_calls, [("replan", "use notes instead"), ("say", "Redirecting task.")])

    def test_fast_text_regex_and_same_base_url_guardrail(self):
        splash_vision = {
            "id": "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K",
            "base_url": "http://127.0.0.1:18870/v1",
            "context_window": 131072,
            "vision": True,
            "source": "custom",  # reproduces Samar's live profile.noca_endpoint bug!
        }
        qwen_4bit = {
            "id": "ukisai/Swift-Qwen4-35B-A3B-MLX-4bit",
            "base_url": "http://127.0.0.1:18870/v1",
            "context_window": 131072,
            "vision": False,
            "source": "custom",
        }
        spark_same_port = {
            "id": "spark-x2.6-4b",
            "base_url": "http://127.0.0.1:18870/v1",
            "context_window": 65536,
            "vision": False,
            "source": "custom",
        }
        qwen_4bit_other_port = {**qwen_4bit, "base_url": "http://127.0.0.1:11434/v1"}

        self.assertFalse(noca._is_fast_text_model(qwen_4bit))
        self.assertTrue(noca._is_fast_text_model(spark_same_port))
        # Must NEVER split across same base_url even when source="custom".
        same_port = noca.resolve_role_models(splash_vision, [splash_vision, qwen_4bit, spark_same_port])
        self.assertEqual({m["id"] for m in same_port.values()}, {splash_vision["id"]})
        # Even on another port, MLX-4bit is NOT mistaken for a 4B small model.
        other_port = noca.resolve_role_models(splash_vision, [splash_vision, qwen_4bit_other_port])
        self.assertEqual({m["id"] for m in other_port.values()}, {splash_vision["id"]})

    def test_native_hud_suppresses_bottom_pill_card_except_notices_and_approvals(self):
        closed = []
        drawn = []

        def run_sync(*, task=None, notice=""):
            mgr = SimpleNamespace(
                snapshot=lambda: {"revision": 2, "task": task},
                talkback=False,
            )
            pill = SimpleNamespace(
                _noca_manager=lambda: mgr,
                _noca_revision=-1,
                _noca_notice=notice,
                _panel_mode="noca-task",
                _panel_open=True,
                _card_title="",
                _panel_heard="",
                _panel_result="",
                _speak_noca_event=lambda *_a: None,
                _uses_native_noca_hud=lambda: True,
                _close_panel=lambda: closed.append(True),
                _sync_shell=lambda: None,
                _draw=lambda: drawn.append(True),
            )
            CompactPill._sync_noca_card(pill, force=True)
            return pill

        # Running -> suppressed (closes panel, no redundant bottom card)
        run_sync(task={"task_id": "t1", "status": "running", "query": "Open Calculator", "step_label": "Launching"})
        self.assertEqual(len(closed), 1)

        # Succeeded -> suppressed
        run_sync(task={"task_id": "t1", "status": "succeeded", "query": "Open Calculator", "conclusion": "Done."})
        self.assertEqual(len(closed), 2)

        # Awaiting input -> suppressed on bottom pill because Top Command Bar renders inline Allow/Deny.
        p_wait = run_sync(task={
            "task_id": "t1", "status": "awaiting_input", "query": "Send email",
            "pending_request": {"id": "r1", "kind": "approval", "title": "Approve click", "detail": "Click Send"},
        })
        self.assertEqual(len(closed), 3)
        self.assertEqual(p_wait._card_title, "Approve click")

        # Notice (e.g. Install NOCA) -> STILL opens card
        p_notice = run_sync(task=None, notice="Install NOCA first.")
        self.assertEqual(len(closed), 3)
        self.assertEqual(p_notice._panel_result, "Install NOCA first.")

    def test_debug_log_writes_and_rotates_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=False, noca_talkback=False,
                noca_continuous=False, noca_debug_log=False,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            mgr._native_ctrl = None
            self.addCleanup(mgr.close)
            mgr.log_event("voice_commit", text="should not be written")
            self.assertFalse(mgr.debug_log_path.exists())

            mgr.configure(debug_log=True)
            self.assertTrue(mgr.debug_log_path.is_file())
            mgr.log_event("voice_commit", kind_detail="task", text="open calculator")
            lines = mgr.debug_log_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertGreaterEqual(len(lines), 2)
            last = json.loads(lines[-1])
            self.assertEqual(last["kind"], "voice_commit")
            self.assertEqual(last["text"], "[text omitted]")

            # Verify rotation past DEBUG_LOG_MAX_BYTES
            with mock.patch.object(noca, "DEBUG_LOG_MAX_BYTES", 50):
                mgr.log_event("hud_takeover", reason="escape")
            self.assertTrue(mgr.debug_log_path.with_name("flow-noca.jsonl.1").is_file())

    def test_real_log_noca_accepts_kind_kwarg_and_dispatches_start_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=False, noca_talkback=False,
                noca_continuous=True, noca_debug_log=True,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            mgr._native_ctrl = None
            self.addCleanup(mgr.close)
            started = []
            mgr.start_task = lambda text, **kw: started.append((text, kw))
            pill = SimpleNamespace(
                _send_pending=True,
                _ask_pending=False,
                _send_since=None,
                _click_window=None,
                _handsfree_tail=False,
                _noca_capture="task",
                _noca_reply_request_id="",
                _noca_continuous_capture=True,
                _noca_continuous_active=True,
                _noca_last_spoken="",
                _noca_speak_ended_at=0.0,
                _noca_notice="",
                panel_flows=False,
                session=SimpleNamespace(busy=False, worker=SimpleNamespace(results_waiting=False)),
                _take_noca_utterance=lambda: "open calculator",
                _restore_click_mode=lambda: None,
                _noca_manager=lambda: mgr,
                _sync_noca_card=lambda force=False: None,
                _sync_noca_overlay=lambda *_a, **_kw: None,
                _stop_noca_continuous=lambda *_a: None,
                _hide_noca_overlay=lambda: None,
                _say=lambda *_a: None,
            )
            # Bind the REAL CompactPill._log_noca (regression for TypeError on `kind`).
            pill._log_noca = lambda event, /, **fields: CompactPill._log_noca(pill, event, **fields)
            CompactPill._pump_send(pill)
            self.assertEqual(started, [("open calculator", {"include_context": True})])
            log_lines = [json.loads(ln) for ln in mgr.debug_log_path.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(ln.get("kind") == "voice_commit" and ln.get("capture_kind") == "task" for ln in log_lines))

    def test_fatal_failure_shows_failed_hud_and_stop_hides_listening_hud(self):
        states = []
        hidden = []
        fake_overlay = SimpleNamespace(
            update_state=lambda **kw: states.append(kw),
            hide=lambda: hidden.append(True),
        )
        mgr = SimpleNamespace(snapshot=lambda: {"busy": False}, clear_recent_turns=lambda: None)
        pill = SimpleNamespace(
            _noca_continuous_active=True,
            _noca_continuous_handled="",
            _noca_draft_changed_at=None,
            _noca_partial_text="",
            _noca_partial_since=None,
            _noca_approval_retries=0,
            _noca_rearm_after=0.0,
            _noca_capture="",
            _noca_continuous_capture=False,
            _hold_words="",
            armed=False,
            _press_talking=False,
            _click_utterance=False,
            session=SimpleNamespace(capturing=False, _mic_lingering=False, speaker=None),
            _noca_manager=lambda: mgr,
            _uses_native_noca_hud=lambda: True,
            _ensure_noca_overlay=lambda: fake_overlay,
            _hide_noca_overlay=lambda: hidden.append(True),
            _noca_pill_frame=lambda: None,
            _say=lambda *_a: None,
            _draw=lambda: None,
        )
        # Fatal local model error stops continuous mode and displays crimson `failed` HUD.
        CompactPill._sync_noca_overlay(pill, mgr, {
            "task_id": "t1",
            "status": "failed",
            "error": "No local model server found. Start Splash, Ollama, or LM Studio.",
        })
        self.assertFalse(pill._noca_continuous_active)
        self.assertEqual(states[-1]["status"], "failed")
        self.assertTrue(states[-1]["summary_is_error"])
        self.assertFalse(states[-1]["glow"])

        # Stopping continuous voice while idle hides the listening HUD immediately.
        pill._noca_continuous_active = True
        CompactPill._stop_noca_continuous(pill)
        self.assertFalse(pill._noca_continuous_active)
        self.assertEqual(len(hidden), 1)


class NocaSpeedAndCursorTest(unittest.TestCase):
    def test_match_fast_app_launch_matches_clean_and_rejects_compound(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "Applications"
            apps.mkdir()
            for name in (
                "Calculator.app",
                "FaceTime.app",
                "Notes.app",
                "TextEdit.app",
                "Contacts.app",
                "Google Chrome.app",
            ):
                (apps / name).mkdir()
            dirs = (apps,)
            self.assertEqual(noca.match_fast_app_launch("Open Calculator", search_dirs=dirs), "Calculator")
            self.assertEqual(noca.match_fast_app_launch("please open face time.", search_dirs=dirs), "FaceTime")
            self.assertEqual(noca.match_fast_app_launch("Launch the Notes app!", search_dirs=dirs), "Notes")
            self.assertEqual(noca.match_fast_app_launch("switch to notepad", search_dirs=dirs), "TextEdit")
            self.assertEqual(noca.match_fast_app_launch("Open Contacts", search_dirs=dirs), "Contacts")
            # Compound requests must go to full NOCA, never fast-launch!
            self.assertIsNone(noca.match_fast_app_launch("Open Calculator and press 7 8 9", search_dirs=dirs))
            self.assertIsNone(noca.match_fast_app_launch("Open Notes and write hello", search_dirs=dirs))
            self.assertIsNone(noca.match_fast_app_launch("Open Chrome and go to example.com", search_dirs=dirs))
            self.assertIsNone(noca.match_fast_app_launch("Press 7 8 9", search_dirs=dirs))

    def test_fast_app_launch_succeeds_instantly_and_records_recent_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=True, noca_talkback=False,
                noca_continuous=True, noca_debug_log=True,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            mgr._native_ctrl = None
            self.addCleanup(mgr.close)
            (root / "controllers").mkdir(parents=True)
            suffix = ".exe" if noca.sys.platform == "win32" else ""
            for name in ("computer_controller", "browser_controller", "terminal_controller"):
                (root / "controllers" / f"{name}{suffix}").write_bytes(b"x")
            mgr.agent_bin.parent.mkdir(parents=True, exist_ok=True)
            mgr.agent_bin.write_bytes(b"x")

            with (
                mock.patch.object(noca.sys, "platform", "darwin"),
                mock.patch.object(noca.NocaManager, "installed", new_callable=mock.PropertyMock, return_value=True),
                mock.patch.object(noca, "_discover_macos_apps", return_value=({"calculator": "Calculator"}, {"calculator": "Calculator"})),
                mock.patch.object(noca.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as run_mock,
            ):
                mgr.start_task("Open Calculator", auto_approve=True, include_context=True)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    if (mgr.snapshot().get("task") or {}).get("status") == "succeeded" and mgr.debug_log_path.is_file():
                        break
                    time.sleep(0.02)
                time.sleep(0.05)

            run_mock.assert_called_once()
            self.assertEqual(run_mock.call_args.args[0], ["/usr/bin/open", "-a", "Calculator"])
            task = mgr.snapshot()["task"]
            self.assertEqual(task["status"], "succeeded")
            self.assertEqual(task["used_requests"], 0)
            self.assertEqual(task["model_label"], "Instant")
            self.assertEqual(task["conclusion"], "Opened Calculator.")
            self.assertIn("Opened Calculator.", mgr._format_query_with_context("press 7 8 9"))

    def test_sitecustomize_ax_compaction_preserves_refs_and_shrinks_payload(self):
        ns: dict = {}
        exec(noca._SITECUSTOMIZE_SOURCE, ns)
        compact = ns["_compact_ax_payload"]
        raw = json.dumps({
            "ok": True,
            "request_id": "req_12345",
            "data": {
                "retained": True,
                "state": {
                    "header": {
                        "state_id": "state_abc",
                        "lane": "semantic",
                        "root_id": "root_1",
                        "root_generation": 1,
                        "resource_key": "window:test",
                        "created_at": "2026-12-25T00:00:00Z",
                        "expires_at": "2026-12-25T00:02:00Z",
                    },
                    "outline": [
                        {
                            "ref": "@e1", "depth": 0, "role": "group",
                            "name": {"status": "not_supported"},
                            "description": {"status": "not_collected"},
                            "value": {"status": "not_supported"},
                            "text": {"status": "not_supported"},
                            "states": ["visible"], "actions": [],
                            "bounds": {"x": 0.0, "y": 0.0, "width": 200.0, "height": 300.0},
                            "child_count": 1, "returned_child_refs": ["@e2"],
                            "has_retained_children": True, "selected": False, "focused": False, "enabled": False,
                        },
                        {
                            "ref": "@e20", "depth": 3, "role": "button",
                            "name": {"status": "present", "value": "7"},
                            "description": {"status": "not_collected"},
                            "value": {"status": "not_supported"},
                            "text": {"status": "not_supported"},
                            "states": ["visible"], "actions": ["press"],
                            "bounds": {"x": 10.0, "y": 200.0, "width": 50.0, "height": 40.0},
                            "child_count": 0, "returned_child_refs": [],
                            "has_retained_children": False, "selected": False, "focused": False, "enabled": True,
                        },
                    ],
                },
            },
        })
        out = compact(raw)
        self.assertIsNotNone(out)
        self.assertLess(len(out), len(raw) // 2)
        parsed = json.loads(out)
        self.assertEqual(parsed["data"]["state"]["header"]["state_id"], "state_abc")
        outline = parsed["data"]["state"]["outline"]
        self.assertEqual(len(outline), 1)  # empty wrapper group dropped!
        self.assertEqual(outline[0]["ref"], "@e20")
        self.assertEqual(outline[0]["name"], "7")
        self.assertEqual(outline[0]["actions"], ["press"])
        self.assertEqual(outline[0]["b"], [10, 200, 50, 40])

    def test_tracker_emits_window_inspect_move_cue(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tasks.sqlite3"
            _init_tasks_db(db, "t-move", status="running", used=1)
            _append_event(db, "t-move", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_finished",
                "tool": "accessibility", "call_id": "c-win",
                "result": {
                    "ok": True,
                    "data": {
                        "roots": [{
                            "root_id": "r1", "app_name": "Calculator", "focused": True, "active": True,
                            "bounds": {"x": 20.0, "y": 120.0, "width": 230.0, "height": 408.0},
                        }]
                    },
                },
            })
            snap = noca_overlay.NocaOverlayTracker().poll(db, "t-move")
            self.assertEqual(len(snap["actions"]), 1)
            cue = snap["actions"][0]
            self.assertEqual(cue["kind"], "move")
            self.assertEqual(cue["label"], "Inspecting Calculator")
            self.assertEqual(cue["rect"], [20.0, 120.0, 230.0, 408.0])

    def test_sitecustomize_compacts_assessment_context_preserving_observation_ids(self):
        ns: dict = {}
        exec(noca._SITECUSTOMIZE_SOURCE, ns)
        compact_nested = ns["_compact_nested_ax"]
        ctx = {
            "eligible_evidence": [{"step_id": "s1", "observation_id": "obs-1"}],
            "results": {
                "s1": {
                    "conclusion": "Pressed 7",
                    "observations": [{
                        "id": "obs-1",
                        "tool": "accessibility",
                        "result": {
                            "ok": True,
                            "data": {
                                "state": {
                                    "header": {"state_id": "st-9", "created_at": "2026-12-25T00:00:00Z"},
                                    "outline": [
                                        {
                                            "ref": "@e1", "role": "group",
                                            "name": {"status": "not_supported"},
                                            "description": {"status": "not_collected"},
                                            "states": ["visible"], "actions": [],
                                            "child_count": 1, "returned_child_refs": ["@e2"],
                                        },
                                        {
                                            "ref": "@e2", "role": "button",
                                            "name": {"status": "present", "value": "7"},
                                            "description": {"status": "not_collected"},
                                            "value": {"status": "not_supported"},
                                            "text": {"status": "not_supported"},
                                            "actions": ["press"],
                                            "bounds": {"x": 10, "y": 20, "width": 40, "height": 40},
                                        },
                                    ],
                                }
                            },
                        },
                    }],
                }
            },
        }
        out = compact_nested(ctx)
        self.assertLess(len(json.dumps(out)), len(json.dumps(ctx)))
        self.assertEqual(out["eligible_evidence"], ctx["eligible_evidence"])
        obs = out["results"]["s1"]["observations"][0]
        self.assertEqual(obs["id"], "obs-1")
        self.assertEqual(obs["result"]["data"]["state"]["header"]["state_id"], "st-9")
        self.assertEqual(len(obs["result"]["data"]["state"]["outline"]), 1)
        self.assertEqual(obs["result"]["data"]["state"]["outline"][0]["ref"], "@e2")

    def test_match_instant_command_urls_volume_hotkeys_and_scroll(self):
        self.assertEqual(
            noca.match_instant_command("open amazon.co.in"),
            {"kind": "open_url", "url": "https://amazon.co.in", "browser": "Google Chrome"},
        )
        self.assertEqual(
            noca.match_instant_command("Open https://youtube.com in Safari"),
            {"kind": "open_url", "url": "https://youtube.com", "browser": "Safari"},
        )
        self.assertEqual(noca.match_instant_command("next tab")["keys"], ["control", "tab"])
        self.assertEqual(noca.match_instant_command("scroll down"), {"kind": "scroll", "direction": "down", "amount": 5})
        self.assertEqual(noca.match_instant_command("volume up"), {"kind": "volume", "op": "up"})
        # Compound commands must NOT match instant router.
        self.assertIsNone(noca.match_instant_command("open amazon.co.in and search for shoes"))
        self.assertIsNone(noca.match_instant_command("scroll down, then click buy"))

    def test_fast_ax_table_and_plan_validation(self):
        outline = [
            {"ref": "@e1", "role": "group", "name": {"status": "not_supported"}, "actions": []},
            {"ref": "@e20", "role": "button", "name": {"status": "present", "value": "7"}, "actions": ["press"], "bounds": {"x": 10, "y": 20, "width": 40, "height": 40}},
            {"ref": "@e4", "role": "edit", "value": {"status": "present", "value": "0"}, "actions": [], "bounds": {"x": 10, "y": 5, "width": 200, "height": 30}},
        ]
        table, ref_map = noca.format_compact_ax_table(outline)
        self.assertIn('[1] button "7" [press]', table)
        self.assertIn('[2] edit val="0"', table)
        self.assertEqual(ref_map["1"]["real_ref"], "@e20")
        self.assertEqual(ref_map["2"]["real_ref"], "@e4")
        self.assertNotIn("@e1", [v["real_ref"] for v in ref_map.values()])

        # Sequential numeric IDs (int, string, bracketed) and raw real refs all translate to @e20.
        for ref_expr in ('1', '"1"', '"[1]"', '"@e20"'):
            ok = noca.parse_fast_ax_plan(
                f'```json\n{{"can_do": true, "summary": "Pressed 7", "actions": [{{"action":"press","target":{{"ref":{ref_expr}}}}}]}}\n```',
                ref_map,
            )
            self.assertIsNotNone(ok, f"failed for {ref_expr}")
            self.assertEqual(ok[0][0]["target"]["ref"], "@e20")

        # Hallucinated ref rejected -> falls back to NOCA
        self.assertIsNone(noca.parse_fast_ax_plan(
            '{"can_do": true, "actions": [{"action":"press","target":{"ref":"999"}}]}',
            ref_map,
        ))
        self.assertIsNone(noca.parse_fast_ax_plan(
            '{"can_do": true, "actions": [{"action":"press","target":{"ref":"@e999"}}]}',
            ref_map,
        ))
        # Explicit can_do: false rejected -> falls back to NOCA
        self.assertIsNone(noca.parse_fast_ax_plan(
            '{"can_do": false, "actions": []}',
            ref_map,
        ))
        self.assertTrue(noca.should_try_fast_ax("Open Calculator and press 7 8 9"))
        self.assertFalse(noca.should_try_fast_ax("Research the best laptops and compare prices"))

    def test_fast_ax_table_prioritizes_controls_over_unlabeled_rows(self):
        outline = [{"ref": "@e1", "role": "window", "name": {"status": "present", "value": "Directory"}, "actions": []}]
        for i in range(100):
            outline.append({"ref": f"@r{i}", "role": "row", "actions": ["select"]})
        outline.append({
            "ref": "@search", "role": "search_field", "name": {"status": "present", "value": "Search"},
            "actions": ["focus"], "bounds": {"x": 100, "y": 10, "width": 220, "height": 28},
        })
        outline.append({
            "ref": "@new", "role": "button", "name": {"status": "present", "value": "New"},
            "actions": ["press"], "bounds": {"x": 340, "y": 10, "width": 60, "height": 28},
        })
        table, ref_map = noca.format_compact_ax_table(outline, max_nodes=80)
        real_refs = [v["real_ref"] for v in ref_map.values()]
        self.assertIn("@search", real_refs)
        self.assertIn("@new", real_refs)
        self.assertIn('search_field "Search"', table)
        self.assertIn('button "New"', table)
        # Unnamed structural rows must be capped so they never crowd out named controls.
        unnamed_rows = [v for v in ref_map.values() if v["role"] == "row" and not v["name"]]
        self.assertLessEqual(len(unnamed_rows), 8)

    def test_fast_ax_end_to_end_mocked_and_fallback(self):
        cues = []
        mgr = noca.NocaManager(on_overlay_event=cues.append)
        model = {"id": "test-model", "base_url": "http://127.0.0.1:18870/v1"}
        services = {"computer_ready": True}

        snap_calls = 0

        def fake_comp(method, route, payload=None, timeout=10.0):
            nonlocal snap_calls
            if route.startswith("/accessibility/windows"):
                return {"ok": True, "data": {"roots": [{
                    "root_id": "r1", "provider": "macos_ax", "app_name": "Calculator",
                    "focused": True, "active": True, "bounds": {"x": 0, "y": 100, "width": 230, "height": 400},
                }]}}
            if route == "/accessibility/snapshot":
                snap_calls += 1
                if snap_calls == 1:
                    return {"ok": True, "data": {"state": {
                        "header": {"state_id": "s1"},
                        "outline": [
                            {"ref": "@e20", "role": "button", "name": {"status": "present", "value": "7"}, "actions": ["press"], "bounds": {"x": 10, "y": 200, "width": 40, "height": 40}},
                        ],
                    }}}
                # Readback snapshot
                return {"ok": True, "data": {"state": {
                    "header": {"state_id": "s2"},
                    "outline": [
                        {"ref": "@e4", "role": "edit", "value": {"status": "present", "value": "7"}},
                    ],
                }}}
            if route == "/actions":
                return {"ok": True, "data": {"results": [{"dispatched": True}]}}
            return {"ok": False}

        with (
            mock.patch.object(noca.sys, "platform", "darwin"),
            mock.patch.object(mgr, "_computer_request", side_effect=fake_comp),
            mock.patch.object(mgr, "_llm_chat_once", return_value='{"can_do":true,"summary":"Pressed 7","actions":[{"action":"press","target":{"ref":"@e20"}}]}'),
        ):
            res = mgr._try_fast_ax_task("t-fast", "Press 7 in Calculator", model, services)
        self.assertEqual(res, "Calculator: 7")
        self.assertEqual([c["kind"] for c in cues], ["move", "press"])

        # Fallback to full NOCA when model answers can_do: false
        snap_calls = 0
        with (
            mock.patch.object(noca.sys, "platform", "darwin"),
            mock.patch.object(mgr, "_computer_request", side_effect=fake_comp),
            mock.patch.object(mgr, "_llm_chat_once", return_value='{"can_do":false,"actions":[]}'),
        ):
            res_fb = mgr._try_fast_ax_task("t-fb", "Do something complex in Calculator", model, services)
        self.assertIsNone(res_fb)

    def test_resolve_macos_app_discovers_arbitrary_bundles_dynamically(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "Applications"
            nested = apps / "Utilities"
            nested.mkdir(parents=True)
            for name in ("Spotify.app", "Slack.app", "1Password.app", "FaceTime.app", "TextEdit.app", "Google Chrome.app"):
                (apps / name).mkdir()
            (nested / "CustomTool.app").mkdir()

            dirs = (apps,)
            self.assertEqual(noca.resolve_macos_app("Spotify", search_dirs=dirs), "Spotify")
            self.assertEqual(noca.resolve_macos_app("slack", search_dirs=dirs), "Slack")
            self.assertEqual(noca.resolve_macos_app("1password", search_dirs=dirs), "1Password")
            self.assertEqual(noca.resolve_macos_app("face time", search_dirs=dirs), "FaceTime")
            self.assertEqual(noca.resolve_macos_app("text edit", search_dirs=dirs), "TextEdit")
            self.assertEqual(noca.resolve_macos_app("notepad", search_dirs=dirs), "TextEdit")
            self.assertEqual(noca.resolve_macos_app("chrome", search_dirs=dirs), "Google Chrome")
            self.assertEqual(noca.resolve_macos_app("custom tool", search_dirs=dirs), "CustomTool")
            self.assertIsNone(noca.resolve_macos_app("NonExistentApp", search_dirs=dirs))
            self.assertIsNone(noca.resolve_macos_app("amazon.co.in", search_dirs=dirs))

            self.assertEqual(noca.match_fast_app_launch("Open Spotify", search_dirs=dirs), "Spotify")
            self.assertEqual(noca.match_fast_app_launch("Launch 1Password app!", search_dirs=dirs), "1Password")
            self.assertIsNone(noca.match_fast_app_launch("Open Slack and message Alex", search_dirs=dirs))

    def test_pick_target_window_matches_any_running_app_dynamically(self):
        mgr = noca.NocaManager()
        roots = [
            {"root_id": "r-flow", "provider": "macos_ax", "app_name": "Flow", "focused": True, "active": True},
            {"root_id": "r-slack", "provider": "macos_ax", "app_name": "Slack", "focused": False, "active": False},
            {"root_id": "r-spotify", "provider": "macos_ax", "app_name": "Spotify", "focused": True, "active": True},
        ]
        # Matches arbitrary running app mentioned directly in the request.
        picked = mgr._pick_target_window(roots, "Mute the current channel in Slack")
        self.assertEqual(picked["root_id"], "r-slack")

        # Matches arbitrary running app from recent turn on follow-up request.
        with mgr._lock:
            mgr._recent_turns.append(("Open Slack", "Opened Slack."))
        picked_fu = mgr._pick_target_window(roots, "Scroll down")
        self.assertEqual(picked_fu["root_id"], "r-slack")

        # Preferred app overrides recents and focus.
        picked_pref = mgr._pick_target_window(roots, "pause", preferred_app="Spotify")
        self.assertEqual(picked_pref["root_id"], "r-spotify")

    def test_extract_ax_changed_value_is_generic_diff_based(self):
        # 1. Editable text_area change wins over secondary static_text.
        before_doc = [
            {"ref": "@e1", "role": "static_text", "name": {"status": "present", "value": "Title"}, "value": {"status": "present", "value": "Draft"}, "bounds": {"x": 0, "y": 0, "width": 300, "height": 40}},
            {"ref": "@e2", "role": "text_area", "name": {"status": "present", "value": "Body"}, "value": {"status": "present", "value": ""}, "bounds": {"x": 0, "y": 50, "width": 300, "height": 120}},
        ]
        after_doc = [
            {"ref": "@e1", "role": "static_text", "name": {"status": "present", "value": "Title"}, "value": {"status": "present", "value": "Draft"}, "bounds": {"x": 0, "y": 0, "width": 300, "height": 40}},
            {"ref": "@e2", "role": "text_area", "name": {"status": "present", "value": "Body"}, "value": {"status": "present", "value": "Hello world"}, "bounds": {"x": 0, "y": 50, "width": 300, "height": 120}},
        ]
        self.assertEqual(noca.extract_ax_changed_value(before_doc, after_doc), "Hello world")

        # 2. Multiple changed static_text nodes: larger primary readout wins over smaller secondary caption.
        before_readout = [
            {"ref": "@e10", "role": "static_text", "value": {"status": "present", "value": "prev"}, "bounds": {"x": 10, "y": 10, "width": 120, "height": 16}},
            {"ref": "@e11", "role": "static_text", "value": {"status": "present", "value": "0"}, "bounds": {"x": 10, "y": 30, "width": 180, "height": 48}},
        ]
        after_readout = [
            {"ref": "@e10", "role": "static_text", "value": {"status": "present", "value": "12+30"}, "bounds": {"x": 10, "y": 10, "width": 120, "height": 16}},
            {"ref": "@e11", "role": "static_text", "value": {"status": "present", "value": "42"}, "bounds": {"x": 10, "y": 30, "width": 180, "height": 48}},
        ]
        self.assertEqual(noca.extract_ax_changed_value(before_readout, after_readout), "42")

        # 3. No changes returns empty string so caller falls back to summary.
        self.assertEqual(noca.extract_ax_changed_value(after_readout, after_readout), "")

    def test_background_ax_tracker_and_controller_forwarding(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tasks.sqlite3"
            _init_tasks_db(db, "t-bg", status="running", used=1)
            _append_event(db, "t-bg", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_finished",
                "tool": "accessibility", "call_id": "c-win",
                "result": {"ok": True, "data": {"roots": [{
                    "root_id": "r1", "app_name": "Notes", "focused": True, "active": True,
                    "bounds": {"x": 40.0, "y": 80.0, "width": 500.0, "height": 420.0},
                }]}},
            })
            _append_event(db, "t-bg", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_started",
                "tool": "computer_action", "call_id": "c-ax",
                "arguments": {"state_id": "s1", "actions": [{"action": "press", "target": {"ref": "@e5"}}]},
            })
            tracker = noca_overlay.NocaOverlayTracker()
            snap1 = tracker.poll(db, "t-bg")
            self.assertTrue(snap1["background_ax"])
            self.assertEqual(snap1["target_window_rect"], [40.0, 80.0, 500.0, 420.0])

            # If system pointer actually moved, background_ax flips off.
            _append_event(db, "t-bg", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_finished",
                "tool": "computer_action", "call_id": "c-ax",
                "result": {"ok": True, "data": {"results": [{"dispatched": True, "execution": {"system_pointer_moved": True}}]}},
            })
            snap2 = tracker.poll(db, "t-bg")
            self.assertFalse(snap2["background_ax"])

            # Pixel point action is also NOT background-safe.
            _append_event(db, "t-bg", "audit", {
                "phase": "executor", "step_id": "s1", "event": "tool_started",
                "tool": "computer_action", "call_id": "c-pt",
                "arguments": {"state_id": "s1", "actions": [{"action": "click", "target": {"point": {"x": 100, "y": 200, "space": "desktop_px"}}}]},
            })
            snap3 = tracker.poll(db, "t-bg")
            self.assertFalse(snap3["background_ax"])

        sent: list[dict] = []
        ctrl = noca_overlay.NocaOverlayController(enabled=True)
        ctrl._ensure_started = lambda: True  # type: ignore[method-assign]
        ctrl._send = sent.append  # type: ignore[method-assign]
        ctrl.update_state(
            active=True,
            status="running",
            takeover_mode="background_ax",
            target_window_rect=[40.0, 80.0, 500.0, 420.0],
        )
        self.assertEqual(sent[-1]["takeover_mode"], "background_ax")
        self.assertEqual(sent[-1]["target_window_rect"], [40.0, 80.0, 500.0, 420.0])

    def test_speculative_continuous_voice_stop_and_partial_commit(self):
        paused_args: list[bool] = []
        draft = SimpleNamespace(text="", revision=0, clear=lambda: setattr(draft, "text", ""))
        gate = SimpleNamespace(speaking=True, quiet_blocks=3)
        session = SimpleNamespace(
            speaking=False,
            busy=True,
            draft=draft,
            gate=gate,
            worker=SimpleNamespace(results_waiting=False),
            profile=SimpleNamespace(),
            pause=lambda finish=False: paused_args.append(finish),
        )
        pill = SimpleNamespace(
            session=session,
            _noca_capture="task",
            _noca_continuous_capture=True,
            _noca_continuous_active=True,
            _press_talking=True,
            _send_pending=False,
            _ask_pending=False,
            _send_since=None,
            _draft_at_hold="",
            _hold_words="stop",
            _noca_last_draft_rev=0,
            _noca_draft_changed_at=None,
            _noca_partial_text="",
            _noca_partial_since=None,
            _noca_speculative_text="",
            _noca_listen_since=time.monotonic(),
            _noca_was_speaking=False,
            _noca_speak_ended_at=0.0,
            _quicken=lambda: None,
            _noca_manager=lambda: None,
        )
        pill._finish_noca_continuous_capture = (
            lambda *, send, speculative_text="": CompactPill._finish_noca_continuous_capture(
                pill, send=send, speculative_text=speculative_text
            )
        )
        with mock.patch("flow.sounds.capture"):
            # Fast "stop" cutoff fires at quiet_blocks >= 3 without waiting for final decode.
            CompactPill._pump_noca_continuous(pill)
        self.assertEqual(paused_args, [False])
        self.assertTrue(pill._send_pending)
        self.assertEqual(CompactPill._take_noca_utterance(pill), "stop")
        self.assertEqual(pill._noca_speculative_text, "")

        # Path 2 speculative commit skips redundant final decode when piece is still empty.
        paused_args.clear()
        pill._press_talking = True
        pill._send_pending = False
        pill._hold_words = "open notes"
        pill._noca_partial_text = "open notes"
        pill._noca_partial_since = time.monotonic() - (NOCA_PARTIAL_STABLE_SEC + 0.1)
        gate.quiet_blocks = 0
        with mock.patch("flow.sounds.capture"):
            CompactPill._pump_noca_continuous(pill)
        self.assertEqual(paused_args, [False])
        self.assertEqual(CompactPill._take_noca_utterance(pill), "open notes")

    def test_numeric_step_ids_and_retry_status_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tasks.sqlite3"
            plan = {
                "steps": [
                    {"id": "1", "description": "Launch the Calculator app on macOS.", "profile": "terminal_use"},
                    {"id": "2", "description": "Press 789 plus 148 and equals", "profile": "computer_use"},
                    {"id": "step_3", "description": "Read back the final total", "profile": "computer_use"},
                ]
            }
            _init_tasks_db(db, "t-num", status="running", plan=plan, used=2)
            _append_event(db, "t-num", "progress", {"started_steps": ["1"]})
            _append_event(db, "t-num", "audit", {
                "phase": "executor", "step_id": "1", "event": "model_retry", "status": 429, "attempt": 2,
            })

            tracker = noca_overlay.NocaOverlayTracker()
            snap = tracker.poll(db, "t-num")
            self.assertEqual(snap["steps"][0]["label"], "Launch the Calculator app on macOS")
            self.assertEqual(snap["steps"][1]["label"], "Press 789 plus 148 and equals")
            self.assertEqual(snap["steps"][2]["label"], "Read back the final total")
            self.assertEqual(snap["step_speech"], "Launch the Calculator app on macOS")
            self.assertIn("Rate limited (429)", snap["step_label"])

            db_prog = noca.read_task_progress_from_db(db, "t-num")
            self.assertIn("Launch the Calculator app on macOS", db_prog["step_label"])
            self.assertIn("Rate limited (429)", db_prog["step_label"])
            self.assertEqual(db_prog["step_speech"], "Launch the Calculator app on macOS")

    def test_barge_in_arms_during_tts_only_when_playback_ref_ready(self):
        started: list[tuple[str, bool]] = []
        fake_mgr = SimpleNamespace(
            enabled=True,
            installed=True,
            snapshot=lambda: {
                "task": {"task_id": "t1", "status": "succeeded", "conclusion": "Done."}
            },
        )
        fake_speaker = SimpleNamespace(playback_ref=object())
        fake_session = SimpleNamespace(speaking=True, speaker=fake_speaker)
        pill = SimpleNamespace(
            session=fake_session,
            _noca_was_speaking=False,
            _noca_speak_ended_at=0.0,
            _noca_rearm_after=0.0,
            _noca_capture="",
            _noca_continuous_capture=False,
            _noca_continuous_active=True,
            _noca_continuous_handled="",
            _press_talking=False,
            _handsfree=False,
            _click_utterance=False,
            _send_pending=False,
            _noca_manager=lambda: fake_mgr,
            _start_noca_capture=lambda *, kind="task", request_id="", continuous=False: started.append((kind, continuous)),
        )
        # With playback_ref active, continuous capture arms right while TTS is speaking.
        CompactPill._pump_noca_continuous(pill)
        self.assertEqual(started, [("task", True)])

        # Without playback_ref (half-duplex fallback), waits until TTS finishes.
        started.clear()
        pill._noca_continuous_handled = ""
        fake_speaker.playback_ref = None
        CompactPill._pump_noca_continuous(pill)
        self.assertEqual(started, [])

    def test_stop_noca_continuous_disables_playback_ref(self):
        disabled = []
        fake_speaker = SimpleNamespace(
            stop=lambda: None,
            disable_playback_ref=lambda: disabled.append(True),
        )
        fake_session = SimpleNamespace(
            speaker=fake_speaker,
            barge_in=True,
            capturing=False,
            _mic_lingering=False,
        )
        pill = SimpleNamespace(
            session=fake_session,
            _noca_continuous_active=True,
            _noca_continuous_handled="x",
            _noca_capture="",
            _noca_continuous_capture=False,
            _press_talking=False,
            _click_utterance=False,
            armed=False,
            _noca_manager=lambda: None,
            _say=lambda _m: None,
            _draw=lambda: None,
        )
        CompactPill._stop_noca_continuous(pill)
        self.assertEqual(disabled, [True])
        self.assertFalse(fake_session.barge_in)

    def test_handsfree_lands_while_listening_and_ask_submit_trigger(self):
        from flow.session import State

        landed: list[bool] = []
        fake_session = SimpleNamespace(
            draft=SimpleNamespace(text="hello world"),
            busy=False,
            state=State.LISTENING,
        )
        pill = SimpleNamespace(
            _handsfree=True,
            _press_talking=False,
            _send_pending=False,
            _ask_pending=False,
            _dictation_target=None,
            _click_window=None,
            _handsfree_heard_at=time.monotonic(),
            session=fake_session,
            _land_handsfree=lambda *, keep_listening=False: landed.append(keep_listening),
        )
        CompactPill._pump_handsfree(pill)
        self.assertEqual(landed, [True])

        # _send during Ask capture lands text, exits capture, and submits Ask.
        events: list[str] = []
        win = SimpleNamespace(
            ask_recording=lambda: True,
            submit_ask=lambda: events.append("submit_ask"),
        )
        ask_pill = SimpleNamespace(
            _click_window=win,
            _handsfree=True,
            armed=True,
            session=SimpleNamespace(pause=lambda finish=False: events.append(f"pause:{finish}")),
            _land_in_editor=lambda: events.append("land"),
            _restore_click_mode=lambda: events.append("restore"),
        )
        CompactPill._send(ask_pill, submit=True)
        self.assertEqual(events, ["land", "pause:False", "restore", "submit_ask"])

    def test_echo_loop_filler_busy_steer_and_short_tts_guards(self):
        # 1. Inflected & substring echoes are detected; distinct commands are not.
        self.assertTrue(noca.is_tts_echo("Open calculator.", "Opened Calculator.", 0.0))
        self.assertTrue(noca.is_tts_echo("I don't have a prior task", "I don't have a prior task to continue.", 0.5))
        self.assertFalse(noca.is_tts_echo("open notes", "Opened Calculator.", 0.1))

        # 2. Conversational fillers are flagged accurately.
        self.assertTrue(noca.is_conversational_filler("Okay."))
        self.assertTrue(noca.is_conversational_filler("Thanks!"))
        self.assertFalse(noca.is_conversational_filler("Open Calculator"))

        # 3. _pump_send helper builder for NOCA continuous voice dispatch.
        def _run_pump_send(
            *,
            kind: str,
            text: str,
            last_spoken: str = "",
            speak_started_at: float = 0.0,
            speak_ended_at: float = 0.0,
            speaking: bool = False,
            busy: bool = False,
            status: str = "succeeded",
            req_id: str = "",
        ):
            calls: list[tuple] = []
            logs: list[tuple] = []
            mgr = SimpleNamespace(
                talkback=True,
                snapshot=lambda: {"busy": busy, "task": {"task_id": "t1", "status": status}},
                start_task=lambda msg, **kw: calls.append(("start", msg, kw)),
                replan_task=lambda msg: calls.append(("replan", msg)),
                answer=lambda rid, msg: calls.append(("answer", rid, msg)),
                stop_task=lambda: calls.append(("stop",)),
                resume_paused_task=lambda: calls.append(("resume",)),
            )
            speaker = SimpleNamespace(say=lambda msg: calls.append(("say", msg)))
            session = SimpleNamespace(
                busy=False,
                speaking=speaking,
                speaker=speaker,
                worker=SimpleNamespace(results_waiting=False),
                last_utterance_was_barge_in=False,
            )
            pill = SimpleNamespace(
                _send_pending=True,
                _ask_pending=False,
                _send_since=None,
                _click_window=None,
                _noca_capture=kind,
                _noca_reply_request_id=req_id,
                _noca_continuous_capture=True,
                _noca_continuous_active=True,
                _noca_draft_changed_at=None,
                _noca_last_spoken=last_spoken,
                _noca_speak_started_at=speak_started_at,
                _noca_speak_ended_at=speak_ended_at,
                _noca_was_speaking=speaking,
                _noca_continuous_handled="old",
                _noca_rearm_after=0.0,
                _noca_notice="",
                session=session,
                _take_noca_utterance=lambda: text,
                _restore_click_mode=lambda: None,
                _log_noca=lambda event, **kw: logs.append((event, kw)),
                _say=lambda msg: calls.append(("ui_say", msg)),
                _noca_manager=lambda: mgr,
                _sync_noca_card=lambda force=False: None,
                _sync_noca_overlay=lambda _m, _t: None,
                _hide_noca_overlay=lambda: None,
                _show_noca_error_hud=lambda msg: calls.append(("hud_err", msg)),
                _stop_noca_continuous=lambda _msg="": None,
            )
            CompactPill._pump_send(pill)
            return pill, calls, logs

        # Echo dropped even when _noca_speak_ended_at == 0.0 (interrupted / mid-TTS).
        now = time.monotonic()
        pill_echo, calls_echo, logs_echo = _run_pump_send(
            kind="task",
            text="Open calculator.",
            last_spoken="Opened Calculator.",
            speak_started_at=now - 0.8,
            speak_ended_at=0.0,
            speaking=False,
        )
        self.assertEqual(calls_echo, [])
        self.assertEqual([e for e, _ in logs_echo], ["voice_echo_dropped"])
        self.assertGreater(pill_echo._noca_speak_ended_at, 0.0)

        # Bare filler "Okay." dropped in continuous task mode, allowed in reply mode.
        _pill_fill, calls_fill, logs_fill = _run_pump_send(kind="task", text="Okay.")
        self.assertEqual(calls_fill, [])
        self.assertEqual([e for e, _ in logs_fill], ["voice_commit", "voice_filler_dropped"])

        _pill_reply, calls_reply, _logs_reply = _run_pump_send(
            kind="reply", text="Okay", req_id="req-1", status="awaiting_input"
        )
        self.assertEqual(calls_reply, [("answer", "req-1", "Okay")])

        # Spoken task utterance while busy steers via replan_task instead of failing.
        _pill_busy, calls_busy, _logs_busy = _run_pump_send(
            kind="task", text="Open Notes instead", busy=True, status="running"
        )
        self.assertEqual(calls_busy, [("replan", "Open Notes instead"), ("say", "Redirecting task.")])

        # 4. Short (<= 4 words) TTS holds off barge-in even with playback_ref active;
        #    longer (>= 5 words) TTS arms immediately.
        started: list[tuple[str, bool]] = []
        fake_mgr = SimpleNamespace(
            enabled=True,
            installed=True,
            snapshot=lambda: {"task": {"task_id": "t1", "status": "succeeded", "conclusion": "Done."}},
        )
        pill_tts = SimpleNamespace(
            session=SimpleNamespace(speaking=True, speaker=SimpleNamespace(playback_ref=object())),
            _noca_was_speaking=False,
            _noca_speak_ended_at=0.0,
            _noca_rearm_after=0.0,
            _noca_last_spoken="Opened Calculator.",
            _noca_capture="",
            _noca_continuous_capture=False,
            _noca_continuous_active=True,
            _noca_continuous_handled="",
            _press_talking=False,
            _handsfree=False,
            _click_utterance=False,
            _send_pending=False,
            _noca_manager=lambda: fake_mgr,
            _start_noca_capture=lambda *, kind="task", request_id="", continuous=False: started.append((kind, continuous)),
        )
        CompactPill._pump_noca_continuous(pill_tts)
        self.assertEqual(started, [])

        pill_tts._noca_last_spoken = "I finished opening Calculator and saved the result for you."
        CompactPill._pump_noca_continuous(pill_tts)
        self.assertEqual(started, [("task", True)])

    def test_ask_bool_property_notes_voice_finish_partial_stream_and_incomplete_drops(self):
        from flow.flow_window import FlowWindow

        # 1. CompactPill._send handles FlowWindow's boolean `ask_recording` property.
        events: list[str] = []
        ask_win = SimpleNamespace(
            ask_recording=True,
            capture_mode="ask",
            submit_ask=lambda: events.append("submit_ask"),
        )
        ask_pill = SimpleNamespace(
            _click_window=ask_win,
            _handsfree=False,
            _press_talking=True,
            armed=True,
            session=SimpleNamespace(pause=lambda finish=False: events.append(f"pause:{finish}")),
            _land_in_editor=lambda: events.append("land"),
            _restore_click_mode=lambda: events.append("restore"),
        )
        CompactPill._send(ask_pill, submit=True)
        self.assertEqual(events, ["land", "pause:False", "restore", "submit_ask"])

        # 2. CompactPill._send finishes Notes dictation on send trigger.
        note_events: list[str] = []
        note_win = SimpleNamespace(
            ask_recording=False,
            capture_mode="notes",
            finish_note_dictation=lambda: note_events.append("finish_notes"),
        )
        note_pill = SimpleNamespace(
            _click_window=note_win,
            _handsfree=True,
            _press_talking=False,
            armed=True,
            session=SimpleNamespace(pause=lambda finish=False: note_events.append(f"pause:{finish}")),
            _land_in_editor=lambda: note_events.append("land"),
            _restore_click_mode=lambda: note_events.append("restore"),
        )
        CompactPill._send(note_pill, submit=False)
        self.assertEqual(note_events, ["land", "pause:False", "finish_notes", "restore"])

        # 3. FlowWindow.submit_ask delegates to view or calls ask(..., spoken=True) headless.
        fw = FlowWindow.__new__(FlowWindow)
        fw.view = SimpleNamespace(submit_ask=lambda: "from_view")
        self.assertEqual(fw.submit_ask(), "from_view")

        asked: list[tuple[str, bool]] = []
        fw.view = None
        fw.capture_mode = "ask"
        fw.composer_text = "What is this?"
        fw.end_capture = lambda: asked.append(("end", True))  # type: ignore[method-assign]
        fw.ask = lambda q, *, spoken=False: (asked.append((q, spoken)) or "")  # type: ignore[method-assign]
        self.assertEqual(fw.submit_ask(), "")
        self.assertEqual(asked, [("end", True), ("What is this?", True)])
        self.assertEqual(fw.composer_text, "")

        # 4. _pump_events streams partial text into _click_window during BOTH handsfree and press_talking.
        for hf, pt in ((True, False), (False, True)):
            previews: list[str] = []
            ev = SimpleNamespace(kind="partial", text="hello note")
            pill_ev = SimpleNamespace(
                session=SimpleNamespace(events=lambda e=ev: [e], mode="dictate", agent_busy=False),
                _handsfree=hf,
                _press_talking=pt,
                _capture_workspace=lambda: True,
                _capture_wanted=lambda: True,
                _click_window=SimpleNamespace(preview_dictation=previews.append),
                panel_flows=True,
                _noca_capture="",
                _hold_words="",
                _handsfree_heard_at=0.0,
                _panel_open=False,
                _side_since=None,
                _mac_workspace=lambda: True,
                _landing=None,
            )
            CompactPill._pump_events(pill_ev)
            self.assertEqual(previews, ["hello note"])

        # 5. _pump_send drops "Mm-hmm." as filler and lone "Open" as incomplete verb.
        def _send_noca(text: str):
            calls: list[tuple] = []
            logs: list[str] = []
            mgr = SimpleNamespace(
                talkback=False,
                snapshot=lambda: {"busy": False, "task": {"task_id": "t1", "status": "succeeded"}},
                start_task=lambda msg, **kw: calls.append(("start", msg)),
            )
            pill_s = SimpleNamespace(
                _send_pending=True,
                _ask_pending=False,
                _send_since=None,
                _click_window=None,
                _noca_capture="task",
                _noca_reply_request_id="",
                _noca_continuous_capture=True,
                _noca_continuous_active=True,
                _noca_draft_changed_at=None,
                _noca_last_spoken="",
                _noca_speak_started_at=0.0,
                _noca_speak_ended_at=0.0,
                _noca_was_speaking=False,
                _noca_continuous_handled="old",
                _noca_rearm_after=0.0,
                _noca_notice="",
                session=SimpleNamespace(
                    busy=False,
                    speaking=False,
                    speaker=None,
                    worker=SimpleNamespace(results_waiting=False),
                    last_utterance_was_barge_in=False,
                ),
                _take_noca_utterance=lambda: text,
                _restore_click_mode=lambda: None,
                _log_noca=lambda event, **_kw: logs.append(event),
                _say=lambda _msg: None,
                _noca_manager=lambda: mgr,
                _sync_noca_card=lambda force=False: None,
                _sync_noca_overlay=lambda _m, _t: None,
                _hide_noca_overlay=lambda: None,
                _show_noca_error_hud=lambda _msg: None,
                _stop_noca_continuous=lambda _msg="": None,
            )
            CompactPill._pump_send(pill_s)
            return calls, logs

        c_mm, l_mm = _send_noca("Mm-hmm.")
        self.assertEqual(c_mm, [])
        self.assertIn("voice_filler_dropped", l_mm)

        c_open, l_open = _send_noca("Open")
        self.assertEqual(c_open, [])
        self.assertIn("voice_incomplete_dropped", l_open)

    def test_runner_active_friendly_feedback_clipped_echo_and_first_heard_timing(self):
        # 1. Friendly failure feedback never speaks raw "Runner active."
        self.assertIn(
            "still stopping",
            noca.format_spoken_feedback("failure", "runner_active").lower(),
        )
        self.assertIn(
            "rate limited",
            noca.format_spoken_feedback("failure", "model_http_429").lower(),
        )

        # 2. Clipped single-word echo from TTS is dropped; "stop" is never suppressed.
        self.assertTrue(
            noca.is_tts_echo("Pressing", "Pressing Idle status button to activate runner", 1.0)
        )
        self.assertFalse(noca.is_tts_echo("stop", "Stop or approve this action", 1.0))

        # 3. Echo timing uses _noca_first_heard_at (not delayed commit time).
        now = time.monotonic()
        logs: list[str] = []
        calls: list[tuple] = []
        mgr = SimpleNamespace(
            talkback=True,
            snapshot=lambda: {"busy": False, "task": {"task_id": "t1", "status": "succeeded"}},
            start_task=lambda msg, **kw: calls.append(("start", msg)),
        )
        pill = SimpleNamespace(
            _send_pending=True,
            _ask_pending=False,
            _send_since=None,
            _click_window=None,
            _noca_capture="task",
            _noca_reply_request_id="",
            _noca_continuous_capture=True,
            _noca_continuous_active=True,
            _noca_draft_changed_at=None,
            _noca_last_spoken="Pressing Idle status button to activate runner",
            _noca_recent_spoken=(),
            _noca_speak_started_at=now - 10.0,
            _noca_speak_ended_at=now - 7.5,  # commit arrived 7.5s after TTS ended!
            _noca_first_heard_at=now - 7.2,  # but first heard only 0.3s after TTS ended!
            _noca_was_speaking=False,
            _noca_continuous_handled="old",
            _noca_rearm_after=0.0,
            _noca_notice="",
            session=SimpleNamespace(
                busy=False,
                speaking=False,
                speaker=None,
                worker=SimpleNamespace(results_waiting=False),
                last_utterance_was_barge_in=False,
            ),
            _take_noca_utterance=lambda: "Pressing idle status button to activate runner.",
            _restore_click_mode=lambda: None,
            _log_noca=lambda event, **_kw: logs.append(event),
            _say=lambda _msg: None,
            _noca_manager=lambda: mgr,
            _sync_noca_card=lambda force=False: None,
            _sync_noca_overlay=lambda _m, _t: None,
            _hide_noca_overlay=lambda: None,
            _show_noca_error_hud=lambda _msg: None,
            _stop_noca_continuous=lambda _msg="": None,
        )
        CompactPill._pump_send(pill)
        self.assertEqual(calls, [])
        self.assertEqual(logs, ["voice_echo_dropped"])

        # 4. _pump_noca_continuous enforces NOCA_SPEAK_TAIL_SEC even when barge_ready=True,
        #    and holds off during <= 7-word conclusions.
        started: list[tuple[str, bool]] = []
        fake_mgr = SimpleNamespace(
            enabled=True,
            installed=True,
            snapshot=lambda: {"task": {"task_id": "t1", "status": "succeeded", "conclusion": "Done."}},
        )
        pill_tail = SimpleNamespace(
            session=SimpleNamespace(speaking=False, speaker=SimpleNamespace(playback_ref=object())),
            _noca_was_speaking=False,
            _noca_speak_ended_at=time.monotonic() - 0.2,
            _noca_rearm_after=0.0,
            _noca_last_spoken="Pressing Idle status button to activate runner",
            _noca_recent_spoken=(),
            _noca_capture="",
            _noca_continuous_capture=False,
            _noca_continuous_active=True,
            _noca_continuous_handled="",
            _press_talking=False,
            _handsfree=False,
            _click_utterance=False,
            _send_pending=False,
            _noca_manager=lambda: fake_mgr,
            _start_noca_capture=lambda *, kind="task", request_id="", continuous=False: started.append((kind, continuous)),
        )
        CompactPill._pump_noca_continuous(pill_tail)
        self.assertEqual(started, [])

        pill_tail.session.speaking = True
        pill_tail._noca_speak_ended_at = 0.0
        pill_tail._noca_last_spoken = "Pressing Idle status button to activate runner"  # 7 words
        CompactPill._pump_noca_continuous(pill_tail)
        self.assertEqual(started, [])

    def test_top_command_bar_events_duck_and_pending_request(self):
        sent: list[dict] = []
        seen_events: list[tuple[str, object]] = []
        ctrl = noca_overlay.NocaOverlayController(
            enabled=True,
            on_submit=lambda t: seen_events.append(("submit", t)),
            on_mic_toggle=lambda: seen_events.append(("mic", None)),
            on_approve=lambda: seen_events.append(("approve", None)),
            on_approve_all=lambda: seen_events.append(("approve_all", None)),
            on_deny=lambda: seen_events.append(("deny", None)),
        )
        ctrl._send = lambda payload: sent.append(payload) or True
        ctrl._ensure_started = lambda: True
        ctrl._proc = SimpleNamespace(poll=lambda: None)

        ctrl.update_state(
            active=True,
            status="awaiting_input",
            query="Set wallpaper",
            pending_request={"id": "req-1", "kind": "approval", "title": "Confirm wallpaper", "detail": "Change desktop wallpaper"},
            mic_active=True,
        )
        self.assertEqual(sent[-1]["pending_request"]["id"], "req-1")
        self.assertTrue(sent[-1]["mic_active"])

        ctrl.duck(True)
        ctrl.duck(False)
        self.assertEqual(sent[-2], {"cmd": "duck", "hidden": True})
        self.assertEqual(sent[-1], {"cmd": "duck", "hidden": False})

        import io
        fake_stdout = io.StringIO(
            '\n'.join([
                json.dumps({"event": "command_submitted", "text": "pull up reviews"}),
                json.dumps({"event": "mic_toggled"}),
                json.dumps({"event": "approve_clicked"}),
                json.dumps({"event": "approve_all_clicked"}),
                json.dumps({"event": "deny_clicked"}),
            ]) + '\n'
        )
        ctrl._read_loop(SimpleNamespace(stdout=fake_stdout))
        self.assertEqual(
            seen_events,
            [
                ("submit", "pull up reviews"),
                ("mic", None),
                ("approve", None),
                ("approve_all", None),
                ("deny", None),
            ],
        )

        # Verify CompactPill._handle_noca_overlay_submit routes running/paused/awaiting/idle
        routed: list[tuple] = []
        fake_mgr = SimpleNamespace(
            snapshot=lambda: {"task": {"status": "running"}},
            replan_task=lambda t: routed.append(("replan", t)),
            start_task=lambda t, include_context=False: routed.append(("start", t, include_context)),
            resume_paused_task=lambda t="": routed.append(("resume", t)),
            approve=lambda rid, approve_all=False: routed.append(("approve", rid, approve_all)),
            deny=lambda rid: routed.append(("deny", rid)),
            answer=lambda rid, t: routed.append(("answer", rid, t)),
        )
        pill = SimpleNamespace(
            _log_noca=lambda *_a, **_kw: None,
            _noca_manager=lambda: fake_mgr,
            _sync_noca_overlay=lambda *_a: None,
            _sync_noca_card=lambda **_kw: None,
            _show_noca_error_hud=lambda *_a: None,
        )
        CompactPill._handle_noca_overlay_submit(pill, "find black instead")
        fake_mgr.snapshot = lambda: {"task": {"status": "paused"}}
        CompactPill._handle_noca_overlay_submit(pill, "go to reviews")
        fake_mgr.snapshot = lambda: {"task": {"status": "succeeded"}}
        CompactPill._handle_noca_overlay_submit(pill, "open cart")
        fake_mgr.snapshot = lambda: {"task": {"status": "awaiting_input", "pending_request": {"id": "r2", "kind": "approval"}}}
        CompactPill._handle_noca_overlay_submit(pill, "approve")
        CompactPill._handle_noca_overlay_approve(pill, approve_all=True)
        CompactPill._handle_noca_overlay_deny(pill)
        self.assertEqual(
            routed,
            [
                ("replan", "find black instead"),
                ("resume", "go to reviews"),
                ("start", "open cart", True),
                ("approve", "r2", False),
                ("approve", "r2", True),
                ("deny", "r2"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
