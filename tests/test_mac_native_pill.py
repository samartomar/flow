"""Mac parity slice 5: the pill as a native panel, on every display.

NSScreen gives the displays (`ui._mac_screens`), so the pill is placed on the one under
the pointer and a drag crosses to any other, as Windows' `GetMonitorInfoW` lets it; the
pill's window never takes focus (`ui.mac_panel`); the workspace box is cut to shape.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

from flow import ui, ui_compact

SRC = (Path(__file__).resolve().parent.parent / "flow" / "ui_compact.py").read_text(
    encoding="utf-8")

#: A desk of two: a 1512x982 laptop with the menu bar, and a 1920x1080 display to its
#: right whose top is 200 points higher.
LAPTOP = ((0, 0, 1512, 982), (0, 38, 1512, 920))
RIGHT = ((1512, -200, 3432, 880), (1512, -200, 3432, 880))


class TheDisplays(unittest.TestCase):
    def test_a_point_finds_its_display(self):
        self.assertEqual(ui._nearest_screen(100, 100, [LAPTOP, RIGHT]), LAPTOP)
        self.assertEqual(ui._nearest_screen(2000, -100, [LAPTOP, RIGHT]), RIGHT)

    def test_a_point_between_them_finds_the_nearest(self):
        self.assertEqual(ui._nearest_screen(3500, 0, [LAPTOP, RIGHT]), RIGHT)
        self.assertEqual(ui._nearest_screen(-40, 500, [LAPTOP, RIGHT]), LAPTOP)

    def test_monitor_at_asks_nsscreen_where_windows_is_missing(self):
        with mock.patch.object(ui, "_mac_screens", return_value=[LAPTOP, RIGHT]), \
                mock.patch.object(ui.ctypes, "windll", create=True, new=None):
            self.assertEqual(ui._monitor_at(2000, 0, 1512, 982), RIGHT)

    def test_a_drag_may_cross_every_display(self):
        with mock.patch.object(ui, "_mac_screens", return_value=[LAPTOP, RIGHT]), \
                mock.patch.object(ui.ctypes, "windll", create=True, new=None):
            self.assertEqual(ui._virtual_desktop(1512, 982), (0, -200, 3432, 982))

    def test_off_a_mac_there_are_none(self):
        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(ui._mac_screens(), [])
            self.assertFalse(ui.mac_panel(object()))

    @unittest.skipUnless(sys.platform == "darwin", "NSScreen is a Mac's")
    def test_on_this_mac_the_primary_display_starts_at_the_origin(self):
        screens = ui._mac_screens()
        self.assertTrue(screens)
        full, work = screens[0]
        self.assertEqual(full[:2], (0, 0))
        # The visible frame is inside the frame: the menu bar and Dock come off it.
        self.assertGreaterEqual(work[1], full[1])
        self.assertLessEqual(work[3], full[3])


class ThePanel(unittest.TestCase):
    def test_it_never_activates_and_joins_every_space(self):
        self.assertEqual(ui._PANEL_BEHAVIOR & 1, 1)  # canJoinAllSpaces
        self.assertTrue(ui._PANEL_BEHAVIOR & (1 << 8))  # fullScreenAuxiliary
        src = (Path(ui.__file__)).read_text(encoding="utf-8")
        self.assertIn('b"_setPreventsActivation:"', src)
        self.assertIn('b"respondsToSelector:"', src)

    def test_the_switch_turns_it_off(self):
        with mock.patch.dict("os.environ", {ui_compact.MAC_NO_PANEL_ENV: "1"}):
            self.assertFalse(ui_compact._mac_panelling())
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertTrue(ui_compact._mac_panelling())

    def test_the_pill_is_made_one_whenever_it_is_cut(self):
        self.assertIn("self.mac_panel = mac_panel(self, size=(self._shell_w, self._shell_h))", SRC)

    def test_the_workspace_box_is_cut_to_shape_on_open_and_resize(self):
        self.assertEqual(SRC.count("self._mac_shape_box()"), 2)
        self.assertIn('mac_shape(self._box, [(0, 0, BOX_W, h, 18, "all")]', SRC)

    def test_ns_window_of_distinguishes_same_size_windows_by_y(self):
        top_bar = 101
        bottom_bar = 202
        frames = {
            top_bar: ui._CGRect(0.0, 1076.0, 1920.0, 4.0),
            bottom_bar: ui._CGRect(0.0, 0.0, 1920.0, 4.0),
        }

        def fake_send(obj, sel, *args):
            if sel == b"sharedApplication":
                return 1
            if sel == b"windows":
                return 2
            if sel == b"count":
                return 2
            if sel == b"objectAtIndex:":
                return (top_bar, bottom_bar)[args[0]]
            if sel == b"frame":
                return frames[obj]
            return 0

        tuple_api = (fake_send, lambda c: c, lambda s: s)
        fake_win = mock.Mock()
        fake_win.winfo_width.return_value = 1920
        fake_win.winfo_height.return_value = 4
        fake_win.winfo_rootx.return_value = 0
        fake_win.winfo_rooty.return_value = 1076  # top=1076 => Cocoa y=0

        with mock.patch.object(ui, "_objc_send", return_value=tuple_api), \
                mock.patch.object(ui, "_mac_screens",
                                  return_value=[((0, 0, 1920, 1080), (0, 25, 1920, 1080))]):
            resolved_bottom = ui._ns_window_of(fake_win, size=(1920, 4))
            fake_win.winfo_rooty.return_value = 0  # top=0 => Cocoa y=1076
            resolved_top = ui._ns_window_of(fake_win, size=(1920, 4))

        self.assertEqual(resolved_bottom, bottom_bar)
        self.assertEqual(resolved_top, top_bar)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
