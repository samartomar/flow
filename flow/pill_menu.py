"""The Mac pill's Plex popup. Keep Tk's menu model for checkbuttons and invocation."""

from __future__ import annotations

import ctypes
import tkinter as tk
from pathlib import Path

from . import glyphs
from .ui import (CHIP, FONT_BODY, FONT_CHIP, MUTED, RING_OUTER, SHELL, TEXT,
                 _objc_send, _round_rect, _shell_window, mac_panel, mac_shape)


ASK_OPTIONS = "Ask options"
PILL_OPTIONS = "Pill options"
NEXT_STYLE = "Style for next dictation…"
DESKDIVE_SETUP = "DeskDive and local AI…"


def key_hint(shortcut):
    modifiers = {"ctrl": "⌃", "alt": "⌥", "option": "⌥", "opt": "⌥",
                 "shift": "⇧", "win": "⌘", "cmd": "⌘", "command": "⌘"}
    return "".join(modifiers.get(part.lower(), part.upper()) for part in shortcut.split("+"))


def deskdive_mark(canvas, x, y, *, small=False):
    """Show just the symbol from DeskDive's official dark wordmark."""
    # Cache each size on its canvas. Tk drops an image when its last Python reference dies.
    size = 16 if small else 20
    images = vars(canvas).setdefault("_deskdive_marks", {})
    if size not in images:
        path = Path(__file__).parent / "assets" / "deskdive" / f"mark-{size}.png"
        images[size] = tk.PhotoImage(master=canvas, file=str(path))
    canvas.create_image(x, y, image=images[size])


def _mark(canvas, label, y, selected):
    if selected:
        canvas.create_line(17, y, 21, y + 4, 29, y - 5, width=1.5, fill=TEXT)
        return
    if label == DESKDIVE_SETUP:
        deskdive_mark(canvas, 23, y, small=True)
        return
    if label == ASK_OPTIONS:
        glyphs.mode(canvas, 15, y - 8, MUTED, "converse", size=16)
        return
    if label == PILL_OPTIONS:
        _round_rect(canvas, 16, y - 4, 30, y + 4, 4, fill="", outline=MUTED)
        return
    for prefix, icon in (("Style for next dictation", glyphs.edit), ("Transforms…", glyphs.refine),
                         ("Settings…", glyphs.gear),
                         ("Paste last", glyphs.copy), ("Pin to ", glyphs.pin),
                         ("Unpin ", glyphs.pin), ("Microphone", glyphs.mic),
                         ("Project:", glyphs.folder), ("New conversation", glyphs.new),
                         ("Open notes", glyphs.draft), ("Hide the pill", glyphs.close)):
        if label.startswith(prefix) and label != "Hide the pill for an hour":
            icon(canvas, 15, y - 8, MUTED, size=16)
            return
    mark = {"Open Flow": "⌂", "Hide the pill for an hour": "Ⅱ", "Quit Flow": "◯"}.get(label)
    if label.startswith("Edit "):
        mark = "↗"
    if label.startswith("Flow in "):
        mark = "▣"
    if mark:
        canvas.create_text(23, y, text=mark, fill=MUTED, font=("Helvetica", -16))


def _watch_outside(panel, width, height, buttons):
    # Aqua can send FocusOut while a non-activating panel is mapping or
    # as the pointer crosses to its canvas. Only a new press outside
    # counts. Watch while the popup exists, without grabbing input.
    was_down = bool(buttons())

    def poll():
        nonlocal was_down
        try:
            if not panel.winfo_exists():
                return
            down = bool(buttons())
            if down and not was_down:
                x, y = panel.winfo_pointerxy()
                if not (0 <= x - panel.winfo_rootx() < width and
                        0 <= y - panel.winfo_rooty() < height):
                    panel.destroy()
                    return
        except tk.TclError:
            return
        was_down = down
        panel.master.after(25, poll)

    panel.master.after(25, poll)


