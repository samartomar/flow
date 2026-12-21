"""Hiding Flow without losing it.

The need, in the owner's words: "there are times where i wanted to dictate but at the
same time i wanted to see but i don't want it to keep it on my screen". Parking the
window is the easy half and the dangerous one — a Flow with no window and no icon is a
process that cannot be reached, configured or quit except through Task Manager.

So the property under test is not "it hides". It is **that it refuses to hide unless
there is a way back**, and that the way back works.

No window is created and no icon is registered here. `flow.tray` is a thin ctypes wrapper
around `Shell_NotifyIconW`, verified against the real shell by hand; what these check is
the decision Flow makes around it.
"""

import importlib.util
import queue
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import flow.tray as tray
import flow.ui as ui
import flow.ui_compact as compact


#: Constructing a `Tray` needs `_WNDPROC`, which exists only on Windows — see
#: `flow/tray.py`, where the definition is guarded so the module can still be *imported*
#: anywhere. Nothing off Windows ever builds one: `ui.py` checks `tray.available()`
#: first and leaves `_tray` as None. So these skip rather than assert about an object
#: that platform is not allowed to have.
WINDOWS_ONLY = unittest.skipUnless(sys.platform == "win32",
                                   "Windows-only: Tray needs WINFUNCTYPE")


def pill(**kw):
    """A pill with just enough of one to hide and come back."""
    p = ui.Pill.__new__(ui.Pill)
    # `front` is a read-only property choosing bubble-or-card by mode, so the stand-in
    # goes on the thing it chooses rather than over the property itself.
    p.session = mock.Mock(mode=ui.DICTATE)
    p.bubble = mock.Mock()
    p.card = mock.Mock()
    # Real ints: hiding remembers where the window was, and `tk.Misc.__getattr__` turns
    # a missing one into a Tcl lookup rather than an AttributeError.
    p.x, p.y = 430, 608
    p._shell_h = ui.PILL_H
    p._home = None
    p._tray_events = queue.Queue()
    p._tray = None
    p._hidden = False
    p._flash = 0
    p._ptt_since = None
    p.park = mock.Mock()
    p.deiconify = mock.Mock()
    p.lift = mock.Mock()
    p._sync_shell = mock.Mock()
    p.quit_app = mock.Mock()
    for name, value in kw.items():
        setattr(p, name, value)
    return p


class TestHidingNeedsAWayBack(unittest.TestCase):
    def test_it_hides_once_the_icon_is_actually_there(self):
        p = pill()
        icon = mock.Mock(**{"start.return_value": True})
        with mock.patch.object(tray, "available", return_value=True), \
                mock.patch.object(tray, "Tray", return_value=icon), \
                mock.patch.object(ui, "park") as parked:
            self.assertTrue(p.hide_to_tray())
        self.assertTrue(p._hidden)
        parked.assert_called_once_with(p)

    def test_an_icon_that_would_not_register_leaves_the_window_alone(self):
        """The one that matters. `Shell_NotifyIcon` can fail — a shell that is still
        starting, a notification area that is full — and hiding anyway would strand the
        user with no window and nothing to click."""
        p = pill()
        icon = mock.Mock(**{"start.return_value": False})
        with mock.patch.object(tray, "available", return_value=True), \
                mock.patch.object(tray, "Tray", return_value=icon), \
                mock.patch.object(ui, "park") as parked:
            self.assertFalse(p.hide_to_tray())
        self.assertFalse(p._hidden)
        parked.assert_not_called()
        self.assertIn("would not take", p.front.note.call_args.args[0])

    def test_a_platform_with_no_notification_area_says_so(self):
        # macOS has a menu bar item and Linux has whatever the desktop offers; neither
        # is `Shell_NotifyIcon`, and pretending otherwise would hide a window for good.
        p = pill()
        with mock.patch.object(tray, "available", return_value=False), \
                mock.patch.object(ui, "park") as parked:
            self.assertFalse(p.hide_to_tray())
        self.assertFalse(p._hidden)
        parked.assert_not_called()

    def test_the_icon_is_built_once_and_reused(self):
        # Somebody who hides Flow once will hide it again, and a second `Shell_NotifyIcon`
        # for the same app is a second icon in the tray.
        p = pill()
        icon = mock.Mock(**{"start.return_value": True})
        with mock.patch.object(tray, "available", return_value=True), \
                mock.patch.object(tray, "Tray", return_value=icon) as made, \
                mock.patch.object(ui, "park"):
            p.hide_to_tray()
            p.show_from_tray()
            p.hide_to_tray()
        made.assert_called_once()


