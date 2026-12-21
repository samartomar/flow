"""Better voices from Flow Home (decisions.md 2026-09-23, "Better voices from Flow Home").

Two engines added with a press, and Piper's voices downloaded, on the Models page. Pinned:
the engine specs are the extras' own; the installer is uv, then pip, and never anything in
the Windows download; an install is judged by whether the engine imports afterwards; a
voice is written only once it arrived whole, and a download that did not finish leaves
nothing behind; adding an engine never changes the voice Flow speaks with; and the page
wires every button to the route that does it.
"""

import hashlib
import io
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow.home import voicepacks as vp  # noqa: E402
from flow.home.voicepacks import ENGINES, Job, PiperVoice, VoicePacks  # noqa: E402

STATIC = ROOT / "flow" / "home" / "static"


def _wait(job, timeout=5.0):
    end = time.time() + timeout
    while job.state == "running" and time.time() < end:
        time.sleep(0.01)
    return job


class _Packs(VoicePacks):
    """VoicePacks over a temporary folder, with the machine's answers set by the test."""

    def __init__(self, folder, *, have=(), command=(["uv", "pip", "install"], ""),
                 versions=None, loaded=(), **kw):
        super().__init__(None, **kw)
        self.have = set(have)
        self.command = command
        self.dir = Path(folder)
        #: package -> the version "on disk". Absent reads as unknown, which is never old,
        #: so no case here depends on what the suite's own environment has installed.
        self.versions = dict(versions or {})
        self.loaded = set(loaded)

    def _importable(self, module):
        return module in self.have

    def _version(self, package):
        return self.versions.get(package, "")

    def _loaded(self, module):
        return module in self.loaded

    def _installer(self, spec):
        cmd, why = self.command
        return (cmd + [spec] if cmd is not None else None), why

    def _folder(self):
        return self.dir


class TestAEnginesAreTheExtrasOwn(unittest.TestCase):

    def test_the_specs_are_what_pyproject_declares(self):
        extras = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"]["optional-dependencies"]
        for name, about in ENGINES.items():
            with self.subTest(engine=name):
                self.assertIn(about["spec"], extras[about["extra"]])

    def test_what_is_installed_is_the_version_uv_lock_resolved(self):
        # A range let "Add" fetch PyPI's newest upload; the pin is the locked one, and it
        # still satisfies the extra's own range, so the two cannot drift apart unnoticed.
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        locked = {p["name"]: p["version"] for p in lock["package"]}
        for name, about in ENGINES.items():
            with self.subTest(engine=name):
                package, version = about["pin"].split("==")
                self.assertEqual(package, about["spec"].split(">=")[0])
                self.assertEqual(version, locked[package])
                floor = about["spec"].split(">=")[1]
                self.assertGreaterEqual(tuple(map(int, version.split("."))),
                                        tuple(map(int, floor.split("."))))

    def test_default_install_keeps_cpu_recognition_and_optional_voices(self):
        deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"]["dependencies"]
        self.assertEqual(set(deps), {"onnx-asr[cpu]>=0.12", "av>=16",
                                     "sounddevice>=0.4.7", "numpy>=2"})


