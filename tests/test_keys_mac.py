"""`flow.keys_mac`: the chord and the paste on macOS, through `flow_keys.swift`.

Nothing here starts the helper, compiles Swift or asks macOS for a permission. The
protocol is one parser (`Helper._line`) and one translation (`MacChord.feed`), both
driven with strings; the process is a fake with a pipe's shape. What a real Mac has to
confirm — that the tap sees Control and Command, that Cmd-V lands — is listed in
docs/mac-plan.md's Phase 2 checks, not guessed at here.
"""

import io
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import flow.keys_mac as keys_mac
from flow.keys_mac import Helper, MacChord, MacHotkeys

SWIFT = (Path(__file__).resolve().parent.parent / "native" / "flow_keys.swift")


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def chord(mods=("ctrl", "win"), **kw):
    presses = queue.Queue()
    c = MacChord(presses, frozenset(mods), **kw)
    c.clock = Clock()
    return c, presses


def words(presses):
    out = []
    while not presses.empty():
        out.append(presses.get_nowait())
    return out


class TheNames(unittest.TestCase):
    """One vocabulary on both keyboards: `win` is Command, `alt` is Option."""

    def test_the_shipped_default_is_control_command(self):
        mods, why = keys_mac.parse_chord("ctrl+win")
        self.assertEqual(mods, frozenset({"ctrl", "win"}))
        self.assertEqual(keys_mac.describe_chord(mods), "ctrl+cmd")

    def test_and_ask_is_control_option_command(self):
        mods, _why = keys_mac.parse_chord("ctrl+alt+win")
        self.assertEqual(keys_mac.describe_chord(mods), "ctrl+opt+cmd")

    def test_mac_spellings_are_the_same_keys(self):
        for text in ("cmd+ctrl", "Control + Command", "command+control", "ctl+cmd"):
            with self.subTest(text=text):
                self.assertEqual(keys_mac.parse_chord(text)[0],
                                 frozenset({"ctrl", "win"}))
        self.assertEqual(keys_mac.parse_chord("opt+shift")[0],
                         frozenset({"alt", "shift"}))

    def test_fn_is_a_key_on_its_own(self):
        # Hold Fn to talk (decisions.md 2026-12-08). Alone it is a chord of one; it
        # never joins one, because Fn+key is macOS's own (Fn+arrows, Globe+E).
        for text in ("fn", "Globe", " FN "):
            with self.subTest(text=text):
                self.assertEqual(keys_mac.parse_chord(text), (frozenset({"fn"}), ""))
        self.assertEqual(keys_mac.describe_chord(frozenset({"fn"})), "fn")
        for text in ("fn+ctrl", "globe+cmd"):
            mods, why = keys_mac.parse_chord(text)
            self.assertIsNone(mods)
            self.assertIn("on its own", why)

    def test_the_counting_rules_are_windows_rules(self):
        self.assertIn("two modifiers", keys_mac.parse_chord("cmd")[1])
        self.assertIn("four", keys_mac.parse_chord("ctrl+opt+shift+cmd")[1])
        self.assertIn("not a modifier", keys_mac.parse_chord("ctrl+x")[1])
        self.assertEqual(keys_mac.parse_chord("")[1], "empty")
        self.assertEqual(keys_mac.parse_chord(None)[1], "not a string")

    @unittest.skipUnless(sys.platform == "win32", "flow.hotkey binds user32 at import")
    def test_it_agrees_with_windows_on_windows_names(self):
        from flow import hotkey

        for text in ("ctrl+win", "ctrl+alt+win", "win+ctrl", "ctrl", "", "a+b",
                     "ctrl+alt+shift+win", "alt+shift"):
            with self.subTest(text=text):
                self.assertEqual(keys_mac.parse_chord(text)[0],
                                 hotkey.parse_chord(text)[0])