class TestComingBack(unittest.TestCase):
    def test_showing_puts_the_window_where_it_was(self):
        p = pill(_hidden=True)
        p.show_from_tray()
        self.assertFalse(p._hidden)
        p._sync_shell.assert_called_once()
        p.deiconify.assert_called_once()

    def test_showing_a_window_that_is_already_up_does_nothing(self):
        p = pill(_hidden=False)
        p.show_from_tray()
        p.deiconify.assert_not_called()

    def test_the_chord_brings_it_back_before_it_opens_the_microphone(self):
        """A hold that showed nothing would be an open microphone with no way to tell
        it was open — which is invariant 4 read from the other side."""
        p = pill(_hidden=True)
        p.session = mock.Mock()
        p.session.talk_start.side_effect = lambda *a, **k: None
        with mock.patch.object(ui.Pill, "show_from_tray",
                               autospec=True) as shown, \
                mock.patch.object(ui.Pill, "_pump_talk", autospec=True):
            try:
                ui.Pill._talk_start(p)
            except Exception:
                pass
        shown.assert_called_once()


class TestWhatTheIconSaysArrivesOnTheUIThread(unittest.TestCase):
    """`tray.Tray` runs its window procedure on a thread of its own and puts *strings*
    on a queue rather than calling back. That is the whole of the threading argument:
    Tk is touched from one place, `_frame`, and nothing in `flow/tray.py` touches it."""

    def test_a_show_click_shows(self):
        p = pill(_hidden=True)
        p._tray_events.put(tray.SHOW)
        p._drain_tray()
        self.assertFalse(p._hidden)

    def test_a_quit_click_quits(self):
        p = pill()
        p._tray_events.put(tray.QUIT)
        p._drain_tray()
        p.quit_app.assert_called_once()

    def test_an_empty_queue_is_the_ordinary_case_and_costs_nothing(self):
        p = pill()
        p._drain_tray()
        p.quit_app.assert_not_called()

    def test_everything_waiting_is_taken_in_one_pass(self):
        # The queue is drained, not sampled: a frame that took one event and left the
        # rest would answer a click a frame late for every click before it.
        p = pill(_hidden=True)
        for _ in range(3):
            p._tray_events.put(tray.SHOW)
        p._drain_tray()
        self.assertTrue(p._tray_events.empty())


