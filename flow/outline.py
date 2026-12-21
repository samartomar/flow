"""The glow round a window Ask is about to be shown (decisions.md 2026-12-04).

A picture you cannot see is a picture you cannot trust. While a picture of a window is
waiting to go with the next question, that window glows in Ask's own violet, so which
window it is - and that there is one at all - is visible on the window itself, not in a
note that scrolls away. Copilot Vision settled the same question the same way: a glow
round whatever it can see.

It was a 4 px line drawn just inside the window's edge, and the first person to use it
asked for a soft glow instead: a line that thin is lost on a dark or busy window edge.
The glow is a few concentric rings, each four plain bars at its own opacity, strongest
at the window's edge and fading outward. A bar is a plain filled rectangle, so there is
nothing to colour-key, and each is taken out of the activation chain and made
click-through: the glow never takes the focus or a click from the window it is round.
On a side where the window meets its screen's edge - every side, when it is maximised -
the rings fade inward instead, since outward there is no screen to draw on.

Windows and the Mac (Mac parity slice 6): there each bar is a Tk window at the ring's
opacity, made click-through and non-activating by `ui.mac_panel`. Elsewhere every call is
a no-op, since there is no window to outline.
"""

from __future__ import annotations

import inspect
import sys
import tkinter as tk

#: The glow's rings, nearest the window's edge first: how many, how wide each is in
#: screen pixels at 100 % scale, and the opacity of the first. Each further ring is
#: fainter, falling off as a square so the outer edge melts rather than stops.
RINGS = 6
RING_WIDTH = 3
FIRST_ALPHA = 0.85

#: Extended window styles for a bar: layered and transparent to the mouse, a tool
#: window so it never reaches the taskbar or Alt+Tab, and never activated.
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_GWL_EXSTYLE = -20


def bars(rect: tuple[int, int, int, int], t: int = RING_WIDTH) -> list[tuple[int, int, int, int]]:
    """One ring: the four bars - top, bottom, left, right - as `(x, y, w, h)`, inside `rect`."""
    left, top, right, bottom = rect
    w, h = max(0, right - left), max(0, bottom - top)
    t = max(0, min(t, w, h))
    return [
        (left, top, w, t),
        (left, bottom - t, w, t),
        (left, top + t, t, max(0, h - 2 * t)),
        (right - t, top + t, t, max(0, h - 2 * t)),
    ]


def alpha(k: int, rings: int = RINGS) -> float:
    """The opacity of ring `k`, counting from 0 at the window's edge."""
    return FIRST_ALPHA * (1 - k / rings) ** 2


def glow(rect: tuple[int, int, int, int], screen: tuple[int, int, int, int] | None = None,
         rings: int = RINGS, width: int = RING_WIDTH) -> list[tuple[int, int, int, int, float]]:
    """Every bar of the glow round `rect`, as `(x, y, w, h, alpha)`, ring by ring.

    Outside `rect`, except on a side where the glow would leave `screen` (the monitor the
    window is on): there it runs inward from the edge instead."""
    left, top, right, bottom = rect
    span = rings * width
    if screen is None:
        out = (True, True, True, True)
    else:
        sl, st, sr, sb = screen
        out = (left - span >= sl, top - span >= st, right + span <= sr, bottom + span <= sb)
    out_l, out_t, out_r, out_b = out
    found = []
    for k in range(rings):
        a = alpha(k, rings)
        ring = (left - (k + 1) * width if out_l else left + k * width,
                top - (k + 1) * width if out_t else top + k * width,
                right + (k + 1) * width if out_r else right - k * width,
                bottom + (k + 1) * width if out_b else bottom - k * width)
        found += [(x, y, w, h, a) for x, y, w, h in bars(ring, width)]
    return found


_PANEL_POS_CACHE: tuple[object, str | None] | None = None


def _mac_panel_params(mac_panel) -> tuple[str | None, bool]:
    global _PANEL_POS_CACHE
    cached = _PANEL_POS_CACHE
    if cached is not None and cached[0] is mac_panel:
        return cached[1]
    param_name: str | None = None
    supports_batch = False
    try:
        params = inspect.signature(mac_panel).parameters
        for candidate in ("pos", "origin", "xy", "at"):
            param = params.get(candidate)
            if param is not None and param.kind != inspect.Parameter.VAR_KEYWORD:
                param_name = candidate
                break
        supports_batch = all(
            (p := params.get(name)) is not None and p.kind != inspect.Parameter.VAR_KEYWORD
            for name in ("update", "screens", "windows")
        )
    except (TypeError, ValueError):
        param_name = None
        supports_batch = False
    _PANEL_POS_CACHE = (mac_panel, (param_name, supports_batch))
    return param_name, supports_batch


def _mac_panel_pos_param(mac_panel) -> str | None:
    return _mac_panel_params(mac_panel)[0]


