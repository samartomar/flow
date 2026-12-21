import os
import unittest
from unittest.mock import patch

from test_ask_stream import session, pump
from flow import refine


class DesktopRouting(unittest.TestCase):
    def test_display_turn_uses_only_the_bound_provider_and_no_window_capture(self):
        s = session()
        self.addCleanup(s.close)
        s.set_cli(refine.named("codex"))
        s.screen_mode = "always"
        class Eye:
            from unittest.mock import Mock
            native = Mock()
            installed = True
            def take(self):
                return self
            def answer(self, question, route, timeout, cancel, update):
                return "desktop reply", "codex"
            def stop(self):
                pass
        s.desktop_eye = Eye()
        with patch("flow.session.ask", return_value=("wrong route", "other")) as ordinary:
            self.assertEqual(s.ask("Look at this"), "")
            pump(s, lambda _: not s.asking)
            self.assertEqual(s.reply, "desktop reply")
            ordinary.assert_not_called()

    def test_share_only_exposes_guidance_and_does_not_accept_click_requests(self):
        from flow.desktop_ask import DesktopTurn
        from flow.deskdive import Display
        import asyncio
        turn = DesktopTurn(None, Display("1", 0, 0, 20, 20), control=False)
        self.assertEqual([spec["name"] for spec in turn.tools()], ["flow_highlight"])
        with self.assertRaises(ValueError):
            asyncio.run(turn.execute("flow_action", {"action": {"text": "do not type"}}))

    def test_installed_eye_prevents_legacy_automatic_window_capture(self):
        from flow.desktop_eye import DesktopEye
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as root:
            s = session()
            self.addCleanup(s.close)
            path = Path(root) / "deskdive"
            path.touch()
            s.desktop_eye = DesktopEye(s, None, Path(root) / "settings.json", path)
            s.screen_mode = "always"
            with patch.object(s, "window_probe") as probe:
                s.want_screen(True)
                probe.assert_not_called()
            self.assertIsNone(s.desktop_eye.take())
            self.assertTrue(s.desktop_eye.installed)

    def test_adjacent_retina_and_external_displays(self):
        from flow.desktop_mac import layout, Rect
        displays = layout([("A", False, Rect(-100, 0, 100, 90), 2),
                           ("B", True, Rect(0, 0, 110, 90), 1)])
        self.assertEqual([(d.x, d.width) for d in displays], [(-200, 200), (0, 110)])

    def test_connection_check_does_not_approve_a_replacement(self):
        import tempfile
        from pathlib import Path
        from flow.desktop_eye import verified_binary
        from flow.deskdive import Binary, DeskDiveError
        with tempfile.TemporaryDirectory() as folder:
            executable = Path(folder) / "approved"
            executable.write_text("old")
            executable.chmod(0o700)
            binary = Binary.approve(executable)
            executable.write_text("new")
            with self.assertRaises(DeskDiveError):
                verified_binary(executable, binary)


