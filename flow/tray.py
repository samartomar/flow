"""A notification-area icon, so Flow can be out of the way without being lost.

The need, in the owner's words: "there are times where i wanted to dictate but at the
same time i wanted to see but i don't want it to keep it on my screen". The overlay can
already be parked off the desktop — `ui.park` does it — and parking alone is a trap. A
Flow with no window and no icon is a process you cannot reach, cannot configure and
cannot quit except through Task Manager, which is invariant 4's problem wearing a
different hat: hidden must not mean gone.

So hiding gets an icon, and the icon is the way back.

**Win32 through ctypes, no new dependency** (R16 holds at three). `Shell_NotifyIconW`
needs a window to send its click messages to, and Tk will not give us one — its window
procedure is Tcl's, and subclassing it to intercept a custom message would put our code
on the path of every event Tk handles. So this creates its own **message-only window**
(`HWND_MESSAGE`), which has no pixels, never draws and exists purely to receive.

**It runs its own message loop on its own thread**, for the same reason. `GetMessageW`
blocks, and Tk's loop is not ours to block. The two never touch: the window procedure
runs on this thread, and everything it learns is put on a `queue.Queue` that the UI
drains from its own frame pump. Nothing here calls into Tk, which is the rule that makes
threading here safe rather than merely tested.

**Flow's own icon since 2026-09-23** (decisions.md, "Flow gets an icon") — the pill's
level bars ending in a text cursor, `flow/assets/flow.ico`. It was the stock
`IDI_APPLICATION` until Flow had artwork, and that stays the fallback for a package
unpacked without its assets.
"""

import copy
import ctypes
import queue
import sys
import threading
from ctypes import wintypes

from . import ICON
from .tray_icons import icon_resource

#: What the icon puts on the queue. Strings rather than callbacks, because the callback
#: would then run on this module's thread — and the one rule here is that nothing this
#: file owns ever touches Tk.
SHOW = "show"
QUIT = "quit"
#: Open Flow Home — the window for everything that is not talking.
HOME = "home"
#: Paste the last thing a Send handed over, again (decisions.md 2026-09-23, "History").
PASTE_LAST = "paste_last"
RESTART = "restart"
REPORT = "report"
OPEN_NOTES = "open_notes"
SETTINGS = "settings"
MICROPHONE = "microphone"
HIDE_HOUR = "hide_hour"

#: The message the shell sends us for every click on the icon. `WM_APP` and above are
#: reserved for an application's own use, which is exactly what this is.
_WM_APP = 0x8000
_WM_TRAY = _WM_APP + 1
_WM_TOAST_SHOW = _WM_APP + 2
_WM_TOAST_HIDE = _WM_APP + 3
_WM_STOP = _WM_APP + 4
_WM_HEALTH_SYNC = _WM_APP + 5
_WM_BALLOON_SYNC = _WM_APP + 6

#: Menu command ids. Any positive int the popup can return; they mean nothing outside it.
_ID_SHOW = 1
_ID_QUIT = 2
_ID_HOME = 3
_ID_PASTE_LAST = 4
_ID_FIX = 5
_ID_REPORT = 6
_ID_OPEN_NOTES = 7
_ID_SETTINGS = 8
_ID_MICROPHONE = 9
_ID_HIDE_HOUR = 10
_ID_TOAST_REPORT = 1001
_ID_TOAST_RESTART = 1002

_WM_DESTROY = 0x0002
_WM_RBUTTONUP = 0x0205
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_COMMAND = 0x0111
_NIN_BALLOONUSERCLICK = 0x0405

