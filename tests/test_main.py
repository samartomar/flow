"""The entry point, and the body it chooses before it does anything else.

This used to pin a refusal: on anything but Windows, one sentence and exit 2, because
`inject.py`, `hotkey.py` and `ui.py` each called `ctypes.WinDLL("user32")` at import time
and a Mac's first impression of the product would otherwise be a ctypes traceback about a
DLL it has never heard of.

The refusal is gone and this class is what inverts it (decisions.md, "Flow Lite"): a
non-Windows launch runs **Lite** and says so. The two halves of the new rule are both
asserted here — the *platform* decides what can be imported, and `lite` decides what
happens — because they are what makes a Lite launch testable on Windows at all.

`no_win32()` survives for the first check only. `None` in `sys.modules` makes an import
of a name raise, which is the shape `ctypes.WinDLL` has on darwin, and the thing still
worth proving is that `flow.__main__` can be *read into memory* without any of the three.
It no longer models a Mac launch: `ui` is one of the three, and Lite draws a pill.
"""

import contextlib
import importlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_env import fake_exe, no_off_path_installs  # noqa: E402

#: The three modules that reach for Win32. `inject` and `hotkey` still bind it at import
#: and are never imported in Lite; `ui` binds it behind a `sys.platform` check, because a
#: body without hands still has a window. Nothing else in the package does: `session`,
#: `asr`, `lexicon`, `refine` and `audio` are portable, which is why the decision could
#: say the brain ships everywhere and the hands do not.
WIN32_MODULES = ("flow.inject", "flow.hotkey", "flow.ui")


@contextlib.contextmanager
def no_win32():
    """Re-import `flow.__main__` with the Win32 modules unimportable."""
    names = (*WIN32_MODULES, "flow.__main__")
    saved = {n: sys.modules[n] for n in names if n in sys.modules}
    absent = [n for n in names if n not in sys.modules]
    for n in WIN32_MODULES:
        sys.modules[n] = None
    sys.modules.pop("flow.__main__", None)
    try:
        yield
    finally:
        sys.modules.update(saved)
        for n in absent:
            sys.modules.pop(n, None)


def run_main(mod, platform: str, argv=()) -> tuple[int, str]:
    out = io.StringIO()
    with mock.patch.object(sys, "platform", platform):
        with contextlib.redirect_stdout(out):
            code = mod.main(list(argv))
    return code, out.getvalue()


#: Enough of a launch to be real and none of it heavy. `Session` and the transcriber are
#: the two that would open a microphone and reach for a 141 MB model;
#: `CompactPill.mainloop` is the one that would never return. Everything between them —
#: the CLI lookup, the lexicon, the workspace, every startup line — runs for real, which
#: is the point. No `--design`: a launch builds the one pill Flow has (decisions.md
#: 2026-11-23, "One surface"), so that is the class patched.
def launch(platform: str, argv=(), **patches):
    import flow.parakeet
    import flow.ui_compact

    import flow.__main__ as mod

    out = io.StringIO()
    with mock.patch.object(sys, "platform", platform), \
            mock.patch.object(flow.parakeet, "qualified_builds", return_value=("v2-int8", "int8") if platform == "darwin" else ()), \
            mock.patch("flow.home.Home.stage_build"), \
            mock.patch.object(mod, "Session") as session, \
            mock.patch.object(flow.ui_compact, "CompactPill") as pill:
        with contextlib.redirect_stdout(out):
            code = mod.main(["--no-profile", "--no-speak", "--no-lexicon", *argv])
    return code, out.getvalue(), pill, session


class TestRecognitionOptions(unittest.TestCase):
    def test_decoder_overrides_are_rejected_before_launch(self):
        import flow.__main__ as mod

        for platform in ("win32", "darwin"):
            for flag in ("--engine", "--partial-model", "--final-model", "--model", "--decode-device"):
                with self.subTest(platform=platform, flag=flag), mock.patch.object(
                        sys, "platform", platform), contextlib.redirect_stderr(io.StringIO()), \
                        mock.patch.object(mod, "_run_app") as launch:
                    with self.assertRaises(SystemExit) as error:
                        mod.main([flag, "auto"])
                    self.assertEqual(error.exception.code, 2)
                    launch.assert_not_called()


class TestAMacGetsHands(unittest.TestCase):
    """The Mac's chord and paste helper (`keys_mac`), as `main()` wires them.

    `keys_mac.start` is faked: the wiring is what is under test — which flags turn the
    keys off, where the answer goes — and the real one compiles Swift and asks the OS
    about Input Monitoring, which no test should do on somebody's Mac.
    """

    def launch(self, argv=(), answer=(None, None)):
        import flow.inject_mac
        import flow.keys_mac

        with mock.patch.object(flow.keys_mac, "start", return_value=answer) as start, \
                mock.patch.object(flow.inject_mac, "use_helper") as use:
            code, out, pill, _session = launch("darwin", argv)
        self.assertEqual(code, 0)
        return start, use, out, pill

    def test_a_mac_launch_asks_for_the_keys_and_the_paste_helper(self):
        start, _use, _out, _pill = self.launch()
        start.assert_called_once()
        self.assertTrue(start.call_args.kwargs["keys"])
        self.assertTrue(start.call_args.kwargs["paste"])

    def test_with_the_shipped_chords_as_the_defaults(self):
        # One vocabulary on both machines: "ctrl+win" is Control+Command on a Mac, with
        # no per-platform default to drift (keys_mac.ALIASES).
        from flow.profile import ASK_CHORD_DEFAULT, CHORD_DEFAULT

        start, _use, _out, _pill = self.launch()
        self.assertEqual(start.call_args.kwargs["chord_default"], CHORD_DEFAULT)
        self.assertEqual(start.call_args.kwargs["ask_default"], ASK_CHORD_DEFAULT)

    def test_each_flag_that_turns_the_keys_off_on_windows_does_here(self):
        for flag in ("--lite", "--no-hotkeys", "--no-chord"):
            with self.subTest(flag=flag):
                start, _use, out, _pill = self.launch([flag])
                self.assertFalse(start.call_args.kwargs["keys"])
                # ...and the banner says what it always said, rather than pointing at a
                # chord line that will not be printed.
                self.assertIn("No global hotkeys", out)

    def test_no_paste_asks_for_no_paste_helper(self):
        start, use, _out, _pill = self.launch(["--no-paste"])
        self.assertFalse(start.call_args.kwargs["paste"])
        use.assert_not_called()

    def test_lite_without_paste_starts_nothing_at_all(self):
        start, _use, _out, _pill = self.launch(["--lite", "--no-paste"])
        start.assert_not_called()

    def test_the_banner_names_the_second_permission_when_the_keys_are_wanted(self):
        _start, _use, out, _pill = self.launch()
        self.assertIn("Input Monitoring", out)
        self.assertIn("Accessibility", out)
        self.assertNotIn("No global hotkeys", out)
        out.encode("ascii")

    def test_the_chord_reaches_the_pill_and_the_helper_reaches_the_paste(self):
        hotkeys, helper = mock.Mock(chosen={}), mock.Mock()
        hotkeys.chord.describe.return_value = "ctrl+cmd"
        hotkeys.ask_chord = None
        _start, use, _out, pill = self.launch(answer=(hotkeys, helper))
        self.assertIs(pill.call_args.kwargs["hotkeys"], hotkeys)
        use.assert_called_once_with(helper)
        self.assertIsNotNone(pill.call_args.kwargs["on_send"])

    def test_a_refused_chord_still_leaves_the_paste_helper(self):
        # Input Monitoring and Accessibility are two switches. Without the first there
        # is no tap, and the helper still pastes into the app you were in.
        helper = mock.Mock()
        _start, use, _out, pill = self.launch(answer=(None, helper))
        self.assertIsNone(pill.call_args.kwargs["hotkeys"])
        use.assert_called_once_with(helper)

    def test_the_helper_is_stopped_when_the_launch_ends(self):
        helper = mock.Mock()
        self.launch(answer=(None, helper))
        helper.stop.assert_called()

    def test_the_gesture_line_names_the_mac_keys(self):
        hotkeys = mock.Mock(chosen={})
        hotkeys.chord.describe.return_value = "ctrl+cmd"
        hotkeys.chord.gesture = "hold"
        hotkeys.ask_chord.describe.return_value = "ctrl+opt+cmd"
        _start, _use, out, _pill = self.launch(answer=(hotkeys, mock.Mock()))
        self.assertIn("hold the pill or ctrl+cmd to talk", out)
        self.assertIn("hold ctrl+opt+cmd to ask", out)