class NativeDesktop(unittest.TestCase):
    def run_turn(self, control):
        import os
        import sys
        import tempfile
        import threading
        from pathlib import Path
        from flow.desktop_ask import DesktopTurn
        from flow.deskdive import Binary, Display
        if os.name != "posix":
            self.skipTest("Mac desktop transport")
        with tempfile.TemporaryDirectory() as directory:
            def executable(name):
                path = Path(directory) / name
                source = Path(__file__).with_name(name + ".py").read_text()
                path.write_text(f"#!{sys.executable}\nMODE='ok'\n" + source)
                path.chmod(0o700)
                return path
            binary = Binary.approve(executable("fake_deskdive"))
            codex = str(executable("fake_desktop_codex"))
            turn = DesktopTurn(binary, Display("1", -2, 0, 2, 2), control=control)
            turn.bind(lambda: True, lambda: (7, 1))
            turn.ready.set()
            turn.approved.set()
            with patch.object(refine, "resolve", return_value=codex):
                answer = turn.answer("test", {}, 3, threading.Event(), None)
            self.assertEqual(answer, ("Done", "codex"))
            self.assertTrue(turn.sent)
            self.assertIsNone(turn.image)

    def test_native_share_never_grants_input(self):
        self.run_turn(False)

    def test_native_control_fences_replays_and_returns_fresh_image(self):
        self.run_turn(True)

    def test_discard_before_preview_does_not_start_a_provider(self):
        import threading
        from flow.desktop_ask import DesktopTurn
        turn = DesktopTurn(None, None, control=False)
        turn.cancelled.set()
        with patch("flow.codex_daemon.Daemon") as daemon:
            answer, reason = turn.answer("private", {}, 2, threading.Event(), None)
        self.assertIsNone(answer)
        self.assertFalse(turn.sent)
        self.assertIn("not sent", reason)
        daemon.assert_not_called()

    def test_tool_budget_stops_before_dispatch(self):
        from flow.desktop_ask import DesktopTurn
        turn = DesktopTurn(None, None, control=True)
        turn.thread, turn.turn = "eye", "one"
        turn._calls.update(str(i) for i in range(128))
        result = turn._call(dict(threadId="eye", turnId="one", callId="next", tool="flow_observe"))
        self.assertFalse(result["success"])
        self.assertTrue(turn.cancelled.is_set())

    def test_missing_guard_and_changed_focus_block_initial_send(self):
        import threading
        from flow.desktop_ask import DesktopTurn, DeskDiveError
        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        with self.assertRaises(DeskDiveError):
            turn.input_image()
        self.assertTrue(turn.cancelled.is_set())
        turn.cancelled.clear()
        turn.focus = (7, 1)
        turn.bind(lambda: True, lambda: (7, 2))
        with self.assertRaises(DeskDiveError):
            turn.input_image()
        self.assertFalse(turn.sent)

    def test_stale_focus_blocks_input(self):
        import asyncio
        import threading
        from unittest.mock import AsyncMock
        from flow.desktop_ask import DesktopTurn
        import time
        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        turn.client = AsyncMock()
        turn.bind(lambda: True, lambda: (7, 45))
        turn.focus = (7, 44)
        turn.image = object()
        turn.captured = time.monotonic()
        result = asyncio.run(turn.execute("flow_action", {"action": {"text": "no"}}))
        self.assertFalse(result["success"])
        turn.client.act.assert_not_called()

    def test_spoken_ask_and_reopened_workspace_keep_control_out_of_regular_agent(self):
        from tempfile import TemporaryDirectory
        from flow.history import ASKED, ANSWERED, make_entry
        from unittest.mock import Mock
        with TemporaryDirectory() as workspace:
            s = session()
            self.addCleanup(s.close)
            s.set_cli(refine.named("codex"))
            s.set_workspace(workspace)
            entries = [make_entry(ASKED, "prior", conv="prior", ws=workspace, cli="codex"),
                       make_entry(ANSWERED, "prior answer", conv="prior", ws=workspace,
                                  cli="codex", native_id="previous")]
            self.assertEqual(s.resume("prior", entries), "")
            eye = s.desktop_eye = Mock(installed=True)
            eye.take.return_value.answer.return_value = (None, "cancelled")
            with patch("flow.session.ask") as ordinary:
                self.assertEqual(s.ask("do this", spoken=True), "")
                pump(s, lambda _: not s.asking)
                eye.take.return_value.answer.assert_called_once()
                self.assertEqual(s.exchanges[-2]["via"], "voice")
                self.assertEqual(s.exchanges[-1]["failed"], "cancelled")
                ordinary.assert_not_called()