_NIM_ADD, _NIM_MODIFY, _NIM_DELETE = 0x0, 0x1, 0x2
_NIF_MESSAGE, _NIF_ICON, _NIF_TIP, _NIF_INFO = 0x1, 0x2, 0x4, 0x10
_NIIF_WARNING, _NIIF_ERROR = 0x2, 0x3
_IDI_APPLICATION = 32512
_IMAGE_ICON = 1
_LR_SHARED = 0x8000
_LR_LOADFROMFILE = 0x10
_SM_CXSMICON = 49
_HWND_MESSAGE = -3
_MF_STRING = 0x0
_MF_GRAYED = 0x1
_MF_POPUP = 0x10
_MF_SEPARATOR = 0x0800
_MF_CHECKED = 0x8
_TPM_RETURNCMD = 0x0100
_TPM_RIGHTBUTTON = 0x0002
_WS_POPUP = 0x80000000
_WS_CHILD = 0x40000000
_WS_VISIBLE = 0x10000000
_WS_EX_TOPMOST = 0x8
_WS_EX_TOOLWINDOW = 0x80
_WM_SETFONT = 0x0030
_SPI_GETWORKAREA = 0x0030
_DEFAULT_GUI_FONT = 17

_LRESULT = ctypes.c_ssize_t

#: **Defined only on Windows, because `ctypes.WINFUNCTYPE` exists only there.**
#:
#: Everything else in this file reaches Win32 from inside a function, so it was safe to
#: import anywhere and inert off Windows — which is what `available()` promises and what
#: every caller relies on. These two were the exception: a callback type built at module
#: scope, and the structure that embeds it in a field list evaluated at class-definition
#: time. Importing this module on a Mac therefore raised `AttributeError: module
#: 'ctypes' has no attribute 'WINFUNCTYPE'` before a single line of it could run.
#:
#: The cost was out of all proportion to the cause. `ui.py` imports `tray`
#: unconditionally, so the failure was not "no tray icon on a Mac" — it was **every test
#: that touches `flow.ui` erroring on import**: 208 of them, one root cause, and a macOS
#: CI leg that had never been green. Found by that leg on 2026-09-01.
#:
#: A `getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)` fallback would also import, and
#: is refused: it would manufacture a callback type with the wrong calling convention and
#: keep it in a variable named for the right one, so the next person to use it off
#: Windows gets a crash somewhere else entirely. Nothing off Windows may have these,
#: because nothing off Windows may use them.
if sys.platform == "win32":
    _WNDPROC = ctypes.WINFUNCTYPE(
        _LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]


class _NOTIFYICONDATAW(ctypes.Structure):
    """The shell's icon record.

    `szTip` is 128 wide characters in every version since Windows 2000 and `cbSize` is
    how the shell knows which layout it is being handed — so it is `sizeof` this struct
    and never a number typed in.
    """

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", wintypes.BYTE * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


_DLLS: dict[str, object] = {}
_DECLARED = False


def _dll(name: str):
    handle = _DLLS.get(name)
    if handle is None:
        handle = ctypes.WinDLL(name, use_last_error=True)
        _DLLS[name] = handle
    return handle


