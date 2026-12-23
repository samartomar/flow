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

from collections import OrderedDict
import ctypes
import os
import threading
import time
from ctypes import POINTER, byref, c_bool, c_char_p, c_double, c_int, c_long, c_uint32, \
    c_void_p

_CF = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
_CG = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
_AS = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
_CARBON = "/System/Library/Frameworks/Carbon.framework/Carbon"

_UTF8 = 0x08000100
_SINT64 = 4  # kCFNumberSInt64Type
_ON_SCREEN = 1  # kCGWindowListOptionOnScreenOnly
_INCLUDING = 8  # kCGWindowListOptionIncludingWindow
_NO_DESKTOP = 16  # kCGWindowListExcludeDesktopElements
_AX_POINT, _AX_SIZE = 1, 2  # kAXValueCGPointType, kAXValueCGSizeType
_AX_RANGE = 4  # kAXValueCFRangeType, in UTF-16 code units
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
        (cf.CFStringGetLength, c_long, [c_void_p]),
        (cf.CFArrayGetCount, c_long, [c_void_p]),
        (cf.CFArrayGetValueAtIndex, c_void_p, [c_void_p, c_long]),
        (cf.CFDictionaryGetValue, c_void_p, [c_void_p, c_void_p]),
        (cf.CFNumberGetValue, c_bool, [c_void_p, c_int, c_void_p]),
        (cf.CFEqual, c_bool, [c_void_p, c_void_p]),
        (cf.CFGetTypeID, ctypes.c_ulong, [c_void_p]),
        (cf.CFStringGetTypeID, ctypes.c_ulong, []),
        (cf.CFRelease, None, [c_void_p]),
        (cf.CFRetain, c_void_p, [c_void_p]),
        (cg.CGWindowListCopyWindowInfo, c_void_p, [c_uint32, c_uint32]),
        (cg.CGRectMakeWithDictionaryRepresentation, c_bool, [c_void_p, POINTER(_Rect)]),
        (ax.AXUIElementCreateApplication, c_void_p, [c_int]),
        (ax.AXUIElementCopyAttributeValue, c_int, [c_void_p, c_void_p, POINTER(c_void_p)]),
        (ax.AXUIElementSetAttributeValue, c_int, [c_void_p, c_void_p, c_void_p]),
        (ax.AXUIElementPerformAction, c_int, [c_void_p, c_void_p]),
        (ax.AXValueCreate, c_void_p, [c_int, c_void_p]),
        (ax.AXValueGetValue, c_bool, [c_void_p, c_int, c_void_p]),
        (ax.AXIsProcessTrusted, c_bool, []),
        (ax.AXUIElementCreateSystemWide, c_void_p, []),
        (ax.AXUIElementGetPid, c_int, [c_void_p, POINTER(c_int)]),
        (ax.AXUIElementSetMessagingTimeout, c_int, [c_void_p, ctypes.c_float]),
    ]
    # Optional on macOS. Two full-screen windows can have identical frames.
    number = getattr(ax, "_AXUIElementGetWindow", None)
    if number is not None:
        sig.append((number, c_int, [c_void_p, POINTER(c_uint32)]))
    for fn, res, args in sig:
        fn.restype, fn.argtypes = res, args
    return cf, cg, ax


_LIB = None
_CARBON_SECURE = None
_KEYS: dict[str, int] = {}


def _secure_fn():
    """Bind Carbon's IsSecureEventInputEnabled once, or None if unavailable."""
    global _CARBON_SECURE
    if _CARBON_SECURE is None:
        try:
            carbon = ctypes.CDLL(_CARBON)
            fn = carbon.IsSecureEventInputEnabled
            fn.restype = c_bool
            fn.argtypes = []
            _CARBON_SECURE = fn
        except (OSError, AttributeError):
            _CARBON_SECURE = False
    return _CARBON_SECURE or None


def is_secure_input() -> bool:
    """Whether macOS Secure Keyboard Entry is currently enabled."""
    fn = _secure_fn()
    if fn is None:
        return False
    try:
        return bool(fn())
    except (OSError, ValueError, TypeError, ctypes.ArgumentError):
        return False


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


