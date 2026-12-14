"""Window functions on a Mac: what `flow/inject.py` answers on Windows by window handle.

The pin, the tap's per-app landing, History's "went to" and Refine's sense of where the
words are going all ask the same six questions of a window: which one is in front, is it
still there, whose is it, what is it called, is it Flow's, and bring it forward. On
Windows the answer is an HWND. On a Mac it is the **window number** the window server
gives every window (`kCGWindowNumber`, what `CGWindowListCopyWindowInfo` lists), which
stays the same for the window's life, like an HWND.

- **Which window, whose, still there:** `CGWindowListCopyWindowInfo`. Needs no
  permission: numbers, owners and positions are public, only titles and pixels are not.
- **Its title, and bringing it forward:** Accessibility (`AXUIElement`), which Flow.app
  holds for the paste anyway. The AX window is matched to the window number by its
  frame, because the public AX API has no window number. Without Accessibility the title
  is "" and bring-forward falls back to the app, as `flow_keys` does.

Off a Mac nothing here is imported (`flow/ui.py` chooses). Every call answers the
"nothing there" value on any failure, because these run in the pill's frame loop, where
a raise is a dead pill.
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import POINTER, byref, c_bool, c_char_p, c_double, c_int, c_long, c_uint32, \
    c_void_p

_CF = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
_CG = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
_AS = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"

_UTF8 = 0x08000100
_SINT64 = 4  # kCFNumberSInt64Type
_ON_SCREEN = 1  # kCGWindowListOptionOnScreenOnly
_INCLUDING = 8  # kCGWindowListOptionIncludingWindow
_NO_DESKTOP = 16  # kCGWindowListExcludeDesktopElements
_AX_POINT, _AX_SIZE = 1, 2  # kAXValueCGPointType, kAXValueCGSizeType
#: How close an AX frame has to be to the window server's, in points. Both are top-left
#: global coordinates; rounding differs by a fraction.
_FRAME_SLACK = 2.0


class _Rect(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double), ("w", c_double), ("h", c_double)]


class _Point(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


class _Size(ctypes.Structure):
    _fields_ = [("w", c_double), ("h", c_double)]


def _load():
    """The three frameworks with declared signatures, or None where they cannot be had."""
    try:
        cf, cg, ax = ctypes.CDLL(_CF), ctypes.CDLL(_CG), ctypes.CDLL(_AS)
    except OSError:
        return None
    sig = [
        (cf.CFStringCreateWithCString, c_void_p, [c_void_p, c_char_p, c_uint32]),
        (cf.CFStringGetCString, c_bool, [c_void_p, c_char_p, c_long, c_uint32]),
        (cf.CFArrayGetCount, c_long, [c_void_p]),
        (cf.CFArrayGetValueAtIndex, c_void_p, [c_void_p, c_long]),
        (cf.CFDictionaryGetValue, c_void_p, [c_void_p, c_void_p]),
        (cf.CFNumberGetValue, c_bool, [c_void_p, c_int, c_void_p]),
        (cf.CFRelease, None, [c_void_p]),
        (cf.CFRetain, c_void_p, [c_void_p]),
        (cg.CGWindowListCopyWindowInfo, c_void_p, [c_uint32, c_uint32]),
        (cg.CGRectMakeWithDictionaryRepresentation, c_bool, [c_void_p, POINTER(_Rect)]),
        (ax.AXUIElementCreateApplication, c_void_p, [c_int]),
        (ax.AXUIElementCopyAttributeValue, c_int, [c_void_p, c_void_p, POINTER(c_void_p)]),
        (ax.AXUIElementSetAttributeValue, c_int, [c_void_p, c_void_p, c_void_p]),
        (ax.AXUIElementPerformAction, c_int, [c_void_p, c_void_p]),
        (ax.AXValueGetValue, c_bool, [c_void_p, c_int, c_void_p]),
        (ax.AXIsProcessTrusted, c_bool, []),
        (ax.AXUIElementCreateSystemWide, c_void_p, []),
        (ax.AXUIElementGetPid, c_int, [c_void_p, POINTER(c_int)]),
        (ax.AXUIElementSetMessagingTimeout, c_int, [c_void_p, ctypes.c_float]),
    ]
    for fn, res, args in sig:
        fn.restype, fn.argtypes = res, args
    return cf, cg, ax


_LIB = None
_KEYS: dict[str, int] = {}


def _lib():
    global _LIB
    if _LIB is None:
        _LIB = _load() or False
    return _LIB or None


def _key(name: str):
    """A CFString made once and kept for the life of the process."""
    if name not in _KEYS:
        lib = _lib()
        if lib is None:
            return None
        _KEYS[name] = lib[0].CFStringCreateWithCString(None, name.encode(), _UTF8)
    return _KEYS[name]


def _number(d, name: str) -> int:
    cf = _lib()[0]
    v = cf.CFDictionaryGetValue(d, _key(name))
    out = ctypes.c_int64(0)
    return int(out.value) if v and cf.CFNumberGetValue(v, _SINT64, byref(out)) else 0


def _string(cfstr) -> str:
    if not cfstr:
        return ""
    buf = ctypes.create_string_buffer(1024)
    return buf.value.decode("utf-8", "replace") if _lib()[0].CFStringGetCString(
        cfstr, buf, len(buf), _UTF8) else ""


def _windows(option: int, relative: int = 0) -> list[dict]:
    """The window server's list as plain dicts: number, pid, layer, frame. Front first."""
    lib = _lib()
    if lib is None:
        return []
    cf, cg, _ax = lib
    arr = cg.CGWindowListCopyWindowInfo(option, relative)
    if not arr:
        return []
    out = []
    try:
        for i in range(cf.CFArrayGetCount(arr)):
            d = cf.CFArrayGetValueAtIndex(arr, i)
            rect = _Rect()
            bounds = cf.CFDictionaryGetValue(d, _key("kCGWindowBounds"))
            if bounds:
                cg.CGRectMakeWithDictionaryRepresentation(bounds, byref(rect))
            out.append({"number": _number(d, "kCGWindowNumber"),
                        "pid": _number(d, "kCGWindowOwnerPID"),
                        "layer": _number(d, "kCGWindowLayer"),
                        "frame": (rect.x, rect.y, rect.w, rect.h)})
    finally:
        cf.CFRelease(arr)
    return out


