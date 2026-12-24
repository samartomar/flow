"""Tests for the opt-in NOCA third-pill desktop-control integration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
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
from flow.ui_compact import CompactPill, NOCA_TASK


def _wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class NocaCoreTest(unittest.TestCase):
    def test_detect_model_prefers_8095_then_18869(self):
        seen = []

        def fake_probe(base_url, models_url, *, source, timeout):
            seen.append(models_url)
            if ":18869/" in models_url:
                return {"base_url": base_url, "id": "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K",
                        "context_window": 131072, "vision": True, "source": source}
            return None

        with mock.patch.object(noca, "_probe_models_url", side_effect=fake_probe):
            found = noca.detect_model("")
        self.assertEqual(seen, [
            "http://127.0.0.1:8095/v1/models",
            "http://127.0.0.1:18869/v1/models",
        ])
        self.assertIsNotNone(found)
        self.assertEqual(found["base_url"], "http://127.0.0.1:18869/v1")

    def test_detect_model_custom_port(self):
        with mock.patch.object(noca, "_probe_models_url", return_value={"id": "local", "base_url": "http://127.0.0.1:9999/v1"}) as probe:
            found = noca.detect_model("9999")
        self.assertEqual(found["id"], "local")
        probe.assert_called_once_with("http://127.0.0.1:9999/v1", "http://127.0.0.1:9999/v1/models",
                                      source="custom", timeout=0.35)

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
            self.assertIn("repair_json_arguments = true", body)
            self.assertNotIn("auth_token", body)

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

            def fake_cli(args, token):
                self.assertEqual(token, "tok")
                calls.append(args)
                return responses.pop(0)

            with (
                mock.patch.object(noca, "detect_model", return_value={
                    "id": "Muse-Glimmer", "base_url": "http://127.0.0.1:8095/v1", "context_window": 131072,
                }),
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

            def fake_cli(args, _token):
                seen.append(args)
                return {"ok": True, "data": {"status": "succeeded", "used_requests": 2,
                                             "final": {"conclusion": "Done"}, "requests": []}}

            with (
                mock.patch.object(noca, "detect_model", return_value={
                    "id": "Muse-Glimmer", "base_url": "http://127.0.0.1:8095/v1", "context_window": 131072,
                }),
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
            p.noca_endpoint = "http://127.0.0.1:8095/v1"
            self.assertTrue(p.save())
            loaded = Profile(path)
            self.assertTrue(loaded.load())
            self.assertTrue(loaded.noca_enabled)
            self.assertTrue(loaded.noca_auto_approve)
            self.assertTrue(loaded.noca_talkback)
            self.assertEqual(loaded.noca_endpoint, "http://127.0.0.1:8095/v1")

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
    supported: true, enabled: true, auto_approve: true, talkback: false,
    version: 'v0.0.2', installed: true, installing: false, busy: false, endpoint: '',
    model: {{id: 'meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K', label: 'Muse-Glimmer-1.5-30B', base_url: 'http://127.0.0.1:18869/v1', vision: true}},
    services: {{terminal_ready: true, browser_ready: true, computer_up: true, computer_ready: false}},
    computer_binary: '/Users/samar/.flow/noca/controllers/computer_controller',
  }},
}}, {{HERE: 'this Mac', icon: () => '', C: {{text: '#fff', soft: '#999'}}, current: () => 'settings', api: () => Promise.resolve({{}})}});
if (!html.includes('Desktop control (NOCA)')) throw new Error('missing card heading');
if (!html.includes('Auto-approve actions')) throw new Error('missing auto-approve switch');
if (!html.includes('Muse-Glimmer-1.5-30B')) throw new Error('missing model label');
if (!html.includes('Accessibility')) throw new Error('missing TCC hint');
console.log('OK');
"""
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        self.assertEqual(proc.stdout.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
