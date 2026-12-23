"""A Mac's window functions (`flow/windows_mac.py`, decisions.md 2026-12-09, "The Mac
leaves Lite"): what the pin and per-app landing ask of a window, answered by window
number. The live calls are checked on a Mac only; the choices are checked everywhere."""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow import windows_mac as wm  # noqa: E402


def win(number, pid, layer=0, frame=(0, 0, 800, 600)):
    return {"number": number, "pid": pid, "layer": layer, "frame": frame}


class PanelFocus(unittest.TestCase):
    def test_only_restore_a_live_external_target_when_flow_has_focus(self):
        with mock.patch.object(wm, "_front_pid", return_value=10) as front, \
                mock.patch.object(wm, "_flow_pids", return_value={10}), \
                mock.patch.object(wm, "window_pid", return_value=20) as owner, \
                mock.patch.object(wm, "bring_forward") as activate:
            wm.restore_panel_target(123)
            activate.assert_called_once_with(123)
            activate.reset_mock()
            for focused, pid in [(10, 0), (10, 10), (30, 20), (0, 20)]:
                front.return_value, owner.return_value = focused, pid
                wm.restore_panel_target(123)
            activate.assert_not_called()


class MissingFocus(unittest.TestCase):
    def test_unreported_editor_is_unknown_only_in_the_same_front_window(self):
        cf, ax = mock.Mock(), mock.Mock()
        ax.AXUIElementCreateSystemWide.return_value = 1
        with mock.patch.object(wm, "_lib", return_value=(cf, None, ax)), \
                mock.patch.object(wm, "_ax_copy", return_value=None), \
                mock.patch.object(wm, "foreground_hwnd", return_value=77), \
                mock.patch.object(wm, "owned_by_flow", return_value=False) as owned:
            self.assertIsNone(wm.focused_editable(77))
            self.assertFalse(wm.focused_editable(76))
            self.assertFalse(wm.focused_editable(0))
            owned.return_value = True
            self.assertFalse(wm.focused_editable(77))
        self.assertEqual(cf.CFRelease.call_count, 4)


class TheFrontWindow(unittest.TestCase):

    def test_the_front_apps_first_ordinary_window(self):
        windows = [win(1, 50, layer=25), win(2, 99), win(3, 50), win(4, 50)]
        self.assertEqual(wm.front_window(windows, pid=50), 3)

    def test_menus_and_slivers_are_not_windows(self):
        windows = [win(1, 50, layer=101), win(2, 50, frame=(0, 0, 1, 1))]
        self.assertEqual(wm.front_window(windows, pid=50), 0)

    def test_no_front_app_no_window(self):
        self.assertEqual(wm.front_window([win(1, 50)], pid=0), 0)


class TheFrontIsAskedLive(unittest.TestCase):
    """2026-12-09: the pin waited for the switch on Tk's thread while asking
    `NSWorkspace`, whose answer only moves when that thread's run loop runs, so every
    pinned paste from another app ended `no_switch`."""

    def test_not_through_nsworkspace(self):
        import inspect

        source = inspect.getsource(wm._front_pid)
        self.assertNotIn("mac_front_pid()", source.split('"""', 2)[2])
        self.assertIn("AXFocusedApplication", source)

    def test_without_accessibility_the_front_window_owner(self):
        fake_ax = mock.Mock()
        fake_ax.AXIsProcessTrusted.return_value = False
        with mock.patch.object(wm, "_lib", return_value=(mock.Mock(), mock.Mock(), fake_ax)), \
                mock.patch.object(wm, "_windows", return_value=[
                    win(1, 9, layer=25), win(2, 31)]):
            self.assertEqual(wm._front_pid(), 31)


class FlowsOwnWindows(unittest.TestCase):

    def test_this_core_and_flow_app_are_flow(self):
        with mock.patch.dict(wm.os.environ, {"FLOW_APP": "1"}):
            self.assertEqual(wm._flow_pids(), {wm.os.getpid(), wm.os.getppid()})

    def test_a_terminal_flow_is_only_itself(self):
        with mock.patch.dict(wm.os.environ, {}, clear=True):
            self.assertEqual(wm._flow_pids(), {wm.os.getpid()})

    def test_classify_names_the_executable(self):
        with mock.patch.object(wm, "window_pid", return_value=77), \
                mock.patch.object(wm, "app_names", return_value=("Code", "b", "VS Code")):
            t = wm.classify(9)
        self.assertEqual(t.process, "Code")
        self.assertFalse(t.is_shell)
        self.assertFalse(t.is_flow)

    def test_a_gone_window_is_nobody(self):
        with mock.patch.object(wm, "window_pid", return_value=0):
            self.assertEqual(wm.classify(9).process, "")