def _ordinary(w: dict) -> bool:
    """A window someone works in: layer 0 (not a menu, the Dock or a panel above
    everything) and bigger than the 1-point slivers some apps keep on screen."""
    return w["layer"] == 0 and w["frame"][2] > 1 and w["frame"][3] > 1


def _info(wid) -> dict | None:
    """One window by number, on screen or not (minimised, another Space). None if gone."""
    if not wid:
        return None
    for w in _windows(_INCLUDING, int(wid)):
        if w["number"] == int(wid):
            return w
    return None


def _front_pid() -> int:
    """The app in front **now**, asked of the window server, not of this process.

    Not `ui.mac_front_pid`: `NSWorkspace.frontmostApplication` is updated by
    notifications delivered on this process's run loop, and the pin waits for the switch
    *on* that loop (Tk's thread), so it kept answering the app from before the switch.
    Measured 2026-12-09: pinned dictations logged `not_pasted` / `no_switch` while the
    pinned window had visibly come forward. Accessibility's focused application is a
    live question to the system; without Accessibility the owner of the frontmost
    ordinary window stands in.
    """
    lib = _lib()
    if lib is None:
        return 0
    cf, _cg, ax = lib
    if ax.AXIsProcessTrusted():
        system = ax.AXUIElementCreateSystemWide()
        if system:
            try:
                # This runs every frame. An app that has hung would otherwise hold the
                # answer, and Tk's thread, for AX's default six seconds.
                ax.AXUIElementSetMessagingTimeout(system, AX_TIMEOUT_SEC)
                app = _ax_copy(system, "AXFocusedApplication")
                if app:
                    try:
                        pid = c_int(0)
                        if ax.AXUIElementGetPid(app, byref(pid)) == 0 and pid.value:
                            return pid.value
                    finally:
                        cf.CFRelease(app)
            finally:
                cf.CFRelease(system)
    for w in _windows(_ON_SCREEN | _NO_DESKTOP):
        if _ordinary(w):
            return w["pid"]
    return 0


def front_window(windows=None, pid: int | None = None) -> int:
    """The front app's frontmost ordinary window (layer 0), by number. 0 when it has none
    on screen (Finder with only the desktop, an app between windows)."""
    pid = _front_pid() if pid is None else pid
    if not pid:
        return 0
    for w in (_windows(_ON_SCREEN | _NO_DESKTOP) if windows is None else windows):
        if w["pid"] == pid and _ordinary(w):
            return w["number"]
    return 0


def foreground_hwnd() -> int:
    try:
        return front_window()
    except (OSError, ValueError, TypeError):
        return 0


def window_alive(wid, pid: int = 0) -> bool:
    try:
        w = _info(wid)
    except (OSError, ValueError, TypeError):
        return False
    return w is not None and (not pid or w["pid"] == pid)


def window_pid(wid) -> int:
    try:
        w = _info(wid)
    except (OSError, ValueError, TypeError):
        return 0
    return w["pid"] if w else 0


