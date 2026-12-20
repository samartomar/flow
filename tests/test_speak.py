"""Which PowerShell speaks, and where it came from (SPEECH-04).

`host()` is resolved once and used twice — the voice enumeration and the speech host must
be the same executable or the menu offers names the host will refuse, which `test_voice.py`
is about. This module is about the other property of that one answer: it names a file on
disk rather than a word, so nothing between the lookup and `CreateProcess` can be handed a
different program under the same name.

The distinction is not theoretical. Storing `"pwsh"` and passing it to `Popen` means the
lookup that decided PowerShell was available and the search that actually starts it are two
different searches, run at two different moments, under two different rule sets — `which`
honours `PATHEXT`, `CreateProcess` appends `.exe`, and until `main()` closes it, both look
in the current directory first.
"""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

sys.path.insert(0, str(Path(__file__).resolve().parent))

import flow.speak as speak  # noqa: E402
from test_refine import in_planted_workspace  # noqa: E402


def fresh_host():
    """`host()` with its cache cleared, restored afterwards."""
    speak._HOST = None
    return speak.host()


@unittest.skipUnless(sys.platform == "win32", "Windows-only: the PowerShell speech host")
class TestTheHostIsAPathAndNotAWord(unittest.TestCase):

    def setUp(self) -> None:
        cached = speak._HOST
        self.addCleanup(setattr, speak, "_HOST", cached)

    def test_host_stores_what_the_lookup_returned(self):
        found = str(Path(tempfile.gettempdir()) / "PowerShell" / "pwsh.exe")
        with mock.patch("shutil.which", lambda name, *a, **k: found if name == "pwsh"
                        else None):
            self.assertEqual(fresh_host(), found)

    def test_the_second_host_is_reached_the_same_way(self):
        # `powershell` is the guaranteed one — 5.1 ships with the OS — and it must arrive
        # as a path too, or the fallback quietly reintroduces exactly what the first
        # branch was fixed for.
        found = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
        with mock.patch("shutil.which",
                        lambda name, *a, **k: found if name == "powershell" else None):
            self.assertEqual(fresh_host(), found)

    def test_a_workspace_copy_is_refused_and_the_real_one_used(self):
        real = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"

        def which(name, *a, **k):
            return ".\\pwsh.EXE" if name == "pwsh" else real

        with mock.patch("shutil.which", which):
            self.assertEqual(fresh_host(), real)

    def test_nothing_found_falls_back_to_a_location_and_not_a_name(self):
        # This check was written asserting `HOSTS[-1]` — the bare name — and the planted
        # workspace probe below is what corrected it. A workspace holds *both* names, so
        # both lookups are refused and the fallback is the branch that runs; a bare name
        # there is handed straight to `CreateProcess`, which searches the current
        # directory. The safe branch was the only unsafe one left.
        with mock.patch("shutil.which", lambda *a, **k: None):
            found = fresh_host()
        self.assertTrue(os.path.isabs(found), found)
        self.assertTrue(found.lower().endswith("v1.0\\powershell.exe"), found)

    def test_the_fallback_follows_systemroot(self):
        # Addressed, but not hard-coded to C:. An install on another drive is unusual
        # rather than impossible, and the variable is what Windows itself reads.
        with mock.patch("shutil.which", lambda *a, **k: None), \
                mock.patch.dict(os.environ, {"SystemRoot": "E:\\Windows"}, clear=False):
            self.assertTrue(fresh_host().startswith("E:\\Windows"), fresh_host())

    def test_it_is_still_resolved_only_once(self):
        with mock.patch("shutil.which", lambda name, *a, **k: "C:\\ps\\pwsh.exe") as _:
            first = fresh_host()
        with mock.patch("shutil.which", lambda *a, **k: "C:\\other\\pwsh.exe"):
            self.assertEqual(speak.host(), first)


