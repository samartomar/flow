"""The Mac body: what the pill, Home's window and the type do on macOS (2026-12-06).

Each of these was found by running Flow on a Mac (macOS 27.2, Tk 9.0.4) rather than
reasoned about, and each test pins the decision rather than the machine: the platform
is patched where the code reads it, so the suite says the same thing on Windows, on a
Mac and in CI. The one test that needs the real frameworks (CoreText) is skipped
anywhere else.
"""

import os
import signal
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import paint  # noqa: E402
from flow import ui_compact as uc  # noqa: E402
from flow.home import api, window  # noqa: E402
from flow.ui import _FONT_DIR, _FONT_FILES  # noqa: E402

from test_ui_compact import pill  # noqa: E402


class TestTheStripIsSizedByWhatDrawsIt(unittest.TestCase):
    """`_text_width` on a painter with no `measure` — the plain Tk canvas a Mac and
    Lite draw on — asks Tk, not a nominal advance that came up short of the sentence."""

    def test_a_canvas_without_measure_is_measured_by_tk(self):
        p = pill()
        p.paint = object()  # a painter with no `measure`
        font = mock.Mock()
        font.measure.return_value = 431
        with mock.patch.object(uc.tkfont, "Font", return_value=font) as made, \
                mock.patch.object(uc.sys, "platform", "darwin"):
            self.assertEqual(p._text_width("skipping codex", ("IBM Plex Mono", -10)), 431)
        made.assert_called_once_with(font=("IBM Plex Mono", -10))

    def test_windows_lite_keeps_the_nominal_width(self):
        # Mac-only on purpose (review 2026-12-06): Windows Lite's strips are unchanged.
        p = pill()
        p.paint = object()
        with mock.patch.object(uc.tkfont, "Font") as made, \
                mock.patch.object(uc.sys, "platform", "win32"):
            self.assertEqual(p._text_width("abcd", ("X", -10)), int(4 * 10 * 0.55))
        made.assert_not_called()

    def test_no_interpreter_still_gets_the_nominal_number(self):
        p = pill()
        p.paint = object()
        with mock.patch.object(uc.tkfont, "Font", side_effect=RuntimeError("no root")):
            self.assertEqual(p._text_width("abcd", ("X", -10)), int(4 * 10 * 0.55))

    def test_a_painter_that_measures_is_still_asked_first(self):
        p = pill()
        p.paint = mock.Mock()
        p.paint.measure.return_value = (77, 12)
        with mock.patch.object(uc.tkfont, "Font") as made:
            self.assertEqual(p._text_width("x", ("X", -10)), 77)
        made.assert_not_called()


class TestTheMacAppHooks(unittest.TestCase):
    """No tray on a Mac: the Dock icon is Show and Command-Q is the real Quit."""

    def test_on_a_mac_quit_and_reopen_are_registered(self):
        p = pill()
        p.createcommand = mock.Mock()
        with mock.patch.object(uc.sys, "platform", "darwin"):
            p._mac_app_hooks()
        names = {c.args[0]: c.args[1] for c in p.createcommand.call_args_list}
        self.assertEqual(names["::tk::mac::Quit"], p.quit_app)
        self.assertEqual(names["::tk::mac::ReopenApplication"], p._reopen)

    def test_elsewhere_nothing_is_registered(self):
        p = pill()
        p.createcommand = mock.Mock()
        with mock.patch.object(uc.sys, "platform", "win32"):
            p._mac_app_hooks()
        p.createcommand.assert_not_called()

    def test_reopen_brings_a_hidden_pill_back(self):
        p = pill(_hidden=True)
        p.show_from_tray = mock.Mock()
        p._reopen()
        p.show_from_tray.assert_called_once_with()


