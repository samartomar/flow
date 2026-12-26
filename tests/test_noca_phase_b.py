"""Tests for Phase B: native macOS ScreenCaptureKit + CGEvent controller, masking & takeover polish."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow import noca, noca_direct, noca_native, noca_overlay  # noqa: E402


def _make_fake_daemon_script(tmp_dir: Path, *, crash_once_marker: Path | None = None) -> Path:
    script = tmp_dir / "fake_ctrl.py"
    crash_block = ""
    if crash_once_marker is not None:
        crash_block = (
            f"    if cmd == 'ax_windows' and not os.path.exists({str(crash_once_marker)!r}):\n"
            f"        open({str(crash_once_marker)!r}, 'w').close()\n"
            f"        sys.exit(1)\n"
        )
    body = (
        "import json, os, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    obj = json.loads(line)\n"
        "    rid = obj.get('id')\n"
        "    cmd = obj.get('cmd')\n"
        + crash_block
        + """    if cmd == "capture":
        resp = {
            "ok": True, "id": rid, "state_id": "native-7",
            "base64": "ZmFrZQ==", "media_type": "image/jpeg",
            "geometry": {
                "capture_bounds_desktop_px": {"x": 0, "y": 0, "width": 1280, "height": 800},
                "capture_origin_desktop_px": {"x": 0, "y": 0},
                "image_width_px": 1280, "image_height_px": 800, "display_scale": 1.0,
            },
            "cursor": {"x": 120, "y": 240},
            "front_window": {"pid": 42, "app_name": "Safari", "title": "Docs", "window_id": 99},
            "masked_count": 1,
            "seen_exclude_pids": obj.get("exclude_pids", []),
            "seen_root_id": obj.get("root_id", ""),
        }
    elif cmd == "actions":
        resp = {"ok": True, "id": rid, "results": [{"action": a.get("action"), "dispatched": True} for a in obj.get("actions", [])]}
    elif cmd == "ax_windows":
        resp = {"ok": True, "id": rid, "roots": [{"root_id": "win-99", "app_name": "Safari", "focused": True}], "front_window": {"root_id": "win-99"}}
    elif cmd == "ax_snapshot":
        resp = {"ok": True, "id": rid, "outline": [{"ref": "c1", "role": "AXButton", "name": "Save"}], "front_window": {"root_id": "win-99"}}
    elif cmd == "ax_press":
        resp = {"ok": True, "id": rid, "dispatched": obj.get("ref") == "c1"}
    elif cmd == "ocr":
        resp = {"ok": True, "id": rid, "items": [{"text": "Hello", "x": 100.0, "y": 200.0, "w": 80.0, "h": 24.0}]}
    elif cmd == "copy_region":
        resp = {"ok": True, "id": rid}
    elif cmd == "release_modifiers":
        resp = {"ok": True, "id": rid}
    elif cmd == "quit":
        print(json.dumps({"ok": True, "id": rid}), flush=True)
        break
    else:
        resp = {"ok": False, "id": rid, "code": "unknown_cmd", "error": str(cmd)}
    print(json.dumps(resp), flush=True)