class DesktopTrust(unittest.TestCase):
    def test_settings_cannot_supply_their_own_trusted_digest(self):
        import tempfile
        import json
        from pathlib import Path
        from flow.desktop_eye import DesktopEye
        with tempfile.TemporaryDirectory() as folder:
            prefs = Path(folder) / "config.json"
            prefs.write_text(json.dumps({"path": str(Path(folder) / "program"), "sha256": "0" * 64}))
            eye = DesktopEye(None, None, prefs)
            self.assertIsNone(eye.binary)
            self.assertTrue(eye.installed)
            self.assertTrue(eye.read_only)

    def test_desktop_eye_defaults_to_read_only_and_preserves_explicit_false(self):
        import tempfile
        import json
        from pathlib import Path
        from flow.desktop_eye import DesktopEye, _MAC_DIGEST
        with tempfile.TemporaryDirectory() as folder:
            fresh = DesktopEye(None, None, Path(folder) / "missing.json")
            self.assertTrue(fresh.read_only)

            prefs = Path(folder) / "config.json"
            prefs.write_text(json.dumps({"path": str(Path(folder) / "deskdive"), "sha256": _MAC_DIGEST}))
            self.assertTrue(DesktopEye(None, None, prefs).read_only)

            prefs.write_text(json.dumps({
                "path": str(Path(folder) / "deskdive"),
                "sha256": _MAC_DIGEST,
                "read_only": False,
            }))
            self.assertFalse(DesktopEye(None, None, prefs).read_only)

    @unittest.skipUnless(os.name == "posix", "Mac desktop transport")
    def test_disconnect_does_not_follow_settings_symlinks(self):
        import tempfile
        from pathlib import Path
        from flow.desktop_eye import DesktopEye
        with tempfile.TemporaryDirectory() as folder:
            real = Path(folder) / "unrelated"
            real.write_text("unchanged")
            prefs = Path(folder) / "config.json"
            prefs.symlink_to(real)
            eye = DesktopEye(None, None, prefs)
            eye._disconnect()
            self.assertEqual(real.read_text(), "unchanged")


class PhysicalTakeover(unittest.IsolatedAsyncioTestCase):
    async def test_editing_invalidates_image_and_requires_fresh_resume(self):
        import asyncio
        import threading
        from unittest.mock import AsyncMock
        from flow.desktop_ask import DesktopTurn

        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        turn.bind(lambda: True, lambda: (7, 2))
        turn.image = object()
        turn.resume.set()
        turn.client = AsyncMock()
        turn.client.status.side_effect = ["paused", "paused", "running"]
        review = asyncio.create_task(turn._review("editing"))
        await asyncio.sleep(0)
        self.assertIsNone(turn.image)
        self.assertFalse(turn.resume.is_set())
        self.assertFalse((await turn.execute("flow_action", {"action": {"text": "no"}}))["success"])
        turn.client.act.assert_not_called()
        async with asyncio.timeout(2):
            while turn.status != "Paused":
                await asyncio.sleep(.01)
            turn.client.resume.assert_not_called()
            turn.resume.set()
            await review
        turn.client.resume.assert_awaited_once()
        self.assertIsNone(turn.image)

    async def test_native_resume_alone_keeps_flow_paused(self):
        import asyncio
        import threading
        from unittest.mock import AsyncMock
        from flow.desktop_ask import DesktopTurn

        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        turn.bind(lambda: True, lambda: (7, 2))
        turn.client = AsyncMock()
        turn.client.status.return_value = "running"
        task = asyncio.create_task(turn._review("editing"))
        async with asyncio.timeout(2):
            while turn.status != "Paused":
                await asyncio.sleep(.01)
            self.assertTrue(turn.pause.is_set())
            self.assertFalse(task.done())
            self.assertFalse((await turn.execute("flow_observe", {}))["success"])
            turn.client.observe.assert_not_called()
            turn.resume.set()
            await task
        turn.client.resume.assert_not_awaited()
        self.assertFalse(turn.pause.is_set())

    async def test_disappearing_display_cannot_leave_pending_grant(self):
        from unittest.mock import Mock
        from flow.desktop_eye import DesktopEye
        from flow.deskdive import Display, DeskDiveError
        eye = DesktopEye.__new__(DesktopEye)
        eye.enabled = True
        eye.installing = False
        eye.binary = object()
        eye.local = True
        eye.active = eye.pending = None
        eye.session = Mock(asking=False, screen_mode="click")
        eye._render = Mock()
        with patch("flow.desktop_mac.displays", side_effect=DeskDiveError("removed")):
            eye.arm(Display("2", 0, 0, 900, 800), True)
        self.assertIsNone(eye.pending)
        eye._render.assert_called_once()

    async def test_manual_pause_blocks_before_poll_and_resume_needs_new_image(self):
        import asyncio
        import threading
        from unittest.mock import AsyncMock
        from flow.desktop_ask import DesktopTurn

        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        turn.bind(lambda: True, lambda: (7, 2))
        turn.client = AsyncMock()
        turn.client.status.return_value = "running"
        turn.image = object()
        turn.pause.set()
        action = {"action": {"text": "old"}}
        self.assertFalse((await turn.execute("flow_action", action))["success"])
        review = asyncio.create_task(turn._review("running"))
        await asyncio.sleep(0)
        self.assertEqual(turn.status, "Paused")
        self.assertIsNone(turn.image)
        turn.resume.set()
        await asyncio.wait_for(review, 2)
        self.assertFalse(turn.pause.is_set())
        self.assertFalse((await turn.execute("flow_action", action))["success"])
        turn.client.resume.assert_not_awaited()
        turn.client.act.assert_not_called()
        await turn._capture()
        turn.client.observe.assert_awaited_once()

    async def test_manual_pause_does_not_override_native_takeover(self):
        import asyncio
        import threading
        from unittest.mock import AsyncMock
        from flow.desktop_ask import DesktopTurn

        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        turn.bind(lambda: True, lambda: (7, 2))
        turn.client = AsyncMock()
        turn.client.status.side_effect = ["paused", "running"]
        turn.pause.set()
        task = asyncio.create_task(turn._review("paused"))
        await asyncio.sleep(0)
        turn.resume.set()
        await asyncio.wait_for(task, 2)
        turn.client.resume.assert_awaited_once()
        self.assertFalse(turn.pause.is_set())


