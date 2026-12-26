"""Tests for zero-LLM real-time fast lane, luma settle, thinking-off Direct Vision, Guide prompt, and TTS echo shield."""

from __future__ import annotations

import ast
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

from flow import noca, noca_direct, noca_fast, noca_verify, turn_policy

ROOT = Path(__file__).resolve().parent.parent


class ZeroNetworkImportSpeedTest(unittest.TestCase):
    def test_noca_fast_has_no_network_imports(self) -> None:
        src = (ROOT / "flow" / "noca_fast.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        banned = {"urllib", "http", "socket", "requests", "httpx", "aiohttp"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top == "urllib" and alias.name == "urllib.parse":
                        continue
                    self.assertNotIn(top, banned, alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").split(".")[0]
                if node.module == "urllib.parse":
                    continue
                self.assertNotIn(mod, banned, node.module)


class NocaFastCompoundTest(unittest.TestCase):
    def test_normalize_calculator_keys(self) -> None:
        self.assertEqual(noca_fast.normalize_calculator_keys("7, 8, and nine"), "789")
        self.assertEqual(noca_fast.normalize_calculator_keys("seven eight nine"), "789")
        self.assertEqual(noca_fast.normalize_calculator_keys("12 plus 34 equals"), "12+34=")
        self.assertEqual(noca_fast.normalize_calculator_keys("5 times 6"), "5*6")
        self.assertEqual(noca_fast.normalize_calculator_keys("clear"), "c")
        self.assertIsNone(noca_fast.normalize_calculator_keys("hello world"))

    def test_match_open_url_and_search(self) -> None:
        self.assertEqual(
            noca_fast.match_fast_compound_command("open Chrome and go to github.com"),
            {"kind": "open_url", "browser": "Google Chrome", "url": "https://github.com"},
        )
        self.assertEqual(
            noca_fast.match_fast_compound_command("in Safari visit apple.com"),
            {"kind": "open_url", "browser": "Safari", "url": "https://apple.com"},
        )
        s = noca_fast.match_fast_compound_command("in Chrome search for weather in Austin")
        self.assertIsNotNone(s)
        self.assertEqual(s["kind"], "open_url")
        self.assertEqual(s["browser"], "Google Chrome")
        self.assertIn("weather+in+Austin", s["url"])

        g = noca_fast.match_fast_compound_command("google pytest docs")
        self.assertIsNotNone(g)
        self.assertEqual(g["kind"], "open_url")
        self.assertIn("pytest+docs", g["url"])

    def test_match_open_and_type_calculator_notes_and_refuses_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            for app in ("Calculator", "Notes", "Terminal", "iTerm2"):
                (base / f"{app}.app").mkdir()
            calc = noca_fast.match_fast_compound_command(
                "open Calculator and press 7, 8, and nine",
                search_dirs=(base,),
            )
            self.assertEqual(calc, {"kind": "app_type", "app": "Calculator", "text": "789", "submit": False})

            notes = noca_fast.match_fast_compound_command(
                "open Notes and type buy milk",
                search_dirs=(base,),
            )
            self.assertEqual(notes, {"kind": "app_type", "app": "Notes", "text": "buy milk", "submit": False})

            hk = noca_fast.match_fast_compound_command(
                "in Notes hit select all",
                search_dirs=(base,),
            )
            self.assertEqual(hk, {"kind": "app_hotkey", "app": "Notes", "keys": ["command", "a"]})

            # Must refuse Terminal/shell apps so safety gate stays enforced.
            self.assertIsNone(
                noca_fast.match_fast_compound_command("open Terminal and type rm -rf /", search_dirs=(base,))
            )
            self.assertIsNone(
                noca_fast.match_fast_compound_command("open iTerm2 and type ls", search_dirs=(base,))
            )

    def test_exact_ax_click_parsing(self) -> None:
        self.assertEqual(noca_fast.match_fast_compound_command("click Save"), {"kind": "exact_ax_click", "target": "Save"})
        self.assertEqual(noca_fast.match_fast_compound_command("press the Sign In button"), {"kind": "exact_ax_click", "target": "Sign In"})
        self.assertIsNone(noca_fast.match_fast_compound_command("click it"))
        self.assertIsNone(noca_fast.match_fast_compound_command("click that button"))
        self.assertIsNone(noca_fast.match_fast_compound_command("click 3"))
        self.assertIsNone(noca_fast.match_fast_compound_command("click number 4"))


class ExactAxClickExecutionTest(unittest.TestCase):
    def test_exact_ax_click_unique_match_fires_cursorless_press(self) -> None:
        pressed: list[str] = []

        class _FakeNative:
            def available(self) -> bool:
                return True

            def request(self, method: str, route: str, payload=None, timeout=1.0):
                if route.startswith("/accessibility/windows"):
                    return {"ok": True, "data": {"roots": [{"root_id": "w1", "app_name": "Notes", "title": "Doc", "focused": True}]}}
                return {
                    "ok": True,
                    "data": {
                        "state": {
                            "outline": [
                                {"ref": "c1", "role": "button", "name": "Cancel", "actions": ["press"], "bounds": {"x": 20, "y": 20, "width": 70, "height": 28}},
                                {"ref": "c2", "role": "button", "name": "Export PDF", "actions": ["press"], "bounds": {"x": 110, "y": 20, "width": 90, "height": 28}},
                            ]
                        }
                    },
                }

            def ax_press(self, ref: str) -> bool:
                pressed.append(ref)
                return True

            def release_modifiers(self) -> bool:
                return True

            def close(self) -> None:
                pass

        mgr = noca.NocaManager(native_ctrl=_FakeNative())
        res = mgr._execute_fast_compound(
            "t1",
            {"kind": "exact_ax_click", "target": "Export PDF"},
            use_native=True,
        )
        self.assertEqual(res, ("Clicked Export PDF.", "Instant · AX"))
        self.assertEqual(pressed, ["c2"])

    def test_exact_ax_click_sensitive_falls_through(self) -> None:
        pressed: list[str] = []

        class _FakeNative:
            def available(self) -> bool:
                return True

            def request(self, *_a, **_kw):
                return {"ok": True, "data": {"roots": [{"root_id": "w1", "app_name": "Mail", "title": "Inbox", "focused": True}]}}

            def ax_press(self, ref: str) -> bool:
                pressed.append(ref)
                return True

            def close(self) -> None:
                pass

        mgr = noca.NocaManager(native_ctrl=_FakeNative())
        res = mgr._execute_fast_compound(
            "t1",
            {"kind": "exact_ax_click", "target": "Delete"},
            use_native=True,
        )
        self.assertIsNone(res)
        self.assertEqual(pressed, [])


class DirectVisionSpeedAndGuideTest(unittest.TestCase):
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
        user_text = seen_messages[0][1]["content"][0]["text"]
        self.assertIn("Active window: System Settings — Appearance", user_text)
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

    def test_llm_chat_once_disable_thinking_and_400_fallback(self) -> None:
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

        mgr = noca.NocaManager()
        model = {
            "id": "meta-models/Muse-Glimmer-1.5-30B-GGUF:INT4-Q4_K",
            "base_url": "http://127.0.0.1:18870/v1",
            "source": "splash",
        }
        with mock.patch("urllib.request.urlopen", side_effect=_fake_open):
            out = mgr._llm_chat_once(model, [{"role": "user", "content": "hi"}], disable_thinking=True)
        self.assertEqual(out, '{"done": true}')
        self.assertEqual(payloads[0]["reasoning_effort"], "none")
        self.assertEqual(payloads[1]["reasoning_effort"], "low")
        self.assertGreaterEqual(payloads[1]["max_tokens"], 2048)

    def test_start_task_skips_fast_ax_when_direct_eligible(self) -> None:
        fast_ax_called = threading.Event()
        direct_called = threading.Event()

        class _FakeNative:
            def available(self) -> bool:
                return True

            def request(self, *_a, **_kw):
                return {"ok": True, "data": {"roots": []}}

            def release_modifiers(self) -> bool:
                return True

            def close(self) -> None:
                pass

        with mock.patch.object(sys, "platform", "darwin"):
            mgr = noca.NocaManager(native_ctrl=_FakeNative())
            with (
                mock.patch.object(noca, "discover_models", return_value=[{"id": "m1", "base_url": "http://127.0.0.1:18870/v1", "vision": True}]),
                mock.patch.object(mgr, "_probe_services", return_value={"computer_ready": False, "terminal_ready": False, "browser_ready": False}),
                mock.patch.object(mgr, "_try_fast_ax_task", side_effect=lambda *a, **kw: (fast_ax_called.set(), None)[1]),
                mock.patch.object(mgr, "_run_direct_vision_task", side_effect=lambda *a, **kw: (direct_called.set(), {"status": "succeeded", "conclusion": "ok", "used_requests": 1})[1]),
            ):
                mgr.start_task("find the blue square on screen", auto_approve=True)
                self.assertTrue(direct_called.wait(timeout=2.0))
                time.sleep(0.05)
                self.assertFalse(fast_ax_called.is_set())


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

        with mock.patch.object(sys, "platform", "darwin"):
            mgr = noca.NocaManager(native_ctrl=_NoAxNative())
            with (
                mock.patch.object(noca, "discover_models", return_value=[{"id": "m1", "base_url": "http://127.0.0.1:18870/v1", "vision": True}]),
                mock.patch.object(mgr, "_probe_services", return_value={"computer_ready": True, "terminal_ready": True, "browser_ready": True}),
                mock.patch.object(noca.NocaManager, "privacy_shield", new_callable=mock.PropertyMock, return_value=False),
                mock.patch.object(mgr, "_run_direct_vision_task", side_effect=lambda *a, **kw: (seen_use_native.append(bool(kw.get("use_native"))), {"status": "succeeded", "conclusion": "ok", "used_requests": 1})[1]),
            ):
                mgr.start_task("find the blue square", auto_approve=True)
                for _ in range(100):
                    if seen_use_native:
                        break
                    time.sleep(0.02)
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

    def test_noca_fast_matches_calculator_calculate_phrasing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "Calculator.app").mkdir()
            cmd = noca_fast.match_fast_compound_command(
                "Open calculator and calculate 123 plus 456.",
                search_dirs=(base,),
            )
            self.assertEqual(cmd, {"kind": "app_type", "app": "Calculator", "text": "123+456=", "submit": False})

    def test_localized_luma_diff_detects_small_change_and_skips_settle_when_done(self) -> None:
        # 1. Small localized 2-cell change (like Calculator digits) confirms change & respects <=0.45s cap.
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

        # 2. When done=True, settle polling is skipped completely.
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