class TestNonWindowsRunsLite(unittest.TestCase):
    def test_the_entry_point_imports_at_all_without_win32(self):
        # Still the check that keeps the Win32 imports inside `main()`: an import at
        # module scope would explode on a Mac before any body could be chosen.
        with no_win32():
            importlib.import_module("flow.__main__")

    def test_a_mac_gets_lite_rather_than_a_refusal(self):
        code, out, pill, session = launch("darwin")
        self.assertEqual(code, 0)
        # Not the Lite banner any more: a Mac pastes, which is the one thing Lite was
        # defined by. It is still Lite in every other respect and the `lite` kwargs below
        # are what say so.
        self.assertIn("Flow on darwin", out)
        self.assertIn("Send pastes", out)
        self.assertNotIn("Windows-only", out)
        # The compact pill leaves Lite on a Mac that pastes (decisions.md 2026-12-09,
        # "The Mac leaves Lite"): it has windows to tell apart. The session keeps it.
        self.assertFalse(pill.call_args.kwargs["lite"])
        self.assertTrue(session.call_args.kwargs["lite"])

    def test_lite_asked_for_on_a_mac_is_still_lite(self):
        _code, _out, pill, _session = launch("darwin", ["--lite"])
        self.assertTrue(pill.call_args.kwargs["lite"])

    def test_a_mac_that_cannot_paste_keeps_lite(self):
        _code, _out, pill, _session = launch("darwin", ["--no-paste"])
        self.assertTrue(pill.call_args.kwargs["lite"])

    def test_it_names_whichever_platform_it_found(self):
        _code, out, _pill, _session = launch("linux")
        self.assertIn("linux", out)

    def test_no_hotkey_is_registered_but_a_paste_handler_is(self):
        """"No hands" was two halves and is now one.

        No combo is registered: there is no `RegisterHotKey` here, and the Mac's chord
        (`keys_mac`, faked off by `desktop_env` for this module) is not a `hotkey` line.
        The paste closure is built, because `inject_mac` gives it something to close
        over. Handing one over used to be a handler that would fail on its first call; it
        is not any more. `TestAMacGetsHands` covers the chord.
        """
        _code, out, pill, _session = launch("darwin")
        # The registration report is `hotkey  <action> <combo>` per line. Matched on the
        # line rather than on the word, because the Lite banner says "no global hotkeys"
        # and an assertion that cannot tell those apart is asserting nothing.
        self.assertEqual(
            [ln for ln in out.splitlines() if ln.startswith("hotkey")], [])
        self.assertIsNone(pill.call_args.kwargs["hotkeys"])
        self.assertIsNotNone(pill.call_args.kwargs["on_send"])

    def test_no_paste_puts_the_clipboard_back(self):
        # The one way to get the old behaviour on a Mac, and it has to keep working:
        # somebody who does not want Flow synthesising keystrokes should not have to
        # choose between that and using Flow.
        _code, out, pill, _session = launch("darwin", ["--no-paste"])
        self.assertIsNone(pill.call_args.kwargs["on_send"])
        self.assertIn("Send copies the draft", out)

    def test_the_mode_line_says_it_pastes(self):
        _code, out, _pill, _session = launch("darwin")
        self.assertIn("Send pastes into the focused window", out)

    def test_every_lite_startup_line_is_ascii_like_the_rest(self):
        # `say()` documents why: a redirected stdout on a legacy console code page
        # cannot encode an en-dash, so a line carrying one crashes instead of printing.
        _code, out, _pill, _session = launch("darwin")
        out.encode("cp437")
        out.encode("ascii")

    def test_the_flags_are_parsed_now_that_there_is_nothing_to_refuse(self):
        # The inverse of what this asserted before. The guard sat above argparse because
        # being told a flag is wrong when the platform is the problem answers the smaller
        # question — and the platform is no longer a problem, so argparse goes first and
        # a bad flag is simply a bad flag.
        with mock.patch.object(sys, "platform", "darwin"):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit) as caught:
                    importlib.import_module("flow.__main__").main(["--not-a-flag"])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("unrecognized arguments", err.getvalue())


class TestTheStartupBlockNamesTheCopy(unittest.TestCase):
    """The version among the diagnostics, and the check that must not run itself.

    Every other line in that block is a fact *about* a copy — which hotkeys registered,
    which models, which CLI — and the download link always serves the newest zip, so
    nothing on disk says which one arrived. A report quoting a hotkey or a decode time
    is a report about a version nobody wrote down.

    The second half is the one that would fail silently. `--check-update` reaching GitHub
    when somebody types it is the feature; anything reaching GitHub on its own would make
    `docs/architecture.md` § "What leaves the machine" an approximation, and no other
    test in this suite would notice. `test_version.py` counts the call sites; this runs
    a launch with the opener booby-trapped.
    """

    def test_the_block_names_the_version_this_copy_carries(self):
        from flow.version import version

        _code, out, _pill, _session = launch("darwin")
        self.assertIn(f"version: {version()}", out)

    def test_and_says_out_loud_that_nothing_checks_for_updates(self):
        # Unprompted, like the trace line: a check somebody has to go looking for the
        # absence of is a claim they have no way to believe.
        _code, out, _pill, _session = launch("darwin")
        self.assertIn("nothing checks for updates on its own", out)

    def test_and_a_launch_opens_no_connection_of_its_own(self):
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("a launch asked GitHub something")):
            code, _out, _pill, _session = launch("darwin")
        self.assertEqual(code, 0)