class TheChord(unittest.TestCase):
    """`MacChord` puts the words `hotkey.Chord` puts, in the same order."""

    def test_holding_it_warms_then_talks_and_letting_go_sends(self):
        c, presses = chord()
        c.feed("d", "ctrl")
        self.assertEqual(words(presses), [])
        c.feed("d", "win")
        self.assertEqual(words(presses), ["warm", "talk"])
        c.clock.now += 1.0
        c.feed("u", "win")
        self.assertEqual(words(presses), ["talk-end"])
        c.feed("u", "ctrl")
        self.assertEqual(words(presses), [])

    def test_fn_held_alone_warms_talks_and_sends(self):
        c, presses = chord(frozenset({"fn"}))
        c.feed("d", "fn")
        self.assertEqual(words(presses), ["warm", "talk"])
        c.clock.now += 1.0
        c.feed("u", "fn")
        self.assertEqual(words(presses), ["talk-end"])

    def test_fn_with_another_key_is_macos_meaning_something_else(self):
        c, presses = chord(frozenset({"fn"}))
        c.feed("d", "fn")
        words(presses)
        c.feed("k")  # Fn+Delete, Fn+an arrow
        self.assertEqual(words(presses), ["talk-break"])

    def test_fn_does_not_disturb_a_control_command_hold(self):
        c, presses = chord()
        c.feed("d", "ctrl")
        c.feed("d", "win")
        words(presses)
        c.feed("d", "fn")
        c.feed("u", "fn")
        self.assertEqual(words(presses), [])

    def test_a_third_key_is_the_os_meaning_something_else(self):
        # Ctrl-Cmd-Q locks the screen, -F goes full screen: a third key mid-hold stops
        # the capture and sends nothing, as ctrl+win+d does on Windows.
        c, presses = chord()
        c.feed("d", "ctrl")
        c.feed("d", "win")
        words(presses)
        c.feed("k")
        self.assertEqual(words(presses), ["talk-break"])
        c.feed("K")
        c.feed("u", "win")
        c.feed("u", "ctrl")
        self.assertEqual(words(presses), [])

    def test_an_unwanted_modifier_already_down_starts_nothing(self):
        c, presses = chord()
        c.feed("d", "shift")
        c.feed("d", "ctrl")
        c.feed("d", "win")
        self.assertEqual(words(presses), [])

    def test_a_tap_is_hands_free(self):
        c, presses = chord()
        c.feed("d", "ctrl")
        c.feed("d", "win")
        c.clock.now += 0.15
        c.feed("u", "ctrl")
        self.assertEqual(words(presses), ["warm", "talk", "talk-end", "toggle"])

    def test_the_toggle_gesture(self):
        c, presses = chord(gesture="toggle")
        c.feed("d", "ctrl")
        c.feed("d", "win")
        c.feed("u", "win")
        self.assertEqual(words(presses), ["toggle"])

    def test_the_gesture_is_read_on_every_event(self):
        # Home switches it with one assignment (`api.set_gesture`).
        c, presses = chord()
        c.gesture = "toggle"
        c.feed("d", "ctrl")
        c.feed("d", "win")
        c.feed("u", "win")
        self.assertEqual(words(presses), ["toggle"])

    def test_ask_taps_to_the_live_voice_as_on_windows(self):
        """Mac parity slice 2: `hotkey.ASK_ACTIONS` carries `ask-toggle`, and so does
        the Mac's Ask chord now. A hold still asks."""
        kw = dict(gesture="hold", action="ask", end_action="ask-end",
                  break_action="ask-break", toggle_action="ask-toggle")
        c, presses = chord(("ctrl", "alt", "win"), **kw)
        for name in ("ctrl", "alt", "win"):
            c.feed("d", name)
        c.clock.now += 0.15
        c.feed("u", "alt")
        self.assertEqual(words(presses)[-1], "ask-toggle")
        c, presses = chord(("ctrl", "alt", "win"), **kw)
        for name in ("ctrl", "alt", "win"):
            c.feed("d", name)
        c.clock.now += 2.0
        c.feed("u", "alt")
        self.assertEqual(words(presses), ["warm", "ask", "ask-end"])

    def test_the_trace_is_the_verdict_and_never_a_key(self):
        c, _presses = chord()
        c.trace = mock.Mock()
        c.feed("d", "ctrl")
        c.feed("d", "win")
        kwargs = c.trace.call_args.kwargs
        self.assertEqual(kwargs["effect"], "start")
        self.assertEqual(set(kwargs), {"effect", "armed", "other", "talking", "last_tap"})

    def test_unknown_words_change_nothing(self):
        c, presses = chord()
        c.feed("x", "ctrl")
        c.feed("d", None)
        self.assertEqual(words(presses), [])

    @unittest.skipUnless(sys.platform == "win32", "flow.hotkey binds user32 at import")
    def test_the_effect_table_is_windows_table(self):
        from flow.hotkey import Chord

        self.assertEqual(MacChord._EFFECTS, Chord._EFFECTS)


