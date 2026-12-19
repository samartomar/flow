"""Display coordinates shared by the Mac Ask eye and DeskDive."""
import ctypes as c
from functools import lru_cache
from math import modf

from .deskdive import Display, DeskDiveError


class Rect(c.Structure):
    _fields_ = [(axis, c.c_double) for axis in ("x", "y", "width", "height")]


@lru_cache
def _graphics():
    cg = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    for name, result, args in (
        ("CGGetActiveDisplayList", c.c_int, [c.c_uint, c.POINTER(c.c_uint), c.POINTER(c.c_uint)]),
        ("CGDisplayBounds", Rect, [c.c_uint]),
        ("CGDisplayIsMain", c.c_int, [c.c_uint]),
        ("CGDisplayMirrorsDisplay", c.c_uint, [c.c_uint]),
        ("CGDisplayCopyDisplayMode", c.c_void_p, [c.c_uint]),
        ("CGDisplayModeGetWidth", c.c_size_t, [c.c_void_p]),
        ("CGDisplayModeGetPixelWidth", c.c_size_t, [c.c_void_p]),
        ("CGDisplayModeRelease", None, [c.c_void_p]),
    ):
        func = getattr(cg, name)
        func.restype, func.argtypes = result, args
    return cg


def displays():
    cg = _graphics()
    ids, count = (c.c_uint * 32)(), c.c_uint()
    if cg.CGGetActiveDisplayList(len(ids), ids, c.byref(count)):
        raise DeskDiveError("Could not list displays.")
    rows = []
    for i in ids[:count.value]:
        if cg.CGDisplayMirrorsDisplay(i):
            continue
        mode = cg.CGDisplayCopyDisplayMode(i)
        if not mode:
            raise DeskDiveError("Display disconnected.")
        try:
            scale = cg.CGDisplayModeGetPixelWidth(mode) / cg.CGDisplayModeGetWidth(mode)
        finally:
            cg.CGDisplayModeRelease(mode)
        rows.append((str(i), bool(cg.CGDisplayIsMain(i)), cg.CGDisplayBounds(i), scale))
    return layout(rows)


def layout(rows):
    # Preserve adjacent edges across Retina and non-Retina displays. DeskDive
    # shifts only by the extra physical pixels of screens preceding each edge.
    def pixels(value):
        # Match DeskDive's Rust rounding at a half pixel.
        fraction, whole = modf(value)
        return int(whole) + (fraction >= .5) - (fraction <= -.5)

    def offsets(axis, size):
        ends, values = [], {}
        origin = 0
        for i, main, bounds, scale in sorted(rows, key=lambda r: getattr(r[2], axis)):
            start, length = getattr(bounds, axis), getattr(bounds, size)
            shift = max(0, max((extra for edge, extra in ends if edge <= start), default=0))
            values[i] = pixels(start + shift)
            if main:
                origin = values[i]
            ends.append((start + length, shift + length * (scale - 1)))
        return {i: n - origin for i, n in values.items()}

    x, y = offsets("x", "width"), offsets("y", "height")
    return [Display(i, x[i], y[i], pixels(rect.width * scale), pixels(rect.height * scale))
            for i, _, rect, scale in rows]


def focus():
    """Foreground process and top normal-layer window number, never the title."""
    from .ui import mac_front_pid, _objc_send
    pid = mac_front_pid()
    cg = _graphics()
    cg.CGWindowListCopyWindowInfo.argtypes = [c.c_uint, c.c_uint]
    cg.CGWindowListCopyWindowInfo.restype = c.c_void_p
    cg.CFRelease.argtypes = [c.c_void_p]
    cg.CFRelease.restype = None
    windows = cg.CGWindowListCopyWindowInfo(17, 0)
    if not windows or not pid:
        if windows:
            cg.CFRelease(windows)
        raise DeskDiveError("No active application.")
    try:
        count, _, sel = _objc_send(c.c_ulong)
        at = _objc_send(c.c_void_p, c.c_ulong)[0]
        get = _objc_send(c.c_void_p, c.c_void_p)[0]
        def number(row, key):
            value = get(row, sel(b"objectForKey:"), c.c_void_p.in_dll(cg, key))
            return count(value, sel(b"unsignedIntegerValue")) if value else 0
        for index in range(count(windows, sel(b"count"))):
            row = at(windows, sel(b"objectAtIndex:"), index)
            if number(row, "kCGWindowOwnerPID") == pid and number(row, "kCGWindowLayer") == 0:
                return pid, number(row, "kCGWindowNumber")
        return pid, 0
    finally:
        cg.CFRelease(windows)


def running_apps():
    """Regular Mac apps for the local target selector. Never sent to the model."""
    import os
    from .ui import _objc_send
    try:
        send, cls, sel = _objc_send(c.c_void_p)
        number = _objc_send(c.c_long)[0]
        pid_of = _objc_send(c.c_int)[0]
        at = _objc_send(c.c_void_p, c.c_ulong)[0]
        string = _objc_send(c.c_char_p)[0]
        workspace = send(cls(b"NSWorkspace"), sel(b"sharedWorkspace"))
        apps = send(workspace, sel(b"runningApplications"))
        rows = []
        for i in range(number(apps, sel(b"count"))):
            app = at(apps, sel(b"objectAtIndex:"), i)
            pid = pid_of(app, sel(b"processIdentifier"))
            if pid in (0, os.getpid(), os.getppid()) or number(app, sel(b"activationPolicy")):
                continue
            name = string(send(app, sel(b"localizedName")), sel(b"UTF8String"))
            if name:
                rows.append((name.decode("utf-8", "replace"), pid))
        return sorted(rows)
    except (OSError, TypeError, ValueError):
        return []


def jpeg_png(data, width, height):
    """Decode the v0.4 MCP JPEG in memory for Tk and Ask's PNG consumers."""
    from contextlib import ExitStack
    from .screen import png

    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise DeskDiveError("Invalid DeskDive JPEG.")
    cg = _graphics()
    ptr, size = c.c_void_p, c.c_size_t
    with ExitStack() as stack:
        def own(kind, create, types, *args):
            fn = getattr(cg, create)
            fn.restype, fn.argtypes = ptr, types
            obj = fn(*args)
            if not obj:
                raise DeskDiveError("Cannot decode DeskDive image.")
            release = getattr(cg, kind + "Release")
            release.restype, release.argtypes = None, [ptr]
            stack.callback(release, obj)
            return obj

        source = own("CGDataProvider", "CGDataProviderCreateWithData",
                     [ptr, ptr, size, ptr], None, data, len(data), None)
        image = own("CGImage", "CGImageCreateWithJPEGDataProvider",
                    [ptr, ptr, c.c_bool, c.c_int], source, None, False, 0)
        for fn, expected in ((cg.CGImageGetWidth, width), (cg.CGImageGetHeight, height)):
            fn.restype, fn.argtypes = size, [ptr]
            if fn(image) != expected:
                raise DeskDiveError("Unexpected DeskDive image size.")
        space = own("CGColorSpace", "CGColorSpaceCreateDeviceRGB", [])
        pixels = c.create_string_buffer(width * height * 4)
        ctx = own("CGContext", "CGBitmapContextCreate", [ptr, size, size, size, size, ptr, c.c_uint],
                  pixels, width, height, 8, width * 4, space, 5)  # RGBX
        cg.CGContextDrawImage.restype = None
        cg.CGContextDrawImage.argtypes = [ptr, Rect, ptr]
        cg.CGContextDrawImage(ctx, Rect(0, 0, width, height), image)
        rgb = bytearray(pixels.raw)
        del rgb[3::4]
        return png(rgb, width, height)
