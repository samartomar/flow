"""The outline round a window Ask is about to be shown (decisions.md 2026-12-04).

A picture you cannot see is a picture you cannot trust. While a picture of a window is
waiting to go with the next question, that window wears a thin line in Ask's own violet,
so which window it is - and that there is one at all - is visible on the window itself,
not in a note that scrolls away. Copilot Vision settled the same question the same way:
a glow round whatever it can see.

Four thin bars rather than one window with a hole in it. A bar is a plain filled
rectangle, so there is nothing to make transparent and nothing to colour-key, and each
is taken out of the activation chain and made click-through: the outline never takes
the focus or a click from the window it is drawn on. Drawn just *inside* the window's
visible edge, because outside it a maximised window's outline would be off the screen.

Windows only; elsewhere every call is a no-op, since there is no window to outline.
"""

from __future__ import annotations

import sys
import tkinter as tk

#: How thick the line is, in screen pixels: enough to see from across the room, thin
#: enough not to cover a scrollbar's arrow.
THICKNESS = 4

#: Extended window styles for a bar: layered and transparent to the mouse, a tool
#: window so it never reaches the taskbar or Alt+Tab, and never activated.
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_GWL_EXSTYLE = -20


def bars(rect: tuple[int, int, int, int], t: int = THICKNESS) -> list[tuple[int, int, int, int]]:
    """The four bars - top, bottom, left, right - as `(x, y, w, h)`, inside `rect`."""
    left, top, right, bottom = rect
    w, h = right - left, bottom - top
    return [
        (left, top, w, t),
        (left, bottom - t, w, t),
        (left, top + t, t, max(0, h - 2 * t)),
        (right - t, top + t, t, max(0, h - 2 * t)),
    ]


class Outline:
    """Four bars round one window, shown and hidden as the picture comes and goes."""

    def __init__(self, root, colour: str) -> None:
        self.root = root
        self.colour = colour
        self._bars: list = []
        self._rect: tuple | None = None

    @property
    def shown(self) -> tuple | None:
        """The rectangle outlined now, or None."""
        return self._rect

    def show(self, rect: tuple[int, int, int, int] | None) -> None:
        """Outline `rect` (screen pixels), or hide the outline when it is None."""
        if rect is None:
            self.hide()
            return
        if sys.platform != "win32" or rect == self._rect:
            return
        if not self._bars:
            self._bars = [self._bar() for _ in range(4)]
        for win, (x, y, w, h) in zip(self._bars, bars(rect)):
            if w <= 0 or h <= 0:
                win.withdraw()
                continue
            win.geometry(f"{w}x{h}+{x}+{y}")
            win.deiconify()
            win.attributes("-topmost", True)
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

    def _bar(self):
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=self.colour)
        win.attributes("-topmost", True)
        _click_through(win)
        return win


def _click_through(win) -> None:
    """Make `win` ignore the mouse and never activate. Best effort: a bar that took a
    click would be a nuisance, not a fault, so a refusal here is not raised."""
    try:
        import ctypes

        win.update_idletasks()
        user32 = ctypes.WinDLL("user32")
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        get = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        put = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        get.restype = ctypes.c_ssize_t
        get.argtypes = [ctypes.c_void_p, ctypes.c_int]
        put.restype = ctypes.c_ssize_t
        put.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        style = get(hwnd, _GWL_EXSTYLE)
        put(hwnd, _GWL_EXSTYLE, style | _WS_EX_LAYERED | _WS_EX_TRANSPARENT
            | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE)
        # A layered window draws nothing until it is given an alpha: fully opaque.
        user32.SetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                                      ctypes.c_ubyte, ctypes.c_uint]
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, 0x2)  # LWA_ALPHA
    except Exception:
        pass
