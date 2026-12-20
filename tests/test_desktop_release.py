import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from flow import desktop_release as release
from flow.desktop_eye import DesktopEye
from flow.deskdive import Binary, DeskDiveError


class ReleaseTests(unittest.TestCase):
    def test_off_survives_restart_and_retains_setup(self):
        with tempfile.TemporaryDirectory() as root:
            settings = Path(root) / "prefs"
            session = Mock(screen_mode="click")
            eye = DesktopEye(session, None, settings, Path(root) / "deskdive")
            eye.binary = Binary(eye.candidate, release.DIGEST)
            eye.endpoint = (18870, "vision")
            eye.local = eye.talkback = eye.flow_voice = eye.ready = True
            with patch.object(eye.native, "stop") as stop:
                eye.set_enabled(False)
                stop.assert_called_once()
            saved = DesktopEye(session, None, settings)
            self.assertFalse(saved.available)
            self.assertFalse(saved.ready)
            self.assertTrue(saved.installed)
            with patch.object(saved.native, "launch") as launch:
                saved.open_desktop(Mock())
                saved.open()
                launch.assert_not_called()
            with patch.object(saved, "probe"):
                saved.set_enabled(True)
            restored = DesktopEye(session, None, settings)
            self.assertTrue(restored.available)
            self.assertEqual(restored.endpoint, eye.endpoint)
            self.assertTrue(restored.flow_voice and restored.talkback)
            self.assertEqual(restored.binary, eye.binary)

    def test_ask_never_does_not_disable_native(self):
        eye = DesktopEye(Mock(screen_mode="never"), None, Path("/nonexistent"))
        eye.binary = Binary(eye.candidate, release.DIGEST)
        eye.ready = eye.native_enabled = True
        self.assertFalse(eye.available)
        with patch("flow.desktop_eye.verified_binary"), patch.object(eye.native, "launch") as launch:
            eye.open_desktop(Mock())
            launch.assert_called_once()

    def test_release_detection_does_not_grant_trust(self):
        with patch.object(release, "urlopen", return_value=io.BytesIO(b'{"tag_name":"v1.2.3"}')):
            self.assertEqual(release.latest(), "1.2.3")
        with patch.object(release, "urlopen", return_value=io.BytesIO(b'{"tag_name":"../bad"}')):
            with self.assertRaises(DeskDiveError):
                release.latest()

    @patch.object(release.platform, "system", return_value="Darwin")
    @patch.object(release.platform, "machine", return_value="arm64")
    def test_corrupt_archive_never_replaces_binary(self, *_):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "deskdive"
            target.write_bytes(b"old")
            with patch.object(release, "TARGET", target), patch.object(
                    release, "urlopen", return_value=io.BytesIO(b"bad")):
                with self.assertRaises(DeskDiveError):
                    release.install()
            self.assertEqual(target.read_bytes(), b"old")

    @patch.object(release.platform, "system", return_value="Darwin")
    @patch.object(release.platform, "machine", return_value="arm64")
    def test_stock_update_preserves_enhanced_build(self, *_):
        self.assertFalse(release.PATCHED.keys() & release.UPSTREAM.keys())
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "deskdive"
            target.write_bytes(b"custom")
            with patch.object(release, "TARGET", target), patch.object(
                    release, "urlopen") as download, patch.object(
                    Binary, "approve", return_value=Binary(target, next(iter(release.TALKBACK_BUILDS)))):
                with self.assertRaises(DeskDiveError):
                    release.install()
                download.assert_not_called()
            self.assertEqual(target.read_bytes(), b"custom")

    def test_native_readiness_does_not_require_ask_schema(self):
        from unittest.mock import AsyncMock
        from threading import Event
        done = Event()
        session = Mock(screen_mode="never")
        session.post.side_effect = lambda fn: (fn(), done.set())
        eye = DesktopEye(session, None, Path("/nonexistent"))
        eye.binary = Binary(eye.candidate, release.DIGEST)
        eye.endpoint = (18870, "vision")
        eye.native_enabled = True
        with patch("flow.desktop_eye.verified_binary"), patch("flow.desktop_mac.displays", return_value=[1]), \
                patch("flow.desktop_local.discover", AsyncMock(return_value=["vision"])), \
                patch("flow.desktop_local.verify_api") as ask:
            eye.probe()
            self.assertTrue(done.wait(3))
            self.assertTrue(eye.ready)
            ask.assert_not_called()

    def test_switch_without_install_preserves_window_eye(self):
        with tempfile.TemporaryDirectory() as root:
            prefs = Path(root) / "prefs"
            eye = DesktopEye(Mock(screen_mode="click"), None, prefs, Path(root) / "missing")
            for enabled in (False, True):
                eye.set_enabled(enabled)
                eye = DesktopEye(eye.session, None, prefs)
                self.assertEqual(eye.enabled, enabled)
                self.assertFalse(eye.installed)
                self.assertFalse(eye.available)
                self.assertFalse(eye.ready)

    def test_missing_saved_executable_is_not_up_to_date(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "deskdive"
            prefs = Path(root) / "prefs"
            path.touch()
            eye = DesktopEye(None, None, prefs, path)
            eye.binary = Binary(path, release.DIGEST)
            eye._save()
            self.assertEqual(eye.installed_version, release.VERSION)
            path.unlink()
            restored = DesktopEye(None, None, prefs)
            self.assertIsNone(restored.installed_version)
            self.assertTrue(restored.configured)
            self.assertFalse(restored.ready)

    def test_install_and_session_start_cannot_overlap(self):
        eye = DesktopEye(Mock(screen_mode="click"), None, Path("/missing"))
        eye.binary = Binary(eye.candidate, release.DIGEST)
        eye.installing = eye.native_enabled = eye.ready = True
        with patch.object(eye.native, "launch") as launch:
            eye.open_desktop(Mock())
            eye.open()
            eye.arm(None, True)
            launch.assert_not_called()
        self.assertIsNone(eye.pending)

    def test_first_open_offers_inline_install_without_contacting_github(self):
        with tempfile.TemporaryDirectory() as root, patch.object(release, "urlopen") as network, \
                patch.object(release, "TARGET", Path(root) / "deskdive"):
            eye = DesktopEye(Mock(screen_mode="click"), None, Path(root) / "prefs", release.TARGET)
            state = eye.inline.snapshot()
            self.assertFalse(state["found"])
            self.assertTrue(state["managed"])
            self.assertEqual(state["release"], release.VERSION)
            eye.open()
            eye.session.home.open.assert_called_once_with("settings/agent")
            network.assert_not_called()
