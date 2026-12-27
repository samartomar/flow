"""Tests for the opt-in NOCA third-pill desktop-control integration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from flow import noca
from flow.home import Home
from flow.profile import Profile
from flow.ui_compact import (
    CompactPill,
    NOCA_APPROVAL_MAX_RETRIES,
    NOCA_CONTINUOUS_IDLE_SEC,
    NOCA_PARTIAL_STABLE_SEC,
    NOCA_QUIET_BLOCKS,
    NOCA_SPEAK_TAIL_SEC,
    NOCA_TASK,
)


def _wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class NocaCoreTest(unittest.TestCase):
    def test_voice_decision_and_exit_phrase_parsing(self):
        self.assertEqual(noca.parse_voice_decision("Approve"), "approve")
        self.assertEqual(noca.parse_voice_decision("Yes."), "approve")
        self.assertEqual(noca.parse_voice_decision("Go ahead!"), "approve")
        self.assertEqual(noca.parse_voice_decision("approve all"), "approve_all")
        self.assertEqual(noca.parse_voice_decision("Yes to all."), "approve_all")
        self.assertEqual(noca.parse_voice_decision("Deny!"), "deny")
        self.assertEqual(noca.parse_voice_decision("stop task"), "stop")
        self.assertEqual(noca.parse_voice_decision("stop listening"), "stop")
        # Ambiguous utterances must never approve or deny.
        self.assertIsNone(noca.parse_voice_decision("maybe open safari"))
        self.assertIsNone(noca.parse_voice_decision("check that first"))
        self.assertIsNone(noca.parse_voice_decision(""))

        self.assertTrue(noca.is_voice_exit_phrase("stop"))
        self.assertTrue(noca.is_voice_exit_phrase("stop task"))
        self.assertTrue(noca.is_voice_exit_phrase("stop listening"))
        self.assertTrue(noca.is_voice_exit_phrase("End voice."))
        self.assertTrue(noca.is_voice_exit_phrase("done"))
        self.assertTrue(noca.is_voice_exit_phrase("That's all!"))
        self.assertFalse(noca.is_voice_exit_phrase("open done list"))
        self.assertFalse(noca.is_voice_exit_phrase("mark the task done"))

    def test_recent_turns_context_bounded_and_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=False, noca_talkback=False,
                noca_continuous=True, noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            (root / "creds").mkdir(parents=True)
            (root / "creds" / "service-auth-token").write_text("tok\n", encoding="utf-8")
            (root / "creds" / "ca.pem").write_text("ca\n", encoding="utf-8")
            (root / "controllers").mkdir(parents=True)
            suffix = ".exe" if noca.sys.platform == "win32" else ""
            for name in ("computer_controller", "browser_controller", "terminal_controller"):
                (root / "controllers" / f"{name}{suffix}").write_bytes(b"x")
            mgr.agent_bin.parent.mkdir(parents=True, exist_ok=True)
            mgr.agent_bin.write_bytes(b"x")

            queries_sent = []
            conclusions = [
                "First result " + ("a" * 300),
                "Second result",
                "Third result",
                "Fourth result",
                "Fifth result",
            ]

            def fake_cli(args, _token, **_kw):
                if "--query" in args:
                    queries_sent.append(args[args.index("--query") + 1])
                return {"ok": True, "data": {
                    "status": "succeeded", "used_requests": 1,
                    "final": {"conclusion": conclusions.pop(0)}, "requests": [],
                }}

            with (
                mock.patch.object(noca, "discover_models", return_value=[{
                    "id": "local", "base_url": "http://127.0.0.1:11434/v1", "context_window": 32768,
                    "vision": True, "source": "ollama",
                }]),
                mock.patch.object(mgr, "_native_ctrl_available", return_value=False),
                mock.patch.object(mgr, "_computer_request", return_value={"ok": True, "data": {"roots": [{"app_name": "Notes", "title": "Scratch", "focused": True}]}}),
                mock.patch.object(mgr, "_probe_services", return_value={
                    "terminal_ready": True, "browser_ready": True,
                    "computer_up": True, "computer_ready": True, "missing_components": [],
                }),
                mock.patch.object(mgr, "_run_direct_vision_task", return_value={"status": "fallback"}),
                mock.patch.object(mgr, "_run_cli", side_effect=fake_cli),
            ):
                for q in ("task one", "task two", "task three", "task four"):
                    mgr.start_task(q, include_context=True)
                    self.assertTrue(_wait_until(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"))
                # UI display query stays clean.
                self.assertEqual(mgr.snapshot()["task"]["query"], "task four")
                # First call has no prior context.
                self.assertEqual(queries_sent[0], "task one")
                # Second call includes clipped first result.
                self.assertIn("task one", queries_sent[1])
                self.assertIn("…", queries_sent[1])
                self.assertTrue(queries_sent[1].endswith("Current request: task two"))
                # Fourth call keeps only the 3 most recent completed turns.
                self.assertIn("task one", queries_sent[3])
                self.assertIn("task two", queries_sent[3])
                self.assertIn("task three", queries_sent[3])
                # Non-context task omits history.
                mgr.start_task("fifth task", include_context=False)
                self.assertTrue(_wait_until(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"))
                self.assertEqual(queries_sent[4], "fifth task")

            mgr.clear_recent_turns()
            self.assertEqual(mgr._format_query_with_context("next"), "next")
            mgr._recent_turns.append(("old", "res"))
            mgr.clear_task()
            self.assertEqual(mgr._recent_turns, [])

    def test_short_model_label_preserves_ollama_tags(self):
        self.assertEqual(noca._short_model_label("meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K"), "Muse-Glimmer-1.5-30B")
        self.assertEqual(noca._short_model_label("qwen3-vl:2b"), "qwen3-vl:2b")
        self.assertEqual(noca._short_model_label("qwen3-vl:30b"), "qwen3-vl:30b")

    def test_discover_models_across_local_providers(self):
        def fake_probe_all(base_url, models_url, *, source, timeout):
            if ":18869/" in models_url:
                return [{"base_url": base_url, "id": "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K",
                         "label": noca._short_model_label("meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K"),
                         "context_window": 131072, "vision": True, "source": source}]
            if ":18870/" in models_url:
                return [
                    {"base_url": base_url, "id": "ukisai/Swift-Qwen4-35B-A3B-MLX-4bit",
                     "label": noca._short_model_label("ukisai/Swift-Qwen4-35B-A3B-MLX-4bit"),
                     "context_window": 131072, "vision": True, "source": source},
                    {"base_url": base_url, "id": "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K",
                     "label": noca._short_model_label("meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K"),
                     "context_window": 131072, "vision": True, "source": source},
                ]
            if ":11434/" in models_url:
                return [
                    {"base_url": base_url, "id": "qwen3-vl:2b", "label": "qwen3-vl:2b",
                     "context_window": 32768, "vision": True, "source": source},
                    {"base_url": base_url, "id": "qwen3-vl:30b", "label": "qwen3-vl:30b",
                     "context_window": 32768, "vision": True, "source": source},
                ]
            if ":1234/" in models_url:
                return [{"base_url": base_url, "id": "lm-model", "label": "lm-model",
                         "context_window": 32768, "vision": False, "source": source}]
            return []

        with mock.patch.object(noca, "_probe_all_models_url", side_effect=fake_probe_all):
            models = noca.discover_models("")
            picked = noca.detect_model("", "qwen3-vl:2b")
            default_pick = noca.detect_model("")
        self.assertEqual(
            [(m["source"], m["label"], m["base_url"]) for m in models],
            [
                ("splash", "Muse-Glimmer-1.5-30B", "http://127.0.0.1:18869/v1"),
                ("splash", "Swift-Qwen4-35B-A3B-MLX-4bit", "http://127.0.0.1:18870/v1"),
                ("lmstudio", "lm-model", "http://127.0.0.1:1234/v1"),
                ("ollama", "qwen3-vl:2b", "http://127.0.0.1:11434/v1"),
                ("ollama", "qwen3-vl:30b", "http://127.0.0.1:11434/v1"),
            ],
        )
        self.assertEqual(default_pick["source"], "splash")
        self.assertEqual(picked["id"], "qwen3-vl:2b")
        self.assertEqual(picked["base_url"], "http://127.0.0.1:11434/v1")

    def test_detect_model_custom_port(self):
        def fake_probe_all(base_url, models_url, *, source, timeout):
            if ":9999/" in models_url:
                return [{"id": "local", "label": "local", "base_url": base_url,
                         "context_window": 32768, "vision": False, "source": source}]
            return []

        with mock.patch.object(noca, "_probe_all_models_url", side_effect=fake_probe_all):
            found = noca.detect_model("9999")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], "local")
        self.assertEqual(found["source"], "custom")

    def test_verify_sha256_accepts_match_and_rejects_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "archive.bin"
            p.write_bytes(b"noca-test")
            expected = hashlib.sha256(b"noca-test").hexdigest()
            noca.verify_sha256(p, expected)
            with self.assertRaises(ValueError):
                noca.verify_sha256(p, "0" * 64)

    def test_write_agent_config_excludes_bearer_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = noca.write_agent_config(
                root / "agent.toml",
                root / "state",
                root / "ca.pem",
                {"id": "Muse-Glimmer", "base_url": "http://127.0.0.1:8095/v1", "context_window": 131072},
            )
            body = cfg.read_text(encoding="utf-8")
            self.assertIn("coordinate_scale = 1000", body)
            self.assertIn("flat_actions = true", body)
            self.assertIn("constrained_planner_schema = true", body)
            self.assertIn("repair_json_arguments = true", body)
            self.assertIn('api_key = "local"', body)
            self.assertIn("[limits]", body)
            self.assertIn("max_steps = 25", body)
            self.assertIn("max_model_requests = 30", body)
            self.assertIn("request_timeout_seconds = 180", body)
            self.assertIn("[models.planner]", body)
            self.assertIn("[models.terminal_use]", body)
            self.assertIn("[models.computer_use]", body)
            self.assertIn("[models.browser_use]", body)
            self.assertIn("[models.vision]", body)
            self.assertIn("stream = true", body)
            self.assertIn('reasoning_effort = "low"', body)
            self.assertIn("context_compaction_tokens = 91422", body)
            self.assertNotIn("auth_token", body)

    def test_write_controller_env_sets_state_ttls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            creds = root / "creds"
            creds.mkdir()
            for name in ("server-key.pem", "server-cert.pem", "ca.pem"):
                (creds / name).write_text("dummy\n", encoding="utf-8")
            (creds / "service-auth-token").write_text("tok\n", encoding="utf-8")
            ctrl_dir = root / "controllers"
            ctrl_dir.mkdir()
            runner = ctrl_dir / "run_macos.sh"
            runner.write_text(
                "for variable in HOME PATH TMPDIR ${!BROWSER_@} ${!NOCA_@} ${!COMPUTER_INTERACTION_@}; do\n",
                encoding="utf-8",
            )
            env_path = noca.write_controller_env(ctrl_dir, creds)
            body = env_path.read_text(encoding="utf-8")
            self.assertIn("VISUAL_STATE_TTL_MS=120000", body)
            self.assertIn("SEMANTIC_STATE_TTL_MS=120000", body)
            runner_body = runner.read_text(encoding="utf-8")
            self.assertIn("${!VISUAL_STATE_@}", runner_body)
            self.assertIn("${!SEMANTIC_STATE_@}", runner_body)

    def test_write_runtime_shims_is_valid_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            shim_path = noca.write_runtime_shims(Path(tmp) / "runtime")
            self.assertEqual(shim_path.name, "sitecustomize.py")
            source = shim_path.read_text(encoding="utf-8")
            compile(source, str(shim_path), "exec")
            self.assertIn("FLOW_NOCA_MAX_IMAGE_WIDTH", source)
            self.assertIn("BinaryContent", source)

    def test_read_task_progress_from_db_formats_steps_and_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tasks.sqlite3"
            con = sqlite3.connect(db_path)
            con.execute("CREATE TABLE tasks (id TEXT, status TEXT, plan TEXT, used_requests INTEGER)")
            con.execute("CREATE TABLE steps (task_id TEXT, id TEXT)")
            con.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY, task_id TEXT, kind TEXT, payload TEXT)")
            plan = json.dumps({
                "steps": [
                    {"id": "launch-calculator", "profile": "terminal_use"},
                    {"id": "press-789", "profile": "computer_use"},
                ]
            })
            con.execute("INSERT INTO tasks VALUES (?, ?, ?, ?)", ("flow-db1", "running", plan, 6))
            con.execute("INSERT INTO steps VALUES (?, ?)", ("flow-db1", "launch-calculator"))
            con.execute(
                "INSERT INTO events VALUES (1, 'flow-db1', 'audit', ?)",
                (json.dumps({
                    "event": "tool_started",
                    "phase": "executor",
                    "step_id": "press-789",
                    "tool": "computer_action",
                    "arguments": {"actions": [{"action": "click"}]},
                }),),
            )
            con.commit()
            con.close()

            progress = noca.read_task_progress_from_db(db_path, "flow-db1")
            self.assertIsNotNone(progress)
            self.assertEqual(progress["status"], "running")
            self.assertEqual(progress["used_requests"], 6)
            self.assertEqual(progress["current_step_id"], "press-789")
            self.assertEqual(progress["step_speech"], "Press 789")
            self.assertEqual(progress["step_label"], "Step 2/2 · press 789 · Clicking on screen… (6 reqs)")
            self.assertIsNone(noca.read_task_progress_from_db(db_path, "missing"))

    def test_write_skills_platform_gated(self):
        with tempfile.TemporaryDirectory() as tmp:
            mac_dir = noca.write_skills(Path(tmp) / "mac-skills", platform_name="darwin")
            skill_md = mac_dir / "macos-desktop" / "SKILL.md"
            self.assertTrue(skill_md.is_file())
            text = skill_md.read_text(encoding="utf-8")
            self.assertIn("name: macos-desktop", text)
            self.assertIn("kind: planning", text)
            self.assertIn("## Hard Rules", text)
            self.assertIn("NEVER call `osascript`", text)
            self.assertIn("## Interactive App Workflow (Any macOS App)", text)
            self.assertIn("## Document & Editor Apps", text)
            self.assertIn("Launch-Only Requests", text)
            self.assertIn("Follow-Up Requests", text)
            self.assertIn("### Browser (Hybrid Routing)", text)
            self.assertIn("logged-in sites", text)
            self.assertIn("Multi-search / background research", text)
            self.assertIn("open -a", text)
            self.assertNotIn("### Calculator", text)

            win_dir = noca.write_skills(Path(tmp) / "win-skills", platform_name="win32")
            self.assertFalse((win_dir / "macos-desktop").exists())

    def test_run_cli_passes_runtime_and_skills_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mgr = noca.NocaManager(root=root)
            noca.write_runtime_shims(mgr.runtime_dir)
            noca.write_skills(mgr.skills_dir, platform_name="darwin")

            captured_env = {}

            class FakeProc:
                returncode = 0

                def communicate(self, timeout=None):
                    return ('{"ok": true, "data": {}}\n', "")

                def poll(self):
                    return 0

            def fake_popen(cmd, **kwargs):
                captured_env.update(kwargs["env"])
                return FakeProc()

            with mock.patch.object(noca.subprocess, "Popen", side_effect=fake_popen):
                resp = mgr._run_cli(["config", "--check"], "secret-tok")

            self.assertTrue(resp["ok"])
            self.assertEqual(captured_env["NOCA_AGENT_SERVICES__AUTH_TOKEN"], "secret-tok")
            self.assertTrue(captured_env["PYTHONPATH"].startswith(str(mgr.runtime_dir)))
            self.assertEqual(captured_env["FLOW_NOCA_MAX_IMAGE_WIDTH"], str(noca.DEFAULT_MAX_IMAGE_WIDTH))
            self.assertEqual(captured_env["FLOW_NOCA_IMAGE_JPEG_QUALITY"], str(noca.DEFAULT_IMAGE_JPEG_QUALITY))
            self.assertEqual(captured_env["NOCA_SKILLS_DIR"], str(mgr.skills_dir))

    def test_start_task_is_non_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=False, noca_talkback=False,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            (root / "creds").mkdir(parents=True)
            (root / "creds" / "service-auth-token").write_text("tok\n", encoding="utf-8")
            (root / "creds" / "ca.pem").write_text("ca\n", encoding="utf-8")
            (root / "controllers").mkdir(parents=True)
            suffix = ".exe" if noca.sys.platform == "win32" else ""
            for name in ("computer_controller", "browser_controller", "terminal_controller"):
                (root / "controllers" / f"{name}{suffix}").write_bytes(b"x")
            mgr.agent_bin.parent.mkdir(parents=True, exist_ok=True)
            mgr.agent_bin.write_bytes(b"x")

            gate = threading.Event()
            started = threading.Event()

            def slow_start_services():
                started.set()
                gate.wait(timeout=2.0)

            with (
                mock.patch.object(noca, "discover_models", return_value=[{
                    "id": "local", "base_url": "http://127.0.0.1:11434/v1", "context_window": 32768,
                    "vision": True, "source": "ollama",
                }]),
                mock.patch.object(mgr, "_native_ctrl_available", return_value=False),
                mock.patch.object(mgr, "_computer_request", return_value={"ok": True, "data": {"roots": [{"app_name": "Notes", "title": "Scratch", "focused": True}]}}),
                mock.patch.object(mgr, "_probe_services", return_value={
                    "terminal_ready": False, "browser_ready": False,
                    "computer_up": False, "computer_ready": False, "missing_components": [],
                }),
                mock.patch.object(mgr, "start_services", side_effect=slow_start_services),
                mock.patch.object(mgr, "_run_cli", return_value={
                    "ok": True, "data": {"status": "succeeded", "used_requests": 1,
                                         "final": {"conclusion": "Done"}, "requests": []},
                }),
            ):
                t0 = time.monotonic()
                snap = mgr.start_task("check status")
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 0.25)
                self.assertEqual(snap["task"]["status"], "planning")
                self.assertTrue(started.wait(timeout=2.0))
                gate.set()
                self.assertTrue(_wait_until(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"))
                self.assertEqual(mgr.snapshot()["task"]["model_label"], "local")

    def test_apply_progress_snapshot_updates_active_only(self):
        mgr = noca.NocaManager()
        mgr._task = {
            "task_id": "flow-1", "query": "open calculator", "model_label": "Muse-Glimmer-1.5-30B",
            "status": "planning", "used_requests": 0, "step_label": "Planning…",
            "conclusion": "", "error": "", "pending_request": None, "auto_approve_run": True,
        }
        mgr._apply_progress_snapshot("flow-1", {
            "ok": True,
            "data": {
                "status": "running", "used_requests": 3,
                "steps": [{"step_id": "open-calculator", "profile": "terminal_use", "status": "running"}],
            },
        })
        task = mgr.snapshot()["task"]
        self.assertEqual(task["used_requests"], 3)
        self.assertEqual(task["step_label"], "Terminal · open calculator (3 reqs)")

        # Never overwrite a terminal state.
        mgr._task["status"] = "succeeded"
        mgr._task["step_label"] = "Done"
        mgr._apply_progress_snapshot("flow-1", {
            "ok": True,
            "data": {"status": "running", "used_requests": 4, "steps": []},
        })
        self.assertEqual(mgr.snapshot()["task"]["status"], "succeeded")
        self.assertEqual(mgr.snapshot()["task"]["step_label"], "Done")

    def test_sync_noca_card_shows_model_label_and_live_progress(self):
        mgr = SimpleNamespace(
            enabled=True,
            talkback=False,
            snapshot=lambda: {
                "revision": 7, "version": "v0.0.2", "installed": True, "busy": True,
                "task": {
                    "task_id": "flow-1", "query": "Open calculator",
                    "model_label": "Muse-Glimmer-1.5-30B",
                    "status": "running", "used_requests": 2,
                    "step_label": "Terminal · open calculator (2 reqs)",
                    "auto_approve_run": True, "pending_request": None,
                },
            },
        )
        pill = SimpleNamespace(
            _noca_manager=lambda: mgr,
            _noca_notice="",
            _noca_revision=-1,
            _panel_mode=None,
            _panel_open=False,
            _card_title="",
            _panel_heard="",
            _panel_result="",
            _sync_shell=lambda: None,
            _draw=lambda: None,
        )
        CompactPill._sync_noca_card(pill, force=True)
        self.assertEqual(pill._card_title, "Computer · Muse-Glimmer-1.5-30B")
        self.assertEqual(pill._panel_result, "Terminal · open calculator (2 reqs) · Auto-approve on")

    def test_format_approval_summary(self):
        title, detail = noca.format_approval_summary([{
            "tool": "terminal",
            "profile": "terminal_use",
            "args": {"command": "run", "shell_command": "ls -la ~/Downloads"},
        }])
        self.assertEqual(title, "Approve Terminal")
        self.assertEqual(detail, "ls -la ~/Downloads")

    def test_state_machine_auto_approve_and_approve_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=False, noca_talkback=False, noca_endpoint="",
                save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            (root / "creds").mkdir(parents=True)
            (root / "creds" / "service-auth-token").write_text("tok\n", encoding="utf-8")
            (root / "creds" / "ca.pem").write_text("ca\n", encoding="utf-8")
            (root / "controllers").mkdir(parents=True)
            suffix = ".exe" if noca.sys.platform == "win32" else ""
            for name in ("computer_controller", "browser_controller", "terminal_controller"):
                (root / "controllers" / f"{name}{suffix}").write_bytes(b"x")
            mgr.agent_bin.parent.mkdir(parents=True, exist_ok=True)
            mgr.agent_bin.write_bytes(b"x")

            calls = []
            responses = [
                {"ok": True, "data": {
                    "status": "awaiting_input", "used_requests": 2,
                    "requests": [{"id": "req-1", "status": "pending", "payload": {
                        "question": "Approve?",
                        "approvals": [{"tool": "terminal", "args": {"shell_command": "echo 1"}}],
                    }}],
                }},
                {"ok": True, "data": {}},  # respond req-1
                {"ok": True, "data": {
                    "status": "awaiting_input", "used_requests": 3,
                    "requests": [{"id": "req-2", "status": "pending", "payload": {
                        "question": "Approve?",
                        "approvals": [{"tool": "terminal", "args": {"shell_command": "echo 2"}}],
                    }}],
                }},
                {"ok": True, "data": {}},  # auto-respond req-2
                {"ok": True, "data": {
                    "status": "awaiting_input", "used_requests": 4,
                    "requests": [{"id": "req-3", "status": "pending", "payload": {
                        "question": "Which folder should I save to?",
                        "approvals": [],
                    }}],
                }},
                {"ok": True, "data": {}},  # respond req-3 answer
                {"ok": True, "data": {
                    "status": "succeeded", "used_requests": 5,
                    "final": {"conclusion": "All done."},
                    "requests": [],
                }},
            ]

            def fake_cli(args, token, **_kw):
                self.assertEqual(token, "tok")
                calls.append(args)
                return responses.pop(0)

            with (
                mock.patch.object(noca, "discover_models", return_value=[{
                    "id": "Muse-Glimmer", "base_url": "http://127.0.0.1:8095/v1", "context_window": 131072,
                }]),
                mock.patch.object(mgr, "_try_fast_ax_task", return_value=None),
                mock.patch.object(mgr, "_run_direct_vision_task", return_value={"status": "fallback"}),
                mock.patch.object(mgr, "_native_ctrl_available", return_value=False),
                mock.patch.object(mgr, "_computer_request", return_value={"ok": True, "data": {"roots": [{"app_name": "Notes", "title": "Scratch", "focused": True}]}}),
                mock.patch.object(mgr, "_probe_services", return_value={
                    "terminal_ready": True, "browser_ready": True,
                    "computer_up": True, "computer_ready": True, "missing_components": [],
                }),
                mock.patch.object(mgr, "_run_cli", side_effect=fake_cli),
            ):
                mgr.start_task("do a thing")
                self.assertTrue(_wait_until(lambda: (mgr.snapshot().get("task") or {}).get("status") == "awaiting_input"))
                self.assertEqual(mgr.snapshot()["task"]["pending_request"]["id"], "req-1")
                self.assertNotIn("--approve-tools", calls[0])

                # Approve all auto-approves req-2, then pauses on clarifying question req-3.
                mgr.approve("req-1", approve_all=True)
                self.assertTrue(_wait_until(
                    lambda: ((mgr.snapshot().get("task") or {}).get("pending_request") or {}).get("id") == "req-3"
                ))
                self.assertEqual(mgr.snapshot()["task"]["pending_request"]["kind"], "question")

                mgr.answer("req-3", "Downloads")
                self.assertTrue(_wait_until(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"))
                self.assertEqual(mgr.snapshot()["task"]["conclusion"], "All done.")

    def test_spawn_loop_retries_transient_runner_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=True, noca_approval_mode="auto",
                noca_talkback=False, noca_continuous=False, noca_debug_log=False,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            mgr.token_path.parent.mkdir(parents=True, exist_ok=True)
            mgr.token_path.write_text("tok", encoding="utf-8")
            with mgr._lock:
                mgr._task = {"task_id": "t-retry", "query": "hi", "status": "running", "auto_approve_run": True}
            seq = [
                {"ok": False, "error": {"code": "runner_active", "message": "Runner active."}},
                {"ok": True, "data": {"status": "succeeded", "used_requests": 1, "final": {"conclusion": "Done."}}},
            ]
            with (
                mock.patch.object(mgr, "_run_cli", side_effect=seq) as run_mock,
                mock.patch("flow.noca.time.sleep", return_value=None),
            ):
                mgr._spawn_loop("t-retry", ["run", "--task-id", "t-retry"], auto_approve_run=True)
                self.assertTrue(_wait_until(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"))
            self.assertEqual(run_mock.call_count, 2)
            self.assertEqual(mgr.snapshot()["task"]["conclusion"], "Done.")

    def test_start_task_uses_approve_tools_flag_when_auto_approve_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=True, noca_talkback=False, noca_endpoint="",
                save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            (root / "creds").mkdir(parents=True)
            (root / "creds" / "service-auth-token").write_text("tok\n", encoding="utf-8")
            (root / "creds" / "ca.pem").write_text("ca\n", encoding="utf-8")
            (root / "controllers").mkdir(parents=True)
            suffix = ".exe" if noca.sys.platform == "win32" else ""
            for name in ("computer_controller", "browser_controller", "terminal_controller"):
                (root / "controllers" / f"{name}{suffix}").write_bytes(b"x")
            mgr.agent_bin.parent.mkdir(parents=True, exist_ok=True)
            mgr.agent_bin.write_bytes(b"x")

            seen = []

            def fake_cli(args, _token, **_kw):
                seen.append(args)
                return {"ok": True, "data": {"status": "succeeded", "used_requests": 2,
                                             "final": {"conclusion": "Done"}, "requests": []}}

            with (
                mock.patch.object(noca, "discover_models", return_value=[{
                    "id": "Muse-Glimmer", "base_url": "http://127.0.0.1:8095/v1", "context_window": 131072,
                }]),
                mock.patch.object(mgr, "_try_fast_ax_task", return_value=None),
                mock.patch.object(mgr, "_run_direct_vision_task", return_value={"status": "fallback"}),
                mock.patch.object(mgr, "_native_ctrl_available", return_value=False),
                mock.patch.object(mgr, "_computer_request", return_value={"ok": True, "data": {"roots": [{"app_name": "Notes", "title": "Scratch", "focused": True}]}}),
                mock.patch.object(mgr, "_probe_services", return_value={
                    "terminal_ready": True, "browser_ready": True,
                    "computer_up": True, "computer_ready": True, "missing_components": [],
                }),
                mock.patch.object(mgr, "_run_cli", side_effect=fake_cli),
            ):
                mgr.start_task("open hacker news")
                self.assertTrue(_wait_until(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"))
            self.assertIn("--approve-tools", seen[0])


class NocaIntegrationTest(unittest.TestCase):
    def test_profile_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.json"
            p = Profile(path)
            p.noca_enabled = True
            p.noca_auto_approve = True
            p.noca_talkback = True
            p.noca_continuous = True
            p.noca_endpoint = "http://127.0.0.1:8095/v1"
            p.noca_model = "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K"
            self.assertTrue(p.save())
            loaded = Profile(path)
            self.assertTrue(loaded.load())
            self.assertTrue(loaded.noca_enabled)
            self.assertTrue(loaded.noca_auto_approve)
            self.assertTrue(loaded.noca_talkback)
            self.assertTrue(loaded.noca_continuous)
            self.assertEqual(loaded.noca_endpoint, "http://127.0.0.1:8095/v1")
            self.assertEqual(loaded.noca_model, "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K")

    def test_settings_api_noca_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Profile(Path(tmp) / "profile.json")
            session = SimpleNamespace(
                post=lambda fn: fn(),
                asr=SimpleNamespace(loaded=True, loading=False),
                mic=SimpleNamespace(device_name="Mic", want=None, pinned=None),
                workspace=None, provider="claude", muted=True,
                profile=profile, speaker=None,
                exchanges=(), cli=None, cli_model="", cli_effort="low",
                agent_busy=False, asking=False,
            )
            home = Home(session, profile=profile)
            try:
                status, data = home.api.handle("POST", "/api/settings/noca", {"action": "enable", "on": True})
                self.assertEqual(status, 200)
                self.assertTrue(data["enabled"])
                status, data = home.api.handle("POST", "/api/settings/noca", {"action": "auto_approve", "on": True})
                self.assertEqual(status, 200)
                self.assertTrue(data["auto_approve"])
                status, data = home.api.handle("POST", "/api/settings/noca", {"action": "continuous", "on": True})
                self.assertEqual(status, 200)
                self.assertTrue(data["continuous"])
                self.assertTrue(profile.noca_continuous)
                with mock.patch.object(noca, "discover_models", return_value=[]):
                    status, data = home.api.handle("POST", "/api/settings/noca", {
                        "action": "select_model",
                        "endpoint": "http://127.0.0.1:11434/v1",
                        "model": "qwen3-vl:2b",
                    })
                self.assertEqual(status, 200)
                self.assertEqual(data["endpoint"], "http://127.0.0.1:11434/v1")
                self.assertEqual(data["selected_model"], "qwen3-vl:2b")
                with mock.patch.object(noca.subprocess, "Popen") as popen:
                    status, _ = home.api.handle("POST", "/api/settings/noca", {
                        "action": "open_privacy", "target": "reveal",
                    })
                self.assertEqual(status, 200)
                if noca.sys.platform == "darwin":
                    popen.assert_called_once()
                status, _ = home.api.handle("POST", "/api/settings/noca", {
                    "action": "open_privacy", "target": "bogus",
                })
                self.assertEqual(status, 400)
                status, data = home.api.handle("POST", "/api/settings/noca", {"action": "bogus"})
                self.assertEqual(status, 400)
            finally:
                home.close()

    def test_third_pill_geometry_and_card_actions(self):
        mgr = SimpleNamespace(
            enabled=True,
            snapshot=lambda: {
                "revision": 1, "version": "v0.0.2", "installed": True, "busy": False,
                "model": {"id": "Muse-Glimmer"},
                "task": {
                    "task_id": "flow-1", "query": "list files", "status": "awaiting_input",
                    "pending_request": {"id": "req-1", "kind": "approval",
                                        "title": "Approve Terminal", "detail": "ls -la"},
                },
            },
        )
        pill = SimpleNamespace(
            _mac_workspace=lambda: True,
            session=SimpleNamespace(home=SimpleNamespace(noca=mgr)),
            _noca_notice="",
        )
        pill._noca_manager = lambda: CompactPill._noca_manager(pill)
        pill._noca_pill_shown = lambda: CompactPill._noca_pill_shown(pill)
        pill._group_inset = lambda: CompactPill._group_inset(pill)
        self.assertEqual(CompactPill._group_inset(pill), 0)
        rects = CompactPill._split_rects(pill)
        self.assertEqual(len(rects), 3)
        self.assertEqual(rects[2][0], "noca")
        actions = CompactPill._noca_card_actions(pill)
        self.assertEqual([a[0] for a in actions], ["Stop", "Deny", "Approve all", "Approve"])

        mgr.enabled = False
        self.assertEqual(CompactPill._group_inset(pill), 21)
        self.assertEqual(len(CompactPill._split_rects(pill)), 2)

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_settings_js_renders_noca_card(self):
        js = Path("flow/home/static/settings_speech_agent.js").resolve()
        script = f"""