def _declare() -> tuple[object, object, object, object]:
    """Give private WinDLL handles full 64-bit signatures without mutating `ctypes.windll`.

    Without this every call is assumed to return `c_int`, and a 64-bit `HWND` or `HMENU`
    does not fit in one: `CreateWindowExW` came back as `OverflowError: int too long to
    convert` from inside the tray thread, where nothing was watching.
    """
    global _DECLARED
    u = _dll("user32")
    g = _dll("gdi32")
    k = _dll("kernel32")
    s = _dll("shell32")
    if _DECLARED:
        return u, g, k, s
    g.GetStockObject.argtypes = [ctypes.c_int]
    g.GetStockObject.restype = wintypes.HANDLE
    k.GetModuleHandleW.restype = wintypes.HINSTANCE
    k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    s.Shell_NotifyIconW.restype = wintypes.BOOL
    s.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    u.RegisterClassExW.restype = wintypes.ATOM
    u.RegisterClassExW.argtypes = [ctypes.c_void_p]
    u.UnregisterClassW.restype = wintypes.BOOL
    u.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    u.DefWindowProcW.restype = _LRESULT
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM]
    u.LoadImageW.restype = wintypes.HANDLE
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                             ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.CreateIconFromResourceEx.restype = wintypes.HICON
    u.CreateIconFromResourceEx.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    u.GetSystemMetrics.restype = ctypes.c_int
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.DestroyIcon.restype = wintypes.BOOL
    u.DestroyIcon.argtypes = [wintypes.HICON]
    u.CreatePopupMenu.restype = wintypes.HMENU
    u.CreatePopupMenu.argtypes = []
    u.AppendMenuW.restype = wintypes.BOOL
    u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    u.DestroyMenu.restype = wintypes.BOOL
    u.DestroyMenu.argtypes = [wintypes.HMENU]
    u.GetCursorPos.restype = wintypes.BOOL
    u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u.SetForegroundWindow.restype = wintypes.BOOL
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.TrackPopupMenu.restype = wintypes.BOOL
    u.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                 wintypes.LPVOID]
    u.ShowWindow.restype = wintypes.BOOL
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.UpdateWindow.restype = wintypes.BOOL
    u.UpdateWindow.argtypes = [wintypes.HWND]
    u.GetMessageW.restype = ctypes.c_int
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                              wintypes.UINT, wintypes.UINT]
    u.TranslateMessage.restype = wintypes.BOOL
    u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DispatchMessageW.restype = _LRESULT
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DestroyWindow.restype = wintypes.BOOL
    u.DestroyWindow.argtypes = [wintypes.HWND]
    u.PostMessageW.restype = wintypes.BOOL
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                               wintypes.WPARAM, wintypes.LPARAM]
    u.SendMessageW.restype = _LRESULT
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                               wintypes.WPARAM, wintypes.LPARAM]
    u.PostQuitMessage.restype = None
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.GetSysColorBrush.restype = wintypes.HBRUSH
    u.GetSysColorBrush.argtypes = [ctypes.c_int]
    u.SystemParametersInfoW.restype = wintypes.BOOL
    u.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT,
                                        wintypes.LPVOID, wintypes.UINT]
    if hasattr(u, "GetDpiForWindow"):
        u.GetDpiForWindow.restype = wintypes.UINT
        u.GetDpiForWindow.argtypes = [wintypes.HWND]
    _DECLARED = True
    return u, g, k, s


def _user32():
    return _declare()[0]


def _gdi32():
    return _declare()[1]


def _kernel32():
    return _declare()[2]