class TestHealthAndToastsWithFakeWin32(unittest.TestCase):
    def icon(self):
        icon = tray.Tray.__new__(tray.Tray)
        icon.title = "Flow"
        icon.hwnd = 42
        icon._hicon = 0
        icon._current_icon = 77
        icon.health = "ready"
        icon.failure = None
        icon.events = queue.Queue()
        icon._notification_code = ""
        icon._notification_action = ""
        icon._toast_hwnd = 0
        return icon

    def test_all_five_health_states_have_words_and_modify_the_real_icon_record(self):
        for health, word in (("ready", "Ready"), ("listening", "Listening"),
                             ("working", "Working"), ("needs_you", "Needs you"),
                             ("stopped", "Stopped")):
            with self.subTest(health=health):
                icon = self.icon()
                shell = mock.Mock()
                with mock.patch.object(tray, "_shell", return_value=shell), \
                        mock.patch.object(icon, "_load_health_icon", return_value=0):
                    icon.set_health(health)
                self.assertEqual(icon.title, f"Flow: {word}")
                data = shell.Shell_NotifyIconW.call_args.args[1]._obj
                self.assertEqual(data.szTip, f"Flow: {word}")
                self.assertEqual(shell.Shell_NotifyIconW.call_args.args[0], tray._NIM_MODIFY)

    def test_a_blocked_microphone_names_the_cause_in_the_tooltip(self):
        icon = self.icon()
        shell = mock.Mock()
        failure = {"code": "mic_gone", "sentence": "The microphone is unavailable.",
                   "fix": {"label": "Open microphone settings",
                           "action": "choose_microphone"}}
        with mock.patch.object(tray, "_shell", return_value=shell), \
                mock.patch.object(icon, "_load_health_icon", return_value=0):
            icon.set_health("needs_you", failure)
        self.assertEqual(icon.title, "Flow: microphone blocked")
        data = shell.Shell_NotifyIconW.call_args.args[1]._obj
        self.assertEqual(data.szTip, "Flow: microphone blocked")

    def test_each_health_loads_its_drawn_waveform_for_the_os_theme_and_dpi(self):
        for health in ("ready", "listening", "working", "needs_you", "stopped"):
            for theme in ("light", "dark"):
                with self.subTest(health=health, theme=theme):
                    icon = self.icon()
                    icon.health = health
                    user32 = mock.Mock()
                    user32.GetSystemMetrics.return_value = 24
                    user32.CreateIconFromResourceEx.return_value = 0x1234
                    with mock.patch.object(tray, "_user32", return_value=user32), \
                            mock.patch.object(tray, "_windows_theme", return_value=theme), \
                            mock.patch.object(tray, "icon_resource", return_value=b"DIB") as resource:
                        handle = icon._load_health_icon()
                    self.assertEqual(handle, 0x1234)
                    resource.assert_called_once_with(health, theme, 24)
                    args = user32.CreateIconFromResourceEx.call_args.args
                    self.assertEqual(tray.ctypes.string_at(args[0], args[1]), b"DIB")
                    self.assertEqual(args[1:], (3, True, 0x00030000, 24, 24, 0))
                    user32.LoadImageW.assert_not_called()
                    self.assertEqual(icon._hicon, 0x1234)

    def test_the_developer_exporter_round_trips_runtime_icons_without_packaged_assets(self):
        from scripts import make_tray_icons

        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(make_tray_icons.main(["--output", directory]), 0)
            self.assertEqual(make_tray_icons.main(["--output", directory, "--check"]), 0)
            self.assertEqual(len(list(Path(directory).glob("*.ico"))), 10)

    def menu(self, icon, chosen=0):
        user32 = mock.Mock()
        user32.CreatePopupMenu.side_effect = (9, 10)
        user32.TrackPopupMenu.return_value = chosen
        with mock.patch.object(tray, "_user32", return_value=user32):
            icon._popup()
        return user32

    def labels(self, user32, menu=9):
        return [call.args[3] for call in user32.AppendMenuW.call_args_list
                if call.args[0] == menu and call.args[3] is not None]

    def test_the_ready_menu_is_complete_and_in_the_drawn_order(self):
        icon = self.icon()
        user32 = self.menu(icon)
        self.assertEqual(self.labels(user32), [
            "Ready", "Open Flow", "Open notes\tAlt+Shift+S",
            "Paste last\tAlt+Shift+Z", "Show the pill", "Microphone",
            "Hide the pill for an hour", "Settings", "Quit Flow",
        ])
        show = next(call for call in user32.AppendMenuW.call_args_list
                    if call.args[3] == "Show the pill")
        self.assertTrue(show.args[1] & tray._MF_CHECKED)

    def test_the_needs_you_menu_puts_its_cause_and_fix_first(self):
        icon = self.icon()
        icon.health = "needs_you"
        icon.failure = {
            "code": "mic_gone", "sentence": "Windows privacy settings block it.",
            "fix": {"label": "Open microphone settings", "action": "choose_microphone"},
        }
        user32 = self.menu(icon)
        self.assertEqual(self.labels(user32)[:4], [
            "Microphone blocked", "Windows privacy settings block it.",
            "Open microphone settings", "Open Flow",
        ])
        self.assertEqual(self.labels(user32)[4:], [
            "Open notes\tAlt+Shift+S", "Paste last\tAlt+Shift+Z", "Show the pill",
            "Microphone", "Hide the pill for an hour", "Settings", "Quit Flow",
        ])

    def test_a_stopped_menu_offers_the_two_decided_recovery_actions(self):
        icon = self.icon()
        icon.health = "stopped"
        icon.failure = {"code": "core_crashed", "sentence": "Dictation has stopped.",
                        "fix": {"label": "Restart dictation", "action": "restart_dictation"}}
        user32 = self.menu(icon)
        self.assertEqual(self.labels(user32), [
            "Dictation has stopped", "Restart dictation", "Report the crash…",
            "Open Flow", "Settings", "Quit Flow",
        ])

    def test_the_complete_menu_actions_reach_the_existing_ui_queue(self):
        expected = {
            tray._ID_OPEN_NOTES: tray.OPEN_NOTES,
            tray._ID_SETTINGS: tray.SETTINGS,
            tray._ID_MICROPHONE: tray.MICROPHONE,
            tray._ID_HIDE_HOUR: tray.HIDE_HOUR,
        }
        for command, event in expected.items():
            with self.subTest(event=event):
                icon = self.icon()
                self.menu(icon, command)
                self.assertEqual(icon.events.get_nowait(), event)

    def test_the_windows_action_queue_reaches_real_compact_pill_methods(self):
        p = compact.CompactPill.__new__(compact.CompactPill)
        icon = self.icon()
        p._tray = icon
        p._tray_events = icon.events
        p._hidden = False
        p._open_notes = mock.Mock()
        p._open_home = mock.Mock()
        p._hide_for_hour = mock.Mock()
        tray.bind(p)
        for event in (tray.OPEN_NOTES, tray.SETTINGS, tray.MICROPHONE, tray.HIDE_HOUR):
            p._tray_events.put(event)
            p._drain_tray()
        p._open_notes.assert_called_once_with()
        self.assertEqual(p._open_home.call_args_list, [mock.call("settings")] * 2)
        p._hide_for_hour.assert_called_once_with()

    def test_the_stopped_supervisor_opens_settings_from_the_new_menu(self):
        from flow import recovery

        path = Path(tray.__file__).resolve().parent.parent / "packaging" / "entrypoint.py"
        spec = importlib.util.spec_from_file_location("flow_test_entrypoint", path)
        entrypoint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entrypoint)
        icon = mock.Mock()
        icon.events = queue.Queue()
        icon.events.put(tray.SETTINGS)
        icon.events.put(tray.RESTART)
        icon.start.return_value = True
        server = mock.Mock()
        with mock.patch.object(entrypoint, "_connection",
                               return_value={"token": "secret", "port": 8765}), \
                mock.patch.object(recovery, "RecoveryServer", return_value=server), \
                mock.patch.object(tray, "Tray", return_value=icon), \
                mock.patch.object(tray, "available", return_value=True), \
                mock.patch.object(entrypoint.webbrowser, "open") as opened:
            self.assertIsNone(entrypoint._recover(2))
        self.assertIn("page=settings", opened.call_args.args[0])

    def stopped_toast(self, action):
        icon = self.icon()
        user32 = mock.Mock()
        user32.CreateWindowExW.side_effect = (100, 101, 102, 103, 104, 105)
        user32.GetDpiForWindow.return_value = 96

        def workarea(_action, _param, rect, _flags):
            rect._obj.right = 1440
            rect._obj.bottom = 900

        user32.SystemParametersInfoW.side_effect = workarea
        failure = {"code": "core_crashed", "sentence": "Dictation has stopped.",
                   "draft": "private dictated words",
                   "fix": {"label": "Restart dictation", "action": "restart_dictation"}}
        gdi32 = mock.Mock()
        with mock.patch.object(tray, "_user32", return_value=user32), \
                mock.patch.object(tray, "_gdi32", return_value=gdi32):
            icon.notify(failure)
            self.assertEqual(user32.PostMessageW.call_args.args[1], tray._WM_TOAST_SHOW)
            icon._on_message(icon.hwnd, tray._WM_TOAST_SHOW, 0, 0)
            gdi32.GetStockObject.assert_called_once_with(tray._DEFAULT_GUI_FONT)
            texts = [call.args[2] for call in user32.CreateWindowExW.call_args_list]
            self.assertIn("Dictation has stopped", texts)
            self.assertIn("Holding your shortcut does nothing until it restarts.", texts)
            self.assertIn("Report the crash…", texts)
            self.assertIn("Restart dictation", texts)
            self.assertNotIn("private dictated words", " ".join(texts))
            icon._on_message(100, tray._WM_COMMAND, action, 0)
        return icon, user32

    def test_a_toast_callback_error_cannot_escape_into_windows(self):
        icon = self.icon()
        with mock.patch.object(icon, "_create_stopped_toast",
                               side_effect=OSError("no window")):
            self.assertEqual(icon._on_message(icon.hwnd, tray._WM_TOAST_SHOW, 0, 0), 0)

    def test_stopped_toast_report_and_restart_are_independent_actions(self):
        for command, expected in ((tray._ID_TOAST_REPORT, tray.REPORT),
                                  (tray._ID_TOAST_RESTART, tray.RESTART)):
            with self.subTest(expected=expected):
                icon, _user32 = self.stopped_toast(command)
                self.assertEqual(icon.events.get_nowait(), expected)
                self.assertTrue(icon.events.empty())

    def test_stopped_toast_is_once_per_cause_and_withdraws_when_fixed(self):
        from flow.notifications import Notifications

        icon = self.icon()
        user32 = mock.Mock()
        failure = {"code": "core_crashed", "sentence": "Dictation has stopped.",
                   "fix": {"label": "Restart dictation", "action": "restart_dictation"}}
        notifications = Notifications(icon)
        with mock.patch.object(tray, "_user32", return_value=user32):
            notifications.sync({"failures": [failure]})
            notifications.sync({"failures": [failure]})
            shows = [call for call in user32.PostMessageW.call_args_list
                     if call.args[1] == tray._WM_TOAST_SHOW]
            self.assertEqual(len(shows), 1)
            notifications.sync({"failures": []})
            self.assertEqual(user32.PostMessageW.call_args.args[1], tray._WM_TOAST_HIDE)
        self.assertEqual(icon._notification_code, "")
        self.assertEqual(icon._notification_action, "")

    def test_a_toast_contains_only_the_failure_and_is_withdrawn_by_cause(self):
        icon = self.icon()
        icon.health = "needs_you"
        shell = mock.Mock()
        failure = {"code": "permission_off", "sentence": "Permission is off.",
                   "fix": {"label": "Open settings", "action": "open_permissions"}}
        with mock.patch.object(tray, "_shell", return_value=shell):
            icon.notify(failure)
            data = shell.Shell_NotifyIconW.call_args.args[1]._obj
            self.assertEqual(data.szInfo, "Permission is off.")
            self.assertEqual(data.szInfoTitle, "Flow: Needs you")
            self.assertEqual(data.hIcon, 77)
            self.assertEqual(icon._notification_action, "open_permissions")
            icon.withdraw("permission_off")
        self.assertEqual(icon._notification_action, "")


