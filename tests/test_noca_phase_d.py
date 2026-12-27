"""Tests for Phase D: 6-clock latency ledger, doctor preflight, and opt-in local MCP server."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow import noca, noca_ledger, noca_mcp  # noqa: E402
from flow.home.services.settings import SettingsService  # noqa: E402


class _FakeMcpBackend:
    """Duck-typed MCP backend recording every call for safety-gate assertions."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.images = ["IMG_A"]
        self.obs_counter = 0
        self.privacy_block: str | None = None
        self.task_status = "paused"
        self.stop_count = 0
        self.act_count = 0
        self.approve_called = False
        self.resume_called = False

    def check_privacy(self) -> str | None:
        return self.privacy_block

    def observe(self, *, include_image=True, since_observation_id="", include_ax=True) -> dict:
        self.calls.append(("observe", {
            "include_image": include_image,
            "since_observation_id": since_observation_id,
            "include_ax": include_ax,
        }))
        img = self.images[0]
        self.obs_counter += 1
        return {
            "observation_id": f"obs-{img}",
            "unchanged": False,
            "front_window": {"app_name": "Safari", "title": "Docs"},
            "geometry": {"width": 1280, "height": 720},
            "ax_controls": [{"ref": "ax-1", "role": "AXButton", "label": "Save"}],
            "image_base64": img if include_image else "",
            "media_type": "image/jpeg",
        }

    def act(self, actions: list[dict], *, live: bool = False) -> dict:
        self.act_count += 1
        self.calls.append(("act", {"actions": actions, "live": live}))
        return {"ok": True, "executed": True, "count": len(actions)}

    def annotate(self, items: list[dict], *, clear: bool = False) -> dict:
        self.calls.append(("annotate", {"items": items, "clear": clear}))
        return {"ok": True, "count": len(items), "clear": clear}

    def run_task(self, goal: str, *, mode: str = "review", wait: bool = True) -> dict:
        self.calls.append(("run_task", {"goal": goal, "mode": mode, "wait": wait}))
        self.task_status = "running"
        return {"task_id": "task-123", "status": "running"}

    def status(self) -> dict:
        self.calls.append(("status", {}))
        return {"task": {"task_id": "task-123", "status": self.task_status, "pending_request": None}}

    def approve(self, *_args, **_kwargs):
        self.approve_called = True
        raise AssertionError("MCP server must NEVER call approve")

    def resume(self, *_args, **_kwargs):
        self.resume_called = True
        raise AssertionError("MCP server must NEVER call resume")

    def stop(self) -> dict:
        self.stop_count += 1
        self.calls.append(("stop", {}))
        self.task_status = "stopped"
        return {"stopped": True, "modifiers_released": True}


class GuardrailsTests(unittest.TestCase):
    def test_no_network_imports_in_pure_modules(self):
        forbidden = ("urllib", "http.client", "socket")
        for rel in (
            "flow/noca_ledger.py",
            "flow/noca_direct.py",
            "flow/noca_arbiter.py",
            "flow/noca_verify.py",
        ):
            src = (ROOT / rel).read_text(encoding="utf-8")
            for mod in forbidden:
                self.assertNotIn(f"import {mod}", src, f"{rel} must not import {mod}")
                self.assertNotIn(f"from {mod}", src, f"{rel} must not import from {mod}")