class TestNoPlantedPowerShellIsEverTheHost(unittest.TestCase):
    """The same probe `test_refine.py` uses, pointed at the speech host.

    Kept here rather than folded into that module's class because the failure is a
    different one: refine refuses a bad *answer*, and this asserts the answer is specific
    enough to refuse at all. A bare name has nothing to inspect.
    """

    def test_the_resolved_host_is_absolute_in_a_planted_workspace(self):
        # `native_host`, the executable the native engine actually starts, and not
        # `host()`: on a Mac there is no PowerShell to resolve, `host()` fell back to the
        # bare name `powershell`, and this failed on the macOS CI leg for asserting a
        # property of an executable nothing there runs. The intent is the same on both:
        # whatever speaks is named by a path, and not one in the workspace.
        out = in_planted_workspace("from flow import speak\nprint(speak.native_host())",
                                   guarded=False)
        self.assertNotIn(".\\pwsh", out)
        self.assertNotIn("planted-", out)
        self.assertTrue(os.path.isabs(out), out)
        if sys.platform == "darwin":
            # Addressed, like Windows' own PowerShell: /usr/bin is the sealed system
            # volume, so nothing a repository holds can answer to this.
            self.assertEqual(out, speak.SAY)
        elif sys.platform == "win32":
            self.assertTrue(out.lower().endswith(("pwsh.exe", "powershell.exe")), out)


#: `say -v '?'` as macOS 27.2 printed it here, cut down: a plain name, a name with
#: parentheses inside it, a non-English voice, a novelty voice listed before a real one,
#: and the duplicate row that machine really printed for Samantha.
SAY_LIST = (
    "Albert              en_US    # Hello! My name is Albert.\n"
    "Amélie              fr_CA    # Bonjour, je m’appelle Amélie.\n"
    "Daniel              en_GB    # Hello! My name is Daniel.\n"
    "Eddy (English (UK)) en_GB    # Hello! My name is Eddy.\n"
    "Samantha (English (US)) en_US    # Hello! My name is Samantha.\n"
    "Samantha (English (US)) en_US    # Hello! My name is Samantha.\n"
    "Ava (Premium)       en_US    # Hello! My name is Ava.\n"
    "garbage line with no locale\n"
)


class FakeSay:
    """A `say` process: alive until it is ended or `finish()`ed, and records its input."""

    def __init__(self, argv, **kwargs) -> None:
        self.argv = argv
        self.kwargs = kwargs
        self.written = []
        self.returncode = None
        self.terminated = False
        self._done = threading.Event()
        fake = self

        class Stdin:
            def write(self, text):
                fake.written.append(text)

            def close(self):
                pass

        self.stdin = Stdin()

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self._done.wait(timeout)
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.finish(-15)

    def finish(self, code=0):
        self.returncode = code
        self._done.set()


