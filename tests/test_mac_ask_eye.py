"""Mac parity slice 6: Ask's eye on ScreenCaptureKit, through the key helper."""

from __future__ import annotations

import base64
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from flow import outline, screen

SWIFT = (Path(__file__).resolve().parent.parent / "native" / "flow_keys.swift").read_text(
    encoding="utf-8")


class FakeHelper:
    alive = True

    def __init__(self, answer=None, size=(640, 400)):
        self.answer, self.size, self.calls = answer, size, []

    def shot(self, window, path, edge):
        self.calls.append((window, path, edge))
        if self.answer is None:
            with open(path, "wb") as f:
                f.write(screen.png(b"\x10\x20\x30" * self.size[0] * self.size[1], *self.size))
        return self.answer


class OnAMac(unittest.TestCase):
    def setUp(self):
        self.addCleanup(screen.use_helper, None)
        patch = mock.patch.object(sys, "platform", "darwin")
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_helper_pictures_the_window(self):
        helper = FakeHelper()
        screen.use_helper(helper)
        shot, why = screen.capture(4321, "Safari")
        self.assertEqual(why, "")
        self.addCleanup(screen.discard, shot)
        self.assertEqual((shot.width, shot.height, shot.hwnd, shot.app),
                         (640, 400, 4321, "Safari"))
        self.assertEqual(helper.calls[0][0], 4321)
        self.assertEqual(helper.calls[0][2], screen.MAX_EDGE)
        # A folder of its own, holding the one picture: what `--add-dir` grants.
        self.assertEqual(os.listdir(shot.folder), [screen.FILE_NAME])

    def test_screen_recording_off_is_said_and_nothing_is_kept(self):
        helper = FakeHelper(answer="screen")
        screen.use_helper(helper)
        shot, why = screen.capture(4321)
        self.assertIsNone(shot)
        self.assertIn("Screen Recording", why)
        self.assertFalse(os.path.exists(os.path.dirname(helper.calls[0][1])))

    def test_every_refusal_is_a_sentence(self):
        for word in ("gone", "blank", "write", "old", "timeout", "exited", "new"):
            with self.subTest(word=word):
                screen.use_helper(FakeHelper(answer=word))
                shot, why = screen.capture(1)
                self.assertIsNone(shot)
                self.assertTrue(why and " " in why)

    def test_no_helper_and_no_window_are_said(self):
        self.assertIn("key helper", screen.capture(5)[1])
        screen.use_helper(FakeHelper())
        self.assertIn("no window", screen.capture(0)[1])


class TheHelperCommand(unittest.TestCase):
    def test_the_path_travels_as_base64(self):
        from flow.keys_mac import Helper

        helper = Helper("/nonexistent", own_pid=1)
        with mock.patch.object(helper, "ask", return_value=None) as ask:
            self.assertIsNone(helper.shot(77, "/tmp/a b/screen.png", 1600))
        verb, ident, window, path, edge = ask.call_args.args
        self.assertEqual((verb, window, edge), ("shot", 77, 1600))
        self.assertEqual(base64.b64decode(path).decode(), "/tmp/a b/screen.png")
        self.assertEqual(ask.call_args.kwargs["timeout"], Helper.SHOT_TIMEOUT_SEC)

    def test_screen_recording_is_asked_only_by_a_picture(self):
        # Never at launch: the request is inside `shot`, and nowhere else.
        self.assertEqual(SWIFT.count("CGRequestScreenCaptureAccess()"), 1)
        start = SWIFT.index("func shot(")
        self.assertLess(start, SWIFT.index("CGRequestScreenCaptureAccess()"))
        self.assertIn("SCScreenshotManager.captureImage", SWIFT)


class TheGlow(unittest.TestCase):
    def test_it_draws_on_a_mac(self):
        root = mock.Mock()
        o = outline.Outline(root, "#8B5CF6")
        bars = []

        def bar(_alpha=1.0):
            b = mock.Mock()
            bars.append(b)
            return b

        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(o, "_bar", side_effect=bar), \
                mock.patch.object(outline, "_monitor", return_value=None), \
                mock.patch("flow.ui.mac_panel", return_value=True) as panel:
            o.show((100, 100, 500, 400))
        self.assertEqual(o.shown, (100, 100, 500, 400))
        self.assertEqual(len(bars), outline.RINGS * 4)
        self.assertTrue(all(c.kwargs == {"ignore_mouse": True} for c in panel.call_args_list))

    def test_macos_batches_update_and_window_snapshot_across_all_24_bars(self):
        from flow import ui

        root = mock.Mock()
        o = outline.Outline(root, "#8B5CF6")
        bars = [mock.Mock() for _ in range(outline.RINGS * 4)]
        seen_calls = []

        def fake_panel(win, size=None, *, ignore_mouse=False, origin=None,
                       update=True, screens=None, windows=None):
            seen_calls.append((win, size, ignore_mouse, origin, update, screens, windows))
            return True

        outline._PANEL_POS_CACHE = None
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(o, "_bar", side_effect=bars), \
                mock.patch.object(outline, "_monitor", return_value=None), \
                mock.patch("flow.ui.mac_panel", fake_panel), \
                mock.patch("flow.ui._mac_window_snapshot", return_value=(["s1"], "wins")) as snap:
            o.show((100, 100, 500, 400))
        root.update_idletasks.assert_called_once_with()
        snap.assert_called_once_with()
        self.assertEqual(len(seen_calls), outline.RINGS * 4)
        self.assertTrue(all(c[4] is False and c[5] == ["s1"] and c[6] == "wins" for c in seen_calls))
        outline._PANEL_POS_CACHE = None

    def test_the_monitor_is_nsscreens_on_a_mac(self):
        laptop = ((0, 0, 1512, 982), (0, 38, 1512, 920))
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch("flow.ui._mac_screens", return_value=[laptop]):
            self.assertEqual(outline._monitor((10, 10, 200, 200)), laptop[0])


class TheFrame(unittest.TestCase):
    def test_a_window_on_screen_has_its_bounds(self):
        from flow import windows_mac

        listed = [{"number": 9, "pid": 1, "layer": 0, "frame": (10.0, 40.0, 800.0, 600.0)}]
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(windows_mac, "_windows", return_value=listed):
            self.assertEqual(screen.frame(9), (10, 40, 810, 640))
            self.assertIsNone(screen.frame(10))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
