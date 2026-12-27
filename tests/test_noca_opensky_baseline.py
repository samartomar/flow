"""Automated Opensky Demo Baseline Suite (PR 3).

Covers:
1. Baseline A — Demo 1 (3-turn JB Hi-Fi shopping continuity + batched search + zero noca-agent spawns)
2. Baseline B — Demo 2 (batched 2048 arrow key sequence, full-page scroll + 'another page please',
   copy_region crop, Excalidraw drag batch, sensitive 'Set as wallpaper' approval gate)
3. Dual-speed speculative voice commit (260ms fast commit for terminal instant commands vs.
   full pause hold for 'Open Chrome' so multi-clause prompts never cut off)
4. Full BYOK provider registry contract (Local, Codex, Gemini, Anthropic, OpenRouter, OpenAI, Groq)
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import threading
import time
_REAL_SLEEP = time.sleep
from types import SimpleNamespace
import unittest
from unittest import mock

from flow import noca, noca_codex, noca_direct, turn_policy
from flow.ui_compact import (
    CompactPill,
    NOCA_INSTANT_QUIET_BLOCKS,
    NOCA_INSTANT_STABLE_SEC,
    NOCA_PARTIAL_STABLE_SEC,
)


def _shot(state_id: str = "s1") -> dict:
    png = base64.b64decode(noca._make_solid_red_png_b64())
    return {
        "ok": True,
        "data": {
            "state": {
                "header": {"state_id": state_id},
                "geometry": {
                    "image_width_px": 2000,
                    "image_height_px": 1000,
                    "capture_bounds_desktop_px": {"x": 0, "y": 0, "width": 1000, "height": 500},
                    "display_scale": 2.0,
                },
                "image": {"media_type": "image/png", "base64": base64.b64encode(png).decode("ascii")},
            }
        },
    }


def _wait(pred, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        _REAL_SLEEP(0.01)
    return pred()


class OpenskyDemoBaselineTest(unittest.TestCase):
    def test_baseline_a_shopping_three_turns_no_subprocess(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=False, noca_approval_mode="sensitive",
                noca_talkback=False, noca_continuous=True, noca_debug_log=False,
                noca_endpoint="", noca_model="", privacy_shield=False, save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root)
            mgr.token_path.parent.mkdir(parents=True, exist_ok=True)
            mgr.token_path.write_text("tok", encoding="utf-8")
            mgr.ca_path.write_text("ca", encoding="utf-8")

            seen_prompts: list[str] = []
            turn_script = iter([
                json.dumps({
                    "thought": "search pink instax mini 13",
                    "actions": [
                        {"action": "click", "x": 500, "y": 110, "label": "search bar"},
                        {"action": "type_text", "text": "instax mini 13 pink"},
                        {"action": "key_press", "key": "return"},
                    ],
                    "done": False,
                }),
                json.dumps({
                    "thought": "found candy pink product page",
                    "actions": [],
                    "done": True,
                    "reply": "Found the Fujifilm Instax Mini 13 in Candy Pink for $139 at JB Hi-Fi.",
                }),
                json.dumps({
                    "thought": "scroll to reviews",
                    "actions": [{"action": "scroll", "direction": "down", "amount": 6}],
                    "done": True,
                    "reply": "There is one 5-star review.",
                }),
                json.dumps({
                    "thought": "add to cart",
                    "actions": [{"action": "click", "x": 720, "y": 540, "label": "Add to cart"}],
                    "done": True,
                    "reply": "Your cart is open: one Candy Pink Instax Mini 13 for $139.",
                }),
            ])

            def fake_llm(_model, messages, **_kw):
                seen_prompts.append(messages[1]["content"][0]["text"])
                return next(turn_script)

            with (
                mock.patch.object(noca.NocaManager, "installed", new_callable=mock.PropertyMock, return_value=True),
                mock.patch.object(noca, "discover_models", return_value=[{
                    "id": "codex-default", "base_url": noca_codex.CODEX_ENDPOINT, "vision": True, "source": "codex",
                }]),
                mock.patch.object(mgr, "_probe_services", return_value={
                    "terminal_ready": True, "browser_ready": True,
                    "computer_up": True, "computer_ready": True, "missing_components": [],
                }),
                mock.patch.object(mgr, "_computer_request", side_effect=lambda m, r, payload=None, timeout=10.0: (
                    _shot("s1") if m == "GET" else {"ok": True, "data": {"results": [{"dispatched": True}]}}
                )),
                mock.patch.object(mgr, "_llm_chat_once", side_effect=fake_llm),
                mock.patch.object(mgr, "_spawn_loop", side_effect=AssertionError("should not spawn noca-agent")),
                mock.patch.object(noca_direct, "compress_screenshot_b64", side_effect=lambda b, m: (b, m)),
                mock.patch.object(noca_direct.DirectVisionRunner, "_default_sleep", return_value=None),
            ):
                mgr.start_task("Go to JB Hi-Fi and find a pink Instax Mini 13", include_context=True)
                self.assertTrue(
                    _wait(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"),
                    msg=f"task={mgr.snapshot().get('task')!r}",
                )
                self.assertIn("$139", mgr.snapshot()["task"]["conclusion"])

                mgr.start_task("Can you pull up the reviews?", include_context=True)
                self.assertTrue(
                    _wait(lambda: (mgr.snapshot().get("task") or {}).get("conclusion", "").startswith("There is one")),
                    msg=f"task={mgr.snapshot().get('task')!r}",
                )
                self.assertIn("Instax Mini 13", seen_prompts[-1])

                mgr.start_task("Add one to the cart and show me my cart", include_context=True)
                self.assertTrue(
                    _wait(lambda: "cart is open" in (mgr.snapshot().get("task") or {}).get("conclusion", "").lower()),
                    msg=f"task={mgr.snapshot().get('task')!r}",
                )
                self.assertIn("5-star review", seen_prompts[-1])

    def test_baseline_b_batched_keys_full_page_scroll_copy_region_and_wallpaper_gate(self):
        # 1. Batched 2048 arrow sequence parsing & repeats
        self.assertEqual(
            noca.parse_key_sequence("left, down, left, up, and then right"),
            ["left", "down", "left", "up", "right"],
        )
        self.assertEqual(
            noca.parse_key_sequence("down twice, right"),
            ["down", "down", "right"],
        )
        self.assertIsNone(noca.parse_key_sequence("Open Chrome, let's go to JB Hi-Fi"))
        self.assertIsNone(noca.parse_key_sequence("left"))  # single key is not a sequence

        cmd_seq = noca.match_instant_command("left, down, left, up, and then right")
        self.assertEqual(cmd_seq, {"kind": "key_sequence", "keys": ["left", "down", "left", "up", "right"]})

        # 2. Full-page scroll + "another page please" (0 LLM calls)
        cmd_full = noca.match_instant_command("Scroll down a full page")
        self.assertEqual(cmd_full, {"kind": "scroll", "direction": "down", "amount": 12})
        cmd_more = noca.match_instant_command("Another page please")
        self.assertEqual(cmd_more, {"kind": "scroll_more", "amount": 12})

        posted_batches: list[dict] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mgr = noca.NocaManager(profile=SimpleNamespace(), root=root)
            mgr.token_path.parent.mkdir(parents=True, exist_ok=True)
            mgr.token_path.write_text("tok", encoding="utf-8")
            mgr.ca_path.write_text("ca", encoding="utf-8")

            def fake_comp(method, route, payload=None, timeout=10.0):
                if route.startswith("/accessibility/windows"):
                    return {"ok": True, "data": {"roots": [{"root_id": "w1", "app_name": "TextEdit", "title": "Notes", "provider": "macos_ax", "focused": True, "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}]}}
                if route.startswith("/screenshot"):
                    return _shot("s-seq")
                posted_batches.append(payload)
                return {"ok": True, "data": {"results": [{"dispatched": True} for _ in (payload.get("actions") or [])]}}

            with mock.patch.object(mgr, "_computer_request", side_effect=fake_comp):
                res_seq = mgr._execute_instant_command("t1", "left, down, right", {"kind": "key_sequence", "keys": ["left", "down", "right"]})
                self.assertEqual(res_seq, "Pressed left, down, right.")
                self.assertEqual(len(posted_batches[0]["actions"]), 3)

                self.assertEqual(mgr._execute_instant_command("t2", "Scroll down a full page", cmd_full), "Scrolled down.")
                self.assertEqual(mgr._execute_instant_command("t3", "Another page please", cmd_more), "Scrolled down.")
                self.assertEqual(posted_batches[-1]["actions"][0]["amount"], 12)

        # 3. Direct copy_region + sensitive wallpaper confirmation gate
        copied: list[tuple] = []
        approvals: list[dict] = []
        runner_box: list[noca_direct.DirectVisionRunner] = []
        replies = iter([
            json.dumps({
                "actions": [{"action": "copy_region", "x1": 100, "y1": 150, "x2": 500, "y2": 550, "label": "2048 board"}],
                "done": True,
                "reply": "Copied the 2048 board.",
            }),
            json.dumps({
                "actions": [{"action": "click", "x": 400, "y": 500, "label": "Set as wallpaper"}],
                "needs_confirm": True,
                "confirm_reason": "Apply Pillars of Creation as wallpaper?",
                "done": True,
                "reply": "Wallpaper set.",
            }),
        ])
        runner = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, r, payload=None, timeout=10.0: _shot("s1") if m == "GET" else {"ok": True},
            llm_fn=lambda _m: next(replies),
            approval_mode="sensitive",
            copy_region_fn=lambda *args: (copied.append(args) or True),
            on_approval_request=lambda req: (
                approvals.append(req)
                or threading.Timer(0.02, lambda: runner_box[0].submit_decision("approve")).start()
            ),
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        runner_box.append(runner)
        self.assertEqual(runner.run("Copy the 2048 board")["status"], "succeeded")
        self.assertEqual(len(copied), 1)
        self.assertEqual(runner.run("Set as wallpaper")["status"], "succeeded")
        self.assertEqual(len(approvals), 1)

    def test_dual_speed_speculative_voice_commit(self):
        # Complete terminal commands qualify for 260ms fast commit
        for fast in (
            "scroll down",
            "Scroll down a full page",
            "another page please",
            "new tab",
            "zoom in",
            "click 3",
            "left, down, left, up, and then right",
            "volume up",
        ):
            self.assertTrue(turn_policy.is_fast_instant_utterance(fast), msg=fast)

        # Open/go-to phrases MUST wait so multi-clause requests are never cut off
        for held in ("open chrome", "Open Chrome, let's go to JB Hi-Fi", "go to google.com", "open notes"):
            self.assertFalse(turn_policy.is_fast_instant_utterance(held), msg=held)

        # Verify _pump_noca_continuous fires "scroll down" at NOCA_INSTANT_STABLE_SEC (~0.26s)
        # while holding "open chrome" until NOCA_PARTIAL_STABLE_SEC (1.25s).
        now = time.monotonic()
        paused_calls: list[bool] = []
        draft = SimpleNamespace(text="", revision=0, clear=lambda: setattr(draft, "text", ""))
        gate = SimpleNamespace(speaking=True, quiet_blocks=NOCA_INSTANT_QUIET_BLOCKS)
        pill = SimpleNamespace(
            session=SimpleNamespace(
                speaking=False,
                busy=True,
                draft=draft,
                gate=gate,
                worker=SimpleNamespace(results_waiting=False),
                profile=SimpleNamespace(),
                pause=lambda finish=False: paused_calls.append(finish),
            ),
            _noca_capture="task",
            _noca_continuous_capture=True,
            _noca_continuous_active=True,
            _press_talking=True,
            _send_pending=False,
            _ask_pending=False,
            _send_since=None,
            _draft_at_hold="",
            _hold_words="open chrome",
            _noca_last_draft_rev=0,
            _noca_draft_changed_at=None,
            _noca_partial_text="open chrome",
            _noca_partial_since=now - (NOCA_INSTANT_STABLE_SEC + 0.05),
            _noca_speculative_text="",
            _noca_listen_since=now,
            _noca_was_speaking=False,
            _noca_speak_ended_at=0.0,
            _quicken=lambda: None,
            _noca_manager=lambda: None,
        )
        pill._finish_noca_continuous_capture = (
            lambda *, send, speculative_text="": CompactPill._finish_noca_continuous_capture(
                pill, send=send, speculative_text=speculative_text
            )
        )
        with mock.patch("flow.sounds.capture"):
            CompactPill._pump_noca_continuous(pill)
        self.assertEqual(paused_calls, [])  # Held!

        pill._hold_words = "scroll down"
        pill._noca_partial_text = "scroll down"
        pill._noca_partial_since = now - (NOCA_INSTANT_STABLE_SEC + 0.05)
        with mock.patch("flow.sounds.capture"):
            CompactPill._pump_noca_continuous(pill)
        self.assertEqual(paused_calls, [False])  # Fast-committed at ~260ms!
        self.assertEqual(CompactPill._take_noca_utterance(pill), "scroll down")
        self.assertLess(NOCA_INSTANT_STABLE_SEC, NOCA_PARTIAL_STABLE_SEC)

    def test_all_byok_providers_registered(self):
        provider_ids = {p["id"] for p in noca.BYOK_PROVIDERS}
        self.assertEqual(
            provider_ids,
            {"local", "codex", "gemini", "anthropic", "openrouter", "openai", "groq"},
        )

    def test_switch_task_instant_reset_and_repeat_action_guard(self):
        # 1. Switch-task phrases match as instant zero-LLM reset + fast voice commit.
        for phrase in ("Let's switch task.", "switch task", "new task", "next task", "fresh task"):
            self.assertEqual(noca.match_instant_command(phrase), {"kind": "switch_task"}, msg=phrase)
            self.assertTrue(turn_policy.is_fast_instant_utterance(phrase), msg=phrase)

        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(
                profile=SimpleNamespace(noca_enabled=True, noca_auto_approve=True, noca_approval_mode="auto", save=lambda: True),
                root=Path(tmp),
            )
            mgr._native_ctrl = None
            self.addCleanup(mgr.close)
            mgr._recent_turns.append(("Open Calculator", "Opened Calculator."))
            mgr._direct_history.add("Type 789", "click 7,8,9", "789")
            with (
                mock.patch.object(noca.NocaManager, "installed", new_callable=mock.PropertyMock, return_value=True),
                mock.patch.object(noca, "discover_models", side_effect=AssertionError("should not hit LLM")),
                mock.patch("sys.platform", "darwin"),
            ):
                mgr.start_task("Let's switch task.", auto_approve=True, include_context=True)
                self.assertTrue(
                    _wait(lambda: (mgr.snapshot().get("task") or {}).get("status") == "succeeded"),
                    msg=f"task={mgr.snapshot().get('task')!r}",
                )
            self.assertEqual(mgr.snapshot()["task"]["conclusion"], "Ready for your next task.")
            self.assertEqual(mgr._recent_turns, [])
            self.assertEqual(mgr._direct_history.snapshot(), [])

        # 2. Repeat-action guard stops on 3rd identical consecutive action batch.
        calls = {"n": 0}

        def looping_llm(_msgs):
            calls["n"] += 1
            return json.dumps({
                "actions": [{"action": "click", "x": 500, "y": 40, "label": "Stop"}],
                "done": False,
            })

        runner = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: _shot("s1") if m == "GET" else {"ok": True},
            llm_fn=looping_llm,
            approval_mode="auto",
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res = runner.run("switch task")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(calls["n"], 3)
        self.assertIn("Stopped repeating", res["conclusion"])


if __name__ == "__main__":
    unittest.main()
