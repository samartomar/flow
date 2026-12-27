"""Tests for P0/P1/P2 NOCA reliability, anti-looping, native AX ops, FrameGate, and TTS echo."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zlib
import struct

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow import noca, noca_direct, noca_native, noca_verify  # noqa: E402


def _make_tiny_png(w: int = 32, h: int = 32, rgb: tuple[int, int, int] = (40, 80, 120)) -> bytes:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw = bytearray()
    row = bytes(rgb) * w
    for _ in range(h):
        raw.append(0)
        raw.extend(row)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")


def _make_fake_native_ax_daemon(tmp_dir: Path) -> Path:
    script = tmp_dir / "fake_native_ax.py"
    script.write_text(
        """import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    obj = json.loads(line)
    rid = obj.get("id")
    cmd = obj.get("cmd")
    if cmd == "health":
        resp = {"ok": True, "id": rid, "screen_access": True, "ax_trusted": True, "post_access": True}
    elif cmd == "ax_windows":
        resp = {
            "ok": True, "id": rid,
            "roots": [{"root_id": "win-10", "app_name": "Notes", "title": "Notes", "focused": True, "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}],
            "front_window": {"root_id": "win-10", "app_name": "Notes", "title": "Notes"},
        }
    elif cmd == "ax_snapshot":
        resp = {
            "ok": True, "id": rid, "state_id": "swift-ax-99",
            "outline": [
                {"ref": "c1", "role": "AXTextArea", "name": "Note body", "value": "Hello I love you.", "focused": True, "enabled": True, "bounds": {"x": 100, "y": 100, "width": 400, "height": 300}},
                {"ref": "c2", "role": "AXButton", "name": "Done", "enabled": True, "bounds": {"x": 520, "y": 40, "width": 60, "height": 30}},
            ],
            "front_window": {"root_id": "win-10", "app_name": "Notes"},
        }
    elif cmd == "actions":
        resp = {
            "ok": True, "id": rid,
            "results": [{"action": a.get("action"), "dispatched": True} for a in obj.get("actions", [])],
        }
    elif cmd == "quit":
        print(json.dumps({"ok": True, "id": rid}), flush=True)
        break
    else:
        resp = {"ok": False, "id": rid, "error": cmd}
    print(json.dumps(resp), flush=True)
""",
        encoding="utf-8",
    )
    return script


class NativeEnvelopeAndFastAxTests(unittest.TestCase):
    def test_snapshot_envelope_includes_state_header_and_fast_ax_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = noca_native.NativeMacController(command=[sys.executable, str(_make_fake_native_ax_daemon(Path(tmp)))])
            try:
                snap = ctrl.request("POST", "/accessibility/snapshot", payload={"scope": {"root_id": "win-10"}})
                self.assertTrue(snap["ok"])
                self.assertEqual(snap["data"]["outline"][0]["ref"], "c1")
                self.assertEqual(snap["data"]["state"]["header"]["state_id"], "swift-ax-99")
                self.assertEqual(snap["data"]["state"]["outline"][0]["ref"], "c1")

                act = ctrl.request("POST", "/actions", payload={"actions": [{"action": "select_text", "target": {"ref": "c1"}, "text": "I love you"}]})
                self.assertTrue(act["ok"])
                self.assertTrue(act["results"][0]["dispatched"])
                self.assertTrue(act["data"]["results"][0]["dispatched"])

                mgr = noca.NocaManager(root=Path(tmp) / "noca", native_ctrl=ctrl)
                mgr._llm_chat_once = lambda *a, **kw: json.dumps({
                    "can_do": True,
                    "done": True,
                    "summary": "Selected 'I love you'.",
                    "actions": [{"action": "select_text", "target": {"ref": "1"}, "text": "I love you"}],
                })
                res = mgr._try_fast_ax_task(
                    "t-sel",
                    "Highlight I love you in Notes",
                    {"id": "local-30b", "base_url": "http://127.0.0.1:18870/v1"},
                    {"computer_ready": False},
                    use_native=True,
                )
                self.assertIsNotNone(res)
                self.assertIn("I love you", res)
            finally:
                ctrl.close()

    def test_desktop_request_prefers_native_when_injected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = noca_native.NativeMacController(command=[sys.executable, str(_make_fake_native_ax_daemon(Path(tmp)))])
            try:
                mgr = noca.NocaManager(root=Path(tmp) / "noca", native_ctrl=ctrl)
                wins = mgr._desktop_request("GET", "/accessibility/windows?limit=5", timeout=1.0)
                self.assertTrue(wins["ok"])
                self.assertEqual(wins["data"]["roots"][0]["provider"], "macos_ax")
            finally:
                ctrl.close()


class ActionLoopGuardAndFrameGateTests(unittest.TestCase):
    def test_consecutive_repeat_warns_then_stops_even_when_confirmed(self):
        g = noca_verify.ActionLoopGuard()
        drag_a = [{"action": "drag", "x1": 200, "y1": 300, "x2": 320, "y2": 300, "label": "note"}]
        drag_a_jitter = [{"action": "drag", "x1": 205, "y1": 302, "x2": 325, "y2": 304, "label": "note"}]

        dec, _ = g.check_before_execute(drag_a)
        self.assertEqual(dec, "ok")
        self.assertEqual(g.record_executed(drag_a, verdict="confirmed"), "ok")

        dec, reason = g.check_before_execute(drag_a_jitter)
        self.assertEqual(dec, "warn")
        self.assertEqual(reason, "consecutive_repeat")
        g.record_warned(drag_a_jitter)

        dec, reason = g.check_before_execute(drag_a)
        self.assertEqual(dec, "stop")
        self.assertEqual(reason, "consecutive_repeat")

    def test_abab_oscillation_warns_then_stops(self):
        g = noca_verify.ActionLoopGuard()
        act_a = [{"action": "click", "x": 100, "y": 100, "label": "a"}]
        act_b = [{"action": "click", "x": 400, "y": 400, "label": "b"}]

        self.assertEqual(g.check_before_execute(act_a)[0], "ok")
        g.record_executed(act_a, verdict="confirmed")
        self.assertEqual(g.check_before_execute(act_b)[0], "ok")
        g.record_executed(act_b, verdict="confirmed")

        dec, reason = g.check_before_execute(act_a)
        self.assertEqual(dec, "warn")
        self.assertEqual(reason, "oscillation_aba")
        g.record_executed(act_a, verdict="confirmed")

        dec, reason = g.check_before_execute(act_b)
        self.assertEqual(dec, "stop")
        self.assertEqual(reason, "oscillation_abab")

    def test_reopen_url_cooldown_blocks_looping_tabs(self):
        now = [100.0]
        g = noca_verify.ActionLoopGuard(clock_fn=lambda: now[0], reopen_cooldown_sec=30.0)
        open_act = [{"action": "open_url", "url": "https://example.com", "browser": "Google Chrome"}]
        self.assertEqual(g.check_before_execute(open_act)[0], "ok")
        g.record_executed(open_act, verdict="confirmed")
        now[0] = 105.0
        self.assertEqual(g.check_before_execute(open_act)[0], "warn")
        now[0] = 110.0
        self.assertEqual(g.check_before_execute(open_act)[0], "stop")

    def test_still_pointer_limit_stops_after_three_unchanged_turns(self):
        g = noca_verify.ActionLoopGuard(still_limit=3)
        for i in range(2):
            act = [{"action": "click", "x": 100 + i * 200, "y": 200, "label": f"t{i}"}]
            self.assertEqual(g.record_executed(act, verdict="unchanged"), "ok")
        act3 = [{"action": "click", "x": 700, "y": 500, "label": "t2"}]
        self.assertEqual(g.record_executed(act3, verdict="unchanged"), "stop")

    def test_verify_frame_gate_ignores_caret_flicker(self):
        res = noca_verify.verify_frame_gate(
            {"has_baseline": True, "caret_only": True, "changed_rects": [], "changed_area_ratio": 0.0},
            (100.0, 100.0, 160.0, 160.0),
            before_win={"window_id": 1},
            after_win={"window_id": 1},
        )
        self.assertEqual(res["verdict"], "unchanged")
        self.assertEqual(res["reason"], "caret_flicker_only")

        res_ok = noca_verify.verify_frame_gate(
            {"has_baseline": True, "caret_only": False, "changed_rects": [[120, 120, 80, 20]], "changed_area_ratio": 0.001},
            (100.0, 100.0, 160.0, 160.0),
            before_win={"window_id": 1},
            after_win={"window_id": 1},
        )
        self.assertEqual(res_ok["verdict"], "confirmed")
        self.assertEqual(res_ok["reason"], "roi_changed")


class DirectVisionReliabilityV2Tests(unittest.TestCase):
    def _shot(self, png_bytes: bytes, luma_val: int = 100):
        luma_b64 = base64.b64encode(bytes([luma_val] * (64 * 36))).decode("ascii")
        return {
            "ok": True,
            "data": {
                "state": {
                    "header": {"state_id": "s1"},
                    "geometry": {
                        "capture_bounds_desktop_px": {"x": 0, "y": 0, "width": 1000, "height": 1000},
                        "image_width_px": 32,
                        "image_height_px": 32,
                        "display_scale": 0.032,
                    },
                    "image": {"base64": base64.b64encode(png_bytes).decode("ascii"), "media_type": "image/png"},
                    "luma": {"base64": luma_b64, "width": 64, "height": 36},
                    "front_window": {"window_id": 1, "app_name": "Notes", "title": "Notes"},
                }
            },
        }

    def test_rolling_window_past_round_6_and_strategy_switch_on_repeat(self):
        png = _make_tiny_png()
        seen_msgs: list[list[dict]] = []
        spans: list[dict] = []
        turn = [0]

        def fake_llm(msgs):
            seen_msgs.append(msgs)
            turn[0] += 1
            t = turn[0]
            if t <= 8:
                distinct_keys = ("a", "b", "c", "d", "e", "f", "g", "h")
                return json.dumps({
                    "thought": f"step {t}",
                    "actions": [{"action": "key_press", "key": distinct_keys[t - 1]}],
                    "done": False,
                })
            # Repeat same action on turns 9 and 10 -> warn on 10, stop on 11
            return json.dumps({
                "thought": "stuck drag",
                "actions": [{"action": "drag", "x1": 100, "y1": 200, "x2": 300, "y2": 200, "label": "note"}],
                "done": False,
            })

        def fake_comp(method, route, payload=None, timeout=10.0):
            if route.startswith("/screenshot"):
                return self._shot(png, luma_val=100)
            return {"ok": True, "data": {"results": [{"dispatched": True}]}}

        luma_counter = [0]

        def fake_luma_poll():
            luma_counter[0] += 1
            # Simulate pixel flicker every time so luma says "confirmed"
            val = 140 if luma_counter[0] % 2 else 100
            return bytes([val] * (64 * 36)), 64, 36, {"window_id": 1, "app_name": "Notes"}

        runner = noca_direct.DirectVisionRunner(
            computer_fn=fake_comp,
            llm_fn=fake_llm,
            luma_poll_fn=fake_luma_poll,
            sleep_fn=lambda _s: None,
            on_ledger_span=spans.append,
            max_rounds=12,
        )
        res = runner.run("Highlight text", prior_ledger=["Step 1 completed in Fast AX"])
        self.assertEqual(res["status"], "succeeded")
        self.assertIn("Stopped repeating", res["conclusion"])
        # Verify prior_ledger showed up on turn 1
        self.assertIn("Step 1 completed in Fast AX", str(seen_msgs[0][-1]))
        # Verify rolling window on round 8 still contains recent turns (not frozen at round 6)
        round8_text = json.dumps(seen_msgs[7])
        self.assertIn("Key", round8_text)
        # Verify warn and stop spans were logged with redacted action traces
        verdicts = [s["verdict"] for s in spans]
        self.assertIn("loop_warn", verdicts)
        self.assertIn("loop_guard", verdicts)
        self.assertTrue(any(s.get("actions") for s in spans))

    def test_select_text_translation_and_inspect_crop_and_caret_only(self):
        png = _make_tiny_png()
        recorded_actions: list[dict] = []
        seen_image_counts: list[int] = []
        spans: list[dict] = []
        step = [0]

        def fake_llm(msgs):
            imgs = [p for p in msgs[-1]["content"] if isinstance(p, dict) and p.get("type") == "image_url"]
            seen_image_counts.append(len(imgs))
            step[0] += 1
            if step[0] == 1:
                return json.dumps({
                    "actions": [{"action": "inspect", "x": 100, "y": 100, "w": 400, "h": 400, "label": "note"}],
                    "done": False,
                })
            if step[0] == 2:
                return json.dumps({
                    "actions": [{"action": "select_text", "text": "I love you"}],
                    "done": False,
                })
            return json.dumps({"actions": [], "done": True, "reply": "Selected."})

        def fake_comp(method, route, payload=None, timeout=10.0):
            if route.startswith("/screenshot"):
                return self._shot(png)
            recorded_actions.extend((payload or {}).get("actions") or [])
            return {"ok": True, "data": {"results": [{"dispatched": True}]}}

        def fake_luma_caret():
            return (
                bytes([100] * (64 * 36)),
                64,
                36,
                {"window_id": 1, "app_name": "Notes"},
                {"has_baseline": True, "caret_only": True, "changed_rects": [], "changed_area_ratio": 0.0},
            )

        runner = noca_direct.DirectVisionRunner(
            computer_fn=fake_comp,
            llm_fn=fake_llm,
            luma_poll_fn=fake_luma_caret,
            sleep_fn=lambda _s: None,
            on_ledger_span=spans.append,
        )
        res = runner.run("Highlight I love you")
        self.assertEqual(res["status"], "succeeded")
        # Round 2 received BOTH the full frame AND the zoomed inspect crop!
        self.assertEqual(seen_image_counts[0], 1)
        self.assertEqual(seen_image_counts[1], 2)
        # select_text translated to controller action
        self.assertEqual(recorded_actions[0]["action"], "select_text")
        self.assertEqual(recorded_actions[0]["text"], "I love you")
        # caret_only FrameGate produced unchanged instead of false confirmed
        self.assertIn("unchanged", [s["verdict"] for s in spans])
        self.assertTrue(any(s.get("verdict_reason") == "caret_flicker_only" for s in spans))


class TranscriptEchoAndSpokenTests(unittest.TestCase):
    def test_split_utterance_echo_dropped_and_stop_preserved(self):
        tracker = noca.TranscriptEchoTracker()
        tracker.note(
            "Calculator shows 4,522 × 5,600 = 25,323,200 (displayed as 25,323,200×5,600 with result 141,809,920,000 from the prior entry).",
            100.0,
        )
        self.assertTrue(tracker.is_echo("Calculator shows 4,522 times 5,600 equals 2 crore 53 lakh 23,200.", 104.0))
        self.assertTrue(tracker.is_echo("With result 14,180 crore 99 lakh 20,000 from the prior entry.", 121.0))
        self.assertFalse(tracker.is_echo("stop", 105.0))
        self.assertFalse(tracker.is_echo("Open Safari and check email", 106.0))

    def test_format_spoken_feedback_strips_long_parenthetical(self):
        msg = "Calculator shows 25,323,200 (displayed as 25,323,200×5,600 with result 141,809,920,000 from the prior entry)."
        spoken = noca.format_spoken_feedback("result", msg)
        self.assertNotIn("displayed as", spoken)
        self.assertLessEqual(len(spoken), 120)

    def test_zero_network_imports_invariant(self):
        for rel in ("flow/noca_direct.py", "flow/noca_verify.py", "flow/noca_native.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            for mod in ("urllib", "http.client", "socket"):
                self.assertNotIn(f"import {mod}", src, f"{rel} imports {mod}")
                self.assertNotIn(f"from {mod}", src, f"{rel} imports from {mod}")

    def test_resolve_fast_verifier_never_reuses_primary_port(self):
        primary = {"id": "Muse-Glimmer-1.5-30B", "base_url": "http://127.0.0.1:18870/v1"}
        same_port = {"id": "spark-x2.6-4b", "base_url": "http://127.0.0.1:18870/v1"}
        other_port = {"id": "qwen2.5-3b", "base_url": "http://127.0.0.1:11434/v1"}
        self.assertIsNone(noca.resolve_fast_verifier_model(primary, [primary, same_port]))
        self.assertEqual(noca.resolve_fast_verifier_model(primary, [primary, same_port, other_port])["id"], "qwen2.5-3b")


class LiveRunFeedbackFixesTests(unittest.TestCase):
    def test_fast_ax_incomplete_round_hands_off_instead_of_succeeding(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = noca_native.NativeMacController(command=[sys.executable, str(_make_fake_native_ax_daemon(Path(tmp)))])
            try:
                mgr = noca.NocaManager(root=Path(tmp) / "noca", native_ctrl=ctrl)
                replies = iter([
                    json.dumps({
                        "can_do": True,
                        "done": False,
                        "summary": "Opened Add Event popover.",
                        "actions": [{"action": "press", "target": {"ref": "2"}}],
                    }),
                    json.dumps({"can_do": False, "done": True, "summary": "", "actions": []}),
                ])
                mgr._llm_chat_once = lambda *a, **kw: next(replies)
                res = mgr._try_fast_ax_task(
                    "t-handoff",
                    "Create event in Calendar",
                    {"id": "local-30b", "base_url": "http://127.0.0.1:18870/v1"},
                    {"computer_ready": False},
                    use_native=True,
                )
                self.assertIsNone(res)
                self.assertEqual(mgr._fast_ax_handoff.get("t-handoff"), ["Opened Add Event popover."])
            finally:
                ctrl.close()

    def test_visual_correction_phrases_skip_fast_ax_and_double_click_allowed(self):
        self.assertFalse(noca.should_try_fast_ax("I don't see it."))
        self.assertFalse(noca.should_try_fast_ax("In the middle of it, not at the end of it."))
        self.assertFalse(noca.should_try_fast_ax("Nothing happened"))
        self.assertTrue(noca.should_try_fast_ax("Click Done in Notes"))

        ref_map = {"1": {"real_ref": "c1", "role": "AXButton", "name": "test"}}
        parsed = noca.parse_fast_ax_plan_full(
            json.dumps({
                "can_do": True,
                "done": True,
                "summary": "Double-clicked test event.",
                "actions": [{"action": "double_click", "target": {"ref": "1"}}],
            }),
            ref_map,
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0][0]["action"], "double_click")

    def test_coalesce_modifier_key_presses_and_drop_dangling_modifiers(self):
        parsed = noca_direct.parse_direct_response(json.dumps({
            "actions": [
                {"action": "key_press", "key": "command"},
                {"action": "key_press", "key": "a"},
                {"action": "key_press", "key": "command"},
                {"action": "key_press", "key": "shift"},
                {"action": "key_press", "key": "z"},
                {"action": "key_press", "key": "command"},
            ],
            "done": False,
        }))
        self.assertEqual(
            parsed["actions"],
            [
                {"action": "hotkey", "keys": ["command", "a"]},
                {"action": "hotkey", "keys": ["command", "shift", "z"]},
            ],
        )

    def test_round_action_trace_logs_hotkey_keys(self):
        png = _make_tiny_png()
        spans: list[dict] = []
        step = [0]

        def fake_llm(_msgs):
            step[0] += 1
            if step[0] == 1:
                return json.dumps({
                    "actions": [{"action": "hotkey", "keys": ["command", "a"]}],
                    "done": False,
                })
            return json.dumps({"actions": [], "done": True, "reply": "Done."})

        def fake_comp(method, route, payload=None, timeout=10.0):
            if route.startswith("/screenshot"):
                return {
                    "ok": True,
                    "data": {
                        "state": {
                            "header": {"state_id": "s1"},
                            "geometry": {"capture_bounds_desktop_px": {"x": 0, "y": 0, "width": 1000, "height": 1000}, "image_width_px": 32, "image_height_px": 32, "display_scale": 0.032},
                            "image": {"base64": base64.b64encode(png).decode("ascii"), "media_type": "image/png"},
                        }
                    },
                }
            return {"ok": True, "data": {"results": [{"dispatched": True}]}}

        runner = noca_direct.DirectVisionRunner(
            computer_fn=fake_comp,
            llm_fn=fake_llm,
            sleep_fn=lambda _s: None,
            on_ledger_span=spans.append,
        )
        runner.run("Select all")
        self.assertIn("hotkey:command+a", spans[0]["actions"])

    def test_action_fingerprint_collapses_arrow_key_runs(self):
        batch1 = [
            {"action": "click_control", "ref": "c1", "label": "note"},
            {"action": "key_press", "key": "up"},
            {"action": "key_press", "key": "up"},
            {"action": "key_press", "key": "return"},
        ]
        batch2 = [
            {"action": "click_control", "ref": "c1", "label": "note"},
            {"action": "key_press", "key": "up"},
            {"action": "key_press", "key": "up"},
            {"action": "key_press", "key": "up"},
            {"action": "key_press", "key": "up"},
            {"action": "key_press", "key": "return"},
        ]
        self.assertEqual(noca_verify.action_fingerprint(batch1), noca_verify.action_fingerprint(batch2))
        g = noca_verify.ActionLoopGuard()
        self.assertEqual(g.check_before_execute(batch1)[0], "ok")
        g.record_executed(batch1, verdict="confirmed")
        self.assertEqual(g.check_before_execute(batch2)[0], "warn")

    def test_hud_swift_top_right_default_and_full_surface_drag(self):
        hud_src = (ROOT / "native" / "flow_noca_hud.swift").read_text(encoding="utf-8")
        self.assertIn("visible.maxX - guideWidth - 16.0", hud_src)
        self.assertIn("userAnchor", hud_src)
        self.assertIn("flow.noca.hud.anchor", hud_src)
        self.assertIn("isDraggingHUDProvider", hud_src)
        self.assertIn("case .leftMouseDragged:", hud_src)
        self.assertIn("isInteractiveButton(at:", hud_src)

    def test_echo_filter_never_drops_opposite_verb_or_expired_short_replies(self):
        self.assertFalse(noca.is_tts_echo("Close FaceTime.", "Opened FaceTime.", 0.0))
        self.assertTrue(noca.is_tts_echo("Open calculator.", "Opened Calculator.", 0.5))

        tracker = noca.TranscriptEchoTracker()
        tracker.note("Opened FaceTime.", 100.0)
        self.assertFalse(tracker.is_echo("Close FaceTime.", 103.0))

        tracker.note("Closed FaceTime window.", 110.0)
        self.assertFalse(tracker.is_echo("Close. Close calculator.", 114.0))

        tracker.note("Closed Calculator window.", 120.0)
        self.assertTrue(tracker.is_echo("Closed calculator window.", 122.0))
        # Short 3-word reply expires (~5.5s), so a real retry 9s later goes through.
        self.assertFalse(tracker.is_echo("Close calculator window.", 129.0))

    def test_match_instant_close_app_dynamic(self):
        from unittest import mock

        with mock.patch.object(noca, "resolve_macos_app", side_effect=lambda name, search_dirs=None: {"facetime": "FaceTime", "calculator": "Calculator"}.get(name.strip().lower())):
            self.assertEqual(
                noca.match_instant_command("Close FaceTime."),
                {"kind": "close_app", "app": "FaceTime", "window_only": False},
            )
            self.assertEqual(
                noca.match_instant_command("Quit Calculator"),
                {"kind": "close_app", "app": "Calculator", "window_only": False},
            )
            self.assertEqual(
                noca.match_instant_command("Close Calculator window."),
                {"kind": "close_app", "app": "Calculator", "window_only": True},
            )
            self.assertIsNone(noca.match_fast_app_close("Close tab"))

    def test_fast_ax_activates_unfocused_app_and_logs_actions(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "fake_unfocused.py"
            script.write_text(
                """import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    obj = json.loads(line)
    rid = obj.get("id")
    cmd = obj.get("cmd")
    if cmd == "ax_windows":
        resp = {
            "ok": True, "id": rid,
            "roots": [{"root_id": "win-20", "app_name": "FaceTime", "title": "FaceTime", "focused": False, "bounds": {"x": 0, "y": 0, "width": 600, "height": 400}}],
            "front_window": {"root_id": "win-99", "app_name": "Other"},
        }
    elif cmd == "ax_snapshot":
        resp = {
            "ok": True, "id": rid, "state_id": "ax-ft-1",
            "outline": [{"ref": "c1", "role": "AXButton", "name": "Close", "enabled": True}],
            "front_window": {"root_id": "win-20", "app_name": "FaceTime"},
        }
    elif cmd == "actions":
        resp = {"ok": True, "id": rid, "results": [{"action": a.get("action"), "dispatched": True} for a in obj.get("actions", [])]}
    elif cmd == "quit":
        print(json.dumps({"ok": True, "id": rid}), flush=True)
        break
    else:
        resp = {"ok": False, "id": rid, "error": cmd}
    print(json.dumps(resp), flush=True)
""",
                encoding="utf-8",
            )
            ctrl = noca_native.NativeMacController(command=[sys.executable, str(script)])
            try:
                mgr = noca.NocaManager(root=Path(tmp) / "noca", native_ctrl=ctrl)
                mgr._llm_chat_once = lambda *a, **kw: json.dumps({
                    "can_do": True,
                    "done": True,
                    "summary": "Closed FaceTime window.",
                    "actions": [{"action": "hotkey", "target": {"focused": True}, "keys": ["command", "w"]}],
                })
                with mock.patch.object(mgr, "_activate_app_macos") as act_mock:
                    res = mgr._try_fast_ax_task(
                        "t-ft",
                        "Close FaceTime window",
                        {"id": "local-30b", "base_url": "http://127.0.0.1:18870/v1"},
                        {"computer_ready": False},
                        use_native=True,
                    )
                self.assertEqual(res, "Closed FaceTime window.")
                if sys.platform == "darwin":
                    act_mock.assert_called_once_with("FaceTime")
                entries = mgr._ledger.read_recent(limit=5)
                self.assertTrue(any(e.get("task_id") == "t-ft" and e.get("actions") == ["hotkey:command+w"] for e in entries))
            finally:
                ctrl.close()


if __name__ == "__main__":
    unittest.main()