class TheProtocol(unittest.TestCase):
    """`Helper._line`, the only parser on this side of the pipe."""

    def helper(self):
        return Helper("/nonexistent", own_pid=999)

    def test_modifiers_reach_listeners_and_are_remembered(self):
        h = self.helper()
        heard = []
        h.listeners.append(lambda kind, name: heard.append((kind, name)))
        h._line("d ctrl\n")
        h._line("d win\n")
        self.assertEqual(h.held, {"ctrl", "win"})
        h._line("u ctrl\n")
        h._line("k\n")
        h._line("K\n")
        self.assertEqual(heard, [("d", "ctrl"), ("d", "win"), ("u", "ctrl"),
                                 ("k", None), ("K", None)])
        self.assertEqual(h.held, {"win"})

    def test_fn_is_reported_by_name(self):
        h = self.helper()
        heard = []
        h.listeners.append(lambda kind, name: heard.append((kind, name)))
        h._line("d fn\n")
        self.assertEqual(h.held, {"fn"})
        h._line("u fn\n")
        self.assertEqual(heard, [("d", "fn"), ("u", "fn")])
        self.assertEqual(h.held, set())

    def test_a_modifier_flow_does_not_know_is_dropped(self):
        h = self.helper()
        heard = []
        h.listeners.append(lambda kind, name: heard.append(kind))
        h._line("d hyper")
        self.assertEqual(heard, [])

    def test_the_front_app_is_remembered_and_flow_itself_is_not(self):
        h = self.helper()
        h._line("app 321 com.apple.TextEdit TextEdit")
        h._line("app 999 org.python.python Python")
        self.assertEqual(h.front, (321, "com.apple.TextEdit", "TextEdit"))

    def test_names_with_spaces_and_apps_with_no_bundle(self):
        h = self.helper()
        h._line("app 5 - Some Tool With Spaces")
        self.assertEqual(h.front, (5, "", "Some Tool With Spaces"))
        h._line("app notanumber x y")
        h._line("app")
        self.assertEqual(h.front, (5, "", "Some Tool With Spaces"))

    def test_access_and_keys(self):
        h = self.helper()
        h._line("access listen=0 post=1")
        self.assertEqual((h.listen, h.post), (False, True))
        self.assertFalse(h._ready.is_set())
        h._line("keys denied")
        self.assertEqual(h.keys, "denied")
        self.assertTrue(h._ready.is_set())

    def test_held_now_needs_a_running_tap(self):
        h = self.helper()
        h._line("d ctrl")
        self.assertFalse(h.held_now())
        h.keys = "ready"
        self.assertTrue(h.held_now())


class FakeProc:
    """A `Popen` with real pipes' shape: the helper's stdout is fed by the test, and
    what Flow writes to stdin can be answered."""

    def __init__(self, lines=(), answer=None):
        self.out_r, self.out_w = self._pipe()
        for line in lines:
            self.out_w.write(line + "\n")
        self.out_w.flush()
        self.stdout = self.out_r
        self.written: list[str] = []
        self.answer = answer
        self.returncode = None
        proc = self

        class In(io.StringIO):
            def write(self, text):
                proc.written.append(text)
                if proc.answer is not None:
                    ident = text.split()[1]
                    proc.out_w.write(proc.answer.format(id=ident) + "\n")
                    proc.out_w.flush()
                return len(text)

            def close(self):
                proc.out_w.close()
                proc.returncode = 0

        self.stdin = In()

    @staticmethod
    def _pipe():
        import os

        r, w = os.pipe()
        return open(r, "r"), open(w, "w")

    def close(self):
        for end in (self.out_w, self.out_r):
            try:
                end.close()
            except OSError:
                pass

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.returncode = -9


