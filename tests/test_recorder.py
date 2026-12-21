"""Tests for shortcut/chord validation (`recorder.py`, `shortcuts.py`) and
cross-platform Win32-mocked verification of `flow.hotkey` and `flow.inject`.
"""

import contextlib
import ctypes
import importlib
import queue
import sys
import threading
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import recorder, shortcuts  # noqa: E402


class TestRecorderAndShortcuts(unittest.TestCase):
    def test_semicolon_is_bindable_both_ways_and_roundtrips(self):
        self.assertEqual(shortcuts.KEYS["semicolon"], shortcuts.VK_SEMICOLON)
        self.assertEqual(shortcuts.KEYS[";"], shortcuts.VK_SEMICOLON)
        for combo in ("ctrl+alt+;", "ctrl+alt+semicolon"):
            binding, reason = shortcuts.parse(combo)
            self.assertEqual(binding, (shortcuts.MOD_CONTROL | shortcuts.MOD_ALT, shortcuts.VK_SEMICOLON), reason)
            self.assertEqual(shortcuts.describe(*binding), "ctrl+alt+semicolon")

    def test_modifier_only_chords_deduplicate_canonicalize_and_enforce_2_to_3_mods(self):
        res = recorder.validate("win+ctrl", platform="win32", allow_modifier_only=True)
        self.assertTrue(res["accepted"])
        self.assertEqual(res["binding"], "ctrl+win")

        res = recorder.validate("ctrl+win+ctrl", platform="win32", allow_modifier_only=True)
        self.assertTrue(res["accepted"])
        self.assertEqual(res["binding"], "ctrl+win")

        res = recorder.validate("shift+win+alt", platform="win32", allow_modifier_only=True)
        self.assertTrue(res["accepted"])
        self.assertEqual(res["binding"], "alt+shift+win")

        for bad in ("ctrl", "ctrl+ctrl", "ctrl+alt+shift+win"):
            with self.subTest(bad=bad):
                out = recorder.validate(bad, platform="win32", allow_modifier_only=True)
                self.assertFalse(out["accepted"])

    def test_mac_labels_and_fn_support(self):
        out = recorder.validate("command+control", platform="darwin", allow_modifier_only=True)
        self.assertTrue(out["accepted"])
        self.assertEqual(out["binding"], "ctrl+win")

        fn_mac = recorder.validate("Fn", platform="darwin", allow_modifier_only=True)
        self.assertTrue(fn_mac["accepted"])
        self.assertEqual(fn_mac["binding"], "fn")

        globe_mac = recorder.validate("globe", platform="darwin", allow_modifier_only=True)
        self.assertTrue(globe_mac["accepted"])
        self.assertEqual(globe_mac["binding"], "fn")

        fn_win = recorder.validate("fn", platform="win32", allow_modifier_only=True)
        self.assertFalse(fn_win["accepted"])

        fn_combo = recorder.validate("fn+ctrl", platform="darwin", allow_modifier_only=True)
        self.assertFalse(fn_combo["accepted"])

    def test_reserved_check_is_case_insensitive_after_canonicalization(self):
        for platform, combo in (
            ("win32", "win+l"),
            ("win32", "WIN+L"),
            ("win32", "shift+alt+tab"),
            ("darwin", "ctrl+win+q"),
            ("darwin", "ctrl+cmd+Q"),
        ):
            with self.subTest(platform=platform, combo=combo):
                res = recorder.validate(combo, platform=platform)
                self.assertFalse(res["accepted"])
                self.assertEqual(res["code"], "os_reserved")

    def test_unused_fallbacks_are_accepted_while_active_defaults_stay_owned(self):
        # Primary defaults are still owned
        self.assertEqual(recorder.validate("ctrl+alt+space", platform="win32")["code"], "flow_key")
        self.assertEqual(recorder.validate("ctrl+2", platform="darwin")["code"], "flow_key")
        # Unused fallback candidates can be recorded
        self.assertTrue(recorder.validate("alt+shift+v", platform="win32")["accepted"])
        self.assertTrue(recorder.validate("alt+shift+c", platform="win32")["accepted"])
        self.assertTrue(recorder.validate("ctrl+shift+space", platform="win32")["accepted"])
        self.assertTrue(recorder.validate("ctrl+shift+1", platform="darwin")["accepted"])

    def test_button_ownership_is_case_insensitive(self):
        res = recorder.validate("mouse4", platform="win32", owned=["Mouse4"], allow_modifier_only=True)
        self.assertFalse(res["accepted"])
        self.assertEqual(res["code"], "button_in_use")