_STRING_MAX_BYTES = 262144


def _string(cfstr) -> str:
    if not cfstr:
        return ""
    lib = _lib()
    if lib is None:
        return ""
    cf = lib[0]
    if cf.CFGetTypeID(cfstr) != cf.CFStringGetTypeID():
        return ""
    length = cf.CFStringGetLength(cfstr)
    if length <= 0:
        return ""
    size = min(max(length * 3 + 1, 64), _STRING_MAX_BYTES)
    buf = ctypes.create_string_buffer(size)
    return buf.value.decode("utf-8", "replace") if cf.CFStringGetCString(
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
                ax.AXUIElementSetMessagingTimeout(system, AX_FRONT_TIMEOUT_SEC)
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


_APPS: OrderedDict[int, tuple[str, str, str]] = OrderedDict()
_EMPTY_APPS: OrderedDict[int, float] = OrderedDict()
_APPS_LOCK = threading.Lock()
#: Apps remembered by pid; past this the oldest entry is evicted (LRU, invariant 7:
#: everything is bounded). A pid macOS reuses for another app is rare, and costs one stale
#: name until evicted.
_APPS_MAX = 64
_EMPTY_TTL_SEC = 1.0
#: The longest an Accessibility question to another app may take.
AX_TIMEOUT_SEC = 0.25
#: Tighter timeout for per-tick focus queries on Tk's frame loop.
AX_FRONT_TIMEOUT_SEC = 0.04
_OBJC_POOL = None


def _pool_fns():
    global _OBJC_POOL
    if _OBJC_POOL is None:
        try:
            objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
            push = objc.objc_autoreleasePoolPush
            push.restype = c_void_p
            push.argtypes = []
            pop = objc.objc_autoreleasePoolPop
            pop.restype = None
            pop.argtypes = [c_void_p]
            _OBJC_POOL = (push, pop)
        except (OSError, AttributeError):
            _OBJC_POOL = False
    return _OBJC_POOL or None


def app_names(pid: int) -> tuple[str, str, str]:
    """`(executable, bundle id, display name)` for a running app, cached by pid. The
    executable is what `kinds` and `inject` match on (`CFBundleExecutable`: "Code",
    "ghostty"), as `inject_mac.frontmost` reports it."""
    if not pid:
        return "", "", ""
    now = time.monotonic()
    with _APPS_LOCK:
        if pid in _APPS:
            _APPS.move_to_end(pid)
            return _APPS[pid]
        empty_until = _EMPTY_APPS.get(pid)
        if empty_until is not None:
            if now < empty_until:
                return "", "", ""
            del _EMPTY_APPS[pid]
    from .ui import _objc_send  # noqa: PLC0415

    got = _objc_send(c_void_p, c_int)
    obj = _objc_send(c_void_p)
    utf8 = _objc_send(c_char_p)
    names = ("", "", "")
    queried = bool(got and obj and utf8)
    if queried:
        send, cls, sel = got
        pool_fns = _pool_fns()
        pool = pool_fns[0]() if pool_fns is not None else None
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
            queried = False
        finally:
            if pool is not None and pool_fns is not None:
                pool_fns[1](pool)
    if queried:
        with _APPS_LOCK:
            if any(names):
                _EMPTY_APPS.pop(pid, None)
                _APPS[pid] = names
                _APPS.move_to_end(pid)
                while len(_APPS) > _APPS_MAX:
                    _APPS.popitem(last=False)
            else:
                _EMPTY_APPS[pid] = time.monotonic() + _EMPTY_TTL_SEC
                _EMPTY_APPS.move_to_end(pid)
                while len(_EMPTY_APPS) > _APPS_MAX:
                    _EMPTY_APPS.popitem(last=False)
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


def _document(window):
    """Resolve temporary traffic lights and full-screen toolbar to the document."""
    x, y, width, height = window["frame"]
    controls = 48 <= width <= 100 and 14 <= height <= 32
    if window.get("layer") != 0 or not (controls or (width > 100 and 0 < height <= 40)):
        return window
    rows = iter(_windows(_ON_SCREEN | _NO_DESKTOP))
    for row in rows:
        if row["number"] == window["number"]:
            if row != window:
                return window
            break
    for row in rows:
        if not _ordinary(row):
            continue
        left, top, w, h = row["frame"]
        if row["pid"] != window["pid"]:
            break
        if controls:
            if not (0 <= x - left <= 16 and -40 <= y - top <= 16 and w >= width + x - left):
                break
            if w > 100 and h <= 40:
                controls = False
                x, y, width, height = row["frame"]
                continue
        elif (x, y, width) != (left, top, w):
            break
        if h > 2 * height:
            return row
        break
    return window


def document_id(wid):
    """Keep this number for the pin. The paste helper still expects the raw front ID."""
    window = _info(wid) if wid else None
    return _document(window)["number"] if window else wid


def _document_frame(window):
    return _document(window)["frame"]


def _ax_window(wid):
    """`(app element, window element)` for window number `wid`, matched by frame; the
    caller releases both. None without Accessibility or a match."""
    lib = _lib()
    if lib is None or not lib[2].AXIsProcessTrusted():
        return None
    w = _info(wid)
    if w is None:
        return None
    document = _document(w)
    frame = document["frame"]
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
                    ax.AXUIElementSetMessagingTimeout(win, AX_TIMEOUT_SEC)
                    number = getattr(ax, "_AXUIElementGetWindow", None)
                    wid_out = c_uint32()
                    if number and number(win, byref(wid_out)) == 0 and wid_out.value:
                        if wid_out.value == document["number"]:
                            found = cf.CFRetain(win)
                            break
                        continue
                    f = _ax_frame(win)
                    if f and all(abs(a - b) <= _FRAME_SLACK for a, b in zip(f, frame)):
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


def _ax_str(cf, el, attr: str) -> str:
    value = _ax_copy(el, attr)
    if not value:
        return ""
    try:
        return _string(value)
    finally:
        cf.CFRelease(value)


def is_password_field(target=0) -> bool:
    """Whether the focused Accessibility element is an AXSecureTextField."""
    del target
    lib = _lib()
    if lib is None or not lib[2].AXIsProcessTrusted():
        return False
    cf, _cg, ax = lib
    system = ax.AXUIElementCreateSystemWide()
    if not system:
        return False
    try:
        ax.AXUIElementSetMessagingTimeout(system, AX_TIMEOUT_SEC)
        focused = _ax_copy(system, "AXFocusedUIElement")
        if not focused:
            return False
        try:
            ax.AXUIElementSetMessagingTimeout(focused, AX_TIMEOUT_SEC)
            return _ax_str(cf, focused, "AXSubrole") == "AXSecureTextField"
        finally:
            cf.CFRelease(focused)
    except (OSError, ValueError, TypeError):
        return False
    finally:
        cf.CFRelease(system)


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
            ax.AXUIElementSetMessagingTimeout(focused, AX_TIMEOUT_SEC)
            if _ax_str(cf, focused, "AXSubrole") == "AXSecureTextField":
                return False
            role = _ax_str(cf, focused, "AXRole")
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
                    ax.AXUIElementSetMessagingTimeout(app, AX_TIMEOUT_SEC)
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


def _field_text(cf, ref):
    if not ref or cf.CFGetTypeID(ref) != cf.CFStringGetTypeID():
        return None
    buf = ctypes.create_string_buffer(192001)
    if cf.CFStringGetCString(ref, buf, len(buf), _UTF8):
        text = buf.value.decode("utf-8")
        # Never replace a complete field with a truncated C string.
        if len(text.encode("utf-16-le")) == 2 * cf.CFStringGetLength(ref):
            return text
    return None


def _range(span):
    bounds = (c_long * 2)()
    if span and _lib()[2].AXValueGetValue(span, _AX_RANGE, byref(bounds)) and min(bounds) >= 0:
        return tuple(bounds)
    return None


class _SelectedText:
    """A short-lived reference to exactly one selection. Never synthesize Cmd-V."""

    def __init__(self, cf, element, span, value, text, field=None, whole=False):
        self.field, self.whole = field, whole
        self.expected = None
        self.offset = None
        self.text = text
        self.cf = cf
        self.element = cf.CFRetain(element)
        self.span = cf.CFRetain(span)
        self.value = cf.CFRetain(value) if value else None

    def __del__(self):
        for ref in (self.element, self.span, self.value):
            if ref:
                self.cf.CFRelease(ref)

    def focused(self):
        ax = _lib()[2]
        system = ax.AXUIElementCreateSystemWide()
        if not system:
            return False
        ax.AXUIElementSetMessagingTimeout(system, AX_TIMEOUT_SEC)
        current = _ax_copy(system, "AXFocusedUIElement")
        try:
            return bool(current and self.cf.CFEqual(current, self.element))
        finally:
            if current:
                self.cf.CFRelease(current)
            self.cf.CFRelease(system)

    def _read(self):
        value = _ax_copy(self.element, "AXValue")
        try:
            return _field_text(self.cf, value)
        finally:
            if value:
                self.cf.CFRelease(value)

    def replace(self, text):
        if not text or "\x00" in text:
            return False
        cf = self.cf
        span = _ax_copy(self.element, "AXSelectedTextRange")
        value = _ax_copy(self.element, "AXSelectedText")
        replacement = cf.CFStringCreateWithCString(None, text.encode(), _UTF8)
        try:
            if not (span and replacement and cf.CFEqual(span, self.span)):
                return False
            if self.whole:
                self.offset = 0
                return self._write_range(0, len(self.field.encode("utf-16-le")) // 2,
                                         replacement, text, self.field, span)
            if not value or not cf.CFEqual(value, self.value):
                return False
            if self.field is not None:
                bounds = _range(span)
                if bounds:
                    self.offset = bounds[0] * 2
                if self._read() != self.field:
                    return False
            return self._write(replacement, text)
        finally:
            for ref in (span, value, replacement):
                if ref:
                    cf.CFRelease(ref)

    def _write(self, replacement, text):
        if _lib()[2].AXUIElementSetAttributeValue(self.element, _key("AXSelectedText"), replacement):
            return False
        if self.field is None or self.offset is None:
            return True
        raw = self.field.encode("utf-16-le")
        end = self.offset + len(self.text.encode("utf-16-le"))
        if self.whole or raw[self.offset:end] == self.text.encode("utf-16-le"):
            expected = text if self.whole else (
                raw[:self.offset] + text.encode("utf-16-le") + raw[end:]).decode("utf-16-le")
            if self._read() != expected:
                return False
            self.expected = expected
            self.written = text
        return True

    def _write_range(self, start, length, replacement, text, before, previous):
        ax = _lib()[2]
        if not previous or self._read() != before:
            return False
        span = ax.AXValueCreate(_AX_RANGE, byref((c_long * 2)(start, length)))
        if not span:
            return False
        try:
            if ax.AXUIElementSetAttributeValue(self.element, _key("AXSelectedTextRange"), span):
                return False
            actual = _ax_copy(self.element, "AXSelectedTextRange")
            try:
                if not actual or not self.cf.CFEqual(actual, span):
                    return False
            finally:
                if actual:
                    self.cf.CFRelease(actual)
            # Selecting the range can itself trigger an editor's change handlers.
            # Recheck the entire value before writing. Don't leave the next
            # keystroke poised to overwrite the field if the editor refused us.
            if self._read() == before and self._write(replacement, text):
                return True
            current = _ax_copy(self.element, "AXSelectedTextRange")
            try:
                if current and self.cf.CFEqual(current, span) and self._read() == before:
                    ax.AXUIElementSetAttributeValue(self.element, _key("AXSelectedTextRange"), previous)
            finally:
                if current:
                    self.cf.CFRelease(current)
            return False
        finally:
            self.cf.CFRelease(span)

    def update(self, text):
        """Undo or retry only while the previously written field is intact."""
        if self.expected is None or "\x00" in text:
            return False
        ref = self.cf.CFStringCreateWithCString(None, text.encode(), _UTF8)
        if not ref:
            return False
        previous = _ax_copy(self.element, "AXSelectedTextRange")
        try:
            return self._write_range(self.offset // 2, len(self.written.encode("utf-16-le")) // 2,
                                     ref, text, self.expected, previous)
        finally:
            if previous:
                self.cf.CFRelease(previous)
            self.cf.CFRelease(ref)


def selected_text(*, allow_field=False, recent=""):
    """Only read a plain text selection on explicit shortcut invocation."""
    lib = _lib()
    if not lib or not lib[2].AXIsProcessTrusted():
        return None
    cf, _, ax = lib
    system = ax.AXUIElementCreateSystemWide()
    if not system:
        return None
    refs = [system]

    def copy(el, name):
        ref = _ax_copy(el, name)
        if ref:
            refs.append(ref)
        return ref

    try:
        ax.AXUIElementSetMessagingTimeout(system, AX_TIMEOUT_SEC)
        element = copy(system, "AXFocusedUIElement")
        if not element:
            return None
        ax.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT_SEC)
        role = copy(element, "AXRole")
        subrole = copy(element, "AXSubrole")
        if not role or _string(role) not in {"AXTextField", "AXTextArea", "AXWebArea"}:
            return None
        if subrole and _string(subrole) == "AXSecureTextField":
            return None
        value = copy(element, "AXSelectedText")
        span = copy(element, "AXSelectedTextRange")
        if not span:
            return None
        # Some editors omit AXSelectedText for a caret. Only a confirmed
        # zero-length range may fall back to the rest of the field.
        text = _field_text(cf, value) if value else ""
        if text is None:
            return None
        field = None
        if allow_field and _string(role) in {"AXTextField", "AXTextArea"}:
            field = _field_text(cf, copy(element, "AXValue"))
        if text.strip():
            return _SelectedText(cf, element, span, value, text, field)
        bounds = _range(span)
        if not text and bounds and bounds[1] == 0 and field is not None and (field.strip() or recent):
            return _SelectedText(cf, element, span, value, field if field.strip() else recent, field, whole=True)
    finally:
        for ref in refs:
            cf.CFRelease(ref)