class TestTheLaunchGivesTheFrontBack(unittest.TestCase):
    """Aqua activates a new Tk app as it starts; the pill hands the front back once,
    then keeps the last app in front that was not Flow."""

    def build(self, before):
        p = pill(_alive=True, mac_last_front=before)
        p.after = mock.Mock()
        return p

    def test_the_launching_app_gets_the_front_back(self):
        p = self.build(before=4242)
        with mock.patch.object(uc, "mac_front_pid", return_value=uc.os.getpid()), \
                mock.patch.object(uc, "mac_activate") as activate:
            p._mac_give_back()
        activate.assert_called_once_with(4242)

    def test_only_once(self):
        p = self.build(before=4242)
        with mock.patch.object(uc, "mac_front_pid", return_value=uc.os.getpid()), \
                mock.patch.object(uc, "mac_activate") as activate:
            p._mac_give_back()
            p._mac_give_back()
        self.assertEqual(activate.call_count, 1)

    def test_the_last_other_app_is_remembered(self):
        p = self.build(before=0)
        with mock.patch.object(uc, "mac_front_pid", return_value=777), \
                mock.patch.object(uc, "mac_activate") as activate:
            p._mac_give_back()
        activate.assert_not_called()
        self.assertEqual(p.mac_last_front, 777)

    def test_a_closed_pill_stops_polling(self):
        p = self.build(before=1)
        p._alive = False
        p._mac_give_back()
        p.after.assert_not_called()


class TestThePasteKeysAreThePlatforms(unittest.TestCase):
    def test_the_copied_line_names_the_keys_of_this_machine(self):
        keys = "⌘V" if sys.platform == "darwin" else "Ctrl+V"
        self.assertEqual(uc.PASTE_KEYS, keys)
        self.assertIn(keys, uc.COPIED_TEXT)
        self.assertIn(keys, uc.COPIED_ENTER_TEXT)


@unittest.skipUnless(sys.platform == "darwin", "CoreText is a Mac framework")
class TestTheBundledFacesReachCoreText(unittest.TestCase):
    """Measured: with nothing registered Tk drew every Flow string in San Francisco."""

    def test_the_bundled_files_register_and_tk_resolves_them(self):
        # `flow.ui_compact`'s import has already registered them, which is the path
        # the product takes: every bundled file is known to this process, and asking
        # again adds nothing.
        paths = [str(_FONT_DIR / n) for n in _FONT_FILES]
        self.assertTrue(set(paths) <= paint._font_files)
        self.assertEqual(paint.load_fonts(paths), 0)
        import tkinter as tk
        import tkinter.font as tkfont

        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        try:
            for family in ("IBM Plex Sans", "IBM Plex Mono"):
                self.assertEqual(tkfont.Font(root, font=(family, -12)).actual("family"),
                                 family)
        finally:
            root.destroy()

    def test_a_missing_file_is_skipped(self):
        with mock.patch.object(paint, "_font_files", set()):
            self.assertEqual(paint.load_fonts(["/nonexistent/Font.ttf"]), 0)


class TestHomeOnAMac(unittest.TestCase):
    """Without a caption search a second Open Flow opened a second window, and a quit
    left the browser showing a Flow that had gone. The Mac finds the browser instead."""

    def setUp(self):
        patch = mock.patch.object(window, "_launched", {"/home/x/.flow/home-chrome"})
        patch.start()
        self.addCleanup(patch.stop)

    def test_focus_activates_the_browser_flow_started(self):
        with mock.patch.object(window.sys, "platform", "darwin"), \
                mock.patch.object(window, "_mac_browser_pids", return_value=[311]), \
                mock.patch.object(window, "_mac_activate", return_value=True) as act:
            self.assertTrue(window.focus("Flow Home (abc)"))
        act.assert_called_once_with(311)

    def test_focus_with_no_browser_running_reopens(self):
        with mock.patch.object(window.sys, "platform", "darwin"), \
                mock.patch.object(window, "_mac_browser_pids", return_value=[]):
            self.assertFalse(window.focus("Flow Home (abc)"))

    def test_close_all_terminates_it_and_forgets(self):
        with mock.patch.object(window.sys, "platform", "darwin"), \
                mock.patch.object(window, "_mac_browser_pids", return_value=[311]), \
                mock.patch.object(window.os, "kill") as kill:
            self.assertEqual(window.close_all("Flow Home (abc)"), 1)
        kill.assert_called_once_with(311, signal.SIGTERM)
        self.assertEqual(window._launched, set())

    def test_the_pid_is_looked_up_by_the_profile_flag(self):
        done = mock.Mock(stdout="311\n")
        with mock.patch.object(window.subprocess, "run", return_value=done) as run:
            self.assertEqual(window._mac_browser_pids(), [311])
        argv = run.call_args.args[0]
        # `--` first, or pgrep reads the flag as one of its own options (measured).
        self.assertEqual(argv[:2], ["/usr/bin/pgrep", "-o"])
        if hasattr(os, "getuid"):
            self.assertIn("-u", argv)
            self.assertEqual(argv[argv.index("-u") + 1], str(os.getuid()))
        self.assertEqual(argv[-3:], ["-f", "--", r"--user-data-dir=/home/x/\.flow/home-chrome"])

    def test_the_notice_names_chrome_first_on_a_mac(self):
        if sys.platform == "darwin":
            self.assertIn("Install Chrome or Edge", window.SHARED_NOTICE)
        else:
            self.assertIn("Install Edge or Chrome", window.SHARED_NOTICE)


