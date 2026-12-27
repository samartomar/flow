"""Regression tests for the End-to-End QA Review fixes (6 MUST-FIX + 4 secondary)."""

from __future__ import annotations

import ast
import base64
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow import noca, noca_direct, noca_mcp, noca_native, noca_verify  # noqa: E402


def _make_png(width: int, height: int, color: tuple[int, int, int]) -> bytes:
    raw = bytearray()
    row = bytes(color) * width
    for _ in range(height):
        raw.append(0)
        raw.extend(row)

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw)))
        + _chunk(b"IEND", b"")
    )


def _make_jpeg_via_sips(width: int, height: int, color: tuple[int, int, int]) -> bytes | None:
    if sys.platform != "darwin":
        return None
    png = _make_png(width, height, color)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.png"
        dst = Path(tmp) / "out.jpg"
        src.write_bytes(png)
        proc = subprocess.run(
            ["/usr/bin/sips", "-s", "format", "jpeg", str(src), "--out", str(dst)],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not dst.is_file():
            return None
        return dst.read_bytes()


class TestQaFixes(unittest.TestCase):
    def test_zero_network_imports_in_protected_modules(self) -> None:
        forbidden = {"urllib", "http", "socket", "requests", "httpx", "aiohttp"}
        for name in (
            "noca_direct.py",
            "noca_verify.py",
            "noca_native.py",
            "noca_arbiter.py",
            "noca_ledger.py",
            "noca_mcp.py",
        ):
            src = (ROOT / "flow" / name).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, forbidden, f"{name} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, forbidden, f"{name} imports from {node.module}")

    # MUST-FIX #1a: JPEG decode + native format query override
    def test_decode_image_rgb_supports_png_and_jpeg(self) -> None:
        png = _make_png(16, 12, (20, 140, 220))
        dec_png = noca_verify.decode_image_rgb(png)
        self.assertIsNotNone(dec_png)
        arr_p, wp, hp = dec_png
        self.assertEqual((wp, hp), (16, 12))
        self.assertEqual(arr_p.shape, (12, 16, 3))
        self.assertEqual(tuple(int(x) for x in arr_p[0, 0]), (20, 140, 220))

        jpg = _make_jpeg_via_sips(24, 16, (200, 60, 40))
        if jpg is not None:
            dec_jpg = noca_verify.decode_image_rgb(jpg)
            self.assertIsNotNone(dec_jpg)
            arr_j, wj, hj = dec_jpg
            self.assertEqual((wj, hj), (24, 16))
            self.assertEqual(arr_j.shape, (16, 24, 3))
            # JPEG is lossy; verify channel dominance closely matches red.
            self.assertGreater(int(arr_j[8, 12, 0]), 160)
            self.assertLess(int(arr_j[8, 12, 1]), 100)
            self.assertLess(int(arr_j[8, 12, 2]), 80)

        self.assertIsNone(noca_verify.decode_image_rgb(b"not an image"))
        self.assertIsNone(noca_verify.decode_png_rgb(b"not a png"))

    def test_native_controller_allows_format_query_override_and_mask_password_fn(self) -> None:
        captured: list[dict] = []

        def fake_send(cmd, timeout=15.0):
            captured.append(dict(cmd))
            return {"ok": True, "state_id": "s-1", "base64": "", "media_type": "image/png", "geometry": {}}

        flag = {"on": True}
        ctrl = noca_native.NativeMacController(mask_password_fn=lambda: flag["on"])
        ctrl._send_command = fake_send  # type: ignore[method-assign]
        ctrl.request("GET", "/screenshot/?format=png")
        self.assertEqual(captured[-1]["format"], "png")
        self.assertTrue(captured[-1]["mask_password_fields"])

        flag["on"] = False
        ctrl.request("GET", "/screenshot/")
        self.assertEqual(captured[-1]["format"], "jpeg")
        self.assertFalse(captured[-1]["mask_password_fields"])

    # MUST-FIX #1b: repeat guard stays active when decode fails / verdict is uncertain
    def test_repeat_guard_triggers_when_fresh_capture_undecodable(self) -> None:
        junk = b"not-a-valid-image"
        junk_b64 = base64.b64encode(junk).decode("ascii")
        calls = {"llm": 0, "actions": 0}

        def computer_fn(method, route, payload=None, timeout=10.0):
            if method == "GET" and route.startswith("/screenshot"):
                return {
                    "ok": True,
                    "data": {
                        "state": {
                            "header": {"state_id": "s1"},
                            "geometry": {"origin_x": 0, "origin_y": 0, "width": 1000, "height": 800, "image_width": 1000, "image_height": 800},
                            "image": {"base64": junk_b64, "media_type": "image/jpeg"},
                            "front_window": {"root_id": "w1", "title": "App"},
                        }
                    },
                }
            if method == "POST" and route == "/actions":
                calls["actions"] += 1
                return {"ok": True}
            return {"ok": True}

        def llm_fn(_msgs):
            calls["llm"] += 1
            return json.dumps({
                "thought": "try clicking",
                "actions": [{"action": "click", "x": 500, "y": 500}],
                "done": False,
            })

        runner = noca_direct.DirectVisionRunner(
            computer_fn=computer_fn,
            llm_fn=llm_fn,
            approval_mode="auto",
            max_rounds=6,
            fresh_capture_fn=lambda: (junk, {"origin_x": 0, "origin_y": 0, "width": 1000, "height": 800}, {"root_id": "w1"}),
            sleep_fn=lambda _s: None,
            compress_fn=lambda b64, mt: (b64, mt),
        )
        res = runner.run("click button")
        self.assertEqual(res["status"], "succeeded")
        self.assertIn("Stopped repeating", res["conclusion"])
        self.assertLessEqual(calls["actions"], 2)
        self.assertEqual(calls["llm"], 3)

    # MUST-FIX #2: continuous voice approval passes from_voice=True
    def test_ui_compact_continuous_voice_approval_passes_from_voice(self) -> None:
        src = (ROOT / "flow" / "ui_compact.py").read_text(encoding="utf-8")
        self.assertIn("mgr.approve(req_id, approve_all=False, from_voice=True)", src)
        self.assertIn("mgr.approve(req_id, approve_all=True, from_voice=True)", src)
        # HUD typed bar submit must NOT pass from_voice=True
        submit_start = src.index("def _handle_noca_overlay_submit")
        submit_end = src.index("def _handle_noca_overlay_mic_toggle")
        submit_body = src[submit_start:submit_end]
        self.assertNotIn("from_voice=True", submit_body)

    # MUST-FIX #3: NocaManager execution_mode works with profile=None and start_task(execution_mode=...)
    def test_noca_manager_execution_mode_override_without_profile_and_mcp_run_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(profile=None, root=Path(tmp))
            try:
                self.assertEqual(mgr.execution_mode, "act")
                mgr.configure(execution_mode="dry_run")
                self.assertEqual(mgr.execution_mode, "dry_run")
                mgr.configure(execution_mode="review")
                self.assertEqual(mgr.execution_mode, "review")
            finally:
                mgr.close()

        # LocalNocaBackend passes execution_mode directly and does not swallow real errors.
        seen: list[tuple[str, str | None]] = []

        class _GoodMgr:
            def start_task(self, goal: str, *, execution_mode: str | None = None):
                seen.append((goal, execution_mode))
                return {"task": {"task_id": "t-1", "status": "planning"}}

        be = noca_mcp.LocalNocaBackend(_GoodMgr())
        out = be.run_task("open notes", mode="guide")
        self.assertEqual(out["task_id"], "t-1")
        self.assertEqual(seen, [("open notes", "guide")])

        class _BoomMgr:
            def configure(self, **_kw):
                raise RuntimeError("real configure error")

            def start_task(self, goal: str):
                return {"task": {"task_id": "t-2", "status": "planning"}}

        with self.assertRaises(RuntimeError):
            noca_mcp.LocalNocaBackend(_BoomMgr()).run_task("boom", mode="review")

    # MUST-FIX #4: NocaManager wires mask_password_fn to self.privacy_shield
    def test_noca_manager_wires_mask_password_fn_on_darwin(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("macOS only")
        with tempfile.TemporaryDirectory() as tmp:
            prof = SimpleNamespace(privacy_shield=True, privacy_shield_apps=(), noca_execution_mode="act")
            mgr = noca.NocaManager(profile=prof, root=Path(tmp))
            try:
                self.assertIsNotNone(mgr._native_ctrl)
                self.assertTrue(mgr._native_ctrl._should_mask_password_fields())
                prof.privacy_shield = False
                self.assertFalse(mgr._native_ctrl._should_mask_password_fields())
            finally:
                mgr.close()

    # MUST-FIX #5: Guide-mode arrow emits x2/y2 and fallback callouts map (500, 500) to desktop coords
    def test_guide_annotations_arrow_endpoints_and_mapped_fallback_callouts(self) -> None:
        geom = {"capture_bounds_desktop_px": {"x": 100.0, "y": 200.0, "width": 1200.0, "height": 800.0}}
        items = noca_direct._build_guide_annotations(
            [
                {"action": "drag", "x1": 100, "y1": 250, "x2": 600, "y2": 750, "label": "Move item"},
                {"action": "type_text", "text": "hello", "label": "Type greeting"},
                {"action": "click_control", "ref": "missing-ref", "label": "Missing"},
            ],
            geom,
            {},
        )
        self.assertEqual(len(items), 3)
        arrow = items[0]
        self.assertEqual(arrow["kind"], "arrow")
        self.assertAlmostEqual(arrow["x"], 100.0 + 120.0)
        self.assertAlmostEqual(arrow["y"], 200.0 + 200.0)
        self.assertAlmostEqual(arrow["x2"], 100.0 + 720.0)
        self.assertAlmostEqual(arrow["y2"], 200.0 + 600.0)

        for callout in items[1:]:
            self.assertEqual(callout["kind"], "callout")
            self.assertAlmostEqual(callout["x"], 100.0 + 600.0)
            self.assertAlmostEqual(callout["y"], 200.0 + 400.0)

    # MUST-FIX #6: ui_compact wires set_hud_pid_callback + on_annotation_clicked + on_takeover;
    # noca.py sets native_capture_excludes_hud based on live HUD PID callback
    def test_ui_compact_wires_hud_pid_and_annotation_callbacks(self) -> None:
        src = (ROOT / "flow" / "ui_compact.py").read_text(encoding="utf-8")
        self.assertIn("set_hud_pid_callback", src)
        self.assertIn("on_annotation_clicked=on_annotation_clicked", src)
        self.assertIn("def _handle_noca_overlay_annotation_clicked", src)
        self.assertIn("mgr.on_takeover(", src)

        noca_src = (ROOT / "flow" / "noca.py").read_text(encoding="utf-8")
        self.assertIn("native_capture_excludes_hud=bool(native_ctrl is not None and hud_pid_excluded)", noca_src)

    # Secondary #1: _fresh_capture returns front_window
    def test_fresh_capture_returns_front_window(self) -> None:
        noca_src = (ROOT / "flow" / "noca.py").read_text(encoding="utf-8")
        self.assertIn('front_win = state.get("front_window")', noca_src)
        self.assertIn("return base64.b64decode(img_b64), geom, front_win", noca_src)

    # Secondary #2: MCP flow_act(live=True) blocked in review mode
    def test_mcp_flow_act_live_blocked_in_review_mode(self) -> None:
        class _Be:
            act_called = False

            def check_privacy(self):
                return None

            def observe(self, **_kw):
                return {"observation_id": "o1", "front_window": {}, "geometry": {}}

            def act(self, actions, *, live=False):
                self.act_called = True
                return {"ok": True, "executed": True}

        be = _Be()
        srv = noca_mcp.FlowMcpServer(be, ceiling_mode="review")
        resp = srv.handle_message(json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "flow_act", "arguments": {"actions": [{"action": "click"}], "live": True}},
        }))
        body = json.loads(resp["result"]["content"][0]["text"])
        self.assertFalse(body["ok"])
        self.assertTrue(body["blocked"])
        self.assertFalse(body["executed"])
        self.assertFalse(be.act_called)
        self.assertIn("review mode", body["reason"])

        # Allowed in act mode
        srv_act = noca_mcp.FlowMcpServer(be, ceiling_mode="act")
        resp2 = srv_act.handle_message(json.dumps({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "flow_act", "arguments": {"actions": [{"action": "click"}], "live": True}},
        }))
        body2 = json.loads(resp2["result"]["content"][0]["text"])
        self.assertTrue(body2["ok"])
        self.assertTrue(body2["executed"])
        self.assertTrue(be.act_called)

    # Secondary #3: Swift frontmostAppPid uses live AX focus before listOnScreenWindows (no stale NSWorkspace)
    # and all keyboard/text actions gate on isFocusedFieldSecure()
    def test_swift_ctrl_frontmost_pid_and_paste_guard(self) -> None:
        swift_src = (ROOT / "native" / "flow_noca_ctrl.swift").read_text(encoding="utf-8")
        fn_start = swift_src.index("private func frontmostAppPid()")
        fn_end = swift_src.index("// MARK: - Accessibility Helpers", fn_start)
        fn_body = swift_src[fn_start:fn_end]
        self.assertNotIn("NSWorkspace.shared.frontmostApplication", fn_body)
        self.assertIn("kAXFocusedApplicationAttribute", fn_body)
        self.assertIn("AXUIElementGetPid", fn_body)
        self.assertLess(
            fn_body.index("AXUIElementGetPid"),
            fn_body.index("listOnScreenWindows()"),
        )
        for case_hdr in ('case "type_text":', 'case "set_text":', 'case "select_text":', 'case "key_press":', 'case "hotkey":'):
            case_start = swift_src.index(case_hdr)
            case_end = swift_src.find("\n        case ", case_start + len(case_hdr))
            if case_end == -1:
                case_end = swift_src.index("\n        default:", case_start + len(case_hdr))
            case_body = swift_src[case_start:case_end]
            self.assertIn("isFocusedFieldSecure()", case_body, f"{case_hdr} missing isFocusedFieldSecure()")
        self.assertIn("Blocked pasting into secure field", swift_src)
        self.assertIn('flags.contains(.maskCommand) && p.lowercased() == "v"', swift_src)

    # Secondary #4: MCP handles notifications/cancelled by calling cancel_active()
    def test_mcp_handles_notifications_cancelled(self) -> None:
        class _Be:
            def __init__(self):
                self.stopped = False

            def run_task(self, goal, *, mode="review", wait=True):
                return {"task_id": "t1", "status": "running"}

            def stop(self):
                self.stopped = True
                return {"stopped": True}

        be = _Be()
        srv = noca_mcp.FlowMcpServer(be, ceiling_mode="review", orphan_timeout_sec=0.0)
        srv.handle_message(json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "flow_run_task", "arguments": {"goal": "test"}},
        }))
        self.assertIsNone(srv._cancel_ts)
        res = srv.handle_message(json.dumps({
            "jsonrpc": "2.0",
            "method": "notifications/cancelled",
            "params": {"requestId": 1},
        }))
        self.assertIsNone(res)
        self.assertIsNotNone(srv._cancel_ts)
        self.assertTrue(srv.check_orphan_timeout())
        self.assertTrue(be.stopped)

    # Live fix #1: verbless context openers held as unfinished; calm initial pause window
    def test_verbless_context_opener_held_as_unfinished(self) -> None:
        from flow import turn_policy
        from flow.ui_compact import NOCA_INSTANT_QUIET_BLOCKS, NOCA_INSTANT_STABLE_SEC, NOCA_PARTIAL_STABLE_SEC, NOCA_QUIET_BLOCKS

        for phrase in ("In the Chrome browser.", "On Slack", "Inside Terminal", "In Google Chrome", "For my email"):
            self.assertTrue(turn_policy.is_verbless_context_opener(phrase), phrase)
            self.assertTrue(turn_policy.is_unfinished_sentence(phrase), phrase)
        for phrase in ("In Chrome search for cats", "Open Chrome", "Scroll down", "On Slack send hello"):
            self.assertFalse(turn_policy.is_verbless_context_opener(phrase), phrase)
        self.assertGreaterEqual(NOCA_QUIET_BLOCKS, 20)
        self.assertGreaterEqual(NOCA_PARTIAL_STABLE_SEC, 1.8)
        self.assertLess(NOCA_INSTANT_QUIET_BLOCKS, NOCA_QUIET_BLOCKS)
        self.assertLess(NOCA_INSTANT_STABLE_SEC, NOCA_PARTIAL_STABLE_SEC)

    # Live fix #2: local reasoning models get >=2048 max_tokens & retry with reasoning_effort='none'
    def test_llm_chat_once_local_reasoning_budget_and_retry(self) -> None:
        import io
        from unittest import mock

        captured_payloads: list[dict] = []

        class _FakeResp:
            def __init__(self, body: dict) -> None:
                self._raw = json.dumps(body).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        def _fake_urlopen(req, timeout=30.0):
            payload = json.loads(req.data.decode("utf-8"))
            captured_payloads.append(payload)
            if len(captured_payloads) == 1:
                return _FakeResp({
                    "choices": [{"message": {"content": "", "reasoning_content": "thinking too long..."}}]
                })
            return _FakeResp({
                "choices": [{"message": {"content": '{"done": true, "actions": [], "reply": "ok"}'}}]
            })

        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(root=Path(tmp))
            try:
                model = {
                    "id": "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K",
                    "base_url": "http://127.0.0.1:18870/v1",
                    "source": "splash",
                }
                with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                    out = mgr._llm_chat_once(model, [{"role": "user", "content": "hi"}])
                self.assertIn('"done": true', out)
                self.assertEqual(len(captured_payloads), 2)
                self.assertGreaterEqual(captured_payloads[0]["max_tokens"], 2048)
                self.assertEqual(captured_payloads[1]["reasoning_effort"], "none")
                self.assertGreaterEqual(captured_payloads[1]["max_tokens"], 2048)
            finally:
                mgr.close()

    # Live fix #3: prefer NativeMacController on macOS when _computer_request isn't monkeypatched
    def test_start_task_prefers_native_ctrl_unless_computer_request_patched(self) -> None:
        from unittest import mock

        class _FakeNative:
            def __init__(self) -> None:
                self.used = False

            def available(self) -> bool:
                return True

            def request(self, *_a, **_kw):
                self.used = True
                return {"ok": True, "data": {"roots": [{"app_name": "Notes", "title": "Scratch", "focused": True}]}}

            def release_modifiers(self) -> bool:
                return True

            def close(self) -> None:
                pass

        with mock.patch.object(sys, "platform", "darwin"):
            fake_native = _FakeNative()
            with tempfile.TemporaryDirectory() as tmp:
                mgr = noca.NocaManager(native_ctrl=fake_native, root=Path(tmp))
                try:
                    seen_use_native: list[bool] = []
                    with (
                        mock.patch.object(noca, "discover_models", return_value=[{"id": "gpt-test", "base_url": "http://127.0.0.1:18870/v1", "vision": True}]),
                        mock.patch.object(mgr, "_probe_services", return_value={"computer_ready": True, "terminal_ready": True, "browser_ready": True}),
                        mock.patch.object(mgr, "_run_direct_vision_task", side_effect=lambda *a, **kw: (seen_use_native.append(bool(kw.get("use_native"))), {"status": "succeeded", "conclusion": "ok", "used_requests": 1})[1]),
                    ):
                        mgr.start_task("click the save button", auto_approve=False)
                        for _ in range(50):
                            if seen_use_native:
                                break
                            import time as _t
                            _t.sleep(0.02)
                    self.assertEqual(seen_use_native, [True])
                finally:
                    mgr.close()

            # When _computer_request is monkeypatched on the instance (test stub), respect it.
            with tempfile.TemporaryDirectory() as tmp:
                seen_patched: list[bool] = []
                mgr2 = noca.NocaManager(native_ctrl=fake_native, root=Path(tmp))
                try:
                    mgr2._computer_request = lambda *_a, **_kw: {"ok": True, "data": {"roots": [{"app_name": "Notes", "title": "Scratch", "focused": True}]}}  # type: ignore[method-assign]
                    with (
                        mock.patch.object(noca, "discover_models", return_value=[{"id": "gpt-test", "base_url": "http://127.0.0.1:18870/v1", "vision": True}]),
                        mock.patch.object(mgr2, "_probe_services", return_value={"computer_ready": True, "terminal_ready": True, "browser_ready": True}),
                        mock.patch.object(mgr2, "_run_direct_vision_task", side_effect=lambda *a, **kw: (seen_patched.append(bool(kw.get("use_native"))), {"status": "succeeded", "conclusion": "ok", "used_requests": 1})[1]),
                    ):
                        mgr2.start_task("click the save button", auto_approve=False)
                        for _ in range(50):
                            if seen_patched:
                                break
                            import time as _t
                            _t.sleep(0.02)
                    self.assertEqual(seen_patched, [False])
                finally:
                    mgr2.close()


if __name__ == "__main__":
    unittest.main()
