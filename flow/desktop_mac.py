"""Display coordinates shared by the Mac Ask eye and DeskDive."""
from contextlib import contextmanager
import ctypes as c
from functools import lru_cache
from math import modf
import sys

from .deskdive import Display, DeskDiveError


class Rect(c.Structure):
    _fields_ = [(axis, c.c_double) for axis in ("x", "y", "width", "height")]


@lru_cache
def _graphics():
    if sys.platform != "darwin":
        raise DeskDiveError("DeskDive requires macOS.")
    cg = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    ptr, size = c.c_void_p, c.c_size_t
    for name, result, args in (
        ("CGGetActiveDisplayList", c.c_int, [c.c_uint, c.POINTER(c.c_uint), c.POINTER(c.c_uint)]),
        ("CGDisplayBounds", Rect, [c.c_uint]),
        ("CGDisplayIsMain", c.c_int, [c.c_uint]),
        ("CGDisplayMirrorsDisplay", c.c_uint, [c.c_uint]),
        ("CGDisplayCopyDisplayMode", ptr, [c.c_uint]),
        ("CGDisplayModeGetWidth", size, [ptr]),
        ("CGDisplayModeGetPixelWidth", size, [ptr]),
        ("CGDisplayModeRelease", None, [ptr]),
        ("CGWindowListCopyWindowInfo", ptr, [c.c_uint, c.c_uint]),
        ("CFRelease", None, [ptr]),
        ("CGDataProviderCreateWithData", ptr, [ptr, ptr, size, ptr]),
        ("CGDataProviderRelease", None, [ptr]),
        ("CGImageCreateWithJPEGDataProvider", ptr, [ptr, ptr, c.c_bool, c.c_int]),
        ("CGImageRelease", None, [ptr]),
        ("CGImageGetWidth", size, [ptr]),
        ("CGImageGetHeight", size, [ptr]),
        ("CGColorSpaceCreateDeviceRGB", ptr, []),
        ("CGColorSpaceRelease", None, [ptr]),
        ("CGBitmapContextCreate", ptr, [ptr, size, size, size, size, ptr, c.c_uint]),
        ("CGContextRelease", None, [ptr]),
        ("CGContextDrawImage", None, [ptr, Rect, ptr]),
    ):
        func = getattr(cg, name)
        func.restype, func.argtypes = result, args
    return cg


@lru_cache(maxsize=None)
def _send(restype, *argtypes):
    from .ui import _objc_send
    return _objc_send(restype, *argtypes)


@lru_cache(maxsize=1)
def _objc_pool():
    if sys.platform != "darwin":
        return None
    try:
        objc = c.CDLL("/usr/lib/libobjc.A.dylib")
        push = objc.objc_autoreleasePoolPush
        push.restype, push.argtypes = c.c_void_p, []
        pop = objc.objc_autoreleasePoolPop
        pop.restype, pop.argtypes = None, [c.c_void_p]
        return push, pop
    except (AttributeError, OSError):
        return None


@contextmanager
def _autorelease_pool():
    fns = _objc_pool()
    pool = fns[0]() if fns else None
    try:
        yield
    finally:
        if fns and pool is not None:
            fns[1](pool)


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


def screen_bounds(display):
    """Logical Tk screen bounds `(x, y, width, height)` for a Display."""
    try:
        cg = _graphics()
        if isinstance(display.id, str) and display.id.isdigit():
            rect = cg.CGDisplayBounds(int(display.id))
            if rect.width > 0 and rect.height > 0:
                return int(rect.x), int(rect.y), int(rect.width), int(rect.height)
    except (DeskDiveError, OSError, ValueError):
        pass
    return display.x, display.y, display.width, display.height


def focus():
    """Foreground process and top normal-layer window number, never the title."""
    from .ui import mac_front_pid
    with _autorelease_pool():
        pid = mac_front_pid()
        cg = _graphics()
        windows = cg.CGWindowListCopyWindowInfo(17, 0)
        if not windows or not pid:
            if windows:
                cg.CFRelease(windows)
            raise DeskDiveError("No active application.")
        try:
            got = _send(c.c_ulong)
            at_fn = _send(c.c_void_p, c.c_ulong)
            get_fn = _send(c.c_void_p, c.c_void_p)
            dbl_fn = _send(c.c_double)
            if None in (got, at_fn, get_fn, dbl_fn):
                raise DeskDiveError("No active application.")
            count, _, sel = got
            at = at_fn[0]
            get = get_fn[0]
            dbl = dbl_fn[0]

            def number(row, key):
                value = get(row, sel(b"objectForKey:"), c.c_void_p.in_dll(cg, key))
                return count(value, sel(b"unsignedIntegerValue")) if value else 0

            def alpha(row):
                value = get(row, sel(b"objectForKey:"), c.c_void_p.in_dll(cg, "kCGWindowAlpha"))
                return dbl(value, sel(b"doubleValue")) if value else 0.0

            for index in range(count(windows, sel(b"count"))):
                row = at(windows, sel(b"objectAtIndex:"), index)
                if (number(row, "kCGWindowOwnerPID") == pid
                        and number(row, "kCGWindowLayer") == 0
                        and alpha(row) > 0):
                    return pid, number(row, "kCGWindowNumber")
            return pid, 0
        finally:
            cg.CFRelease(windows)


def running_apps():
    """Regular Mac apps for the local target selector. Never sent to the model."""
    import os
    with _autorelease_pool():
        try:
            got = _send(c.c_void_p)
            num_fn = _send(c.c_long)
            pid_fn = _send(c.c_int)
            at_fn = _send(c.c_void_p, c.c_ulong)
            str_fn = _send(c.c_char_p)
            if None in (got, num_fn, pid_fn, at_fn, str_fn):
                return []
            send, cls, sel = got
            number = num_fn[0]
            pid_of = pid_fn[0]
            at = at_fn[0]
            string = str_fn[0]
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
    with ExitStack() as stack:
        def own(kind, create, *args):
            obj = getattr(cg, create)(*args)
            if not obj:
                raise DeskDiveError("Cannot decode DeskDive image.")
            stack.callback(getattr(cg, kind + "Release"), obj)
            return obj

        source = own("CGDataProvider", "CGDataProviderCreateWithData", None, data, len(data), None)
        image = own("CGImage", "CGImageCreateWithJPEGDataProvider", source, None, False, 0)
        if cg.CGImageGetWidth(image) != width or cg.CGImageGetHeight(image) != height:
            raise DeskDiveError("Unexpected DeskDive image size.")
        space = own("CGColorSpace", "CGColorSpaceCreateDeviceRGB")
        pixels = c.create_string_buffer(width * height * 4)
        ctx = own("CGContext", "CGBitmapContextCreate",
                  pixels, width, height, 8, width * 4, space, 5)  # RGBX
        cg.CGContextDrawImage(ctx, Rect(0, 0, width, height), image)
        rgb = bytearray(pixels.raw)
        del rgb[3::4]
        return png(rgb, width, height)