class TestHomeSaysWhichMachine(unittest.TestCase):
    def test_here_is_the_machine(self):
        self.assertEqual(api.HERE, "this Mac" if sys.platform == "darwin" else "this PC")

    def test_a_voice_with_no_known_engine_joins_the_native_group(self):
        import flow.speak as speak

        with mock.patch.object(speak, "NATIVE", "say"):
            self.assertEqual(api._native_group(), "Mac voices")
        with mock.patch.object(speak, "NATIVE", "sapi"):
            self.assertEqual(api._native_group(), "Windows voices")


class TestTheMacKeysHelperAnswersForTheKeys(unittest.TestCase):
    """`flow.keys_mac`'s helper knows which modifiers are down; Paste last and the
    rewrite wait on it, as they wait on `GetAsyncKeyState` on Windows."""

    def test_on_a_mac_the_helper_is_asked(self):
        from types import SimpleNamespace as NS

        from flow import ui

        keys = NS(helper=NS(held_now=lambda: True))
        with mock.patch.object(ui.sys, "platform", "darwin"):
            self.assertTrue(ui.modifiers_held(keys))
            self.assertFalse(ui.modifiers_held(None))  # no chord: nothing to wait on

    def test_home_judges_a_typed_chord_with_the_macs_rules(self):
        with mock.patch.object(api.sys, "platform", "darwin"):
            parse = api._hotkey_module("parse_chord")
            self.assertIsNotNone(parse)
            # The shortcuts' parser is the shared one since Mac parity slice 2.
            from flow import shortcuts

            self.assertIs(api._hotkey_module("parse"), shortcuts.parse)
        self.assertIsNotNone(parse("ctrl+cmd")[0])
        self.assertIsNone(parse("fn+ctrl")[0])


if __name__ == "__main__":
    unittest.main()


class TestThePillIsCutToItsShape(unittest.TestCase):
    """Reported from a Mac (2026-12-06): a dark square box around the capsule. Tk on
    Aqua paints every pixel, so the window is cut to the pieces `_draw` draws."""

    def shape(self, **attrs):
        p = pill()
        p._shell_w, p._shell_h = attrs.pop("size")
        p._capsule_off = attrs.pop("band", 0)
        p._panel_open = attrs.pop("panel", False)
        p._notice = attrs.pop("notice", 0)
        return p._mac_pieces()

    def test_at_rest_it_is_the_three_primary_capsules(self):
        self.assertEqual(self.shape(size=(uc.PILL_W, uc.PILL_H)), [
            (0, 0, 44, 34, 17, "all"),
            (50, 0, 68, 34, 17, "all"),
            (124, 0, 68, 34, 17, "all"),
        ])

    def test_a_notice_adds_its_strip_above_the_capsule(self):
        got = self.shape(size=(300, uc.PILL_H + uc.NOTICE_H),
                         band=uc.NOTICE_H, notice=5)
        self.assertEqual([piece[:4] for piece in got[:3]], [
            (54, uc.NOTICE_H, 44, uc.PILL_H),
            (104, uc.NOTICE_H, 68, uc.PILL_H),
            (178, uc.NOTICE_H, 68, uc.PILL_H),
        ])
        self.assertEqual(got[3], (0, 0, 300, uc.NOTICE_H, uc.NOTICE_H / 2,
                                  "all"))

    def test_the_panel_is_a_band_above_primary_capsules(self):
        got = self.shape(size=(uc.PANEL_W, 200 + uc.PILL_H), band=200, panel=True)
        self.assertEqual(got, [
            (0, 0, uc.PANEL_W, 200, 18, "top"),
            (104, 200, 44, 34, 17, "all"),
            (154, 200, 68, 34, 17, "all"),
            (228, 200, 68, 34, 17, "all"),
        ])

    def test_off_a_mac_nothing_is_cut(self):
        p = pill()
        with mock.patch.object(uc.sys, "platform", "win32"), \
                mock.patch.object(uc, "mac_shape") as cut:
            p._mac_reshape()
        cut.assert_not_called()


