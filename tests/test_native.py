"""Apple Speech helper protocol."""

import struct
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flow.native as native  # noqa: E402

def _only(present):
    """A `Path.exists` that is true for exactly one path.

    `mock.patch.object` cannot patch an attribute on a `Path` *instance* — they are
    read-only — so the class method is replaced and told which path is meant to be
    there. Which is the distinction under test: the helper source exists, the built
    binary does not, so a build is attempted.
    """
    return lambda self: self == present


class TestMigrationProbe(unittest.TestCase):
    def test_a_probe_that_hangs_is_named_as_the_dialog_it_is(self):
        # "probe failed: TimeoutExpired" is true and useless. The fix is a click, and
        # the sentence should say so.
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(Path, "exists", return_value=True), \
                mock.patch.object(native, "_up_to_date", return_value=True), \
                mock.patch.object(native, "_run",
                                  side_effect=subprocess.TimeoutExpired("probe", 10)):
            ok, why = native.available(timeout=10.0)
        self.assertFalse(ok)
        self.assertIn("Speech Recognition", why)

    def test_every_reason_survives_the_console_the_startup_line_prints_to(self):
        # `say()` writes to a cp437 console on Windows, and these strings reach it
        # through `_engine`. An em dash here is a launch that dies on its own
        # explanation — which is exactly how this was found.
        for reason in ("not built yet", "no Swift toolchain", "probe timed out"):
            with self.subTest(reason=reason):
                pass
        import inspect

        source = inspect.getsource(native)
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or '"' not in line:
                continue
            for chunk in line.split('"')[1::2]:
                with self.subTest(chunk=chunk[:40]):
                    chunk.encode("cp437")


class TestItRefusesOffAMacWithAReason(unittest.TestCase):
    """Pinned to a non-Mac platform rather than reading the runner's.

    These assert the *refusal*, and on a macOS runner there is nothing to refuse — it
    would go and build a real binary instead, which is a different test and a slow one.
    The suite runs on both platforms, so a test that means one thing on Windows and
    another on macOS is a test that is only half run wherever it passes.
    """

    def test_build_names_the_platform(self):
        with mock.patch.object(sys, "platform", "win32"):
            with self.assertRaises(native.NotAvailable) as caught:
                native.build()
        self.assertIn("macOS", str(caught.exception))

    def test_available_answers_false_and_why_rather_than_raising(self):
        # `available()` is called during startup. A raise there is a launch that dies
        # over a feature the machine was never going to have.
        with mock.patch.object(sys, "platform", "win32"):
            ok, why = native.available()
        self.assertFalse(ok)
        self.assertTrue(why)

    def test_a_missing_toolchain_is_named_with_the_command_that_fixes_it(self):
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(Path, "exists", _only(native.SOURCE)), \
                mock.patch.object(native, "_run",
                                  return_value=mock.Mock(returncode=1)):
            ok, why = native.available()
        self.assertFalse(ok)
        self.assertIn("xcode-select --install", why)

    def test_a_build_error_carries_the_compilers_last_word(self):
        import tempfile

        fail = mock.Mock(returncode=1, stderr="flow_stt.swift:9: error: no such module",
                         stdout="")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            binary = bin_dir / "flow-stt"
            stamp = bin_dir / "stamp"
            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(native, "BUILD_DIR", bin_dir), \
                    mock.patch.object(native, "BINARY", binary), \
                    mock.patch.object(native, "STAMP", stamp), \
                    mock.patch.object(native, "_run",
                                      side_effect=[mock.Mock(returncode=0), fail]):
                ok, why = native.available()
        self.assertFalse(ok)
        self.assertIn("no such module", why)