@contextlib.contextmanager
def _mock_win32_modules():
    """Import `flow.hotkey` and `flow.inject` safely on any OS with mocked WinDLL."""
    import flow as _flow_pkg

    saved = {
        name: sys.modules.get(name)
        for name in ("flow.hotkey", "flow.inject", "flow.ui", "flow.__main__")
    }
    saved_attrs = {
        attr: (hasattr(_flow_pkg, attr), getattr(_flow_pkg, attr, None))
        for attr in ("hotkey", "inject", "ui", "__main__")
    }
    dlls: dict[str, mock.MagicMock] = {}
    tids = iter(range(1001, 2000))
    thread_tids: dict[int, int] = {}
    thread_events: dict[int, threading.Event] = {}
    lock = threading.Lock()

    def current_tid():
        ident = threading.get_ident()
        with lock:
            tid = thread_tids.get(ident)
            if tid is None:
                tid = next(tids)
                thread_tids[ident] = tid
                thread_events[tid] = threading.Event()
            return tid

    def get_message(_msg_ptr, _hwnd, _min, _max):
        tid = current_tid()
        thread_events[tid].wait(timeout=2.0)
        return 0

    def post_message(tid, msg, _w, _l):
        with lock:
            ev = thread_events.get(tid)
        if ev is not None and msg == 0x0012:  # WM_QUIT
            ev.set()
        return 1

    def make_dll(name, **_kw):
        if name in dlls:
            return dlls[name]
        dll = mock.MagicMock(name=f"WinDLL({name})")
        if name == "user32":
            dll.GetMessageW.side_effect = get_message
            dll.PeekMessageW.return_value = 1
            dll.PostThreadMessageW.side_effect = post_message
            dll.RegisterHotKey.return_value = 1
            dll.UnregisterHotKey.return_value = 1
            dll.SetWindowsHookExW.side_effect = lambda *_a: 101
            dll.UnhookWindowsHookEx.return_value = 1
            dll.CallNextHookEx.return_value = 0
            dll.OpenClipboard.return_value = 1
            dll.EmptyClipboard.return_value = 1
            dll.SetClipboardData.return_value = 1
            dll.CloseClipboard.return_value = 1
            dll.GetClipboardData.return_value = 0
            dll.EnumClipboardFormats.return_value = 0
            dll.GetClipboardSequenceNumber.return_value = 1
            dll.GetAsyncKeyState.return_value = 0
            dll.SendInput.side_effect = lambda n, _arr, _sz: n
            dll.GetKeyboardLayoutList.return_value = 0
        elif name == "kernel32":
            dll.GetCurrentThreadId.side_effect = current_tid
            dll.GetCurrentProcessId.return_value = 888
            dll.GlobalAlloc.return_value = 202
            dll.GlobalLock.return_value = 303
            dll.GlobalUnlock.return_value = 1
            dll.GlobalFree.return_value = 0
        dlls[name] = dll
        return dll

    try:
        for name in ("flow.hotkey", "flow.inject"):
            sys.modules.pop(name, None)
        last_err = [0]

        def set_err(code):
            last_err[0] = code

        def get_err():
            return last_err[0]

        with mock.patch.object(ctypes, "WinDLL", side_effect=make_dll, create=True), \
                mock.patch.object(ctypes, "WINFUNCTYPE", side_effect=ctypes.CFUNCTYPE, create=True), \
                mock.patch.object(ctypes, "set_last_error", side_effect=set_err, create=True), \
                mock.patch.object(ctypes, "get_last_error", side_effect=get_err, create=True):
            inject = importlib.import_module("flow.inject")
            hotkey = importlib.import_module("flow.hotkey")
            yield hotkey, inject, dlls
    finally:
        for name, mod in saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod
        for attr, (had, val) in saved_attrs.items():
            if had:
                setattr(_flow_pkg, attr, val)
            elif hasattr(_flow_pkg, attr):
                delattr(_flow_pkg, attr)