class TestBTheInstallerIsUvThenPipAndNeverInTheDownload(unittest.TestCase):

    def test_uv_from_uv_run(self):
        trusted_uv = r"C:\bin\uv.exe" if sys.platform == "win32" else "/usr/local/bin/uv"
        with mock.patch.dict("os.environ", {"UV": trusted_uv}), \
                mock.patch.object(vp.sys, "frozen", False, create=True):
            cmd, why = vp.installer("piper-tts>=1.6")
        self.assertEqual(cmd, [trusted_uv, "pip", "install", "--no-config", "--python",
                               sys.executable, "--only-binary", ":all:", "piper-tts>=1.6"])
        self.assertEqual(why, "")

    def test_untrusted_uv_env_var_is_ignored(self):
        with mock.patch.dict("os.environ", {"UV": "uv"}), \
                mock.patch.object(vp.sys, "frozen", False, create=True), \
                mock.patch.object(vp.shutil, "which", return_value=None), \
                mock.patch.object(vp, "importable", return_value=True):
            cmd, _why = vp.installer("piper-tts>=1.6")
        self.assertEqual(cmd, [sys.executable, "-m", "pip", "install", "--isolated",
                               "--only-binary", ":all:", "piper-tts>=1.6"])

    def test_pip_when_there_is_no_uv(self):
        with mock.patch.dict("os.environ", {}, clear=True), \
                mock.patch.object(vp.shutil, "which", return_value=None), \
                mock.patch.object(vp, "importable", return_value=True):
            cmd, _why = vp.installer("edge-tts>=7.2")
        self.assertEqual(cmd, [sys.executable, "-m", "pip", "install", "--isolated",
                               "--only-binary", ":all:", "edge-tts>=7.2"])

    def test_locked_engine_pins_enforce_require_hashes_and_binary_only(self):
        trusted_uv = r"C:\bin\uv.exe" if sys.platform == "win32" else "/usr/local/bin/uv"
        for pin, manifest_name in (("piper-tts==1.8.0", "voice-requirements.txt"),
                                   ("edge-tts==7.3.1", "edge-requirements.txt")):
            with self.subTest(pin=pin):
                manifest = vp.LOCKED_REQUIREMENTS[pin]
                self.assertEqual(manifest.name, manifest_name)
                self.assertTrue(manifest.is_file())
                with mock.patch.dict("os.environ", {"UV": trusted_uv}), \
                        mock.patch.object(vp.sys, "frozen", False, create=True):
                    cmd, why = vp.installer(pin)
                self.assertEqual(why, "")
                self.assertEqual(cmd, [
                    trusted_uv, "pip", "install", "--no-config", "--python", sys.executable,
                    "--require-hashes", "--only-binary", ":all:", "-r", str(manifest),
                ])
                with mock.patch.dict("os.environ", {}, clear=True), \
                        mock.patch.object(vp.shutil, "which", return_value=None), \
                        mock.patch.object(vp, "importable", return_value=True), \
                        mock.patch.object(vp.sys, "frozen", False, create=True):
                    pip_cmd, _ = vp.installer(pin)
                self.assertEqual(pip_cmd, [
                    sys.executable, "-m", "pip", "install", "--isolated",
                    "--require-hashes", "--only-binary", ":all:", "-r", str(manifest),
                ])

    def test_symlinked_manifest_or_uv_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "real.txt"
            target.write_text("x", encoding="utf-8")
            link = root / "link.txt"
            try:
                link.symlink_to(target)
            except OSError:
                self.skipTest("symlinks unavailable")
            with mock.patch.dict(vp.LOCKED_REQUIREMENTS, {"piper-tts==1.8.0": link}), \
                    mock.patch.dict("os.environ", {}, clear=True), \
                    mock.patch.object(vp.shutil, "which", return_value=None), \
                    mock.patch.object(vp, "importable", return_value=True), \
                    mock.patch.object(vp.sys, "frozen", False, create=True):
                cmd, _ = vp.installer("piper-tts==1.8.0")
            self.assertNotIn("-r", cmd)
            self.assertEqual(cmd[-1], "piper-tts==1.8.0")

    def test_scrubbed_installer_env_drops_secrets_and_credentialed_proxies(self):
        with mock.patch.dict("os.environ", {
            "PATH": "/usr/bin",
            "HOME": "/tmp/home",
            "OPENAI_API_KEY": "sk-secret",
            "HTTPS_PROXY": "https://user:pass@proxy.example:8443",
            "HTTP_PROXY": "http://proxy.example:8080",
            "NO_PROXY": "127.0.0.1",
            "UV_CACHE_DIR": "/tmp/uv-cache",
        }, clear=True):
            env = vp._scrubbed_installer_env()
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(env["HTTP_PROXY"], "http://proxy.example:8080")
        self.assertEqual(env["NO_PROXY"], "127.0.0.1")
        self.assertEqual(env["UV_CACHE_DIR"], "/tmp/uv-cache")
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("HTTPS_PROXY", env)

    def test_neither_says_the_command_to_run(self):
        with mock.patch.dict("os.environ", {}, clear=True), \
                mock.patch.object(vp.shutil, "which", return_value=None), \
                mock.patch.object(vp, "importable", return_value=False):
            cmd, why = vp.installer("edge-tts>=7.2")
        self.assertIsNone(cmd)
        self.assertIn('uv pip install "edge-tts>=7.2"', why)

    def test_a_mac_started_from_finder_looks_where_uv_installs_itself(self):
        # launchd's PATH has no ~/.local/bin or /opt/homebrew/bin, which is where uv is.
        import contextlib
        import os

        seen = {}

        def which(name, *a, path=None, **k):
            seen["path"] = path
            return "/Users/me/.local/bin/uv" if path and "/wide" in path else None

        # On Windows hosts, ntpath rejects POSIX paths lacking a drive letter.
        trusted_patch = (mock.patch("flow.refine.trusted", side_effect=lambda p: p)
                         if os.name == "nt" else contextlib.nullcontext())
        with mock.patch.dict("os.environ", {"PATH": "/usr/bin:/bin"}, clear=True), \
                mock.patch.object(vp.sys, "platform", "darwin"), \
                mock.patch.object(vp.sys, "frozen", False, create=True), \
                mock.patch.object(vp.shutil, "which", which), \
                mock.patch("flow.refine.search_path", return_value="/usr/bin:/bin:/wide"), \
                trusted_patch:
            cmd, _why = vp.installer("edge-tts>=7.2")
        self.assertEqual(cmd[0], "/Users/me/.local/bin/uv")
        self.assertEqual(seen["path"], "/usr/bin:/bin:/wide")

    def test_the_windows_download_installs_nothing(self):
        with mock.patch.object(vp.sys, "frozen", True, create=True):
            cmd, why = vp.installer("piper-tts>=1.6")
        self.assertIsNone(cmd)
        self.assertIn("ships both engines", why)


