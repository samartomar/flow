"""Tests for Phase C: whiteboard HUD, arbiter, safety hardening, modes, Codex lockdown & native Ollama."""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow import noca, noca_arbiter, noca_codex, noca_direct, noca_overlay, profile as profile_mod  # noqa: E402
from flow.home.services.settings import SettingsService  # noqa: E402


class _FakeHTTPResp:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> bool:
        return False


class GuardrailsAndSwiftTests(unittest.TestCase):
    def test_no_network_imports_in_pure_modules(self):
        forbidden = ("urllib", "http.client", "socket")
        for rel in ("flow/noca_direct.py", "flow/noca_arbiter.py", "flow/noca_verify.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            for mod in forbidden:
                self.assertNotIn(f"import {mod}", src, f"{rel} must not import {mod}")
                self.assertNotIn(f"from {mod}", src, f"{rel} must not import from {mod}")

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_hud_swift_compiles_with_warnings_as_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "flow-noca-hud"
            proc = subprocess.run(
                [
                    "/usr/bin/xcrun", "swiftc", "-O", "-warnings-as-errors",
                    "-swift-version", "5", "-parse-as-library",
                    "-o", str(out), str(ROOT / "native" / "flow_noca_hud.swift"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            out.unlink(missing_ok=True)


class ArbiterAndUndoJournalTests(unittest.TestCase):
    def test_priority_constants(self):
        self.assertEqual(noca_arbiter.STOP, 100)
        self.assertEqual(noca_arbiter.USER_INPUT, 50)
        self.assertEqual(noca_arbiter.PAUSE_BTN, 40)
        self.assertEqual(noca_arbiter.STEER, 30)
        self.assertEqual(noca_arbiter.VOICE_SOFT, 20)

    def test_target_yield_policy_backoff_and_manual(self):
        policy = noca_arbiter.TargetYieldPolicy()
        self.assertEqual(policy.record_yield(False), 3.0)
        self.assertEqual(policy.record_yield(False), 6.0)
        self.assertEqual(policy.record_yield(False), 12.0)
        self.assertIsNone(policy.record_yield(False))
        policy.reset()
        self.assertEqual(policy.record_yield(False), 3.0)
        self.assertIsNone(policy.record_yield(True))

    def test_task_arbiter_voice_soft_filler_stop_pause_and_priority(self):
        arb = noca_arbiter.TaskArbiter()
        arb.hold_voice_soft()
        self.assertTrue(arb.should_pause_next_step())

        # Empty and filler utterances discard without resetting pending signals.
        for filler in ("", "um", "uh...", "Hmm", "ah", "er"):
            arb.hold_voice_soft()
            self.assertEqual(arb.release_voice_soft(filler), "resume")
            self.assertFalse(arb.should_pause_next_step())

        arb.signal("steer", "scroll right")
        arb.hold_voice_soft()
        self.assertEqual(arb.release_voice_soft("um"), "resume")
        self.assertTrue(arb.should_pause_next_step())
        self.assertEqual(arb.pop_pending(), ("steer", "scroll right"))

        arb.signal("steer", "keep going")
        arb.hold_voice_soft()
        self.assertEqual(
            arb.release_voice_soft("stop right now", is_stop_fn=lambda t: "stop" in t.lower()),
            "stop",
        )
        self.assertEqual(arb.pop_pending(), ("stop", "stop right now"))

        arb.hold_voice_soft()
        self.assertEqual(
            arb.release_voice_soft("pause please", is_pause_fn=lambda t: "pause" in t.lower()),
            "pause",
        )
        self.assertEqual(arb.pop_pending(), ("pause_btn", "pause please"))

        # Higher priority signal cannot be overwritten by lower priority.
        arb.signal("stop", "halt")
        arb.signal("steer", "ignored")
        self.assertEqual(arb.pop_pending(), ("stop", "halt"))
        self.assertIsNone(arb.pop_pending())

        arb.signal("steer", "x")
        arb.clear()
        self.assertFalse(arb.should_pause_next_step())

    def test_action_undo_journal_lifo_secret_and_no_clobber(self):
        journal = noca_arbiter.ActionUndoJournal(max_entries=3)
        journal.record_field_edit("Notes", "w1", "r1", "old", "new", is_secret=True)
        self.assertIsNone(journal.peek())

        journal.record_app_switch("Safari", "Notes")
        journal.record_field_edit("Notes", "w1", "r2", "hello", "hello world")

        # Refuses to clobber if user edited the field afterwards.
        self.assertIsNone(journal.build_undo_step(current_text="user edited"))
        self.assertEqual(
            journal.build_undo_step(current_text="hello world"),
            {"kind": "field_restore", "app": "Notes", "root_id": "w1", "ref": "r2", "text": "hello"},
        )
        self.assertEqual(journal.pop()["kind"], "field_edit")
        self.assertEqual(journal.build_undo_step(), {"kind": "app_restore", "app": "Safari"})

        journal.record_app_switch("A", "B")
        journal.record_app_switch("B", "C")
        journal.record_app_switch("C", "D")
        self.assertEqual(len(journal), 3)
        self.assertEqual(journal.peek()["to_app"], "D")
        journal.clear()
        self.assertIsNone(journal.peek())


class SafetyHardeningTests(unittest.TestCase):
    def test_classify_action_risk_matrix(self):
        # Terminal + Enter / Space / Cmd+V -> hand_only run
        r_term = noca_direct.classify_action_risk(
            [{"action": "key_press", "key": "return"}],
            front_app="Terminal",
        )
        self.assertTrue(r_term["sensitive"])
        self.assertEqual(r_term["category"], "run")
        self.assertTrue(r_term["hand_only"])

        r_iterm = noca_direct.classify_action_risk(
            [{"action": "hotkey", "keys": ["cmd", "v"]}],
            front_bundle_id="com.googlecode.iterm2",
        )
        self.assertTrue(r_iterm["hand_only"])
        self.assertEqual(r_iterm["category"], "run")

        # Chat + Enter -> send (voice allowed)
        r_slack = noca_direct.classify_action_risk(
            [{"action": "key_press", "key": "return"}],
            front_app="Slack",
        )
        self.assertTrue(r_slack["sensitive"])
        self.assertEqual(r_slack["category"], "send")
        self.assertFalse(r_slack["hand_only"])

        # Mail + Cmd+Shift+D -> send
        r_mail = noca_direct.classify_action_risk(
            [{"action": "hotkey", "keys": ["command", "shift", "d"]}],
            front_app="Mail",
        )
        self.assertTrue(r_mail["sensitive"])
        self.assertEqual(r_mail["category"], "send")
        self.assertFalse(r_mail["hand_only"])

        # Payment / Delete -> hand_only
        r_pay = noca_direct.classify_action_risk([{"action": "click", "x": 100, "y": 100, "label": "Pay now"}])
        self.assertTrue(r_pay["sensitive"])
        self.assertTrue(r_pay["hand_only"])

        r_del = noca_direct.classify_action_risk([{"action": "click", "x": 100, "y": 100, "label": "Delete repo"}])
        self.assertTrue(r_del["sensitive"])
        self.assertTrue(r_del["hand_only"])

        # Allowlist prevents false positives
        for safe_label in (
            "Allow all cookies",
            "Accept cookies",
            "Order history",
            "My orders",
            "Send feedback",
            "Cookie settings",
        ):
            res = noca_direct.classify_action_risk([{"action": "click", "x": 1, "y": 1, "label": safe_label}])
            self.assertFalse(res["sensitive"], safe_label)
            self.assertFalse(noca_direct.is_direct_batch_sensitive([{"action": "click", "x": 1, "y": 1, "label": safe_label}]))

    def test_hardened_parse_voice_decision(self):
        for rejected in (
            "ok", "okay", "sure",
            "approve?", "are you sure", "you sure about that", "should i allow",
            "can i proceed", "do you want to approve",
            "no approve", "wait approve", "don't allow", "not yes", "approve cancel",
        ):
            self.assertIsNone(noca.parse_voice_decision(rejected), rejected)

        self.assertEqual(noca.parse_voice_decision("approve"), "approve")
        self.assertEqual(noca.parse_voice_decision("yes"), "approve")
        self.assertEqual(noca.parse_voice_decision("deny"), "deny")
        self.assertEqual(noca.parse_voice_decision("stop"), "stop")

    def test_hand_only_voice_approval_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=False, noca_approval_mode="sensitive",
                noca_execution_mode="review", noca_talkback=False, noca_continuous=False,
                noca_debug_log=False, noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=prof, root=Path(tmp))
            with mgr._lock:
                mgr._task = {
                    "task_id": "t-hand",
                    "status": "awaiting_input",
                    "step_label": "Confirm payment",
                    "action_label": "Pay $10",
                    "pending_request": {"id": "direct-1", "kind": "approval", "hand_only": True},
                    "auto_approve_run": False,
                }
            snap = mgr.approve("direct-1", from_voice=True)
            self.assertEqual(snap["task"]["status"], "awaiting_input")
            self.assertEqual(snap["task"]["step_label"], "Click Allow on screen to confirm this action.")
            self.assertIsNotNone(snap["task"]["pending_request"])

            # Non-voice (button click) approval succeeds cleanly.
            with mock.patch.object(mgr, "_spawn_respond_and_resume"):
                snap2 = mgr.approve("direct-1", from_voice=False)
            self.assertEqual(snap2["task"]["status"], "running")


class CodexLockdownTests(unittest.TestCase):
    def test_thread_start_disables_extra_features(self):
        calls: list[tuple[str, dict]] = []

        class FakeDaemon:
            proc = None

            def call(self, method: str, params: dict, timeout: float = 30.0) -> dict:
                calls.append((method, params))
                return {"thread": {"id": "thr-1"}}

            def close(self) -> None:
                pass

        sess = noca_codex.CodexSession(codex_bin="/usr/bin/true", daemon_factory=lambda _exe: FakeDaemon())
        with sess._lock:
            sess._ensure_thread_locked("codex-default")
        self.assertEqual(calls[0][0], "thread/start")
        cfg = calls[0][1]["config"]
        self.assertIs(cfg["features.plugins"], False)
        self.assertIs(cfg["features.multi_agent"], False)
        self.assertIs(cfg["features.memories"], False)
        self.assertIs(cfg["features.view_image"], False)
        self.assertIs(cfg["skills.include_instructions"], False)


class OverlayWhiteboardTests(unittest.TestCase):
    def test_annotate_clear_callback_and_pending_target_fields(self):
        clicked: list[str] = []
        ctrl = noca_overlay.NocaOverlayController(
            enabled=True,
            on_annotation_clicked=clicked.append,
        )

        class FakeProc:
            def __init__(self, lines):
                self.stdout = iter(lines)
                self.stdin = io.StringIO()

            def poll(self):
                return None

        proc = FakeProc([json.dumps({"event": "annotation_clicked", "id": "guide-2"}) + "\n"])
        ctrl._read_loop(proc)
        self.assertEqual(clicked, ["guide-2"])

        sent: list[dict] = []
        ctrl._ensure_started = lambda: True  # type: ignore[method-assign]
        ctrl._send = sent.append  # type: ignore[method-assign]
        ctrl._proc = proc

        # emit_action routes annotate even when _active is False.
        ctrl._active = False
        ctrl.emit_action({"kind": "annotate", "items": [{"id": "g1", "kind": "ring", "x": 10, "y": 20}], "clear": True})
        self.assertEqual(sent[-1]["cmd"], "annotate")
        self.assertTrue(sent[-1]["clear"])
        self.assertEqual(sent[-1]["items"][0]["id"], "g1")

        ctrl.clear_annotations()
        self.assertEqual(sent[-1], {"cmd": "clear_annotations"})

        ctrl.update_state(
            active=True,
            status="awaiting_input",
            pending_request={
                "id": "r1",
                "kind": "approval",
                "title": "Confirm",
                "detail": "Pay",
                "target_x": 320,
                "target_y": 240,
                "target_rect": [300, 220, 40, 40],
                "hand_only": True,
            },
        )
        pr = sent[-1]["pending_request"]
        self.assertEqual(pr["target_x"], 320.0)
        self.assertEqual(pr["target_y"], 240.0)
        self.assertEqual(pr["target_rect"], [300.0, 220.0, 40.0, 40.0])
        self.assertTrue(pr["hand_only"])


class ExecutionModesAndSettingsTests(unittest.TestCase):
    def test_profile_execution_mode_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.json"
            p = profile_mod.Profile(path)
            self.assertEqual(p.noca_execution_mode, "act")
            p.noca_execution_mode = "guide"
            self.assertTrue(p.save())

            loaded = profile_mod.Profile(path)
            self.assertEqual(loaded.noca_execution_mode, "guide")

            # Invalid value falls back cleanly to "act".
            data = json.loads(path.read_text(encoding="utf-8"))
            data["noca_execution_mode"] = "bogus"
            path.write_text(json.dumps(data), encoding="utf-8")
            reloaded = profile_mod.Profile(path)
            self.assertEqual(reloaded.noca_execution_mode, "act")

    def test_detect_guide_request(self):
        self.assertTrue(noca.detect_guide_request("Guide me to change wallpaper"))
        self.assertTrue(noca.detect_guide_request("Can you walk me through exporting PDF?"))
        self.assertTrue(noca.detect_guide_request("Show me how to enable dark mode"))
        self.assertTrue(noca.detect_guide_request("Teach me how to make a pivot table"))
        self.assertFalse(noca.detect_guide_request("Change my wallpaper to blue"))

    def test_settings_execution_mode_action_and_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = profile_mod.Profile(Path(tmp) / "profile.json")
            mgr = noca.NocaManager(profile=prof, root=Path(tmp) / "noca")
            api = SimpleNamespace(
                home=SimpleNamespace(noca=mgr, surface=None),
                _need_profile=lambda: prof,
            )
            svc = SettingsService(api)
            snap = svc.noca_action({"action": "execution_mode", "mode": "review"})
            self.assertEqual(snap["execution_mode"], "review")
            self.assertEqual(mgr.execution_mode, "review")
            self.assertEqual(prof.noca_execution_mode, "review")


class OllamaNativeTransportTests(unittest.TestCase):
    def test_helpers_and_local_loaded_checks(self):
        self.assertTrue(noca._is_ollama_endpoint("http://127.0.0.1:11434/v1"))
        self.assertTrue(noca._is_ollama_endpoint("http://127.0.0.1:9999/v1", source="ollama"))
        self.assertFalse(noca._is_ollama_endpoint("http://127.0.0.1:8095/v1", source="splash"))
        self.assertEqual(noca._ollama_root("http://127.0.0.1:11434/v1/"), "http://127.0.0.1:11434")

        def fake_tags(url, timeout=0.8):
            if url.endswith("/api/tags"):
                return _FakeHTTPResp({
                    "models": [
                        {"name": "qwen2.5vl:7b"},
                        {"name": "big-model:latest", "remote_host": "https://ollama.com"},
                    ]
                })
            return _FakeHTTPResp({"models": [{"name": "qwen2.5vl:7b"}]})

        with mock.patch("urllib.request.urlopen", side_effect=fake_tags):
            self.assertEqual(noca.check_ollama_model_local("http://127.0.0.1:11434/v1", "qwen2.5vl:7b")[0], True)
            self.assertEqual(noca.check_ollama_model_local("http://127.0.0.1:11434/v1", "big-model:latest")[0], False)
            self.assertEqual(noca.check_ollama_model_local("http://127.0.0.1:11434/v1", "foo:cloud")[0], False)
            self.assertTrue(noca.check_ollama_loaded("http://127.0.0.1:11434/v1", "qwen2.5vl:7b"))
            self.assertFalse(noca.check_ollama_loaded("http://127.0.0.1:11434/v1", "other:3b"))

    def test_ollama_chat_once_payload_picture_apart_and_timings(self):
        captured: list[tuple[str, dict]] = []

        def fake_urlopen(req, timeout=30.0):
            captured.append((req.full_url, json.loads(req.data.decode("utf-8"))))
            return _FakeHTTPResp({
                "message": {"content": "ok"},
                "load_duration": 150_000_000,
                "prompt_eval_duration": 42_500_000,
                "eval_duration": 12_000_000,
            })

        msgs = [{
            "role": "user",
            "content": [
                {"type": "text", "text": "Where is Save?"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
            ],
        }]
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            content, timings = noca._ollama_chat_once(
                {"id": "deixis-vl:4b", "base_url": "http://127.0.0.1:11434/v1"},
                msgs,
                role="grounding",
            )
            self.assertEqual(content, "ok")
            self.assertEqual(timings, {
                "ollama_load_ms": 150.0,
                "ollama_prompt_eval_ms": 42.5,
                "ollama_eval_ms": 12.0,
            })
            url, payload = captured[-1]
            self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
            self.assertIs(payload["think"], False)
            self.assertEqual(payload["keep_alive"], "30m")
            self.assertIs(payload["truncate"], False)
            self.assertEqual(payload["options"]["num_ctx"], 4096)
            # deixis auto-enables picture_apart: image-only message before text message.
            self.assertEqual(len(payload["messages"]), 2)
            self.assertEqual(payload["messages"][0]["images"], ["QUJD"])
            self.assertEqual(payload["messages"][0]["content"], "")
            self.assertEqual(payload["messages"][1]["content"], "Where is Save?")

            noca._ollama_chat_once(
                {"id": "qwen2.5vl:7b", "base_url": "http://127.0.0.1:11434/v1"},
                [{"role": "user", "content": "hi"}],
                role="default",
            )
            self.assertEqual(captured[-1][1]["options"]["num_ctx"], 8192)

    def test_pick_ax_action_logprobs_and_reversed_fallback(self):
        controls = [
            {"ref": "c1", "role": "button", "label": "Save document"},
            {"ref": "c2", "role": "button", "label": "Cancel"},
            {"ref": "c3", "role": "button", "label": "Disabled", "enabled": False},
        ]
        model = {"id": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434/v1"}

        # Confident logprobs pick
        def confident_post(_url, payload, _tmo):
            self.assertEqual(payload["options"]["num_predict"], 1)
            self.assertTrue(payload["logprobs"])
            self.assertEqual(payload["top_logprobs"], 20)
            return {
                "logprobs": [{
                    "top_logprobs": [
                        {"token": " A", "logprob": math.log(0.85)},
                        {"token": "B", "logprob": math.log(0.10)},
                        {"token": "X", "logprob": math.log(0.99)},  # illegal letter ignored
                    ]
                }]
            }

        picked = noca.pick_ax_action_logprobs(model, "click save", controls, min_confidence=0.6, post_fn=confident_post)
        self.assertIsNotNone(picked)
        self.assertEqual(picked["choice"], "A")
        self.assertEqual(picked["action"]["ref"], "c1")
        self.assertGreater(picked["confidence"], 0.85)

        # Low-confidence refusal
        def low_conf_post(_url, _payload, _tmo):
            return {
                "logprobs": [{
                    "top_logprobs": [
                        {"token": "A", "logprob": -1.0},
                        {"token": "B", "logprob": -1.05},
                    ]
                }]
            }

        self.assertIsNone(noca.pick_ax_action_logprobs(model, "click save", controls, min_confidence=0.6, post_fn=low_conf_post))

        # Reversed-order fallback agreement: pass1 picks A (c1), pass2 reversed picks B (c1)
        pass_calls = []

        def agree_post(_url, payload, _tmo):
            pass_calls.append(payload)
            if len(pass_calls) == 1:
                return {"message": {"content": "A"}}
            return {"message": {"content": "B"}}

        agreed = noca.pick_ax_action_logprobs(model, "click save", controls, post_fn=agree_post)
        self.assertIsNotNone(agreed)
        self.assertEqual(agreed["action"]["ref"], "c1")
        self.assertIn("format", pass_calls[1])

        # Reversed-order fallback disagreement -> None
        disagree_calls = []

        def disagree_post(_url, _payload, _tmo):
            disagree_calls.append(1)
            return {"message": {"content": "A"}}

        self.assertIsNone(noca.pick_ax_action_logprobs(model, "click save", controls, post_fn=disagree_post))


if __name__ == "__main__":
    unittest.main()