class TestTheShapeCanBeSwitchedOff(unittest.TestCase):
    """Phase 0 of docs/mac-app-plan.md: the same pill with and without the cut."""

    def reshape(self, env):
        p = pill()
        p.__dict__["tk"] = object()
        p._shell_w, p._shell_h, p._capsule_off = uc.PILL_W, uc.PILL_H, 0
        p._panel_open, p._notice = False, 0
        with mock.patch.object(uc.sys, "platform", "darwin"), \
                mock.patch.dict(uc.os.environ, env, clear=False), \
                mock.patch.object(uc, "mac_shape") as cut:
            if not env:
                uc.os.environ.pop(uc.MAC_NO_SHAPE_ENV, None)
            p._mac_reshape()
        return cut

    def test_by_default_the_window_is_cut(self):
        self.reshape({}).assert_called_once()

    def test_the_switch_leaves_it_uncut(self):
        self.reshape({uc.MAC_NO_SHAPE_ENV: "1"}).assert_not_called()

    def test_any_other_value_still_cuts(self):
        self.reshape({uc.MAC_NO_SHAPE_ENV: "0"}).assert_called_once()


class TheCutWindowStillTakesPresses(unittest.TestCase):
    """Without the cut a press arrived, with it none did (decisions.md 2026-12-08)."""

    def test_the_window_is_told_to_take_mouse_events(self):
        from flow import ui
        source = Path(ui.__file__).read_text(encoding="utf-8")
        body = source[source.index("def mac_shape"):source.index("def mac_activate")]
        self.assertIn('sel(b"setIgnoresMouseEvents:"), False)', body)


class TestAPressOnTheMacPillIsTraced(unittest.TestCase):
    """A hold that starts nothing must say whether the press arrived (Phase 0)."""

    def press_and_release(self, platform):
        p = pill()
        p.trace = mock.Mock()
        p._notice = 0
        p._panel_open = False
        with mock.patch.object(uc.sys, "platform", platform), \
                mock.patch.dict(uc.os.environ, {uc.MAC_NO_SHAPE_ENV: "1"}), \
                mock.patch.object(p, "_talk_end"), mock.patch.object(p, "_tap"):
            p._on_press(mock.Mock(x=10, y=10, x_root=500, y_root=800))
            p._on_release(mock.Mock())
        return [c for c in p.trace.call_args_list if c.args[:1] == ("pill",)]

    def test_on_a_mac_each_press_and_release_is_a_row(self):
        rows = self.press_and_release("darwin")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].kwargs, {"effect": "press", "shaped": False})
        self.assertEqual(rows[1].kwargs["effect"], "release")
        self.assertFalse(rows[1].kwargs["talking"])
        self.assertFalse(rows[1].kwargs["moved"])
        self.assertIsInstance(rows[1].kwargs["ms"], int)

    def test_off_a_mac_nothing_is_written(self):
        self.assertEqual(self.press_and_release("win32"), [])

    def test_every_field_is_on_the_allow_list(self):
        from flow import diag
        for name in ("effect", "shaped", "ms", "talking", "moved"):
            self.assertIn(name, diag.FIELDS)