class TestTheOptInUpdateCheck(unittest.TestCase):
    """`profile.check_update` — the one setting that lets a launch reach the network.

    Two things have to be true at once and they pull against each other, which is why
    this is a class rather than a line. Off by default, or the claim in
    `docs/architecture.md` stops being an enumeration. On when asked, or the feature is
    not a feature. So the default is asserted as a default, and the on case is asserted
    as the thing that actually asks.
    """

    def launch_with(self, check):
        """A launch whose profile says `check`, and the output plus the mocked call."""
        import flow.ui_compact
        import flow.__main__ as mod
        import flow.profile as profile_mod

        profile = profile_mod.Profile(Path(tempfile.mkdtemp()) / "profile.json")
        profile.check_update = check
        profile.warm = False
        self.assertTrue(profile.save())

        out = io.StringIO()
        # `linux`, not `darwin`: both are Lite, but a faked darwin makes `urllib.request`
        # try to import `_scproxy` the moment a real profile pulls Flow Home in, and that
        # module only exists on a Mac. Nothing here is Mac-specific — the branch under
        # test reads `profile.check_update` and starts a thread.
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(mod, "Session"), \
                mock.patch.object(flow.ui_compact, "CompactPill"), \
                mock.patch.object(profile_mod, "resolve_workspace", return_value=(None, "")), \
                mock.patch.object(profile_mod, "Profile", return_value=profile), \
                mock.patch.object(
                    mod, "check_update",
                    return_value=("flow 0.6.0 is out (you have 0.5.1)", True)) as asked:
            with contextlib.redirect_stdout(out):
                mod.main(["--no-speak", "--no-lexicon", "--no-paste"])
        return out.getvalue(), asked

    def test_off_by_default_so_the_enumeration_is_still_one(self):
        # A brand new profile, which is what every existing install has too: the field
        # is absent from every file written before this, and absent has to mean the safe
        # answer or adding the feature would have silently changed the answer for
        # everybody already running it.
        import flow.profile as profile_mod

        fresh = profile_mod.Profile(Path(tempfile.mkdtemp()) / "profile.json")
        self.assertFalse(fresh.check_update)

    def test_a_string_in_the_file_cannot_turn_it_on(self):
        # `bool("false")` is True. If this field were read the obvious way, a hand-edit
        # saying `"false"` would be the one value that switches a launch's networking on
        # - and it would read as the *most* explicit possible statement of the opposite.
        import flow.profile as profile_mod

        path = Path(tempfile.mkdtemp()) / "profile.json"
        good = profile_mod.Profile(path)
        good.check_update = True
        good.save()
        path.write_text(path.read_text(encoding="utf-8").replace(
            '"check_update": true', '"check_update": "false"'), encoding="utf-8")

        again = profile_mod.Profile(path)
        self.assertFalse(again.check_update)
        self.assertIn("check_update", again.faults)

    def test_on_the_line_says_so_rather_than_the_old_reassurance(self):
        # The startup line is the only place a launch declares what it does to the
        # network. If it can still claim nothing checks while the setting is on, the
        # promise is worse than not making it - it is a false one.
        out, asked = self.launch_with(True)
        self.assertIn("asking GitHub about updates at startup", out)
        self.assertNotIn("nothing checks for updates on its own", out)
        asked.assert_called()

    def test_and_off_says_the_old_thing_and_asks_nobody(self):
        out, asked = self.launch_with(False)
        self.assertIn("nothing checks for updates on its own", out)
        asked.assert_not_called()

    def test_the_check_runs_off_the_startup_path(self):
        # A 3 s timeout in front of the pill is a launch that looks hung, which is what
        # `version.TIMEOUT_SEC`'s own comment says is the case worth being quick about.
        # The thread is a daemon, so nothing is waited on and nothing is left holding
        # the process open.
        import flow.__main__ as mod

        with mock.patch.object(mod, "check_update", return_value=("fine", True)):
            with mock.patch("threading.Thread") as thread:
                mod._ask_about_updates()
        thread.assert_called_once()
        self.assertTrue(thread.call_args.kwargs["daemon"])
        thread.return_value.start.assert_called_once()


class TestCtrlCIsAQuitAndNotAnAbandonment(unittest.TestCase):
    """What happens to the session when the interrupt does not land in the frame pump.

    Nearly every ctrl+C is caught by the pill's `_tick` and never reaches here, because
    that callback is where the main thread spends its time. The one that lands at the entry
    to a Tkinter callback — before Tkinter's own `try`, so it is not reported and
    swallowed — comes out of `mainloop`, and that is the exit that used to skip teardown
    completely: `main()` has no `with` around the session and never had one.

    Run on darwin so the assertion is about the entry point rather than about Windows;
    the `try` it covers is the same code on both.
    """

    def _interrupted(self):
        import flow.ui_compact

        import flow.__main__ as mod

        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(mod, "Session"), \
                mock.patch.object(flow.ui_compact, "CompactPill") as pill:
            pill.return_value.mainloop.side_effect = KeyboardInterrupt
            with contextlib.redirect_stdout(io.StringIO()):
                code = mod.main(["--no-profile", "--no-speak", "--no-lexicon"])
        return code, pill.return_value

    def test_it_tears_down_rather_than_leaving_the_mic_and_the_cli_behind(self):
        _code, pill = self._interrupted()
        pill.quit_app.assert_called_once()

    def test_the_interrupt_does_not_escape_main(self):
        # It used to, and the traceback landed on the launching terminal with the pill
        # already gone from the screen — an error report for a successful quit.
        code, _pill = self._interrupted()
        self.assertEqual(code, 0)


@unittest.skipUnless(sys.platform == "win32", "Windows-only: ctypes.WinDLL")
class TestWindowsStillGetsHands(unittest.TestCase):
    """The full body is the default here, and `--lite` is the way to ask for the other."""

    def test_a_windows_launch_says_nothing_about_lite(self):
        _code, out, pill, session = launch("win32", ["--no-hotkeys"])
        self.assertNotIn("Flow Lite", out)
        self.assertIn("focused window", out)
        self.assertFalse(pill.call_args.kwargs["lite"])
        self.assertFalse(session.call_args.kwargs["lite"])
        self.assertIsNotNone(pill.call_args.kwargs["on_send"])

    def test_the_flag_gets_the_same_body_a_mac_would(self):
        # The whole reason Lite is testable here: `--lite` on Windows is not a rehearsal
        # of the Mac path, it is the Mac path.
        _code, out, pill, _session = launch("win32", ["--lite"])
        self.assertIn("Flow Lite on win32", out)
        self.assertTrue(pill.call_args.kwargs["lite"])
        self.assertIsNone(pill.call_args.kwargs["hotkeys"])

    def test_no_paste_is_accepted_rather_than_refused_in_lite(self):
        # A launcher shared between two machines should not fail on a flag that has
        # simply run out of things to suppress.
        code, out, _pill, _session = launch("win32", ["--lite", "--no-paste"])
        self.assertEqual(code, 0)
        self.assertIn("nothing to suppress", out)

    def test_help_still_prints_and_exits_zero(self):
        from flow.__main__ import main

        out = io.StringIO()
        with mock.patch.object(sys, "platform", "win32"):
            with contextlib.redirect_stdout(out):
                with self.assertRaises(SystemExit) as caught:
                    main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("usage: flow", out.getvalue())
        self.assertIn("--lite", out.getvalue())
        self.assertNotIn("Windows-only", out.getvalue())


