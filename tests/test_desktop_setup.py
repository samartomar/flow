import os
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from flow import desktop_local as local
from flow.desktop_eye import DesktopEye, _MAC_DIGEST
from flow.deskdive import Binary


class Setup(unittest.IsolatedAsyncioTestCase):
    async def test_loopback_model_listing(self):
        with patch.object(local, "_request", return_value={"data": [
            {"id": "vision"}, {"id": "text", "vision": False},
            {"id": "remote", "remote_host": "example.org"}]}) as request:
            self.assertEqual(await local.discover(18869), ["vision"])
            for port in ("localhost", True, 0, 65536):
                with self.assertRaises(local.LocalError):
                    await local.discover(port)
            request.assert_awaited_once_with("models", None, port=18869, prefix="/v1/", timeout=5)

    async def test_reject_input_from_vision_probe(self):
        reply = {"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"op": "text", "value": "blue"})}}]}
        with patch.object(local, "_request", return_value=reply):
            with self.assertRaises(local.LocalError):
                await local.verify_api((18869, "vision"))

    def test_restart_requires_new_consent_and_readiness(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "desktop.json"
            eye = DesktopEye(None, None, path)
            eye.binary = Binary(eye.candidate, _MAC_DIGEST)
            eye.endpoint = (18869, "vision")
            eye.local = True
            eye._save()
            saved = DesktopEye(None, None, path)
            self.assertEqual(saved.endpoint, eye.endpoint)
            self.assertFalse(saved.ready)
            self.assertIsNone(saved.pending)

    @patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_controls(self):
        from test_ui_compact import pill
        from flow.session import CONVERSE, DICTATE
        p = pill(_split=True, _hovering=True)
        p.session.flow_window = object()
        eye = p.session.desktop_eye = SimpleNamespace(ready=False, binary=True, native_enabled=True, local=False, available=True)
        def hit(x):
            return p._split_hit(SimpleNamespace(x=p.dev(p._row_x()+x), y=p.dev(p._capsule_off+16)))
        p._shell_w = 192
        p._hover_part = "notes"
        self.assertEqual(p._tooltip_left(60), 124)
        self.assertEqual(p._group_inset(), 21)
        self.assertEqual([hit(x + 21) for x in (12, 34, 70, 103, 130, 174)],
                         [DICTATE, "pin", CONVERSE, CONVERSE+"-menu", "notes", ""])
        eye.ready = True
        self.assertEqual(p._tooltip_left(60), 103)
        self.assertEqual(p._group_inset(), 0)
        self.assertEqual(hit(174), "desktop")
        with patch("flow.pill_menu.deskdive_mark") as mark:
            p._draw_desktop_groups(p.paint, 0, 0)
            mark.assert_called_once_with(p.paint, 174, 17)
            eye.available = False
            self.assertEqual(hit(174), "")
            p._draw_desktop_groups(p.paint, 0, 0)
            mark.assert_called_once()

    async def test_api_answer_and_control_use_distinct_schemas(self):
        from unittest.mock import Mock
        from flow.desktop_ask import DesktopTurn
        turn = DesktopTurn(None, None, control=False, local=True)
        turn.engine = "local-api"
        turn.endpoint = (18869, "vision")
        turn.input_image = lambda: "data:image/png;base64,YQ=="
        turn._check = Mock()
        reply = {"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"op": "answer", "value": "report", "x": 0, "y": 0})}}]}
        with patch.object(local, "_request", return_value=reply) as request:
            self.assertEqual(await local.answer(turn, "read"), ("report", "local-api"))
            payload = request.call_args.args[1]
            self.assertEqual(payload["model"], "vision")
            self.assertEqual(request.call_args.kwargs["port"], 18869)
            self.assertNotIn("text", payload["response_format"]["json_schema"]["schema"]["properties"]["op"]["enum"])
            reply["choices"][0]["message"]["content"] = json.dumps({"op": "text", "value": "report"})
            with self.assertRaises(local.LocalError):
                await local.answer(turn, "read")

    def test_switching_to_ollama_keeps_splash_available_after_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "desktop.json"
            eye = DesktopEye(None, None, path)
            eye.binary = Binary(eye.candidate, _MAC_DIGEST)
            eye.saved_api = eye.endpoint = (18869, "vision")
            with patch.object(eye, "probe"):
                eye.select_provider(0)
            restored = DesktopEye(None, None, path)
            self.assertTrue(restored.local)
            self.assertIsNone(restored.endpoint)
            self.assertEqual(restored.saved_api, eye.saved_api)
            with patch.object(restored, "probe"):
                restored.select_provider(2)
            self.assertEqual(restored.endpoint, eye.saved_api)
            self.assertIsNone(restored.pending)

    def test_start_submits_one_task_and_activates_selected_app(self):
        from unittest.mock import Mock
        session = Mock(asking=False, screen_mode="click", flow_window=None)
        eye = DesktopEye(session, None)
        eye.binary = eye.dialog = object()
        eye.task = Mock()
        eye.task.get.return_value = "  Check the editor  "
        app = ("Editor", 57)
        def arm(*args):
            eye.pending = object()
        def submit(question):
            eye.active, eye.pending = eye.pending, None
            return ""
        session.ask.side_effect = submit
        with patch.object(eye, "arm", side_effect=arm) as grant, \
                patch("flow.desktop_mac.running_apps", return_value=[app]), \
                patch("flow.desktop_eye.mac_activate") as activate:
            eye.start_task("display", True, app)
            eye.start_task("display", True, app)
            grant.assert_called_once_with("display", True, app)
            session.ask.assert_called_once_with("Check the editor")
            activate.assert_called_once_with(57)

    def test_empty_or_unavailable_target_never_submits(self):
        from unittest.mock import Mock
        session = Mock(asking=False, screen_mode="click", flow_window=None)
        eye = DesktopEye(session, None)
        eye.binary = eye.dialog = object()
        eye.task = Mock()
        with patch.object(eye, "_render"), patch("flow.desktop_mac.running_apps", return_value=[]):
            for value in ("  ", "Check the editor"):
                eye.task.get.return_value = value
                eye.start_task("display", True, ("Editor", 57))
        session.ask.assert_not_called()
        self.assertIsNone(eye.pending)

    def test_native_pill_bypasses_ask_and_uses_saved_local_model(self):
        from unittest.mock import Mock
        session = Mock(screen_mode="click", asking=False)
        session.post.side_effect = lambda cb: cb()
        with tempfile.TemporaryDirectory() as folder:
            eye = DesktopEye(session, None, Path(folder) / "prefs")
        eye.ready = eye.native_enabled = eye.talkback = True
        eye.local = False  # Ask is on Codex
        eye.binary = object()
        eye.endpoint = (18870, "Qwen")
        notify = Mock()
        with patch("flow.desktop_eye.verified_binary", return_value=eye.binary), \
                patch.object(eye.native, "launch") as launch:
            eye.open_desktop(notify)
            binary, endpoint, speech, reply, finished = launch.call_args.args
            self.assertEqual(endpoint, eye.endpoint)
            self.assertIs(binary, eye.binary)
            notify.assert_called_once_with("DeskDive · Splash · Mic off · Type in the top bar")
            reply("Hello")
            session.speaker.say.assert_called_once_with("Hello")
            session.ask.assert_not_called()
            session.flow_window.view.capture_input.assert_not_called()
            self.assertIsNone(eye.dialog)

    def test_profile_uses_local_endpoints_and_escapes_model(self):
        import tomllib
        from flow.desktop_native import profile
        ollama = tomllib.loads(profile())
        self.assertEqual(ollama["profiles"]["local"]["adapter"], "ollama")
        self.assertEqual(ollama["routing"]["motor"], "direct")
        name = 'a"b'
        splash = tomllib.loads(profile((18870, name), 8080))
        self.assertEqual(splash["profiles"]["local"]["model"], name)
        self.assertEqual(splash["profiles"]["local"]["endpoint"], "http://127.0.0.1:18870/v1")
        self.assertEqual(splash["profiles"]["voice"]["adapter"], "openai-transcribe")

    def test_duplicate_launch_and_changed_binary(self):
        from unittest.mock import Mock
        eye = DesktopEye(Mock(screen_mode="click"), None)
        eye.ready = eye.native_enabled = True
        eye.binary = object()
        with patch.object(eye.native, "running", side_effect=[True, False]), \
                patch.object(eye.native, "launch") as launch, \
                patch("flow.desktop_eye.verified_binary", side_effect=OSError):
            eye.open_desktop(Mock())
            eye.open_desktop(Mock())
            launch.assert_not_called()
            self.assertFalse(eye.ready)

    @unittest.skipUnless(os.name == "posix", "Mac desktop transport")
    def test_native_reply_preserves_multiple_lines(self):
        import os
        from flow.desktop_native import _responses
        read, write = os.pipe()
        with os.fdopen(write, "wb") as sender:
            sender.write("hello\nworld ✓\n".encode())
        with os.fdopen(read, "rb") as receiver:
            self.assertEqual(list(_responses(receiver)), ["hello\nworld ✓"])

    def test_switch_to_codex_keeps_native_splash(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "prefs"
            eye = DesktopEye(Mock(screen_mode="click"), None, settings)
            eye.binary = Binary(eye.candidate, _MAC_DIGEST)
            eye.saved_api = (18870, "test")
            eye.talkback = True
            with patch.object(eye, "probe"):
                eye.select_provider(2)
                eye.select_provider(1)
            restored = DesktopEye(None, None, settings)
            self.assertFalse(restored.local)
            self.assertTrue(restored.native_enabled)
            self.assertTrue(restored.talkback)
            self.assertEqual(restored.endpoint, eye.saved_api)

    @patch("flow.ui_compact.sys.platform", "darwin")
    def test_third_pill_release_goes_directly_to_native_launcher(self):
        from test_ui_compact import pill
        from unittest.mock import Mock
        p = pill(_split=True, _hovering=True)
        p.session.flow_window = object()
        p.session.desktop_eye = Mock(ready=True, binary=True, native_enabled=True, available=True)
        p._split_press = p._split_hit(SimpleNamespace(
            x=p.dev(p._row_x()+174), y=p.dev(p._capsule_off+16)))
        p._press_at, p._press_moved = None, False
        p._open_library, p._mac_trace_press = Mock(), Mock()
        p._on_release()
        p.session.desktop_eye.open_desktop.assert_called_once_with(p._say)
        p._open_library.assert_not_called()
        p.session.desktop_eye.open.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "Mac desktop transport")
    def test_native_process_lifetime_and_cleanup(self):
        import os
        from threading import Event
        from unittest.mock import Mock
        from flow.desktop_native import NativeSession
        native = NativeSession()
        done = Event()
        child = Mock()
        child.poll.return_value = None
        reader, writer = os.pipe()
        import io
        child.stderr = io.BytesIO()
        child.stdout = os.fdopen(reader, "rb")
        child.wait.return_value = 0
        reply = Mock()
        def spawn(*args, stdin, **kwargs):
            self.assertTrue(os.isatty(stdin))
            child.console = os.fdopen(os.dup(stdin), "rb")
            self.addCleanup(child.console.close)
            return child

        with patch("flow.desktop_native.subprocess.Popen", side_effect=spawn) as launch:
            binary = SimpleNamespace(path=Path("/example/DeskDive"))
            self.assertTrue(native.launch(binary, None, None, reply, lambda status: done.set()))
            with os.fdopen(writer, "wb") as sender:
                command = launch.call_args.args[0]
                self.assertEqual(command[:3], [str(binary.path), "run", "--config"])
                self.assertEqual(len(command), 4)
                path = Path(command[-1])
                self.assertTrue(path.exists())
                self.assertFalse(native.launch(binary, None, None, reply, None))
                sender.write(b"Native response\n")
                native.stop()
                import select
                self.assertTrue(select.select([child.console], [], [], 1)[0])
                self.assertEqual(child.console.readline(), b"quit\n")
            self.assertTrue(done.wait(3))
            reply.assert_called_once_with("Native response")
            self.assertFalse(path.exists())

    @unittest.skipUnless(os.name == "posix", "Mac desktop transport")
    def test_native_scrubs_env_and_escalates_stop_to_sigkill_and_cleans_on_error(self):
        import io
        import signal
        import subprocess
        from unittest.mock import Mock
        from flow.desktop_native import NativeSession, profile
        import tomllib

        for tricky in ('a\\b"c\nd', 'tab\there'):
            cfg = tomllib.loads(profile((18870, tricky), 8080))
            self.assertEqual(cfg["profiles"]["local"]["model"], tricky)

        native = NativeSession()
        child = Mock()
        child.pid = 424242
        child.poll.return_value = None
        reader, writer = os.pipe()
        child.stderr = io.BytesIO()
        child.stdout = os.fdopen(reader, "rb")
        child.wait.side_effect = [
            subprocess.TimeoutExpired("deskdive", 1.5),
            subprocess.TimeoutExpired("deskdive", 1.5),
            0,
            0,
        ]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-secret", "HOME": "/tmp/h"}, clear=False), \
                patch("flow.desktop_native.subprocess.Popen", return_value=child) as launch, \
                patch("flow.desktop_native.os.killpg") as killpg:
            binary = SimpleNamespace(path=Path("/example/DeskDive"), sha256="x")
            self.assertTrue(native.launch(binary, None, None, Mock(), Mock()))
            env = launch.call_args.kwargs["env"]
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertEqual(env["NO_PROXY"], "127.0.0.1,localhost")
            config_path = Path(launch.call_args.args[0][-1])
            native.stop()
            child.terminate.assert_called_once()
            killpg.assert_called_once_with(424242, signal.SIGKILL)
            self.assertFalse(config_path.exists())
            os.close(writer)

        bad_child = Mock()
        bad_child.wait.return_value = 0
        with patch("flow.desktop_native.subprocess.Popen", return_value=bad_child), \
                patch("flow.desktop_native.os.fdopen", side_effect=OSError("fdopen failed")), \
                patch("flow.desktop_native.os.close") as close_fd:
            with self.assertRaises(OSError):
                NativeSession().launch(SimpleNamespace(path=Path("/x"), sha256="x"), None, None, Mock(), Mock())
            bad_child.terminate.assert_called_once()
            self.assertGreaterEqual(close_fd.call_count, 2)

    def test_target_app_enforcement_stop_reentrancy_and_bar_visibility(self):
        import tkinter as tk
        from unittest.mock import Mock
        from flow.deskdive import DeskDiveError, Display
        display = Display("2", 100, 50, 1200, 800)
        child_win = Mock(spec=tk.Toplevel)
        child_win.winfo_viewable.return_value = True
        child_win.attributes.return_value = 1.0
        root = Mock(winfo_children=Mock(return_value=[child_win]))
        session = Mock(asking=False, screen_mode="click", conversation="c", workspace="w",
                       flow_window=Mock(view=Mock(capture_input=Mock(return_value="")), library_mode="ask"))
        session.stop_ask.side_effect = lambda: eye.stop()
        eye = DesktopEye(session, root)
        eye.binary = Mock()
        eye.local = True
        bar = Mock(winfo_screenwidth=Mock(return_value=1920), winfo_screenheight=Mock(return_value=1080))
        with patch("flow.desktop_mac.displays", return_value=[display]), \
                patch("flow.desktop_mac.screen_bounds", return_value=(100, 50, 1200, 800)):
            with patch("flow.desktop_eye.tk.Toplevel", return_value=bar), \
                    patch("flow.desktop_eye.ttk.Label"), patch("flow.desktop_eye.ttk.Button"):
                eye.arm(display, True, ("Editor", 57))
            bar.geometry.assert_called_once_with("+760+745")
            turn = eye.pending
            turn.question = "help me"
            with patch("flow.desktop_mac.focus", return_value=(99, 1)):
                with self.assertRaises(DeskDiveError):
                    turn._target()
            with patch("flow.desktop_mac.focus", return_value=(57, 1)):
                self.assertEqual(turn._target(), (57, 1))
            eye.take()
            root.attributes.assert_not_called()
            child_win.attributes.assert_called_with("-alpha", 0)
            eye.stop()
            session.stop_ask.assert_called_once()
            session.flow_window.view.set_capture_input.assert_called_once_with("help me")