class PickerLifecycle(unittest.TestCase):
    def test_second_click_dismisses_unarmed_picker(self):
        from unittest.mock import Mock
        from flow.desktop_eye import DesktopEye
        eye = DesktopEye.__new__(DesktopEye)
        eye.enabled = True
        eye.binary = Mock()
        eye.installing = False
        eye.dialog = eye.pending = eye.active = eye.root = None
        eye._render = Mock()
        with patch("flow.desktop_eye.tk.Toplevel") as create:
            eye.open()
            self.assertEqual(eye.label, "Close picker")
            create.return_value.attributes.assert_not_called()
            eye.open()
            create.return_value.destroy.assert_called_once()
            self.assertEqual(eye.label, "Display")
            self.assertIsNone(eye.pending)

    def test_call_handles_execute_timeout_without_spinning(self):
        import threading
        from flow.desktop_ask import DesktopTurn
        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        turn.thread, turn.turn = "eye", "one"
        async def boom(_name, _args):
            raise TimeoutError("rpc timed out")
        turn.execute = boom
        import asyncio
        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True)
        t.start()
        try:
            turn._loop = loop
            reply = turn._call(dict(threadId="eye", turnId="one", callId="c1", tool="flow_observe"))
            self.assertFalse(reply["success"])
        finally:
            loop.call_soon_threadsafe(loop.stop)
            t.join(timeout=2)
            loop.close()

    def test_flow_observe_waits_for_transient_review_and_answer_skips_3s_fadeout_wait(self):
        import asyncio
        import threading
        import time
        from unittest.mock import AsyncMock
        from flow.desktop_ask import DesktopTurn
        from flow.deskdive import Display, Observation

        turn = DesktopTurn(None, Display("1", 0, 0, 2, 2), control=True)
        turn._halt = threading.Event()
        turn.bind(lambda: True, lambda: (7, 1))
        turn.client = AsyncMock()
        shot = Observation(2, 2, b"\x89PNG\r\n\x1a\n")
        turn.client.observe.return_value = shot
        turn._reviewing = True

        async def clear_soon():
            await asyncio.sleep(0.06)
            turn._reviewing = False

        async def run_obs():
            asyncio.create_task(clear_soon())
            return await turn.execute("flow_observe", {})

        res = asyncio.run(run_obs())
        self.assertTrue(res["success"])

        turn.marked = time.monotonic()
        turn.ready.set()
        turn.local = True
        with patch("flow.desktop_ask.DeskDive") as dd_cls, \
                patch("flow.desktop_local.prepare", AsyncMock()), \
                patch("flow.desktop_local.answer", AsyncMock(return_value=("ok", "ollama"))):
            dd_cls.return_value.__aenter__ = AsyncMock(return_value=turn.client)
            dd_cls.return_value.__aexit__ = AsyncMock(return_value=False)
            started = time.monotonic()
            ans = turn.answer("q", {}, 5, threading.Event(), None)
            elapsed = time.monotonic() - started
        self.assertEqual(ans, ("ok", "ollama"))
        self.assertLess(elapsed, 1.0)


