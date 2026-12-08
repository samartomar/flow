"""The capture half of `shots.py` and `compact_shots.py`, for a Mac.

Those two were written against Win32: `ImageGrab` over a virtual-screen rectangle,
`GetSystemMetrics` for the coordinate space, and a worker thread that right-clicks with
`mouse_event` and walks `#32768` menu windows with the cursor. None of that exists on a
Mac, and the obvious stand-ins need permissions a probe must not ask for: synthesising a
click (`CGEventPost`) needs Accessibility, which this machine's terminal does not have.

What does not need one, measured on a Mac (macOS 27.2, Tk 9.0.4, 2026-12-06):

- **Pixels**: `screencapture -x -R x,y,w,h` — Screen Recording, which the host already
  holds (`CGPreflightScreenCaptureAccess` answered True; it is checked, never requested).
  The rectangle is in points and the PNG is in pixels, so a Retina capture is 2x — the
  sharpness is part of what is being photographed.
- **Where Flow's windows are**: `CGWindowListCopyWindowInfo` bounds, layer and alpha by
  owner pid. Window *names* would need Screen Recording too; nothing here reads them.
- **Opening a menu**: Tk's own event, `event generate <Button-3>` on the widget under
  the point, which runs the real `_menu` handler and its real `tk_popup`.
- **Driving and closing it**: key events posted to *this process's own* event queue
  (`[NSApp postEvent:atStart:]`). NSMenu's tracking loop reads that queue, so Down,
  Right, Left and Escape navigate it, and posting into your own app needs no grant.
  `tk_popup` blocks the Tk thread, but Tk's `after` timers still fire inside the
  tracking loop (measured), so the walk is a chain of `after` callbacks.

Nothing here moves the pointer or touches another app.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

MAC = sys.platform == "darwin"

if MAC:
    _cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    _cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    _objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
    _cg.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
    _cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    _cg.CGMainDisplayID.restype = ctypes.c_uint32
    _cf.CFArrayGetCount.restype = ctypes.c_long
    _cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    _cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    _cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    _cf.CFDictionaryGetValue.restype = ctypes.c_void_p
    _cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    _cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    _cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    _cf.CFRelease.argtypes = [ctypes.c_void_p]
    _cg.CGRectMakeWithDictionaryRepresentation.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _objc.objc_getClass.restype = ctypes.c_void_p
    _objc.objc_getClass.argtypes = [ctypes.c_char_p]
    _objc.sel_registerName.restype = ctypes.c_void_p
    _objc.sel_registerName.argtypes = [ctypes.c_char_p]


class _Rect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double),
                ("w", ctypes.c_double), ("h", ctypes.c_double)]


class _Size(ctypes.Structure):
    _fields_ = [("w", ctypes.c_double), ("h", ctypes.c_double)]


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


def _key(name: str):
    return _cf.CFStringCreateWithCString(None, name.encode(), 0x08000100)


def screen_size() -> tuple[int, int]:
    """The main display in points — the space Tk geometry speaks on a Mac."""
    _cg.CGDisplayBounds.restype = _Rect
    _cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
    r = _cg.CGDisplayBounds(_cg.CGMainDisplayID())
    return int(r.w), int(r.h)


def windows(pid: int | None = None) -> list[dict]:
    """On-screen windows, front to back: pid, layer, alpha, bounds (x, y, w, h)."""
    keys = {k: _key(k) for k in ("kCGWindowOwnerPID", "kCGWindowLayer",
                                  "kCGWindowAlpha", "kCGWindowBounds")}

    def num(d, k, double=False):
        v = _cf.CFDictionaryGetValue(d, keys[k])
        if not v:
            return None
        out = ctypes.c_double() if double else ctypes.c_int64()
        _cf.CFNumberGetValue(v, 13 if double else 4, ctypes.byref(out))
        return out.value

    arr = _cg.CGWindowListCopyWindowInfo(1, 0)  # kCGWindowListOptionOnScreenOnly
    found = []
    try:
        for i in range(_cf.CFArrayGetCount(arr)):
            d = _cf.CFArrayGetValueAtIndex(arr, i)
            owner = num(d, "kCGWindowOwnerPID")
            if pid is not None and owner != pid:
                continue
            r = _Rect()
            _cg.CGRectMakeWithDictionaryRepresentation(
                _cf.CFDictionaryGetValue(d, keys["kCGWindowBounds"]), ctypes.byref(r))
            found.append({"pid": owner, "layer": num(d, "kCGWindowLayer"),
                          "alpha": round(num(d, "kCGWindowAlpha", True), 3),
                          "bounds": (r.x, r.y, r.w, r.h)})
    finally:
        _cf.CFRelease(arr)
        for v in keys.values():
            _cf.CFRelease(v)
    return found


#: NSPopUpMenuWindowLevel: where an open NSMenu sits in CGWindowList.
MENU_LAYER = 101


def menu_rects() -> list[tuple[float, float, float, float]]:
    """This process's open menus as (left, top, right, bottom), front first."""
    return [(x, y, x + w, y + h) for (x, y, w, h) in
            (m["bounds"] for m in windows(os.getpid()) if m["layer"] == MENU_LAYER)]