class PinnedEditor:
    """Retain the editor itself while its Space is hidden. Never save its contents."""

    def __init__(self, cf, element, window):
        self.cf, self.element, self.window = cf, element, window

    def __del__(self):
        self.cf.CFRelease(self.element)
        self.cf.CFRelease(self.window)

    def insert(self, text):
        cf, el = self.cf, self.element
        if not text or is_secure_input() or _ax_str(cf, el, "AXRole") not in {
                "AXTextArea", "AXTextField"} or _ax_str(cf, el, "AXSubrole") == "AXSecureTextField":
            return False
        window = _ax_copy(el, "AXWindow")
        span = _ax_copy(el, "AXSelectedTextRange")
        replacement = cf.CFStringCreateWithCString(None, text.encode(), _UTF8)
        try:
            if not (window and cf.CFEqual(window, self.window) and _range(span) and replacement):
                return False
            return _lib()[2].AXUIElementSetAttributeValue(
                el, _key("AXSelectedText"), replacement) == 0
        finally:
            for ref in (window, span, replacement):
                if ref:
                    cf.CFRelease(ref)


def pin_editor(wid):
    lib = _lib()
    if not lib or not lib[2].AXIsProcessTrusted():
        return None
    cf, _, ax = lib
    system = ax.AXUIElementCreateSystemWide()
    if not system:
        return None
    try:
        ax.AXUIElementSetMessagingTimeout(system, AX_TIMEOUT_SEC)
        element = _ax_copy(system, "AXFocusedUIElement")
    finally:
        cf.CFRelease(system)
    if not element:
        return None
    ax.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT_SEC)
    window = _ax_copy(element, "AXWindow")
    number = getattr(ax, "_AXUIElementGetWindow", None)
    actual = c_uint32()
    if window and number and number(window, byref(actual)) == 0 and actual.value == wid:
        return PinnedEditor(cf, element, window)
    if window:
        cf.CFRelease(window)
    cf.CFRelease(element)
    return None


def on_current_space(wid):
    return any(row["number"] == wid for row in _windows(_ON_SCREEN | _NO_DESKTOP))
