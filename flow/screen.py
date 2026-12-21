"""A picture of one window, for one question (decisions.md 2026-12-03, "Screen context").

Ask can carry a screenshot of the window the user was in when they asked for it. This
module takes that picture and nothing else: no deciding when to look (the user arms it,
one question at a time), no sending (the CLI entry says how it takes an image), and no
keeping (the file is deleted once the question is answered, cancelled or dropped).

**Where the file lives is part of what is sent.** claude reads the image with its own
Read tool, which it may only do in a folder it has been granted (`--add-dir`, measured
2026-12-02: without it, "permission denied"). Granting a folder grants everything in
it, so every picture gets a new, private folder of its own holding that one file and
nothing else - never the temp directory itself.

Windows and the Mac. On a Mac the window is a window-server number and the picture is
ScreenCaptureKit's, taken by the key helper (`keys_mac.Helper.shot`, Mac parity slice
6): Screen Recording is asked for the first time the eye is armed, never at launch.
Lite has no target window, so `capture` says so rather than taking the whole screen.

Only the standard library and numpy, which R16 already ships: the picture is copied by
the window manager (`PrintWindow`), shrunk by GDI (`StretchBlt` in HALFTONE mode, which
averages rather than dropping pixels), and written as a PNG by `zlib`.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import zlib
from dataclasses import dataclass

from . import fs_safe

try:
    import numpy as _np
except ImportError:
    _np = None

#: The long edge a picture is shrunk to. Readable text on a 4K window survives it
#: (bol uses the same figure), and it keeps the image well inside what either CLI
#: accepts without resizing it again on its own terms.
MAX_EDGE = 1600

#: Below this the window is not a window anybody is reading: a tool strip, a hidden
#: helper, a minimised remnant. Refused rather than sent as a smear.
MIN_EDGE = 32

#: The file's name inside its own folder. Fixed, so nothing the user's filesystem or
#: window manager wrote ever ends up in a path a CLI is shown.
FILE_NAME = "screen.png"


@dataclass(frozen=True)
class Shot:
    """One picture, waiting for its question. `folder` holds `path` and nothing else."""

    path: str
    folder: str
    #: The executable the window belongs to, as `inject.Target.process` spells it: what
    #: the note names. Never the window's title - see `Session.target_title`.
    app: str
    width: int
    height: int
    #: The window that was pictured, so the pill can draw the outline round it while
    #: the picture waits (`frame`). 0 when nobody knows - a picture made in a test.
    hwnd: int = 0


#: What asking about the screen sounds like (decisions.md 2026-12-04, "Say it"). Words
#: that *ask to be shown* - the screen or this window named, "what do you see", "look at
#: this", "screenshot" - and not words that merely mention seeing ("do you see a
#: problem with that"), because a picture sent unasked is the one outcome this must not
#: produce. Third person too ("the user's screen"): that is how the live voice words the
#: task it hands over. A spoken request is still the user's act, not Flow guessing: the note at
#: egress says "screen: Code" and the eye reads "saw Code" afterwards.
ASKS_TO_SEE = re.compile(r"""\b(
      (my|the|this|your|their|(the\s+)?users?'?s?)\s+(screen|display|monitor)
    | (my|their|the\s+current|(the\s+)?users?'?s?)\s+window
    | what\s+(do|can)\s+you\s+see
    | can\s+you\s+see\s+(this|that|it|my|the|what)
    | (look|looking)\s+at\s+(my|what)
    | take\s+a\s+look\s+at\s+my
    | screen\s*shot
)\b""", re.I | re.X)


def asks_to_see(words: str) -> bool:
    """Whether `words` ask Flow to show the agent the window you are in."""
    return bool(ASKS_TO_SEE.search(words or ""))


_ACTIVE_LOCK = threading.Lock()
_ACTIVE_FOLDERS: set[str] = set()
_LAST_CLEANUP = 0.0
_STALE_SEC = 3600.0
_CLEANUP_INTERVAL_SEC = 600.0


def cleanup_stale(max_age_sec: float = _STALE_SEC) -> int:
    """Remove stale `flow-screen-*` temp folders owned by the current user."""
    removed = 0
    tmp = tempfile.gettempdir()
    tmp_real = os.path.realpath(tmp)
    now = time.time()
    uid = os.getuid() if hasattr(os, "getuid") else None
    with _ACTIVE_LOCK:
        active = set(_ACTIVE_FOLDERS)
    try:
        entries = list(os.scandir(tmp))
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.startswith("flow-screen-"):
            continue
        try:
            if fs_safe.is_link(entry.path) or not entry.is_dir(follow_symlinks=False):
                continue
            real = os.path.realpath(entry.path)
            rel = os.path.relpath(real, tmp_real)
            if (
                rel in ("", ".", "..")
                or os.sep in rel
                or (os.altsep and os.altsep in rel)
                or os.path.isabs(rel)
            ):
                continue
            if real in active:
                continue
            st = entry.stat(follow_symlinks=False)
            if uid is not None and st.st_uid != uid:
                continue
            if now - st.st_mtime < max_age_sec:
                continue
            shutil.rmtree(real, ignore_errors=True)
            if not os.path.exists(real):
                removed += 1
        except OSError:
            continue
    return removed


def _maybe_cleanup_stale() -> None:
    global _LAST_CLEANUP
    now = time.monotonic()
    with _ACTIVE_LOCK:
        if now - _LAST_CLEANUP < _CLEANUP_INTERVAL_SEC:
            return
        _LAST_CLEANUP = now
    cleanup_stale()


def discard(shot: Shot | None) -> None:
    """Delete a picture and its folder. Safe to call twice, and on None."""
    if shot is not None:
        with _ACTIVE_LOCK:
            _ACTIVE_FOLDERS.discard(os.path.realpath(shot.folder))
        shutil.rmtree(shot.folder, ignore_errors=True)


def scaled(width: int, height: int, edge: int = MAX_EDGE) -> tuple[int, int]:
    """`width` x `height` shrunk so neither side passes `edge`, aspect kept. Never grown."""
    longest = max(width, height)
    if longest <= edge:
        return width, height
    factor = edge / longest
    return max(1, round(width * factor)), max(1, round(height * factor))


def png(rgb: bytes, width: int, height: int) -> bytes:
    """Encode tightly packed 8-bit RGB rows as a PNG. Filter type 0 on every row."""
    stride = width * 3
    if len(rgb) != stride * height:
        raise ValueError(f"{len(rgb)} bytes is not {width}x{height} RGB")
    if _np is not None and height > 0 and width > 0:
        arr = _np.frombuffer(rgb, dtype=_np.uint8).reshape(height, stride)
        rows = _np.empty((height, stride + 1), dtype=_np.uint8)
        rows[:, 0] = 0
        rows[:, 1:] = arr
        raw: bytes | memoryview = memoryview(rows)
    else:
        raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def save(rgb: bytes, width: int, height: int, app: str, hwnd: int = 0) -> Shot:
    """Write a picture into a folder of its own and return it."""
    _maybe_cleanup_stale()
    folder = tempfile.mkdtemp(prefix="flow-screen-")
    real = os.path.realpath(folder)
    with _ACTIVE_LOCK:
        _ACTIVE_FOLDERS.add(real)
    path = os.path.join(folder, FILE_NAME)
    try:
        with open(path, "wb") as f:
            f.write(png(rgb, width, height))
    except BaseException:
        with _ACTIVE_LOCK:
            _ACTIVE_FOLDERS.discard(real)
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return Shot(path=path, folder=folder, app=app, width=width, height=height, hwnd=hwnd)


#: The helper that takes a Mac's pictures, set by `use_helper` at start.
_helper = None


def use_helper(helper) -> None:
    """Take a Mac's pictures through `helper` (`keys_mac.Helper`), or None for none."""
    global _helper
    _helper = helper


#: What the helper's `no` words mean to the person (`native/flow_keys.swift`, `shot`).
MAC_SHOT_REASONS = {
    "screen": "Flow needs Screen Recording to picture a window - switch Flow on in System "
              "Settings > Privacy & Security > Screen Recording, then try again",
    "gone": "that window is gone - click into the one you mean, then try again",
    "blank": "that window came back blank - it may block screenshots, or the screen is locked",
    "write": "could not save the picture of that window",
    "old": "picturing a window needs macOS 14 or later",
    "timeout": "picturing that window took too long - try again",
    "exited": "Flow's key helper stopped - quit Flow and start it again",
}


def _png_size(path: str) -> tuple[int, int] | None:
    """A PNG's width and height, from its header."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def _capture_mac(window: int, app: str) -> tuple[Shot | None, str]:
    helper = _helper
    if helper is None or not getattr(helper, "alive", False):
        return None, ("screen context on a Mac needs Flow's key helper - start Flow from "
                      "Flow.app, or install Xcode's command line tools")
    _maybe_cleanup_stale()
    folder = tempfile.mkdtemp(prefix="flow-screen-")
    real = os.path.realpath(folder)
    with _ACTIVE_LOCK:
        _ACTIVE_FOLDERS.add(real)
    path = os.path.join(folder, FILE_NAME)
    try:
        why = helper.shot(int(window), path, MAX_EDGE)
        size = _png_size(path) if why is None else None
    except BaseException:
        with _ACTIVE_LOCK:
            _ACTIVE_FOLDERS.discard(real)
        shutil.rmtree(folder, ignore_errors=True)
        raise
    if size is None or min(size) < 1:
        with _ACTIVE_LOCK:
            _ACTIVE_FOLDERS.discard(real)
        shutil.rmtree(folder, ignore_errors=True)
        return None, MAC_SHOT_REASONS.get(why or "write",
                                          f"could not picture that window ({why})")
    return Shot(path=path, folder=folder, app=app, width=size[0], height=size[1],
                hwnd=int(window)), ""


def capture(hwnd: int | None, app: str = "") -> tuple[Shot | None, str]:
    """Picture the window `hwnd`. Returns `(shot, "")`, or `(None, why not)`.

    The reason is a sentence for the pill: what the user can do about it, not a Win32
    error number. Nothing is sent and nothing is kept on any failure.
    """
    if sys.platform == "darwin":
        if not hwnd:
            return None, "no window to picture yet - click into the one you mean, then try again"
        return _capture_mac(int(hwnd), app)
    if sys.platform != "win32":
        return None, "screen context needs the Windows build - there is no window to picture here"
    if not hwnd:
        return None, "no window to picture yet - click into the one you mean, then try again"
    import ctypes

    # Sizes measured in the same pixels PrintWindow draws in, for the length of the
    # capture: the *window's own* DPI awareness, taken on by this thread. Both ways of
    # getting that wrong were measured. A thread less aware than the window is told
    # its scaled size while PrintWindow draws it at its real one, so on a 150 % display
    # the picture came back as the top-left two thirds of the window. A thread more
    # aware than the window - a DPI-unaware app on a 200 % display - is told its real
    # size while PrintWindow draws it at its logical one: the window filled a quarter
    # of the picture and the agent read "the rest is black" (2026-12-04). Per-thread and
    # put back after, so nothing else Flow draws changes scale under it.
    user32 = ctypes.WinDLL("user32")
    set_ctx = getattr(user32, "SetThreadDpiAwarenessContext", None)
    own_ctx = getattr(user32, "GetWindowDpiAwarenessContext", None)
    before = None
    if set_ctx is not None:
        set_ctx.argtypes = [ctypes.c_void_p]
        set_ctx.restype = ctypes.c_void_p
        want = None
        if own_ctx is not None:
            own_ctx.argtypes = [ctypes.c_void_p]
            own_ctx.restype = ctypes.c_void_p
            want = own_ctx(ctypes.c_void_p(int(hwnd)))
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 when the window's cannot be read.
        before = set_ctx(ctypes.c_void_p(want or -4))
    try:
        return _capture_windows(int(hwnd), app)
    except OSError as e:
        return None, f"could not picture that window ({e.__class__.__name__})"
    finally:
        if set_ctx is not None and before:
            set_ctx(ctypes.c_void_p(before))


def _capture_windows(hwnd: int, app: str) -> tuple[Shot | None, str]:
    import ctypes
    from ctypes import wintypes

    import numpy as np

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetStretchBltMode.restype = ctypes.c_int
    gdi32.SetBrushOrgEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    gdi32.SetBrushOrgEx.restype = wintypes.BOOL
    gdi32.StretchBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.StretchBlt.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                                ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    gdi32.GetDIBits.restype = ctypes.c_int

    if not user32.IsWindow(hwnd):
        return None, "that window has closed - click into the one you mean, then try again"
    if user32.IsIconic(hwnd):
        return None, "that window is minimised - bring it back, then try again"
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None, "could not find where that window is"
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width < MIN_EDGE or height < MIN_EDGE:
        return None, "that window is too small to picture"
    out_w, out_h = scaled(width, height)

    PW_RENDERFULLCONTENT = 0x2  # Chrome, Edge and anything else composed by DWM
    HALFTONE = 4
    SRCCOPY = 0x00CC0020

    screen_dc = full_dc = small_dc = full_bmp = small_bmp = old_full = old_small = None
    try:
        screen_dc = user32.GetDC(None)
        if not screen_dc:
            return None, "could not picture that window"
        full_dc = gdi32.CreateCompatibleDC(screen_dc)
        small_dc = gdi32.CreateCompatibleDC(screen_dc)
        if not full_dc or not small_dc:
            return None, "could not picture that window"
        full_bmp = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
        small_bmp = gdi32.CreateCompatibleBitmap(screen_dc, out_w, out_h)
        if not full_bmp or not small_bmp:
            return None, "could not picture that window"
        old_full = gdi32.SelectObject(full_dc, full_bmp)
        old_small = gdi32.SelectObject(small_dc, small_bmp)
        if not old_full or not old_small:
            return None, "could not picture that window"
        if not user32.PrintWindow(hwnd, full_dc, PW_RENDERFULLCONTENT):
            return None, "Windows would not picture that window"
        gdi32.SetStretchBltMode(small_dc, HALFTONE)
        gdi32.SetBrushOrgEx(small_dc, 0, 0, None)  # HALFTONE's own requirement
        if not gdi32.StretchBlt(small_dc, 0, 0, out_w, out_h,
                                full_dc, 0, 0, width, height, SRCCOPY):
            return None, "could not shrink the picture of that window"

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                        ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        info = BITMAPINFOHEADER()
        info.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.biWidth = out_w
        info.biHeight = -out_h  # top-down rows, the order a PNG writes them in
        info.biPlanes = 1
        info.biBitCount = 32
        buf = ctypes.create_string_buffer(out_w * out_h * 4)
        # SelectObject out first: GetDIBits wants the bitmap not selected into a DC.
        gdi32.SelectObject(small_dc, old_small)
        old_small = None
        if gdi32.GetDIBits(small_dc, small_bmp, 0, out_h, buf, ctypes.byref(info), 0) != out_h:
            return None, "could not read the picture of that window"
    finally:
        if small_dc and old_small:
            gdi32.SelectObject(small_dc, old_small)
        if full_dc and old_full:
            gdi32.SelectObject(full_dc, old_full)
        if small_bmp:
            gdi32.DeleteObject(small_bmp)
        if full_bmp:
            gdi32.DeleteObject(full_bmp)
        if small_dc:
            gdi32.DeleteDC(small_dc)
        if full_dc:
            gdi32.DeleteDC(full_dc)
        if screen_dc:
            user32.ReleaseDC(None, screen_dc)

    bgra = np.frombuffer(buf.raw, dtype=np.uint8).reshape(out_h, out_w, 4)
    rgb = np.ascontiguousarray(bgra[:, :, 2::-1])
    if not rgb.any():
        # All black: the window drew nothing for PrintWindow. Protected video and some
        # GPU-only surfaces do this, and a black square answered confidently is worse
        # than no answer.
        return None, "that window came back blank - it may block screenshots"
    return save(rgb.tobytes(), out_w, out_h, app, hwnd), ""


def frame(hwnd: int | None) -> tuple[int, int, int, int] | None:
    """Where the window `hwnd` is drawn, as `(left, top, right, bottom)` screen pixels.

    The outline the pill draws round a pictured window goes here, so it is the edge the
    eye sees: DWM's extended frame bounds, not `GetWindowRect`, which on Windows 10 and
    later includes an invisible resize border several pixels wide on three sides and
    would put the outline floating off the window. None when the window is gone,
    minimised, or there is no Windows to ask.
    """
    if sys.platform == "darwin" and hwnd:
        return _frame_mac(int(hwnd))
    if sys.platform != "win32" or not hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32")
        dwmapi = ctypes.WinDLL("dwmapi")
    except OSError:
        return None
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    if (not user32.IsWindow(hwnd) or user32.IsIconic(hwnd)
            or not user32.IsWindowVisible(hwnd)):
        return None
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                             ctypes.c_void_p, wintypes.DWORD]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    rect = wintypes.RECT()
    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
                                    ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
    if rect.right - rect.left < MIN_EDGE or rect.bottom - rect.top < MIN_EDGE:
        return None
    return rect.left, rect.top, rect.right, rect.bottom


def _frame_mac(window: int) -> tuple[int, int, int, int] | None:
    """The window server's bounds for `window`, in points from the top-left of the
    main display: the coordinates Tk places the glow in. None when it is gone or not on
    screen."""
    from . import windows_mac  # noqa: PLC0415 - a Mac-only module

    try:
        # On screen only: a minimised window, or one on another Space, has nowhere to
        # glow, as Windows' `IsIconic` says for its own.
        info = next((w for w in windows_mac._windows(windows_mac._ON_SCREEN)
                     if w["number"] == window), None)
    except (OSError, ValueError, TypeError):
        return None
    if not info:
        return None
    x, y, w, h = info["frame"]
    if w < MIN_EDGE or h < MIN_EDGE:
        return None
    return round(x), round(y), round(x + w), round(y + h)
