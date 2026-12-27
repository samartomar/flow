"""Tests for zero-hardcoding multi-step Text-Only AX, macText typing, KV-cache Vision, Guide prompt, and TTS echo shield."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error

import numpy as np

from flow import noca, noca_direct, noca_verify, turn_policy

ROOT = Path(__file__).resolve().parent.parent


class MultiStepFastAxTest(unittest.TestCase):
    def test_parse_fast_ax_plan_full_supports_done_and_wait(self) -> None:
        ref_map = {"1": {"real_ref": "el-1", "name": "Appearance", "role": "button"}}
        raw = json.dumps({
            "can_do": True,
            "done": False,
            "summary": "Opened Appearance",
            "actions": [
                {"action": "press", "target": {"ref": "1"}},
                {"action": "wait", "ms": 250},
            ],
        })
        parsed = noca.parse_fast_ax_plan_full(raw, ref_map)
        self.assertIsNotNone(parsed)
        actions, summary, done = parsed
        self.assertFalse(done)
        self.assertEqual(summary, "Opened Appearance")
        self.assertEqual(actions[0]["target"]["ref"], "el-1")
        self.assertEqual(actions[1], {"action": "wait", "ms": 250})

    def test_multi_step_fast_ax_runs_two_rounds_with_thinking_off_and_logs_ledger(self) -> None:
        llm_calls: list[dict] = []
        action_calls: list[list[dict]] = []
        ledger_rows: list[dict] = []
        snap_count = [0]

        class _FakeNative:
            def available(self) -> bool:
                return True

            def request(self, method: str, route: str, payload=None, timeout=5.0):
                if route.startswith("/accessibility/windows"):
                    return {"ok": True, "data": {"roots": [{"root_id": "w1", "app_name": "System Settings", "title": "General", "focused": True, "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}]}}
                if route.startswith("/accessibility/snapshot"):
                    snap_count[0] += 1
                    if snap_count[0] == 1:
                        return {"ok": True, "data": {"state": {"header": {"state_id": "ax1"}, "outline": [{"ref": "r1", "role": "button", "name": "Appearance", "actions": ["press"], "bounds": {"x": 10, "y": 10, "width": 100, "height": 30}}]}}}
                    return {"ok": True, "data": {"state": {"header": {"state_id": "ax2"}, "outline": [{"ref": "r2", "role": "button", "name": "Dark", "actions": ["press"], "bounds": {"x": 200, "y": 80, "width": 80, "height": 30}}]}}}
                if route.startswith("/actions"):
                    acts = list((payload or {}).get("actions") or [])
                    action_calls.append(acts)
                    return {"ok": True, "data": {"results": [{"dispatched": True} for _ in acts]}}
                return {"ok": False}

            def release_modifiers(self) -> bool:
                return True

            def close(self) -> None:
                pass

        def _fake_llm(model, msgs, *, timeout=30.0, disable_thinking=False):
            llm_calls.append({"msgs": msgs, "disable_thinking": disable_thinking})
            if len(llm_calls) == 1:
                return json.dumps({
                    "can_do": True,
                    "done": False,
                    "summary": "Opened Appearance",
                    "actions": [{"action": "press", "target": {"ref": "1"}}],
                })
            return json.dumps({
                "can_do": True,
                "done": True,
                "summary": "Switched to Dark Mode.",
                "actions": [{"action": "press", "target": {"ref": "1"}}],
            })

        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(native_ctrl=_FakeNative(), root=Path(tmp))
            try:
                with (
                    mock.patch.object(sys, "platform", "darwin"),
                    mock.patch.object(mgr, "_llm_chat_once", side_effect=_fake_llm),
                    mock.patch.object(mgr._ledger, "record", side_effect=ledger_rows.append),
                ):
                    res = mgr._try_fast_ax_task(
                        "t-ax",
                        "Turn on Dark Mode",
                        {"id": "m1", "base_url": "http://127.0.0.1:18870/v1"},
                        {"computer_ready": False},
                        use_native=True,
                    )
            finally:
                mgr.close()
        self.assertEqual(res, "Switched to Dark Mode.")
        self.assertEqual(len(llm_calls), 2)
        self.assertTrue(all(c["disable_thinking"] for c in llm_calls))
        self.assertEqual(action_calls[0][0]["target"]["ref"], "r1")
        self.assertEqual(action_calls[1][0]["target"]["ref"], "r2")
        self.assertEqual(len(ledger_rows), 2)
        self.assertEqual(ledger_rows[0]["lane"], "fast_ax")
        self.assertEqual(ledger_rows[1]["verdict"], "done")

    def test_fast_ax_runs_before_direct_and_falls_through_on_none(self) -> None:
        order: list[str] = []
        done = threading.Event()

        class _FakeNative:
            def available(self) -> bool:
                return True

            def can_capture(self) -> bool:
                return True

            def can_act(self) -> bool:
                return True

            def request(self, *_a, **_kw):
                return {"ok": True, "data": {"roots": []}}

            def release_modifiers(self) -> bool:
                return True

            def close(self) -> None:
                pass

        with mock.patch.object(sys, "platform", "darwin"), tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(native_ctrl=_FakeNative(), root=Path(tmp))
            try:
                with (
                    mock.patch.object(noca, "discover_models", return_value=[{"id": "m1", "base_url": "http://127.0.0.1:18870/v1", "vision": True}]),
                    mock.patch.object(mgr, "_probe_services", return_value={"computer_ready": False, "terminal_ready": False, "browser_ready": False}),
                    mock.patch.object(noca.NocaManager, "privacy_shield", new_callable=mock.PropertyMock, return_value=False),
                    mock.patch.object(mgr, "_try_fast_ax_task", side_effect=lambda *a, **kw: (order.append("fast_ax"), None)[1]),
                    mock.patch.object(mgr, "_run_direct_vision_task", side_effect=lambda *a, **kw: (order.append("direct"), done.set(), {"status": "succeeded", "conclusion": "ok", "used_requests": 1})[2]),
                ):
                    mgr.start_task("find the blue square on screen", auto_approve=True)
                    self.assertTrue(done.wait(timeout=2.0))
            finally:
                mgr.close()
        self.assertEqual(order, ["fast_ax", "direct"])

    def test_guide_mode_skips_fast_ax(self) -> None:
        fast_ax_called = threading.Event()
        direct_called = threading.Event()

        class _FakeNative:
            def available(self) -> bool:
                return True

            def can_capture(self) -> bool:
                return True

            def can_act(self) -> bool:
                return True

            def release_modifiers(self) -> bool:
                return True

            def close(self) -> None:
                pass

        with mock.patch.object(sys, "platform", "darwin"), tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(native_ctrl=_FakeNative(), root=Path(tmp))
            try:
                with (
                    mock.patch.object(noca, "discover_models", return_value=[{"id": "m1", "base_url": "http://127.0.0.1:18870/v1", "vision": True}]),
                    mock.patch.object(mgr, "_probe_services", return_value={"computer_ready": False, "terminal_ready": False, "browser_ready": False}),
                    mock.patch.object(noca.NocaManager, "privacy_shield", new_callable=mock.PropertyMock, return_value=False),
                    mock.patch.object(mgr, "_try_fast_ax_task", side_effect=lambda *a, **kw: (fast_ax_called.set(), None)[1]),
                    mock.patch.object(mgr, "_run_direct_vision_task", side_effect=lambda *a, **kw: (direct_called.set(), {"status": "succeeded", "conclusion": "ok", "used_requests": 1})[1]),
                ):
                    mgr.start_task("walk me through turning on dark mode", auto_approve=True)
                    self.assertTrue(direct_called.wait(timeout=2.0))
                    self.assertFalse(fast_ax_called.is_set())
            finally:
                mgr.close()


class DirectVisionSpeedAndGuideTest(unittest.TestCase):
    def test_prefix_stable_kv_cache_keeps_single_live_image_and_frozen_prefix(self) -> None:
        seen_msgs: list[list[dict]] = []

        def _computer(method: str, route: str, payload=None, timeout=5.0):
            if method == "GET":
                return {
                    "ok": True,
                    "data": {
                        "state": {
                            "header": {"state_id": "s1"},
                            "geometry": {"image_width_px": 896, "image_height_px": 588, "display_scale": 1.0},
                            "image": {"base64": "YWJj", "media_type": "image/jpeg"},
                            "front_window": {"app_name": "Notes", "title": "Draft"},
                        }
                    },
                }
            return {"ok": True, "data": {"results": [{"dispatched": True}]}}

        def _llm(msgs: list[dict]) -> str:
            seen_msgs.append(list(msgs))
            if len(seen_msgs) == 1:
                return json.dumps({"actions": [{"action": "type_text", "text": "hello"}], "done": False})
            return json.dumps({"actions": [], "done": True, "reply": "Typed."})

        runner = noca_direct.DirectVisionRunner(
            computer_fn=_computer,
            llm_fn=_llm,
            approval_mode="auto",
            sleep_fn=lambda _s: None,
        )
        res = runner.run("write hello in Notes")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(len(seen_msgs), 2)
        # First message (system) and committed Round 1 text prefix must stay byte-identical;
        # Round 1's old image must NOT be retained in committed history!
        self.assertEqual(seen_msgs[0][0], seen_msgs[1][0])
        self.assertEqual(seen_msgs[0][1]["content"][0], seen_msgs[1][1]["content"][0])
        self.assertEqual(len(seen_msgs[1][1]["content"]), 1)
        # Only ONE image_url attached across the entire Round 2 message list (on the tail message).
        img_count = sum(
            1
            for m in seen_msgs[1]
            if isinstance(m.get("content"), list)
            and any(p.get("type") == "image_url" for p in m["content"] if isinstance(p, dict))
        )
        self.assertEqual(img_count, 1)

    def test_guide_mode_uses_guide_system_prompt_and_injects_active_window(self) -> None:
        seen_messages: list[list[dict]] = []

        def _computer(method: str, route: str, payload=None, timeout=5.0):
            return {
                "ok": True,
                "data": {
                    "state": {
                        "header": {"state_id": "s1"},
                        "geometry": {"image_width_px": 1000, "image_height_px": 1000, "display_scale": 1.0},
                        "image": {"base64": "YWJj", "media_type": "image/jpeg"},
                        "front_window": {"app_name": "System Settings", "title": "Appearance"},
                    }
                },
            }

        def _llm(msgs: list[dict]) -> str:
            seen_messages.append(msgs)
            return json.dumps({
                "thought": "point to dark mode",
                "actions": [{"action": "click", "x": 600, "y": 250, "label": "Dark"}],
                "done": True,
                "reply": "Click Dark at the top right.",
            })

        cues: list[dict] = []
        runner = noca_direct.DirectVisionRunner(
            computer_fn=_computer,
            llm_fn=_llm,
            execution_mode="guide",
            on_overlay=cues.append,
        )
        res = runner.run("walk me through turning on dark mode")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(seen_messages[0][0]["content"], noca_direct.GUIDE_SYSTEM_PROMPT)
        tail_text = seen_messages[0][-1]["content"][0]["text"]
        self.assertIn("Active window: System Settings — Appearance", tail_text)
        self.assertTrue(any(c.get("kind") == "annotate" for c in cues))

    def test_luma_poll_fast_settle_avoids_jpeg_decode(self) -> None:
        g0 = np.zeros((36, 64), dtype=np.uint8)
        g1 = np.full((36, 64), 40, dtype=np.uint8)
        luma0_b64 = base64.b64encode(g0.tobytes()).decode("ascii")
        poll_calls = [0]
        round_num = [0]
        spans: list[dict] = []

        def _computer(method: str, route: str, payload=None, timeout=5.0):
            if method == "GET":
                round_num[0] += 1
                return {
                    "ok": True,
                    "data": {
                        "state": {
                            "header": {"state_id": f"s{round_num[0]}"},
                            "geometry": {"image_width_px": 1000, "image_height_px": 1000, "display_scale": 1.0},
                            "image": {"base64": "YWJj", "media_type": "image/jpeg"},
                            "luma": {"base64": luma0_b64, "width": 64, "height": 36},
                            "front_window": {"app_name": "Calculator", "title": "Calculator", "window_id": 10},
                        }
                    },
                }
            return {"ok": True, "data": {"results": [{"dispatched": True}]}}

        def _luma_poll():
            poll_calls[0] += 1
            return g1.tobytes(), 64, 36, {"app_name": "Calculator", "title": "Calculator", "window_id": 10}

        llm_calls = [0]

        def _llm(_msgs):
            llm_calls[0] += 1
            if llm_calls[0] == 1:
                return json.dumps({"actions": [{"action": "type_text", "text": "789"}], "done": False})
            return json.dumps({"actions": [], "done": True, "reply": "Done."})

        runner = noca_direct.DirectVisionRunner(
            computer_fn=_computer,
            llm_fn=_llm,
            approval_mode="auto",
            luma_poll_fn=_luma_poll,
            sleep_fn=lambda _s: None,
            on_ledger_span=spans.append,
        )
        with mock.patch.object(noca_verify, "decode_image_rgb", side_effect=AssertionError("should not decode JPEG during luma settle")):
            res = runner.run("press 789")
        self.assertEqual(res["status"], "succeeded")
        self.assertGreaterEqual(poll_calls[0], 1)
        self.assertEqual(spans[0]["verdict"], "confirmed")

    def test_llm_chat_once_disable_thinking_cache_prompt_and_400_fallback(self) -> None:
        payloads: list[dict] = []

        class _Resp:
            def __init__(self, obj: dict) -> None:
                self._b = json.dumps(obj).encode("utf-8")

            def read(self) -> bytes:
                return self._b

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        def _fake_open(req, timeout=30.0):
            p = json.loads(req.data.decode("utf-8"))
            payloads.append(p)
            if len(payloads) == 1:
                raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, None)
            return _Resp({"choices": [{"message": {"content": '{"done": true}'}}]})

        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(root=Path(tmp))
            try:
                model = {
                    "id": "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K",
                    "base_url": "http://127.0.0.1:18870/v1",
                    "source": "splash",
                }
                with mock.patch("urllib.request.urlopen", side_effect=_fake_open):
                    out = mgr._llm_chat_once(model, [{"role": "user", "content": "hi"}], disable_thinking=True)
            finally:
                mgr.close()
        self.assertEqual(out, '{"done": true}')
        self.assertTrue(payloads[0]["cache_prompt"])
        self.assertEqual(payloads[0]["reasoning_effort"], "none")
        self.assertNotIn("cache_prompt", payloads[1])
        self.assertEqual(payloads[1]["reasoning_effort"], "low")
        self.assertGreaterEqual(payloads[1]["max_tokens"], 2048)


class SwiftMacTextInvariantsTest(unittest.TestCase):
    def test_ctrl_swift_uses_mactext_algorithm(self) -> None:
        src = (ROOT / "native" / "flow_noca_ctrl.swift").read_text(encoding="utf-8")
        self.assertIn("let alone = !hasControl && (graphemes.count <= 60 || !hasLetter)", src)
        self.assertIn("let maxChunkChars = 12", src)
        self.assertIn("let maxChunkUtf16 = 18", src)
        self.assertIn("down.post(tap: .cgSessionEventTap)", src)
        self.assertIn("up.post(tap: .cgSessionEventTap)", src)
        self.assertIn("down.post(tap: .cghidEventTap)", src)


class GuideCutoffAndTtsEchoTest(unittest.TestCase):
    def test_bare_guide_openers_held_as_unfinished(self) -> None:
        for phrase in ("Walk me through.", "Guide me", "Guide me to", "Show me how to", "Teach me how"):
            self.assertTrue(turn_policy.is_unfinished_sentence(phrase), phrase)
        self.assertFalse(turn_policy.is_unfinished_sentence("Walk me through opening System Settings"))

    def test_tts_echo_catches_long_self_reply_and_fuzzy_tail_word(self) -> None:
        spoken = (
            "What would you like me to walk you through? For example: opening System Settings, "
            "turning on Dark Mode, or another app/task — tell me the goal and I'll guide you step by step."
        )
        heard_long = (
            "Opening system settings, turning on Dart mode, or another app task. "
            "Tell me the goal, and I'll guide you step by step."
        )
        self.assertTrue(noca.is_tts_echo(heard_long, spoken, 0.0))
        self.assertTrue(noca.is_tts_echo(heard_long, spoken, 4.5))
        self.assertTrue(noca.is_tts_echo("Gol", spoken, 2.0))
        self.assertFalse(noca.is_tts_echo("stop", spoken, 1.0))
        self.assertFalse(noca.is_tts_echo("open calculator", spoken, 2.0))


class TccRoutingAndOneGoBatchTest(unittest.TestCase):
    def test_native_ctrl_without_ax_does_not_hijack_computer_controller(self) -> None:
        seen_use_native: list[bool] = []

        class _NoAxNative:
            def available(self) -> bool:
                return True

            def can_capture(self) -> bool:
                return True

            def can_act(self) -> bool:
                return False

            def release_modifiers(self) -> bool:
                return True

            def close(self) -> None:
                pass

        with mock.patch.object(sys, "platform", "darwin"), tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(native_ctrl=_NoAxNative(), root=Path(tmp))
            try:
                with (
                    mock.patch.object(noca, "discover_models", return_value=[{"id": "m1", "base_url": "http://127.0.0.1:18870/v1", "vision": True}]),
                    mock.patch.object(mgr, "_probe_services", return_value={"computer_ready": True, "terminal_ready": True, "browser_ready": True}),
                    mock.patch.object(noca.NocaManager, "privacy_shield", new_callable=mock.PropertyMock, return_value=False),
                    mock.patch.object(mgr, "_try_fast_ax_task", return_value=None),
                    mock.patch.object(mgr, "_run_direct_vision_task", side_effect=lambda *a, **kw: (seen_use_native.append(bool(kw.get("use_native"))), {"status": "succeeded", "conclusion": "ok", "used_requests": 1})[1]),
                ):
                    mgr.start_task("find the blue square", auto_approve=True)
                    for _ in range(100):
                        if seen_use_native:
                            break
                        time.sleep(0.02)
            finally:
                mgr.close()
        self.assertEqual(seen_use_native, [False])

    def test_split_up_to_next_look_allows_open_app_plus_keyboard_in_one_go(self) -> None:
        batch = [
            {"action": "open_app", "app": "Calculator"},
            {"action": "wait", "ms": 200},
            {"action": "type_text", "text": "123+456="},
            {"action": "key_press", "key": "return"},
            {"action": "click", "x": 500, "y": 500},
        ]
        prefix = noca_direct.split_up_to_next_look(batch)
        self.assertEqual(len(prefix), 4)
        self.assertEqual([a["action"] for a in prefix], ["open_app", "wait", "type_text", "key_press"])

    def test_localized_luma_diff_detects_small_change_and_skips_settle_when_done(self) -> None:
        g0 = np.zeros((36, 64), dtype=np.uint8)
        g1 = np.zeros((36, 64), dtype=np.uint8)
        g1[10, 20] = 40
        g1[10, 21] = 40
        luma0_b64 = base64.b64encode(g0.tobytes()).decode("ascii")
        spans: list[dict] = []

        def _computer(method: str, route: str, payload=None, timeout=5.0):
            if method == "GET":
                return {
                    "ok": True,
                    "data": {
                        "state": {
                            "header": {"state_id": "s1"},
                            "geometry": {"image_width_px": 896, "image_height_px": 588, "display_scale": 1.0},
                            "image": {"base64": "YWJj", "media_type": "image/jpeg"},
                            "luma": {"base64": luma0_b64, "width": 64, "height": 36},
                            "front_window": {"app_name": "Calculator", "title": "Calculator", "window_id": 1},
                        }
                    },
                }
            return {"ok": True, "data": {"results": [{"dispatched": True}]}}

        llm_calls = [0]

        def _llm(_msgs):
            llm_calls[0] += 1
            if llm_calls[0] == 1:
                return json.dumps({"actions": [{"action": "type_text", "text": "789"}], "done": False})
            return json.dumps({"actions": [], "done": True, "reply": "Done."})

        runner = noca_direct.DirectVisionRunner(
            computer_fn=_computer,
            llm_fn=_llm,
            approval_mode="auto",
            luma_poll_fn=lambda: (g1.tobytes(), 64, 36, {"app_name": "Calculator", "title": "Calculator", "window_id": 1}),
            sleep_fn=lambda _s: None,
            on_ledger_span=spans.append,
        )
        res = runner.run("press 789")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(spans[0]["verdict"], "confirmed")
        self.assertLess(spans[0]["settle_ms"], 450.0)

        poll_hits = [0]
        runner2 = noca_direct.DirectVisionRunner(
            computer_fn=_computer,
            llm_fn=lambda _m: json.dumps({"actions": [{"action": "type_text", "text": "123+456="}], "done": True, "reply": "Calculated."}),
            approval_mode="auto",
            luma_poll_fn=lambda: (poll_hits.__setitem__(0, poll_hits[0] + 1) or (g1.tobytes(), 64, 36, None)),
            sleep_fn=lambda _s: None,
        )
        res2 = runner2.run("calculate 123+456")
        self.assertEqual(res2["status"], "succeeded")
        self.assertEqual(poll_hits[0], 0)


if __name__ == "__main__":
    unittest.main()