class TestTheModule(unittest.TestCase):
    def test_it_is_windows_only_and_says_so(self):
        for platform, expected in (("win32", True), ("darwin", False), ("linux", False)):
            with self.subTest(platform=platform):
                with mock.patch.object(sys, "platform", platform):
                    self.assertIs(tray.available(), expected)

    def test_it_imports_on_a_platform_that_has_no_win32_at_all(self):
        """The macOS CI leg's whole failure, in one assertion.

        `ui.py` imports this module unconditionally, so a module that cannot be
        *imported* off Windows does not cost a tray icon — it costs every test that
        touches `flow.ui`. That was 208 errors on 2026-09-01 from one line:
        `_WNDPROC = ctypes.WINFUNCTYPE(...)` evaluated at module scope, where
        `WINFUNCTYPE` exists only on Windows.

        Re-imported under a patched `sys.platform` rather than asserted about the source,
        because the property is "this file runs top to bottom on a Mac" and only running
        it top to bottom can say so. The module is restored afterwards: every other test
        in this file holds a reference to the one that was already imported.
        """
        import importlib

        original = sys.modules["flow.tray"]
        try:
            with mock.patch.object(sys, "platform", "darwin"):
                del sys.modules["flow.tray"]
                fresh = importlib.import_module("flow.tray")
                # Imported, and honest about what it can do there.
                self.assertFalse(fresh.available())
                # The Windows-only names are absent rather than present-and-wrong. A
                # `getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)` fallback would pass
                # an import check and hand the next caller a callback type with the
                # wrong calling convention under the right name.
                self.assertFalse(hasattr(fresh, "_WNDPROC"))
                self.assertFalse(hasattr(fresh, "_WNDCLASSEXW"))
        finally:
            sys.modules["flow.tray"] = original

    @WINDOWS_ONLY
    def test_stopping_an_icon_that_never_started_is_safe(self):
        # `quit_app` calls this unconditionally, including after a `hide_to_tray` that
        # was refused.
        icon = tray.Tray("probe")
        icon.stop()
        self.assertEqual(icon.hwnd, 0)

    @WINDOWS_ONLY
    def test_starting_twice_returns_the_first_answer(self):
        icon = tray.Tray("probe")
        icon._thread = mock.Mock()
        icon._ok = True
        self.assertTrue(icon.start())

    @unittest.skipUnless(sys.platform == "win32", "Windows-only: Shell_NotifyIconW")
    def test_the_struct_is_the_size_the_shell_expects(self):
        # `cbSize` is how the shell knows which layout it has been handed, and it is
        # `sizeof` rather than a number typed in — this asserts the field is wired to
        # the struct at all.
        icon = tray.Tray("probe")
        import ctypes

        self.assertEqual(icon._icon_data().cbSize,
                         ctypes.sizeof(tray._NOTIFYICONDATAW))

    @WINDOWS_ONLY
    def test_the_window_procedure_is_held_alive(self):
        """A ctypes callback is garbage like anything else, and one collected while
        Windows still holds its address is an access violation on a thread nobody is
        watching."""
        icon = tray.Tray("probe")
        self.assertIsNotNone(icon._proc)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

