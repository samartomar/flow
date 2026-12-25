"""Unit tests for OpenSky Batch 2+3: 3-tier approval, vision check, window lock, and Codex bridge."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import urllib.error
import urllib.request

from flow import noca, noca_codex
from flow.profile import Profile


class ApprovalModeTest(unittest.TestCase):
    def test_is_sensitive_action(self):
        self.assertTrue(noca.is_sensitive_action({"title": "Send email to Bob", "detail": ""}))
        self.assertTrue(noca.is_sensitive_action({"title": "Click button", "detail": "Proceed to checkout"}))
        self.assertTrue(noca.is_sensitive_action({"title": "Terminal command", "approvals": [{"command": "rm -rf /tmp/x"}]}))
        self.assertTrue(noca.is_sensitive_action({"title": "Confirm delete"}))
        self.assertFalse(noca.is_sensitive_action({"title": "Click Next", "detail": "Open the next tab"}))
        self.assertFalse(noca.is_sensitive_action({"title": "Scroll down", "detail": "Read the page"}))

    def test_profile_and_manager_approval_mode_tiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_path = root / "profile.json"
            prof = Profile(p_path)
            # Legacy default: noca_auto_approve=False -> "always" (safe backward compat)
            self.assertEqual(prof.noca_approval_mode, "")
            mgr = noca.NocaManager(profile=prof, root=root)
            self.assertEqual(mgr.approval_mode, "always")
            self.assertFalse(mgr.auto_approve)

            mgr.configure(approval_mode="always")
            self.assertEqual(prof.noca_approval_mode, "always")
            self.assertFalse(mgr.auto_approve)
            reloaded = Profile(p_path)
            reloaded.load()
            self.assertEqual(reloaded.noca_approval_mode, "always")

            mgr.configure(approval_mode="auto")
            self.assertTrue(mgr.auto_approve)

            mgr.configure(approval_mode="sensitive")
            self.assertFalse(mgr.auto_approve)

            # _apply_response auto-approves safe actions in "sensitive" mode and pauses on sensitive ones.
            safe_resp = {
                "ok": True,
                "data": {
                    "status": "awaiting_input",
                    "requests": [{"id": "req-safe", "status": "pending", "payload": {"approvals": [{"tool": "computer", "summary": "Click Next tab"}]}}],
                },
            }
            got_safe = mgr._apply_response("t1", safe_resp, auto_approve_run=False)
            self.assertIsNotNone(got_safe)
            self.assertEqual(got_safe["id"], "req-safe")

            risky_resp = {
                "ok": True,
                "data": {
                    "status": "awaiting_input",
                    "requests": [{"id": "req-risk", "status": "pending", "payload": {"approvals": [{"tool": "terminal", "command": "rm -rf ~/Downloads/test"}]}}],
                },
            }
            got_risky = mgr._apply_response("t1", risky_resp, auto_approve_run=False)
            self.assertIsNone(got_risky)
            self.assertEqual(mgr._task["status"], "awaiting_input")

            # In "always" mode, even safe clicks pause for confirmation.
            mgr.configure(approval_mode="always")
            got_always = mgr._apply_response("t1", safe_resp, auto_approve_run=False)
            self.assertIsNone(got_always)


class VisionHealthCheckTest(unittest.TestCase):
    def test_solid_red_png_and_test_vision_model(self):
        b64 = noca._make_solid_red_png_b64()
        raw = base64.b64decode(b64)
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(b"IHDR", raw)
        self.assertIn(b"IEND", raw)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prof = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=False, noca_approval_mode="sensitive",
                noca_talkback=False, noca_continuous=False, noca_debug_log=False,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=prof, root=root)
            fake_model = [{"id": "qwen-vl", "base_url": "http://127.0.0.1:8095/v1", "source": "splash"}]
            with mock.patch.object(noca, "discover_models", return_value=fake_model):
                with mock.patch.object(mgr, "_llm_chat_once", return_value="Red"):
                    res = mgr.test_vision_model()
                self.assertTrue(res["ok"])
                self.assertTrue(res["vision_ok"])
                self.assertEqual(res["model"], "qwen-vl")

                with mock.patch.object(mgr, "_llm_chat_once", return_value="I cannot see images"):
                    res_bad = mgr.test_vision_model()
                self.assertTrue(res_bad["ok"])
                self.assertFalse(res_bad["vision_ok"])

                with mock.patch.object(mgr, "_llm_chat_once", side_effect=RuntimeError("HTTP 429")):
                    res_err = mgr.test_vision_model()
                self.assertFalse(res_err["ok"])
                self.assertIn("429", res_err["error"])


class WindowLockTest(unittest.TestCase):
    def test_parse_lock_commands_and_enforcement(self):
        self.assertEqual(noca.parse_window_lock_command("use this window"), "lock")
        self.assertEqual(noca.parse_window_lock_command("Lock to this window."), "lock")
        self.assertEqual(noca.parse_window_lock_command("unlock window"), "unlock")
        self.assertEqual(noca.parse_window_lock_command("Use all windows"), "unlock")
        self.assertIsNone(noca.parse_window_lock_command("open Notes"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prof = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=True, noca_approval_mode="auto",
                noca_talkback=False, noca_continuous=False, noca_debug_log=False,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            mgr = noca.NocaManager(profile=prof, root=root)
            mgr.token_path.parent.mkdir(parents=True, exist_ok=True)
            mgr.token_path.write_text("tok", encoding="utf-8")
            mgr.ca_path.write_text("ca", encoding="utf-8")

            roots = [
                {"root_id": "w-notes", "provider": "macos_ax", "app_name": "Notes", "title": "Scratch", "focused": True, "bounds": {"x": 0, "y": 0, "width": 600, "height": 500}},
                {"root_id": "w-chrome", "provider": "macos_ax", "app_name": "Google Chrome", "title": "Docs", "focused": False, "bounds": {"x": 100, "y": 0, "width": 800, "height": 600}},
            ]
            with mock.patch.object(mgr, "_computer_request", return_value={"ok": True, "data": {"roots": roots}}):
                snap = mgr.lock_active_window()
            self.assertEqual(snap["locked_window"]["app_name"], "Notes")
            # Picking window ignores Chrome even if user asks for Chrome.
            picked = mgr._pick_target_window(roots, "click Chrome")
            self.assertEqual(picked["root_id"], "w-notes")
            # If locked window disappears, returns None (never falls back to another app).
            self.assertIsNone(mgr._pick_target_window([roots[1]], "click Chrome"))
            # Instant app/url/folder launches are blocked while locked.
            self.assertIn("Locked to Notes", mgr._execute_instant_command("t1", "open Calculator", {"kind": "open_app", "app": "Calculator"}))
            self.assertIn("Locked to Notes", mgr._execute_instant_command("t1", "open downloads", {"kind": "open_folder", "folder": "downloads"}))
            snap_u = mgr.unlock_window()
            self.assertIsNone(snap_u["locked_window"])


class CodexBackendTest(unittest.TestCase):
    def test_is_remote_endpoint_and_chat_once_args(self):
        self.assertFalse(noca.is_remote_endpoint(noca_codex.CODEX_ENDPOINT))
        png_b64 = noca._make_solid_red_png_b64()
        seen: dict = {}

        def fake_run(cmd, **kw):
            seen["cmd"] = list(cmd)
            seen["input"] = kw.get("input", "")
            out_idx = cmd.index("-o") + 1
            Path(cmd[out_idx]).write_text("Red", encoding="utf-8")
            img_idx = cmd.index("-i") + 1
            seen["img_exists_during_run"] = Path(cmd[img_idx]).is_file()
            seen["img_path"] = Path(cmd[img_idx])
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch("subprocess.run", side_effect=fake_run):
            reply = noca_codex.chat_once(
                [{"role": "user", "content": [
                    {"type": "text", "text": "What color?"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png_b64}"}},
                ]}],
                model_id="codex-default",
                codex_bin="/opt/homebrew/bin/codex",
            )
        self.assertEqual(reply, "Red")
        self.assertTrue(seen["img_exists_during_run"])
        self.assertFalse(seen["img_path"].exists())  # Cleaned up after exit.
        self.assertIn("-s", seen["cmd"])
        self.assertIn("read-only", seen["cmd"])
        self.assertIn("features.shell_tool=false", seen["cmd"])

    def test_codex_openai_bridge_auth_and_completion(self):
        bridge = noca_codex.CodexOpenAIBridge(codex_bin="/opt/homebrew/bin/codex")
        base = bridge.start()
        self.addCleanup(bridge.close)
        # Missing bearer token -> 401
        req_unauth = urllib.request.Request(f"{base}/models")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req_unauth, timeout=5)
        self.assertEqual(ctx.exception.code, 401)
        # Authorized completion round-trip
        with mock.patch.object(noca_codex, "chat_once", return_value="Hello from Codex"):
            req = urllib.request.Request(
                f"{base}/chat/completions",
                data=json.dumps({"model": "codex-default", "messages": [{"role": "user", "content": "hi"}]}).encode("utf-8"),
                headers={"Authorization": f"Bearer {bridge.token}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(data["choices"][0]["message"]["content"], "Hello from Codex")

    def test_settings_noca_action_new_endpoints(self):
        from test_home import Pumped

        pumped = Pumped(self)
        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(profile=pumped.profile, root=Path(tmp))
            pumped.home.noca = mgr
            status, body = pumped.call("POST", "/api/settings/noca", {"action": "approval_mode", "mode": "always"})
            self.assertEqual(status, 200)
            self.assertEqual(body["approval_mode"], "always")
            with mock.patch.object(mgr, "test_vision_model", return_value={"ok": True, "vision_ok": True, "latency_ms": 120, "model": "m", "reply": "red", "error": ""}):
                status, body_t = pumped.call("POST", "/api/settings/noca", {"action": "test_model"})
            self.assertEqual(status, 200)
            self.assertTrue(body_t["model_test"]["vision_ok"])
            mgr._locked_window = {"root_id": "w1", "app_name": "Notes", "title": "", "bounds": {}}
            status, body_u = pumped.call("POST", "/api/settings/noca", {"action": "unlock_window"})
            self.assertEqual(status, 200)
            self.assertIsNone(body_u["locked_window"])


if __name__ == "__main__":
    unittest.main()