class TheProcess(unittest.TestCase):
    def start(self, proc, **kw):
        argv = []

        def popen(args, **_kw):
            argv.append(args)
            return proc

        h = Helper("/bin/flow-keys", popen=popen, own_pid=1, **kw)
        status = h.start(timeout=2.0)
        self.addCleanup(proc.close)
        self.addCleanup(h.stop)
        return h, status, argv

    def test_start_returns_what_the_helper_said(self):
        h, status, argv = self.start(FakeProc(["access listen=0 post=0", "keys denied",
                                               "app 7 com.apple.finder Finder"]))
        self.assertEqual(status, "denied")
        # `Helper` holds a `Path`, which Windows spells with backslashes.
        self.assertEqual(argv, [[str(Path("/bin/flow-keys"))]])

    def test_no_tap_asks_for_none(self):
        _h, status, argv = self.start(FakeProc(["keys off"]), tap=False)
        self.assertEqual(status, "off")
        self.assertEqual(argv[0][-1], "--no-tap")

    def test_a_helper_that_will_not_start_is_a_word(self):
        h = Helper("/bin/flow-keys", popen=mock.Mock(side_effect=OSError("nope")))
        self.assertEqual(h.start(), "exited")

    def test_paste_round_trip(self):
        h, _status, _argv = self.start(FakeProc(["keys ready"], answer="ok {id}"))
        h.proc.returncode = None
        self.assertIsNone(h.paste(42, submit=True))
        self.assertEqual(h.proc.written, ["paste 1 42 1\n"])

    def test_a_refusal_comes_back_as_its_word(self):
        h, _status, _argv = self.start(FakeProc(["keys ready"], answer="no {id} front"))
        self.assertEqual(h.paste(42), "front")

    def test_a_dead_helper_answers_exited_rather_than_hanging(self):
        h, _status, _argv = self.start(FakeProc(["keys ready"]))
        h.proc.returncode = 1
        self.assertEqual(h.paste(42), "exited")

    def test_a_helper_dying_mid_paste_releases_the_wait(self):
        proc = FakeProc(["keys ready"])
        h, _status, _argv = self.start(proc)
        threading.Timer(0.1, proc.out_w.close).start()
        began = time.monotonic()
        self.assertEqual(h.paste(42, timeout=3.0), "exited")
        self.assertLess(time.monotonic() - began, 2.0)


class TheStartup(unittest.TestCase):
    """`keys_mac.start`: every path out prints a line when the keys were wanted."""

    class Profile:
        chord = "ctrl+win"
        ask_chord = "ctrl+alt+win"
        gesture = "hold"

    def run_start(self, status="ready", profile=None, keys=True, paste=True,
                  builder=None, shortcut="taken", voiceover=False):
        """`said` is the chord block; the shortcut block is tested in
        `test_mac_shortcuts.py`. `shortcut` is what the helper answers every
        registration with: "taken" by default, so these tests see no shortcuts."""
        said = []
        helper = mock.Mock()
        helper.start.return_value = status
        helper.voiceover = voiceover
        helper.ask.return_value = None if shortcut == "ok" else shortcut
        factory = mock.Mock(return_value=helper)
        hotkeys, got = keys_mac.start(
            profile if profile is not None else self.Profile(), said.append,
            keys=keys, paste=paste, helper_factory=factory,
            builder=builder or (lambda on_compile=None: Path("/bin/flow-keys")))
        said = [line for line in said if not line.startswith("hotkey")]
        return hotkeys, got, helper, factory, said

    def test_ready_installs_both_chords_and_names_them(self):
        hotkeys, helper, _h, _f, said = self.run_start()
        self.assertIsInstance(hotkeys, MacHotkeys)
        self.assertIs(hotkeys.helper, helper)
        self.assertEqual(hotkeys.chord.describe(), "ctrl+cmd")
        self.assertEqual(hotkeys.ask_chord.describe(), "ctrl+opt+cmd")
        self.assertTrue(any("hold     ctrl+cmd" in line for line in said))
        self.assertTrue(any("ask      ctrl+opt+cmd" in line for line in said))
        for line in said:
            line.encode("ascii")

    def test_fn_is_not_a_talk_key_unless_chosen(self):
        # The Windows workflow, ctrl+cmd for ctrl+win, and nothing beside it
        # (2026-12-08): Fn costs a keyboard setting, so it is a choice, not a default.
        hotkeys, _helper, _h, _f, said = self.run_start()
        self.assertIsNone(hotkeys.fn_chord)
        hotkeys._on_key("d", "fn")
        self.assertEqual(hotkeys.drain(), [])
        self.assertFalse(any(" fn " in line for line in said))

    def test_a_profile_chord_of_fn_is_not_doubled(self):
        profile = self.Profile()
        profile.chord = "fn"
        hotkeys, _helper, _h, _f, said = self.run_start(profile=profile)
        self.assertEqual(hotkeys.chord.describe(), "fn")
        self.assertIsNone(hotkeys.fn_chord)
        self.assertEqual(sum(line.startswith("chord   hold     fn") for line in said), 1)

    @mock.patch("flow.audio.mac_host_app", return_value="")
    def test_denied_names_input_monitoring_and_keeps_the_helper_for_paste(self, _host):
        hotkeys, helper, _h, _f, said = self.run_start("denied")
        self.assertIsNone(hotkeys)
        self.assertIsNotNone(helper)
        self.assertEqual(said, [keys_mac.DENIED_LINE])
        self.assertIn("Input Monitoring", said[0])
        self.assertIn("restart Flow", said[0])

    def test_refused_is_its_own_line(self):
        hotkeys, helper, _h, _f, said = self.run_start("refused")
        self.assertIsNone(hotkeys)
        self.assertIsNotNone(helper)
        self.assertEqual(said, [keys_mac.REFUSED_LINE])

    def test_a_helper_that_never_answered_is_stopped_and_named(self):
        hotkeys, helper, h, _f, said = self.run_start("timeout")
        self.assertEqual((hotkeys, helper), (None, None))
        h.stop.assert_called_once()
        self.assertIn("timeout", said[0])

    def test_no_toolchain_is_named(self):
        def builder(on_compile=None):
            raise keys_mac.NotAvailable("no Swift toolchain - run: xcode-select --install")

        hotkeys, helper, _h, _f, said = self.run_start(builder=builder)
        self.assertEqual((hotkeys, helper), (None, None))
        self.assertIn("xcode-select", said[0])

    def test_keys_off_starts_a_tapless_helper_and_says_nothing(self):
        hotkeys, helper, _h, factory, said = self.run_start("off", keys=False)
        self.assertIsNone(hotkeys)
        self.assertIsNotNone(helper)
        self.assertFalse(factory.call_args.kwargs["tap"])
        self.assertEqual(said, [])

    def test_neither_starts_nothing(self):
        hotkeys, helper, _h, factory, _said = self.run_start(keys=False, paste=False)
        self.assertEqual((hotkeys, helper), (None, None))
        factory.assert_not_called()

    def test_a_bad_chord_is_named_and_ask_still_installs(self):
        class P(self.Profile):
            chord = "fn+ctrl"

        hotkeys, _helper, _h, _f, said = self.run_start(profile=P())
        self.assertIsNone(hotkeys.chord)
        self.assertIsNotNone(hotkeys.ask_chord)
        self.assertIn("on its own", said[0])

    def test_ask_on_the_talk_keys_is_refused(self):
        class P(self.Profile):
            ask_chord = "cmd+ctrl"

        hotkeys, _helper, _h, _f, said = self.run_start(profile=P())
        self.assertIsNone(hotkeys.ask_chord)
        self.assertIn("those are the talk keys", said[-1])

    def test_both_chords_off_means_no_tap_at_all(self):
        class P(self.Profile):
            chord = ""
            ask_chord = ""

        hotkeys, helper, _h, factory, said = self.run_start(profile=P())
        self.assertIsNone(hotkeys)
        self.assertFalse(factory.call_args.kwargs["tap"])
        self.assertEqual(said, [])

    def test_the_first_build_says_why_it_is_slow(self):
        def builder(on_compile=None):
            on_compile()
            return Path("/bin/flow-keys")

        _hotkeys, _helper, _h, _f, said = self.run_start(builder=builder)
        self.assertEqual(said[0], keys_mac.COMPILING_LINE)

    def test_the_trace_reaches_both_chords(self):
        trace = mock.Mock()
        helper = mock.Mock()
        helper.start.return_value = "ready"
        hotkeys, _ = keys_mac.start(self.Profile(), lambda line: None, trace=trace,
                                    helper_factory=mock.Mock(return_value=helper),
                                    builder=lambda on_compile=None: Path("/x"))
        self.assertIs(hotkeys.chord.trace, trace)
        self.assertIs(hotkeys.ask_chord.trace, trace)


