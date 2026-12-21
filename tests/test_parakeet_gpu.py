"""Parakeet on the GPU: parakeet.cpp's server as a helper process, and everything around it.

No real executable, no model and no network. The server is a small Python script that speaks
the same protocol (one `POST /v1/audio/transcriptions`, a `listening on` line when it is
ready, `--host`/`--port`/`--model`), run as a real subprocess so that what is asserted is the
process boundary itself: the arguments it is launched with, that it is waited for and timed
out, that a crash becomes a sentence, that stopping it ends it, and that a binary which is not
the pinned one is never run. Downloads go through `file://` URLs against shrunk tables.

What carries the feature, in the order a launch meets it:

  **Nothing unverified runs.** The helper is a downloaded executable. Its SHA-256 is pinned in
  the source and checked before every launch, and the release zip is checked before anything is
  taken out of it - and only two files are.

  **The helper cannot outlive Flow, and cannot listen on the network.** It is bound to 127.0.0.1
  with `--host`, and tied to the process with a Windows Job Object so a hard kill of Flow takes
  it too.

  **The backend is chosen by what is here**, CUDA when the NVIDIA runtime and a GPU are, else
  Vulkan, else none with the reason.
"""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flow.parakeet as parakeet  # noqa: E402
from flow.clean import WORD_CONF_MIN, invented_reason  # noqa: E402