class TestCrossPlatformWin32Mocks(unittest.TestCase):
    def test_hotkey_lifecycle_hook_gating_riders_and_lazy_mouse_hook(self):
        from flow.buttons import button_hold

        with _mock_win32_modules() as (hotkey, _inject, dlls):
            user32 = dlls["user32"]
            keys = hotkey.Hotkeys(hotkey.DEFAULT_BINDINGS)
            self.assertTrue(keys.start(timeout=2.0))
            self.assertTrue(user32.PeekMessageW.called)
            # MouseHook is NOT started when no mouse/headset button is bound
            self.assertFalse(keys.button_hook.installed)
            self.assertFalse(user32.SetWindowsHookExW.called)

            # ButtonHold is never returned by Hotkeys.hook
            btn = button_hold(keys.presses, "mouse4")
            btn.start()
            keys.button_hook.listeners.append(btn)
            self.assertTrue(keys.button_hook.installed)
            # Only WH_MOUSE_LL was installed (no WH_KEYBOARD_LL)
            hook_ids = [call.args[0] for call in user32.SetWindowsHookExW.call_args_list]
            self.assertEqual(hook_ids, [hotkey.WH_MOUSE_LL])

            keys.chord = btn
            self.assertIsNone(keys.hook)

            # Replacing chord transfers riders
            c1 = hotkey.Chord(keys.presses, frozenset({"ctrl", "win"}))
            rider = hotkey.Chord(keys.presses, frozenset({"ctrl", "alt", "win"}))
            c1.riders.append(rider)
            keys._chord = c1
            c2 = hotkey.Chord(keys.presses, frozenset({"alt", "shift"}))
            keys.chord = c2
            self.assertEqual(c2.riders, [rider])
            self.assertEqual(c1.riders, [])

            # Chord -> ButtonHold starts standalone rider without leaving it in ButtonHold.riders,
            # so ButtonHold -> Chord does not double-feed; replace_chord(None) also starts orphans.
            with mock.patch.object(rider, "start") as rider_start:
                keys.replace_chord(btn)
                rider_start.assert_called_once_with()
                self.assertEqual(btn.riders, [])
                self.assertEqual(c2.riders, [])
                c3 = hotkey.Chord(keys.presses, frozenset({"ctrl", "win"}))
                keys.replace_chord(c3)
                self.assertEqual(c3.riders, [])
                c3.riders.append(rider)
                keys.replace_chord(None)
                self.assertEqual(c3.riders, [])
                self.assertEqual(rider_start.call_count, 2)

            # Bounded queues and WM_MOUSEMOVE skip cast
            for i in range(50):
                keys.button_hook.feed("b", f"mouse{i}")
            self.assertLessEqual(keys.button_hook.button_events.qsize(), 16)
            self.assertLessEqual(keys.button_hook.recorder_events.qsize(), 16)
            with mock.patch.object(hotkey.ctypes, "cast", side_effect=AssertionError("cast")):
                keys.button_hook._on_mouse(0, 0x0200, 0)

            # Timeout on rebind_capture returns False without hanging
            pending = Future()
            pending.set_running_or_notify_cancel()
            pending.result = mock.Mock(side_effect=TimeoutError)
            with mock.patch.object(hotkey, "Future", return_value=pending):
                self.assertFalse(keys.rebind_capture("ask_once", "alt+shift+3"))

            # Replacing ask_chord detaches old rider from talk.riders and _stopped guards _feed.
            talk = hotkey.Chord(keys.presses, frozenset({"ctrl", "win"}))
            talk.installed = True
            keys.chord = talk
            old_ask = hotkey.Chord(keys.presses, frozenset({"ctrl", "alt", "win"}),
                                   **hotkey.ASK_ACTIONS)
            keys.ask_chord = old_ask
            self.assertEqual(talk.riders, [old_ask])
            new_ask = hotkey.Chord(keys.presses, frozenset({"alt", "shift"}),
                                   **hotkey.ASK_ACTIONS)
            keys.ask_chord = new_ask
            old_ask.stop()
            self.assertEqual(talk.riders, [new_ask])
            # Feeding ctrl+alt+win through talk+riders or directly to stopped old_ask does not fire "ask".
            keys.drain()
            for msg, vk in ((hotkey.WM_KEYDOWN, hotkey.VK_LCONTROL),
                            (hotkey.WM_KEYDOWN, hotkey.VK_LMENU),
                            (hotkey.WM_KEYDOWN, hotkey.VK_LWIN)):
                talk._feed(msg, vk)
                for r in list(talk.riders):
                    r._feed(msg, vk)
                old_ask._feed(msg, vk)
            self.assertNotIn("ask", keys.drain())
            keys.ask_chord = None
            new_ask.stop()
            self.assertEqual(talk.riders, [])

            keys.stop()

            # PostThreadMessageW retries ERROR_INVALID_THREAD_ID (1444)
            attempts = [0]

            def post_retry(*_a):
                attempts[0] += 1
                if attempts[0] < 3:
                    ctypes.set_last_error(hotkey.ERROR_INVALID_THREAD_ID)
                    return 0
                return 1

            user32.PostThreadMessageW.side_effect = post_retry
            with mock.patch.object(hotkey.time, "sleep"):
                self.assertTrue(hotkey._post_thread_message(123, hotkey.WM_QUIT, 0, 0))
            self.assertEqual(attempts[0], 3)

            # installed_layouts clamps range to allocated buffer
            user32.GetKeyboardLayoutList.side_effect = [1, 5]
            self.assertEqual(len(hotkey.installed_layouts()), 1)

            # Chord._feed short-circuits repeated IDLE trace lines
            traced = []
            chord = hotkey.Chord(queue.Queue(), frozenset({"ctrl", "win"}))
            chord.clock = lambda: 1.0
            chord.trace = lambda kind, /, **f: traced.append((kind, f))
            chord._feed(hotkey.WM_KEYDOWN, 0x41)
            chord._feed(hotkey.WM_KEYDOWN, 0x41)
            chord._feed(hotkey.WM_KEYDOWN, 0x41)
            self.assertEqual(len(traced), 1)

    def test_inject_clipboard_utf16_exclusion_borrow_and_title_guards(self):
        with _mock_win32_modules() as (_hotkey, inject, dlls):
            user32 = dlls["user32"]
            kernel32 = dlls["kernel32"]
            # Non-BMP UTF-16 sizing
            text = "👍"
            expected = ctypes.sizeof(ctypes.create_unicode_buffer(text))
            alloc_sizes = []
            kernel32.GlobalAlloc.side_effect = lambda _f, sz: (alloc_sizes.append(sz), 10)[1]
            with mock.patch.object(inject.ctypes, "memmove"):
                self.assertTrue(inject.set_clipboard_text(text, exclude_history=False))
            self.assertEqual(alloc_sizes, [expected])

            # RegisterClipboardFormatW IDs are cached across calls
            reg_calls = []
            user32.RegisterClipboardFormatW.side_effect = lambda name: (reg_calls.append(name), 49500 + len(reg_calls))[1]
            with mock.patch.object(inject.ctypes, "memmove"):
                self.assertTrue(inject.set_clipboard_text("a", exclude_history=True))
                self.assertTrue(inject.set_clipboard_text("b", exclude_history=True))
            self.assertEqual(len(reg_calls), 3)

            # Multi-shell terminal title fails closed on cmd.exe / Command Prompt and CR
            wt_cmd = inject.Target("CASCADIA_HOSTING_WINDOW_CLASS", "WindowsTerminal.exe",
                                   title="Command Prompt")
            self.assertFalse(wt_cmd.brackets_paste)
            self.assertTrue(inject.runs_on_arrival("echo 1\recho 2", wt_cmd))

            # resolve treats live_hwnd == 0 as stale when hwnd was tracked
            with mock.patch.object(inject, "foreground_hwnd", return_value=0):
                self.assertTrue(inject.resolve(0x22).stale)

            # Burst paste + restore preserves exclusion format & does not race
            writes = []
            with mock.patch.object(inject, "RESTORE_DELAY_SEC", 0.05), \
                    mock.patch.object(inject, "resolve", return_value=inject.Target("Notepad", "notepad.exe")), \
                    mock.patch.object(inject, "clipboard_formats", return_value=[inject.CF_UNICODETEXT, 49501]), \
                    mock.patch.object(inject, "get_clipboard_text", return_value="secret"), \
                    mock.patch.object(inject, "set_clipboard_text",
                                      side_effect=lambda t, exclude_history=True: (writes.append((t, exclude_history)), True)[1]), \
                    mock.patch.object(inject, "clipboard_sequence", side_effect=[1, 1, 1, 2, 2, 2, 2]):
                self.assertTrue(inject.paste("first", restore_clipboard=True))
                self.assertTrue(inject.paste("second", restore_clipboard=True))
                for t in threading.enumerate():
                    if t.name == "clipboard-restore":
                        t.join(timeout=5.0)
            self.assertEqual(writes, [("first", True), ("second", True), ("secret", True)])

            # Failed set_clipboard_text rolls back _BORROWED.owed when initiated
            inject.take_warnings()
            with mock.patch.object(inject, "resolve", return_value=inject.Target("Notepad", "notepad.exe")), \
                    mock.patch.object(inject, "get_clipboard_text", return_value="secret"), \
                    mock.patch.object(inject, "set_clipboard_text", return_value=False):
                self.assertFalse(inject.paste("new", restore_clipboard=True))
            self.assertIsNone(inject._BORROWED.owed)
            inject.take_warnings()

            # Held modifiers block SendInput cleanly
            user32.GetAsyncKeyState.return_value = -32768
            with mock.patch.object(inject, "resolve", return_value=inject.Target("Notepad", "notepad.exe")), \
                    mock.patch.object(inject, "get_clipboard_text", return_value=None), \
                    mock.patch.object(inject, "set_clipboard_text", return_value=True), \
                    mock.patch.object(inject, "_wait_for_modifiers_release", return_value=False), \
                    mock.patch.object(inject, "_send") as sent:
                self.assertFalse(inject.paste("hello", restore_clipboard=False))
            sent.assert_not_called()
            user32.GetAsyncKeyState.return_value = 0

            # EmptyClipboard failure + partial exclusion failure cleanup + OpenClipboard retries
            self.assertTrue(hasattr(inject._UNION, "mi"))
            user32.OpenClipboard.reset_mock()
            user32.OpenClipboard.side_effect = [0, 0, 1]
            user32.EmptyClipboard.return_value = 0
            with mock.patch.object(inject.ctypes, "memmove"), \
                    mock.patch.object(inject.time, "sleep"):
                self.assertFalse(inject.set_clipboard_text("x", exclude_history=False))
            self.assertEqual(user32.OpenClipboard.call_count, 3)

            user32.OpenClipboard.side_effect = None
            user32.OpenClipboard.return_value = 1
            user32.EmptyClipboard.return_value = 1
            user32.EmptyClipboard.reset_mock()
            with mock.patch.object(inject.ctypes, "memmove"), \
                    mock.patch.object(inject, "_exclude_from_history", return_value=False):
                self.assertFalse(inject.set_clipboard_text("x", exclude_history=True))
            self.assertEqual(user32.EmptyClipboard.call_count, 2)

            # _process_name retries on ERROR_INSUFFICIENT_BUFFER (122)
            calls = []

            def query(_h, _f, buf, sz_ptr):
                calls.append(sz_ptr._obj.value)
                if len(calls) == 1:
                    ctypes.set_last_error(inject.ERROR_INSUFFICIENT_BUFFER)
                    return 0
                buf.value = "C:\\Apps\\app.exe"
                return 1

            kernel32.OpenProcess.return_value = 7
            kernel32.QueryFullProcessImageNameW.side_effect = query
            with mock.patch.object(inject, "_pid_of", return_value=99):
                self.assertEqual(inject._process_name(0x10), "app.exe")
            self.assertEqual(calls, [1024, 2048])

            # target_problem allows hwndFocus == 0 for terminal/editor/browser hosts
            user32.GetWindowThreadProcessId.return_value = 42
            user32.GetGUIThreadInfo.return_value = 1
            with mock.patch.object(inject, "classify",
                                   return_value=inject.Target("Chrome_WidgetWin_1", "chrome.exe")):
                self.assertEqual(inject.target_problem(0x10), "")
            with mock.patch.object(inject, "classify",
                                   return_value=inject.Target("Notepad", "notepad.exe")):
                self.assertEqual(inject.target_problem(0x10), "not_pasted")

            # _restore_worker retries and warns on persistent failure
            inject.take_warnings()
            with mock.patch.object(inject, "RESTORE_DELAY_SEC", 0.0), \
                    mock.patch.object(inject, "resolve", return_value=inject.Target("Notepad", "notepad.exe")), \
                    mock.patch.object(inject, "get_clipboard_text", return_value="old"), \
                    mock.patch.object(inject, "clipboard_sequence", return_value=5), \
                    mock.patch.object(inject, "set_clipboard_text", side_effect=[True, False, False, False]), \
                    mock.patch.object(inject.time, "sleep"):
                self.assertTrue(inject.paste("new", restore_clipboard=True))
                for t in threading.enumerate():
                    if t.name == "clipboard-restore":
                        t.join(timeout=5.0)
            self.assertIn("could not put your clipboard back", inject.take_warnings())

            # paste("") compatibility
            with mock.patch.object(inject, "resolve", return_value=inject.Target("Notepad", "notepad.exe")), \
                    mock.patch.object(inject, "_send", return_value=0) as sent:
                self.assertTrue(inject.paste(""))
                sent.assert_not_called()

            # bring_forward returns False immediately without sleeping when OS refuses
            user32.IsWindow.return_value = 1
            user32.IsIconic.return_value = 0
            user32.SetForegroundWindow.return_value = 0
            user32.GetForegroundWindow.return_value = 0x99
            with mock.patch.object(inject.time, "sleep", side_effect=AssertionError("slept")):
                self.assertFalse(inject.bring_forward(0x42, wait=0.3))

    def test_group2_windows_security_hardening(self):
        from flow import landing

        # SEC-07: strip_unsafe_controls removes ESC, CSI, NUL, C0/DEL while preserving tab/LF/CR
        raw = "a\x00b\x1b[201~c\x1b]52;c;YQ==\x07d\x9be\x7ff\t\n\r"
        self.assertEqual(landing.strip_unsafe_controls(raw), "ab[201~c]52;c;YQ==def\t\n\r")

        with _mock_win32_modules() as (_hotkey, inject, dlls):
            user32 = dlls["user32"]
            # SEC-07: terminal/editor sync & browser web-terminal / elevated target
            for proc in ("wsl.exe", "ubuntu.exe", "debian.exe", "kali.exe",
                         "mobaxterm.exe", "securecrt.exe", "ttermpro.exe", "rio.exe"):
                self.assertIn(proc, inject.TERMINAL_PROCESSES)
            self.assertIn("kiro.exe", inject.EDITOR_HOSTS)
            for proc in ("alacritty.exe", "wezterm-gui.exe", "kitty.exe", "ghostty.exe",
                         "warp.exe", "tabby.exe", "hyper.exe", "mintty.exe"):
                self.assertIn(proc, inject._MULTI_SHELL_HOSTS)
            self.assertEqual(
                inject.prepare("echo \x1b[201~hi\x00\n", inject.Target("ConsoleWindowClass", "wsl.exe")),
                ("echo [201~hi", ""),
            )
            with mock.patch.object(inject, "_process_name", return_value="chrome.exe"), \
                    mock.patch.object(inject, "window_title", return_value="GitHub Codespaces - Google Chrome"), \
                    mock.patch.object(inject, "owned_by_flow", return_value=False):
                browser_term = inject.classify(0x77)
            self.assertTrue(browser_term.hosts_terminal)
            self.assertEqual(inject.prepare("ls\n", browser_term), ("ls", ""))
            with mock.patch.object(inject, "_process_name", return_value=""), \
                    mock.patch.object(inject, "owned_by_flow", return_value=False):
                elevated = inject.classify(0x88)
            self.assertTrue(elevated.hosts_terminal)
            self.assertEqual(inject.prepare("ls\n", elevated), ("ls", ""))

            # SEC-08: ES_PASSWORD on Edit control returns landing.SECURE_INPUT
            user32.GetWindowThreadProcessId.return_value = 42
            user32.GetGUIThreadInfo.return_value = 1
            user32.GetWindowLongW.return_value = inject.ES_PASSWORD | 0x50010000

            def fill_edit(_hwnd, buf, _size):
                buf.value = "Edit"
                return 4

            with mock.patch.object(user32, "GetClassNameW", side_effect=fill_edit):
                self.assertEqual(inject.target_problem(0x10), landing.SECURE_INPUT)

            # SEC-10: focus change during _wait_for_modifiers_release() aborts Backspace, Ctrl-V, and Return
            editor = inject.Target("Notepad", "notepad.exe")
            changed = inject.Target("Chrome_WidgetWin_1", "chrome.exe", stale=True)
            inject.take_warnings()
            with mock.patch.object(inject, "resolve", side_effect=[editor, changed]), \
                    mock.patch.object(inject, "_wait_for_modifiers_release", return_value=True), \
                    mock.patch.object(inject, "_send") as sent:
                self.assertFalse(inject.paste("", hwnd=0x22, remove="old"))
            sent.assert_not_called()
            self.assertIn("target window changed", inject.take_warnings()[0])

            inject.take_warnings()
            with mock.patch.object(inject, "resolve", side_effect=[editor, changed]), \
                    mock.patch.object(inject, "get_clipboard_text", return_value=None), \
                    mock.patch.object(inject, "set_clipboard_text", return_value=True), \
                    mock.patch.object(inject, "_wait_for_modifiers_release", return_value=True), \
                    mock.patch.object(inject, "_send") as sent:
                self.assertFalse(inject.paste("hello", hwnd=0x22, restore_clipboard=False))
            sent.assert_not_called()
            self.assertIn("target window changed", inject.take_warnings()[0])

            inject.take_warnings()
            with mock.patch.object(inject, "resolve", side_effect=[editor, editor, changed]), \
                    mock.patch.object(inject, "get_clipboard_text", return_value=None), \
                    mock.patch.object(inject, "set_clipboard_text", return_value=True), \
                    mock.patch.object(inject, "_wait_for_modifiers_release", return_value=True), \
                    mock.patch.object(inject, "clipboard_sequence", return_value=1), \
                    mock.patch.object(inject.time, "sleep"), \
                    mock.patch.object(inject, "_send", side_effect=lambda *e: len(e)) as sent:
                self.assertTrue(inject.paste("hello", hwnd=0x22, submit=True, restore_clipboard=False))
            self.assertEqual(sent.call_count, 1)
            self.assertIn("not submitted: the window changed after the paste", inject.take_warnings()[0])

            # SEC-11: clipboard_sequence change during _borrow() triggers re-read
            inject.take_warnings()
            inject._release()
            with mock.patch.object(inject, "RESTORE_DELAY_SEC", 0.0), \
                    mock.patch.object(inject, "resolve", return_value=editor), \
                    mock.patch.object(inject, "clipboard_sequence", side_effect=[10, 11, 12, 12]), \
                    mock.patch.object(inject, "clipboard_formats",
                                      side_effect=[[inject.CF_UNICODETEXT], [inject.CF_DIB]]), \
                    mock.patch.object(inject, "get_clipboard_text", side_effect=["stale", "newer"]), \
                    mock.patch.object(inject, "set_clipboard_text", return_value=True) as put, \
                    mock.patch.object(inject, "_send", side_effect=lambda *e: len(e)):
                self.assertTrue(inject.paste("payload", restore_clipboard=True))
                for t in threading.enumerate():
                    if t.name == "clipboard-restore":
                        t.join(timeout=5.0)
            self.assertEqual(put.call_args_list[-1].args[0], "newer")
            self.assertIn("an image", inject.take_warnings()[0])


if __name__ == "__main__":
    unittest.main()