class TestItComesBackWhereYouLeftIt(unittest.TestCase):
    """Somebody who dragged Flow to the left of their screen did not ask for it to
    reappear in the middle."""

    def hidden(self):
        p = pill(x=40, y=600)
        icon = mock.Mock(**{"start.return_value": True})
        with mock.patch.object(tray, "available", return_value=True),                 mock.patch.object(tray, "Tray", return_value=icon),                 mock.patch.object(ui, "park"):
            p.hide_to_tray()
        return p

    def test_the_position_is_remembered_across_the_hide(self):
        p = self.hidden()
        self.assertEqual(p._home, (40, 600 + ui.PILL_H))

    def test_and_restored_on_the_way_back(self):
        p = self.hidden()
        p.x, p.y = 9999, 9999          # where `park` left it
        p.show_from_tray()
        self.assertEqual((p.x, p.y), (40, 600))

    def test_the_foot_is_what_is_remembered_not_the_top(self):
        # The shell is anchored by its bottom edge, so a panel that was open when it was
        # hidden — and closed by the time it comes back — must not move the controls.
        p = pill(x=40, y=500, _shell_h=ui.PILL_H + 140)
        icon = mock.Mock(**{"start.return_value": True})
        with mock.patch.object(tray, "available", return_value=True),                 mock.patch.object(tray, "Tray", return_value=icon),                 mock.patch.object(ui, "park"):
            p.hide_to_tray()
        foot = 500 + ui.PILL_H + 140
        p._shell_h = ui.PILL_H
        p.show_from_tray()
        self.assertEqual(p.y + p._shell_h, foot)