def grab(bbox, path: Path) -> tuple[int, int] | None:
    """`screencapture` a (left, top, right, bottom) rectangle in points to `path`.
    The PNG's size in pixels, or None when the capture failed."""
    left, top, right, bottom = (int(round(v)) for v in bbox)
    path.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["screencapture", "-x", "-R",
                           f"{left},{top},{right - left},{bottom - top}", str(path)],
                          capture_output=True, text=True)
    if done.returncode != 0 or not path.is_file():
        print(f"  ! screencapture failed: {done.stderr.strip()}", file=sys.stderr)
        return None
    try:
        from PIL import Image

        with Image.open(path) as img:
            return img.size
    except Exception:
        return (0, 0)


class NoUser32:
    """`user32` for a script that only asks it for the screen and the cursor.

    The virtual screen is the main display at origin 0,0 in points; the cursor calls do
    nothing, because moving the pointer on a Mac is a thing done to the person sitting
    there, and these walks do not need it — nothing here clicks."""

    def GetSystemMetrics(self, index):  # noqa: N802 - Win32's name
        w, h = screen_size()
        return {78: w, 79: h}.get(index, 0)

    def __getattr__(self, _name):
        return lambda *_a, **_kw: 0


# -- the menu, driven from inside its own tracking loop ---------------------------

_KEYDOWN = 10
KEY_ESCAPE, KEY_DOWN, KEY_RIGHT, KEY_LEFT = 53, 125, 124, 123
_CHARS = {KEY_ESCAPE: "\x1b", KEY_DOWN: "", KEY_RIGHT: "", KEY_LEFT: ""}


def _msg(restype, *argtypes):
    return ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(
        ("objc_msgSend", _objc))


def post_key(code: int) -> None:
    """A key-down posted to this app's own queue, where an open NSMenu will read it."""
    cls, sel = _objc.objc_getClass, _objc.sel_registerName
    chars = _msg(ctypes.c_void_p, ctypes.c_char_p)(
        cls(b"NSString"), sel(b"stringWithUTF8String:"), _CHARS[code].encode())
    event = _msg(ctypes.c_void_p, ctypes.c_ulong, _Point, ctypes.c_ulong, ctypes.c_double,
                 ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                 ctypes.c_bool, ctypes.c_ushort)(
        cls(b"NSEvent"),
        sel(b"keyEventWithType:location:modifierFlags:timestamp:windowNumber:context:"
            b"characters:charactersIgnoringModifiers:isARepeat:keyCode:"),
        _KEYDOWN, _Point(0, 0), 0, 0.0, 0, None, chars, chars, False, code)
    app = _msg(ctypes.c_void_p)(cls(b"NSApplication"), sel(b"sharedApplication"))
    _msg(None, ctypes.c_void_p, ctypes.c_bool)(app, sel(b"postEvent:atStart:"), event, False)


def menu_walk(root, widget, names, save, step_ms: int = 260, max_rows: int = 40):
    """Open `widget`'s right-click menu and photograph it, then each cascade in turn.

    `save(name, bbox)` takes a picture. Returns a `threading.Event` that is set once the
    menu has been closed, the shape `shots.py`'s walk already waits on. The first
    picture is the menu as opened; then the walk presses Down a row at a time and Right
    on each row, and a second menu window appearing is a cascade — found, not counted,
    for the reason `shots._find_cascades` gives.
    """
    done = threading.Event()
    root.update_idletasks()
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    w, h = widget.winfo_width(), widget.winfo_height()
    anchor = (x, y, x + w, y + h)
    px, py = x + min(40, w // 2), y + h // 2
    target = widget.winfo_containing(px, py) or widget
    state = SimpleNamespace(main=None, found=0, rows=0, phase="open")

    def box(rects):
        rects = list(rects) + [anchor]
        return (min(r[0] for r in rects) - 26, min(r[1] for r in rects) - 26,
                max(r[2] for r in rects) + 26, max(r[3] for r in rects) + 26)

    def finish():
        post_key(KEY_ESCAPE)
        post_key(KEY_ESCAPE)
        done.set()

    def tick():
        try:
            menus = menu_rects()
            if state.phase == "open":
                if not menus:
                    print("  ! menu never opened", file=sys.stderr)
                    return finish()
                state.main = menus[-1]
                save(names[0], box([state.main]))
                if len(names) == 1:
                    return finish()
                state.phase = "down"
                post_key(KEY_DOWN)
            elif state.phase == "down":
                state.rows += 1
                if state.rows > max_rows:
                    print(f"  ! {names[0]}: {state.found} of {len(names) - 1} cascades",
                          file=sys.stderr)
                    return finish()
                state.phase = "right"
                post_key(KEY_RIGHT)
            elif state.phase == "right":
                subs = [m for m in menus if (m[0], m[1]) != state.main[:2]]
                if subs:
                    state.found += 1
                    save(names[state.found], box(menus))
                    post_key(KEY_LEFT)
                    if state.found >= len(names) - 1:
                        root.after(step_ms, finish)
                        return
                state.phase = "down"
                post_key(KEY_DOWN)
            root.after(step_ms, tick)
        except Exception:
            import traceback

            traceback.print_exc()
            finish()

    root.after(700, tick)
    # Runs the real handler, whose `tk_popup` returns once the walk above presses
    # Escape. Generated on the widget under the point, because that is where the
    # binding is (the pill's is on its canvas, not its toplevel).
    target.event_generate("<Button-3>", x=px - target.winfo_rootx(),
                          y=py - target.winfo_rooty(), rootx=px, rooty=py)
    return done
