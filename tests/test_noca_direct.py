"""Unit tests for PR 1: DirectVisionRunner, full BYOK (Gemini/Anthropic), and warm CodexSession."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from flow import codex_daemon, noca, noca_codex, noca_direct


def _fake_shot(state_id: str = "s1", *, cursor: dict | None = None) -> dict:
    png = base64.b64decode(noca._make_solid_red_png_b64())
    state: dict = {
        "header": {"state_id": state_id},
        "geometry": {
            "image_width_px": 2000,
            "image_height_px": 1000,
            "capture_bounds_desktop_px": {"x": 0, "y": 0, "width": 1000, "height": 500},
            "display_scale": 2.0,
        },
        "image": {
            "media_type": "image/png",
            "base64": base64.b64encode(png).decode("ascii"),
        },
    }
    if cursor is not None:
        state["cursor"] = cursor
    return {"ok": True, "data": {"state": state}}


class _FakeVault:
    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self.data = dict(initial or {})

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def save(self, key: str, token: str) -> None:
        self.data[key] = token

    def delete(self, key: str) -> None:
        self.data.pop(key, None)


class _FakeResp:
    def __init__(self, payload: dict) -> None:
        self._bytes = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class DirectHelpersTest(unittest.TestCase):
    def test_split_up_to_next_look(self):
        # Click search -> type -> Enter allowed in one batch
        batch = [
            {"action": "click", "x": 500, "y": 80},
            {"action": "type_text", "text": "instax mini 13 pink"},
            {"action": "key_press", "key": "return"},
            {"action": "click", "x": 300, "y": 400},
        ]
        self.assertEqual(len(noca_direct.split_up_to_next_look(batch)), 3)

        # Batched arrow keys stay together
        arrows = [
            {"action": "key_press", "key": "left"},
            {"action": "key_press", "key": "down"},
            {"action": "key_press", "key": "left"},
            {"action": "key_press", "key": "up"},
            {"action": "key_press", "key": "right"},
        ]
        self.assertEqual(len(noca_direct.split_up_to_next_look(arrows)), 5)

        # Stops right after open_url or copy_region
        self.assertEqual(
            len(noca_direct.split_up_to_next_look([
                {"action": "open_url", "url": "https://jbhifi.com.au", "browser": "Google Chrome"},
                {"action": "click", "x": 500, "y": 100},
            ])),
            1,
        )
        self.assertEqual(
            len(noca_direct.split_up_to_next_look([
                {"action": "copy_region", "x1": 100, "y1": 100, "x2": 500, "y2": 500},
                {"action": "hotkey", "keys": ["command", "v"]},
            ])),
            1,
        )

    def test_map_norm_to_desktop(self):
        geom = {
            "capture_bounds_desktop_px": {"x": 100, "y": 50, "width": 1200, "height": 800},
        }
        self.assertEqual(noca_direct.map_norm_to_desktop(500, 250, geom), (700.0, 250.0))
        geom_fallback = {"image_width_px": 2000, "image_height_px": 1000, "display_scale": 2.0}
        self.assertEqual(noca_direct.map_norm_to_desktop(500, 500, geom_fallback), (500.0, 250.0))

    def test_copy_region_sips_arg_order(self):
        calls: list[list[str]] = []

        def fake_run(cmd, **_kw):
            calls.append(list(cmd))
            if cmd[0] == "/usr/bin/sips":
                out_idx = cmd.index("--out") + 1
                Path(cmd[out_idx]).write_bytes(b"PNG")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with (
            mock.patch("sys.platform", "darwin"),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            ok = noca_direct.copy_region_to_clipboard(b"RAW", 2000, 1000, 100, 200, 600, 700)
        self.assertTrue(ok)
        sips_cmd = calls[0]
        # px=200, py=200, pw=1000, ph=500 -> --cropOffset py px --cropToHeightWidth ph pw
        self.assertEqual(sips_cmd[sips_cmd.index("--cropOffset") + 1 : sips_cmd.index("--cropOffset") + 3], ["200", "200"])
        self.assertEqual(
            sips_cmd[sips_cmd.index("--cropToHeightWidth") + 1 : sips_cmd.index("--cropToHeightWidth") + 3],
            ["500", "1000"],
        )
        self.assertEqual(calls[1][0], "/usr/bin/osascript")
        self.assertIn("PNGf", calls[1][2])


class DirectVisionRunnerTest(unittest.TestCase):
    def test_demo1_three_turn_shopping_continuity_and_ducking(self):
        history = noca_direct.DirectVisionHistory()
        dispatched: list[dict] = []
        duck_events: list[bool] = []
        seen_prompts: list[str] = []

        def computer_fn(method, route, payload=None, timeout=10.0):
            if method == "GET":
                return _fake_shot("s1", cursor={"x": 80, "y": 420})
            dispatched.append(payload)
            return {"ok": True, "data": {"results": [{"dispatched": True}]}}

        turn_replies = [
            json.dumps({
                "thought": "search JB Hi-Fi",
                "actions": [
                    {"action": "click", "x": 500, "y": 100, "label": "search box"},
                    {"action": "type_text", "text": "instax mini 13 pink"},
                    {"action": "key_press", "key": "return"},
                ],
                "done": False,
            }),
            json.dumps({
                "thought": "found product",
                "actions": [],
                "done": True,
                "reply": "Found the Fujifilm Instax Mini 13 in Candy Pink for $139 at JB Hi-Fi.",
            }),
            json.dumps({
                "thought": "scroll to reviews",
                "actions": [{"action": "scroll", "direction": "down", "amount": 6, "x": 500, "y": 500}],
                "done": True,
                "reply": "There is one 5-star review.",
            }),
        ]
        idx = {"i": 0}

        def llm_fn(messages):
            user_content = messages[1]["content"][0]["text"]
            seen_prompts.append(user_content)
            out = turn_replies[idx["i"]]
            idx["i"] += 1
            return out

        runner = noca_direct.DirectVisionRunner(
            computer_fn=computer_fn,
            llm_fn=llm_fn,
            history=history,
            approval_mode="sensitive",
            on_duck=duck_events.append,
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res1 = runner.run("Find a pink Instax Mini 13 at JB Hi-Fi")
        self.assertEqual(res1["status"], "succeeded")
        self.assertIn("$139", res1["conclusion"])
        self.assertEqual(res1["used_requests"], 2)
        # Click at y=100 -> desktop y=50 (<140) -> top bar ducked and restored.
        self.assertEqual(duck_events, [True, False])
        # Cursor restored after pointer click batch.
        self.assertEqual(dispatched[-1]["actions"][0]["action"], "move_pointer")
        self.assertEqual(dispatched[-1]["actions"][0]["target"]["point"], {"space": "desktop_px", "x": 80.0, "y": 420.0})

        res2 = runner.run("Can you pull up the reviews?")
        self.assertEqual(res2["status"], "succeeded")
        self.assertIn("5-star", res2["conclusion"])
        # Turn 2 sees Turn 1 in rolling conversation history!
        self.assertIn("Instax Mini 13", seen_prompts[-1])

    def test_sensitive_approval_gate_and_drag_without_cursor_restore(self):
        dispatched: list[dict] = []
        approvals: list[dict] = []
        runner_ref: list[noca_direct.DirectVisionRunner] = []

        def on_approval(req):
            approvals.append(req)
            threading.Timer(0.02, lambda: runner_ref[0].submit_decision("approve")).start()

        replies = iter([
            json.dumps({
                "thought": "set wallpaper",
                "actions": [{"action": "click", "x": 400, "y": 500, "label": "Set as wallpaper"}],
                "needs_confirm": True,
                "confirm_reason": "Changes your desktop wallpaper.",
                "done": True,
                "reply": "Wallpaper updated.",
            }),
            json.dumps({
                "thought": "drag box",
                "actions": [{"action": "drag", "x1": 200, "y1": 300, "x2": 500, "y2": 300, "label": "box"}],
                "done": True,
                "reply": "Moved box.",
            }),
        ])

        runner = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, r, payload=None, timeout=10.0: (
                _fake_shot("s1", cursor={"x": 50, "y": 50})
                if m == "GET"
                else (dispatched.append(payload) or {"ok": True, "data": {"results": [{"dispatched": True}]}})
            ),
            llm_fn=lambda _msgs: next(replies),
            approval_mode="sensitive",
            on_approval_request=on_approval,
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        runner_ref.append(runner)
        res = runner.run("Set as wallpaper")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(len(approvals), 1)
        self.assertIn("wallpaper", approvals[0]["detail"].lower())

        dispatched.clear()
        res_drag = runner.run("Move the box right")
        self.assertEqual(res_drag["status"], "succeeded")
        # Drag should NOT append a cursor-restore move_pointer.
        self.assertEqual(len(dispatched), 1)
        self.assertEqual(dispatched[0]["actions"][0]["action"], "drag")

    def test_privacy_shield_and_fallback_and_steer(self):
        # Privacy Shield stops before calling screenshot or LLM
        called_llm = {"n": 0}
        runner = noca_direct.DirectVisionRunner(
            computer_fn=lambda *_a, **_kw: self.fail("should not capture"),
            llm_fn=lambda _m: (called_llm.__setitem__("n", called_llm["n"] + 1) or "{}"),
            privacy_check_fn=lambda: "Privacy Shield blocked 1Password",
            compress_fn=lambda b, m: (b, m),
        )
        out = runner.run("click login")
        self.assertEqual(out["status"], "failed")
        self.assertIn("1Password", out["conclusion"])
        self.assertEqual(called_llm["n"], 0)

        # Fallback escape hatch on round 0
        runner_fb = noca_direct.DirectVisionRunner(
            computer_fn=lambda *_a, **_kw: _fake_shot("s1"),
            llm_fn=lambda _m: json.dumps({"actions": [], "fallback_to_noca": True}),
            compress_fn=lambda b, m: (b, m),
        )
        self.assertEqual(runner_fb.run("run bash script")["status"], "fallback")

        # Mid-flight steer injected into next round
        seen: list[str] = []
        seq = iter([
            json.dumps({"actions": [{"action": "scroll", "direction": "down", "amount": 3}], "done": False}),
            json.dumps({"actions": [], "done": True, "reply": "Switched to black version."}),
        ])
        runner_st = noca_direct.DirectVisionRunner(
            computer_fn=lambda m, _r, payload=None, timeout=10.0: _fake_shot("s1") if m == "GET" else {"ok": True},
            llm_fn=lambda msgs: (
                seen.append(msgs[-1]["content"][0]["text"])
                or (runner_st.steer("look for black instead") if len(seen) == 1 else None)
                or next(seq)
            ),
            approval_mode="auto",
            compress_fn=lambda b, m: (b, m),
            sleep_fn=lambda _s: None,
        )
        res_st = runner_st.run("find pink camera")
        self.assertEqual(res_st["status"], "succeeded")
        self.assertIn("look for black instead", seen[1])


class BYOKGeminiAnthropicAndWarmCodexTest(unittest.TestCase):
    def test_gemini_and_anthropic_presets_discovery_and_messages_api(self):
        ids = [p["id"] for p in noca.BYOK_PROVIDERS]
        self.assertIn("gemini", ids)
        self.assertIn("anthropic", ids)
        self.assertEqual(
            noca._normalize_models_url("gemini"),
            ("https://generativelanguage.googleapis.com/v1beta/openai", "https://generativelanguage.googleapis.com/v1beta/openai/models"),
        )
        self.assertEqual(
            noca._normalize_models_url("anthropic"),
            ("https://api.anthropic.com/v1", "https://api.anthropic.com/v1/models"),
        )

        seen_headers: dict[str, str] = {}

        def fake_anth_models(req, timeout=3.0):
            nonlocal seen_headers
            seen_headers = {k.lower(): v for k, v in req.header_items()}
            return _FakeResp({"data": [{"id": "claude-sonnet-4-20250514", "display_name": "Claude Sonnet 4"}]})

        with mock.patch("urllib.request.urlopen", side_effect=fake_anth_models):
            models = noca._probe_all_models_url(
                "https://api.anthropic.com/v1",
                "https://api.anthropic.com/v1/models",
                source="anthropic",
                timeout=3.0,
                api_key="sk-ant-test",
            )
        self.assertEqual(seen_headers.get("x-api-key"), "sk-ant-test")
        self.assertEqual(seen_headers.get("anthropic-version"), "2023-06-01")
        self.assertTrue(models[0]["vision"])
        self.assertEqual(models[0]["label"], "Claude Sonnet 4")

        # Anthropic /v1/messages translation
        captured_body: dict = {}

        def fake_anth_chat(req, timeout=30.0):
            nonlocal captured_body
            captured_body = json.loads(req.data.decode("utf-8"))
            self.assertTrue(req.full_url.endswith("/v1/messages"))
            return _FakeResp({"content": [{"type": "text", "text": "Red"}]})

        vault = _FakeVault({"noca:api.anthropic.com": "sk-ant-test"})
        prof = SimpleNamespace(noca_endpoint="https://api.anthropic.com/v1", noca_model="claude-sonnet-4-20250514")
        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(profile=prof, root=Path(tmp), vault=vault)
            png_b64 = noca._make_solid_red_png_b64()
            with mock.patch("urllib.request.urlopen", side_effect=fake_anth_chat):
                reply = mgr._llm_chat_once(
                    {"id": "claude-sonnet-4-20250514", "base_url": "https://api.anthropic.com/v1"},
                    [
                        {"role": "system", "content": "Be brief."},
                        {"role": "user", "content": [
                            {"type": "text", "text": "Color?"},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png_b64}"}},
                        ]},
                    ],
                )
        self.assertEqual(reply, "Red")
        self.assertEqual(captured_body["system"], "Be brief.")
        self.assertEqual(captured_body["messages"][0]["content"][1]["type"], "image")
        self.assertEqual(captured_body["messages"][0]["content"][1]["source"]["type"], "base64")

    def test_codex_session_reuses_daemon_and_falls_back_on_error(self):
        starts = {"n": 0}
        notes_q: list[dict] = []

        class _FakeDaemon:
            def __init__(self, _exe):
                starts["n"] += 1
                self.proc = SimpleNamespace(poll=lambda: None)

            def call(self, method, params, timeout=30.0):
                if method == "thread/start":
                    return {"thread": {"id": "th-1"}}
                if method == "turn/start":
                    notes_q.extend([
                        {"method": "item/agentMessage/delta", "params": {"threadId": "th-1", "delta": "Warm "}},
                        {"method": "item/agentMessage/delta", "params": {"threadId": "th-1", "delta": "reply"}},
                        {"method": "turn/completed", "params": {"threadId": "th-1", "turn": {"status": "completed"}}},
                    ])
                    return {"turn": {"id": "tu-1"}}
                return {}

            def next_note(self, _wait):
                return notes_q.pop(0) if notes_q else None

            def close(self):
                pass

        sess = noca_codex.CodexSession(codex_bin="/opt/homebrew/bin/codex", daemon_factory=_FakeDaemon)
        r1 = sess.chat([{"role": "user", "content": "one"}])
        r2 = sess.chat([{"role": "user", "content": "two"}])
        self.assertEqual(r1, "Warm reply")
        self.assertEqual(r2, "Warm reply")
        self.assertEqual(starts["n"], 1)  # Reused warm daemon & thread!
        sess.close()

        # DaemonError falls back transparently to chat_once
        class _DeadDaemon:
            def __init__(self, _exe):
                raise codex_daemon.DaemonError("boom")

        sess_bad = noca_codex.CodexSession(codex_bin="/opt/homebrew/bin/codex", daemon_factory=_DeadDaemon)
        with mock.patch.object(noca_codex, "chat_once", return_value="Fallback OK"):
            self.assertEqual(sess_bad.chat([{"role": "user", "content": "hi"}]), "Fallback OK")


if __name__ == "__main__":
    unittest.main()