class TheHotkeysSurface(unittest.TestCase):
    """What the pill, Home and Help read off `hotkeys`, under the same names."""

    def test_transform_escape_is_visible_before_the_next_ui_drain(self):
        helper = Helper("/x", own_pid=1)
        hk = MacHotkeys(helper)
        with mock.patch.object(helper, "ask"):
            hk.transform_escape(True)
            helper._line("h 0")
            hk.transform_escape(False)
            self.assertTrue(hk.transform_cancelled.is_set())
            self.assertEqual(hk.drain(), ["cancel_transform"])
            hk.transform_escape(True)
            self.assertFalse(hk.transform_cancelled.is_set())

    def test_both_chords_are_fed_from_one_helper(self):
        helper = Helper("/x", own_pid=1)
        hk = MacHotkeys(helper)
        hk.chord = MacChord(hk.presses, frozenset({"ctrl", "win"}))
        hk.ask_chord = MacChord(hk.presses, frozenset({"ctrl", "alt", "win"}),
                                action="ask", toggle_action="")
        for line in ("d ctrl", "d alt", "d win"):
            helper._line(line)
        # ctrl+alt+win held: Ask's hold starts; the talk chord saw Alt as unwanted.
        self.assertEqual(hk.drain(), ["warm", "ask"])

    def test_no_hook_so_no_correction_is_offered(self):
        self.assertIsNone(MacHotkeys(Helper("/x")).hook)

    def test_no_combos(self):
        hk = MacHotkeys(Helper("/x"))
        self.assertEqual((hk.chosen, hk.failed), ({}, []))

    def test_stop_stops_the_helper(self):
        helper = mock.Mock()
        helper.listeners = []
        MacHotkeys(helper).stop()
        helper.stop.assert_called_once()