class TestTheFramePumpLeavesAHiddenWindowAlone(unittest.TestCase):
    """The second half of why "Hide to tray" did nothing.

    `_sync_shell` re-asserts the window's geometry, and it runs thirty times a second. It
    used to win every one of them, so a parked window was back on screen before the next
    frame had drawn.
    """

    def test_sync_shell_returns_immediately_while_hidden(self):
        p = pill(_hidden=True)
        p.geometry = mock.Mock()
        p.canvas = mock.Mock()
        ui.Pill._sync_shell(p)
        p.geometry.assert_not_called()

    def test_the_pill_has_a_width_under_the_name_park_uses(self):
        # `park(self)` reads `win.width`. The panels had one and the pill did not, so the
        # call went to `tk.Misc.__getattr__` and looked for a Tcl command.
        p = pill()
        self.assertEqual(p.width, ui.BUBBLE_W)

class TestEveryWin32NameResolves(unittest.TestCase):
    """The bug this class exists for: `user32.PostMessage` does not exist.

    There is no bare `PostMessage` export — the name is a C macro resolving to the A or
    W variant — so `ctypes` raised `AttributeError: function 'PostMessage' not found`.
    It raised *at click time*, inside the tray thread, after the menu had been chosen
    from and before anything acted on the choice: right-clicking the icon showed a menu
    that then did nothing. Nothing in the test suite could have caught it, because
    nothing named the function until somebody clicked.

    So the suite names them all. This walks the module's own source for every `user32`
    call it makes and asks Windows whether each one is really there — a spelling check
    that costs nothing and would have failed the moment the typo was written.
    """

    @unittest.skipUnless(sys.platform == "win32", "Windows-only: user32")
    def test_every_user32_function_the_module_names_exists(self):
        import ctypes
        import pathlib
        import re

        source = pathlib.Path(tray.__file__).read_text(encoding="utf-8")
        named = {a or b for a, b in
                 re.findall(r"user32\.(\w+)|u\.(\w+)\.", source)}
        self.assertIn("PostMessageW", named, "the source no longer calls what it did")
        user32 = ctypes.windll.user32
        missing = sorted(n for n in named if not hasattr(user32, n))
        self.assertEqual(missing, [], f"user32 has no {missing}")

    @unittest.skipUnless(sys.platform == "win32", "Windows-only: shell32")
    def test_the_shell_call_exists_too(self):
        self.assertTrue(hasattr(tray._shell(), "Shell_NotifyIconW"))

    @WINDOWS_ONLY
    def test_a_click_that_raises_does_not_escape_into_windows(self):
        """Windows called us. An exception unwinding into its stack is undefined at
        best, and a tray that silently stops answering is the failure this file exists
        to prevent — so it is caught, and said out loud."""
        icon = tray.Tray("probe")
        with mock.patch.object(icon, "_popup", side_effect=RuntimeError("boom")):
            self.assertEqual(
                icon._on_message(0, tray._WM_TRAY, 0, tray._WM_RBUTTONUP), 0)