class TestTheMenuOpensAboveThePill(unittest.TestCase):
    """At the pointer the menu hung into the Dock and scrolled (2026-12-06)."""

    def test_its_bottom_sits_above_the_capsule(self):
        p = pill()
        p._menu = mock.Mock()
        p._menu.winfo_reqheight.return_value = 300
        p._capsule_y = 850
        p.work = (0, 45, 1512, 903)
        self.assertEqual(p._mac_menu_origin(700), (700, 850 - 300 - 12))

    def test_and_never_above_the_work_area(self):
        p = pill()
        p._menu = mock.Mock()
        p._menu.winfo_reqheight.return_value = 2000
        p._capsule_y = 850
        p.work = (0, 45, 1512, 903)
        self.assertEqual(p._mac_menu_origin(10)[1], 45)


class TestAMicMacOSWithholdsIsNamed(unittest.TestCase):
    """The pill said "listening" and heard silence because the host app had no mic."""

    def test_a_refusal_names_the_app_and_the_setting(self):
        from flow.audio import mac_mic_line

        line = mac_mic_line("denied", "Claude")
        self.assertIn("Claude", line)
        self.assertIn("Privacy & Security > Microphone", line)
        self.assertEqual(mac_mic_line("authorized", "Claude"), "")
        self.assertIn("Allow", mac_mic_line("undetermined", ""))

    def test_the_host_is_the_outermost_app_bundle(self):
        from flow.audio import mac_host_app

        tree = {
            50: (40, "/Users/x/.venv/bin/python"),
            40: (30, "/bin/zsh"),
            30: (1, "/Applications/Claude.app/Contents/Frameworks/Claude Helper.app/"
                    "Contents/MacOS/Claude Helper"),
        }
        self.assertEqual(mac_host_app(50, ps=lambda p: tree[p]), "Claude")
        self.assertEqual(mac_host_app(40, ps=lambda p: {40: (1, "/bin/zsh")}[p]), "")

    def test_the_pill_says_blocked_rather_than_check_the_microphone(self):
        with mock.patch.object(uc.sys, "platform", "darwin"), \
                mock.patch("flow.audio.mac_mic_permission", return_value="denied"):
            self.assertEqual(uc._heard_nothing(), uc.MIC_BLOCKED)
        with mock.patch.object(uc.sys, "platform", "win32"):
            self.assertEqual(uc._heard_nothing(), uc.HEARD_NOTHING)

    def test_the_question_is_asked_off_the_ui_thread(self):
        from flow.audio import mac_ask_for_mic

        opened = []
        mac_ask_for_mic(open_stream=lambda: opened.append(1)).join(2)
        self.assertEqual(opened, [1])


class TestTheBlockedStripGoesToTheSwitch(unittest.TestCase):
    def test_a_click_on_it_opens_the_microphone_pane(self):
        p = pill()
        p._notice = uc.ERROR_FRAMES
        p._notice_text = uc.MIC_BLOCKED
        p._shell_h = uc.PILL_H + uc.NOTICE_H
        p._capsule_off = uc.NOTICE_H
        with mock.patch.object(uc, "_open_mac_mic_settings") as opened:
            p._on_press(mock.Mock(x=0, y=p.dev(uc.NOTICE_H - 1)))
        opened.assert_called_once_with()

    def test_mac_mouse_button_startup_preserves_toggle_gesture(self):
        from types import SimpleNamespace
        from flow import keys_mac
        from flow.buttons import ButtonHold

        profile = SimpleNamespace(chord="mouse4", ask_chord="", gesture="toggle",
                                  hotkeys={}, faults=())
        helper = mock.Mock()
        helper.start.return_value = "ready"
        helper.keys = "ready"
        helper.voiceover = False
        helper.ask.return_value = None
        lines = []
        hotkeys, _ = keys_mac.start(
            profile, lines.append,
            helper_factory=mock.Mock(return_value=helper),
            builder=lambda on_compile=None: Path("/bin/flow-keys"),
        )
        self.assertIsInstance(hotkeys.chord, ButtonHold)
        self.assertEqual(hotkeys.chord.gesture, "toggle")
        self.assertTrue(any("toggle" in line and "mouse4" in line for line in lines))