class ReviewFixes(unittest.TestCase):
    """The 2026-12-09 review: bounded, never raising in the frame loop, and giving up on
    a refused switch when Windows does."""

    def test_classify_never_raises(self):
        with mock.patch.object(wm, "window_pid", side_effect=RuntimeError("ax")):
            self.assertEqual(wm.classify(9).process, "")

    def test_bring_forward_waits_as_long_as_windows_does(self):
        import inspect

        self.assertEqual(wm.FORWARD_WAIT_SEC, 0.3)
        self.assertEqual(inspect.signature(wm.bring_forward).parameters["wait"].default,
                         wm.FORWARD_WAIT_SEC)


@unittest.skipUnless(sys.platform == "darwin", "the window server is a Mac's")
class OnThisMac(unittest.TestCase):

    def test_a_window_that_does_not_exist(self):
        self.assertFalse(wm.window_alive(2 ** 31 - 7))
        self.assertEqual(wm.window_pid(2 ** 31 - 7), 0)
        self.assertEqual(wm.window_title(2 ** 31 - 7), "")
        self.assertFalse(wm.bring_forward(0))

    def test_the_front_window_belongs_to_the_front_app(self):
        # NSWorkspace caches focus until its run loop runs. Accessibility
        # and the on-screen window owner are the live sources used for paste.
        wid = wm.foreground_hwnd()
        if wid:
            self.assertEqual(wm.window_pid(wid), wm._front_pid())
            self.assertTrue(wm.window_alive(wid))


@unittest.skipUnless(sys.platform == "darwin", "ui.py chooses these on a Mac")
class TheUiUsesThemOnAMac(unittest.TestCase):

    def test_ui_exports_the_mac_functions(self):
        from flow import ui

        for name in ("foreground_hwnd", "classify", "owned_by_flow", "window_alive",
                     "window_pid", "window_title", "bring_forward"):
            self.assertIs(getattr(ui, name), getattr(wm, name), name)