#: Speaks parakeet-server's protocol, as far as Flow uses it. Behaviour is chosen by files
#: beside the "model" so a test can change the reply or make it misbehave without a restart:
#: `answer.json` (the reply), `mode.txt` ("oom", "crash", "slow", "die-after-first").
FAKE_SERVER = textwrap.dedent('''
    import json, sys, time
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from pathlib import Path

    args = sys.argv[1:]
    opt = {args[i]: args[i + 1] for i in range(0, len(args) - 1, 2) if args[i].startswith("--")}
    model = Path(opt["--model"])
    mode = (model.parent / "mode.txt").read_text().strip() if (model.parent / "mode.txt").exists() else ""
    (model.parent / "argv.json").write_text(json.dumps(sys.argv[1:]))
    if mode == "oom":
        print("ggml_cuda: cudaMalloc failed: out of memory", flush=True)
        sys.exit(1)
    if mode == "crash":
        print("something broke in the loader", flush=True)
        sys.exit(3)
    if mode == "slow":
        time.sleep(60)
    served = 0

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            global served
            n = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(n)
            served += 1
            if mode == "die-after-first" and served >= 2:
                import os
                os._exit(7)
            (model.parent / "last_request.bin").write_bytes(body)
            reply = (model.parent / "answer.json").read_text() if (model.parent / "answer.json").exists() else '{"text": "", "words": []}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(reply.encode())

    class Server(HTTPServer):
        # HTTPServer.server_bind asks `socket.getfqdn` for a name, a reverse-DNS lookup
        # that stalls for tens of seconds on GitHub's macOS runners - longer than the
        # start timeout. The real parakeet-server does no such thing.
        def server_bind(self):
            import socketserver
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]

    server = Server((opt["--host"], int(opt["--port"])), Handler)
    print(f"parakeet-server: listening on http://{opt['--host']}:{opt['--port']} (model: {model})", flush=True)
    server.serve_forever()
''')


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Case(unittest.TestCase):
    """A temp `~/.flow/models`, tiny pinned tables, and a fake server script."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.models = self.tmp / "models"
        self.exe_bytes = b"MZ fake server executable"
        self.zip_bytes = self.make_zip()
        runtime = parakeet.Runtime(
            "vulkan",
            parakeet.File("release-vulkan.zip", len(self.zip_bytes), _sha(self.zip_bytes)),
            _sha(self.exe_bytes), len(self.exe_bytes))
        self.model_bytes = b"gguf" * 8
        variant = parakeet.Variant(
            "gpu", "parakeet-tdt-0.6b-v3-gpu", None,
            (parakeet.File("m.gguf", len(self.model_bytes), _sha(self.model_bytes)),),
            repo=parakeet.VARIANTS["gpu"].repo, revision=parakeet.VARIANTS["gpu"].revision,
            runtime="gpu")
        for patcher in (
                mock.patch.object(parakeet, "MODELS_DIR", self.models),
                mock.patch.dict(parakeet.RUNTIMES, {"vulkan": runtime}),
                mock.patch.dict(parakeet.VARIANTS, {"gpu": variant}),
                mock.patch.object(parakeet, "gpu_backend", return_value=("vulkan", ""))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.runtime = runtime
        self.variant = variant

    def make_zip(self, extra=None, exe=None) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            zf.writestr("parakeet-v0.6.1-bin-win-vulkan-x64/parakeet-server.exe",
                        exe if exe is not None else self.exe_bytes)
            zf.writestr("parakeet-v0.6.1-bin-win-vulkan-x64/LICENSE", "MIT\n")
            zf.writestr("parakeet-v0.6.1-bin-win-vulkan-x64/README.md", "readme")
            zf.writestr("parakeet-v0.6.1-bin-win-vulkan-x64/parakeet-cli.exe", b"cli")
            for name, data in (extra or {}).items():
                zf.writestr(name, data)
        return out.getvalue()

    # -- fixtures ------------------------------------------------------------

    def install_runtime(self, exe_bytes=None):
        root = parakeet.runtime_dir("vulkan")
        root.mkdir(parents=True)
        (root / parakeet.SERVER_EXE).write_bytes(exe_bytes or self.exe_bytes)
        (root / "LICENSE").write_text("MIT\n")
        return root

    def install_model(self):
        root = parakeet.variant_dir("gpu")
        root.mkdir(parents=True, exist_ok=True)
        (root / "m.gguf").write_bytes(self.model_bytes)
        return root

    def served(self):
        """A fake server standing in for the executable: `(exe script, prefix)`."""
        script = self.tmp / "fake_server.py"
        script.write_text(FAKE_SERVER, encoding="utf-8")
        return script, [sys.executable]

    def helper(self, mode="", answer=None):
        script, prefix = self.served()
        model_dir = self.install_model()
        if mode:
            (model_dir / "mode.txt").write_text(mode)
        if answer is not None:
            (model_dir / "answer.json").write_text(json.dumps(answer))
        helper = parakeet._Helper(script, model_dir / "m.gguf", prefix=prefix)
        self.addCleanup(helper.stop)
        return helper, model_dir

    def starter(self, mode="", answer=None):
        """A `starter` for the transcriber that really spawns the fake server."""
        script, prefix = self.served()
        model_dir = self.install_model()
        if mode:
            (model_dir / "mode.txt").write_text(mode)
        if answer is not None:
            (model_dir / "answer.json").write_text(json.dumps(answer))
        made = []

        def start(backend, directory):
            helper = parakeet._Helper(script, model_dir / "m.gguf", prefix=prefix)
            helper.start(timeout=20)
            made.append(helper)
            return helper

        self.addCleanup(lambda: [h.stop() for h in made])
        return start, made, model_dir


def _answer(text, confs):
    words = [{"word": w, "start": 0.0, "end": 0.1, "conf": c}
             for w, c in zip(text.split(), confs)]
    return {"task": "transcribe", "text": text, "words": words}


class TestTheHelperProcess(_Case):
    def test_it_is_launched_bound_to_loopback_on_a_free_port_with_the_model(self):
        helper, model_dir = self.helper(answer=_answer("hello world", [0.9, 0.9]))
        helper.start(timeout=20)
        argv = json.loads((model_dir / "argv.json").read_text())
        opts = dict(zip(argv[::2], argv[1::2]))
        self.assertEqual(opts["--host"], "127.0.0.1")  # never the LAN
        self.assertEqual(opts["--model"], str(model_dir / "m.gguf"))
        self.assertEqual(int(opts["--port"]), helper.port)
        self.assertGreater(helper.port, 1023)
        self.assertEqual(helper.argv()[helper.argv().index("--host") + 1], "127.0.0.1")

    def test_a_decode_posts_a_wav_and_asks_for_word_confidences(self):
        helper, model_dir = self.helper(answer=_answer("hello world", [0.9, 0.8]))
        helper.start(timeout=20)
        answer = helper.recognise(np.full(1600, 0.1, dtype=np.float32))
        self.assertEqual(answer["text"], "hello world")
        sent = (model_dir / "last_request.bin").read_bytes()
        self.assertIn(b'name="response_format"', sent)
        self.assertIn(b"verbose_json", sent)
        self.assertIn(b'name="timestamp_granularities[]"', sent)  # without it: no confidences
        self.assertIn(b"RIFF", sent)
        self.assertIn(b"WAVE", sent)

    def test_the_audio_is_16_bit_mono_16k(self):
        import wave

        wav = parakeet._wav(np.array([0.0, 1.0, -1.0, 0.5], dtype=np.float32))
        with wave.open(io.BytesIO(wav)) as handle:
            self.assertEqual((handle.getnchannels(), handle.getsampwidth(),
                              handle.getframerate()), (1, 2, 16000))
            frames = np.frombuffer(handle.readframes(4), dtype="<i2")
        self.assertEqual(list(frames), [0, 32767, -32767, 16383])

    def test_it_waits_for_the_helper_to_say_it_is_listening_and_gives_up_after_the_bound(self):
        helper, _ = self.helper(mode="slow")
        started = time.monotonic()
        with self.assertRaises(parakeet.NotAvailable) as raised:
            helper.start(timeout=1.0)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("did not start", str(raised.exception))
        self.assertFalse(helper.alive)  # and it was not left running

    def test_out_of_video_memory_is_said_as_that(self):
        helper, _ = self.helper(mode="oom")
        with self.assertRaises(parakeet.NotAvailable) as raised:
            helper.start(timeout=20)
        # A Mac's GPU shares the machine's memory, so it is not called "video memory" there.
        self.assertIn("not enough free memory" if sys.platform == "darwin"
                      else "not enough video memory", str(raised.exception))

    def test_any_other_crash_carries_the_exit_code_and_its_last_words(self):
        helper, _ = self.helper(mode="crash")
        with self.assertRaises(parakeet.NotAvailable) as raised:
            helper.start(timeout=20)
        text = str(raised.exception)
        self.assertIn("exit 3", text)
        self.assertIn("something broke in the loader", text)

    def test_stopping_it_ends_the_process_and_is_idempotent(self):
        helper, _ = self.helper()
        helper.start(timeout=20)
        proc = helper.proc
        helper.stop()
        self.assertIsNotNone(proc.poll())
        self.assertFalse(helper.alive)
        helper.stop()  # twice is not an error

    def test_a_missing_executable_is_a_reason_not_a_traceback(self):
        helper = parakeet._Helper(self.tmp / "nope.exe", self.tmp / "m.gguf")
        with self.assertRaises(parakeet.NotAvailable) as raised:
            helper.start(timeout=5)
        self.assertIn("could not start", str(raised.exception))

    def test_the_cuda_runtime_dirs_go_on_the_helpers_path_and_only_its(self):
        seen = {}
        real = subprocess.Popen

        def spy(argv, **kwargs):
            seen.update(kwargs.get("env") or {})
            return real(argv, **kwargs)

        script, prefix = self.served()
        model_dir = self.install_model()
        helper = parakeet._Helper(script, model_dir / "m.gguf", ["C:\\cuda\\bin"], prefix)
        self.addCleanup(helper.stop)
        with mock.patch("subprocess.Popen", spy):
            helper.start(timeout=20)
        self.assertTrue(seen["PATH"].startswith("C:\\cuda\\bin" + os.pathsep))


@unittest.skipUnless(sys.platform == "win32", "Windows Job Objects")
class TestItDiesWithFlow(unittest.TestCase):
    def test_a_hard_killed_parent_takes_its_helper_with_it(self):
        parent_code = textwrap.dedent('''
            import subprocess, sys, time
            sys.path.insert(0, sys.argv[1])
            from flow import parakeet
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            ok = parakeet._bind_to_job(child)
            print(child.pid, ok, flush=True)
            time.sleep(120)
        ''')
        root = str(Path(__file__).resolve().parent.parent)
        parent = subprocess.Popen([sys.executable, "-c", parent_code, root],
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(parent.kill)
        self.addCleanup(parent.stdout.close)
        pid, ok = parent.stdout.readline().split()
        self.assertEqual(ok, "True")  # the OS accepted the job
        self.assertTrue(self.running(pid))
        parent.kill()  # a hard kill: no atexit, no finally, no goodbye
        deadline = time.time() + 15
        while self.running(pid) and time.time() < deadline:
            time.sleep(0.1)
        self.assertFalse(self.running(pid), "the helper outlived Flow")

    @staticmethod
    def running(pid) -> bool:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True).stdout
        return str(pid) in out

    def test_it_is_not_attempted_off_windows(self):
        with mock.patch.object(sys, "platform", "linux"):
            self.assertFalse(parakeet._bind_to_job(mock.Mock()))


class TestNothingUnverifiedRuns(_Case):
    def test_a_runtime_that_is_the_pinned_one_verifies(self):
        self.install_runtime()
        self.assertEqual(parakeet.verify_runtime("vulkan"),
                         parakeet.runtime_dir("vulkan") / parakeet.SERVER_EXE)

    def test_a_tampered_executable_is_refused_before_any_process_exists(self):
        root = self.install_runtime(exe_bytes=b"MZ fake server executXble")  # same size
        self.assertEqual(len(b"MZ fake server executXble"), self.runtime.exe_bytes)
        with mock.patch("subprocess.Popen") as spawn:
            with self.assertRaises(parakeet.NotAvailable) as raised:
                parakeet.start_helper("vulkan", self.install_model())
        spawn.assert_not_called()  # the file was never executed
        self.assertIn("does not match", str(raised.exception))
        self.assertIn(str(root), str(raised.exception))

    def test_it_is_checked_on_every_launch_not_once_at_install(self):
        self.install_runtime()
        parakeet.verify_runtime("vulkan")
        (parakeet.runtime_dir("vulkan") / parakeet.SERVER_EXE).write_bytes(
            b"MZ fake server executXble")
        with self.assertRaises(parakeet.NotAvailable):
            parakeet.verify_runtime("vulkan")

    def test_a_truncated_executable_is_not_even_present(self):
        self.install_runtime(exe_bytes=b"MZ")
        self.assertFalse(parakeet.runtime_present("vulkan"))
        with self.assertRaises(parakeet.NotAvailable):
            parakeet.verify_runtime("vulkan")

    def test_the_pinned_hashes_are_real_ones(self):
        for backend, runtime in (("cuda", parakeet.RUNTIMES["cuda"]),):
            self.assertEqual(len(runtime.exe_sha256), 64, backend)
            self.assertEqual(len(runtime.zip.sha256), 64, backend)

    def test_the_helper_is_warmed_and_marked_once_it_has_started(self):
        self.install_runtime()
        model_dir = self.install_model()
        (model_dir / "answer.json").write_text(json.dumps(_answer("x", [0.9])))
        script, prefix = self.served()
        real = parakeet._Helper

        def helper_with_prefix(exe, model, env_dirs=None, prefix_=None):
            return real(script, model, env_dirs, prefix)

        with mock.patch.object(parakeet, "_Helper", helper_with_prefix):
            helper = parakeet.start_helper("vulkan", model_dir)
        self.addCleanup(helper.stop)
        self.assertTrue(helper.alive)
        self.assertTrue((parakeet.runtime_dir("vulkan") / parakeet.LOADED_MARKER).exists())
        self.assertTrue((model_dir / "last_request.bin").exists())  # the warm-up decode


class TestTheGpuTranscriber(_Case):
    def audio(self):
        return np.full(1600, 0.1, dtype=np.float32)

    def make(self, mode="", answer=None):
        start, made, model_dir = self.starter(mode, answer)
        t = parakeet.ParakeetGpuTranscriber("vulkan", starter=start)
        self.addCleanup(t.unload)
        return t, made, model_dir

    def test_it_satisfies_the_surface_the_session_reads(self):
        t, _, _ = self.make()
        for name in ("text", "load", "unload", "take_drops"):
            self.assertTrue(callable(getattr(t, name)), name)
        self.assertEqual((t.engine, t.variant), ("parakeet", "gpu"))
        self.assertIsNone(getattr(t, "take_confidence", None))
        self.assertEqual((t.backend, t.device), ("vulkan", "vulkan"))

    def test_text_comes_back_from_the_helper(self):
        t, _, _ = self.make(answer=_answer("hello world", [0.95, 0.9]))
        self.assertEqual(t.text(self.audio()), "hello world")
        self.assertEqual(t.take_drops(), [])

    def test_the_helpers_per_word_scores_survive_with_the_raw_and_fixed_layers(self):
        t, _, _ = self.make(answer=_answer("hello world", [0.95, 0.4]))
        self.assertEqual(t.text(self.audio()), "hello world")
        self.assertEqual(t.take_decode(), {
            "heard": "hello world", "corrected": "hello world",
            "word_scores": [
                {"word": "hello", "score": 0.95, "scale": "word"},
                {"word": "world", "score": 0.4, "scale": "word"},
            ],
        })

    def test_loading_starts_the_process_once_and_unloading_ends_it(self):
        t, made, _ = self.make(answer=_answer("a", [0.9]))
        self.assertFalse(t.loaded)
        t.load()
        t.load()  # idempotent
        self.assertTrue(t.loaded)
        self.assertEqual(len(made), 1)
        proc = made[0].proc
        t.unload(wait=True)
        self.assertFalse(t.loaded)
        self.assertIsNotNone(proc.poll())  # the GPU's memory is what this gives back
        t.unload(wait=True)

    def test_default_unload_is_non_blocking_on_a_hung_helper(self):
        helper = mock.Mock(alive=True)
        stopped = []
        helper.stop.side_effect = lambda **kw: stopped.append(kw)
        t = parakeet.ParakeetGpuTranscriber("vulkan", starter=lambda _b, _d: helper)
        t.load()
        t.unload()
        self.assertFalse(t.loaded)
        self.assertEqual(stopped, [{"wait": False}])

    def test_retrying_once_on_free_port_bind_collision(self):
        model_dir = self.install_model()
        script = self.tmp / "collide_server.py"
        script.write_text(
            "import sys\n"
            "from pathlib import Path\n"
            "flag = Path(sys.argv[sys.argv.index('--model') + 1]).parent / 'collided'\n"
            "if not flag.exists():\n"
            "    flag.write_text('1')\n"
            "    print('bind failed: Address already in use', flush=True)\n"
            "    sys.exit(1)\n"
            + FAKE_SERVER,
            encoding="utf-8",
        )
        helper = parakeet._Helper(script, model_dir / "m.gguf", prefix=[sys.executable])
        self.addCleanup(helper.stop)
        helper.start(timeout=20)
        self.assertTrue(helper.alive)

    def test_early_exit_cleans_up_temp_log_and_helper_record(self):
        helper, _ = self.helper(mode="crash")
        with mock.patch("tempfile.mkstemp", wraps=parakeet.tempfile.mkstemp) as mk:
            with self.assertRaises(parakeet.NotAvailable):
                helper.start(timeout=20)
        self.assertEqual(helper._log, "")
        self.assertIsNone(helper._record)
        self.assertTrue(mk.called)

    def test_atexit_unregistered_on_stop(self):
        self.install_runtime()
        model_dir = self.install_model()
        (model_dir / "answer.json").write_text(json.dumps(_answer("x", [0.9])))
        script, prefix = self.served()
        real = parakeet._Helper
        with mock.patch.object(
            parakeet, "_Helper",
            lambda exe, model, env_dirs=None, _p=None: real(script, model, env_dirs, prefix),
        ), mock.patch.object(parakeet.atexit, "register") as reg, \
                mock.patch.object(parakeet.atexit, "unregister") as unreg:
            helper = parakeet.start_helper("vulkan", model_dir)
            helper.stop()
        reg.assert_called_once_with(helper.stop)
        unreg.assert_called_with(helper.stop)

    def test_loading_is_true_only_while_the_process_is_starting(self):
        seen = []
        start, made, _ = self.starter(answer=_answer("a", [0.9]))
        t = parakeet.ParakeetGpuTranscriber(
            "vulkan", starter=lambda b, d: (seen.append(t.loading), start(b, d))[1])
        self.addCleanup(t.unload)
        t.load()
        self.assertEqual(seen, [True])
        self.assertFalse(t.loading)

    def test_hotwords_and_final_are_accepted_and_ignored(self):
        t, _, _ = self.make(answer=_answer("hello", [0.9]))
        self.assertEqual(t.text(self.audio(), final=True, hotwords="Kubernetes"), "hello")

    def test_quiet_metal_final_keeps_a_borderline_word_unless_gain_replay_is_empty(self):
        audio = np.full(1600, 0.005, dtype=np.float32)
        first = ("Wait.", None, 0.4632)
        for replay, expected in (("", ""), ("Wait.", "Wait."), ("Weight.", "Wait.")):
            with self.subTest(replay=replay):
                t = parakeet.ParakeetGpuTranscriber("metal")
                with mock.patch.object(t, "load"), mock.patch.object(
                        t, "_recognise", side_effect=[first, (replay, None, 0.8)]) as decode:
                    self.assertEqual(t.text(audio, final=True), expected)
                self.assertEqual(decode.call_count, 2)
                self.assertAlmostEqual(float(np.max(decode.call_args.args[0])), 0.1)
                self.assertEqual([d.reason for d in t.take_drops()],
                                 [] if expected else ["unconfirmed-quiet-word"])

    def test_confirming_quiet_input_does_not_change_other_decodes(self):
        cases = [("metal", True, "Wait.", 0.50), ("metal", False, "Wait.", 0.46),
                 ("metal", True, "Wait here.", 0.46), ("vulkan", True, "Wait.", 0.46)]
        for backend, final, text, confidence in cases:
            with self.subTest(backend=backend, final=final, text=text, confidence=confidence):
                t = parakeet.ParakeetGpuTranscriber(backend)
                with mock.patch.object(t, "load"), mock.patch.object(
                        t, "_recognise", return_value=(text, None, confidence)) as decode:
                    self.assertEqual(t.text(self.audio() * 0.01, final=final), text)
                decode.assert_called_once()

    def test_a_failed_quiet_replay_preserves_the_first_result(self):
        t = parakeet.ParakeetGpuTranscriber("metal")
        answers = [("Wait.", None, 0.46), parakeet.NotAvailable("helper stopped")]
        with mock.patch.object(t, "load"), mock.patch.object(t, "_recognise", side_effect=answers):
            self.assertEqual(t.text(self.audio() * 0.01, final=True), "Wait.")

    def test_malformed_replay_is_not_evidence_of_silence(self):
        first = _answer("Wait.", [0.4632])
        for invalid in (None, {}, {"text": None}, {"text": "", "words": ["bad"]}):
            with self.subTest(replay=invalid):
                t = parakeet.ParakeetGpuTranscriber("metal")
                t._model = mock.Mock(alive=True)
                t._model.recognise.side_effect = [first, invalid]
                self.assertEqual(t.text(self.audio() * 0.01, final=True), "Wait.")
                self.assertEqual(t.take_drops(), [])

    def test_a_low_confidence_decode_is_dropped_with_its_evidence(self):
        t, _, _ = self.make(answer=_answer("Ha ha", [0.3, 0.3]))
        self.assertEqual(t.text(self.audio(), final=True), "")
        drops = t.take_drops()
        self.assertEqual([d.reason for d in drops], ["unconfident-words"])
        self.assertAlmostEqual(drops[0].conf, 0.3)
        self.assertIsNone(drops[0].avg_logprob)
        self.assertIn("conf=0.30", drops[0].describe())
        self.assertNotIn("Ha ha", drops[0].announce())  # never read the invention back
        self.assertEqual(t.take_drops(), [])

    def test_speech_at_the_measured_worst_percentile_is_kept(self):
        # p1 of 300 EdAcc clips: 0.52-0.53.
        t, _, _ = self.make(answer=_answer("I need to send the email", [0.53] * 6))
        self.assertEqual(t.text(self.audio()), "I need to send the email")

    def test_silence_answered_with_nothing_records_nothing(self):
        t, _, _ = self.make(answer={"text": "", "words": []})
        self.assertEqual(t.text(self.audio()), "")
        self.assertEqual(t.take_drops(), [])

    def test_a_filler_is_still_caught_by_the_list(self):
        t, _, _ = self.make(answer=_answer("Okay.", [0.39]))
        self.assertEqual(t.text(self.audio()), "")
        self.assertEqual([d.reason for d in t.take_drops()], ["filler"])

    def test_a_helper_that_dies_mid_session_is_a_sentence_and_the_next_decode_restarts_it(self):
        t, made, _ = self.make(mode="die-after-first", answer=_answer("hello", [0.9]))
        self.assertEqual(t.text(self.audio()), "hello")  # the warm-up was the first request
        with self.assertRaises(parakeet.NotAvailable) as raised:
            t.text(self.audio())
        self.assertIn("exit 7", str(raised.exception))
        self.assertFalse(t.loaded)
        # ...and the next utterance starts a fresh one rather than staying broken.
        t.load()
        self.assertEqual(len(made), 2)

    def test_no_backend_is_a_reason(self):
        t = parakeet.ParakeetGpuTranscriber(starter=mock.Mock())
        with mock.patch.object(parakeet, "gpu_backend", return_value=("", "no GPU here")):
            with self.assertRaises(parakeet.NotAvailable) as raised:
                t.load()
        self.assertIn("no GPU here", str(raised.exception))
        self.assertFalse(t.loading)

    def test_make_transcriber_picks_the_build_the_profile_resolves_to(self):
        self.install_model()
        self.install_runtime()
        self.assertIsInstance(parakeet.make_transcriber("gpu"), parakeet.ParakeetGpuTranscriber)
        self.assertIsInstance(parakeet.make_transcriber("auto"), parakeet.ParakeetTranscriber)
        self.assertEqual(type(parakeet.make_transcriber("int8")), parakeet.ParakeetTranscriber)

    def test_word_confidence_is_the_mean_and_never_a_fabricated_one(self):
        self.assertAlmostEqual(parakeet.mean_word_conf([{"conf": 0.5}, {"conf": 1.0}]), 0.75)
        self.assertIsNone(parakeet.mean_word_conf([]))
        self.assertIsNone(parakeet.mean_word_conf(None))
        self.assertIsNone(parakeet.mean_word_conf([{"word": "x"}]))


class TestTheGate(unittest.TestCase):
    def test_a_confidence_below_the_bar_is_dropped_and_named(self):
        self.assertEqual(invented_reason("Ha ha", None, None, None, None, 0.30),
                         "unconfident-words")
        self.assertEqual(invented_reason("Ha ha", mean_word_conf=WORD_CONF_MIN - 0.01),
                         "unconfident-words")

    def test_at_or_above_it_is_kept(self):
        self.assertIsNone(invented_reason("I need the report", mean_word_conf=WORD_CONF_MIN))
        self.assertIsNone(invented_reason("I need the report", mean_word_conf=0.53))

    def test_no_reading_is_no_evidence(self):
        self.assertIsNone(invented_reason("I need the report", mean_word_conf=None))

    def test_the_bar_is_the_log_prob_bar_carried_over(self):
        from flow.clean import TOKEN_LOGPROB_MIN
        import math

        self.assertAlmostEqual(WORD_CONF_MIN, math.exp(TOKEN_LOGPROB_MIN), delta=0.005)

    def test_the_two_signals_are_independent_and_whisper_ignores_both(self):
        self.assertEqual(invented_reason("It is.", None, None, None, -1.1, 0.9),
                         "unconfident-tokens")
        for ns in (0.01, 0.9):
            with self.subTest(ns=ns):
                self.assertEqual(
                    invented_reason("I need the report", ns, -0.2, None, -9.0, 0.01),
                    invented_reason("I need the report", ns, -0.2))

    def test_a_reason_the_surfaces_can_say(self):
        from flow.asr import _REASON_WORDS
        from flow.home.api import SET_ASIDE_WHY

        self.assertIn("unconfident-words", _REASON_WORDS)
        self.assertIn("unconfident-words", SET_ASIDE_WHY)


class TestTheBackendChoice(unittest.TestCase):
    def detect(self, platform="win32", nvidia=True, dirs=("C:\\cuda",), vulkan=True):
        with mock.patch.object(sys, "platform", platform), \
                mock.patch.object(parakeet, "_nvidia_present", return_value=nvidia), \
                mock.patch.object(parakeet, "cuda_dirs", return_value=list(dirs)), \
                mock.patch.object(parakeet, "_vulkan_loader", return_value=vulkan):
            return parakeet._detect_backend()

    def test_cuda_when_the_runtime_and_an_nvidia_gpu_are_here(self):
        self.assertEqual(self.detect(), ("cuda", ""))

    def test_vulkan_when_cuda_is_not_installed(self):
        self.assertEqual(self.detect(dirs=()), ("vulkan", ""))

    def test_vulkan_on_a_machine_with_no_nvidia_gpu(self):
        self.assertEqual(self.detect(nvidia=False, dirs=()), ("vulkan", ""))

    def test_none_with_the_fix_named_when_there_is_an_nvidia_gpu_and_nothing_to_run_it(self):
        backend, why = self.detect(dirs=(), vulkan=False)
        self.assertEqual(backend, "")
        self.assertIn('[cuda]', why)

    def test_none_when_there_is_no_gpu_driver_at_all(self):
        backend, why = self.detect(nvidia=False, dirs=(), vulkan=False)
        self.assertEqual(backend, "")
        self.assertIn("no GPU", why)

    def test_linux_has_no_gpu_build_yet(self):
        backend, why = self.detect(platform="linux")
        self.assertEqual(backend, "")
        self.assertIn("Windows", why)

    def test_apple_silicon_is_metal_whatever_the_windows_probes_say(self):
        with mock.patch.object(parakeet, "_apple_silicon", return_value=True):
            self.assertEqual(self.detect(platform="darwin"), ("metal", ""))

    def test_an_intel_mac_has_none_and_says_why(self):
        with mock.patch.object(parakeet, "_apple_silicon", return_value=False):
            backend, why = self.detect(platform="darwin")
        self.assertEqual(backend, "")
        self.assertIn("Apple silicon", why)

    def test_rosetta_python_on_apple_silicon_still_finds_metal(self):
        # An x86_64 interpreter on an arm64 Mac: the kernel's answer decides, not Python's.
        done = subprocess.CompletedProcess([], 0, stdout="1\n")
        with mock.patch("platform.machine", return_value="x86_64"), \
                mock.patch.object(parakeet.subprocess, "run", return_value=done):
            self.assertTrue(parakeet._apple_silicon())
        with mock.patch("platform.machine", return_value="x86_64"), \
                mock.patch.object(parakeet.subprocess, "run", side_effect=OSError):
            self.assertFalse(parakeet._apple_silicon())

    def test_the_answer_is_remembered_and_can_be_refreshed(self):
        with mock.patch.object(parakeet, "_backend_cache", None), \
                mock.patch.object(parakeet, "_detect_backend",
                                  side_effect=[("vulkan", ""), ("cuda", "")]) as detect:
            self.assertEqual(parakeet.gpu_backend(), ("vulkan", ""))
            self.assertEqual(parakeet.gpu_backend(), ("vulkan", ""))
            self.assertEqual(parakeet.gpu_backend(refresh=True), ("cuda", ""))
        self.assertEqual(detect.call_count, 2)


class TestTheCudaRuntimeIsFoundInTheWheels(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def wheel(self, name, dlls):
        d = self.tmp / name
        d.mkdir()
        for dll in dlls:
            (d / dll).write_bytes(b"")
        return str(d)

    def test_the_three_dlls_across_the_wheels_are_enough(self):
        dirs = [self.wheel("cublas", ["cublas64_12.dll", "cublasLt64_12.dll"]),
                self.wheel("cuda_runtime", ["cudart64_12.dll"])]
        with mock.patch("flow.asr._wheel_dll_dirs", return_value=dirs), \
                mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(parakeet.cuda_dirs(), sorted(dirs))

    def test_one_missing_means_none(self):
        dirs = [self.wheel("cublas", ["cublas64_12.dll", "cublasLt64_12.dll"])]
        with mock.patch("flow.asr._wheel_dll_dirs", return_value=dirs), \
                mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(parakeet.cuda_dirs(), [])

    def test_a_system_cuda_install_on_path_counts(self):
        sysdir = self.wheel("toolkit", list(parakeet.CUDA_DLLS))
        with mock.patch("flow.asr._wheel_dll_dirs", return_value=[]), \
                mock.patch.dict(os.environ, {"PATH": sysdir, "PATHEXT": ".COM;.EXE;.BAT"}):
            self.assertEqual(parakeet.cuda_dirs(), [sysdir])

    def test_the_frozen_app_uses_setup_libraries_without_path_changes(self):
        local = self.wheel("cuda", list(parakeet.CUDA_DLLS))
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", str(self.tmp / "Flow Desktop.exe")), \
                mock.patch("flow.asr._wheel_dll_dirs", return_value=[]), \
                mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(parakeet.cuda_dirs(), [local])

    def test_driver_lookup_rejects_relative_windows_roots(self):
        for name in ("SystemRoot", "ProgramFiles"):
            with self.subTest(name=name), mock.patch.dict(
                    os.environ, {"SystemRoot": "", "ProgramFiles": "", name: "relative"}), \
                    mock.patch.object(Path, "is_file", lambda p: not p.is_absolute()), \
                    mock.patch("shutil.which", return_value=None):
                self.assertIsNone(parakeet._nvidia_smi())

    def test_the_driver_tool_can_live_outside_path(self):
        tool = self.tmp / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe"
        tool.parent.mkdir(parents=True)
        tool.touch()
        with mock.patch.dict(os.environ, {"ProgramFiles": str(self.tmp),
                                          "SystemRoot": str(self.tmp), "PATH": ""}):
            self.assertEqual(parakeet._nvidia_smi(), str(tool))

    def test_the_wheel_the_extra_adds_is_the_runtime_dll(self):
        self.assertIn("cudart64_12.dll", parakeet.CUDA_DLLS)
        text = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(
            encoding="utf-8")
        self.assertIn("nvidia-cuda-runtime-cu12", text)
        self.assertIn("nvidia-cublas-cu12", text)


class TestTheDownloads(_Case):
    def urls(self):
        (self.tmp / "serve").mkdir(exist_ok=True)
        (self.tmp / "serve" / self.runtime.zip.name).write_bytes(self.zip_bytes)
        (self.tmp / "serve" / "m.gguf").write_bytes(self.model_bytes)
        return (lambda name: (self.tmp / "serve" / name).as_uri(),)

    def fetch(self, **kw):
        (url,) = self.urls()
        return parakeet.fetch("gpu", backend="vulkan", url_for=url, runtime_url_for=url, **kw)

    def test_both_land_and_the_variant_is_then_present(self):
        dest = self.fetch()
        self.assertEqual(dest, parakeet.variant_dir("gpu"))
        self.assertTrue(parakeet.runtime_present("vulkan"))
        self.assertTrue(parakeet.model_present("gpu"))

    def test_only_the_executable_and_its_licence_are_taken_from_the_zip(self):
        self.fetch()
        names = sorted(p.name for p in parakeet.runtime_dir("vulkan").iterdir())
        self.assertEqual(names, ["LICENSE", parakeet.SERVER_EXE])  # not the cli, not the readme

    def test_a_member_that_climbs_out_is_never_considered(self):
        self.zip_bytes = self.make_zip(extra={"../parakeet-server.exe": b"evil",
                                              "/abs/LICENSE": b"evil"})
        # The pinned table must describe the new zip for it to be downloaded at all.
        self.runtime = parakeet.Runtime(
            "vulkan", parakeet.File("release-vulkan.zip", len(self.zip_bytes),
                                    _sha(self.zip_bytes)),
            self.runtime.exe_sha256, self.runtime.exe_bytes)
        with mock.patch.dict(parakeet.RUNTIMES, {"vulkan": self.runtime}):
            self.fetch()
        self.assertFalse((self.models / "parakeet-server.exe").exists())
        self.assertFalse((self.tmp / "parakeet-server.exe").exists())
        self.assertEqual((parakeet.runtime_dir("vulkan") / parakeet.SERVER_EXE).read_bytes(),
                         self.exe_bytes)

    def test_a_zip_that_is_not_the_pinned_one_is_refused_before_anything_is_extracted(self):
        (self.tmp / "serve").mkdir()
        (self.tmp / "serve" / self.runtime.zip.name).write_bytes(
            self.zip_bytes[:-1] + b"X")  # same size, different bytes
        (self.tmp / "serve" / "m.gguf").write_bytes(self.model_bytes)
        url = lambda name: (self.tmp / "serve" / name).as_uri()  # noqa: E731
        with self.assertRaises(parakeet.NotAvailable) as raised:
            parakeet.fetch("gpu", backend="vulkan", url_for=url, runtime_url_for=url)
        self.assertIn("checksum", str(raised.exception))
        self.assertFalse(parakeet.runtime_dir("vulkan").exists())
        self.assertFalse(parakeet.variant_dir("gpu").exists())

    def test_an_executable_in_the_zip_that_this_flow_does_not_pin_is_refused(self):
        bad = self.make_zip(exe=b"MZ some other executable!")
        self.runtime = parakeet.Runtime(
            "vulkan", parakeet.File("release-vulkan.zip", len(bad), _sha(bad)),
            self.runtime.exe_sha256, self.runtime.exe_bytes)
        self.zip_bytes = bad
        with mock.patch.dict(parakeet.RUNTIMES, {"vulkan": self.runtime}):
            with self.assertRaises(parakeet.NotAvailable) as raised:
                self.fetch()
        self.assertIn("not the one this Flow pins", str(raised.exception))
        self.assertFalse(parakeet.runtime_dir("vulkan").exists())

    def test_progress_counts_both_downloads_as_one_bar(self):
        seen = []
        self.fetch(progress=lambda done, total: seen.append((done, total)))
        total = self.runtime.zip.size + self.variant.bytes
        self.assertEqual({t for _, t in seen}, {total})
        self.assertEqual(seen[-1][0], total)
        self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))

    def test_what_is_already_here_is_not_fetched_again(self):
        self.install_runtime()
        seen = []
        self.fetch(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen[-1], (self.variant.bytes, self.variant.bytes))  # no zip in it
        # A model that is here is not re-downloaded for the sake of a helper either.
        seen.clear()
        shutil_rmtree(parakeet.runtime_dir("vulkan"))
        self.fetch(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen[-1], (self.runtime.zip.size, self.runtime.zip.size))

    def test_a_cancel_leaves_nothing_behind(self):
        asked = []

        def cancelled():
            asked.append(1)
            return len(asked) > 1

        with mock.patch.object(parakeet, "_CHUNK", 8):
            with self.assertRaises(parakeet.Cancelled):
                self.fetch(cancelled=cancelled)
        self.assertFalse(parakeet.runtime_dir("vulkan").exists())
        self.assertFalse(parakeet.variant_dir("gpu").exists())
        leftovers = [p for p in self.models.iterdir()] if self.models.exists() else []
        self.assertEqual(leftovers, [])

    def test_no_backend_is_a_reason(self):
        with mock.patch.object(parakeet, "gpu_backend", return_value=("", "no GPU here")):
            with self.assertRaises(parakeet.NotAvailable) as raised:
                parakeet.fetch("gpu")
        self.assertIn("no GPU here", str(raised.exception))

    def test_the_default_sources_are_the_pinned_tag_and_commit(self):
        self.assertEqual(
            parakeet.release_url("parakeet-v0.6.1-bin-win-cuda-x64.zip"),
            "https://github.com/mudler/parakeet.cpp/releases/download/v0.6.1/"
            "parakeet-v0.6.1-bin-win-cuda-x64.zip")
        v = parakeet.VARIANTS["gpu"]
        self.assertEqual(parakeet.hub_url("m.gguf", v.repo, v.revision),
                         f"https://huggingface.co/mudler/parakeet-cpp-gguf/resolve/{v.revision}/m.gguf")
        self.assertNotIn("/main/", parakeet.hub_url("m.gguf", v.repo, v.revision))

    def test_the_default_url_for_the_helper_is_a_release_asset_and_for_the_model_the_hub(self):
        seen = []

        def refuse(request, timeout=None):
            seen.append(request.full_url)
            raise OSError("no network in tests")

        with mock.patch("urllib.request.urlopen", refuse):
            with self.assertRaises(parakeet.NotAvailable):
                parakeet.fetch("gpu", backend="vulkan")
        self.assertEqual(seen, [parakeet.release_url(self.runtime.zip.name)])
        self.assertTrue(seen[0].startswith("https://github.com/mudler/parakeet.cpp/"))


def shutil_rmtree(path):
    import shutil

    shutil.rmtree(path)


class TestTheShippedGpuTables(unittest.TestCase):
    def test_the_sizes_and_pins_are_what_was_published(self):
        gpu = parakeet.VARIANTS["gpu"]
        self.assertEqual(gpu.bytes, 940_663_680)
        self.assertEqual(gpu.files[0].name, "tdt-0.6b-v3-q8_0.gguf")
        self.assertEqual(gpu.files[0].sha256,
                         "4d69a4a6683f4f2d952bad794c1357ca6eb628027695b4699c5a9ad4cd07d757")
        self.assertEqual(gpu.revision, "741158ae71e64ef5c89385862c18f777d07a97a1")
        self.assertEqual(gpu.runtime, "gpu")
        self.assertEqual(parakeet.RUNTIMES["cuda"].zip.size, 313_314_291)
        self.assertEqual(parakeet.RUNTIMES["vulkan"].zip.size, 36_194_416)
        self.assertEqual(parakeet.RUNTIMES["cuda"].zip.sha256,
                         "561880a4392048b169522d35545d03282f6baf2964c0f5ada77efed4074ed389")
        self.assertEqual(parakeet.RUNTIMES["vulkan"].zip.sha256,
                         "1b9adfb041394ebd016865a15699614a3c095876e07e7c3d67669d5a00cdda86")
        self.assertEqual(parakeet.CPP_VERSION, "v0.6.1")

    def test_the_helpers_live_beside_the_models_under_a_versioned_name(self):
        self.assertEqual(parakeet.RUNTIMES["cuda"].dirname, "parakeet-cpp-v0.6.1-cuda")
        self.assertEqual(parakeet.RUNTIMES["vulkan"].dirname, "parakeet-cpp-v0.6.1-vulkan")

    def test_the_one_url_opener_is_still_this_module(self):
        # tests/test_version.py counts modules that hold one; this file is why it is two.
        src = (Path(__file__).resolve().parent.parent / "flow" / "parakeet.py").read_text(
            encoding="utf-8")
        self.assertEqual(src.count("urllib.request.urlopen("), 1)


class TestTheGpuVariantIsAProfileChoice(_Case):
    def test_auto_keeps_english_on_vulkan_with_v3_cached(self):
        from flow.profile import PARAKEET_MODELS

        self.assertIn("gpu", PARAKEET_MODELS)
        self.assertEqual(PARAKEET_MODELS, parakeet.VARIANT_CHOICES)
        self.install_runtime()
        self.install_model()
        self.assertEqual(parakeet.resolve_variant("auto"), "v2-int8")
        self.assertEqual(parakeet.resolve_variant("fp32"), "fp32")  # an explicit choice wins

    def test_auto_skips_it_when_there_is_no_backend_even_with_the_files(self):
        self.install_runtime()
        self.install_model()
        with mock.patch.object(parakeet, "gpu_backend", return_value=("", "no GPU")), \
                mock.patch.object(parakeet, "runtime_installed", return_value=(True, "")):
            self.assertEqual(parakeet.resolve_variant("auto"), "v2-int8")

    def test_the_model_alone_is_not_the_variant_the_helper_is_part_of_it(self):
        self.install_model()
        self.assertFalse(parakeet.model_present("gpu"))
        self.install_runtime()
        self.assertTrue(parakeet.model_present("gpu"))

    def test_auto_uses_only_qualified_english_gpu_builds(self):
        for backend in ("cuda", "metal"):
            with mock.patch.object(parakeet, "gpu_backend", return_value=(backend, "")):
                self.assertEqual(parakeet.resolve_variant("auto"), "v2-gpu")

    def test_the_gpu_build_needs_no_addon_and_the_others_still_do(self):
        with mock.patch.object(parakeet, "runtime_installed",
                               return_value=(False, parakeet.INSTALL_HINT)):
            self.assertEqual(parakeet.missing_runtime("gpu"), "")
            self.assertEqual(parakeet.missing_runtime("fp32"), parakeet.INSTALL_HINT)
            self.assertEqual(parakeet.missing_runtime("int8"), parakeet.INSTALL_HINT)
        with mock.patch.object(parakeet, "gpu_backend", return_value=("", "no GPU here")):
            self.assertEqual(parakeet.missing_runtime("gpu"), "no GPU here")

    def test_the_download_size_adds_the_helper_only_when_it_is_missing(self):
        self.assertEqual(parakeet.download_size("gpu"),
                         self.variant.bytes + self.runtime.zip.size)
        self.install_runtime()
        self.assertEqual(parakeet.download_size("gpu"), self.variant.bytes)
        self.assertEqual(parakeet.download_size("int8"), parakeet.VARIANTS["int8"].bytes)
        self.assertEqual(parakeet.sources("gpu"), "huggingface.co and github.com")
        self.assertEqual(parakeet.sources("fp32"), "huggingface.co")

    def test_the_installed_size_counts_the_helper(self):
        self.install_model()
        self.install_runtime()
        self.assertEqual(parakeet.installed_bytes("gpu"),
                         len(self.model_bytes) + len(self.exe_bytes))

    def test_the_load_estimate_is_honest_about_the_first_cuda_load(self):
        with mock.patch.object(parakeet, "gpu_backend", return_value=("cuda", "")):
            runtime_dir = parakeet.runtime_dir("cuda")
            self.assertEqual(parakeet.load_seconds("gpu"), parakeet.GPU_FIRST_LOAD_SEC["cuda"])
            runtime_dir.mkdir(parents=True)
            (runtime_dir / parakeet.LOADED_MARKER).write_text("x")
            self.assertEqual(parakeet.load_seconds("gpu"), parakeet.GPU_LOAD_SEC["cuda"])
        self.assertEqual(parakeet.load_seconds("gpu"), parakeet.GPU_LOAD_SEC["vulkan"])
        self.assertEqual(parakeet.load_seconds("fp32"), parakeet.LOAD_SEC["fp32"])
        self.assertGreater(parakeet.GPU_FIRST_LOAD_SEC["cuda"], parakeet.GPU_LOAD_SEC["cuda"])


class TestTheMainPathKnowsTheGpuBuild(unittest.TestCase):
    def test_the_factory_builds_the_gpu_transcriber_for_a_gpu_choice(self):
        with mock.patch.object(parakeet, "model_present", return_value=True):
            t = parakeet.make_transcriber("gpu")
        self.assertIsInstance(t, parakeet.ParakeetGpuTranscriber)


_HAS_GPU_BUILD = parakeet.model_present("gpu") and parakeet.gpu_backend()[0] != ""


@unittest.skipUnless(_HAS_GPU_BUILD, "the Parakeet GPU build is not installed")
class TestParakeetGpuReal(unittest.TestCase):
    """The real helper and model, when this machine has them. Skipped everywhere else."""

    def test_it_loads_decodes_silence_and_unloads(self):
        t = parakeet.ParakeetGpuTranscriber()
        try:
            t.load()
            self.assertTrue(t.loaded)
            self.assertEqual(t.text(np.zeros(16000, dtype=np.float32)), "")
        finally:
            proc = t._model.proc if t._model is not None else None
            t.unload(wait=True)
        if proc is not None:
            self.assertIsNotNone(proc.poll())


if __name__ == "__main__":  # pragma: no cover
    unittest.main(verbosity=2)


class TestEachBuildSaysWhatItIs(unittest.TestCase):
    """What the trace records about a Parakeet decode: build, pinned model, runtime."""

    def test_the_cpu_builds_name_their_pinned_model_and_runtime(self):
        for key in ("fp32", "int8"):
            got = dict(parakeet.ParakeetTranscriber(key).identity())
            self.assertEqual(got["engine"], f"parakeet-{key}")
            variant = parakeet.VARIANTS[key]
            self.assertEqual(got[f"model:{variant.name}"],
                             variant.revision)
            self.assertIn("onnx-asr", got)
            self.assertIn("onnxruntime", got)

    def test_english_gpu_keeps_its_own_weights_and_reports_the_real_backend(self):
        with mock.patch.object(parakeet, "gpu_backend", return_value=("metal", "")):
            asr = parakeet.make_transcriber("v2-gpu")
            got = dict(asr.identity())
            self.assertEqual(got["model:parakeet-tdt-0.6b-v2-gpu"],
                             "07a08a3a405d20c5434b9a1442f6e6cf571f57ad")
            self.assertEqual(got["parakeet.cpp"], "v0.6.1-metal")
            self.assertEqual(parakeet.VARIANTS[asr.variant].bytes, 903_835_936)

    def test_the_gpu_build_names_the_helper_that_actually_runs(self):
        got = dict(parakeet.ParakeetGpuTranscriber(backend="cuda").identity())
        self.assertEqual(got["engine"], "parakeet-gpu")
        self.assertEqual(got["parakeet.cpp"], f"{parakeet.CPP_VERSION}-cuda")
        # The pinned hash `verify_runtime` refuses to launch without: the binary that ran.
        self.assertEqual(got[parakeet.SERVER_EXE], parakeet.RUNTIMES["cuda"].exe_sha256[:16])
        self.assertNotIn("onnx-asr", got)

    def test_every_value_survives_the_traces_redaction_guard(self):
        # `diag` writes only short tokens; anything else lands as <refused>, which would
        # make the record exist and say nothing.
        from flow.diag import _TOKEN

        for t in (parakeet.ParakeetTranscriber("fp32"), parakeet.ParakeetTranscriber("int8"),
                  parakeet.ParakeetGpuTranscriber(backend="cuda"),
                  parakeet.ParakeetGpuTranscriber(backend="vulkan")):
            for component, version in t.identity():
                self.assertRegex(version, _TOKEN, f"{component}={version!r}")


class TestTheMetalBuild(_Case):
    """The macOS release: a `.tar.gz`, an executable with no extension and mode bits to
    set, and no Job Object - so the clean-up after a hard kill happens at the next start."""

    def make_tar(self, exe=None, extra=None) -> bytes:
        import tarfile

        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as tf:
            def add(name, data, kind=tarfile.REGTYPE, link=""):
                info = tarfile.TarInfo(name)
                info.type, info.linkname, info.size = kind, link, len(data)
                info.mode = 0o644
                tf.addfile(info, io.BytesIO(data) if kind == tarfile.REGTYPE else None)
            base = "parakeet-v0.6.1-bin-macos-metal-arm64/"
            add(base + "parakeet-server", exe if exe is not None else self.exe_bytes)
            add(base + "LICENSE", b"MIT\n")
            add(base + "README.md", b"readme")
            add(base + "parakeet-cli", b"cli")
            for name, (data, kind, link) in (extra or {}).items():
                add(name, data, kind, link)
        return out.getvalue()

    def metal(self, tar_bytes):
        runtime = parakeet.Runtime(
            "metal", parakeet.File("release-metal.tar.gz", len(tar_bytes), _sha(tar_bytes)),
            _sha(self.exe_bytes), len(self.exe_bytes), exe="parakeet-server")
        serve = self.tmp / "serve"
        serve.mkdir(exist_ok=True)
        (serve / runtime.zip.name).write_bytes(tar_bytes)
        (serve / "m.gguf").write_bytes(self.model_bytes)
        url = lambda name: (serve / name).as_uri()  # noqa: E731
        patches = (mock.patch.dict(parakeet.RUNTIMES, {"metal": runtime}),
                   mock.patch.object(parakeet, "gpu_backend", return_value=("metal", "")))
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return url

    def test_the_tarball_lands_with_only_the_server_and_its_licence(self):
        url = self.metal(self.make_tar())
        parakeet.fetch("gpu", backend="metal", url_for=url, runtime_url_for=url)
        root = parakeet.runtime_dir("metal")
        self.assertEqual(sorted(p.name for p in root.iterdir()), ["LICENSE", "parakeet-server"])
        self.assertTrue(parakeet.runtime_present("metal"))
        self.assertTrue(parakeet.model_present("gpu"))
        self.assertEqual(parakeet.verify_runtime("metal"), root / "parakeet-server")

    @unittest.skipIf(sys.platform == "win32", "mode bits are a POSIX question")
    def test_the_server_is_executable_after_it_is_unpacked(self):
        url = self.metal(self.make_tar())
        parakeet.fetch("gpu", backend="metal", url_for=url, runtime_url_for=url)
        exe = parakeet.runtime_dir("metal") / "parakeet-server"
        self.assertTrue(os.access(exe, os.X_OK))  # 0644 in the tar: a PermissionError at Popen

    def test_a_symlink_or_a_climbing_member_is_never_what_is_taken(self):
        import tarfile

        url = self.metal(self.make_tar(extra={
            "parakeet-server": (b"", tarfile.SYMTYPE, "/bin/sh"),
            "../parakeet-server": (b"evil", tarfile.REGTYPE, ""),
        }))
        parakeet.fetch("gpu", backend="metal", url_for=url, runtime_url_for=url)
        exe = parakeet.runtime_dir("metal") / "parakeet-server"
        self.assertFalse(exe.is_symlink())
        self.assertEqual(exe.read_bytes(), self.exe_bytes)
        self.assertFalse((self.tmp / "parakeet-server").exists())

    def test_a_tarball_with_an_unpinned_server_is_refused(self):
        url = self.metal(self.make_tar(exe=b"\xcf\xfa\xed\xfe some other server"))
        with self.assertRaises(parakeet.NotAvailable) as raised:
            parakeet.fetch("gpu", backend="metal", url_for=url, runtime_url_for=url)
        self.assertIn("not the one this Flow pins", str(raised.exception))
        self.assertFalse(parakeet.runtime_dir("metal").exists())

    def test_a_corrupt_tarball_is_a_reason_not_a_crash(self):
        url = self.metal(b"\x1f\x8b not really gzip at all")
        with self.assertRaises(parakeet.NotAvailable) as raised:
            parakeet.fetch("gpu", backend="metal", url_for=url, runtime_url_for=url)
        self.assertIn("could not unpack", str(raised.exception))


class TestTheShippedMetalPin(unittest.TestCase):
    def test_the_pin_is_the_published_macos_arm64_release(self):
        # Downloaded and hashed on an M5 Pro, 2026-12-06; the archive digest is GitHub's own.
        metal = parakeet.RUNTIMES["metal"]
        self.assertEqual(metal.zip.name, "parakeet-v0.6.1-bin-macos-metal-arm64.tar.gz")
        self.assertEqual(metal.zip.size, 2_587_801)
        self.assertEqual(metal.zip.sha256,
                         "bc97b5e6253e928d1127f48f08242324317495ef8708e31db1e09b9537d1bb74")
        self.assertEqual((metal.exe, metal.exe_bytes), ("parakeet-server", 3_508_784))
        self.assertEqual(metal.exe_sha256,
                         "868881f3da9bc9c5e72e57fe0d9e8a66bb84199cb374b7814e159d4f5917c6ba")
        self.assertEqual(metal.dirname, "parakeet-cpp-v0.6.1-metal")
        self.assertEqual(parakeet.BACKEND_LABEL["metal"], "Metal")

    def test_the_windows_helpers_keep_their_exe_name(self):
        for backend in ("cuda", "vulkan"):
            self.assertEqual(parakeet.RUNTIMES[backend].exe, parakeet.SERVER_EXE)

    def test_the_trace_names_the_metal_helper_too(self):
        from flow.diag import _TOKEN

        got = dict(parakeet.ParakeetGpuTranscriber(backend="metal").identity())
        self.assertEqual(got["parakeet.cpp"], f"{parakeet.CPP_VERSION}-metal")
        self.assertEqual(got["parakeet-server"], parakeet.RUNTIMES["metal"].exe_sha256[:16])
        for component, version in got.items():
            self.assertRegex(version, _TOKEN, f"{component}={version!r}")


@unittest.skipIf(sys.platform == "win32", "Windows has the Job Object instead")
class TestAHelperAHardKillLeftBehindIsStoppedNextTime(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.exe = self.dir / "parakeet-server"

    def record(self, helper: int, owner: int) -> Path:
        path = self.dir / f"{parakeet._OWNER_PREFIX}{helper}"
        path.write_text(f"{owner}\n")
        return path

    def test_an_orphan_of_this_executable_is_stopped_and_its_record_cleared(self):
        record = self.record(4242, 999_999)  # an owner pid that is not running
        killed = set()

        def fake_kill(pid, sig):
            killed.add(pid)

        with mock.patch.object(parakeet, "_alive", side_effect=lambda pid: pid == 4242 and pid not in killed), \
                mock.patch.object(parakeet, "_command_of", return_value=str(self.exe)), \
                mock.patch.object(parakeet.os, "kill", side_effect=fake_kill) as kill:
            self.assertEqual(parakeet._reap_orphans(self.exe), 1)
        kill.assert_called_once()
        self.assertEqual(kill.call_args[0][0], 4242)
        self.assertFalse(record.exists())

    def test_an_orphan_that_ignores_sigterm_escalates_to_sigkill_and_keeps_record_if_alive(self):
        import signal

        record = self.record(4242, 999_999)
        seen = []
        with mock.patch.object(parakeet, "_alive", side_effect=lambda pid: pid == 4242), \
                mock.patch.object(parakeet, "_wait_dead", return_value=False), \
                mock.patch.object(parakeet, "_command_of", return_value=str(self.exe)), \
                mock.patch.object(parakeet.os, "kill", side_effect=lambda pid, sig: seen.append((pid, sig))):
            self.assertEqual(parakeet._reap_orphans(self.exe), 1)
        sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
        self.assertEqual(seen, [(4242, signal.SIGTERM), (4242, sigkill)])
        self.assertTrue(record.exists())

    def test_a_helper_whose_flow_is_still_running_is_left_alone(self):
        record = self.record(4242, os.getpid())
        self.assertTrue(parakeet._alive(os.getpid()))
        with mock.patch.object(parakeet, "_command_of", return_value=str(self.exe)), \
                mock.patch.object(parakeet, "_alive", side_effect=lambda pid: True) as alive:
            self.assertEqual(parakeet._reap_orphans(self.exe), 0)
        alive.assert_called_once_with(os.getpid())  # asked about the owner, and stopped there
        self.assertTrue(record.exists())

    def test_a_reused_pid_running_something_else_is_never_killed(self):
        record = self.record(4242, 999_999)
        with mock.patch.object(parakeet, "_alive", side_effect=lambda pid: pid == 4242), \
                mock.patch.object(parakeet, "_command_of", return_value="/usr/bin/login"), \
                mock.patch.object(parakeet.os, "kill") as kill:
            self.assertEqual(parakeet._reap_orphans(self.exe), 0)
        kill.assert_not_called()
        self.assertFalse(record.exists())  # the record is stale either way

    def test_a_real_orphan_is_really_stopped(self):
        # A real process standing in for the helper, whose recorded owner is long gone.
        sleeper = self.dir / "parakeet-server"
        os.symlink("/bin/sleep", sleeper)
        child = subprocess.Popen([str(sleeper), "60"])
        self.addCleanup(child.kill)
        owner = subprocess.Popen([sys.executable, "-c", "pass"])
        owner.wait()
        self.record(child.pid, owner.pid)
        with mock.patch.object(parakeet, "_command_of", return_value=str(sleeper)):
            self.assertEqual(parakeet._reap_orphans(sleeper), 1)
        self.assertIsNotNone(child.wait(timeout=10))

    def test_a_clean_stop_removes_its_record(self):
        helper = parakeet._Helper(self.exe, self.dir / "m.gguf")
        helper._record = self.record(4242, os.getpid())
        helper.stop()
        self.assertEqual(list(self.dir.glob(parakeet._OWNER_PREFIX + "*")), [])


class TestGpuHardening(unittest.TestCase):
    def test_cuda_dirs_excludes_relative_and_cwd_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp) / "cwd"
            cwd.mkdir()
            for dll in parakeet.CUDA_DLLS:
                (cwd / dll).write_bytes(b"")
            with mock.patch("flow.asr._wheel_dll_dirs", return_value=[]), \
                    mock.patch("os.getcwd", return_value=str(cwd)), \
                    mock.patch("os.get_exec_path", return_value=["", ".", "relative/cuda", str(cwd)]):
                self.assertEqual(parakeet.cuda_dirs(), [])

    def test_free_port_uses_randomized_high_ephemeral_ports(self):
        port = parakeet._free_port()
        self.assertGreaterEqual(port, 49152)
        self.assertLessEqual(port, 65535)

    def test_helper_rejects_oversized_response_and_unverified_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "parakeet-server"
            helper = parakeet._Helper(missing, Path(tmp) / "m.gguf")
            with self.assertRaises(parakeet.NotAvailable):
                helper.start()

            helper_live = parakeet._Helper(Path(tmp) / "s.py", Path(tmp) / "m.gguf", prefix=[sys.executable])
            helper_live.port = 55555
            fake_resp = mock.Mock(status=200)
            fake_resp.read.return_value = b"x" * (helper_live._MAX_RESPONSE_BYTES + 1)
            fake_conn = mock.Mock()
            fake_conn.getresponse.return_value = fake_resp
            with mock.patch("http.client.HTTPConnection", return_value=fake_conn):
                with self.assertRaisesRegex(parakeet.NotAvailable, "oversized response"):
                    helper_live.recognise(np.zeros(160, dtype=np.float32))