#: Process ids that are Flow: this core, and Flow.app when it started it (its menu is
#: a window of Flow.app's, and a click on it must never become a paste target).
def _flow_pids() -> set[int]:
    pids = {os.getpid()}
    if os.environ.get("FLOW_APP") == "1":
        pids.add(os.getppid())
    return pids


def front_surface() -> str:
    """Distinguish native Home from the Tk core and an external editor."""
    try:
        front = _front_pid()
        if os.environ.get("FLOW_APP") == "1" and front == os.getppid():
            return "home"
        return "core" if front == os.getpid() else ""
    except (OSError, ValueError, TypeError):
        return ""


def owned_by_flow(wid) -> bool:
    return bool(wid) and window_pid(wid) in _flow_pids()


_APPS: dict[int, tuple[str, str, str]] = {}
#: Apps remembered by pid; past this the memory starts again (invariant 7: everything is
#: bounded). A pid macOS reuses for another app is rare, and costs one stale name until
#: the next restart of the cache.
_APPS_MAX = 64
#: The longest an Accessibility question to another app may take.
AX_TIMEOUT_SEC = 0.25


def app_names(pid: int) -> tuple[str, str, str]:
    """`(executable, bundle id, display name)` for a running app, cached by pid. The
    executable is what `kinds` and `inject` match on (`CFBundleExecutable`: "Code",
    "ghostty"), as `inject_mac.frontmost` reports it."""
    if not pid:
        return "", "", ""
    if pid in _APPS:
        return _APPS[pid]
    from .ui import _objc_send  # noqa: PLC0415

    got = _objc_send(c_void_p, c_int)
    obj = _objc_send(c_void_p)
    utf8 = _objc_send(c_char_p)
    names = ("", "", "")
    if got and obj and utf8:
        send, cls, sel = got
        try:
            app = send(cls(b"NSRunningApplication"),
                       sel(b"runningApplicationWithProcessIdentifier:"), pid)

            def text(o) -> str:
                raw = utf8[0](o, sel(b"UTF8String")) if o else None
                return raw.decode("utf-8", "replace") if raw else ""

            if app:
                url = obj[0](app, sel(b"executableURL"))
                exe = text(obj[0](url, sel(b"lastPathComponent")) if url else None)
                names = (exe, text(obj[0](app, sel(b"bundleIdentifier"))),
                         text(obj[0](app, sel(b"localizedName"))))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    if names[0]:
        if len(_APPS) >= _APPS_MAX:
            _APPS.clear()
        _APPS[pid] = names
    return names


class Target:
    """What `inject.Target` tells the pill about a window, for a Mac. `inject` itself
    cannot be imported here (it is Win32 at import), and the pill reads only these."""

    window_class = ""
    is_shell = False  # the Dock and the menu bar are never layer-0 windows

    def __init__(self, process: str = "", is_flow: bool = False) -> None:
        self.process = process
        self.is_flow = is_flow

    def __repr__(self) -> str:
        return f"Target(process={self.process!r}" + (", flow" if self.is_flow else "") + ")"


def classify(wid):
    try:
        pid = window_pid(wid)
        if not pid:
            return Target()
        return Target(process=app_names(pid)[0], is_flow=pid in _flow_pids())
    except Exception:  # noqa: BLE001 - runs in the frame loop, where a raise kills the pill
        return Target()


# -- Accessibility: titles and bringing one window forward ------------------------------

def _ax_copy(el, attr: str):
    out = c_void_p()
    err = _lib()[2].AXUIElementCopyAttributeValue(el, _key(attr), byref(out))
    return out.value if err == 0 else None


def _ax_frame(win) -> tuple[float, float, float, float] | None:
    ax = _lib()[2]
    pos, size = _ax_copy(win, "AXPosition"), _ax_copy(win, "AXSize")
    try:
        p, s = _Point(), _Size()
        if pos and size and ax.AXValueGetValue(pos, _AX_POINT, byref(p)) \
                and ax.AXValueGetValue(size, _AX_SIZE, byref(s)):
            return p.x, p.y, s.w, s.h
        return None
    finally:
        for v in (pos, size):
            if v:
                _lib()[0].CFRelease(v)