class Outline:
    """The glow round one window, shown and hidden as the picture comes and goes."""

    def __init__(self, root, colour: str) -> None:
        self.root = root
        self.colour = colour
        self._bars: list = []
        self._rect: tuple | None = None
        #: Bars a Mac has made click-through (`show`).
        self._through: set = set()
        self._defer_click = False

    @property
    def shown(self) -> tuple | None:
        """The rectangle glowing now, or None."""
        return self._rect

    def show(self, rect: tuple[int, int, int, int] | None) -> None:
        """Glow round `rect` (screen pixels), or hide the glow when it is None."""
        if rect is None:
            self.hide()
            return
        if sys.platform not in ("win32", "darwin") or rect == self._rect:
            return
        width = max(1, round(RING_WIDTH * _scale(self.root)))
        pieces = glow(rect, _monitor(rect), RINGS, width)
        if not self._bars:
            self._defer_click = sys.platform == "win32"
            try:
                self._bars = [self._bar(a) for *_r, a in pieces]
            finally:
                self._defer_click = False
            if sys.platform == "win32":
                try:
                    self.root.update_idletasks()
                except (tk.TclError, AttributeError):
                    pass
                for win, (*_r, a) in zip(self._bars, pieces):
                    _click_through(win, a, update=False)
        mac_panel = None
        pos_param = None
        supports_batch = False
        mac_snapshot = None
        if sys.platform == "darwin":
            from .ui import mac_panel as _mac_panel  # noqa: PLC0415

            mac_panel = _mac_panel
            pos_param, supports_batch = _mac_panel_params(mac_panel)
            if supports_batch:
                from .ui import _mac_window_snapshot as _mac_snapshot  # noqa: PLC0415

                mac_snapshot = _mac_snapshot
        pending_mac: list[tuple] = []
        for win, (x, y, w, h, _a) in zip(self._bars, pieces):
            if w <= 0 or h <= 0:
                win.withdraw()
                continue
            win.geometry(f"{w}x{h}+{x}+{y}")
            win.deiconify()
            win.attributes("-topmost", True)
            if mac_panel is not None and win not in self._through:
                pending_mac.append((win, x, y, w, h))
        if pending_mac and mac_panel is not None:
            screens = windows = None
            if supports_batch:
                try:
                    self.root.update_idletasks()
                except (tk.TclError, AttributeError):
                    pass
                if mac_snapshot is not None:
                    screens, windows = mac_snapshot()
            for win, x, y, w, h in pending_mac:
                # Once a bar has a frame to be found by: the NSWindow is looked up by it.
                extra = {pos_param: (x, y)} if pos_param else {}
                if supports_batch:
                    extra.update(update=False, screens=screens, windows=windows)
                if mac_panel(win, (w, h), ignore_mouse=True, **extra):
                    self._through.add(win)
        self._rect = rect

    def hide(self) -> None:
        if self._rect is None:
            return
        self._rect = None
        for win in self._bars:
            try:
                win.withdraw()
            except tk.TclError:
                pass

    def close(self) -> None:
        self._rect = None
        for win in self._bars:
            try:
                win.destroy()
            except tk.TclError:
                pass
        self._bars = []
        self._through = set()

    def _bar(self, opacity: float = 1.0):
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=self.colour)
        win.attributes("-topmost", True)
        if not self._defer_click:
            _click_through(win, opacity)
        return win


def _scale(root) -> float:
    """Flow's display scale (1.0 at 96 dpi), so the glow is as wide to the eye on a
    200 % screen as on a 100 % one."""
    try:
        return max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
    except (tk.TclError, AttributeError, TypeError, ValueError):
        return 1.0


_WIN32_BINDINGS = None


def _win32():
    global _WIN32_BINDINGS
    if _WIN32_BINDINGS is not None:
        return _WIN32_BINDINGS
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    user32 = ctypes.WinDLL("user32")
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    user32.MonitorFromRect.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    get = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    put = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get.restype = ctypes.c_ssize_t
    get.argtypes = [ctypes.c_void_p, ctypes.c_int]
    put.restype = ctypes.c_ssize_t
    put.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                                  ctypes.c_ubyte, ctypes.c_uint]
    _WIN32_BINDINGS = (ctypes, wintypes, user32, MONITORINFO, get, put)
    return _WIN32_BINDINGS


def _monitor(rect: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    """The bounds of the monitor most of `rect` is on, or None if Windows will not say."""
    if sys.platform == "darwin":
        from .ui import _mac_screens, _nearest_screen  # noqa: PLC0415

        screens = _mac_screens()
        if not screens:
            return None
        cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
        return _nearest_screen(cx, cy, screens)[0]
    try:
        ctypes, wintypes, user32, MONITORINFO, _get, _put = _win32()
        mon = user32.MonitorFromRect(ctypes.byref(wintypes.RECT(*rect)), 2)  # NEAREST
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return None
        r = info.rcMonitor
        return (r.left, r.top, r.right, r.bottom)
    except Exception:
        return None


def _click_through(win, opacity: float = 1.0, *, update: bool = True) -> None:
    """Make `win` ignore the mouse and never activate, at `opacity`. Best effort: a bar that took a
    click would be a nuisance, not a fault, so a refusal here is not raised."""
    if sys.platform == "darwin":
        # Tk's own window alpha; the mouse and activation are `show`'s, once the bar
        # has a frame the NSWindow can be found by.
        try:
            win.attributes("-alpha", max(0.01, min(1.0, opacity)))
        except tk.TclError:
            pass
        return
    try:
        _ctypes, _wintypes, user32, _info, get, put = _win32()
        if update:
            win.update_idletasks()
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = get(hwnd, _GWL_EXSTYLE)
        put(hwnd, _GWL_EXSTYLE, style | _WS_EX_LAYERED | _WS_EX_TRANSPARENT
            | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE)
        # A layered window draws nothing until it is given an alpha.
        level = max(1, min(255, round(255 * opacity)))
        user32.SetLayeredWindowAttributes(hwnd, 0, level, 0x2)  # LWA_ALPHA
    except Exception:
        pass