const registered = {{}};
global.window = {{
  FlowSettings: {{
    esc: (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]),
    switchRow: ({{name, value, on, action, disabled}}) =>
      `<button data-act="${{action}}" aria-checked="${{on ? 'true' : 'false'}}"${{disabled ? ' disabled' : ''}}>${{name}}: ${{value}}</button>`,
    registerSection: (name, def) => {{ registered[name] = def; }},
  }},
}};
global.document = {{ addEventListener: () => {{}} }};
require({json.dumps(str(js))});
const html = registered.agent.render({{
  agent: {{preferences: {{selected: 'auto'}}}},
  ask: {{speaks: false}},
  projects: {{recent: []}},
  noca: {{
    supported: true, enabled: true, auto_approve: true, talkback: false, continuous: true,
    version: 'v0.0.2', installed: true, installing: false, busy: false, endpoint: '',
    model: {{id: 'meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K', label: 'Muse-Glimmer-1.5-30B', base_url: 'http://127.0.0.1:18869/v1', vision: true, source: 'splash'}},
    models: [
      {{id: 'meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K', label: 'Muse-Glimmer-1.5-30B', base_url: 'http://127.0.0.1:18869/v1', vision: true, source: 'splash'}},
      {{id: 'qwen3-vl:2b', label: 'qwen3-vl:2b', base_url: 'http://127.0.0.1:11434/v1', vision: true, source: 'ollama'}},
    ],
    services: {{terminal_ready: true, browser_ready: true, computer_up: true, computer_ready: false}},
    computer_binary: '/Users/samar/.flow/noca/controllers/computer_controller',
  }},
}}, {{HERE: 'this Mac', icon: () => '', C: {{text: '#fff', soft: '#999'}}, current: () => 'settings', api: () => Promise.resolve({{}})}});
if (!html.includes('Desktop control (NOCA)')) throw new Error('missing card heading');
if (!html.includes('Action approval')) throw new Error('missing approval policy');
if (!html.includes('Sensitive only')) throw new Error('missing sensitive tier');
if (!html.includes('Every step')) throw new Error('missing always tier');
if (!html.includes('Test model')) throw new Error('missing test model button');
if (!html.includes('ChatGPT (Codex)')) throw new Error('missing codex preset');
if (!html.includes('Continuous voice')) throw new Error('missing continuous voice switch');
if (!html.includes('Voice feedback')) throw new Error('missing voice feedback switch');
if (!html.includes('noca-model-select')) throw new Error('missing model selector');
if (!html.includes('ollama · qwen3-vl:2b (:11434)')) throw new Error('missing ollama option');
if (!html.includes('Reveal binary')) throw new Error('missing reveal button');
if (!html.includes('Screen Recording')) throw new Error('missing screen button');
if (!html.includes('Muse-Glimmer-1.5-30B')) throw new Error('missing model label');
if (!html.includes('Accessibility')) throw new Error('missing TCC hint');
console.log('OK');
"""
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        self.assertEqual(proc.stdout.strip(), "OK")

    def test_continuous_start_uses_handsfree_session_start_not_talk_start(self):
        calls = []
        session = SimpleNamespace(
            mode="dictate",
            draft=SimpleNamespace(text="", revision=1),
            profile=SimpleNamespace(sounds=False),
            start=lambda: calls.append("start") or True,
            talk_start=lambda: calls.append("talk_start") or True,
            toggle_mode=lambda to=None: setattr(session, "mode", to),
        )
        pill = SimpleNamespace(
            session=session,
            _handsfree=False,
            _press_talking=False,
            _click_utterance=False,
            _capture_blocked=lambda: False,
            _say=lambda _msg: None,
            _panel_mode=NOCA_TASK,
            _close_panel=lambda: calls.append("close_panel"),
            _restore_click_mode=lambda: calls.append("restore_click_mode"),
            armed=False,
            _mic_gone=True,
            _hold_words="stale",
            _send_pending=True,
            _ask_pending=True,
            _send_since=1.0,
        )
        CompactPill._start_noca_capture(pill, kind="task", continuous=True)
        self.assertEqual(calls, ["start"])
        self.assertFalse(pill._mic_gone)
        self.assertTrue(pill.armed)
        self.assertTrue(pill._press_talking)
        self.assertTrue(pill._click_utterance)
        self.assertTrue(pill._noca_continuous_capture)
        self.assertEqual(pill._hold_words, "")
        self.assertFalse(pill._send_pending)
        self.assertEqual(pill._noca_partial_text, "")
        self.assertIsNone(pill._noca_partial_since)

    def test_continuous_pause_to_send_and_rearm_after_speech(self):
        clock = [100.0]
        finished = []
        started = []
        stopped = []
        mgr = SimpleNamespace(
            enabled=True,
            installed=True,
            continuous=True,
            clear_recent_turns=lambda: None,
            snapshot=lambda: {
                "revision": 2, "installed": True, "enabled": True, "busy": False,
                "task": {"task_id": "flow-1", "status": "succeeded", "conclusion": "Done"},
            },
        )
        draft = SimpleNamespace(text="open calculator", revision=1)
        gate = SimpleNamespace(speaking=True)
        worker = SimpleNamespace(results_waiting=False)
        session = SimpleNamespace(
            draft=draft, busy=False, speaking=False, gate=gate, worker=worker,
            mode="dictate", home=SimpleNamespace(noca=mgr),
        )
        pill = SimpleNamespace(
            session=session,
            _noca_manager=lambda: mgr,
            _noca_capture="task",
            _noca_reply_request_id="",
            _noca_continuous_active=True,
            _noca_continuous_capture=True,
            _noca_continuous_handled="",
            _noca_listen_since=100.0,
            _noca_draft_changed_at=100.0,
            _noca_last_draft_rev=1,
            _noca_partial_text="",
            _noca_partial_since=None,
            _noca_speak_ended_at=0.0,
            _noca_was_speaking=False,
            _noca_approval_retries=0,
            _noca_rearm_after=0.0,
            _press_talking=True,
            _handsfree=False,
            _click_utterance=True,
            _send_pending=False,
            _draft_at_hold="",
            _hold_words="open calculator",
            _finish_noca_continuous_capture=lambda send=False, speculative_text="": finished.append(send),
            _stop_noca_continuous=lambda msg="": stopped.append(msg),
            _start_noca_capture=lambda **kw: started.append(kw),
        )
        with mock.patch("flow.ui_compact.time.monotonic", side_effect=lambda: clock[0]):
            # Fast path: while gate.speaking is True and partial is fresh, do not send.
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(finished, [])

            # The instant gate closes with settled draft text, commit immediately (no extra wait).
            gate.speaking = False
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(finished, [True])

            # Fallback path: room/fan noise keeps gate.speaking=True with empty draft;
            # punctuation-only jitter does not reset timer, and busy=True does not block commit.
            gate.speaking = True
            session.busy = True
            draft.text = ""
            pill._hold_words = "check battery level"
            pill._noca_partial_text = ""
            pill._noca_partial_since = None
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(len(finished), 1)
            clock[0] += NOCA_PARTIAL_STABLE_SEC - 0.1
            pill._hold_words = "Check battery level."
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(len(finished), 1)
            clock[0] += 0.2
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(finished, [True, True])
            session.busy = False

            # Idle silence shuts off continuous voice cleanly.
            draft.text = ""
            pill._hold_words = ""
            pill._noca_partial_text = ""
            pill._noca_partial_since = None
            pill._noca_draft_changed_at = None
            pill._noca_listen_since = clock[0]
            clock[0] += NOCA_CONTINUOUS_IDLE_SEC + 0.01
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(len(stopped), 1)
            self.assertIn("silence", stopped[0])

            # Half-duplex echo protection before auto-rearming after task completion.
            pill._noca_capture = ""
            pill._noca_continuous_capture = False
            pill._press_talking = False
            pill._click_utterance = False
            session.speaking = True
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(started, [])

            session.speaking = False
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(started, [])
            clock[0] += NOCA_SPEAK_TAIL_SEC + 0.05
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(started, [{"kind": "task", "continuous": True}])

            # Same task_id:status must never re-arm twice.
            CompactPill._pump_noca_continuous(pill)
            self.assertEqual(len(started), 1)
            self.assertGreater(NOCA_QUIET_BLOCKS, 0)

    def test_continuous_voice_approval_and_reply_routing(self):
        calls = []
        said = []
        mgr = SimpleNamespace(
            enabled=True,
            approve=lambda req_id, approve_all=False, from_voice=False: calls.append(("approve", req_id, approve_all)),
            deny=lambda req_id: calls.append(("deny", req_id)),
            stop_task=lambda: calls.append(("stop",)),
            answer=lambda req_id, text: calls.append(("answer", req_id, text)),
            start_task=lambda text, include_context=False: calls.append(("start", text, include_context)),
            clear_recent_turns=lambda: None,
        )

        def run_case(kind, text, *, req_id="req-1", continuous=True):
            pill = SimpleNamespace(
                session=SimpleNamespace(
                    busy=False,
                    worker=SimpleNamespace(results_waiting=False),
                    draft=SimpleNamespace(text=text),
                ),
                _send_pending=True,
                _ask_pending=False,
                _send_since=None,
                _click_window=None,
                _handsfree_tail=False,
                _noca_capture=kind,
                _noca_reply_request_id=req_id,
                _noca_continuous_capture=continuous,
                _noca_continuous_active=continuous,
                _noca_continuous_handled="handled",
                _noca_draft_changed_at=1.0,
                _noca_approval_retries=0,
                _noca_rearm_after=0.0,
                _noca_notice="",
                panel_flows=False,
                _strip_is_free=lambda: True,
                _say=said.append,
                _take_noca_utterance=lambda: text,
                _restore_click_mode=lambda: None,
                _noca_manager=lambda: mgr,
                _sync_noca_card=lambda force=False: None,
                _stop_noca_continuous=lambda msg="": calls.append(("end_voice", msg)),
            )
            CompactPill._pump_send(pill)
            return pill

        run_case("approval", "approve all")
        run_case("approval", "Yes.")
        run_case("approval", "deny")
        run_case("approval", "stop")
        ambig = run_case("approval", "hmm maybe wait")
        self.assertEqual(ambig._noca_approval_retries, 1)
        self.assertEqual(ambig._noca_continuous_handled, "")
        self.assertIn("Say approve, approve all, deny, or stop", said)
        run_case("reply", "Save it in Downloads")
        run_case("task", "stop listening")
        run_case("task", "now divide by 4")

        self.assertEqual(calls, [
            ("approve", "req-1", True),
            ("approve", "req-1", False),
            ("deny", "req-1"),
            ("end_voice", ""),
            ("stop",),
            ("answer", "req-1", "Save it in Downloads"),
            ("end_voice", "NOCA voice ended"),
            ("start", "now divide by 4", True),
        ])
        self.assertGreaterEqual(NOCA_APPROVAL_MAX_RETRIES, 1)

    def test_partial_updates_hold_words_even_when_panel_flows_true_during_noca_capture(self):
        ev = SimpleNamespace(kind="partial", text="open calculator")
        session = SimpleNamespace(
            events=lambda: [ev],
            speaker=None,
            draft=SimpleNamespace(text=""),
            agent_busy=False,
        )
        pill = SimpleNamespace(
            session=session,
            panel_flows=True,
            _click_window=None,
            _noca_capture="task",
            _capture_wanted=lambda: True,
            _hold_words="",
            _handsfree=False,
            _handsfree_heard_at=0.0,
            _panel_open=False,
            _side_since=None,
            _mac_workspace=lambda: True,
            _landing=None,
            _clear_landing=lambda: None,
        )
        CompactPill._pump_events(pill)
        self.assertEqual(pill._hold_words, "open calculator")

    def test_on_release_routes_continuous_noca_through_activate_not_talk_end(self):
        calls = []
        pill = SimpleNamespace(
            _split_press="",
            _press_at=1.0,
            _press_talking=True,
            _press_moved=False,
            _noca_capture="task",
            _noca_continuous_capture=True,
            _mac_trace_press=lambda *_a, **_kw: None,
            _activate_noca_capsule=lambda: calls.append("activate"),
            _talk_end=lambda send=False: calls.append(("talk_end", send)),
            _tap=lambda: calls.append("tap"),
        )
        CompactPill._on_release(pill)
        self.assertEqual(calls, ["activate"])

    def test_stop_noca_continuous_always_pauses_capturing_mic(self):
        paused = []
        cleared = []
        session = SimpleNamespace(
            capturing=True,
            pause=lambda finish=False: paused.append(finish),
            draft=SimpleNamespace(text="", clear=lambda: None),
        )
        mgr = SimpleNamespace(clear_recent_turns=lambda: cleared.append(True))
        pill = SimpleNamespace(
            session=session,
            _noca_capture="",
            _noca_reply_request_id="",
            _noca_continuous_active=True,
            _noca_continuous_capture=False,
            _noca_continuous_handled="t1:succeeded",
            _noca_draft_changed_at=1.0,
            _noca_partial_text="hello",
            _noca_partial_since=1.0,
            _noca_approval_retries=1,
            _noca_rearm_after=2.0,
            _press_talking=True,
            _click_utterance=True,
            armed=True,
            _hold_words="hello",
            _noca_manager=lambda: mgr,
            _take_noca_utterance=lambda: "",
            _restore_click_mode=lambda: None,
            _say=lambda _msg: None,
            _draw=lambda: None,
        )
        CompactPill._stop_noca_continuous(pill)
        self.assertEqual(paused, [False])
        self.assertEqual(cleared, [True])
        self.assertFalse(pill.armed)
        self.assertFalse(pill._press_talking)
        self.assertFalse(pill._click_utterance)
        self.assertFalse(pill._noca_continuous_active)
        self.assertEqual(pill._noca_partial_text, "")
        self.assertIsNone(pill._noca_partial_since)

    def test_talkback_speaks_questions_approvals_failures_and_results_once(self):
        spoken = []
        keys_seen = set()

        def mark_spoken(key):
            if not key or key in keys_seen:
                return False
            keys_seen.add(key)
            return True

        mgr = SimpleNamespace(talkback=True, mark_spoken=mark_spoken)
        speaker = SimpleNamespace(say=spoken.append)
        pill = SimpleNamespace(
            session=SimpleNamespace(speaker=speaker),
            _noca_continuous_active=True,
        )

        step_task = {
            "task_id": "t1", "status": "running",
            "current_step_id": "launch-calculator",
            "step_speech": "Launch calculator",
        }
        question_task = {
            "task_id": "t1", "status": "awaiting_input",
            "pending_request": {"id": "r1", "kind": "question", "question": "Which folder?"},
        }
        approval_task = {
            "task_id": "t1", "status": "awaiting_input",
            "pending_request": {"id": "r2", "kind": "approval", "title": "Approve Terminal"},
        }
        done_task = {"task_id": "t1", "status": "succeeded", "conclusion": "Saved the report."}
        failed_task = {"task_id": "t1", "status": "failed", "error": "Window not found."}

        CompactPill._speak_noca_event(pill, mgr, step_task)
        CompactPill._speak_noca_event(pill, mgr, step_task)
        CompactPill._speak_noca_event(pill, mgr, question_task)
        CompactPill._speak_noca_event(pill, mgr, question_task)
        CompactPill._speak_noca_event(pill, mgr, approval_task)
        CompactPill._speak_noca_event(pill, mgr, approval_task)
        CompactPill._speak_noca_event(pill, mgr, done_task)
        CompactPill._speak_noca_event(pill, mgr, done_task)
        CompactPill._speak_noca_event(pill, mgr, failed_task)
        CompactPill._speak_noca_event(pill, mgr, failed_task)

        self.assertEqual(spoken, [
            "Launch calculator",
            "Which folder?",
            "Approve Terminal. Say approve, approve all, deny, or stop.",
            "Saved the report.",
            "Window not found.",
        ])


if __name__ == "__main__":
    unittest.main()