@unittest.skipUnless(sys.platform == "win32", "Windows-only: kernel32 NeedCurrentDirectoryForExePath")
class TestThePinKnowsWhyItRefused(unittest.TestCase):
    """Three ways `--cli` can fail, and they are three different sentences.

    An inert entry may well be installed, so "not on PATH" would be a lie about the one
    thing the user can check for themselves — which is why the `verified` refusal sits
    above the PATH one rather than after it.
    """

    def run_main(self, argv):
        import flow.__main__ as mod

        out = io.StringIO()
        with mock.patch.object(sys, "platform", "win32"), \
                contextlib.redirect_stdout(out):
            code = mod.main(["--no-profile", "--no-speak", "--no-lexicon", *argv])
        return code, out.getvalue()

    def test_an_unverified_pin_says_why_and_does_not_blame_the_path(self):
        code, out = self.run_main(["--cli", "gemini"])
        self.assertEqual(code, 2)
        self.assertIn("never been run", out)
        self.assertNotIn("not on PATH", out)

    def test_a_name_nobody_knows_lists_the_ones_it_does(self):
        # `kiro` is the useful case rather than a made-up one: it is a real thing on this
        # machine, it is the IDE launcher, and the CLI beside it is called `kiro-cli`. The
        # list is what turns a wrong name into the right one.
        code, out = self.run_main(["--cli", "kiro"])
        self.assertEqual(code, 2)
        self.assertIn("not a known CLI", out)
        self.assertIn("codex", out)
        self.assertIn("kiro-cli", out)

    def test_a_verified_pin_that_is_found_off_path_is_accepted(self):
        # kiro-cli is on PATH after the MSI, and not in a shell that predates it. The pin
        # must agree with the probe, or `--cli kiro-cli` would be refused on the machine
        # the entry was verified on.
        import flow.ui_compact

        import flow.__main__ as mod

        out = io.StringIO()
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch("shutil.which", lambda *a, **kw: None), \
                mock.patch("os.path.isfile",
                           lambda p: str(p).endswith("kiro-cli.exe")), \
                mock.patch.object(mod, "Session"), \
                mock.patch.object(flow.ui_compact, "CompactPill"), \
                contextlib.redirect_stdout(out):
            code = mod.main(["--no-profile", "--no-speak", "--no-lexicon", "--lite",
                             "--cli", "kiro-cli"])
        self.assertEqual(code, 0)
        self.assertIn("refine CLI: kiro-cli", out.getvalue())

    def test_a_verified_pin_that_is_absent_still_blames_the_path(self):
        import flow.__main__ as mod

        out = io.StringIO()
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch("shutil.which", lambda *a, **kw: None), \
                contextlib.redirect_stdout(out):
            code = mod.main(["--no-profile", "--no-speak", "--no-lexicon",
                             "--cli", "claude"])
        self.assertEqual(code, 2)
        self.assertIn("not on PATH", out.getvalue())

    def test_an_installed_but_inert_cli_is_named_at_startup(self):
        # Silence would make an installed-and-unused CLI look exactly like one Flow could
        # not find, and the person who installed it is the one who can end that.
        import flow.ui_compact

        import flow.__main__ as mod

        out = io.StringIO()
        # `no_off_path_installs` because this test declares what is installed, and a
        # machine that happens to have kiro-cli would otherwise answer instead — the
        # exact lesson `cli_env.py` was written for, one seam along.
        with mock.patch.object(sys, "platform", "win32"), no_off_path_installs(), \
                mock.patch("shutil.which", lambda cmd, *a, **kw:
                           fake_exe("gemini") if cmd == "gemini" else None), \
                mock.patch.object(mod, "Session"), \
                mock.patch.object(flow.ui_compact, "CompactPill"), \
                contextlib.redirect_stdout(out):
            code = mod.main(["--no-profile", "--no-speak", "--no-lexicon", "--lite"])
        self.assertEqual(code, 0)
        self.assertIn("found gemini, not yet verified", out.getvalue())
        self.assertIn("refine CLI: NONE", out.getvalue())


@unittest.skipUnless(sys.platform == "win32", "Windows-only: Windows path case-folding")
class TestACwdLaunchFeedsTheRecents(unittest.TestCase):
    """Item 36, asserted at the wiring: main() records a resolved --cwd.

    The profile-level add-once contract lives in `test_profile.py`; what only this can
    catch is a launch that resolves the workspace and never records it. The profile is
    real and lives in a temp dir, and the trace is patched out, so a test launch
    cannot write to the real `~/.flow` (Rule 5).
    """

    def setUp(self) -> None:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.ws = self.dir / "acme"
        self.ws.mkdir()

    def launch(self, argv) -> int:
        import flow.diag
        import flow.profile
        import flow.refine
        import flow.ui_compact

        import flow.__main__ as mod

        out = io.StringIO()
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(flow.profile, "DEFAULT_PATH",
                                  self.dir / "profile.json"), \
                mock.patch.object(flow.diag, "Diag"), \
                mock.patch.object(mod, "Session"), \
                mock.patch.object(flow.ui_compact, "CompactPill"), \
                contextlib.redirect_stdout(out):
            return mod.main(["--no-speak", "--no-lexicon", "--lite", *argv])

    def profile_on_disk(self):
        from flow.profile import Profile

        return Profile(self.dir / "profile.json")

    def test_the_same_flag_across_relaunches_joins_exactly_once(self):
        self.assertEqual(self.launch(["--cwd", str(self.ws)]), 0)
        self.assertEqual(self.launch(["--cwd", str(self.ws)]), 0)
        self.assertEqual(self.profile_on_disk().workspaces, [str(self.ws)])

    def test_no_flag_and_a_typo_both_record_nothing(self):
        # A path that never resolved would be a stale recents entry from birth.
        self.assertEqual(self.launch(["--cwd", str(self.ws)]), 0)
        self.assertEqual(self.launch([]), 0)
        self.assertEqual(self.launch(["--cwd", str(self.dir / "typo")]), 0)
        self.assertEqual(self.profile_on_disk().workspaces, [str(self.ws)])