class Tray:
    """One notification-area icon, or nothing at all if the shell refuses.

    Every failure is reported rather than raised. A tray icon is a convenience on top of
    a working app, and an app that will not start because the notification area was busy
    would be a worse trade than an app with no icon — `start()` answers False and the
    caller keeps the pill on screen, which is the state everybody had before this file.
    """

    def __init__(self, title: str = "Flow", events: queue.Queue | None = None) -> None:
        self.title = title
        #: What the icon's clicks arrive on. Owned by the caller when it passes one, so
        #: a UI can drain this and its own events from the same place.
        self.events: queue.Queue = events if events is not None else queue.Queue()
        self.hwnd = 0
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._ok = False
        #: The window procedure, kept alive here on purpose. ctypes callbacks are garbage
        #: like anything else, and one collected while Windows still holds its address is
        #: an access violation in a thread nobody is watching.
        self._proc = _WNDPROC(self._on_message)
        self._class = f"FlowTray{id(self):x}"
        #: The loaded base or health icon, which is ours to destroy; 0 for a stock icon.
        self._hicon = 0
        self._current_icon = 0
        self._lock = threading.RLock()
        self.health = "ready"
        self.failure = None
        self.mic_name = ""
        self.agent_name = ""
        self.pill_visible = True
        self._notification_code = ""
        self._notification_action = ""
        self._pending_balloon: tuple[str, str, int] | None = None
        self._toast_hwnd = 0

    def _get_lock(self) -> threading.RLock:
        return self.__dict__.setdefault("_lock", threading.RLock())

    def _on_tray_thread(self) -> bool:
        thread = self.__dict__.get("_thread")
        return thread is None or not thread.is_alive() or threading.current_thread() is thread

    # -- the thread that owns the window ------------------------------------

    def start(self) -> bool:
        """Put the icon in the notification area. Returns whether it is actually there.

        Blocks until the answer is known — at most a moment, and worth waiting for: a
        caller that hid its window on the strength of an icon that never appeared would
        have hidden it for good.
        """
        if self._thread is not None:
            return self._ok
        self._thread = threading.Thread(target=self._serve, name="flow-tray",
                                        daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)
        return self._ok

    def stop(self) -> None:
        """Take the icon away. Safe to call twice, and safe to call if it never worked."""
        hwnd = self.hwnd
        if not hwnd:
            return
        thread = self.__dict__.get("_thread")
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            try:
                _user32().PostMessageW(hwnd, _WM_STOP, 0, 0)
            except OSError:
                pass
            thread.join(timeout=2.0)
        else:
            self._teardown_on_thread()
        self.hwnd = 0
        self._thread = None

    def _teardown_on_thread(self) -> None:
        user32 = _user32()
        try:
            self._destroy_stopped_toast()
            if self.hwnd:
                _shell().Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(self._icon_data()))
                user32.DestroyWindow(self.hwnd)
                user32.UnregisterClassW(self._class, _kernel32().GetModuleHandleW(None))
            with self._get_lock():
                if self._hicon:
                    user32.DestroyIcon(self._hicon)
                    self._hicon = 0
                self._current_icon = 0
        except OSError:
            pass
        self.hwnd = 0

    def _icon_data(self, with_icon: bool = False) -> _NOTIFYICONDATAW:
        with self._get_lock():
            title = self.title
            if with_icon:
                self._current_icon = self._load_icon()
            hicon = self._current_icon
        data = _NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        data.hWnd = self.hwnd
        data.uID = 1
        data.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
        data.uCallbackMessage = _WM_TRAY
        data.hIcon = hicon
        data.szTip = title
        return data

    def _load_icon(self):
        """Flow's icon at the tray's own size, or the stock one if it will not load.

        Asked for at `SM_CXSMICON` — 16 px at 100% display scaling, 20, 24 and 32 at
        125, 150 and 200% — because `flow.ico` carries each of those drawn on whole
        pixels (`scripts/make_icon.py`), and one scaled by the shell smears. Loaded from
        the file, so not `LR_SHARED`: the handle is ours, and `stop` destroys it.
        """
        u = _user32()
        side = u.GetSystemMetrics(_SM_CXSMICON) or 16
        if ICON.is_file():
            handle = u.LoadImageW(None, str(ICON), _IMAGE_ICON, side, side,
                                  _LR_LOADFROMFILE)
            if handle:
                with self._get_lock():
                    self._hicon = handle
                return handle
        # `MAKEINTRESOURCE`: a stock icon is identified by an integer squeezed into a
        # string pointer, which is what `LPCWSTR(id)` builds here.
        return u.LoadImageW(None, wintypes.LPCWSTR(_IDI_APPLICATION), _IMAGE_ICON, 0, 0,
                            _LR_SHARED)

    _HEALTH_WORD = {
        "ready": "Ready", "listening": "Listening", "working": "Working",
        "needs_you": "Needs you", "stopped": "Stopped",
    }
    _CAUSE_WORD = {
        "permission_off": "permission off",
        "mic_silent": "microphone silent",
        "mic_gone": "microphone blocked",
        "secure_input": "secure input",
        "key_helper_exited": "shortcut stopped",
        "core_crashed": "dictation stopped",
        "cli_missing": "agent unavailable",
        "model_missing": "speech model missing",
        "not_pasted": "not pasted",
        "download_stalled": "download stalled",
    }

    def _load_health_icon(self):
        u = _user32()
        with self._get_lock():
            if self._hicon:
                u.DestroyIcon(self._hicon)
                self._hicon = 0
            health = self.health
        side = u.GetSystemMetrics(_SM_CXSMICON) or 16
        data = icon_resource(health, _windows_theme(), side)
        buffer = ctypes.create_string_buffer(data)
        handle = u.CreateIconFromResourceEx(
            buffer, len(data), True, 0x00030000, side, side, 0)
        if handle:
            with self._get_lock():
                self._hicon = handle
            return handle
        return self._load_icon()

    def _apply_health_sync(self) -> None:
        hicon = self._load_health_icon()
        with self._get_lock():
            self._current_icon = hicon
        data = self._icon_data()
        _shell().Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(data))

    def _apply_balloon_sync(self) -> None:
        with self._get_lock():
            pending = self.__dict__.get("_pending_balloon")
            self._pending_balloon = None
        if pending is None:
            return
        info, title, flags = pending
        data = self._icon_data()
        data.uFlags |= _NIF_INFO
        data.szInfo = info
        data.szInfoTitle = title
        data.dwInfoFlags = flags
        _shell().Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(data))

    def set_health(self, health: str, failure: dict | None = None) -> None:
        """Show one of the five states in the icon, tooltip and menu."""
        if health not in self._HEALTH_WORD:
            raise ValueError(f"unknown health: {health}")
        cause = self._CAUSE_WORD.get(failure.get("code", ""), "") if failure else ""
        with self._get_lock():
            self.health = health
            self.failure = failure
            self.title = f"Flow: {cause or self._HEALTH_WORD[health]}"
        if self._on_tray_thread():
            self._apply_health_sync()
        else:
            hwnd = self.hwnd
            if hwnd:
                _user32().PostMessageW(hwnd, _WM_HEALTH_SYNC, 0, 0)

    def notify(self, failure: dict) -> None:
        """Show a cause-only notification, with two independent actions for a crash."""
        code = failure["code"]
        with self._get_lock():
            if code == "core_crashed" and code == self._notification_code:
                return
            was_crashed = self._notification_code == "core_crashed"
            self._notification_code = code
            self._notification_action = failure["fix"]["action"]
            health_word = self._HEALTH_WORD[self.health]
            if code != "core_crashed":
                self._pending_balloon = (
                    failure["sentence"], f"Flow: {health_word}", _NIIF_WARNING)
        hwnd = self.hwnd
        if was_crashed and code != "core_crashed":
            if hwnd:
                _user32().PostMessageW(hwnd, _WM_TOAST_HIDE, 0, 0)
        if code == "core_crashed":
            if hwnd:
                _user32().PostMessageW(hwnd, _WM_TOAST_SHOW, 0, 0)
            return
        if self._on_tray_thread():
            self._apply_balloon_sync()
        elif hwnd:
            _user32().PostMessageW(hwnd, _WM_BALLOON_SYNC, 0, 0)

    def withdraw(self, code: str) -> None:
        with self._get_lock():
            if code != self._notification_code:
                return
            self._notification_code = self._notification_action = ""
            if code != "core_crashed":
                self._pending_balloon = ("", "", 0)
        hwnd = self.hwnd
        if code == "core_crashed":
            if hwnd:
                _user32().PostMessageW(hwnd, _WM_TOAST_HIDE, 0, 0)
        elif self._on_tray_thread():
            self._apply_balloon_sync()
        elif hwnd:
            _user32().PostMessageW(hwnd, _WM_BALLOON_SYNC, 0, 0)

    def _destroy_stopped_toast(self) -> None:
        hwnd = getattr(self, "_toast_hwnd", 0)
        if hwnd:
            _user32().DestroyWindow(hwnd)
            self._toast_hwnd = 0

    def _create_stopped_toast(self) -> None:
        """Create a native topmost toast on the tray thread, never with dictated text."""
        self._destroy_stopped_toast()
        u = _user32()
        dpi = u.GetDpiForWindow(self.hwnd) if hasattr(u, "GetDpiForWindow") else 96
        scale = (dpi or 96) / 96
        size = lambda value: round(value * scale)
        width, height = size(364), size(166)
        work = wintypes.RECT()
        u.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(work), 0)
        x, y = work.right - width - size(12), work.bottom - height - size(60)
        toast = u.CreateWindowExW(
            _WS_EX_TOPMOST | _WS_EX_TOOLWINDOW, getattr(self, "_class", "FlowTray"),
            "Flow", _WS_POPUP, x, y, width, height, None, None, None, None)
        if not toast:
            return
        self._toast_hwnd = toast
        font = _gdi32().GetStockObject(_DEFAULT_GUI_FONT)
        controls = []
        for text, left, top, w, h in (
                ("Flow", 16, 10, 332, 18),
                ("Dictation has stopped", 16, 34, 332, 22),
                ("Holding your shortcut does nothing until it restarts.", 16, 61, 332, 38)):
            controls.append(u.CreateWindowExW(
                0, "Static", text, _WS_CHILD | _WS_VISIBLE,
                size(left), size(top), size(w), size(h), toast, None, None, None))
        for text, command, left in (("Report the crash…", _ID_TOAST_REPORT, 16),
                                    ("Restart dictation", _ID_TOAST_RESTART, 188)):
            controls.append(u.CreateWindowExW(
                0, "Button", text, _WS_CHILD | _WS_VISIBLE,
                size(left), size(116), size(160), size(32), toast,
                wintypes.HMENU(command), None, None))
        for control in controls:
            if control:
                u.SendMessageW(control, _WM_SETFONT, font, 1)
        u.ShowWindow(toast, 1)
        u.UpdateWindow(toast)

    def _serve(self) -> None:
        """Register, create, add the icon, then pump messages until the window dies."""
        try:
            self._ok = self._build()
        except OSError:
            self._ok = False
        finally:
            self._ready.set()
        if not self._ok:
            return
        msg = wintypes.MSG()
        user32 = _user32()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _build(self) -> bool:
        user32, _gdi32_h, kernel32, shell32 = _declare()
        cls = _WNDCLASSEXW()
        cls.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        cls.lpfnWndProc = self._proc
        cls.hInstance = kernel32.GetModuleHandleW(None)
        cls.hbrBackground = user32.GetSysColorBrush(5)
        cls.lpszClassName = self._class
        if not user32.RegisterClassExW(ctypes.byref(cls)):
            return False
        # `HWND_MESSAGE` as the parent: a window with no pixels, no place on the desktop
        # and no chance of being shown by accident. It exists to be sent to.
        self.hwnd = user32.CreateWindowExW(
            0, self._class, self.title, 0, 0, 0, 0, 0,
            wintypes.HWND(_HWND_MESSAGE), None, cls.hInstance, None)
        if not self.hwnd:
            user32.UnregisterClassW(self._class, cls.hInstance)
            return False
        ok = bool(shell32.Shell_NotifyIconW(
            _NIM_ADD, ctypes.byref(self._icon_data(with_icon=True))))
        if not ok:
            with self._get_lock():
                if self._hicon:
                    user32.DestroyIcon(self._hicon)
                    self._hicon = 0
                self._current_icon = 0
            user32.DestroyWindow(self.hwnd)
            self.hwnd = 0
            user32.UnregisterClassW(self._class, cls.hInstance)
            return False
        return True

    # -- what the shell tells us --------------------------------------------

    def _on_message(self, hwnd, message, wparam, lparam) -> int:
        """The window procedure. Runs on this module's thread and never touches Tk.

        Everything it decides goes on the queue; the UI acts on it from its own loop.
        """
        if message == _WM_STOP:
            self._teardown_on_thread()
            return 0
        if message == _WM_HEALTH_SYNC:
            try:
                self._apply_health_sync()
            except Exception as exc:  # pragma: no cover - belt for a callback
                print(f"flow: tray health failed: {exc}", file=sys.stderr, flush=True)
            return 0
        if message == _WM_BALLOON_SYNC:
            try:
                self._apply_balloon_sync()
            except Exception as exc:  # pragma: no cover - belt for a callback
                print(f"flow: tray balloon failed: {exc}", file=sys.stderr, flush=True)
            return 0
        if message in (_WM_TOAST_SHOW, _WM_TOAST_HIDE) or (
                message == _WM_COMMAND and hwnd == getattr(self, "_toast_hwnd", 0)):
            try:
                if message == _WM_TOAST_SHOW:
                    self._create_stopped_toast()
                elif message == _WM_TOAST_HIDE:
                    self._destroy_stopped_toast()
                else:
                    command = wparam & 0xFFFF
                    if command in (_ID_TOAST_REPORT, _ID_TOAST_RESTART):
                        self.events.put(REPORT if command == _ID_TOAST_REPORT else RESTART)
                        with self._get_lock():
                            code = self._notification_code
                        self.withdraw(code)
            except Exception as exc:  # pragma: no cover - belt for a callback
                print(f"flow: tray toast failed: {exc}", file=sys.stderr, flush=True)
            return 0
        if message == _WM_TRAY:
            event = lparam & 0xFFFF
            try:
                if event in (_WM_LBUTTONUP, _WM_LBUTTONDBLCLK):
                    self.events.put(SHOW)
                elif event == _WM_RBUTTONUP:
                    self._popup()
                elif event == _NIN_BALLOONUSERCLICK:
                    with self._get_lock():
                        action = self._notification_action
                        code = self._notification_code
                    if action:
                        self.events.put("fix:" + action)
                        self.withdraw(code)
            except Exception as exc:  # pragma: no cover - belt for a callback
                # Nothing may escape a ctypes callback: Windows called us, and an
                # exception unwinding into its stack is undefined at best. Printed
                # rather than swallowed, because a tray that silently stops answering
                # is the failure this file exists to prevent.
                print(f"flow: tray click failed: {exc}", file=sys.stderr, flush=True)
            return 0
        if message == _WM_DESTROY:
            if hwnd == getattr(self, "_toast_hwnd", 0):
                self._toast_hwnd = 0
            elif hwnd == self.hwnd:
                _user32().PostQuitMessage(0)
            return 0
        return _user32().DefWindowProcW(
            wintypes.HWND(hwnd), wintypes.UINT(message),
            wintypes.WPARAM(wparam), wintypes.LPARAM(lparam))

    def _popup(self) -> None:
        """Show the complete menu; its command becomes one UI-queue event."""
        user32 = _user32()
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        microphones = None
        attached = False
        with self._get_lock():
            health = self.health
            failure = copy.deepcopy(self.failure) if self.failure else None
            mic_name = getattr(self, "mic_name", "")
            agent_name = getattr(self, "agent_name", "")
            pill_visible = getattr(self, "pill_visible", True)
        try:
            stopped = health == "stopped"
            if stopped:
                heading = "Dictation has stopped"
            elif failure:
                heading = self._CAUSE_WORD.get(failure["code"],
                                               self._HEALTH_WORD[health]).capitalize()
            else:
                heading = self._HEALTH_WORD[health]
            user32.AppendMenuW(menu, _MF_STRING | _MF_GRAYED, 0, heading)
            details = " · ".join(value for value in (mic_name, agent_name) if value)
            if details and not failure:
                user32.AppendMenuW(menu, _MF_STRING | _MF_GRAYED, 0, details)
            if failure and not stopped:
                user32.AppendMenuW(menu, _MF_STRING | _MF_GRAYED, 0,
                                   failure["sentence"])
            if failure is not None:
                user32.AppendMenuW(menu, _MF_STRING, _ID_FIX,
                                   failure["fix"]["label"])
                if failure["code"] == "core_crashed":
                    user32.AppendMenuW(menu, _MF_STRING, _ID_REPORT, "Report the crash…")
            user32.AppendMenuW(menu, _MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, _MF_STRING, _ID_HOME, "Open Flow")
            if not stopped:
                user32.AppendMenuW(menu, _MF_STRING, _ID_OPEN_NOTES,
                                   "Open notes\tAlt+Shift+S")
                user32.AppendMenuW(menu, _MF_STRING, _ID_PASTE_LAST,
                                   "Paste last\tAlt+Shift+Z")
                show_flags = _MF_STRING | (_MF_CHECKED if pill_visible else 0)
                user32.AppendMenuW(menu, show_flags, _ID_SHOW, "Show the pill")
                microphones = user32.CreatePopupMenu()
                if microphones:
                    if mic_name:
                        user32.AppendMenuW(microphones, _MF_STRING | _MF_GRAYED,
                                           0, mic_name)
                        user32.AppendMenuW(microphones, _MF_SEPARATOR, 0, None)
                    user32.AppendMenuW(microphones, _MF_STRING, _ID_MICROPHONE,
                                       "Choose microphone…")
                    attached = bool(user32.AppendMenuW(
                        menu, _MF_STRING | _MF_POPUP, microphones, "Microphone"))
                user32.AppendMenuW(menu, _MF_STRING, _ID_HIDE_HOUR,
                                   "Hide the pill for an hour")
            user32.AppendMenuW(menu, _MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, _MF_STRING, _ID_SETTINGS, "Settings")
            user32.AppendMenuW(menu, _MF_STRING, _ID_QUIT, "Quit Flow")
            point = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            user32.SetForegroundWindow(self.hwnd)
            chosen = user32.TrackPopupMenu(
                menu, _TPM_RETURNCMD | _TPM_RIGHTBUTTON,
                point.x, point.y, 0, self.hwnd, None)
            user32.PostMessageW(self.hwnd, 0, 0, 0)
        finally:
            if microphones and not attached:
                user32.DestroyMenu(microphones)
            user32.DestroyMenu(menu)
        events = {
            _ID_SHOW: SHOW, _ID_QUIT: QUIT, _ID_HOME: HOME,
            _ID_PASTE_LAST: PASTE_LAST, _ID_OPEN_NOTES: OPEN_NOTES,
            _ID_SETTINGS: SETTINGS, _ID_MICROPHONE: MICROPHONE,
            _ID_HIDE_HOUR: HIDE_HOUR, _ID_REPORT: REPORT,
        }
        if chosen in events:
            self.events.put(events[chosen])
        elif chosen == _ID_FIX and failure:
            action = failure["fix"]["action"]
            self.events.put(RESTART if action == "restart_dictation" else "fix:" + action)


