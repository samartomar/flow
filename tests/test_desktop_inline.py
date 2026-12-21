import asyncio
from pathlib import Path
from queue import Queue
import socket
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flow import desktop_local, desktop_release, desktop_splash
from flow.desktop_eye import DesktopEye
from flow.deskdive import Binary


class InlineSetup(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        folder = Path(root.name)
        self.queue = Queue()
        self.session = SimpleNamespace(post=self.queue.put, screen_mode="click")
        self.eye = DesktopEye(self.session, None, folder / "prefs", folder / "deskdive")
        self.eye.candidate.touch()
        self.eye.binary = Binary(self.eye.candidate, desktop_release.DIGEST)
        self.eye.probe = lambda: None

    def change(self, action, **values):
        result = self.eye.inline.change(dict(action=action, **values))
        if result["busy"]:
            self.queue.get(timeout=3)()
        return self.eye.inline.snapshot()

    def test_inline_connection_persists_without_opening_a_dialog(self):
        self.eye.binary = None
        with patch("flow.desktop_eye.verified_binary", return_value=Binary(
                self.eye.candidate, desktop_release.DIGEST)), patch.object(Binary, "check"):
            self.assertEqual(self.change("connect")["version"], desktop_release.VERSION)
        with patch.object(desktop_local, "discover", side_effect=[[], ["Swift"]]), \
                patch.object(desktop_local, "verify_api") as verify:
            self.assertEqual(self.change("splash")["port"], 8000)
            with self.assertRaises(ValueError):
                self.change("test", port=8000, model="unlisted")
            self.change("test", port=8000, model="Swift")
            verify.assert_awaited_once_with((8000, "Swift"))
        self.change("voice", on=True)
        self.change("talkback", on=True)
        self.change("ask_local", on=False)
        saved = DesktopEye(self.session, None, self.eye.settings)
        self.assertEqual(saved.endpoint, (8000, "Swift"))
        self.assertFalse(saved.local)
        self.assertTrue(saved.native_enabled and saved.talkback and saved.flow_voice)
        self.assertIsNone(saved.dialog)

    def test_failed_test_does_not_replace_existing_model(self):
        self.eye.endpoint = (18870, "Swift")
        with patch.object(desktop_local, "discover", return_value=["tiny"]), \
                patch.object(desktop_local, "verify_api", side_effect=ValueError):
            self.change("discover", port=11434)
            result = self.change("test", port=11434, model="tiny")
        self.assertIn("failed", result["notice"])
        self.assertEqual(result["endpoint"], (18870, "Swift"))
        self.assertFalse(self.eye.settings.exists())

    def test_splash_discovery_does_not_install_or_contact_unrelated_models(self):
        other = {"data": [{"id": "other", "owned_by": "other"}]}
        with patch.object(desktop_local, "_request", return_value=other), \
                patch.object(desktop_splash, "install") as install:
            self.assertTrue(self.change("splash")["missing"])
            install.assert_not_called()

    def test_install_only_on_explicit_action_and_recheck_server_first(self):
        with patch.object(desktop_splash, "find", side_effect=[None, None, (8000, ["Swift"])]), \
                patch.object(desktop_splash, "install", return_value=True) as install, \
                patch.object(desktop_splash, "BREW") as brew, patch.object(desktop_splash, "CLI") as cli:
            brew.is_file.return_value = True
            cli.is_file.return_value = False
            self.change("splash")
            self.assertIn("Splash installed", self.change("install-splash")["notice"])
            install.assert_called_once_with()
            cli.is_file.return_value = True
            with patch.object(self.eye.inline.splash, "start") as start:
                self.assertEqual(self.change("start-splash")["models"], ["Swift"])
                start.assert_not_called()

    def test_off_prevents_setup(self):
        self.change("enabled", on=False)
        with self.assertRaises(ValueError):
            self.change("discover", port=11434)

    def test_homebrew_install_uses_only_the_splash_formula(self):
        with patch.object(desktop_splash, "BREW") as brew, \
                patch.object(desktop_splash, "CLI") as cli, patch("subprocess.run") as run:
            brew.is_file.return_value = True
            cli.is_file.side_effect = [False, True]
            run.return_value.returncode = 0
            self.assertTrue(desktop_splash.install())
            self.assertEqual(run.call_args.args[0], [
                str(brew), "install", "incoai/tap/splash",
            ])

    def test_start_reports_an_occupied_port_before_launching_a_download(self):
        with socket.socket() as listener, patch.object(desktop_splash, "find", return_value=None), \
                patch.object(desktop_splash, "CLI") as cli, patch("subprocess.Popen") as launch:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with patch.object(desktop_splash, "PORT", listener.getsockname()[1]):
                cli.is_file.return_value = True
                self.change("splash")
                state = self.change("start-splash")
            launch.assert_not_called()
            self.assertTrue(state["missing"])
            self.assertIn("already in use", state["notice"])

    def test_start_waits_for_its_own_model_on_the_managed_port(self):
        with patch.object(desktop_splash, "find", side_effect=[None, None, (18870, ["Other"])]), \
                patch.object(desktop_splash, "CLI") as cli, patch("asyncio.sleep"), \
                patch.object(self.eye.inline.splash, "start") as start, \
                patch.object(desktop_local, "discover", side_effect=[[], [desktop_splash.MODEL]]) as discover:
            cli.is_file.return_value = True
            start.return_value.poll.return_value = None
            self.change("splash")
            state = self.change("start-splash")
        self.assertEqual((state["port"], state["models"]), (8000, [desktop_splash.MODEL]))
        self.assertEqual(discover.await_count, 2)

    def test_long_download_releases_settings_and_can_be_rediscovered(self):
        with patch.object(desktop_splash, "find", side_effect=[None, None, None, (8000, [desktop_splash.MODEL])]), \
                patch.object(desktop_splash, "CLI") as cli, patch("asyncio.sleep"), \
                patch.object(self.eye.inline.splash, "start") as start, \
                patch.object(desktop_local, "discover", return_value=[]):
            cli.is_file.return_value = True
            self.change("splash")
            child = self.eye.inline.splash.process = start.return_value
            child.poll.return_value = None
            for action in ("start-splash", "splash"):
                state = self.change(action)
                self.assertFalse(state["busy"])
                self.assertFalse(state["missing"])
                self.assertIn("background", state["notice"])
            self.assertEqual(self.change("splash")["models"], [desktop_splash.MODEL])
            start.assert_called_once()
            child.terminate.assert_not_called()

    def test_only_stop_the_server_started_by_flow(self):
        with patch.object(desktop_splash, "CLI") as cli, \
                patch("subprocess.Popen") as launch, patch("socket.socket"):
            cli.is_file.return_value = True
            child = launch.return_value
            child.poll.return_value = None
            child.wait.side_effect = [subprocess.TimeoutExpired("splash", 6), 0]
            server = desktop_splash.Server()
            self.assertIs(server.start(), server.start())
            launch.assert_called_once()
            self.assertIn("127.0.0.1", launch.call_args.args[0])
            server.stop()
            child.terminate.assert_called_once()
            child.kill.assert_called_once()
            self.assertEqual(child.wait.call_count, 2)
            with self.assertRaises(RuntimeError):
                server.start()

    def test_ollama_2b_reaches_native_launcher(self):
        from unittest.mock import Mock
        from flow.desktop_native import profile
        import tomllib
        model = "qwen3-vl:2b"
        with patch.object(desktop_local, "discover", return_value=[model]), patch.object(desktop_local, "verify_api"):
            self.change("discover", port=11434)
            state = self.change("test", port=11434, model=model)
        self.assertEqual(state["provider"], "Ollama")
        saved = DesktopEye(self.session, None, self.eye.settings)
        saved.ready = True
        with patch("flow.desktop_eye.verified_binary"), patch.object(saved.native, "launch") as launch:
            saved.open_desktop(Mock())
            config = tomllib.loads(profile(launch.call_args.args[1]))
        self.assertEqual(config["profiles"]["local"]["model"], model)
        self.assertEqual(config["profiles"]["local"]["adapter"], "ollama")

    def test_only_flow_managed_splash_restarts_offline(self):
        endpoint = (8000, desktop_splash.MODEL)
        for managed in (False, True):
            with patch.object(self.eye.inline.splash, "running", return_value=managed):
                self.eye.use_verified_model(endpoint)
            saved = DesktopEye(self.session, None, self.eye.settings)
            self.assertEqual(saved.managed_splash, managed)
            self.assertEqual(saved.provider_label, "Splash")
        with patch.object(saved.inline.splash, "start") as start, patch("asyncio.sleep"), \
                patch.object(desktop_local, "discover", side_effect=[desktop_local.LocalError(), [endpoint[1]]]):
            self.assertTrue(asyncio.run(saved.inline.restore_splash()))
            start.assert_called_once_with(offline=True)

    def test_managed_splash_can_restart_again_after_a_successful_restart(self):
        self.eye.managed_splash = True
        for _ in range(2):
            with patch.object(self.eye.inline.splash, "start") as start, patch("asyncio.sleep"), \
                    patch.object(desktop_local, "discover",
                                 side_effect=[desktop_local.LocalError(), [desktop_splash.MODEL]]):
                self.assertTrue(asyncio.run(self.eye.inline.restore_splash()))
                start.assert_called_once_with(offline=True)

    def test_settings_change_resets_restore_attempted_and_snapshot_uses_cached_paths(self):
        self.eye.inline.restore_attempted = True
        self.eye.use_verified_model((8000, desktop_splash.MODEL))
        self.assertFalse(self.eye.inline.restore_attempted)
        self.eye.inline.restore_attempted = True
        self.eye.select_provider(0)
        self.assertFalse(self.eye.inline.restore_attempted)
        with patch.object(Path, "is_file", side_effect=AssertionError("unexpected stat")):
            snap = self.eye.inline.snapshot()
            self.assertTrue(snap["found"])
            _ = self.eye.installed
            _ = self.eye.available

    def test_splash_server_scrubs_env_and_captures_stderr(self):
        import io
        import os
        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret", "HOME": "/tmp/home"}, clear=False), \
                patch.object(desktop_splash, "CLI") as cli, \
                patch("subprocess.Popen") as launch, patch("socket.socket"):
            cli.is_file.return_value = True
            child = launch.return_value
            child.poll.return_value = None
            child.stderr = io.BytesIO(b"warning\nfatal: port busy\n")
            server = desktop_splash.Server()
            server.start()
            env = launch.call_args.kwargs["env"]
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertEqual(env["NO_PROXY"], "127.0.0.1,localhost")
            self.assertEqual(env["HF_HUB_DISABLE_TELEMETRY"], "1")
            for _ in range(50):
                if server.last_error() == "fatal: port busy":
                    break
                import time
                time.sleep(0.01)
            self.assertEqual(server.last_error(), "fatal: port busy")

    def test_splash_install_scrubs_env_and_restore_catches_timeout(self):
        import asyncio
        import os

        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret", "HOME": "/tmp/home"}, clear=False), \
                patch.object(desktop_splash, "BREW") as brew, \
                patch.object(desktop_splash, "CLI", Path("/nonexistent/splash")), \
                patch("subprocess.run") as run:
            brew.is_file.return_value = True
            run.return_value.returncode = 1
            self.assertFalse(desktop_splash.install())
        env = run.call_args.kwargs["env"]
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertEqual(env["HOMEBREW_NO_AUTO_UPDATE"], "1")
        self.assertEqual(env["NONINTERACTIVE"], "1")
        self.assertEqual(env["HF_HUB_DISABLE_TELEMETRY"], "1")

        # restore_splash treats TimeoutError like LocalError and proceeds to start splash.
        self.eye.enabled = True
        self.eye.managed_splash = True
        with patch("flow.desktop_local.discover", side_effect=[TimeoutError(), [desktop_splash.MODEL]]), \
                patch.object(self.eye.inline.splash, "running", return_value=False), \
                patch.object(self.eye.inline.splash, "start") as start_splash, \
                patch("asyncio.sleep", return_value=None):
            ok = asyncio.run(self.eye.inline.restore_splash())
        self.assertTrue(ok)
        start_splash.assert_called_once_with(offline=True)

    def test_verified_tool_and_offline_env_guards(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tool = root / "splash"
            tool.write_text("#!/bin/sh\n", encoding="utf-8")
            os.chmod(tool, 0o700)
            self.assertTrue(desktop_splash._verified_tool(tool))

            link = root / "splash-link"
            try:
                link.symlink_to(tool)
            except OSError:
                self.skipTest("symlinks unavailable")
            self.assertFalse(desktop_splash._verified_tool(link))
            with patch.object(desktop_splash, "CLI", link), \
                    patch("subprocess.Popen") as launch:
                with self.assertRaises(RuntimeError):
                    desktop_splash.Server().start(offline=True)
                launch.assert_not_called()

            os.chmod(tool, 0o600)
            if os.name == "posix":
                self.assertFalse(desktop_splash._verified_tool(tool))
            os.chmod(tool, 0o700)
            with patch.object(desktop_splash, "CLI", tool), \
                    patch("subprocess.Popen") as launch, patch("socket.socket"):
                launch.return_value.poll.return_value = None
                launch.return_value.stderr = None
                desktop_splash.Server().start(offline=True)
                env = launch.call_args.kwargs["env"]
                self.assertEqual(env["HF_HUB_OFFLINE"], "1")
                self.assertEqual(env["HF_HUB_DISABLE_TELEMETRY"], "1")