@unittest.skipUnless(sys.platform == "darwin", "CoreFoundation range and string tests")
class TransformField(unittest.TestCase):
    """Real AX ranges and CF strings, with a disposable, in-memory editor."""

    def setUp(self):
        import ctypes
        from types import SimpleNamespace

        self.ctypes = ctypes
        self.cf, cg, ax = wm._lib()
        self.native = ax
        self.value, self.span = "draft", (2, 0)
        self.secure = self.reject = self.ignore = False
        self.on_select = None
        self.writes = []
        stub = SimpleNamespace(
            AXIsProcessTrusted=lambda: True, AXUIElementCreateSystemWide=lambda: self.string("system"),
            AXUIElementSetMessagingTimeout=lambda *args: None, AXValueCreate=ax.AXValueCreate,
            AXValueGetValue=ax.AXValueGetValue, AXUIElementSetAttributeValue=self.write,
        )
        for obj in (mock.patch.object(wm, "_lib", return_value=(self.cf, cg, stub)),
                    mock.patch.object(wm, "_ax_copy", side_effect=self.read)):
            obj.start()
            self.addCleanup(obj.stop)

    def string(self, value):
        return self.cf.CFStringCreateWithCString(None, value.encode(), wm._UTF8)

    def read(self, element, name):
        start, length = self.span
        if name == "AXSelectedTextRange":
            return self.native.AXValueCreate(4, self.ctypes.byref((self.ctypes.c_long * 2)(*self.span)))
        if name == "AXSelectedText":
            if not length:
                return None
            part = self.value.encode("utf-16-le")[2*start:2*(start+length)]
            return self.string(part.decode("utf-16-le"))
        return self.string({"AXFocusedUIElement": "editor", "AXRole": "AXTextArea",
                            "AXSubrole": "AXSecureTextField" if self.secure else "AXTextArea",
                            "AXValue": self.value}[name])

    def write(self, element, key, value):
        if wm._string(key) == "AXSelectedTextRange":
            self.span = wm._range(value)
            if self.on_select:
                self.on_select()
            return 0
        start, length = self.span
        self.writes.append(wm._string(value))
        if self.reject or self.ignore:
            return int(self.reject)
        raw = self.value.encode("utf-16-le")
        edited = self.writes[-1].encode("utf-16-le")
        self.value = (raw[:2*start] + edited + raw[2*(start+length):]).decode("utf-16-le")
        self.span = (start + len(edited)//2, 0)
        return 0

    def test_selection_retry_undo_and_changed_draft(self):
        self.value, self.span = "🎧 original end", (3, 8)
        target = wm.selected_text(allow_field=True)
        self.assertEqual(target.text, "original")
        self.assertTrue(target.replace("🎉"))
        self.assertEqual(self.value, "🎧 🎉 end")
        self.assertTrue(target.update("edited"))
        self.assertEqual(self.value, "🎧 edited end")
        self.assertTrue(target.update(target.text))
        self.assertEqual(self.value, "🎧 original end")
        self.value += " latest"
        self.assertFalse(target.update("stale"))
        self.assertEqual(self.value, "🎧 original end latest")

    def test_empty_caret_uses_recent_only_for_editable_nonsecure_field(self):
        self.value, self.span = "", (0, 0)
        self.assertIsNone(wm.selected_text(allow_field=True))
        self.secure = True
        self.assertIsNone(wm.selected_text(allow_field=True, recent="recent"))
        self.secure = False
        target = wm.selected_text(allow_field=True, recent="recent")
        self.assertEqual(target.text, "recent")
        self.assertTrue(target.replace("updated"))
        self.assertTrue(target.update(target.field))
        self.assertEqual(self.value, "")

    def test_rejected_and_silently_ignored_whole_field_write_restore_caret(self):
        target = wm.selected_text(allow_field=True)
        for self.reject, self.ignore in [(True, False), (False, True)]:
            self.assertFalse(target.replace("changed"))
            self.assertEqual(self.span, (2, 0))
            self.assertEqual(self.value, "draft")

    def test_edit_during_range_selection_aborts_write(self):
        target = wm.selected_text(allow_field=True)
        self.on_select = lambda: setattr(self, "value", "user kept typing")
        self.assertFalse(target.replace("obsolete"))
        self.assertEqual(self.writes, [])

    def test_string_checks_type_id_and_handles_long_strings(self):
        # Non-CFString (AXValue) must return "" without crashing.
        val = self.native.AXValueCreate(4, self.ctypes.byref((self.ctypes.c_long * 2)(1, 2)))
        try:
            self.assertEqual(wm._string(val), "")
        finally:
            self.cf.CFRelease(val)
        long_text = "x" * 2500
        s = self.string(long_text)
        try:
            self.assertEqual(wm._string(s), long_text)
        finally:
            self.cf.CFRelease(s)


class Split9AxAndCacheFixes(unittest.TestCase):
    def test_front_pid_uses_tight_ax_timeout_and_ax_window_sets_timeout_on_children(self):
        cf, cg, ax = mock.Mock(), mock.Mock(), mock.Mock()
        ax.AXIsProcessTrusted.return_value = True
        ax.AXUIElementCreateSystemWide.return_value = 10
        ax.AXUIElementGetPid.return_value = 0
        with mock.patch.object(wm, "_lib", return_value=(cf, cg, ax)), \
                mock.patch.object(wm, "_ax_copy", return_value=None), \
                mock.patch.object(wm, "_windows", return_value=[]):
            wm._front_pid()
        ax.AXUIElementSetMessagingTimeout.assert_any_call(10, wm.AX_FRONT_TIMEOUT_SEC)

        ax.reset_mock()
        ax.AXUIElementCreateApplication.return_value = 20
        cf.CFArrayGetCount.return_value = 1
        cf.CFArrayGetValueAtIndex.return_value = 30
        with mock.patch.object(wm, "_lib", return_value=(cf, cg, ax)), \
                mock.patch.object(wm, "_info", return_value={"pid": 1, "frame": (0, 0, 10, 10)}), \
                mock.patch.object(wm, "_ax_copy", return_value=99), \
                mock.patch.object(wm, "_ax_frame", return_value=None):
            wm._ax_window(1)
        self.assertIn(mock.call(20, wm.AX_TIMEOUT_SEC), ax.AXUIElementSetMessagingTimeout.call_args_list)
        self.assertIn(mock.call(30, wm.AX_TIMEOUT_SEC), ax.AXUIElementSetMessagingTimeout.call_args_list)

    def test_app_names_uses_autorelease_pool_and_lru_cache_with_empty_ttl(self):
        from collections import OrderedDict

        push = mock.Mock(return_value=1234)
        pop = mock.Mock()
        apps_cache = OrderedDict()
        empty_cache = OrderedDict()
        calls = []

        def fake_send(cls_or_obj, sel, *args):
            if sel == b"runningApplicationWithProcessIdentifier:":
                pid = args[0]
                calls.append(pid)
                return 0 if pid == 9999 else pid
            if sel == b"executableURL":
                return 1
            if sel == b"lastPathComponent":
                return b"App"
            if sel in (b"bundleIdentifier", b"localizedName"):
                return b"Val"
            return 0

        fake_utf8 = mock.Mock(side_effect=lambda o, _s: o if isinstance(o, bytes) else None)
        with mock.patch.object(wm, "_APPS", apps_cache), \
                mock.patch.object(wm, "_EMPTY_APPS", empty_cache), \
                mock.patch.object(wm, "_APPS_MAX", 2), \
                mock.patch.object(wm, "_pool_fns", return_value=(push, pop)), \
                mock.patch("flow.ui._objc_send", side_effect=[
                    (fake_send, lambda n: n, lambda s: s),
                    (fake_send, None, None),
                    (fake_utf8, None, None),
                ] * 4):
            self.assertEqual(wm.app_names(1), ("App", "Val", "Val"))
            self.assertEqual(wm.app_names(2), ("App", "Val", "Val"))
            # Touch pid 1 so pid 2 is LRU, then insert pid 3 -> pid 2 evicted.
            self.assertEqual(wm.app_names(1), ("App", "Val", "Val"))
            self.assertEqual(wm.app_names(3), ("App", "Val", "Val"))
            self.assertEqual(list(apps_cache.keys()), [1, 3])
            # Empty result is briefly cached and expires after TTL.
            self.assertEqual(wm.app_names(9999), ("", "", ""))
            self.assertEqual(wm.app_names(9999), ("", "", ""))
            self.assertEqual(calls.count(9999), 1)
        self.assertEqual(push.call_count, pop.call_count)
        self.assertGreater(push.call_count, 0)


class Group2SecureInputAndPasswordFields(unittest.TestCase):
    def test_is_secure_input_reads_carbon_and_handles_missing_library(self):
        with mock.patch.object(wm, "_secure_fn", return_value=lambda: True):
            self.assertTrue(wm.is_secure_input())
        with mock.patch.object(wm, "_secure_fn", return_value=lambda: False):
            self.assertFalse(wm.is_secure_input())
        with mock.patch.object(wm, "_secure_fn", return_value=None):
            self.assertFalse(wm.is_secure_input())

    def test_ax_secure_text_field_detected_by_is_password_field_and_focused_editable(self):
        cf, ax = mock.Mock(), mock.Mock()
        ax.AXIsProcessTrusted.return_value = True
        ax.AXUIElementCreateSystemWide.return_value = 1

        def copy_val(_el, attr):
            return {"AXFocusedUIElement": 2, "AXSubrole": 3, "AXRole": 4}.get(attr)

        def str_val(ref):
            return {3: "AXSecureTextField", 4: "AXTextField"}.get(ref, "")

        with mock.patch.object(wm, "_lib", return_value=(cf, None, ax)), \
                mock.patch.object(wm, "_ax_copy", side_effect=copy_val), \
                mock.patch.object(wm, "_string", side_effect=str_val):
            self.assertTrue(wm.is_password_field(77))
            self.assertFalse(wm.focused_editable(77))

        with mock.patch.object(wm, "_lib", return_value=(cf, None, ax)), \
                mock.patch.object(wm, "_ax_copy", side_effect=copy_val), \
                mock.patch.object(wm, "_string",
                                  side_effect=lambda ref: {3: "AXStandard", 4: "AXTextField"}.get(ref, "")):
            self.assertFalse(wm.is_password_field(77))
            self.assertTrue(wm.focused_editable(77))


class TitleBarWindows(unittest.TestCase):
    def test_pin_keeps_the_helper_id_but_raises_the_document_under_its_controls(self):
        windows = [win(4, 50, frame=(133, 93, 66, 20)), win(3, 50, frame=(127, 87, 586, 488)),
                   win(2, 50, frame=(104, 64, 66, 20)), win(1, 50, frame=(98, 58, 586, 488))]
        self.assertEqual(wm.front_window(windows, 50), 4)
        with mock.patch.object(wm, "_windows", return_value=windows):
            self.assertEqual(wm._document_frame(windows[2]), windows[3]["frame"])
            self.assertEqual(wm._document_frame(windows[0]), windows[1]["frame"])
            windows[3]["pid"] = 51
            self.assertEqual(wm._document_frame(windows[2]), windows[2]["frame"])
            windows[3]["pid"] = 50
            windows[3]["frame"] = (300, 300, 586, 488)
            self.assertEqual(wm._document_frame(windows[2]), windows[2]["frame"])


if __name__ == "__main__":
    unittest.main()