class _ActionQueue:
    """Resolve tray-only actions on the UI thread, then preserve the legacy contract."""

    def __init__(self, events: queue.Queue, surface) -> None:
        self._events = events
        self._surface = surface

    def put(self, event) -> None:
        self._events.put(event)

    def empty(self) -> bool:
        return self._events.empty()

    @staticmethod
    def _surface_attr(surface, name: str):
        if name in getattr(surface, "__dict__", {}):
            return surface.__dict__[name]
        if hasattr(type(surface), name):
            return getattr(surface, name)
        return None

    def get_nowait(self):
        icon = self._surface_attr(self._surface, "_tray")
        snapshot = self._surface_attr(self._surface, "_snapshot") or {}
        if not isinstance(snapshot, dict):
            snapshot = {}
        hidden = bool(self._surface_attr(self._surface, "_hidden"))
        if icon is not None:
            with icon._get_lock():
                icon.pill_visible = snapshot.get("pill", {}).get("shown", not hidden)
                icon.mic_name = snapshot.get("mic", {}).get("name", "")
                icon.agent_name = snapshot.get("agent", {}).get("name", "")
        while True:
            event = self._events.get_nowait()
            if event == OPEN_NOTES:
                open_notes = self._surface_attr(self._surface, "_open_notes")
                if callable(open_notes):
                    open_notes()
                else:
                    open_home = self._surface_attr(self._surface, "_open_home")
                    if callable(open_home):
                        open_home("notes")
            elif event in (SETTINGS, MICROPHONE):
                open_home = self._surface_attr(self._surface, "_open_home")
                if callable(open_home):
                    open_home("settings")
            elif event == HIDE_HOUR:
                hide_hour = self._surface_attr(self._surface, "_hide_for_hour")
                if callable(hide_hour):
                    hide_hour()
                else:
                    hide_tray = self._surface_attr(self._surface, "hide_to_tray")
                    if callable(hide_tray):
                        hide_tray()
                if icon is not None:
                    with icon._get_lock():
                        icon.pill_visible = False
            else:
                return event


def bind(surface) -> None:
    """Add Windows tray actions without changing the shared pill's event loop."""
    if isinstance(surface._tray_events, _ActionQueue):
        return
    surface._tray_events = _ActionQueue(surface._tray_events, surface)


def _shell():
    return _declare()[3]


def _windows_theme() -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if value else "dark"
    except (OSError, ImportError):
        return "light"


def available() -> bool:
    """Whether this platform has a notification area at all.

    Windows-only by construction. macOS has a menu bar item and Linux has whatever the
    desktop environment offers, and neither is `Shell_NotifyIcon` — so this says no
    rather than pretending, and the caller keeps its window on screen.
    """
    return sys.platform == "win32"