class TestCAnInstallIsJudgedByTheImport(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.changed = mock.patch.object(vp, "_voices_changed").start()
        self.addCleanup(mock.patch.stopall)

    def _run(self, returncode=0, stderr="", then_have=None):
        def run(command, **kwargs):
            self.command, self.kwargs = command, kwargs
            if then_have:
                packs.have.add(then_have)
            return subprocess.CompletedProcess(command, returncode, "", stderr)

        packs = _Packs(self.folder, run=run)
        return packs

    def test_a_clean_install_is_done_and_lists_the_voices(self):
        packs = self._run(then_have="piper")
        job = _wait(packs.install("piper"))
        self.assertEqual(job.state, "done")
        # The exact version the lock resolved, never the extra's open range.
        self.assertEqual(self.command[-1], "piper-tts==1.8.0")
        self.assertEqual(self.kwargs["timeout"], vp.INSTALL_TIMEOUT_SEC)
        self.changed.assert_called_once_with("piper")

    def test_a_failed_install_says_the_installers_last_line(self):
        packs = self._run(returncode=1, stderr="resolving...\nerror: no wheel for your "
                                                "platform\n")
        job = _wait(packs.install("edge"))
        self.assertEqual(job.state, "failed")
        self.assertEqual(job.error, "error: no wheel for your platform")
        self.changed.assert_not_called()

    def test_an_install_that_will_not_import_says_restart(self):
        packs = self._run()
        job = _wait(packs.install("piper"))
        self.assertEqual(job.state, "failed")
        self.assertIn("restart Flow", job.error)

    def test_a_timeout_and_a_missing_installer_are_said(self):
        def slow(command, **kw):
            raise subprocess.TimeoutExpired(command, 600)

        job = _wait(_Packs(self.folder, run=slow).install("piper"))
        self.assertIn("more than 10 minutes", job.error)
        packs = _Packs(self.folder, command=(None, "no installer here"))
        job = _wait(packs.install("piper"))
        self.assertEqual((job.state, job.error), ("failed", "no installer here"))

    def test_one_install_at_a_time(self):
        gate = __import__("threading").Event()

        def run(command, **kw):
            gate.wait(2)
            return subprocess.CompletedProcess(command, 1, "", "stop")

        packs = _Packs(self.folder, run=run)
        first = packs.install("piper")
        self.assertIs(packs.install("piper"), first)
        gate.set()
        _wait(first)

    def test_an_unknown_engine_is_refused(self):
        with self.assertRaises(ValueError):
            _Packs(self.folder).install("espeak")


def _voice(model: bytes, sidecar: bytes) -> PiperVoice:
    return PiperVoice("en_GB-test-high", "en/en_GB/test/high/en_GB-test-high.onnx",
                      "British", "high", len(model), hashlib.md5(model).hexdigest(),
                      hashlib.md5(sidecar).hexdigest())


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class TestDAVoiceIsKeptOnlyWhole(unittest.TestCase):

    MODEL = b"onnx" * 300_000
    SIDECAR = b'{"audio": {"sample_rate": 22050}}'

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.changed = mock.patch.object(vp, "_voices_changed").start()
        self.addCleanup(mock.patch.stopall)
        self.urls = []

    def _packs(self, model=None, sidecar=None):
        def fetch(url):
            self.urls.append(url)
            return _Response(sidecar if url.endswith(".json") else model)

        return _Packs(self.folder, fetch=fetch)

    def test_a_download_lands_both_halves_and_lists_them(self):
        packs = self._packs(self.MODEL, self.SIDECAR)
        voice, job = _voice(self.MODEL, self.SIDECAR), Job(total=len(self.MODEL))
        packs._download(voice, job)
        self.assertEqual(job.state, "done")
        self.assertEqual((self.folder / "en_GB-test-high.onnx").read_bytes(), self.MODEL)
        self.assertEqual((self.folder / "en_GB-test-high.onnx.json").read_bytes(),
                         self.SIDECAR)
        self.assertEqual(job.done, len(self.MODEL))
        self.changed.assert_called_once_with("piper")
        # From Piper's repository, at the pinned tag.
        self.assertTrue(all(f"/rhasspy/piper-voices/resolve/{vp.PIPER_REVISION}/" in u
                            for u in self.urls))
        self.assertTrue(self.urls[0].endswith(".onnx.json"), "the sidecar comes first")

    def test_a_corrupt_download_leaves_nothing(self):
        packs = self._packs(self.MODEL[:-1] + b"X", self.SIDECAR)
        job = Job()
        packs._download(_voice(self.MODEL, self.SIDECAR), job)
        self.assertEqual(job.state, "failed")
        self.assertIn("did not arrive whole", job.error)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.changed.assert_not_called()

    def test_a_cancelled_download_leaves_nothing(self):
        packs = self._packs(self.MODEL, self.SIDECAR)
        job = Job()
        job.cancel.set()
        packs._download(_voice(self.MODEL, self.SIDECAR), job)
        self.assertEqual(job.state, "cancelled")
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_hf_endpoint_is_honoured(self):
        packs = self._packs(self.MODEL, self.SIDECAR)
        with mock.patch.dict("os.environ", {"HF_ENDPOINT": "https://hf-mirror.example/"}):
            packs._download(_voice(self.MODEL, self.SIDECAR), Job())
        self.assertTrue(all(u.startswith("https://hf-mirror.example/rhasspy/") for u in
                            self.urls))

    def test_delete_takes_both_halves(self):
        key = vp.CATALOG[0].key
        for suffix in (".onnx", ".onnx.json"):
            (self.folder / f"{key}{suffix}").write_bytes(b"x")
        packs = _Packs(self.folder)
        self.assertTrue(packs.delete(key))
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertFalse(packs.delete(key))
        with self.assertRaises(ValueError):
            packs.delete("en_GB-nobody-high")

    def test_delete_refused_while_download_running(self):
        key = vp.CATALOG[0].key
        packs = _Packs(self.folder)
        packs._voices[key] = Job(state="running")
        with self.assertRaises(RuntimeError):
            packs.delete(key)

    def test_non_https_hf_endpoint_and_http_redirect_are_blocked(self):
        import urllib.error

        packs = self._packs(self.MODEL, self.SIDECAR)
        job = Job()
        with mock.patch.dict("os.environ", {"HF_ENDPOINT": "http://evil.example"}):
            packs._download(_voice(self.MODEL, self.SIDECAR), job)
        self.assertEqual(job.state, "failed")
        self.assertIn("https://", job.error)

        handler = vp._SafeRedirectHandler(allow_local_http=False)
        req = vp.urllib.request.Request("https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/a")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://insecure.example/x")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/x")
        for ok in ("https://cdn-lfs.hf.co/blobs/1", "https://cdn-lfs-us-1.huggingface.co/blobs/2"):
            redirected = handler.redirect_request(req, None, 302, "Found", {}, ok)
            self.assertEqual(redirected.full_url, ok)
        mirror_req = vp.urllib.request.Request("https://hf-mirror.example/rhasspy/piper-voices/resolve/v1.0.0/a")
        redirected_mirror = handler.redirect_request(
            mirror_req, None, 302, "Found", {}, "https://hf-mirror.example/cdn/file")
        self.assertEqual(redirected_mirror.full_url, "https://hf-mirror.example/cdn/file")

    def test_optional_sha256_and_symlink_guards_during_voice_download(self):
        voice = PiperVoice(
            "en_GB-test-high", "en/en_GB/test/high/en_GB-test-high.onnx",
            "British", "high", len(self.MODEL),
            hashlib.md5(self.MODEL).hexdigest(), hashlib.md5(self.SIDECAR).hexdigest(),
            sha256="0" * 64, json_sha256=hashlib.sha256(self.SIDECAR).hexdigest(),
        )
        packs = self._packs(self.MODEL, self.SIDECAR)
        job = Job(total=voice.size)
        packs._download(voice, job)
        self.assertEqual(job.state, "failed")
        self.assertIn("did not arrive whole", job.error)
        self.assertEqual(list(self.folder.iterdir()), [])

        good = PiperVoice(
            voice.key, voice.path, voice.accent, voice.quality, voice.size,
            voice.md5, voice.json_md5,
            sha256=hashlib.sha256(self.MODEL).hexdigest(),
            json_sha256=hashlib.sha256(self.SIDECAR).hexdigest(),
        )
        job2 = Job(total=good.size)
        packs._download(good, job2)
        self.assertEqual(job2.state, "done")
        target = self.folder / f"{good.key}.onnx.json"
        if sys.platform != "win32":
            import stat
            self.assertEqual(stat.S_IMODE(self.folder.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

        # Symlinked .part target is refused.
        (self.folder / f"{good.key}.onnx").unlink()
        (self.folder / f"{good.key}.onnx.json").unlink()
        decoy = self.folder / "decoy"
        decoy.write_bytes(b"keep")
        part_link = self.folder / f"{good.key}.onnx.json.part"
        try:
            part_link.symlink_to(decoy)
        except OSError:
            self.skipTest("symlinks unavailable")
        job3 = Job(total=good.size)
        packs._download(good, job3)
        self.assertEqual(job3.state, "failed")
        self.assertEqual(decoy.read_bytes(), b"keep")

    def test_oversized_response_is_rejected_by_read_cap(self):
        voice = _voice(self.MODEL, self.SIDECAR)
        packs = self._packs(self.MODEL + b"extra", self.SIDECAR)
        job = Job(total=voice.size)
        packs._download(voice, job)
        self.assertEqual(job.state, "failed")
        self.assertEqual(list(self.folder.iterdir()), [])


class TestECatalogue(unittest.TestCase):

    def test_every_voice_is_english_single_file_and_checked(self):
        keys = [v.key for v in vp.CATALOG]
        self.assertEqual(len(keys), len(set(keys)))
        for v in vp.CATALOG:
            with self.subTest(voice=v.key):
                self.assertTrue(v.key.startswith("en_"))
                self.assertTrue(v.path.endswith(f"/{v.key}.onnx"))
                self.assertEqual(len(v.md5), 32)
                self.assertEqual(len(v.json_md5), 32)
                self.assertGreater(v.size, 10_000_000)

    def test_the_label_names_the_voice_and_its_accent(self):
        self.assertEqual(vp.BY_KEY["en_GB-cori-high"].label,
                         "Cori - British, high quality")
        self.assertEqual(vp.BY_KEY["en_GB-northern_english_male-medium"].label,
                         "Northern English Male - Northern English, medium quality")


class TestFTheSnapshot(unittest.TestCase):

    def test_what_the_card_needs(self):
        folder = Path(tempfile.mkdtemp())
        key = vp.CATALOG[0].key
        for suffix in (".onnx", ".onnx.json"):
            (folder / f"{key}{suffix}").write_bytes(b"x")
        packs = _Packs(folder, have={"piper"}, command=(None, "nothing to install with"))
        snap = packs.snapshot(current_voice=f"Piper {key}")
        self.assertTrue(snap["piper"]["installed"])
        self.assertTrue(snap["piper"]["can"])
        self.assertFalse(snap["edge"]["installed"])
        self.assertFalse(snap["edge"]["can"])
        self.assertEqual(snap["edge"]["why"], "nothing to install with")
        first = snap["piper"]["voices"][0]
        self.assertEqual((first["key"], first["installed"], first["in_use"]),
                         (key, True, True))
        self.assertFalse(any(v["installed"] for v in snap["piper"]["voices"][1:]))


class TestGAddingNeverChangesTheVoice(unittest.TestCase):
    """Only choosing a Natural voice sends an answer to Microsoft — adding lists them."""

    def test_the_install_path_never_sets_a_voice(self):
        src = (ROOT / "flow" / "home" / "voicepacks.py").read_text(encoding="utf-8")
        self.assertNotIn("set_voice", src)

    def test_voices_changed_rebuilds_the_lists_from_one_engine(self):
        from flow import speak
        from flow.speak import Voice

        sapi = Voice("Microsoft David", "Male", "en-US")
        cori = Voice("Piper en_GB-cori-high", "NotSet", "en-GB", engine="piper")
        with mock.patch.object(speak, "_ALL", [sapi]), \
                mock.patch.object(speak, "_CACHE", [sapi]), \
                mock.patch("flow.piper.voices", return_value=[cori]) as piper_voices, \
                mock.patch("flow.edge.voices", return_value=[]) as edge_voices, \
                mock.patch.object(speak, "_sapi_voices") as sapi_list:
            speak.voices_changed("piper")
            self.assertEqual(speak.installed_voices(), [cori])
            self.assertEqual(speak.all_voices(), [cori, sapi])
        piper_voices.assert_any_call(refresh=True)
        self.assertNotIn(mock.call(refresh=True), edge_voices.call_args_list)
        sapi_list.assert_not_called()


class TestHPageAndRoutes(unittest.TestCase):

    def setUp(self):
        from flow.home import demo

        self.home, self.session = demo.build()
        self.addCleanup(self.home.close)

    def test_the_models_page_carries_the_card(self):
        page = self.home.api.models({})
        packs = page["voice"]["packs"]
        self.assertEqual(set(packs), {"piper", "edge"})
        self.assertEqual(len(packs["piper"]["voices"]), len(vp.CATALOG))

    def test_an_unknown_engine_or_voice_or_action_is_refused(self):
        from flow.home.api import ApiError

        api = self.home.api
        with self.assertRaises(ApiError):
            api.voice_engine({"engine": "espeak"})
        with self.assertRaises(ApiError):
            api.piper_voice({"name": "en_GB-nobody-high", "action": "download"})
        with self.assertRaises(ApiError):
            api.piper_voice({"name": vp.CATALOG[0].key, "action": "play"})

    def test_the_voice_flow_speaks_with_cannot_be_deleted(self):
        from flow.home.api import ApiError

        key = vp.CATALOG[0].key
        self.session.speaker.voice = f"Piper {key}"
        with self.assertRaises(ApiError) as caught:
            self.home.api.piper_voice({"name": key, "action": "delete"})
        self.assertIn("choose another first", str(caught.exception))

    def test_every_button_is_wired_to_its_route(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        for act, route in (('"pack-add"', 'api("voices/engine"'),
                           ('"pack-update"', 'api("voices/engine"'),
                           ('"piper-download"', 'api("voices/piper"'),
                           ('"piper-cancel"', 'api("voices/piper"'),
                           ('"piper-delete"', 'api("voices/piper"')):
            with self.subTest(act=act):
                line = next(l for l in js.splitlines() if l.strip().startswith(act + ":"))
                self.assertIn(route, line)
        self.assertIn("packsBusy(data)", js)


class TestITheDownloadShipsBothEngines(unittest.TestCase):
    """A frozen download cannot install into itself, so it carries both engines."""

    def test_the_release_builds_with_both_extras(self):
        yml = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        build = next(line for line in yml.splitlines() if "pyinstaller --noconfirm" in line)
        self.assertIn("--extra voice", build)
        self.assertIn("--extra edge", build)

    def test_the_spec_collects_them(self):
        spec = (ROOT / "packaging" / "flow.spec").read_text(encoding="utf-8")
        self.assertIn('for _pkg in ("piper", "edge_tts"):', spec)
        self.assertIn("collect_all(_pkg)", spec)

    def test_but_not_the_hebrew_model_no_voice_here_opens(self):
        # Piper opens `nakdimon.onnx` only for a voice whose phonemes are Hebrew, and every
        # voice Flow offers is English: 18.9 MB of v0.6.0's zip carried nothing Flow could
        # say. Pinned both ways, so a Hebrew voice joining the catalogue fails here first.
        from flow.home.voicepacks import CATALOG

        self.assertTrue(all(v.key.startswith("en_") for v in CATALOG))
        spec = (ROOT / "packaging" / "flow.spec").read_text(encoding="utf-8")
        self.assertIn('UNUSED_DATA = {"nakdimon.onnx"}', spec)
        self.assertIn("os.path.basename(src) not in UNUSED_DATA", spec)


class TestJAnOldCopyIsOfferedAnUpdate(unittest.TestCase):
    """2026-11-23: the owner chose a Natural voice, pressed Preview, and nothing happened.

    Microsoft's speech service had refused edge-tts 7.2.8 since about 10 October (HTTP
    403 on the handshake; 7.3.1 spoke, both measured from this repository), and the card
    under the voice said "Added". An engine that is here but older than the oldest copy
    that works is now told apart from one that is added, offered the update, and - where
    Flow imports it at the moment of use - picked up without a restart.
    """

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.changed = mock.patch.object(vp, "_voices_changed").start()
        self.forget = mock.patch.object(vp, "_forget").start()
        self.addCleanup(mock.patch.stopall)

    def _updating(self, engine_module, package, old, *, lands=True, loaded=True):
        """Packs holding `old` of `package`, whose installer writes the pinned version."""
        def run(command, **kwargs):
            self.command = command
            if lands:
                packs.versions[package] = command[-1].split("==")[1]
            return subprocess.CompletedProcess(command, 0, "", "")

        packs = _Packs(self.folder, have={engine_module}, versions={package: old},
                       loaded={engine_module} if loaded else (), run=run)
        return packs

    def test_versions_are_compared_as_numbers(self):
        self.assertTrue(vp.too_old("7.2.8", "7.3"))
        self.assertFalse(vp.too_old("7.3.0", "7.3"))
        self.assertFalse(vp.too_old("7.3.1", "7.3"))
        # As text "7.10.0" sorts before "7.3"; as numbers it is newer.
        self.assertFalse(vp.too_old("7.10.0", "7.3"))

    def test_a_version_that_cannot_be_read_is_never_called_old(self):
        # Offering an update is a claim that the copy here does not work. Flow makes it
        # only about a version it could read and compare.
        for have in ("", "7.3rc1", "unknown"):
            with self.subTest(have=have):
                self.assertFalse(vp.too_old(have, "7.3"))

    def test_the_floor_refuses_what_the_service_refuses_and_passes_the_pin(self):
        package, floor = ENGINES["edge"]["spec"].split(">=")
        self.assertEqual(package, "edge-tts")
        self.assertTrue(vp.too_old("7.2.8", floor), "7.2.8 is the copy measured refused")
        self.assertFalse(vp.too_old(ENGINES["edge"]["pin"].split("==")[1], floor))

    def test_an_old_copy_is_not_called_added(self):
        packs = _Packs(self.folder, have={"edge_tts"}, versions={"edge-tts": "7.2.8"})
        edge = packs.snapshot()["edge"]
        self.assertTrue(edge["installed"])
        self.assertTrue(edge["outdated"])
        self.assertIn("silent", edge["old"])
        self.assertTrue(edge["can"], "there is an installer, so it can be updated")

    def test_a_current_copy_and_an_unreadable_one_are_left_alone(self):
        for versions in ({"edge-tts": "7.3.1"}, {}):
            with self.subTest(versions=versions):
                packs = _Packs(self.folder, have={"edge_tts"}, versions=versions)
                edge = packs.snapshot()["edge"]
                self.assertEqual((edge["installed"], edge["outdated"], edge["old"]),
                                 (True, False, ""))
                self.assertTrue(edge["can"])

    def test_an_engine_that_is_not_here_is_not_outdated(self):
        # A stale dist-info with no importable package beside it is "not added".
        packs = _Packs(self.folder, versions={"edge-tts": "7.2.8"})
        self.assertFalse(packs.outdated("edge"))
        self.assertFalse(packs.snapshot()["edge"]["outdated"])

    def test_a_download_that_cannot_install_says_it_cannot_update(self):
        packs = _Packs(self.folder, have={"edge_tts"}, versions={"edge-tts": "7.2.8"},
                       command=(None, "this download of Flow cannot add packages"))
        edge = packs.snapshot()["edge"]
        self.assertTrue(edge["outdated"])
        self.assertFalse(edge["can"])
        self.assertIn("cannot add packages", edge["why"])

    def test_the_update_installs_the_pin_and_drops_the_loaded_copy(self):
        packs = self._updating("edge_tts", "edge-tts", "7.2.8")
        job = _wait(packs.install("edge"))
        self.assertEqual((job.state, job.error), ("done", ""))
        self.assertEqual(self.command[-1], ENGINES["edge"]["pin"])
        # The running Flow imported the old copy when the voice was first tried; without
        # this the update would sit on disk and the next reply would be refused again.
        self.forget.assert_called_once_with("edge_tts")
        self.assertFalse(packs.snapshot()["edge"]["outdated"])
        self.changed.assert_called_once_with("edge")

    def test_a_copy_nothing_had_loaded_is_updated_without_touching_modules(self):
        packs = self._updating("edge_tts", "edge-tts", "7.2.8", loaded=False)
        self.assertEqual(_wait(packs.install("edge")).state, "done")
        self.forget.assert_not_called()

    def test_a_first_add_drops_nothing(self):
        def run(command, **kwargs):
            packs.have.add("edge_tts")
            return subprocess.CompletedProcess(command, 0, "", "")

        packs = _Packs(self.folder, run=run)
        self.assertEqual(_wait(packs.install("edge")).state, "done")
        self.forget.assert_not_called()

    def test_an_update_that_left_the_old_copy_says_so(self):
        packs = self._updating("edge_tts", "edge-tts", "7.2.8", lands=False)
        job = _wait(packs.install("edge"))
        self.assertEqual(job.state, "failed")
        self.assertIn("did not replace the old copy", job.error)
        self.forget.assert_not_called()
        self.changed.assert_not_called()

    def test_piper_is_never_reloaded_into_a_running_flow(self):
        # It holds a model and native code; an update is used after a restart, and says so.
        self.assertNotIn("piper", vp.RELOADS)
        packs = self._updating("piper", "piper-tts", "1.5.0")
        job = _wait(packs.install("piper"))
        self.assertEqual(job.state, "failed")
        self.assertIn("restart Flow", job.error)
        self.forget.assert_not_called()


class TestKForgettingAnEngine(unittest.TestCase):

    def test_the_package_and_its_submodules_go_and_nothing_else(self):
        names = ("zz_engine", "zz_engine.sub", "zz_engine.sub.deep", "zz_engine_other")
        with mock.patch.dict(sys.modules, {n: mock.MagicMock() for n in names}):
            vp._forget("zz_engine")
            self.assertEqual([n for n in names if n in sys.modules], ["zz_engine_other"])

    def test_edge_is_imported_at_the_moment_of_use(self):
        # What makes forgetting enough: `flow/edge.py` holds no module-level reference to
        # `edge_tts`, so the next reply imports whatever is on disk by then.
        import ast

        tree = ast.parse((ROOT / "flow" / "edge.py").read_text(encoding="utf-8"))
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        names = {a.name for n in top if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module for n in top if isinstance(n, ast.ImportFrom) and n.module}
        self.assertFalse({n for n in names if n.split(".")[0] == "edge_tts"})
        self.assertIn("edge", vp.RELOADS)


class TestLThePageSaysWhyAVoiceIsSilent(unittest.TestCase):

    def setUp(self):
        from flow.home import demo

        self.demo = demo
        self.home, self.session = demo.build()
        self.addCleanup(self.home.close)

    def test_preview_of_a_working_voice_is_an_acknowledgment(self):
        self.assertEqual(self.home.api.replies_preview({}), {"ok": True})
        self.assertEqual(len(self.session.speaker.said), 1)

    def test_preview_of_a_refused_voice_says_so_and_names_the_update(self):
        from flow import edge
        from flow.home.api import ApiError

        self.demo.old_voices(self.home, self.session)
        with self.assertRaises(ApiError) as caught:
            self.home.api.replies_preview({})
        said = str(caught.exception)
        self.assertTrue(said.startswith(edge.REFUSED), said)
        self.assertIn("Update them under Better voices", said)

    def test_a_refusal_of_a_current_copy_does_not_offer_an_update_that_is_not_there(self):
        from flow import edge
        from flow.home.api import ApiError

        self.session.speaker.trouble = lambda wait=0.0: edge.REFUSED
        with self.assertRaises(ApiError) as caught:
            self.home.api.replies_preview({})
        self.assertNotIn("Update", str(caught.exception))
        self.assertIn("Windows or Piper voice", str(caught.exception))

    def test_no_connection_is_said_as_it_is(self):
        from flow import edge
        from flow.home.api import ApiError

        self.session.speaker.trouble = lambda wait=0.0: edge.UNREACHABLE
        with self.assertRaises(ApiError) as caught:
            self.home.api.replies_preview({})
        self.assertEqual(str(caught.exception), edge.UNREACHABLE)

    def test_a_voice_that_did_not_start_is_not_an_ok(self):
        from flow.home.api import ApiError

        self.session.speaker.say = lambda text: False
        with self.assertRaises(ApiError) as caught:
            self.home.api.replies_preview({})
        self.assertIn("did not start", str(caught.exception))

    def test_the_wait_is_bounded_and_asked_of_the_speaker(self):
        from flow.home import api as api_mod

        waits = []
        self.session.speaker.trouble = lambda wait=0.0: waits.append(wait) or ""
        self.home.api.replies_preview({})
        self.assertEqual(waits, [api_mod.SAY_WAIT_SEC])
        self.assertLessEqual(api_mod.SAY_WAIT_SEC, 6.0)

    def test_the_models_page_carries_what_the_card_and_the_voice_row_read(self):
        self.demo.old_voices(self.home, self.session)
        voice = self.home.api.models({})["voice"]
        self.assertTrue(voice["packs"]["edge"]["outdated"])
        self.assertTrue(voice["packs"]["edge"]["old"])
        current = next(v for v in voice["voices"] if v["name"] == voice["current"])
        self.assertEqual(current["engine"], "edge")

    def test_the_page_draws_the_update_and_the_line_beside_the_voice(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('pk.edge.outdated ? updateEngine("edge", pk.edge, "Microsoft voices")',
                      js)
        self.assertIn('data-act="pack-update"', js)
        self.assertIn("This voice is silent until", js)
        # An old copy is never drawn as "Added": the update is tested first.
        line = next(l for l in js.splitlines() if "Added - choose one in the list" in l)
        self.assertLess(line.index("pk.edge.outdated"), line.index("pk.edge.installed"))


if __name__ == "__main__":
    unittest.main()


def setUpModule() -> None:
    """Collect on the main thread before this module's threads start. Tk tests earlier
    in the run leave `tkinter.Variable` cycles behind, and a collection that first runs
    on a worker thread finalises them there: `Tcl_AsyncDelete`, an abort that ends the
    whole suite with no summary (Windows py3.12, PR #34). See docs/history/PROGRESS.md."""
    import gc

    gc.collect()