class TestAHotkeysBlockIsInertWhereNothingIsRegistered(unittest.TestCase):
    """A profile can now rebind the five combos. Two bodies never ask for one.

    Lite registers nothing with the OS — that is the only property it has that full Flow
    does not, and the whole reason it can run on a Mac — and `--no-hotkeys` is the flag
    for asking Windows for nothing. So a `hotkeys` block is not "applied and then
    suppressed" in either: it is never read, because there is no registration for it to
    be the front of.

    Which leaves two ways to get this wrong, and this is where both would show. The block
    could be *reported* — a launch announcing a rebinding that did not happen is worse
    than one that says nothing, and Lite's own banner already promises "no global
    hotkeys". Or the reading itself could be what breaks: `flow.hotkey` binds `user32` at
    import and is not importable off Windows at all, so a profile field that reached for
    it on the way past would turn a hand-edited shortcut into a Mac that will not start.

    The profile is real and lives in a temp dir, and the trace is patched out, so a test
    launch cannot write to the real `~/.flow` (Rule 5).
    """

    #: One of each: a combo that would have worked, an action that does not exist, and a
    #: value that is not even a string. Every one of them has something to say — and none
    #: of it may be said here.
    OVERRIDES = {"toggle": "ctrl+shift+1", "togle": "nonsense", "send": 5}

    def setUp(self) -> None:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def launch(self, hotkeys, argv=(), platform="win32") -> tuple[int, str]:
        import flow.diag
        import flow.profile
        import flow.ui_compact

        import flow.__main__ as mod

        path = self.dir / "profile.json"
        path.write_text(json.dumps({"schema": 1, "hotkeys": hotkeys}), encoding="utf-8")
        out = io.StringIO()
        # `refine.resolve` is stubbed, and not only for speed. It calls
        # `shutil.which`, and `shutil.which` reads `sys.platform` - which this
        # helper has just lied about. On a real macOS runner that sends the stdlib
        # down its Windows branch, where `_winapi` is None: `AttributeError:
        # 'NoneType' object has no attribute 'NeedCurrentDirectoryForExePath'`,
        # raised from a line no part of Flow wrote. Which agent CLI happens to be
        # installed has nothing to do with what this class asserts.
        #
        # Stubbed at `resolve` rather than at its callers, which was the first
        # attempt and was whack-a-mole: `main` reaches the same line through
        # `available()` *and* `unverified()`, and patching one left the other. It is
        # the single choke point - the only `shutil.which` in the module, and what
        # every lookup goes through.
        with mock.patch.object(sys, "platform", platform), \
                mock.patch.object(flow.refine, "resolve", return_value=None), \
                mock.patch.object(flow.profile, "DEFAULT_PATH", path), \
                mock.patch.object(flow.diag, "Diag"), \
                mock.patch.object(mod, "Session"), \
                mock.patch.object(flow.ui_compact, "CompactPill") as pill, \
                contextlib.redirect_stdout(out):
            code = mod.main(["--no-speak", "--no-lexicon", *argv])
        self.assertIsNone(pill.call_args.kwargs["hotkeys"])
        return code, out.getvalue()

    def said(self, out: str) -> list[str]:
        """The registration report, matched on the line rather than on the word.

        Lite's banner says "no global hotkeys" in prose, so an assertion that cannot tell
        that apart from a `hotkey` line is asserting nothing.
        """
        return [ln for ln in out.splitlines() if ln.startswith("hotkey")]

    def test_a_lite_launch_with_overrides_starts_and_says_nothing_about_them(self):
        code, out = self.launch(self.OVERRIDES, ["--lite"])
        self.assertEqual(code, 0)
        self.assertEqual(self.said(out), [])

    def test_and_an_unusable_block_does_not_stop_a_lite_launch_either(self):
        code, out = self.launch("ctrl+alt+space", ["--lite"])
        self.assertEqual(code, 0)
        self.assertEqual(self.said(out), [])

    def test_a_mac_launch_reads_the_field_without_reaching_for_win32(self):
        # The import that is not there: `flow.hotkey` cannot be loaded on darwin, so a
        # profile field that needed it to be understood would be a hand-edited shortcut
        # that stops Flow from starting on the platform Lite exists for.
        code, out = self.launch(self.OVERRIDES, ["--lite"], platform="darwin")
        self.assertEqual(code, 0)
        self.assertIn("on darwin", out)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only: ctypes.WinDLL")
    def test_no_hotkeys_reads_no_override_because_it_registers_none(self):
        code, out = self.launch(self.OVERRIDES, ["--no-hotkeys"])
        self.assertEqual(code, 0)
        self.assertEqual(self.said(out), [])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only: ctypes.WinDLL")
    def test_and_an_unusable_block_is_not_named_under_that_flag_either(self):
        code, out = self.launch("ctrl+alt+space", ["--no-hotkeys"])
        self.assertEqual(code, 0)
        self.assertEqual(self.said(out), [])


def setUpModule():
    from desktop_env import isolate_desktop

    isolate_desktop()


if __name__ == "__main__":
    unittest.main()

@unittest.skipUnless(sys.platform == "win32",
                     "Windows-only: launch() imports flow.hotkey, which binds user32 "
                     "at import time")
class TestTheModelIsLoadedBeforeItIsAskedFor(unittest.TestCase):
    """"loading the model" used to be the first thing a fresh Flow said back.

    Skipped off Windows, and the skip is not squeamishness: `launch("win32")` patches
    `sys.platform` but `main()` then really imports `flow.hotkey`, which calls
    `ctypes.WinDLL("user32")` at module scope. Nothing a patch can do about that — the
    import is real even when the platform is pretend.

    It said it in the bubble, while somebody was already speaking, because the load lands
    *inside* the first utterance rather than in front of it — first partial 1 230 ms
    against ~570 ms for the four behind it. The chord's press-down has warmed the models
    since push-to-talk shipped, which covers the second use and not the first.
    """

    def test_startup_warms_the_session(self):
        _code, _out, _pill, session = launch("win32")
        session.return_value.warm.assert_called_once()

    def test_it_happens_off_windows_too(self):
        # The load is the same load and the wait is the same wait; nothing about it is
        # platform-shaped.
        _code, _out, _pill, session = launch("darwin")
        session.return_value.warm.assert_called_once()

    def test_no_warm_leaves_it_for_the_first_word(self):
        # For a launcher that starts with the machine, where paying a model load at
        # login is the wrong trade — and for measuring the cold path on purpose.
        _code, _out, _pill, session = launch("win32", ["--no-warm"])
        session.return_value.warm.assert_not_called()