"""
    )
    script.write_text(body, encoding="utf-8")
    return script


class NativeModuleGuardrailsTests(unittest.TestCase):
    def test_no_network_imports_in_direct_or_native(self):
        forbidden = ("urllib", "http.client", "socket")
        for path in (ROOT / "flow" / "noca_direct.py", ROOT / "flow" / "noca_native.py"):
            src = path.read_text(encoding="utf-8")
            for mod in forbidden:
                self.assertNotIn(f"import {mod}", src, f"{path.name} must not import {mod}")
                self.assertNotIn(f"from {mod}", src, f"{path.name} must not import from {mod}")

    def test_hud_and_ctrl_marker_and_self_click_immunity(self):
        hud_src = (ROOT / "native" / "flow_noca_hud.swift").read_text(encoding="utf-8")
        ctrl_src = (ROOT / "native" / "flow_noca_ctrl.swift").read_text(encoding="utf-8")
        self.assertIn("0x464C4F57", hud_src)
        self.assertIn("0x464C4F57", ctrl_src)
        self.assertIn("override func sendEvent(_ event: NSEvent)", hud_src)
        self.assertIn("pointerJitterThresholdPt", hud_src)
        self.assertIn("front_pid", hud_src)
        self.assertIn("in_target_window", hud_src)
        self.assertIn("IsSecureEventInputEnabled()", ctrl_src)
        self.assertIn("password_probe_failed", ctrl_src)
        self.assertIn("SCScreenshotManager.captureImage", ctrl_src)
        self.assertIn("VNRecognizeTextRequest", ctrl_src)
        self.assertIn("AXUIElementCopyMultipleAttributeValues", ctrl_src)


class SwiftCompilationTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_swift_helpers_compile_with_warnings_as_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl_out = Path(tmp) / "flow-noca-ctrl"
            hud_out = Path(tmp) / "flow-noca-hud"
            try:
                for src, out in (
                    (ROOT / "native" / "flow_noca_ctrl.swift", ctrl_out),
                    (ROOT / "native" / "flow_noca_hud.swift", hud_out),
                ):
                    proc = subprocess.run(
                        [
                            "/usr/bin/xcrun", "swiftc", "-O", "-warnings-as-errors",
                            "-swift-version", "5", "-parse-as-library",
                            "-o", str(out), str(src),
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 0, f"{src.name} failed:\n{proc.stderr}")
                    self.assertTrue(out.is_file())
            finally:
                ctrl_out.unlink(missing_ok=True)
                hud_out.unlink(missing_ok=True)


class PixelMaskingTests(unittest.TestCase):
    def test_paint_black_rects_rgb_clamps_and_preserves_unmasked(self):
        rgb = np.full((100, 120, 3), 200, dtype=np.uint8)
        masked, count = noca_native.paint_black_rects_rgb(
            rgb,
            [
                [-10, 10, 30, 20],  # clamps x to 0..20, y to 10..30
                [100, 90, 50, 50],  # clamps to 100..120, 90..100
                [10, 10, 0, 10],    # zero width ignored
                [500, 500, 10, 10], # out of bounds ignored
            ],
        )
        self.assertEqual(count, 2)
        # Original array must not be mutated.
        self.assertEqual(int(rgb[15, 5, 0]), 200)
        # Masked regions are solid black.
        self.assertTrue(np.all(masked[10:30, 0:20] == 0))
        self.assertTrue(np.all(masked[90:100, 100:120] == 0))
        # Unmasked region preserved.
        self.assertTrue(np.all(masked[40:60, 40:60] == 200))


class NativeMacControllerProtocolTests(unittest.TestCase):
    def test_jsonl_protocol_routes_and_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = _make_fake_daemon_script(Path(tmp))
            ctrl = noca_native.NativeMacController(
                command=[sys.executable, str(script)],
                hud_pid_fn=lambda: 7777,
            )
            try:
                self.assertTrue(ctrl.available())
                shot = ctrl.request("GET", "/screenshot/?root_id=win-99")
                self.assertTrue(shot["ok"])
                state = shot["data"]["state"]
                self.assertEqual(state["header"]["state_id"], "native-7")
                self.assertEqual(state["image"]["media_type"], "image/jpeg")
                self.assertEqual(state["masked_count"], 1)

                act = ctrl.request("POST", "/actions", payload={"actions": [{"action": "click", "x": 10, "y": 20}]})
                self.assertTrue(act["ok"])
                self.assertEqual(act["results"][0]["dispatched"], True)

                wins = ctrl.request("GET", "/accessibility/windows")
                self.assertTrue(wins["ok"])
                self.assertEqual(wins["data"]["roots"][0]["root_id"], "win-99")

                snap = ctrl.request("POST", "/accessibility/snapshot", payload={"scope": {"root_id": "win-99"}})
                self.assertTrue(snap["ok"])
                self.assertEqual(snap["data"]["outline"][0]["ref"], "c1")

                self.assertTrue(ctrl.ax_press("c1"))
                self.assertFalse(ctrl.ax_press("c999"))

                items = ctrl.ocr(base64.b64encode(b"img").decode("ascii"))
                self.assertEqual(items[0]["text"], "Hello")

                self.assertTrue(ctrl.copy_region(b"pngbytes", 100, 100, 10, 10, 50, 50))
                self.assertTrue(ctrl.release_modifiers())
            finally:
                ctrl.close()

    def test_auto_restart_after_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "crashed"
            script = _make_fake_daemon_script(Path(tmp), crash_once_marker=marker)
            ctrl = noca_native.NativeMacController(command=[sys.executable, str(script)])
            try:
                wins = ctrl.request("GET", "/accessibility/windows")
                self.assertTrue(wins["ok"])
                self.assertTrue(marker.is_file())
            finally:
                ctrl.close()


class OverlayPidPropertyTests(unittest.TestCase):
    def test_pid_property_none_when_not_started_and_live_when_running(self):
        ov = noca_overlay.NocaOverlayController(enabled=False)
        self.assertIsNone(ov.pid)
        fake_proc = mock.Mock(pid=4321)
        fake_proc.poll.return_value = None
        ov._proc = fake_proc
        self.assertEqual(ov.pid, 4321)
        fake_proc.poll.return_value = 0
        self.assertIsNone(ov.pid)


class DirectVisionPhaseBTests(unittest.TestCase):
    def _shot(self, *, media_type: str = "image/jpeg", w: int = 1280, h: int = 720):
        return {
            "ok": True,
            "data": {
                "state": {
                    "header": {"state_id": "native-1"},
                    "geometry": {
                        "capture_bounds_desktop_px": {"x": 0, "y": 0, "width": 1280, "height": 720},
                        "image_width_px": w,
                        "image_height_px": h,
                        "display_scale": 1.0,
                    },
                    "image": {"base64": "ZmFrZQ==", "media_type": media_type},
                    "cursor": {"x": 500, "y": 500},
                }
            },
        }

    def test_native_capture_excludes_hud_skips_ducking(self):
        duck_events: list[bool] = []
        replies = [
            json.dumps({"actions": [{"action": "click", "x": 500, "y": 20, "label": "menu"}], "done": True, "reply": "Opened."}),
        ]

        def computer_fn(method, route, payload=None, timeout=10.0):
            if method == "GET":
                return self._shot()
            return {"ok": True, "results": [{"action": "click", "dispatched": True}]}

        runner = noca_direct.DirectVisionRunner(
            computer_fn=computer_fn,
            llm_fn=lambda _msgs: replies.pop(0),
            approval_mode="auto",
            on_duck=duck_events.append,
            sleep_fn=lambda _s: None,
            native_capture_excludes_hud=True,
        )
        with mock.patch.object(noca_direct, "compress_screenshot_b64", wraps=noca_direct.compress_screenshot_b64) as comp:
            res = runner.run("Click menu bar item")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(duck_events, [])
        self.assertEqual(comp.call_count, 0)

    def test_takeover_pauses_cleanly(self):
        def computer_fn(method, route, payload=None, timeout=10.0):
            if method == "GET":
                return self._shot()
            return {"ok": False, "takeover": True, "reason": "pointer_drift"}

        runner = noca_direct.DirectVisionRunner(
            computer_fn=computer_fn,
            llm_fn=lambda _msgs: json.dumps({"actions": [{"action": "click", "x": 500, "y": 500}], "done": False}),
            approval_mode="auto",
            sleep_fn=lambda _s: None,
            native_capture_excludes_hud=True,
        )
        res = runner.run("Click center")
        self.assertEqual(res["status"], "paused")
        self.assertEqual(res["conclusion"], "Paused — you took over.")

    def test_blocked_secure_field_records_ledger_warning(self):
        seen_prompts: list[str] = []
        replies = [
            json.dumps({"actions": [{"action": "type_text", "text": "hunter2"}], "done": False}),
            json.dumps({"actions": [], "done": True, "reply": "Could not type into password field."}),
        ]

        def computer_fn(method, route, payload=None, timeout=10.0):
            if method == "GET":
                return self._shot()
            return {"ok": False, "blocked_secure_field": True, "error": "Blocked typing into secure field"}

        def llm_fn(msgs):
            seen_prompts.append(msgs[-1]["content"][0]["text"])
            return replies.pop(0)

        runner = noca_direct.DirectVisionRunner(
            computer_fn=computer_fn,
            llm_fn=llm_fn,
            approval_mode="auto",
            sleep_fn=lambda _s: None,
            native_capture_excludes_hud=True,
        )
        res = runner.run("Type password")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(len(seen_prompts), 2)
        self.assertIn("BLOCKED: refused typing into password/secure field", seen_prompts[1])


class FakeNativeCtrl:
    def __init__(self):
        self.released = 0
        self.closed = 0
        self.requests: list[tuple[str, str]] = []

    def available(self) -> bool:
        return True

    def request(self, method: str, route: str, *, payload=None, timeout: float = 10.0) -> dict:
        self.requests.append((method, route))
        if method == "GET" and route.startswith("/screenshot"):
            return {
                "ok": True,
                "data": {
                    "state": {
                        "header": {"state_id": "native-1"},
                        "geometry": {
                            "capture_bounds_desktop_px": {"x": 0, "y": 0, "width": 1280, "height": 800},
                            "image_width_px": 1280,
                            "image_height_px": 800,
                            "display_scale": 1.0,
                        },
                        "image": {"base64": "ZmFrZQ==", "media_type": "image/jpeg"},
                        "cursor": {"x": 10, "y": 10},
                    }
                },
            }
        if method == "GET" and route.startswith("/accessibility/windows"):
            return {"ok": True, "data": {"roots": [{"root_id": "win-1", "app_name": "Notes", "title": "Main", "focused": True}]}}
        if route.startswith("/accessibility/snapshot"):
            return {"ok": True, "data": {"outline": []}}
        return {"ok": True, "results": []}

    def ax_press(self, ref: str) -> bool:
        return False

    def ocr(self, image_b64: str, *, level: str = "fast", timeout: float = 1.0) -> list[dict]:
        return [{"text": "Compose", "x": 100.0, "y": 100.0, "w": 60.0, "h": 20.0}]

    def copy_region(self, raw_bytes, img_w, img_h, x1, y1, x2, y2) -> bool:
        return True

    def release_modifiers(self) -> bool:
        self.released += 1
        return True

    def close(self) -> None:
        self.closed += 1


class NocaManagerPhaseBTests(unittest.TestCase):
    def test_start_task_uses_native_ctrl_without_nvidia_noca_and_releases_modifiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_ctrl = FakeNativeCtrl()
            mgr = noca.NocaManager(root=Path(tmp) / "noca", native_ctrl=fake_ctrl)
            self.assertFalse(mgr.installed)
            self.assertTrue(mgr._computer_available())

            fake_model = {"id": "vision-test", "base_url": "http://127.0.0.1:9999/v1", "vision": True}
            try:
                with (
                    mock.patch.object(noca, "discover_models", return_value=[fake_model]),
                    mock.patch.object(noca, "_pick_model", return_value=fake_model),
                    mock.patch.object(mgr, "_probe_services", return_value={
                        "terminal_ready": False,
                        "browser_ready": False,
                        "computer_up": False,
                        "computer_ready": False,
                        "missing_components": [],
                    }),
                    mock.patch.object(mgr, "start_services") as start_svc,
                    mock.patch.object(mgr, "_llm_chat_once", return_value=json.dumps({
                        "actions": [], "done": True, "reply": "Looks good.",
                    })),
                ):
                    mgr.start_task("Check what is on screen", auto_approve=True)
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        snap = mgr.snapshot()
                        if (snap.get("task") or {}).get("status") in noca.TERMINAL_STATES:
                            break
                        time.sleep(0.02)
                snap = mgr.snapshot()
                self.assertEqual(snap["task"]["status"], "succeeded")
                self.assertEqual(snap["task"]["conclusion"], "Looks good.")
                self.assertEqual(start_svc.call_count, 0)
                self.assertTrue(any(r.startswith("/screenshot") for _m, r in fake_ctrl.requests))

                mgr.pause_task("manual")
                mgr.stop_task()
                self.assertGreaterEqual(fake_ctrl.released, 2)
            finally:
                mgr.close()
                self.assertEqual(fake_ctrl.closed, 1)


if __name__ == "__main__":
    unittest.main()
