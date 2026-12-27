"""Unit tests for Phase A: Core Direct Vision Loop Reliability, Verification & AX Fusion."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import struct
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib

import numpy as np

from flow import grounding, noca, noca_direct, noca_verify


def _encode_png_with_filter(arr: np.ndarray, *, color_type: int = 2, filter_type: int = 0) -> bytes:
    """Encode a uint8 HxWxC array into PNG bytes with the chosen PNG scanline filter (0-4)."""
    h, w = arr.shape[:2]
    if color_type == 0:
        data = arr[:, :, 0] if arr.ndim == 3 else arr
        ch = 1
    elif color_type == 2:
        data = arr[:, :, :3]
        ch = 3
    elif color_type == 6:
        if arr.shape[2] == 4:
            data = arr
        else:
            alpha = np.full((h, w, 1), 255, dtype=np.uint8)
            data = np.concatenate([arr[:, :, :3], alpha], axis=2)
        ch = 4
    else:
        raise ValueError(color_type)

    raw_rows = np.ascontiguousarray(data, dtype=np.uint8).reshape(h, w * ch)
    stride = w * ch
    buf = bytearray()
    for y in range(h):
        row = raw_rows[y].tolist()
        prev = raw_rows[y - 1].tolist() if y > 0 else [0] * stride
        buf.append(filter_type)
        if filter_type == 0:
            buf.extend(row)
        elif filter_type == 1:
            for i in range(stride):
                a = row[i - ch] if i >= ch else 0
                buf.append((row[i] - a) & 0xFF)
        elif filter_type == 2:
            for i in range(stride):
                buf.append((row[i] - prev[i]) & 0xFF)
        elif filter_type == 3:
            for i in range(stride):
                a = row[i - ch] if i >= ch else 0
                b = prev[i]
                buf.append((row[i] - ((a + b) >> 1)) & 0xFF)
        elif filter_type == 4:
            for i in range(stride):
                a = row[i - ch] if i >= ch else 0
                b = prev[i]
                c = prev[i - ch] if i >= ch else 0
                buf.append((row[i] - noca_verify._paeth_predictor(a, b, c)) & 0xFF)

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(buf))
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _shot_from_rgb(
    rgb: np.ndarray,
    *,
    state_id: str = "s1",
    bounds: dict | None = None,
    cursor: dict | None = None,
) -> dict:
    png = _encode_png_with_filter(rgb, color_type=2, filter_type=0)
    h, w = rgb.shape[:2]
    b = bounds or {"x": 0, "y": 0, "width": w // 2 or w, "height": h // 2 or h}
    state: dict = {
        "header": {"state_id": state_id},
        "geometry": {
            "image_width_px": w,
            "image_height_px": h,
            "capture_bounds_desktop_px": b,
            "display_scale": w / float(b["width"]),
        },
        "image": {"media_type": "image/png", "base64": base64.b64encode(png).decode("ascii")},
    }
    if cursor is not None:
        state["cursor"] = cursor
    return {"ok": True, "data": {"state": state}}


def _wait(pred, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


class NocaVerifyTest(unittest.TestCase):
    def test_decode_png_rgb_rgba_gray_all_filters(self):
        rng = np.random.default_rng(7)
        img = rng.integers(0, 256, size=(16, 20, 3), dtype=np.uint8)
        for ft in range(5):
            raw_rgb = _encode_png_with_filter(img, color_type=2, filter_type=ft)
            dec = noca_verify.decode_png_rgb(raw_rgb)
            self.assertIsNotNone(dec, msg=f"rgb filter {ft}")
            arr, w, h = dec
            self.assertEqual((w, h), (20, 16))
            np.testing.assert_array_equal(arr, img)

        raw_rgba = _encode_png_with_filter(img, color_type=6, filter_type=4)
        arr_a, w_a, h_a = noca_verify.decode_png_rgb(raw_rgba)
        self.assertEqual((w_a, h_a), (20, 16))
        np.testing.assert_array_equal(arr_a, img)

        raw_gray = _encode_png_with_filter(img, color_type=0, filter_type=3)
        arr_g, w_g, h_g = noca_verify.decode_png_rgb(raw_gray)
        self.assertEqual((w_g, h_g), (20, 16))
        expected_g = np.repeat(img[:, :, :1], 3, axis=2)
        np.testing.assert_array_equal(arr_g, expected_g)

        self.assertIsNone(noca_verify.decode_png_rgb(b"not a png"))
        self.assertIsNone(noca_verify.decode_png_rgb(b""))

    def test_compute_luma_grid(self):
        img = np.zeros((72, 128, 3), dtype=np.uint8)
        img[:, :64, 0] = 255  # red left half (~76 luma)
        img[:, 64:, 1] = 255  # green right half (~150 luma)
        grid = noca_verify.compute_luma_grid(img, gw=64, gh=36)
        self.assertEqual(grid.shape, (36, 64))
        self.assertEqual(grid.dtype, np.uint8)
        self.assertLess(int(grid[:, :32].mean()), int(grid[:, 32:].mean()))

    def test_filter_caret_and_clock(self):
        mask = np.zeros((100, 100), dtype=bool)
        mask[1, 10:40] = True  # menu bar clock strip (top 3%)
        mask[40:60, 50:52] = True  # 2x20 vertical caret
        filtered = noca_verify.filter_caret_and_clock(mask, top_bar_frac=0.03)
        self.assertEqual(int(np.count_nonzero(filtered)), 0)

        # Real 20x20 UI change must survive.
        mask[40:60, 70:90] = True
        filtered2 = noca_verify.filter_caret_and_clock(mask, top_bar_frac=0.03)
        self.assertEqual(int(np.count_nonzero(filtered2)), 400)

        # Thumbnail isolated single-cell flicker suppressed.
        thumb = np.zeros((36, 64), dtype=bool)
        thumb[10, 10] = True
        self.assertEqual(int(np.count_nonzero(noca_verify.filter_caret_and_clock(thumb, top_bar_frac=0.03))), 0)

    def test_patch_matches_and_verify_roi_change(self):
        base = np.full((200, 200, 3), 100, dtype=np.uint8)
        same = base.copy()
        self.assertTrue(noca_verify.patch_matches(base, same, 100, 100))

        # Narrow caret flicker inside patch still matches.
        caret = base.copy()
        caret[90:110, 100:102] = 255
        self.assertTrue(noca_verify.patch_matches(base, caret, 100, 100))

        # Big shift fails patch_matches.
        shifted = base.copy()
        shifted[70:130, 70:130] = 220
        self.assertFalse(noca_verify.patch_matches(base, shifted, 100, 100))
        self.assertFalse(noca_verify.patch_matches(base, np.zeros((100, 100, 3), dtype=np.uint8), 50, 50))

        # Window identity change -> confirmed immediately.
        win_res = noca_verify.verify_roi_change(
            base, same, (0, 0, 200, 200),
            before_win={"root_id": "w1", "title": "A"},
            after_win={"root_id": "w2", "title": "B"},
        )
        self.assertEqual(win_res["verdict"], "confirmed")
        self.assertEqual(win_res["reason"], "window_changed")

        # Same pixels -> unchanged.
        same_res = noca_verify.verify_roi_change(base, same, (50, 50, 150, 150))
        self.assertEqual(same_res["verdict"], "unchanged")

        # Clock-only change in top bar ignored when ROI is full screen.
        clock_only = base.copy()
        clock_only[0:4, 150:190] = 255
        clock_res = noca_verify.verify_roi_change(base, clock_only, None)
        self.assertEqual(clock_res["verdict"], "unchanged")

        # Real ROI change -> confirmed.
        roi_chg = noca_verify.verify_roi_change(base, shifted, (50, 50, 150, 150))
        self.assertEqual(roi_chg["verdict"], "confirmed")

        # Missing frame -> uncertain.
        self.assertEqual(noca_verify.verify_roi_change(None, same, None)["verdict"], "uncertain")

    def test_verify_scroll_direction(self):
        y = np.arange(200, dtype=np.float32)[:, None]
        stripe = ((np.sin(y * 0.25) * 80) + 128).astype(np.uint8)
        before = np.repeat(np.broadcast_to(stripe, (200, 200))[:, :, None], 3, axis=2)
        # Scroll down: content shifts UP by 12 px
        after_down = np.roll(before, -12, axis=0)
        self.assertIs(noca_verify.verify_scroll_direction(before, after_down, 100, 100, "down"), True)
        self.assertIs(noca_verify.verify_scroll_direction(before, after_down, 100, 100, "up"), False)
        self.assertIs(noca_verify.verify_scroll_direction(before, before, 100, 100, "down"), False)

        # Flat solid image -> None
        flat = np.full((100, 100, 3), 128, dtype=np.uint8)
        self.assertIsNone(noca_verify.verify_scroll_direction(flat, np.full((100, 100, 3), 140, dtype=np.uint8), 50, 50, "down"))

    def test_rolling_no_change_guard(self):
        g = noca_verify.RollingNoChangeGuard(max_history=8, limit=2)
        self.assertFalse(g.record("click_a", (100, 200), "unchanged"))
        # Intervening observation at another location does not erase count!
        self.assertFalse(g.record("scroll", (500, 500), "confirmed"))
        self.assertTrue(g.record("click_a", (105, 203), "unchanged"))  # same 12px bucket -> trips!
        # Confirmed clears it.
        self.assertFalse(g.record("click_a", (100, 200), "confirmed"))
        self.assertFalse(g.record("click_a", (100, 200), "unchanged"))
        g.reset()
        self.assertFalse(g.record("click_a", (100, 200), "unchanged"))

    def test_check_ambiguous_voice_command(self):
        for amb in ("click that button", "click it", "press that", "open that link", "tap that", "click this"):
            q = noca_verify.check_ambiguous_voice_command(amb, [{"action": "click", "x": 100, "y": 100, "label": "button"}])
            self.assertIsNotNone(q, msg=amb)
            self.assertTrue(q.endswith("?"))

        # Suppressed when click_control ref is present or label is specific.
        self.assertIsNone(noca_verify.check_ambiguous_voice_command("click that button", [{"action": "click_control", "ref": "c1", "label": "Save"}]))
        self.assertIsNone(noca_verify.check_ambiguous_voice_command("click that button", [{"action": "click", "x": 10, "y": 10, "label": "Export PDF"}]))

        # Zero false positives on clear commands.
        for clear in ("click Save", "open Google Chrome", "search for cats", "scroll down", "click the blue checkout button"):
            self.assertIsNone(noca_verify.check_ambiguous_voice_command(clear, [{"action": "click", "x": 10, "y": 10, "label": ""}]), msg=clear)


class GroundingPhaseATest(unittest.TestCase):
    def test_hints_clean_target_parse_result_right_crop_and_cache(self):
        self.assertIn("deixis", grounding.GROUNDING_MODEL_HINTS)
        self.assertIn("holo", grounding.GROUNDING_MODEL_HINTS)
        self.assertTrue(grounding.is_grounding_model({"id": "deixis-2b"}))
        self.assertTrue(grounding.is_grounding_model({"id": "holo-1.5-7b"}))

        self.assertEqual(grounding.clean_target("Save button (420, 310)"), "Save button")
        self.assertEqual(grounding.clean_target("Toggle [500, 200] at 400, 300"), "Toggle")
        self.assertEqual(grounding.clean_target("Submit x=400 y=300"), "Submit")

        self.assertEqual(grounding.parse_grounding_result('{"not_found": true}'), {"found": False})
        self.assertEqual(grounding.parse_grounding_result("not_found"), {"found": False})
        self.assertEqual(grounding.parse_grounding_result("gibberish"), {"found": False})
        self.assertEqual(grounding.parse_grounding_result('{"x": 250, "y": 750}'), {"found": True, "x": 250.0, "y": 750.0})

        # Right-aligned switch keeps full row width.
        box = grounding.compute_crop_box(1000, 800, 850, 400, zoom=2.0, keep_full_row_right=True)
        self.assertEqual((box[0], box[2]), (0, 1000))
        box_narrow = grounding.compute_crop_box(1000, 800, 850, 400, zoom=2.0, keep_full_row_right=False)
        self.assertGreater(box_narrow[0], 0)

        cache = grounding.GroundingCache(max_size=2)
        cache.put("sha1", (0, 0, 100, 100), "Save", (50.0, 60.0))
        cache.put("sha2", (0, 0, 100, 100), "Cancel", (70.0, 80.0))
        self.assertEqual(cache.get("sha1", (0, 0, 100, 100), "Save"), (50.0, 60.0))  # refreshes sha1
        cache.put("sha3", (0, 0, 100, 100), "OK", (10.0, 20.0))  # evicts sha2 (LRU)
        self.assertIsNone(cache.get("sha2", (0, 0, 100, 100), "Cancel"))
        self.assertEqual(cache.get("sha1", (0, 0, 100, 100), "Save"), (50.0, 60.0))
        cache.clear()
        self.assertIsNone(cache.get("sha1", (0, 0, 100, 100), "Save"))


class DirectVisionPhaseATest(unittest.TestCase):
    def test_param_aliases_and_click_control_prefix(self):
        parsed = noca_direct.parse_direct_response(json.dumps({
            "actions": [
                {"action": "click_control", "ref": "c3", "label": "Save", "why": "persist changes"},
                {"action": "type_text", "string": "hello", "why": "enter name"},
                {"action": "type_text", "message": "world"},
                {"action": "hotkey", "keys": "command+l"},
                {"action": "wait", "sec": 0.4},
                {"action": "click", "x": 100, "y": 200},
            ],
            "done": False,
        }))
        self.assertEqual(parsed["actions"][0], {"action": "click_control", "ref": "c3", "label": "Save", "why": "persist changes"})
        self.assertEqual(parsed["actions"][1]["text"], "hello")
        self.assertEqual(parsed["actions"][2]["text"], "world")
        self.assertEqual(parsed["actions"][3]["keys"], ["command", "l"])
        self.assertEqual(parsed["actions"][4]["ms"], 400)
        # click_control is pointer-like, so split_up_to_next_look stops before the trailing click after hotkey!
        prefix = noca_direct.split_up_to_next_look(parsed["actions"])
        self.assertEqual(len(prefix), 5)

    def test_json_repair_retry_succeeds_and_double_failure_falls_back(self):
        rgb = np.full((100, 100, 3), 50, dtype=np.uint8)
        calls = {"n": 0}
        seen_msgs: list[list[dict]] = []

        def llm_ok_retry(msgs):
            calls["n"] += 1
            seen_msgs.append(msgs)
            if calls["n"] == 1:
                return "I will click the button now (not JSON)"
            return json.dumps({"actions": [], "done": True, "reply": "Repaired OK."})

        r = noca_direct.DirectVisionRunner(
            computer_fn=lambda *_a, **_kw: _shot_from_rgb(rgb),
            llm_fn=llm_ok_retry,
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res = r.run("check status")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(res["conclusion"], "Repaired OK.")
        self.assertEqual(calls["n"], 2)
        self.assertIn("STRICT JSON ONLY", seen_msgs[1][-1]["content"])

        r_bad = noca_direct.DirectVisionRunner(
            computer_fn=lambda *_a, **_kw: _shot_from_rgb(rgb),
            llm_fn=lambda _m: "still not json",
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(r_bad.run("check status")["status"], "fallback")

    def test_ax_fusion_click_control_and_fallback_to_coords(self):
        rgb = np.full((200, 200, 3), 40, dtype=np.uint8)
        dispatched: list[dict] = []
        pressed: list[str] = []
        seen_prompts: list[str] = []

        ax_nodes = [
            {"ref": "c3", "role": "button", "name": "Save", "bounds": {"x": 20, "y": 30, "width": 60, "height": 24}},
            {"ref": "c4", "role": "button", "name": "Cancel", "bounds": {"x": 100, "y": 30, "width": 60, "height": 24}},
        ]

        # 1. ax_press_fn returns True -> no desktop click dispatched.
        r1 = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: (
                _shot_from_rgb(rgb) if m == "GET" else (dispatched.append(payload) or {"ok": True})
            ),
            llm_fn=lambda msgs: (
                seen_prompts.append(msgs[1]["content"][0]["text"])
                or json.dumps({"actions": [{"action": "click_control", "ref": "c3", "label": "Save"}], "done": True, "reply": "Saved."})
            ),
            approval_mode="auto",
            ax_snapshot_fn=lambda: (ax_nodes, {"root_id": "w1", "app_name": "Notes"}),
            env_context_fn=lambda: "Environment: macOS | Installed apps: Notes, Safari",
            ax_press_fn=lambda ref: (pressed.append(ref) or True),
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res1 = r1.run("click Save")
        self.assertEqual(res1["status"], "succeeded")
        self.assertEqual(pressed, ["c3"])
        self.assertEqual(dispatched, [])
        self.assertIn("UNTRUSTED_SCREEN_CONTROLS", seen_prompts[0])
        self.assertIn("Installed apps: Notes, Safari", seen_prompts[0])

        # 2. ax_press_fn returns False -> falls back to clicking center coords (50, 42).
        r2 = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: (
                _shot_from_rgb(rgb) if m == "GET" else (dispatched.append(payload) or {"ok": True})
            ),
            llm_fn=lambda _msgs: json.dumps({"actions": [{"action": "click_control", "ref": "c3", "label": "Save"}], "done": True}),
            approval_mode="auto",
            ax_snapshot_fn=lambda: (ax_nodes, {"root_id": "w1", "app_name": "Notes"}),
            ax_press_fn=lambda _ref: False,
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        r2.run("click Save")
        self.assertEqual(dispatched[0]["actions"][0]["action"], "click")
        self.assertEqual(dispatched[0]["actions"][0]["target"]["point"], {"space": "desktop_px", "x": 50.0, "y": 42.0})

    def test_clarification_dry_run_guide_and_review_modes(self):
        rgb = np.full((200, 200, 3), 80, dtype=np.uint8)
        posted: list[dict] = []
        overlays: list[dict] = []
        spans: list[dict] = []

        # Clarification gate
        r_clar = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: (
                _shot_from_rgb(rgb) if m == "GET" else (posted.append(payload) or {"ok": True})
            ),
            llm_fn=lambda _m: json.dumps({"actions": [{"action": "click", "x": 500, "y": 500, "label": "button"}], "done": False}),
            on_ledger_span=spans.append,
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res_c = r_clar.run("click that button")
        self.assertTrue(res_c.get("needs_clarification"))
        self.assertEqual(posted, [])

        # Dry run mode
        r_dry = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: (
                _shot_from_rgb(rgb) if m == "GET" else (posted.append(payload) or {"ok": True})
            ),
            llm_fn=lambda _m: json.dumps({"actions": [{"action": "click", "x": 500, "y": 500, "label": "Submit"}], "done": True}),
            execution_mode="dry_run",
            on_overlay=overlays.append,
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res_d = r_dry.run("click Submit")
        self.assertTrue(res_d.get("dry_run"))
        self.assertEqual(posted, [])
        self.assertTrue(overlays[-1].get("dry_run"))

        # Guide mode
        overlays.clear()
        r_guide = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: (
                _shot_from_rgb(rgb) if m == "GET" else (posted.append(payload) or {"ok": True})
            ),
            llm_fn=lambda _m: json.dumps({
                "actions": [
                    {"action": "click", "x": 500, "y": 500, "label": "Export"},
                    {"action": "drag", "x1": 100, "y1": 100, "x2": 300, "y2": 300, "label": "Resize"},
                ],
                "done": True,
            }),
            execution_mode="guide",
            on_overlay=overlays.append,
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res_g = r_guide.run("show me how to export")
        self.assertTrue(res_g.get("guide"))
        self.assertEqual(posted, [])
        self.assertEqual(overlays[-1]["kind"], "annotate")
        self.assertEqual([it["kind"] for it in overlays[-1]["items"]], ["ring", "arrow"])

        # Review mode forces approval and includes target preview coords
        approvals: list[dict] = []
        r_ref: list[noca_direct.DirectVisionRunner] = []
        r_rev = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: (
                _shot_from_rgb(rgb) if m == "GET" else (posted.append(payload) or {"ok": True})
            ),
            llm_fn=lambda _m: json.dumps({"actions": [{"action": "click", "x": 500, "y": 500, "label": "Next"}], "done": True}),
            approval_mode="auto",
            execution_mode="review",
            on_approval_request=lambda req: (
                approvals.append(req) or threading.Timer(0.01, lambda: r_ref[0].submit_decision("approve")).start()
            ),
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        r_ref.append(r_rev)
        res_r = r_rev.run("click Next")
        self.assertEqual(res_r["status"], "succeeded")
        self.assertEqual(len(approvals), 1)
        self.assertIn("target_x", approvals[0])
        self.assertIn("target_y", approvals[0])
        self.assertEqual(approvals[0]["label"], "Next")

    def test_stale_target_abort_and_adaptive_verify_and_no_change_guard(self):
        before = np.full((200, 200, 3), 50, dtype=np.uint8)
        shifted = before.copy()
        shifted[60:140, 60:140] = 240
        png_before = _encode_png_with_filter(before)
        png_shifted = _encode_png_with_filter(shifted)

        # 1. Stale target aborts click on round 0 and replans cleanly.
        posted: list[dict] = []
        seen_prompts: list[str] = []
        seq = iter([
            json.dumps({"actions": [{"action": "click", "x": 500, "y": 500, "label": "Buy"}], "done": False}),
            json.dumps({"actions": [], "done": True, "reply": "Replanned after shift."}),
        ])
        r_stale = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: (
                _shot_from_rgb(before) if m == "GET" else (posted.append(payload) or {"ok": True})
            ),
            llm_fn=lambda msgs: (seen_prompts.append(msgs[1]["content"][0]["text"]) or next(seq)),
            approval_mode="auto",
            fresh_capture_fn=lambda: (png_shifted, None, None),
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res_s = r_stale.run("click Buy")
        self.assertEqual(res_s["status"], "succeeded")
        self.assertEqual(posted, [])  # Never clicked the shifted target!
        self.assertIn("STALE_TARGET", seen_prompts[1])

        # 2. Adaptive settle + ROI unchanged triggers RollingNoChangeGuard on repeat 2 (never leaks typed text in span).
        spans: list[dict] = []
        r_nc = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: _shot_from_rgb(before) if m == "GET" else {"ok": True},
            llm_fn=lambda _m: json.dumps({
                "actions": [
                    {"action": "click", "x": 500, "y": 500, "label": "SecretBtn"},
                    {"action": "type_text", "text": "SUPER_SECRET_PASSWORD"},
                ],
                "done": False,
            }),
            approval_mode="auto",
            fresh_capture_fn=lambda: (png_before, None, None),
            on_ledger_span=spans.append,
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res_nc = r_nc.run("submit")
        self.assertEqual(res_nc["status"], "succeeded")
        self.assertIn("no visible screen change", res_nc["conclusion"].lower())
        self.assertEqual(len(spans), 2)
        self.assertEqual(spans[0]["verdict"], "unchanged")
        self.assertNotIn("SUPER_SECRET_PASSWORD", json.dumps(spans))


class NocaZoomRefineAndWarmStartTest(unittest.TestCase):
    def test_zoom_refine_found_not_found_cache_and_right_crop(self):
        img = np.full((400, 1000, 3), 100, dtype=np.uint8)
        raw_png = _encode_png_with_filter(img)
        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(
                profile=SimpleNamespace(noca_enabled=True, noca_auto_approve=True, noca_approval_mode="auto", save=lambda: True),
                root=Path(tmp),
            )
            primary = {"id": "muse-glimmer", "base_url": "http://127.0.0.1:8095/v1", "vision": True}
            ground = {"id": "deixis-2b", "base_url": "http://127.0.0.1:8088/v1", "vision": True}
            with mgr._lock:
                mgr._model = primary
                mgr._models = [primary, ground]

            # Call _run_direct_vision_task with fake llm returning zoom_click on right side (x=900 -> desktop 450).
            replies = iter([
                json.dumps({"actions": [{"action": "zoom_click", "x": 900, "y": 500, "label": "Toggle (900, 500)"}], "done": True}),
                json.dumps({"x": 900, "y": 500}),
                json.dumps({"actions": [{"action": "zoom_click", "x": 900, "y": 500, "label": "Toggle"}], "done": True}),
                json.dumps({"actions": [{"action": "zoom_click", "x": 900, "y": 500, "label": "Missing"}], "done": True}),
                json.dumps({"not_found": True}),
            ])
            ground_calls = {"n": 0}

            def fake_llm(mdl, _msgs, **_kw):
                if mdl["id"] == "deixis-2b":
                    ground_calls["n"] += 1
                return next(replies)

            shot_dict = _shot_from_rgb(img, bounds={"x": 0, "y": 0, "width": 500, "height": 200})

            def fake_comp(m, r, payload=None, timeout=10.0):
                if r.startswith("/accessibility/windows"):
                    return {"ok": True, "data": {"roots": [{"app_name": "Notes", "title": "Scratch", "focused": True}]}}
                if m == "GET" and r.startswith("/screenshot"):
                    return shot_dict
                return {"ok": True}

            try:
                with (
                    mock.patch.object(mgr, "_computer_request", side_effect=fake_comp),
                    mock.patch.object(mgr, "_llm_chat_once", side_effect=fake_llm),
                    mock.patch.object(noca_direct, "compress_screenshot_b64", side_effect=lambda b, m: (b, m)),
                    mock.patch.object(noca_direct.DirectVisionRunner, "_default_sleep", return_value=None),
                ):
                    mgr._run_direct_vision_task("t1", "toggle switch", primary, auto_approve=True)
                    self.assertEqual(ground_calls["n"], 1)
                    # Same frame + cleaned label hits GroundingCache (no second grounding call).
                    mgr._run_direct_vision_task("t2", "toggle switch", primary, auto_approve=True)
                    self.assertEqual(ground_calls["n"], 1)
                    # Different label triggers grounding returning not_found -> still completes cleanly.
                    res3 = mgr._run_direct_vision_task("t3", "toggle missing", primary, auto_approve=True)
                    self.assertEqual(ground_calls["n"], 2)
                    self.assertEqual(res3["status"], "succeeded")
            finally:
                mgr.close()

    def test_start_task_warm_cache_and_lazy_start_services(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(
                profile=SimpleNamespace(noca_enabled=True, noca_auto_approve=True, noca_approval_mode="auto", privacy_shield=False, save=lambda: True),
                root=Path(tmp),
            )
            fake_model = {"id": "local-vl", "base_url": "http://127.0.0.1:8095/v1", "vision": True, "source": "splash"}
            with mgr._lock:
                mgr._models = [fake_model]
                mgr._model = fake_model
                mgr._services = {
                    "terminal_ready": False,
                    "browser_ready": False,
                    "computer_up": True,
                    "computer_ready": True,
                    "missing_components": [],
                }
                mgr._last_refresh = time.monotonic()

            with (
                mock.patch.object(noca.NocaManager, "installed", new_callable=mock.PropertyMock, return_value=True),
                mock.patch.object(noca, "discover_models", side_effect=AssertionError("should reuse cached models")),
                mock.patch.object(mgr, "_probe_services", side_effect=AssertionError("should reuse cached services")),
                mock.patch.object(mgr, "start_services", side_effect=AssertionError("should defer start_services for direct vision")),
                mock.patch.object(mgr, "_run_direct_vision_task", return_value={"status": "succeeded", "conclusion": "All set.", "used_requests": 1}),
            ):
                mgr.start_task("click the button", auto_approve=False)
                self.assertTrue(_wait(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"))
                self.assertEqual(mgr.snapshot()["task"]["conclusion"], "All set.")


if __name__ == "__main__":
    unittest.main()