class PillMenu(tk.Menu):
    popup = None
    _transient = False

    def __init__(self, parent):
        super().__init__(parent, tearoff=0)

    def _rows(self):
        top = 6
        last = self.index("end")
        if last is None:
            return
        for i in range(last + 1):
            kind = self.type(i)
            height = 7 if kind == "separator" else 26
            yield i, kind, top, top + height
            top += height

    def winfo_reqheight(self):
        return max((bottom for _, _, _, bottom in self._rows()), default=6) + 6

    def winfo_reqwidth(self):
        return 234

    def dismiss(self):
        panel = self.popup
        if panel is None:
            return
        try:
            panel.destroy()
        except tk.TclError:
            pass
        if self.popup is panel:
            self.popup = None
            if getattr(self.master, "_active_pill_menu", None) is self:
                self.master._active_pill_menu = None
            if self._transient:
                try:
                    self.destroy()
                except tk.TclError:
                    pass

    def tk_popup(self, x, y, entry=""):
        self.master._dismiss_pill_menu()
        left, top, right, bottom = self.master.work
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = max(left, min(x, max(left, right - w)))
        y = max(top, min(y, max(top, bottom - h)))
        # Allow the platform's scrolling menu for an unusually long list.
        if h > bottom - top or w > right - left:
            try:
                return super().tk_popup(x, y, entry)
            finally:
                if self._transient:
                    try:
                        self.destroy()
                    except tk.TclError:
                        pass
        panel = self.popup = tk.Toplevel(self.master)
        self.master._active_pill_menu = self
        choosing = False

        def closed(event):
            if event.widget is panel and self.popup is panel:
                self.popup = None
                self.master._active_pill_menu = None
                if self._transient and not choosing:
                    try:
                        self.destroy()
                    except tk.TclError:
                        pass

        panel.bind("<Destroy>", closed)
        panel.withdraw()
        _shell_window(panel, self.master.lite, 1.0)
        panel.geometry(f"{w}x{h}+{x}+{y}")
        canvas = tk.Canvas(panel, width=w, height=h, bg=SHELL, highlightthickness=0, bd=0)
        canvas.pack()
        bg_id = _round_rect(canvas, 1, 1, w - 1, h - 1, 12, fill=SHELL, outline=RING_OUTER, tags="bg")
        enabled = {}
        active = None
        for i, kind, start, end in self._rows():
            cy = (start + end) // 2
            if kind == "separator":
                canvas.create_line(12, cy, w - 12, cy, fill=RING_OUTER)
                continue
            label = self.entrycget(i, "label")
            heading = label in ("Refine writes as", "Ask answers as")
            if self.entrycget(i, "state") != "disabled":
                enabled[i] = (start, end)
            selected = False
            if kind in ("checkbutton", "radiobutton"):
                var_name = self.entrycget(i, "variable")
                if var_name:
                    try:
                        value = self.getvar(var_name)
                        selected = str(value) == str(self.entrycget(i, "value" if kind == "radiobutton" else "onvalue"))
                    except tk.TclError:
                        selected = False
            hint = key_hint(self.entrycget(i, "accelerator"))
            if label in (ASK_OPTIONS, PILL_OPTIONS, NEXT_STYLE) or label.startswith("Project:"):
                hint = "›"
            if hint:
                canvas.create_text(w - 16, cy, text=hint, anchor="e", font=FONT_BODY, fill=MUTED)
            _mark(canvas, label, cy, selected)
            room = w - 56 - self.master._text_width(hint, FONT_BODY)
            if self.master._text_width(label, FONT_BODY) > room:
                label = label[:40]
                while label and self.master._text_width(label + "…", FONT_BODY) > room:
                    label = label[:-1]
                label += "…"
            canvas.create_text(16 if heading else 38, cy, text=label, anchor="w",
                               font=FONT_CHIP if heading else FONT_BODY,
                               fill=TEXT if i in enabled else MUTED)

        def select(index):
            nonlocal active
            canvas.delete("highlight")
            active = index
            if index is not None:
                start, end = enabled[index]
                _round_rect(canvas, 6, start, w - 6, end, 6, fill=CHIP, outline="", tags="highlight")
                if bg_id is not None:
                    canvas.tag_raise("highlight", bg_id)
                else:
                    canvas.tag_lower("highlight")

        def move(direction):
            indices = list(enabled)
            if indices:
                idx = indices.index(active) if active is not None else (-1 if direction == 1 else 0)
                select(indices[(idx + direction) % len(indices)])

        def hit(event):
            px = event.x_root - panel.winfo_rootx()
            py = event.y_root - panel.winfo_rooty()
            return next((idx for idx, (a, b) in enabled.items() if 0 <= px < w and a <= py < b), None)

        def choose(index):
            nonlocal choosing
            choosing = True
            try:
                self.dismiss()
                if index is not None:
                    self.invoke(index)
            finally:
                if self._transient:
                    try:
                        self.destroy()
                    except tk.TclError:
                        pass

        def hover(event):
            if event.widget is canvas:
                select(hit(event))

        def escape(_event=None):
            self.dismiss()
            return "break"

        panel.bind("<Escape>", escape)
        panel.bind("<Down>", lambda _: move(1))
        panel.bind("<Up>", lambda _: move(-1))
        panel.bind("<Return>", lambda _: choose(active))
        panel.bind("<Motion>", hover)
        panel.bind("<ButtonPress-1>", lambda e: choose(hit(e)))
        try:
            panel.deiconify()
            panel.update_idletasks()
            mac_panel(panel)
            mac_shape(panel, [(0, 0, w, h, 12, "all")])
            # A reply can raise the pill over this popup while the target
            # application is still active. A Tk grab would redirect every
            # panel click to the covered menu, including Close and Send.
            # Do not activate Python over the destination text field.
            panel.focus_set()
            native = _objc_send(ctypes.c_ulong)
            if native is not None:
                send, cls, sel = native
                event, pressed = cls(b"NSEvent"), sel(b"pressedMouseButtons")
                _watch_outside(panel, w, h, lambda: send(event, pressed))
        except tk.TclError:
            self.dismiss()
            raise