class TestTheDesignSwitch(unittest.TestCase):
    """`--design` / `profile.design` choose which surface is built first, and either
    surface can ask to be replaced by the other while the process runs.

    `main()` is a loop now: build the class for a name, `mainloop()`, and read
    `switch_to` when it returns — None is a quit, a name is a switch, and the same
    session, `on_send` and hotkeys are handed to whatever gets built next. What is
    pinned here is that wiring, and the two facts that make it a switch rather than a
    restart: nothing under the window is rebuilt, and the startup work that belongs to
    the *process* (the model warm, the DPI call) happens once.
    """

    def setUp(self) -> None:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        # Past the first run: this class pins the switch, and a first run would open
        # Flow Home at startup and move the model warm onto a thread of its own.
        (self.dir / "profile.json").write_text('{"schema": 1, "welcomed": true}',
                                               encoding="utf-8")

    def launch(self, argv=(), asks=None):
        """Run `main()` with both surface classes mocked.

        `asks` maps a design name to the name that surface's *first* `mainloop()`
        asks to be replaced by; the second call on the same class quits, which is
        what keeps a mutual switch from spinning. Both classes start with
        `switch_to` explicitly None, because an auto-created Mock attribute is
        truthy and the loop would be reading a Mock where it expects a name.
        """
        import flow.diag
        import flow.paint
        import flow.parakeet
        import flow.profile
        import flow.ui
        import flow.ui_compact

        import flow.__main__ as mod

        def once(instance, wants):
            calls = []

            def go():
                calls.append(1)
                instance.switch_to = wants if len(calls) == 1 else None

            return go

        out = io.StringIO()
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(flow.parakeet, "qualified_builds", return_value=("v2-int8", "int8")), \
                mock.patch("flow.home.Home.stage_build"), \
                mock.patch.object(flow.profile, "DEFAULT_PATH",
                                  self.dir / "profile.json"), \
                mock.patch.object(flow.diag, "Diag"), \
                mock.patch.object(mod, "Session") as session, \
                mock.patch.object(flow.paint, "make_dpi_aware") as dpi, \
                mock.patch.object(flow.ui, "Pill") as pill, \
                mock.patch.object(flow.ui_compact, "CompactPill") as compact, \
                contextlib.redirect_stdout(out):
            #: What happened, in the order it happened. The DPI call has to land
            #: before *any* window exists — awareness is fixed for the process by the
            #: first one — and a list is the only way to say "before" about two mocks.
            self.order: list[str] = []
            self.session = session
            self.dpi = dpi
            dpi.side_effect = lambda: self.order.append("dpi") or False
            for name, klass in (("current", pill), ("compact", compact)):
                klass.return_value.switch_to = None
                klass.side_effect = (
                    lambda *a, _n=name, _k=klass, **kw:
                    self.order.append(_n) or _k.return_value)
            for name, wants in (asks or {}).items():
                klass = compact if name == "compact" else pill
                klass.return_value.mainloop.side_effect = once(
                    klass.return_value, wants)
            code = mod.main(["--no-speak", "--no-lexicon", *argv])
        return code, out.getvalue(), pill, compact

    def test_the_default_launch_builds_the_compact_pill(self):
        # Compact since 2026-09-23 (decisions.md, "The first run").
        code, out, pill, compact = self.launch()
        self.assertEqual(code, 0)
        self.assertTrue(compact.called)
        self.assertFalse(pill.called)
        # Nothing to report when nothing was chosen: a line naming the default every
        # launch would be noise about the ordinary case.
        self.assertNotIn("design:", out)

    def test_the_process_is_made_dpi_aware_before_the_pill_exists(self):
        # The half of the case below that outlives `--design` and the rebuild loop:
        # awareness is fixed for the process by its first window, and the one pill Flow
        # builds is that window.
        self.launch()
        self.assertEqual(self.order, ["dpi", "compact"])
        self.dpi.assert_called_once_with()

    # -- "Compact only" (decisions.md 2026-11-23, "One surface") ------------------
    #
    # The Classic pill is retired: nobody is offered it, and a profile that chose it is
    # moved. Its classes are still on disk while their tests are sorted, and the
    # unlisted `--design` flag is how those tests - and the cases below that pin the
    # rebuild loop - still reach them. It picks for one run and is never stored.

    def test_the_flag_still_builds_the_classic_pill_but_is_not_remembered(self):
        code, out, pill, compact = self.launch(["--design", "current"])
        self.assertEqual(code, 0)
        self.assertTrue(pill.called)
        self.assertFalse(compact.called)
        self.assertIn("design: current", out)
        from flow.profile import Profile
        self.assertEqual(Profile(self.dir / "profile.json").design, "compact")

    def test_a_launch_after_the_flag_is_the_compact_pill_again(self):
        self.launch(["--design", "current"])
        _code, out, pill, compact = self.launch()
        self.assertTrue(compact.called)
        self.assertFalse(pill.called)
        self.assertNotIn("retired", out, "nothing was stored, so there is nothing to say")

    def test_a_profile_that_chose_classic_is_moved_and_told_once(self):
        # It used to keep its choice ("nobody who launched the Classic pill is moved by
        # the flip"). That promise was for the release in which Classic was one switch
        # away; with the switch gone, a remembered "current" would be a pill nobody can
        # get back from.
        (self.dir / "profile.json").write_text(
            '{"schema": 1, "welcomed": true, "design": "current"}', encoding="utf-8")
        _code, out, pill, compact = self.launch()
        self.assertTrue(compact.called)
        self.assertFalse(pill.called)
        self.assertIn("the Classic pill is retired", out)
        from flow.profile import Profile
        self.assertEqual(Profile(self.dir / "profile.json").design, "compact")
        # Said once: the second launch finds a profile that names the only pill.
        _code, out, _pill, _compact = self.launch()
        self.assertNotIn("retired", out)

    def test_the_flag_is_not_offered_in_the_help(self):
        import flow.__main__ as mod

        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            mod.main(["--help"])
        self.assertNotIn("--design", out.getvalue())

    def test_the_shipped_surface_asks_for_the_compact_one_and_gets_it(self):
        code, out, pill, compact = self.launch(["--design", "current"],
                                               asks={"current": "compact"})
        self.assertEqual(code, 0)
        self.assertTrue(pill.called)
        self.assertTrue(compact.called)
        # The same line a `--design compact` launch prints, said again here because it
        # is the report the menu press does not make for itself.
        self.assertIn("design: compact", out)
        # And the gesture line for the surface that is now in front of them.
        self.assertIn("choose a writing style from the pill menu", out)
        self.assertNotIn("tap the pill to cycle", out)

    def test_the_compact_surface_asks_for_the_shipped_one_and_gets_it(self):
        code, out, pill, compact = self.launch(asks={"compact": "current"})
        self.assertEqual(code, 0)
        self.assertTrue(compact.called)
        self.assertTrue(pill.called)
        self.assertNotIn("design: compact", out)  # the launch: the default, unsaid
        self.assertIn("design: current", out)  # the switch
        self.assertIn("click the pill to arm", out)

    def test_the_second_surface_is_handed_the_first_one_s_session(self):
        """The whole of what makes this a switch rather than a restart."""
        _code, _out, pill, compact = self.launch(["--design", "current"],
                                                 asks={"current": "compact"})
        first, second = pill.call_args, compact.call_args
        self.assertIs(first.args[0], second.args[0])
        self.assertIs(first.args[0], self.session.return_value)
        for kw in ("on_send", "hotkeys", "settings_path"):
            self.assertEqual(first.kwargs[kw], second.kwargs[kw], kw)
        # `lite` differs by design: this launch is a Mac that pastes (`launch("darwin")`),
        # where the compact pill leaves Lite and the shipped one keeps it
        # (`surface_lite`). Read from the launch, not from the machine running the test.
        self.assertTrue(first.kwargs["lite"])
        self.assertFalse(second.kwargs["lite"])
        # Except the one that must not travel: the surface going away paused the
        # microphone, and the new one starts disarmed whatever the last launch asked
        # for. `--arm` is a launch flag, not a standing state.
        self.assertFalse(second.kwargs["arm"])

    def test_the_model_is_warmed_once_across_a_switch(self):
        # `warm()` is about the process starting, not about a window appearing — and a
        # second call would be a spurious load on a switch nobody asked to pay for.
        self.launch(["--design", "current"], asks={"current": "compact"})
        self.session.return_value.warm.assert_called_once()

    def test_asking_for_the_design_already_running_rebuilds_nothing(self):
        # `switch_design` refuses this at the surface, so nothing should ever reach
        # here — but the loop is what would spin forever if it did, and "build the
        # class you are already running" is one press on the row marked (current).
        _code, _out, pill, compact = self.launch(["--design", "current"],
                                                 asks={"current": "current"})
        self.assertEqual(pill.call_count, 1)
        self.assertFalse(compact.called)

    def test_the_process_is_made_dpi_aware_before_any_window_exists(self):
        # Awareness is fixed for the process by the first window, so this cannot be
        # said late — and it can no longer be gated on the design either, because both
        # surfaces now run in one process in either order.
        for argv, first in (([], "compact"), (["--design", "current"], "current")):
            with self.subTest(argv=argv):
                self.setUp()
                self.launch(argv)
                self.assertEqual(self.order, ["dpi", first])
                self.dpi.assert_called_once_with()

    def test_and_only_once_however_many_surfaces_are_built(self):
        self.launch(["--design", "current"], asks={"current": "compact"})
        self.assertEqual(self.order, ["dpi", "current", "compact"])