def _ax_window(wid):
    """`(app element, window element)` for window number `wid`, matched by frame; the
    caller releases both. None without Accessibility or a match."""
    lib = _lib()
    if lib is None or not lib[2].AXIsProcessTrusted():
        return None
    w = _info(wid)
    if w is None:
        return None
    cf, _cg, ax = lib
    app = ax.AXUIElementCreateApplication(w["pid"])
    if not app:
        return None
    found = None
    try:
        ax.AXUIElementSetMessagingTimeout(app, AX_TIMEOUT_SEC)
        windows = _ax_copy(app, "AXWindows")
        if windows:
            try:
                for i in range(cf.CFArrayGetCount(windows)):
                    win = cf.CFArrayGetValueAtIndex(windows, i)
                    f = _ax_frame(win)
                    if f and all(abs(a - b) <= _FRAME_SLACK for a, b in zip(f, w["frame"])):
                        found = cf.CFRetain(win)
                        break
            finally:
                cf.CFRelease(windows)
    finally:
        if found is None:
            cf.CFRelease(app)
    if found is None:
        return None
    return app, found


def window_title(wid) -> str:
    try:
        pair = _ax_window(wid)
    except (OSError, ValueError, TypeError):
        return ""
    if pair is None:
        return ""
    app, win = pair
    try:
        title = _ax_copy(win, "AXTitle")
        try:
            return _string(title)
        finally:
            if title:
                _lib()[0].CFRelease(title)
    finally:
        _lib()[0].CFRelease(win)
        _lib()[0].CFRelease(app)


def focused_editable(target=0) -> bool | None:
    """Whether Accessibility proves a focused editable element, or None if unknown."""
    lib = _lib()
    if lib is None or not lib[2].AXIsProcessTrusted():
        return None
    cf, _cg, ax = lib
    system = ax.AXUIElementCreateSystemWide()
    if not system:
        return None
    try:
        ax.AXUIElementSetMessagingTimeout(system, AX_TIMEOUT_SEC)
        focused = _ax_copy(system, "AXFocusedUIElement")
        if not focused:
            # Electron can report kAXErrorNoValue or kAXErrorCannotComplete
            # for a working composer. No AX node is inconclusive only when
            # the captured, non-Flow window is still in front.
            if not target or foreground_hwnd() != target or owned_by_flow(target):
                return False
            return None
        try:
            role_value = _ax_copy(focused, "AXRole")
            try:
                role = _string(role_value) if role_value else ""
            finally:
                if role_value:
                    cf.CFRelease(role_value)
            if role in {
                    "AXTextArea", "AXTextField", "AXComboBox", "AXSearchField", "AXWebArea"}:
                return True
            return False if role else None
        finally:
            cf.CFRelease(focused)
    except (OSError, ValueError, TypeError):
        return None
    finally:
        cf.CFRelease(system)


#: How long bring-forward waits for the switch by default: `inject.FORWARD_WAIT_SEC`'s
#: value, so both platforms give up on a refused switch at the same moment.
FORWARD_WAIT_SEC = 0.3


def restore_panel_target(wid) -> None:
    """Return focus after a popup or editor took it, before the normal paste checks."""
    if not wid:
        return
    try:
        owner = window_pid(wid)
        ours = _flow_pids()
        if owner and owner not in ours and _front_pid() in ours:
            bring_forward(wid)
    except (OSError, ValueError, TypeError):
        return


def bring_forward(wid, wait: float = FORWARD_WAIT_SEC) -> bool:
    """Bring window `wid` to the front: raise it within its app, then make the app
    frontmost. True once that app is in front.

    Both through Accessibility (`AXRaise`, then `AXFrontmost` on the app), which a
    background process may do where `activate` may be declined (cooperative activation,
    macOS 14+; `flow_keys.paste` says the same). Without a matching AX window the app
    alone comes forward, which is what an app pin would do.
    """
    try:
        lib = _lib()
        pid = window_pid(wid)
        if lib is None or not pid:
            return False
        cf, _cg, ax = lib
        pair = _ax_window(wid)
        if pair is not None:
            app, win = pair
            try:
                ax.AXUIElementPerformAction(win, _key("AXRaise"))
                true = c_void_p.in_dll(cf, "kCFBooleanTrue")
                ax.AXUIElementSetAttributeValue(win, _key("AXMain"), true)
                ax.AXUIElementSetAttributeValue(app, _key("AXFrontmost"), true)
            finally:
                cf.CFRelease(win)
                cf.CFRelease(app)
        elif ax.AXIsProcessTrusted():
            app = ax.AXUIElementCreateApplication(pid)
            if app:
                try:
                    ax.AXUIElementSetAttributeValue(
                        app, _key("AXFrontmost"), c_void_p.in_dll(cf, "kCFBooleanTrue"))
                finally:
                    cf.CFRelease(app)
        if _front_pid() != pid:
            from .ui import mac_activate  # noqa: PLC0415

            mac_activate(pid)
        deadline = time.monotonic() + max(wait, 0.0)
        while _front_pid() != pid and time.monotonic() < deadline:
            time.sleep(0.02)
        return _front_pid() == pid
    except (OSError, ValueError, TypeError):
        return False