class TheBuild(unittest.TestCase):
    def test_off_macos_it_is_not_available(self):
        with mock.patch.object(sys, "platform", "win32"):
            with self.assertRaises(keys_mac.NotAvailable):
                keys_mac.build()

    def test_stale_when_missing_or_older_than_the_source(self):
        import hashlib
        import os

        with tempfile.TemporaryDirectory() as tmp:
            src, binary = Path(tmp) / "s.swift", Path(tmp) / "b"
            src.write_text("x")
            self.assertTrue(keys_mac.stale(binary, src))
            binary.write_text("y")
            os.chmod(binary, 0o700)
            # Unstamped binary is always treated as stale.
            self.assertTrue(keys_mac.stale(binary, src))
            binary.with_name("flow-keys.sha256").write_text(
                hashlib.sha256(src.read_bytes()).hexdigest() + "\n")
            binary.with_name("flow-keys-bin.sha256").write_text(
                hashlib.sha256(binary.read_bytes()).hexdigest() + "\n")
            self.assertFalse(keys_mac.stale(binary, src))
            # Tampered binary bytes, symlink, or unsafe permissions trigger stale.
            binary.write_text("z")
            self.assertTrue(keys_mac.stale(binary, src))
            binary.write_text("y")
            self.assertFalse(keys_mac.stale(binary, src))
            if os.name == "posix":
                os.chmod(binary, 0o777)
                self.assertTrue(keys_mac.stale(binary, src))
                os.chmod(binary, 0o700)
            src.write_text("x2")
            self.assertTrue(keys_mac.stale(binary, src))

    def test_it_compiles_to_a_partial_name_and_renames(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "flow-keys"
            seen = []

            def run(argv, timeout):
                seen.append(argv)
                if argv[1] == "swiftc":
                    Path(argv[argv.index("-o") + 1]).write_text("built")
                return mock.Mock(returncode=0, stdout="", stderr="")

            told = []
            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(keys_mac, "BINARY", binary), \
                    mock.patch.object(keys_mac, "BUILD_DIR", Path(tmp)), \
                    mock.patch.object(keys_mac, "_run", run):
                self.assertEqual(keys_mac.build(on_compile=lambda: told.append(1)),
                                 binary)
            self.assertEqual(binary.read_text(), "built")
            out = seen[-1][seen[-1].index("-o") + 1]
            self.assertTrue(out.endswith(".partial"))
            # Randomized UUID suffix, never predictable PID.
            self.assertNotIn(f".{__import__('os').getpid()}.partial", out)
            self.assertTrue((Path(tmp) / "flow-keys.sha256").is_file())
            self.assertTrue((Path(tmp) / "flow-keys-bin.sha256").is_file())
            self.assertIn("-parse-as-library", seen[-1])
            self.assertEqual(told, [1])

    def test_a_failed_build_leaves_nothing_behind_and_says_why(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "flow-keys"

            def run(argv, timeout):
                if argv[1] == "swiftc":
                    Path(argv[argv.index("-o") + 1]).write_text("half")
                    return mock.Mock(returncode=1, stdout="", stderr="error: boom")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(keys_mac, "BINARY", binary), \
                    mock.patch.object(keys_mac, "BUILD_DIR", Path(tmp)), \
                    mock.patch.object(keys_mac, "_run", run):
                with self.assertRaises(keys_mac.NotAvailable) as caught:
                    keys_mac.build()
            self.assertIn("boom", str(caught.exception))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_check_reads_the_preflight_line(self):
        with mock.patch.object(keys_mac, "_run",
                               return_value=mock.Mock(stdout="listen=1 post=0\n")):
            self.assertEqual(keys_mac.check(Path("/x")), (True, False))
        with mock.patch.object(keys_mac, "_run", side_effect=OSError):
            self.assertEqual(keys_mac.check(Path("/x")), (None, None))


class TheHelperSource(unittest.TestCase):
    """What the Swift file promises, held where a tidy-up would break it."""

    source = SWIFT.read_text(encoding="utf-8")

    def test_the_tap_is_listen_only(self):
        # It can see; it cannot swallow, delay or alter a key.
        self.assertIn("options: .listenOnly", self.source)
        self.assertNotIn(".defaultTap", self.source)

    def test_it_never_asks_for_a_permission_it_only_preflights(self):
        # A prompt names the terminal, and a test or a launch must never raise one.
        self.assertIn("CGPreflightListenEventAccess", self.source)
        for call in ("CGRequestListenEventAccess(", "CGRequestPostEventAccess(",
                     "kAXTrustedCheckOptionPrompt"):
            self.assertNotIn(call, self.source)

    def test_no_key_code_or_character_is_ever_written_out(self):
        # The privacy line: `emit` is called with fixed words and modifier names only.
        import re

        for call in re.findall(r"emit\(([^\n]*)\)", self.source):
            self.assertNotIn("keyboardEventKeycode", call)
            self.assertNotIn("code", call.replace("describe", ""))

    def test_its_own_keys_are_marked_and_ignored(self):
        self.assertIn("0x464C_4F57", self.source)
        self.assertIn(".eventSourceUserData) == INPUT_MARK", self.source)

    def test_dictation_is_concealed_from_clipboard_history(self):
        self.assertIn("NSPasteboardItem()", self.source)
        self.assertIn('org.nspasteboard.ConcealedType', self.source)
        self.assertIn('org.nspasteboard.TransientType', self.source)
        self.assertIn("setData", self.source)
        self.assertNotIn("pb.setString(text, forType: .string)", self.source)

    def test_hardening_fixes_present_in_swift_helper(self):
        self.assertIn("signal(SIGPIPE, SIG_IGN)", self.source)
        self.assertIn("resyncModifiers(from: CGEventSource.flagsState(.hidSystemState))",
                      self.source)
        self.assertIn("TISCopyCurrentASCIICapableKeyboardLayoutInputSource()", self.source)
        self.assertIn("deferredClipboardCommands", self.source)
        self.assertIn("deferredRestore", self.source)
        self.assertIn('emit("no \\(ident) clip")', self.source)
        self.assertIn("onScreenWindowsOnly: true", self.source)


class Split9HelperFixes(unittest.TestCase):
    def test_own_pids_ignores_parent_flow_app_when_active(self):
        import os

        with mock.patch("flow.mac_app.active", return_value=True):
            h = Helper("/nonexistent")
        self.assertEqual(h.own_pids, {os.getpid(), os.getppid()})
        h._line("app 42 com.apple.TextEdit TextEdit")
        h._line(f"app {os.getppid()} dev.samartomar.flow Flow")
        self.assertEqual(h.front, (42, "com.apple.TextEdit", "TextEdit"))

        with mock.patch("flow.mac_app.active", return_value=False):
            h2 = Helper("/nonexistent")
        self.assertEqual(h2.own_pids, {os.getpid()})

    def test_helper_start_resets_state_between_starts(self):
        h = Helper("/nonexistent", popen=mock.Mock(side_effect=OSError("fail")), own_pid=1)
        h.keys = "ready"
        h.held = {"ctrl"}
        h.front = (42, "b", "n")
        h._ready.set()
        slot = [threading.Event(), "timeout"]
        h._pending["1"] = slot
        self.assertEqual(h.start(), "exited")
        self.assertEqual(h.keys, "")
        self.assertEqual(h.held, set())
        self.assertIsNone(h.front)
        self.assertFalse(h._ready.is_set())
        self.assertEqual(h._pending, {})
        self.assertEqual(slot[1], "exited")
        self.assertTrue(slot[0].is_set())

    def test_start_detaches_listener_when_hotkeys_not_kept(self):
        helper = Helper("/nonexistent", own_pid=1)
        helper.start = mock.Mock(return_value="denied")
        helper.voiceover = False
        helper.ask = mock.Mock(return_value="taken")
        profile = mock.Mock(chord="ctrl+win", ask_chord="ctrl+alt+win", gesture="hold",
                            hotkeys={}, faults=(), style_shortcuts={})
        with mock.patch("flow.audio.mac_host_app", return_value=""):
            hk, got = keys_mac.start(profile, lambda _line: None,
                                     helper_factory=lambda *_a, **_kw: helper,
                                     builder=lambda **_kw: Path("/bin/flow-keys"))
        self.assertIsNone(hk)
        self.assertIs(got, helper)
        self.assertEqual(helper.listeners, [])

    def test_monotonic_shortcut_ids_and_stale_voiceover_guard(self):
        helper = Helper("/nonexistent", own_pid=1)
        calls = []
        helper.ask = lambda verb, ident, *args: calls.append((verb, ident, *args)) or None
        hk = MacHotkeys(helper)
        t1 = hk.take_shortcuts(None)
        first_ids = list(t1._ids)
        t2 = hk.take_shortcuts(None)
        second_ids = list(t2._ids)
        self.assertTrue(first_ids and second_ids)
        self.assertGreater(min(second_ids), max(first_ids))

        # Stale table must not re-register if shortcuts were replaced before worker ran.
        calls.clear()
        stale_table = t1
        t1_reg = mock.Mock()
        stale_table.register = t1_reg
        # Call the worker directly via _voiceover_changed on stale state:
        hk.shortcuts = stale_table
        entered = threading.Event()
        release = threading.Event()

        def block_take():
            with hk._shortcuts_lock:
                entered.set()
                release.wait(2.0)
                hk.shortcuts = t2

        blocker = threading.Thread(target=block_take)
        blocker.start()
        self.assertTrue(entered.wait(2.0))
        hk._voiceover_changed(True)
        time.sleep(0.05)
        release.set()
        blocker.join(2.0)
        time.sleep(0.05)
        t1_reg.assert_not_called()

    def test_stale_compares_sha256_sidecar_even_with_newer_binary_mtime(self):
        import os

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "flow_keys.swift"
            binary = Path(tmp) / "flow-keys"
            src.write_text("v1")
            binary.write_text("bin")
            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(keys_mac, "SOURCE", src), \
                    mock.patch.object(keys_mac, "BINARY", binary), \
                    mock.patch.object(keys_mac, "BUILD_DIR", Path(tmp)), \
                    mock.patch.object(keys_mac, "_run",
                                      side_effect=lambda argv, _t: (
                                          Path(argv[argv.index("-o") + 1]).write_text("bin")
                                          if argv[1] == "swiftc" else None,
                                          mock.Mock(returncode=0, stdout="", stderr=""),
                                      )[1]):
                keys_mac.build(force=True)
            self.assertFalse(keys_mac.stale(binary, src))
            src.write_text("v2")
            # Even if binary mtime is artificially newer than source, hash mismatch triggers rebuild.
            os.utime(src, (1000, 1000))
            os.utime(binary, (9000, 9000))
            self.assertTrue(keys_mac.stale(binary, src))

    def test_transform_escape_dispatches_asynchronously_in_order(self):
        helper = Helper("/nonexistent", own_pid=1)
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def slow_ask(verb, *args):
            calls.append((verb, *args))
            if verb == "hotkey":
                entered.set()
                release.wait(2.0)
            return None

        helper.ask = slow_ask
        hk = MacHotkeys(helper)
        t0 = time.monotonic()
        hk.transform_escape(True)
        hk.transform_escape(False)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.2)
        self.assertTrue(entered.wait(2.0))
        release.set()
        for _ in range(100):
            if len(calls) == 2:
                break
            time.sleep(0.01)
        self.assertEqual(calls, [("hotkey", "s0", 0, "esc"), ("unhotkey", "s0")])


if __name__ == "__main__":
    unittest.main()


class TheHostIsNamed(unittest.TestCase):
    """Run from Claude's terminal panel, "your terminal" sent people to Terminal."""

    def test_the_app_macos_asks_about_is_named(self):
        line = keys_mac.name_host(keys_mac.DENIED_LINE, "Claude")
        self.assertIn("switch on Claude", line)
        self.assertNotIn("terminal", line)

    def test_with_no_app_found_the_words_stay_general(self):
        self.assertEqual(keys_mac.name_host(keys_mac.DENIED_LINE, ""), keys_mac.DENIED_LINE)


class Group2SwiftHardening(unittest.TestCase):
    source = SWIFT.read_text(encoding="utf-8")

    def test_secure_reason_and_swift_guards(self):
        self.assertIn("secure", keys_mac.PASTE_REASONS)
        self.assertIn("Secure Keyboard Entry", keys_mac.PASTE_REASONS["secure"])
        self.assertIn("IsSecureEventInputEnabled()", self.source)
        self.assertIn("func liveFrontPid()", self.source)
        self.assertIn("kAXFocusedApplicationAttribute", self.source)
        self.assertIn("AXUIElementSetMessagingTimeout(system, 0.15)", self.source)
        self.assertIn("org.nspasteboard.AutoGeneratedType", self.source)

    def test_flow_keys_sanitizes_bundle_identifier(self):
        self.assertIn("func sanitizeBundleID", self.source)
        self.assertIn("sanitizeBundleID(app.bundleIdentifier)", self.source)
        for token in ("0x2028", "0x2029", "CharacterSet.whitespaces"):
            self.assertIn(token, self.source)