class TestTrayHardeningAndThreadSafety(unittest.TestCase):
    def test_declare_uses_private_windll_handles_and_full_64bit_signatures(self):
        handles = {name: mock.MagicMock() for name in ("user32", "gdi32", "kernel32", "shell32")}
        windll_calls = []

        def fake_windll(name, use_last_error=False):
            windll_calls.append((name, use_last_error))
            return handles[name]

        with mock.patch.dict(tray._DLLS, {}, clear=True), \
                mock.patch.object(tray, "_DECLARED", False), \
                mock.patch.object(tray.ctypes, "WinDLL", side_effect=fake_windll, create=True):
            u, g, k, s = tray._declare()

        self.assertIs(u, handles["user32"])
        self.assertIs(g, handles["gdi32"])
        self.assertIs(k, handles["kernel32"])
        self.assertIs(s, handles["shell32"])
        self.assertEqual(
            windll_calls,
            [("user32", True), ("gdi32", True), ("kernel32", True), ("shell32", True)],
        )
        for fn_name in (
            "AppendMenuW", "DestroyMenu", "SetForegroundWindow", "ShowWindow",
            "UpdateWindow", "GetCursorPos", "RegisterClassExW", "GetMessageW",
            "TranslateMessage", "DispatchMessageW", "PostQuitMessage",
        ):
            fn = getattr(u, fn_name)
            self.assertIsInstance(fn.argtypes, list, f"missing argtypes on {fn_name}")
            if fn_name == "PostQuitMessage":
                self.assertIsNone(fn.restype)
            else:
                self.assertIsNotNone(fn.restype, f"missing restype on {fn_name}")
        self.assertIsNotNone(s.Shell_NotifyIconW.restype)
        self.assertIsInstance(s.Shell_NotifyIconW.argtypes, list)

    def test_stop_marshals_wm_stop_and_joins_the_tray_thread(self):
        icon = tray.Tray.__new__(tray.Tray)
        icon.hwnd = 0x5555
        thread = mock.Mock()
        thread.is_alive.return_value = True
        icon._thread = thread
        icon._lock = mock.MagicMock()
        user32 = mock.Mock()
        with mock.patch.object(tray, "_user32", return_value=user32):
            icon.stop()
        user32.PostMessageW.assert_called_once_with(0x5555, tray._WM_STOP, 0, 0)
        thread.join.assert_called_once_with(timeout=2.0)
        self.assertEqual(icon.hwnd, 0)
        self.assertIsNone(icon._thread)

    def test_popup_snapshots_failure_at_menu_build_time(self):
        icon = tray.Tray.__new__(tray.Tray)
        icon.hwnd = 0x4444
        icon.events = queue.Queue()
        icon.health = "stopped"
        icon.failure = {
            "code": "core_crashed",
            "sentence": "Dictation has stopped.",
            "fix": {"label": "Restart dictation", "action": "restart_dictation"},
        }
        icon.mic_name = ""
        icon.agent_name = ""
        icon.pill_visible = True
        user32 = mock.Mock()
        user32.CreatePopupMenu.side_effect = (9, 10)

        def mutate_failure_during_popup(*_a):
            icon.failure = None
            return tray._ID_FIX

        user32.TrackPopupMenu.side_effect = mutate_failure_during_popup
        with mock.patch.object(tray, "_user32", return_value=user32):
            icon._popup()
        self.assertEqual(icon.events.get_nowait(), tray.RESTART)

    def test_build_cleans_up_partial_win32_resources_on_shell_failure(self):
        icon = tray.Tray.__new__(tray.Tray)
        icon.title = "Flow"
        icon.hwnd = 0
        icon._proc = lambda *a: 0
        icon._class = "FlowTrayTest"
        icon._hicon = 0x7777
        icon._current_icon = 0
        icon.health = "ready"
        icon.failure = None
        user32 = mock.Mock()
        user32.RegisterClassExW.return_value = 1
        user32.CreateWindowExW.return_value = 0x8888
        user32.LoadImageW.return_value = 0x7777
        kernel32 = mock.Mock()
        kernel32.GetModuleHandleW.return_value = 0x1000
        shell32 = mock.Mock()
        shell32.Shell_NotifyIconW.return_value = 0
        with mock.patch.object(tray, "_WNDCLASSEXW", mock.MagicMock, create=True), \
                mock.patch.object(tray, "_declare", return_value=(user32, mock.Mock(), kernel32, shell32)), \
                mock.patch.object(tray, "_user32", return_value=user32), \
                mock.patch.object(tray, "_kernel32", return_value=kernel32), \
                mock.patch.object(tray, "_shell", return_value=shell32), \
                mock.patch.object(tray.ctypes, "sizeof", return_value=48), \
                mock.patch.object(tray.ctypes, "byref", side_effect=lambda obj: obj), \
                mock.patch.object(tray.wintypes, "HWND", side_effect=lambda v: v), \
                mock.patch.object(tray, "ICON", Path(__file__)):
            self.assertFalse(icon._build())
        user32.DestroyIcon.assert_called_once_with(0x7777)
        user32.DestroyWindow.assert_called_once_with(0x8888)
        user32.UnregisterClassW.assert_called_once_with("FlowTrayTest", 0x1000)

    def test_action_queue_guards_missing_attributes_on_classic_pill(self):
        import flow.ui as ui

        p = ui.Pill.__new__(ui.Pill)
        p._tray = None
        p._tray_events = queue.Queue()
        p._open_home = mock.Mock()
        p.hide_to_tray = mock.Mock()
        tray.bind(p)
        p._tray_events.put(tray.OPEN_NOTES)
        p._tray_events.put(tray.HIDE_HOUR)
        p._tray_events.put(tray.RESTART)
        self.assertEqual(p._tray_events.get_nowait(), tray.RESTART)
        p._open_home.assert_called_once_with("notes")
        p.hide_to_tray.assert_called_once_with()

    def test_zero_hwnd_skips_post_message_in_health_notify_and_withdraw(self):
        icon = tray.Tray.__new__(tray.Tray)
        icon.hwnd = 0
        icon.health = "ready"
        icon.failure = None
        icon.title = "Flow"
        icon._notification_code = ""
        icon._notification_action = ""
        icon._pending_balloon = ("", "", 0)
        icon._lock = mock.MagicMock()
        icon._on_tray_thread = lambda: False
        user32 = mock.Mock()
        with mock.patch.object(tray, "_user32", return_value=user32):
            icon.set_health("needs_you", {"code": "mic_gone", "sentence": "No mic", "fix": {"action": "open"}})
            icon.notify({"code": "core_crashed", "sentence": "Stopped", "fix": {"action": "restart"}})
            icon.withdraw("core_crashed")
        user32.PostMessageW.assert_not_called()