class TestLifecycleHardeningAndStartup(unittest.TestCase):
    def test_calibrate_no_profile_fails_early_before_building_session(self):
        import flow.__main__ as mod

        out = io.StringIO()
        with mock.patch.object(mod, "Session") as session, \
                mock.patch.object(mod, "_run_app") as run_app, \
                contextlib.redirect_stdout(out):
            code = mod.main(["--calibrate", "--no-profile"])
        self.assertEqual(code, 2)
        self.assertIn("--calibrate needs a profile", out.getvalue())
        session.assert_not_called()
        run_app.assert_not_called()

    def test_diag_is_closed_and_recovery_connection_cleared_on_exit_and_setup_error(self):
        import flow.diag
        import flow.profile
        import flow.ui_compact
        import flow.__main__ as mod

        with tempfile.TemporaryDirectory() as folder:
            prof_path = Path(folder) / "profile.json"
            prof_path.write_text('{"schema": 1, "welcomed": true}', encoding="utf-8")
            rec_path = Path(folder) / "recovery.json"
            rec_path.write_text('{"token": "t", "port": 1234}', encoding="utf-8")
            diag_inst = mock.Mock()
            diag_inst.path = Path(folder) / "diag.jsonl"

            with mock.patch.object(sys, "platform", "linux"), \
                    mock.patch.object(flow.profile, "DEFAULT_PATH", prof_path), \
                    mock.patch.object(flow.diag, "Diag", return_value=diag_inst), \
                    mock.patch.object(mod, "Session") as session, \
                    mock.patch.object(flow.ui_compact, "CompactPill",
                                      side_effect=RuntimeError("ui boom")), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(RuntimeError):
                    mod.main(["--lite", "--no-speak", "--no-lexicon"])
            session.return_value.close.assert_called_once()
            diag_inst.close.assert_called_once()
            self.assertFalse(rec_path.exists())

    def test_relaunch_watch_cancels_prior_timer_on_design_switch_and_skips_missing_file(self):
        import flow.diag
        import flow.profile
        import flow.ui
        import flow.ui_compact
        import flow.__main__ as mod

        first = mock.Mock(switch_to="current")
        second = mock.Mock(switch_to=None)
        first.after.side_effect = ["t1", "t2"]
        second.after.side_effect = ["t3", "t4"]
        fake_launch = mock.Mock()
        fake_launch.request_path = Path(tempfile.gettempdir()) / "nonexistent-flow-reopen-file"
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(flow.diag, "Diag"), \
                mock.patch.object(mod, "Session"), \
                mock.patch.object(flow.ui_compact, "CompactPill", return_value=first), \
                mock.patch.object(flow.ui, "Pill", return_value=second), \
                contextlib.redirect_stdout(io.StringIO()):
            code = mod._run_app(
                mod.argparse.Namespace(
                    lexicon=None, no_lexicon=True, no_dev_vocab=False, device=None,
                    no_hotkeys=True, no_chord=True, no_paste=True, arm=False,
                    calibrate=False, no_profile=True, converse=False, cwd=None,
                    no_speak=True, voice=None, cli=None, home=False, no_warm=True,
                    cli_model=None, cli_effort=None, cli_timeout=None, lite=True,
                    design=None,
                ),
                desktop_launch=fake_launch,
            )
        self.assertEqual(code, 0)
        first.after_cancel.assert_called()
        second.after_cancel.assert_called()
        # Invoke the scheduled watch callback once; missing request_path skips requested().
        watch_cb = next(c.args[1] for c in first.after.call_args_list if c.args[0] == 750)
        watch_cb()
        fake_launch.requested.assert_not_called()

    def test_heavy_imports_and_metadata_version_are_deferred_for_fast_paths(self):
        import subprocess

        root = Path(__file__).resolve().parent.parent
        probe = (
            "import sys\n"
            "import flow.__main__ as m\n"
            "assert 'flow.session' not in sys.modules\n"
            "assert 'numpy' not in sys.modules\n"
            "assert 'sounddevice' not in sys.modules\n"
            "assert 'importlib.metadata' not in sys.modules\n"
            "try:\n"
            "    m.main(['--help'])\n"
            "except SystemExit:\n"
            "    pass\n"
            "assert 'flow.session' not in sys.modules\n"
            "assert 'numpy' not in sys.modules\n"
            "assert 'importlib.metadata' not in sys.modules\n"
        )
        res = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=root, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_gpu_backend_runs_after_pill_and_refine_available_scans_once(self):
        import flow.diag
        import flow.parakeet
        import flow.refine
        import flow.ui_compact
        import flow.__main__ as mod

        order: list[str] = []

        def fake_gpu_backend():
            order.append("gpu_backend")
            return ("", "")

        def fake_pill(*_a, **_kw):
            order.append("pill")
            inst = mock.Mock(switch_to=None)
            return inst

        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flow.diag, "Diag"), \
                mock.patch.object(mod, "Session"), \
                mock.patch.object(mod, "available", return_value=[]) as avail, \
                mock.patch.object(flow.refine, "available", return_value=[]) as refine_avail, \
                mock.patch.object(flow.parakeet, "gpu_backend", side_effect=fake_gpu_backend), \
                mock.patch.object(flow.ui_compact, "CompactPill", side_effect=fake_pill), \
                contextlib.redirect_stdout(io.StringIO()):
            with tempfile.TemporaryDirectory() as folder:
                prof = Path(folder) / "profile.json"
                prof.write_text('{"schema": 1, "welcomed": true, "acp": true}', encoding="utf-8")
                with mock.patch("flow.profile.DEFAULT_PATH", prof):
                    code = mod.main(["--lite", "--no-speak", "--no-lexicon", "--no-warm"])
        self.assertEqual(code, 0)
        self.assertEqual(order, ["pill", "gpu_backend"])
        self.assertEqual(avail.call_count, 1)
        self.assertEqual(refine_avail.call_count, 0)

    def test_no_warm_skips_stage_build(self):
        import flow.parakeet
        import flow.profile
        import flow.ui_compact
        import flow.__main__ as mod

        with tempfile.TemporaryDirectory() as folder:
            prof = Path(folder) / "profile.json"
            prof.write_text('{"schema": 1, "welcomed": true}', encoding="utf-8")
            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(flow.profile, "DEFAULT_PATH", prof), \
                    mock.patch.object(mod, "Session"), \
                    mock.patch.object(flow.parakeet, "qualified_builds", return_value=("v2-int8", "int8")), \
                    mock.patch("flow.home.Home.stage_build") as stage, \
                    mock.patch.object(flow.ui_compact, "CompactPill"), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = mod.main(["--lite", "--no-speak", "--no-lexicon", "--no-warm"])
        self.assertEqual(code, 0)
        stage.assert_not_called()

    def test_fresh_launch_sets_default_build_and_stages_before_mainloop(self):
        import flow.parakeet
        import flow.profile
        import flow.ui_compact
        import flow.__main__ as mod

        observed: list[str] = []

        with tempfile.TemporaryDirectory() as folder:
            prof = Path(folder) / "profile.json"
            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(flow.profile, "DEFAULT_PATH", prof), \
                    mock.patch.object(mod, "Session") as session, \
                    mock.patch.object(flow.parakeet, "qualified_builds",
                                      return_value=("v2-int8", "int8")), \
                    mock.patch("flow.home.Home.stage_build") as stage, \
                    mock.patch.object(flow.ui_compact, "CompactPill") as pill, \
                    contextlib.redirect_stdout(io.StringIO()):
                pill.return_value.switch_to = None
                pill.return_value.mainloop.side_effect = (
                    lambda: observed.append(session.return_value.home.default_build)
                )
                code = mod.main(["--lite", "--no-speak", "--no-lexicon"])
        self.assertEqual(code, 0)
        self.assertEqual(observed, ["v2-int8"])
        stage.assert_called_once_with("v2-int8")

    def test_profile_warm_false_skips_stage_build_and_warm(self):
        import flow.parakeet
        import flow.profile
        import flow.ui_compact
        import flow.__main__ as mod

        with tempfile.TemporaryDirectory() as folder:
            prof = Path(folder) / "profile.json"
            prof.write_text('{"schema": 1, "welcomed": true, "warm": false}', encoding="utf-8")
            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(flow.profile, "DEFAULT_PATH", prof), \
                    mock.patch.object(mod, "Session") as session, \
                    mock.patch.object(flow.parakeet, "qualified_builds", return_value=("v2-int8", "int8")), \
                    mock.patch.object(flow.parakeet, "model_present", return_value=True), \
                    mock.patch("flow.home.Home.stage_build") as stage, \
                    mock.patch.object(flow.ui_compact, "CompactPill"), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = mod.main(["--lite", "--no-speak", "--no-lexicon"])
        self.assertEqual(code, 0)
        stage.assert_not_called()
        session.return_value.warm.assert_not_called()

    def test_mainloop_does_not_block_on_gpu_backend(self):
        import threading
        import flow.parakeet
        import flow.profile
        import flow.ui_compact
        import flow.__main__ as mod

        entered_mainloop = threading.Event()
        gpu_entered = threading.Event()
        observed: list[str] = []

        def slow_gpu_backend():
            gpu_entered.set()
            self.assertTrue(entered_mainloop.wait(2.0), "mainloop blocked on gpu_backend")
            return ("", "")

        with tempfile.TemporaryDirectory() as folder:
            prof = Path(folder) / "profile.json"
            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(flow.profile, "DEFAULT_PATH", prof), \
                    mock.patch.object(mod, "Session") as session, \
                    mock.patch.object(flow.parakeet, "gpu_backend", side_effect=slow_gpu_backend), \
                    mock.patch.object(flow.parakeet, "qualified_builds", return_value=("v2-int8", "int8")), \
                    mock.patch("flow.home.Home.stage_build"), \
                    mock.patch.object(flow.ui_compact, "CompactPill") as pill, \
                    contextlib.redirect_stdout(io.StringIO()):
                pill.return_value.switch_to = None
                pill.return_value.mainloop.side_effect = lambda: (
                    observed.append(session.return_value.home.default_build),
                    entered_mainloop.set(),
                )
                code = mod.main(["--lite", "--no-speak", "--no-lexicon"])
        self.assertEqual(code, 0)
        self.assertTrue(gpu_entered.is_set())
        self.assertEqual(observed, ["v2-int8"])

    def test_setup_failure_before_try_still_closes_diag_and_flushes_history(self):
        import flow.diag
        import flow.history
        import flow.profile
        import flow.__main__ as mod

        with tempfile.TemporaryDirectory() as folder:
            prof = Path(folder) / "profile.json"
            prof.write_text('{"schema": 1, "welcomed": true}', encoding="utf-8")
            with mock.patch.object(sys, "platform", "linux"), \
                    mock.patch.object(flow.profile, "DEFAULT_PATH", prof), \
                    mock.patch.object(flow.diag, "Diag") as diag_cls, \
                    mock.patch.object(flow.history, "History") as hist_cls, \
                    mock.patch.object(flow.profile, "resolve_workspace", side_effect=RuntimeError("boom")), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(RuntimeError):
                    mod.main(["--lite", "--no-speak", "--no-lexicon"])
        diag_cls.return_value.close.assert_called_once_with()
        hist_cls.return_value.flush.assert_called_once_with()

    def test_mouse_dictate_toggle_with_keyboard_ask_chord_starts_ask_hook_standalone(self):
        import flow.__main__ as mod
        from flow.buttons import ButtonHold
        from test_recorder import _mock_win32_modules

        with _mock_win32_modules() as (hotkey, _inject, _dlls):
            hotkeys = hotkey.Hotkeys(hotkey.DEFAULT_BINDINGS)
            profile = mock.Mock(chord="mouse4", gesture="toggle", ask_chord="ctrl+alt+win")
            start_calls = []

            def fake_start(chord_self, _timeout=2.0):
                start_calls.append(chord_self)
                chord_self.installed = True
                return True

            out = io.StringIO()
            with mock.patch.object(hotkey.Chord, "start", fake_start), \
                    contextlib.redirect_stdout(out):
                talk = mod._chord(profile, hotkeys, hotkey.Chord, hotkey.parse_chord,
                                  hotkey._echo, hotkey.CHORD_IGNORED_LINE,
                                  hotkey.CHORD_UNAVAILABLE, "ctrl+win")
                ask = mod._ask_chord(profile, hotkeys, hotkey.Chord, hotkey.parse_chord,
                                     hotkey._echo, "ctrl+alt+win")
        self.assertIsInstance(talk, ButtonHold)
        self.assertEqual(talk.gesture, "toggle")
        self.assertEqual(talk.riders, [])
        self.assertIsInstance(ask, hotkey.Chord)
        self.assertTrue(ask.installed)
        self.assertEqual(start_calls, [ask])
        self.assertIn("chord   toggle", out.getvalue())
        self.assertIn("chord   ask", out.getvalue())

    @unittest.skipUnless(sys.platform != "win32", "POSIX single-instance parity")
    def test_linux_uses_posix_single_instance_guard_and_survives_oserror(self):
        import flow.desktop_launch
        import flow.__main__ as mod

        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flow.desktop_launch, "PosixDesktopLaunch",
                                  side_effect=OSError("read-only home")) as guard, \
                mock.patch.object(mod, "_run_app", return_value=0) as run_app:
            self.assertEqual(mod.main(["--lite"]), 0)
        guard.assert_called_once()
        run_app.assert_called_once()
