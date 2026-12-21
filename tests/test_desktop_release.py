import hashlib
import io
import tarfile
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from flow import desktop_release as release
from flow.desktop_eye import DesktopEye
from flow.desktop_versions import Release
from flow.deskdive import Binary, DeskDiveError


class ReleaseTests(unittest.TestCase):
    def test_supported_stock_installs_are_exact_and_separate_from_extensions(self):
        self.assertEqual(set(release.SUPPORTED), {"0.3.0", "0.4.0", "0.4.1"})
        self.assertEqual(release.VERSION, "0.4.1")
        self.assertEqual(len(release.UPSTREAM), len(release.SUPPORTED))
        for version, build in release.SUPPORTED.items():
            self.assertEqual(release.UPSTREAM[build.executable], version)
            self.assertRegex(build.archive, r"^[a-f0-9]{64}$")
            self.assertRegex(build.executable, r"^[a-f0-9]{64}$")
            self.assertNotIn(build.executable, release.TALKBACK_BUILDS)
        with patch.object(release, "urlopen") as network:
            for version in ("0.3.1", "0.4.2", "../../latest", None, []):
                with self.assertRaises(DeskDiveError):
                    release.install(version)
            network.assert_not_called()

    @patch.object(release.platform, "system", return_value="Darwin")
    @patch.object(release.platform, "machine", return_value="arm64")
    def test_version_switch_verifies_selected_archive_binary_and_mcp(self, *_):
        payload = b"temporary executable"
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            member = tarfile.TarInfo("deskdive")
            member.size = len(payload)
            tar.addfile(member, io.BytesIO(payload))
        raw = archive.getvalue()
        build = Release(hashlib.sha256(raw).hexdigest(), hashlib.sha256(payload).hexdigest(), False)
        with tempfile.TemporaryDirectory() as root, patch.object(
                release, "TARGET", Path(root) / "deskdive"), patch.dict(
                release.SUPPORTED, {"0.3.0": build}), patch.object(
                release, "urlopen", side_effect=lambda *a, **kw: io.BytesIO(raw)) as download:
            with patch.object(Binary, "check", return_value="0.4.1"):
                with self.assertRaises(DeskDiveError):
                    release.install("0.3.0")
                self.assertFalse(release.TARGET.exists())
            with patch.object(Binary, "check", return_value="0.3.0"):
                installed = release.install("0.3.0")
            self.assertIn("/v0.3.0/", download.call_args.args[0])
            self.assertEqual(installed, Binary.approve(release.TARGET))
            self.assertEqual(installed.path.read_bytes(), payload)

    def test_settings_pass_only_supported_versions_to_stock_installer(self):
        with tempfile.TemporaryDirectory() as root, patch.object(
                release, "TARGET", Path(root) / "deskdive"):
            eye = DesktopEye(Mock(), None, Path(root) / "prefs", release.TARGET)
            with patch.object(eye, "_release") as update:
                eye.inline.change({"action": "install", "version": "0.3.0"})
                update.assert_called_once_with(True, "0.3.0")
                update.reset_mock()
                with self.assertRaises(ValueError):
                    eye.inline.change({"action": "install", "version": "0.4.2"})
                eye.candidate.touch()
                eye.binary = Binary(eye.candidate, next(iter(release.TALKBACK_BUILDS)))
                with self.assertRaises(ValueError):
                    eye.inline.change({"action": "install", "version": "0.4.1"})
                update.assert_not_called()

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

    def test_screen_mode_never_rejects_native_launch(self):
        eye = DesktopEye(Mock(screen_mode="never"), None, Path("/nonexistent"))
        eye.binary = Binary(eye.candidate, release.DIGEST)
        eye.ready = eye.native_enabled = True
        self.assertFalse(eye.available)
        notify = Mock()
        with patch("flow.desktop_eye.verified_binary"), patch.object(eye.native, "launch") as launch:
            eye.open_desktop(notify)
            eye._launch_native(notify)
            launch.assert_not_called()
        notify.assert_called_once()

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

    def test_redirect_handler_and_user_agent_and_size_limits(self):
        from urllib.request import Request
        handler = release._ReleaseRedirectHandler()
        req = Request(release.FEED, headers={"User-Agent": "flow"})
        for bad in ("http://github.com/x", "https://evil.example.com/x", "file:///etc/passwd"):
            with self.assertRaises(DeskDiveError):
                handler.redirect_request(req, None, 302, "Found", {}, bad)
        for ok in ("https://github.com/lymvista/deskdive",
                   "https://objects.githubusercontent.com/a/b",
                   "https://release-assets.githubusercontent.com/c"):
            redirected = handler.redirect_request(req, None, 302, "Found", {}, ok)
            self.assertEqual(redirected.full_url, ok)

        with patch.object(release, "build_opener") as opener_factory:
            opener_factory.return_value.open.return_value = io.BytesIO(b'{"tag_name":"v0.4.1"}')
            self.assertEqual(release.latest(), "0.4.1")
            sent = opener_factory.return_value.open.call_args.args[0]
            self.assertEqual(sent.get_header("User-agent"), "flow")

        with patch.object(release, "urlopen", return_value=io.BytesIO(b"x" * (1024 * 1024 + 1))):
            with self.assertRaises(DeskDiveError):
                release.latest()

    @patch.object(release.platform, "system", return_value="Darwin")
    @patch.object(release.platform, "machine", return_value="arm64")
    def test_install_rejects_oversized_download_and_missing_tar_member(self, *_):
        oversized = b"x" * (32 * 1024 * 1024 + 1)
        with tempfile.TemporaryDirectory() as root, patch.object(
                release, "TARGET", Path(root) / "deskdive"), patch.object(
                release, "urlopen", return_value=io.BytesIO(oversized)):
            with self.assertRaisesRegex(DeskDiveError, "too large"):
                release.install("0.4.1")

        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            member = tarfile.TarInfo("other")
            member.size = 3
            tar.addfile(member, io.BytesIO(b"abc"))
        raw = archive.getvalue()
        build = Release(hashlib.sha256(raw).hexdigest(), "0" * 64, True)
        with tempfile.TemporaryDirectory() as root, patch.object(
                release, "TARGET", Path(root) / "deskdive"), patch.dict(
                release.SUPPORTED, {"0.4.1": build}), patch.object(
                release, "urlopen", return_value=io.BytesIO(raw)):
            with self.assertRaisesRegex(DeskDiveError, "Invalid release"):
                release.install("0.4.1")

    def test_check_target_rejects_symlinked_or_writable_parent(self):
        import os

        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            real_dir = base / "real"
            real_dir.mkdir(mode=0o700)
            link_dir = base / "link"
            try:
                link_dir.symlink_to(real_dir, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks unavailable")
            with patch.object(release, "TARGET", link_dir / "deskdive"):
                with self.assertRaises(DeskDiveError):
                    release._check_target()
            if os.name == "posix":
                real_dir.chmod(0o777)
                with patch.object(release, "TARGET", real_dir / "deskdive"):
                    with self.assertRaises(DeskDiveError):
                        release._check_target()
                real_dir.chmod(0o700)
