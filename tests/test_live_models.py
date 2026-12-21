"""Mac Live's Settings installs are opt-in, scoped to verified assets."""
import hashlib
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_env import fake_exe  # noqa: E402
from flow import live_models as models  # noqa: E402


class LiveModels(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = tmp / "models/live"
        self.cache = tmp / "prototype"
        self.runtime = Mock()
        self.enterContext(patch.dict(sys.modules, {"flow.live_runtime": self.runtime}))
        self.enterContext(patch.object(models, "_root", return_value=self.root))
        self.enterContext(patch.object(models, "_jobs", {}))
        self.enterContext(patch.dict("os.environ", FLOW_LIVE_VOICE_DIR=str(self.cache)))
        self.source = {}
        catalog = {}
        for key, name in (("qwen", "qwen"), ("amphion", "weights")):
            source = self.cache / name / "nested/config.json"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"test")
            self.source[key] = source
            catalog[key] = dict(repo="source/pack", revision="c" * 40, files={
                "nested/config.json": [4, hashlib.sha256(b"test").hexdigest()]})
        self.enterContext(patch.object(models, "_MANIFEST", catalog))

    def status(self, key="qwen"):
        return next(item for item in models.packs() if item["id"] == key)

    def wait(self, key="qwen", state="installed"):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            if self.status(key)["state"] == state:
                return
            time.sleep(.005)
        self.fail(self.status(key))

    def test_no_implicit_install_or_external_removal(self):
        self.assertEqual(self.status()["state"], "available")
        self.runtime.ensure_runtime.assert_not_called()
        self.assertFalse(self.root.exists())
        with self.assertRaises(ValueError):
            models.change("qwen", "remove")
        models.change("qwen", "download")
        self.wait()
        self.assertEqual(self.status()["bytes"], 4)
        self.assertEqual(self.status()["progress"], 100)
        self.assertEqual(models.pack_path("qwen"), self.root / "qwen")
        self.assertFalse((self.root / "qwen").is_symlink())
        self.assertEqual((self.root / "qwen/nested/config.json").read_bytes(), b"test")
        models.change("amphion", "download")
        self.wait("amphion")
        models.change("qwen", "remove")
        self.runtime.remove_runtime.assert_not_called()
        models.change("amphion", "remove")
        self.runtime.remove_runtime.assert_called_once()
        self.assertEqual(self.source["qwen"].read_bytes(), b"test")

    @unittest.skipUnless(sys.platform == "win32", "Windows directory locks")
    def test_a_brief_directory_lock_does_not_lose_a_verified_pack(self):
        rename = Path.rename
        blocked = False

        def publish(path, target):
            nonlocal blocked
            if target == self.root / "qwen" and not blocked:
                blocked = True
                raise PermissionError("directory is still in use")
            return rename(path, target)

        with patch.object(Path, "rename", publish):
            models.change("qwen", "download")
            self.wait()
        self.assertTrue(blocked)
        self.assertEqual(models.pack_path("qwen"), self.root / "qwen")

    def test_verified_fetch_pins_the_revision(self):
        self.source["qwen"].unlink()
        real = models.parakeet._download
        seen = []

        def fetch(url, *args):
            seen.append(url)
            self.source["qwen"].write_bytes(b"test")
            real(self.source["qwen"].as_uri(), *args)

        with patch.object(models.parakeet, "_download", fetch):
            models.change("qwen", "download")
            self.wait()
        self.assertEqual(seen, ["https://huggingface.co/source/pack/resolve/" + "c" * 40
                                + "/nested/config.json"])

    def test_checksum_failure_retries_and_damage_disables_pack(self):
        self.source["qwen"].write_bytes(b"oops")
        real = models.parakeet._download

        def corrupt_download(url, *args):
            real(self.source["qwen"].as_uri(), *args)

        with patch.object(models.parakeet, "_download", side_effect=corrupt_download) as fetch:
            models.change("qwen", "download")
            self.wait(state="error")
            self.assertEqual(fetch.call_count, 2)
            self.assertTrue(fetch.call_args.args[0].startswith("https://"))
        self.assertIsNone(models.pack_path("qwen"))
        self.runtime.ensure_runtime.assert_not_called()
        self.assertFalse(list(self.root.iterdir()))
        self.source["qwen"].write_bytes(b"test")
        models.change("qwen", "download")
        self.wait()
        (self.root / "qwen/nested/config.json").write_bytes(b"broken")
        self.assertIsNone(models.pack_path("qwen"))
        # Same-byte-size tampering of small metadata files must also be rejected.
        target_cfg = self.root / "qwen/nested/config.json"
        target_cfg.write_bytes(b"test")
        models.change("qwen", "download")
        self.wait()
        self.assertEqual(models.pack_path("qwen"), self.root / "qwen")
        st = target_cfg.stat()
        target_cfg.write_bytes(b"XXXX")
        import os
        os.utime(target_cfg, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertIsNone(models.pack_path("qwen"))
        models.change("qwen", "download")
        self.wait()

    def test_missing_runtime_can_be_repaired_without_downloading_again(self):
        models.change("qwen", "download")
        self.wait()
        self.runtime.runtime_python.return_value = None
        self.assertIsNone(models.pack_path("qwen"))
        self.runtime.ensure_runtime.side_effect = lambda: setattr(
            self.runtime.runtime_python, "return_value", Path("python"))
        with patch.object(models.parakeet, "_download") as fetch:
            models.change("qwen", "download")
            self.wait()
            fetch.assert_not_called()

    def test_runtime_setup_errors_are_actionable_and_leave_no_installed_pack(self):
        self.runtime.ensure_runtime.side_effect = ValueError("Install uv first.")
        models.change("qwen", "download")
        self.wait(state="error")
        self.assertEqual(self.status()["error"], "Install uv first.")
        self.assertIsNone(models.pack_path("qwen"))
        self.assertFalse(list(self.root.iterdir()))

    def test_cancel_and_duplicate_action_during_install(self):
        release = threading.Event()
        started = threading.Event()

        def blocked(url, dest, file, before, total, report, cancelled):
            report(2, 4)
            started.set()
            release.wait(2)
            if cancelled():
                raise models.parakeet.Cancelled()

        with patch.object(models.parakeet, "_download", blocked):
            models.change("qwen", "download")
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(self.status()["progress"], 50)
                self.assertIsNone(models.pack_path("qwen"))
                for action in ("download", "remove"):
                    with self.assertRaises(ValueError):
                        models.change("qwen", action)
                models.change("qwen", "cancel")
            finally:
                release.set()
            self.wait(state="available")
        self.assertFalse(list(self.root.iterdir()))

    def test_unknown_targets_links_and_unrelated_files_are_preserved(self):
        for key in ("../qwen", "other", None, []):
            with self.assertRaises(ValueError):
                models.change(key, "remove")
        self.root.mkdir(parents=True)
        target = self.root / "qwen"
        # A valid-looking receipt must never grant access through a link.
        (self.cache / models._MARKER).write_text('{"pack":"qwen"}')
        if sys.platform == "win32":
            # Junctions exercise directory redirection without developer mode.
            import _winapi

            _winapi.CreateJunction(str(self.cache), str(target))
        else:
            target.symlink_to(self.cache, target_is_directory=True)
        for action in ("download", "remove"):
            with self.assertRaises(ValueError):
                models.change("qwen", action)
        self.assertTrue(self.source["qwen"].exists())
        if target.is_junction():
            target.rmdir()
        else:
            target.unlink()
        models.change("qwen", "download")
        self.wait()
        (target / "other").write_text("mine")
        self.assertIsNone(models.pack_path("qwen"))
        with self.assertRaises(ValueError):
            models.change("qwen", "remove")
        self.assertTrue((target / "other").exists())

    def test_reinstall_rolls_back_existing_pack_if_publish_fails(self):
        models.change("qwen", "download")
        self.wait()
        target = self.root / "qwen"
        rename = Path.rename

        def fail_publish(path, dest):
            if dest == target and path.name != "qwen":
                raise OSError("disk error")
            return rename(path, dest)

        job = models._Job()
        with patch.object(models, "_assets", side_effect=[None, None]), \
             patch.object(Path, "rename", fail_publish):
            models._install("qwen", target, job)
        self.assertTrue(job.error)
        self.assertEqual(models.pack_path("qwen"), target)
        self.assertEqual((target / "nested/config.json").read_bytes(), b"test")
        self.assertEqual([p.name for p in self.root.iterdir()], ["qwen"])


class LiveRuntimeHardening(unittest.TestCase):
    def test_dirty_installing_root_is_wiped_without_allow_existing_and_uv_trusted(self):
        from flow import live_runtime as rt

        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "models/live/runtime-test"
            root.mkdir(parents=True)
            (root / ".flow-installing").touch()
            (root / "stale-file").write_text("dirty")
            seen_cmds = []

            def fake_run(cmd, **kw):
                seen_cmds.append(cmd)
                self.assertFalse((root / "stale-file").exists())
                (root / "bin").mkdir(parents=True, exist_ok=True)
                (root / "bin/python").write_text("#!/bin/sh\n")

            with patch.object(rt, "_root", return_value=root), \
                 patch.object(rt.sys, "platform", "darwin"), \
                 patch("flow.live_runtime.platform.machine", return_value="arm64"), \
                 patch("flow.live_runtime.shutil.which", return_value=fake_exe("uv")), \
                 patch("flow.live_runtime.subprocess.run", side_effect=fake_run):
                rt.ensure_runtime()

            self.assertTrue((root / ".flow-runtime").is_file())
            self.assertNotIn("--allow-existing", seen_cmds[0])

    def test_untrusted_uv_in_cwd_is_rejected(self):
        from flow import live_runtime as rt

        with tempfile.TemporaryDirectory() as d:
            cwd = Path(d)
            fake_uv = cwd / "uv"
            fake_uv.write_text("evil")
            root = cwd / "models/live/runtime-test"
            with patch.object(rt, "_root", return_value=root), \
                 patch.object(rt.sys, "platform", "darwin"), \
                 patch("flow.live_runtime.platform.machine", return_value="arm64"), \
                 patch("flow.live_runtime.os.getcwd", return_value=str(cwd)), \
                 patch("flow.live_runtime.Path.is_file", return_value=False), \
                 patch("flow.live_runtime.shutil.which", return_value=str(fake_uv)):
                with self.assertRaisesRegex(ValueError, "Install uv"):
                    rt.ensure_runtime()

    def test_runtime_python_and_remove_runtime_reject_symlinks(self):
        from flow import live_runtime as rt

        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            real = base / "real"
            (real / "bin").mkdir(parents=True)
            (real / "bin/python").write_text("py")
            (real / ".flow-runtime").write_text("")
            link = base / "runtime-link"
            try:
                link.symlink_to(real, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks unavailable")
            with patch.object(rt, "_root", return_value=link):
                self.assertIsNone(rt.runtime_python())
                rt.remove_runtime()
            self.assertTrue((real / ".flow-runtime").exists())

    def test_ensure_runtime_writes_structured_marker_and_scrubs_uv_env(self):
        from flow import live_runtime as rt

        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "models/live/runtime-test"
            seen_envs = []

            def fake_run(cmd, **kw):
                seen_envs.append(kw.get("env"))
                (root / "bin").mkdir(parents=True, exist_ok=True)
                (root / "bin/python").write_text("#!/bin/sh\n")

            with patch.object(rt, "_root", return_value=root), \
                 patch.object(rt.sys, "platform", "darwin"), \
                 patch("flow.live_runtime.platform.machine", return_value="arm64"), \
                 patch("flow.live_runtime.shutil.which", return_value=fake_exe("uv")), \
                 patch.dict("os.environ", {
                     "SECRET_TOKEN": "nope",
                     "HTTP_PROXY": "http://user:pass@proxy.local:8080",
                     "HTTPS_PROXY": "https://proxy.clean:8443",
                     "PATH": "/usr/bin",
                 }, clear=False), \
                 patch("flow.live_runtime.subprocess.run", side_effect=fake_run):
                rt.ensure_runtime()

            self.assertEqual((root / ".flow-runtime").read_text(encoding="utf-8"), "flow-live-runtime-v1\n")
            self.assertNotIn("SECRET_TOKEN", seen_envs[0])
            self.assertNotIn("HTTP_PROXY", seen_envs[0])
            self.assertEqual(seen_envs[0]["HTTPS_PROXY"], "https://proxy.clean:8443")

    def test_cleanup_stale_ignores_symlink_and_out_of_root_entries(self):
        from flow import screen

        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "outside"
            outside.mkdir()
            (outside / "keep.txt").write_text("keep")
            tdir = Path(tmp) / "t"
            tdir.mkdir()
            link = tdir / "flow-screen-link"
            try:
                link.symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks unavailable")
            with patch("flow.screen.tempfile.gettempdir", return_value=str(tdir)):
                removed = screen.cleanup_stale(max_age_sec=0)
            self.assertEqual(removed, 0)
            self.assertTrue((outside / "keep.txt").exists())