class LatencyLedgerTests(unittest.TestCase):
    def test_recursive_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = noca_ledger.LatencyLedger(path=Path(tmp) / "ledger.jsonl")
            ledger.record({
                "lane": "direct_vision",
                "task_id": "t1",
                "capture_ms": 12.5,
                "llm_ms": 200.0,
                "text": "hello world",
                "typed_text": "hunter2",
                "payload": {"raw": "secret"},
                "input_text": "abc",
                "SECRET": "s1",
                "password": "pw",
                "token": "tok",
                "api_key": "sk-123",
                "nested": {
                    "Password": "inner",
                    "items": [{"typed_text": "pin-42", "ok": True}],
                },
            })
            recent = ledger.read_recent()
            self.assertEqual(len(recent), 1)
            entry = recent[0]
            for key in ("text", "typed_text", "payload", "input_text", "SECRET", "password", "token", "api_key"):
                self.assertEqual(entry[key], "[text omitted]", f"{key} must be redacted")
            self.assertEqual(entry["nested"]["Password"], "[text omitted]")
            self.assertEqual(entry["nested"]["items"][0]["typed_text"], "[text omitted]")
            self.assertTrue(entry["nested"]["items"][0]["ok"])
            self.assertEqual(entry["capture_ms"], 12.5)
            self.assertEqual(entry["llm_ms"], 200.0)
            self.assertIn("ts", entry)

    def test_auto_rotation_at_max_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ledger.jsonl"
            ledger = noca_ledger.LatencyLedger(path=p, max_bytes=120)
            for idx in range(5):
                ledger.record({"lane": "direct_vision", "task_id": f"t-{idx}", "llm_ms": 10.0 * (idx + 1)})
            backup = Path(tmp) / "ledger.1.jsonl"
            self.assertTrue(backup.is_file(), "backup ledger.1.jsonl should exist after rotation")
            self.assertTrue(p.is_file())
            self.assertGreaterEqual(len(ledger.read_recent()), 1)

    def test_summarize_percentiles_and_non_model_share(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = noca_ledger.LatencyLedger(path=Path(tmp) / "ledger.jsonl")
            # Empty summary
            empty = ledger.summarize()
            self.assertEqual(empty["count"], 0)
            self.assertEqual(empty["non_model_share"], 0.0)

            # 4 spans:
            # 1: model=100, non_model=100 -> total=200
            # 2: model=200, non_model=100 -> total=300
            # 3: model=300, non_model=100 -> total=400
            # 4: model=400, non_model=100 -> total=500
            # sum_non_model=400, sum_total=1400 -> 28.57%
            # Include ollama_eval_ms to confirm it isn't double-counted into total.
            for model_ms in (100.0, 200.0, 300.0, 400.0):
                ledger.record({
                    "capture_ms": 25.0,
                    "ax_ms": 25.0,
                    "llm_ms": model_ms,
                    "ground_ms": 0.0,
                    "input_ms": 25.0,
                    "settle_ms": 25.0,
                    "ollama_eval_ms": model_ms * 0.8,
                })
            s = ledger.summarize()
            self.assertEqual(s["count"], 4)
            self.assertEqual(s["total_p50"], 300.0)
            self.assertEqual(s["total_p95"], 500.0)
            self.assertAlmostEqual(s["non_model_share"], 28.57, places=2)
            self.assertGreaterEqual(s["non_model_share"], 0.0)
            self.assertLessEqual(s["non_model_share"], 100.0)
            self.assertEqual(s["stages"]["llm_ms"]["p50"], 200.0)
            self.assertEqual(s["stages"]["llm_ms"]["p95"], 400.0)
            self.assertEqual(s["stages"]["ollama_eval_ms"]["count"], 4)


class DoctorAndSettingsTests(unittest.TestCase):
    def test_run_doctor_ok_and_fix_and_cloud_ollama_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = noca_ledger.LatencyLedger(path=Path(tmp) / "ledger.jsonl")
            ledger.record({"capture_ms": 10.0, "llm_ms": 90.0})
            mgr = SimpleNamespace(
                installed=False,
                _models=[],
                _model=None,
                endpoint="http://127.0.0.1:11434/v1",
                selected_model="gemma3:cloud",
                privacy_shield=True,
                ledger_summary=ledger.summarize,
                snapshot=lambda: {"models": [], "installed": False},
            )
            with mock.patch("flow.noca_overlay.bundled_binary", return_value=Path("/tmp/hud")), \
                 mock.patch("flow.noca_native.bundled_ctrl_binary", return_value=Path("/tmp/ctrl")), \
                 mock.patch("flow.noca.check_ollama_model_local", return_value=(False, "cloud-forwarded")):
                report = noca_ledger.run_doctor(mgr)
            self.assertFalse(report["ok"])
            by_name = {c["name"]: c for c in report["checks"]}
            self.assertEqual(by_name["models"]["status"], "FIX")
            self.assertEqual(by_name["ollama_locality"]["status"], "NOTE")
            self.assertIn("cloud", by_name["ollama_locality"]["detail"].lower())
            self.assertEqual(by_name["privacy_shield"]["status"], "OK")
            self.assertEqual(by_name["latency_ledger"]["status"], "OK")

            # Now add a model & make Ollama local -> ok=True
            mgr._models = [{"id": "gemma3:12b", "base_url": "http://127.0.0.1:11434/v1", "source": "ollama"}]
            mgr.selected_model = "gemma3:12b"
            with mock.patch("flow.noca_overlay.bundled_binary", return_value=Path("/tmp/hud")), \
                 mock.patch("flow.noca_native.bundled_ctrl_binary", return_value=Path("/tmp/ctrl")), \
                 mock.patch("flow.noca.check_ollama_model_local", return_value=(True, "local")):
                ok_report = noca_ledger.run_doctor(mgr)
            self.assertTrue(ok_report["ok"])
            ok_by_name = {c["name"]: c for c in ok_report["checks"]}
            self.assertEqual(ok_by_name["models"]["status"], "OK")
            self.assertEqual(ok_by_name["ollama_locality"]["status"], "OK")

    def test_settings_noca_action_doctor_and_ledger(self):
        fake_mgr = mock.MagicMock()
        fake_mgr.doctor.return_value = {"ok": True, "checks": []}
        fake_mgr.ledger_summary.return_value = {"count": 3, "total_p50": 150.0, "non_model_share": 20.0}
        api = SimpleNamespace(home=SimpleNamespace(noca=fake_mgr))
        svc = SettingsService(api)
        self.assertEqual(svc.noca_action({"action": "doctor"}), {"ok": True, "checks": []})
        res = svc.noca_action({"action": "ledger", "limit": 50})
        self.assertEqual(res["count"], 3)
        fake_mgr.ledger_summary.assert_called_once_with(limit=50)

    def test_noca_manager_wires_ledger_and_doctor(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(root=Path(tmp))
            try:
                self.assertIsInstance(mgr._ledger, noca_ledger.LatencyLedger)
                self.assertEqual(mgr._ledger.path, Path(tmp) / "state" / "ledger.jsonl")
                mgr._ledger.record({"capture_ms": 20.0, "llm_ms": 80.0})
                summary = mgr.ledger_summary()
                self.assertEqual(summary["count"], 1)
                self.assertAlmostEqual(summary["non_model_share"], 20.0, places=2)
                doc = mgr.doctor()
                self.assertIn("ok", doc)
                self.assertIn("checks", doc)
            finally:
                mgr.close()


class BridgeConfigAndClientConfigTests(unittest.TestCase):
    def test_bridge_config_perms_token_and_loopback(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "mcp" / "bridge.json"
            written = noca_mcp.BridgeConfig.write(cfg_path, port=8765, ceiling_mode="review")
            self.assertEqual(written["host"], "127.0.0.1")
            self.assertEqual(written["port"], 8765)
            self.assertEqual(written["ceiling_mode"], "review")
            self.assertEqual(len(written["token"]), 64)
            int(written["token"], 16)  # valid hex

            if os.name == "posix":
                dir_mode = stat.S_IMODE(os.stat(cfg_path.parent).st_mode)
                file_mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
                self.assertEqual(dir_mode, 0o700)
                self.assertEqual(file_mode, 0o600)

            loaded = noca_mcp.BridgeConfig.read(cfg_path)
            self.assertEqual(loaded, written)

            # Non-loopback rejected
            cfg_path.write_text(json.dumps({"host": "0.0.0.0", "port": 8765, "token": "abc"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                noca_mcp.BridgeConfig.read(cfg_path)

    def test_bridge_config_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real_dir = base / "real"
            real_dir.mkdir()
            real_file = base / "target.json"
            real_file.write_text("{}", encoding="utf-8")

            link_parent = base / "link_dir"
            os.symlink(real_dir, link_parent)
            with self.assertRaises(ValueError):
                noca_mcp.BridgeConfig.write(link_parent / "bridge.json", port=1234)
            with self.assertRaises(ValueError):
                noca_mcp.BridgeConfig.read(link_parent / "bridge.json")

            link_file = real_dir / "bridge.json"
            os.symlink(real_file, link_file)
            with self.assertRaises(ValueError):
                noca_mcp.BridgeConfig.write(link_file, port=1234)
            with self.assertRaises(ValueError):
                noca_mcp.BridgeConfig.read(link_file)

    def test_print_client_config(self):
        claude = json.loads(noca_mcp.print_client_config("claude", python_exe="/usr/bin/python3", cwd="/work"))
        self.assertEqual(claude["mcpServers"]["flow"]["args"], ["-m", "flow.noca_mcp"])
        self.assertEqual(claude["mcpServers"]["flow"]["cwd"], "/work")

        cursor = json.loads(noca_mcp.print_client_config("cursor", python_exe="/usr/bin/python3"))
        self.assertEqual(cursor["mcpServers"]["flow"]["command"], "/usr/bin/python3")

        codex = noca_mcp.print_client_config("codex", python_exe="/usr/bin/python3")
        self.assertIn("[mcp_servers.flow]", codex)
        self.assertIn('"-m", "flow.noca_mcp"', codex)

        with self.assertRaises(ValueError):
            noca_mcp.print_client_config("unknown")


class FlowMcpServerTests(unittest.TestCase):
    def _run_ndjson(self, server: noca_mcp.FlowMcpServer, messages: list[str]) -> list[dict]:
        stdin = io.StringIO("\n".join(messages) + "\n")
        stdout = io.StringIO()
        server.serve(stdin, stdout)
        return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]

    def test_clamp_mode_one_way_latch(self):
        self.assertEqual(noca_mcp.clamp_mode("act", "review"), "review")
        self.assertEqual(noca_mcp.clamp_mode("guide", "review"), "guide")
        self.assertEqual(noca_mcp.clamp_mode("act", "dry_run"), "dry_run")
        self.assertEqual(noca_mcp.clamp_mode("review", "act"), "review")
        self.assertEqual(noca_mcp.clamp_mode("bogus", "act"), "dry_run")

    def test_protocol_and_error_codes_and_tools_list(self):
        backend = _FakeMcpBackend()
        server = noca_mcp.FlowMcpServer(backend, ceiling_mode="review")
        replies = self._run_ndjson(server, [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
            "{not valid json",
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "nope/method"}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "flow_bogus", "arguments": {}}}),
        ])
        # notifications/initialized emits no reply -> 6 replies total
        self.assertEqual(len(replies), 6)
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "flow-noca")
        self.assertEqual(replies[1]["result"], {})
        names = [t["name"] for t in replies[2]["result"]["tools"]]
        self.assertEqual(
            names,
            [
                "flow_observe",
                "flow_act",
                "flow_annotate",
                "flow_run_task",
                "flow_status",
                "flow_resume_status",
                "flow_stop",
            ],
        )
        self.assertEqual(replies[3]["error"]["code"], -32700)
        self.assertEqual(replies[4]["error"]["code"], -32601)
        self.assertEqual(replies[5]["error"]["code"], -32602)

    def test_observe_image_elision_and_include_image_false(self):
        backend = _FakeMcpBackend()
        server = noca_mcp.FlowMcpServer(backend)
        replies = self._run_ndjson(server, [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "flow_observe", "arguments": {"include_image": False}}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "flow_observe", "arguments": {"include_image": True}}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "flow_observe", "arguments": {"include_image": True, "since_observation_id": "obs-IMG_A"}}}),
        ])
        r1 = json.loads(replies[0]["result"]["content"][0]["text"])
        self.assertNotIn("image_base64", r1)

        r2 = json.loads(replies[1]["result"]["content"][0]["text"])
        self.assertEqual(r2["image_base64"], "IMG_A")
        self.assertFalse(r2["unchanged"])

        r3 = json.loads(replies[2]["result"]["content"][0]["text"])
        self.assertTrue(r3["unchanged"])
        self.assertNotIn("image_base64", r3)

        # Frame changes -> image returned again
        backend.images[0] = "IMG_B"
        r4_list = self._run_ndjson(server, [
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "flow_observe", "arguments": {"include_image": True, "since_observation_id": "obs-IMG_A"}}}),
        ])
        r4 = json.loads(r4_list[0]["result"]["content"][0]["text"])
        self.assertFalse(r4["unchanged"])
        self.assertEqual(r4["image_base64"], "IMG_B")

    def test_act_defaults_dry_run_ceiling_gate_privacy_and_return_observation(self):
        # Default live=False never calls backend.act
        backend = _FakeMcpBackend()
        server = noca_mcp.FlowMcpServer(backend, ceiling_mode="review")
        replies = self._run_ndjson(server, [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "flow_act", "arguments": {"actions": [{"action": "click", "x": 100, "y": 200}]}}}),
        ])
        r1 = json.loads(replies[0]["result"]["content"][0]["text"])
        self.assertTrue(r1["dry_run"])
        self.assertFalse(r1["executed"])
        self.assertEqual(backend.act_count, 0)
        self.assertIn("observation", r1)

        # Blocked when ceiling is guide or dry_run
        for ceil in ("guide", "dry_run"):
            b2 = _FakeMcpBackend()
            s2 = noca_mcp.FlowMcpServer(b2, ceiling_mode=ceil)
            rep = self._run_ndjson(s2, [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "flow_act", "arguments": {"actions": [{"action": "click"}], "live": True}}}),
            ])
            body = json.loads(rep[0]["result"]["content"][0]["text"])
            self.assertTrue(body["blocked"])
            self.assertFalse(body["executed"])
            self.assertEqual(b2.act_count, 0)

        # Blocked by Privacy Shield
        backend.privacy_block = "1Password is protected."
        rep_priv = self._run_ndjson(server, [
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "flow_act", "arguments": {"actions": [{"action": "click"}], "live": True}}}),
        ])
        body_priv = json.loads(rep_priv[0]["result"]["content"][0]["text"])
        self.assertTrue(body_priv["blocked"])
        self.assertFalse(body_priv["executed"])
        self.assertEqual(backend.act_count, 0)

    def test_annotate_run_task_clamp_resume_status_readonly_and_stop(self):
        backend = _FakeMcpBackend()
        server = noca_mcp.FlowMcpServer(backend, ceiling_mode="review")
        replies = self._run_ndjson(server, [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "flow_annotate", "arguments": {"items": [{"kind": "box", "x": 1, "y": 2}]}}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "flow_run_task", "arguments": {"goal": "Open notes", "mode": "act"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "flow_run_task", "arguments": {"goal": "Show me", "mode": "guide"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "flow_resume_status", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "flow_stop", "arguments": {}}}),
        ])
        ann = json.loads(replies[0]["result"]["content"][0]["text"])
        self.assertTrue(ann["ok"])
        self.assertEqual(ann["count"], 1)

        t1 = json.loads(replies[1]["result"]["content"][0]["text"])
        self.assertEqual(t1["mode"], "review")
        self.assertEqual(t1["requested_mode"], "act")
        self.assertTrue(t1["clamped"])

        t2 = json.loads(replies[2]["result"]["content"][0]["text"])
        self.assertEqual(t2["mode"], "guide")
        self.assertFalse(t2["clamped"])

        res = json.loads(replies[3]["result"]["content"][0]["text"])
        self.assertTrue(res["read_only"])
        self.assertFalse(backend.approve_called)
        self.assertFalse(backend.resume_called)

        stp = json.loads(replies[4]["result"]["content"][0]["text"])
        self.assertTrue(stp["stopped"])
        self.assertEqual(backend.stop_count, 1)

    def test_disconnect_and_cancel_timeout_orphan_reaping(self):
        # EOF disconnect reaps active MCP-owned task automatically
        backend = _FakeMcpBackend()
        server = noca_mcp.FlowMcpServer(backend, ceiling_mode="review")
        self._run_ndjson(server, [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "flow_run_task", "arguments": {"goal": "Do work"}}}),
        ])
        self.assertEqual(backend.stop_count, 1)

        # Cancelled call without heartbeat reaps after 30s timeout
        backend2 = _FakeMcpBackend()
        server2 = noca_mcp.FlowMcpServer(backend2, ceiling_mode="review", orphan_timeout_sec=30.0)
        server2.handle_message(json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "flow_run_task", "arguments": {"goal": "Long task"}},
        }))
        server2.cancel_active(now=100.0)
        self.assertFalse(server2.check_orphan_timeout(now=129.9))
        self.assertEqual(backend2.stop_count, 0)
        self.assertTrue(server2.check_orphan_timeout(now=130.0))
        self.assertEqual(backend2.stop_count, 1)


if __name__ == "__main__":
    unittest.main()