class TestMacSay(unittest.TestCase):
    """The macOS engine, `MacSay`, against a fake `say` (docs/mac-plan.md Phase 4).

    Run on both CI legs: nothing here starts a real process, so the routing and the mic
    gate are pinned on Windows too, where a regression would otherwise go unseen.
    """

    def setUp(self) -> None:
        self.started: list[FakeSay] = []

        def popen(argv, **kwargs):
            proc = FakeSay(argv, **kwargs)
            self.started.append(proc)
            return proc

        patcher = mock.patch("flow.speak.subprocess.Popen", side_effect=popen)
        self.popen = patcher.start()
        self.addCleanup(patcher.stop)

    def _until(self, predicate, timeout=2.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return True
            time.sleep(0.005)
        return predicate()

    def _synth(self, path=""):
        return speak.MacSay(speak.Voice(path or "", "NotSet", "en-US", engine="say",
                                        path=path), rate=1)

    def test_the_voices_come_from_say_and_are_english_named_once_and_real_first(self):
        done = mock.Mock(stdout=SAY_LIST)
        with mock.patch("flow.speak.subprocess.run", return_value=done) as run:
            found = speak._say_voices()
        self.assertEqual(run.call_args.args[0], [speak.SAY, "-v", "?"])
        self.assertEqual([v.name for v in found],
                         ["Daniel", "Eddy (English (UK))", "Samantha (English (US))",
                          "Ava (Premium)", "Albert"])
        eddy = found[1]
        self.assertEqual((eddy.engine, eddy.culture, eddy.path, eddy.gender),
                         ("say", "en-GB", "Eddy (English (UK))", "NotSet"))

    def test_no_say_is_no_voices_and_not_a_crash(self):
        with mock.patch("flow.speak.subprocess.run", side_effect=OSError("gone")):
            self.assertEqual(speak._say_voices(), [])

    def test_a_partial_request_prefers_a_premium_voice_and_never_a_novelty(self):
        voices = [speak.Voice("Whisper", "NotSet", "en-US", engine="say", path="Whisper"),
                  speak.Voice("Ava", "NotSet", "en-US", engine="say", path="Ava"),
                  speak.Voice("Ava (Premium)", "NotSet", "en-US", engine="say",
                              path="Ava (Premium)")]
        self.assertEqual(speak.pick("av", voices), "Ava (Premium)")
        self.assertEqual(speak.pick("is", voices[:2]), "Whisper")  # only when asked for

    def test_the_rate_follows_the_step_the_other_engines_take(self):
        self.assertEqual(speak.say_wpm(0), speak.SAY_WPM)
        self.assertEqual(speak.say_wpm(1), 193)
        self.assertEqual(speak.say_wpm(-10), 90)
        self.assertEqual(speak.say_wpm(10), 350)
        self.assertEqual(speak.say_wpm(50), 360)

    def test_a_voice_is_named_only_when_one_was_chosen(self):
        self.assertEqual(self._synth().argv(), [speak.SAY, "-r", "193"])
        self.assertEqual(self._synth("Daniel").argv(),
                         [speak.SAY, "-v", "Daniel", "-r", "193"])

    def test_gui_launch_without_terminal_still_supports_say_progress(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            synth = self._synth()
            self.addCleanup(synth.close)
            self.assertTrue(synth.say("Hello"))
            self.assertNotIn("TERM", os.environ)
            self.assertEqual(self.popen.call_args.kwargs.get("env", {}).get("TERM"), "xterm")

    def test_the_text_goes_on_stdin_and_the_mic_is_gated_until_say_exits(self):
        synth = self._synth()
        self.assertTrue(synth.say("-n is a flag, not a voice"))
        self.assertTrue(synth.speaking, "gated from the moment say() returns")
        proc = self.started[0]
        self.assertNotIn("-n is a flag, not a voice", proc.argv)
        self.assertTrue(self._until(lambda: proc.written))
        self.assertEqual(proc.written, ["-n is a flag, not a voice"])
        self.assertTrue(synth.speaking)
        proc.finish()
        self.assertTrue(self._until(lambda: not synth.speaking))

    def test_embedded_speech_commands_are_read_as_text(self):
        synth = self._synth()
        synth.say("if [[ -f x ]]; then [[volm 0]] quiet")
        proc = self.started[0]
        self.assertTrue(self._until(lambda: proc.written))
        self.assertNotIn("[[", proc.written[0])
        proc.finish()

    def test_stop_ends_the_process_and_opens_the_mic(self):
        synth = self._synth()
        synth.say("a long answer")
        proc = self.started[0]
        self.assertTrue(synth.stop())
        self.assertTrue(proc.terminated)
        self.assertFalse(synth.speaking)

    def test_a_new_reply_cuts_off_the_last_and_its_end_does_not_ungate_the_next(self):
        synth = self._synth()
        synth.say("first")
        synth.say("second")
        first, second = self.started
        self.assertTrue(first.terminated)
        self.assertTrue(self._until(lambda: second.written))
        time.sleep(0.05)  # the first reply's watcher has seen its process end
        self.assertTrue(synth.speaking, "the cut-off reply must not open the mic")
        second.finish()
        self.assertTrue(self._until(lambda: not synth.speaking))

    def test_a_wedged_say_cannot_hold_the_mic_past_the_ceiling(self):
        synth = self._synth()
        synth.say("two words")
        with mock.patch("flow.speak.time.monotonic", return_value=time.monotonic() + 3600):
            self.assertFalse(synth.speaking)
        synth.stop()

    def test_say_that_will_not_start_is_silent_and_ungated(self):
        self.popen.side_effect = OSError("no say")
        synth = self._synth()
        self.assertFalse(synth.say("hello"))
        self.assertFalse(synth.speaking)

    def test_nothing_to_say_starts_nothing(self):
        self.assertFalse(self._synth().say("   "))
        self.assertEqual(self.started, [])


class TestTheMacIsRoutedToSay(unittest.TestCase):
    """`Speaker` on a Mac: `say` for the native voices and for no voice, never PowerShell."""

    SAY_VOICES = [speak.Voice("Daniel", "NotSet", "en-GB", engine="say", path="Daniel")]
    PIPER = [speak.Voice("Piper en_GB-cori-high", "NotSet", "en-GB", engine="piper",
                         path="/v/c.onnx", sample_rate=22050)]

    def setUp(self) -> None:
        for patch in (mock.patch("flow.speak.NATIVE", "say"),
                      mock.patch("flow.speak._CACHE", None),
                      mock.patch("flow.speak._ALL", None),
                      mock.patch("flow.edge.voices", return_value=[]),
                      mock.patch("flow.speak._say_voices", return_value=self.SAY_VOICES),
                      mock.patch("flow.speak._sapi_voices",
                                 side_effect=AssertionError("no PowerShell on a Mac")),
                      # The Windows CI legs have no /usr/bin/say; the routing is under test.
                      mock.patch.object(speak.MacSay, "ready", True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.popen = mock.patch("flow.speak.subprocess.Popen",
                                side_effect=lambda argv, **k: FakeSay(argv, **k))
        self.popen.start()
        self.addCleanup(self.popen.stop)

    def _piper(self, voices=()):
        p = mock.patch("flow.piper.voices", return_value=list(voices))
        p.start()
        self.addCleanup(p.stop)

    def test_no_voice_chosen_speaks_in_the_system_settings_voice(self):
        self._piper()
        speaker = speak.Speaker(voice=None)
        self.assertTrue(speaker.available)
        self.assertIsInstance(speaker._synth, speak.MacSay)
        self.assertEqual(speaker._synth.argv()[:2], [speak.SAY, "-r"])
        self.assertTrue(speaker.say("hello"))
        self.assertTrue(speaker.speaking)
        speaker.close()
        self.assertFalse(speaker.speaking)

    def test_a_mac_voice_is_selected_by_name(self):
        self._piper()
        speaker = speak.Speaker(voice="Daniel")
        speaker.say("hello")
        self.assertIn("Daniel", speaker._synth.argv())
        speaker.close()

    def test_a_windows_voice_from_an_old_profile_still_speaks(self):
        self._piper()
        speaker = speak.Speaker(voice="Microsoft Zira")
        self.assertTrue(speaker.say("hello"))
        self.assertNotIn("-v", speaker._synth.argv())
        speaker.close()

    def test_switching_voice_swaps_the_synth_and_stop_never_starts_powershell(self):
        self._piper()
        speaker = speak.Speaker(voice=None)
        speaker.say("one")
        self.assertTrue(speaker.use("Daniel"))
        self.assertEqual(speaker._synth.voice.name, "Daniel")
        self.assertTrue(speaker.stop())
        self.assertIsNone(speaker._ensure())
        speaker.close()

    def test_refused_speech_is_refused(self):
        self._piper()
        self.assertFalse(speak.Speaker(voice=None, enabled=False).available)

    def test_a_piper_model_joins_the_mac_voices_and_does_not_become_the_default(self):
        # Unlike SAPI's 2013 voices, a Mac's are not hidden by a Piper model: they are
        # the ones the owner picked, so Mac native stays the default and Piper opt-in.
        self._piper(self.PIPER)
        names = [v.name for v in speak.installed_voices(refresh=True)]
        self.assertEqual(names, ["Piper en_GB-cori-high", "Daniel"])
        self.assertIsNone(speak.default_voice())


if __name__ == "__main__":
    unittest.main()


class TestSayNeverSeesACommand(unittest.TestCase):
    """`say` runs `[[...]]` as an embedded command; no reply may carry one through."""

    def test_overlapping_brackets_are_all_broken(self):
        for text in ("[[rate 400]]", "[[[rate 400]]", "[[[[volm 0]]", "if [[ -f x ]]; then"):
            self.assertNotIn("[[", speak.say_safe(text), text)

    def test_ordinary_text_is_untouched(self):
        self.assertEqual(speak.say_safe("a [single] bracket"), "a [single] bracket")


class FakeSapiProc:
    """Fake PowerShell SAPI host process for testing epoch-tagged _watch and lifecycle."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.written = []
        self.stdin_closed = False
        self.stdout_closed = False
        self.killed = False
        self.wait_calls = 0
        self.wait_timeout_once = False
        self.returncode = None
        self.lock = threading.Lock()
        self.polled = threading.Event()
        fake = self

        class Stdin:
            def write(self, data):
                fake.written.append(data)

            def flush(self):
                pass

            def close(self):
                fake.stdin_closed = True

        class Stdout:
            def readline(self):
                with fake.lock:
                    if not fake.responses:
                        return ""
                    item = fake.responses.pop(0)
                if callable(item):
                    return item()
                return item

            def close(self):
                fake.stdout_closed = True

        self.stdin = Stdin()
        self.stdout = Stdout()

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.wait_calls += 1
        if self.wait_timeout_once and self.wait_calls == 1:
            raise TimeoutError("still exiting")
        self.returncode = 0
        return 0

    def kill(self):
        self.killed = True
        self.returncode = -9


class TestSapiHostHardening(unittest.TestCase):
    def setUp(self):
        for p in (
            mock.patch("flow.speak.NATIVE", "sapi"),
            mock.patch("flow.speak.POLL_SEC", 0.005),
            mock.patch("flow.speak._ALL", []),
            mock.patch("flow.speak.host", return_value="powershell.exe"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_watch_epoch_prevents_stale_ready_from_clearing_newer_reply(self):
        # First reply's _watch blocks on readline until second say() bumps _epoch.
        release_first = threading.Event()
        first_entered = threading.Event()
        self.addCleanup(release_first.set)

        def first_read():
            first_entered.set()
            release_first.wait(2)
            return f"{speak.STATE_PREFIX}1:Ready\n"

        proc = FakeSapiProc([
            first_read,
            f"{speak.STATE_PREFIX}1:Ready\n",  # stale line ignored by _watch(2)
            f"{speak.STATE_PREFIX}2:Speaking\n",
            f"{speak.STATE_PREFIX}2:Ready\n",
        ])
        with mock.patch("flow.speak.subprocess.Popen", return_value=proc):
            sp = speak.Speaker()
            self.addCleanup(sp.close)
            self.assertTrue(sp.say("first reply"))
            self.assertTrue(first_entered.wait(2))
            self.assertTrue(sp.say("second reply"))
            release_first.set()
            time.sleep(0.03)
            # _watch(1) must not clear speaking for epoch 2, and _watch(2) waits for epoch 2's Ready.
            deadline = time.monotonic() + 2
            while sp.speaking and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertFalse(sp.speaking)
            self.assertIsNotNone(sp.started_at)

    def test_short_sapi_reply_sets_started_at_on_ready(self):
        proc = FakeSapiProc([f"{speak.STATE_PREFIX}1:Ready\n"])
        with mock.patch("flow.speak.subprocess.Popen", return_value=proc):
            sp = speak.Speaker()
            self.addCleanup(sp.close)
            self.assertTrue(sp.say("ok"))
            deadline = time.monotonic() + 2
            while sp.speaking and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertFalse(sp.speaking)
            self.assertIsNotNone(sp.started_at)

    def test_use_none_closes_proc_and_close_reaps_stdout_and_kill(self):
        proc = FakeSapiProc([])
        proc.wait_timeout_once = True
        with mock.patch("flow.speak.subprocess.Popen", return_value=proc):
            sp = speak.Speaker()
            self.assertTrue(sp.say("hello"))
            self.assertIs(sp._proc, proc)
            self.assertTrue(sp.use(None))
            self.assertIsNone(sp._proc)
            self.assertTrue(proc.stdin_closed)
            self.assertTrue(proc.stdout_closed)
            self.assertTrue(proc.killed)
            self.assertGreaterEqual(proc.wait_calls, 2)

    def test_bounded_retry_with_cooldown_replaces_permanent_lockout(self):
        with mock.patch("flow.speak.subprocess.Popen", side_effect=OSError("boom")):
            sp = speak.Speaker()
            self.assertIsNone(sp._ensure())
            self.assertEqual(sp._failures, 1)
            # Inside cooldown: does not immediately retry Popen.
            with mock.patch("flow.speak.subprocess.Popen", side_effect=AssertionError("cooldown")):
                self.assertIsNone(sp._ensure())
            # Past cooldown: retries up to HOST_MAX_FAILURES.
            sp._retry_after = 0.0
            self.assertIsNone(sp._ensure())
            self.assertEqual(sp._failures, 2)
            sp._retry_after = 0.0
            self.assertIsNone(sp._ensure())
            self.assertEqual(sp._failures, 3)
            sp._retry_after = 0.0
            with mock.patch("flow.speak.subprocess.Popen", side_effect=AssertionError("maxed")):
                self.assertIsNone(sp._ensure())

    def test_rate_is_coerced_and_clamped_and_mac_say_exposes_trouble(self):
        self.assertEqual(speak.Speaker(rate=99)._rate, 10)
        self.assertEqual(speak.Speaker(rate="-25")._rate, -10)
        self.assertEqual(speak.Speaker(rate="not-a-number")._rate, speak.DEFAULT_RATE)
        synth = speak.MacSay(speak.Voice("Daniel", "NotSet", "en-GB", engine="say", path="Daniel"))
        self.assertEqual(synth.trouble(), "")