class DesktopControlSafeguards(unittest.IsolatedAsyncioTestCase):
    def _turn(self, *, question="check the editor", target_app=("Notes", 101)):
        import threading
        import time
        from unittest.mock import AsyncMock
        from flow.desktop_ask import DesktopTurn
        from flow.deskdive import ActionResult

        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        turn.question = question
        turn.target_app = target_app
        turn.bind(lambda: True, lambda: (101, 1))
        turn.focus = (101, 1)
        turn.image = object()
        turn.captured = time.monotonic()
        turn.client = AsyncMock()
        turn.client.status.return_value = "running"
        turn.client.act.return_value = ActionResult("verified", "uncertain")
        turn.client.semantic.return_value = ActionResult("executed", None)
        return turn

    async def test_target_app_blocks_cross_app_semantic_and_app_switch_chords(self):
        turn = self._turn()
        res1 = await turn.execute("flow_semantic", {
            "intent": "launch_app", "target": "Terminal", "expected_effect": "opened",
        })
        self.assertFalse(res1["success"])
        turn.client.semantic.assert_not_called()

        turn.image = object()
        res2 = await turn.execute("flow_semantic", {
            "intent": "focus_window", "target": "Safari", "expected_effect": "focused",
        })
        self.assertFalse(res2["success"])
        turn.client.semantic.assert_not_called()

        for chord in (["Command", "Tab"], ["cmd", "space"], ["ctrl", "up"]):
            turn.image = object()
            res = await turn.execute("flow_action", {"action": {"key": {"chord": chord}}})
            self.assertFalse(res["success"], chord)
        turn.client.act.assert_not_called()

        turn.image = object()
        ok = await turn.execute("flow_semantic", {
            "intent": "focus_window", "target": "Notes", "expected_effect": "focused",
        })
        self.assertTrue(ok["success"])
        turn.client.semantic.assert_awaited_once()

    async def test_unrequested_open_url_and_launch_app_require_local_resume(self):
        import asyncio
        turn = self._turn(question="summarize this window", target_app=None)

        async def resume_soon():
            while not turn.pause.is_set():
                await asyncio.sleep(0.01)
            self.assertTrue(turn.status.startswith("Paused"))
            turn.resume.set()

        task = asyncio.create_task(resume_soon())
        res = await asyncio.wait_for(turn.execute("flow_semantic", {
            "intent": "open_url", "target": "https://example.com/docs", "expected_effect": "opened",
        }), 2.0)
        await task
        self.assertTrue(res["success"])
        self.assertIn(("open_url", "https://example.com/docs"), turn._approved_semantics)

        turn2 = self._turn(question="open example.com docs", target_app=None)
        res2 = await turn2.execute("flow_semantic", {
            "intent": "open_url", "target": "https://example.com/docs", "expected_effect": "opened",
        })
        self.assertTrue(res2["success"])
        self.assertFalse(turn2.pause.is_set())

    async def test_mutating_call_budget_blocks_past_limit(self):
        from flow.desktop_ask import DesktopTurn
        turn = self._turn(target_app=None)
        turn._mutating_calls = DesktopTurn.MAX_MUTATING_CALLS
        res = await turn.execute("flow_action", {"action": {"text": "blocked"}})
        self.assertFalse(res["success"])
        turn.client.act.assert_not_called()