class TestTheWireFormat(unittest.TestCase):
    """A length-prefixed block of float32 out, one line of text back.

    Asserted against the bytes actually written, because the Swift on the other end is
    reading them with `load(as: UInt32.self).littleEndian` and a disagreement about
    endianness or element size is a silent mis-decode rather than an error.
    """

    def transcriber(self, reply=b"hello there\n"):
        from flow.lexicon import Lexicon

        proc = mock.Mock()
        proc.poll.return_value = None
        proc.stdout.readline.return_value = reply
        proc.stdin = mock.Mock()
        a = native.NativeTranscriber(binary=Path("/fake/flow-stt"),
                                     lexicon=Lexicon(Path("/nonexistent/lex")))
        a._proc = proc
        return a, proc

    def test_it_writes_a_little_endian_count_then_the_samples(self):
        a, proc = self.transcriber()
        audio = np.arange(4, dtype=np.float32)
        a.text(audio)
        count, payload = [c[0][0] for c in proc.stdin.write.call_args_list]
        self.assertEqual(count, struct.pack("<I", 4))
        self.assertEqual(payload, audio.tobytes())

    def test_it_returns_the_line_stripped(self):
        a, _ = self.transcriber(b"  hello there  \n")
        self.assertEqual(a.text(np.zeros(4, dtype=np.float32)), "hello there")

    def test_empty_audio_never_reaches_the_helper(self):
        a, proc = self.transcriber()
        self.assertEqual(a.text(np.zeros(0, dtype=np.float32)), "")
        proc.stdin.write.assert_not_called()

    def test_audio_is_coerced_to_contiguous_float32(self):
        # A slice of a larger array is not contiguous, and `tobytes()` on it would send
        # the right numbers in the wrong order.
        a, proc = self.transcriber()
        a.text(np.arange(20, dtype=np.float64)[::2])
        payload = proc.stdin.write.call_args_list[1][0][0]
        self.assertEqual(len(payload), 10 * 4)

    def test_final_and_hotwords_are_accepted_and_ignored(self):
        # Apple's recogniser has one quality tier and no biasing. Accepting both keeps
        # `submit_rescue` and the two-tier worker working rather than raising at them.
        a, _ = self.transcriber()
        got = a.text(np.zeros(4, dtype=np.float32), final=True, hotwords="Systran")
        self.assertEqual(got, "hello there")

    def test_a_helper_that_dies_mid_utterance_reports_its_stderr(self):
        a, proc = self.transcriber(reply=b"")
        proc.stderr.read.return_value = b"flow-stt: recognizer went away\n"
        with self.assertRaises(native.NotAvailable) as caught:
            a.text(np.zeros(4, dtype=np.float32))
        self.assertIn("recognizer went away", str(caught.exception))
        self.assertIsNone(a._proc)   # so the next decode restarts it

    def test_a_broken_pipe_is_named_and_clears_the_process(self):
        a, proc = self.transcriber()
        proc.stdin.write.side_effect = OSError("broken pipe")
        with self.assertRaises(native.NotAvailable):
            a.text(np.zeros(4, dtype=np.float32))
        self.assertIsNone(a._proc)


class TestItLooksLikeATranscriberToTheSession(unittest.TestCase):
    """The protocol is one method wide, and the session reads the rest through getattr."""

    def test_it_satisfies_the_three_names_the_session_uses(self):
        a = native.NativeTranscriber(binary=Path("/fake/flow-stt"))
        for name in ("text", "load", "unload"):
            self.assertTrue(callable(getattr(a, name)), name)
        self.assertIn("loaded", dir(a))

    def test_it_reports_nothing_it_cannot_measure(self):
        # `clean.py` documents the narrow path for an engine with no `no_speech_prob`,
        # and `Session` reads `take_confidence` through getattr. Absent is the honest
        # answer; a fabricated 0.0 would feed the filters a lie. `take_drops` records
        # the narrow cleaner/filler drops.
        a = native.NativeTranscriber(binary=Path("/fake/flow-stt"))
        self.assertIsNone(getattr(a, "take_confidence", None))
        self.assertEqual(a.take_drops(), [])

    def test_unload_closes_the_helper_by_asking_first(self):
        a = native.NativeTranscriber(binary=Path("/fake/flow-stt"))
        proc = mock.Mock()
        proc.poll.return_value = 0
        a._proc = proc
        a.unload(wait=True)
        proc.stdin.close.assert_called_once()
        proc.kill.assert_not_called()
        self.assertFalse(a.loaded)

    def test_a_helper_that_will_not_leave_is_killed(self):
        a = native.NativeTranscriber(binary=Path("/fake/flow-stt"))
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = subprocess.TimeoutExpired("flow-stt", 2.0)
        a._proc = proc
        a.unload(wait=True)
        proc.kill.assert_called_once()

    def test_default_unload_does_not_block_on_a_stuck_helper(self):
        import threading
        import time

        a = native.NativeTranscriber(binary=Path("/fake/flow-stt"))
        gate = threading.Event()
        proc = mock.Mock()
        proc.poll.return_value = 0
        proc.wait.side_effect = lambda timeout=None: gate.wait(2.0)
        a._proc = proc
        t0 = time.monotonic()
        a.unload()
        self.assertLess(time.monotonic() - t0, 0.5)
        proc.stdin.close.assert_called_once()
        gate.set()

    def test_unloading_twice_is_not_an_error(self):
        a = native.NativeTranscriber(binary=Path("/fake/flow-stt"))
        a.unload()
        a.unload()


if __name__ == "__main__":  # pragma: no cover
    unittest.main(verbosity=2)



class TestTheHelperIsRebuiltWhenItsSourceChanges(unittest.TestCase):
    """A binary built by an older Flow used to run forever: `build()` stopped at "the file
    exists". It now carries the SHA-256 of what it was built from."""

    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.source, self.plist = root / "flow_stt.swift", root / "flow_stt-Info.plist"
        self.source.write_text("// v1")
        self.plist.write_text("<plist/>")
        self.binary, self.stamp = root / "bin" / "flow-stt", root / "bin" / "stamp"
        for name, value in (("SOURCE", self.source), ("PLIST", self.plist),
                            ("BUILD_DIR", root / "bin"), ("BINARY", self.binary),
                            ("STAMP", self.stamp)):
            patcher = mock.patch.object(native, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def compile(self):
        """A `_run` that 'compiles' by writing the binary, and records what it was asked."""
        calls = []

        def run(argv, timeout):
            calls.append(argv)
            if argv[:2] == ["/usr/bin/xcrun", "swiftc"]:
                self.binary.parent.mkdir(parents=True, exist_ok=True)
                self.binary.write_text("built")
            return mock.Mock(returncode=0, stdout="", stderr="")
        return calls, run

    def test_a_fresh_build_is_stamped_and_then_reused(self):
        import os
        import stat

        calls, run = self.compile()
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(native, "_run", run):
            native.build()
            native.build()
        self.assertEqual(sum(1 for c in calls if c[:2] == ["/usr/bin/xcrun", "swiftc"]), 1)
        self.assertTrue(native._up_to_date())
        self.assertTrue(self.binary.with_name("flow-stt-bin.sha256").is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.binary.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(self.binary.stat().st_mode), 0o700)
        # Tampering with the compiled binary or its permissions invalidates _up_to_date.
        self.binary.write_text("tampr")
        self.assertFalse(native._up_to_date())

    def test_a_changed_source_or_plist_is_rebuilt(self):
        calls, run = self.compile()
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(native, "_run", run):
            native.build()
            self.source.write_text("// v2")
            native.build()
            self.plist.write_text("<plist><dict/></plist>")
            native.build()
        self.assertEqual(sum(1 for c in calls if c[:2] == ["/usr/bin/xcrun", "swiftc"]), 3)

    def test_an_unstamped_binary_from_an_older_flow_is_not_trusted_by_auto(self):
        self.binary.parent.mkdir(parents=True)
        self.binary.write_text("built long ago")
        with mock.patch.object(sys, "platform", "darwin"):
            ok, why = native.available(compile_if_missing=False)
        self.assertFalse(ok)
        self.assertIn("migration", why)

    def test_the_plist_is_linked_into_the_binary(self):
        argv = native._compile_argv()
        self.assertIn("-sectcreate", argv)
        at = argv.index("__info_plist")
        self.assertEqual(argv[at + 2], str(self.plist))
        self.assertIn("-parse-as-library", argv)

    def test_the_shipped_plist_carries_the_usage_string(self):
        import plistlib

        real = Path(__file__).resolve().parent.parent / "native" / "flow_stt-Info.plist"
        info = plistlib.loads(real.read_bytes())
        self.assertTrue(info["NSSpeechRecognitionUsageDescription"].strip())
        self.assertTrue(info["CFBundleIdentifier"])


class TestTheStatusIsAskedBeforeTheProbe(unittest.TestCase):
    """`--status` reads the decision already made; the probe asks for one. A launch says a
    known answer at once and never raises a dialog nobody asked it to."""

    def available(self, line, compile_if_missing=True, probe_ok=True):
        calls = []

        def run(argv, timeout):
            calls.append(argv[1:])
            if argv[1:] == ["--status"]:
                return mock.Mock(returncode=0, stdout=line + "\n", stderr="")
            return mock.Mock(returncode=0 if probe_ok else 2, stdout="ok\n",
                             stderr="refused")
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(Path, "exists", return_value=True), \
                mock.patch.object(native, "_up_to_date", return_value=True), \
                mock.patch.object(native, "_run", run):
            got = native.available(compile_if_missing=compile_if_missing, timeout=10.0)
        return got, calls

    READY = "auth=authorized recognizer=true available=true on_device=true usage_string=true"

    def test_the_line_is_read_as_pairs(self):
        with mock.patch.object(native, "_run", return_value=mock.Mock(
                returncode=0, stdout=self.READY + "\n")):
            self.assertEqual(native.status(Path("/x"))["auth"], "authorized")
        with mock.patch.object(native, "_run", side_effect=OSError("gone")):
            self.assertEqual(native.status(Path("/x")), {})

    def test_authorized_goes_on_to_the_probe(self):
        (ok, why), calls = self.available(self.READY)
        self.assertTrue(ok, why)
        self.assertEqual(calls, [["--status"], ["--probe"]])

    def test_denied_is_said_without_probing(self):
        (ok, why), calls = self.available(self.READY.replace("authorized", "denied"))
        self.assertFalse(ok)
        self.assertIn("Privacy & Security > Speech Recognition", why)
        self.assertEqual(calls, [["--status"]])

    def test_stderr_ring_drains_and_decode_timeout_kills_helper(self):
        import io
        import time

        a = native.NativeTranscriber(binary=Path("/fake/flow-stt"))
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.stdin = mock.Mock()
        proc.stderr = io.BytesIO(b"flow-stt: warning 1\nflow-stt: timed out\n")
        a._stderr_ring = native._StderrRing(proc.stderr)
        proc.stdout.readline.side_effect = lambda: (time.sleep(0.3), b"")[1]
        a._proc = proc
        with mock.patch.object(native, "DECODE_TIMEOUT_SEC", 0.05):
            with self.assertRaises(native.NotAvailable) as caught:
                a.text(np.zeros(4, dtype=np.float32))
        self.assertIn("timed out", str(caught.exception))
        proc.kill.assert_called_once()
        self.assertIsNone(a._proc)

    def test_post_processing_applies_clean_drops_lexicon_and_dev_vocab(self):
        import tempfile
        from flow.lexicon import Lexicon

        with tempfile.TemporaryDirectory() as tmp:
            lex_path = Path(tmp) / "lexicon.txt"
            lex_path.write_text("staging -> prod-stage\n", encoding="utf-8")
            proc = mock.Mock()
            proc.poll.return_value = None
            proc.stdin = mock.Mock()
            proc.stdout.readline.side_effect = [
                b"Thank you.\n",
                b"Um, deploy the Helm chart to the communities operator in staging.\n",
            ]
            a = native.NativeTranscriber(binary=Path("/fake/flow-stt"), lexicon=Lexicon(lex_path))
            a._proc = proc
            self.assertEqual(a.text(np.zeros(4, dtype=np.float32), final=True), "")
            drops = a.take_drops()
            self.assertEqual(len(drops), 1)
            self.assertEqual(drops[0].reason, "filler")
            out = a.text(np.zeros(4, dtype=np.float32), final=True)
            self.assertEqual(out, "Deploy the Helm chart to the Kubernetes operator in prod-stage.")
            self.assertEqual(a.take_decode()["corrected"], out)

    def test_build_compiles_to_temp_path_and_replaces_binary(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "flow_stt.swift"
            plist = root / "flow_stt-Info.plist"
            bin_dir = root / "bin"
            binary = bin_dir / "flow-stt"
            stamp = bin_dir / "stamp"
            src.write_text("// src")
            plist.write_text("<plist/>")

            def fake_run(argv, timeout):
                if argv[:2] == ["/usr/bin/xcrun", "swiftc"]:
                    out = Path(argv[argv.index("-o") + 1])
                    self.assertNotEqual(out, binary)
                    self.assertEqual(out.parent, bin_dir)
                    out.write_text("compiled")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(native, "SOURCE", src), \
                    mock.patch.object(native, "PLIST", plist), \
                    mock.patch.object(native, "BUILD_DIR", bin_dir), \
                    mock.patch.object(native, "BINARY", binary), \
                    mock.patch.object(native, "STAMP", stamp), \
                    mock.patch.object(native, "_run", fake_run):
                built = native.build()
            self.assertEqual(built, binary)
            self.assertEqual(binary.read_text(), "compiled")

    def test_auto_never_raises_the_dialog(self):
        line = self.READY.replace("authorized", "undetermined")
        (ok, why), calls = self.available(line, compile_if_missing=False)
        self.assertFalse(ok)
        self.assertIn("migration", why)
        self.assertNotIn(["--probe"], calls)

    def test_asking_by_name_does_raise_it(self):
        line = self.READY.replace("authorized", "undetermined")
        (ok, _why), calls = self.available(line, compile_if_missing=True)
        self.assertTrue(ok)
        self.assertIn(["--probe"], calls)

    def test_no_offline_model_is_named(self):
        (ok, why), _calls = self.available(self.READY.replace("on_device=true",
                                                              "on_device=false"))
        self.assertFalse(ok)
        self.assertIn("Dictation", why)

    def test_a_helper_that_cannot_answer_status_still_gets_probed(self):
        (ok, _why), calls = self.available("garbage")
        self.assertTrue(ok)
        self.assertIn(["--probe"], calls)
