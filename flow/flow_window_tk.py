"""Drawn Tk components for the core-process Flow window."""

from __future__ import annotations

import datetime
import math
import os
import re
import sys
import threading
import time
import tkinter as tk

from . import glyphs, kinds, note_tools_tk, theme
from .flow_window import FlowTab, STRIP_H, WINDOW_H, WINDOW_W, render_answer
from .history import ANSWERED, ASKED
from .ui import (
    PILL_HOLD_SEC,
    _allow_activate,
    _bare_window,
    _copy_to_clipboard,
    _load_fonts,
    _no_activate,
    _pointer_monitor,
    mac_allow_activation,
    mac_panel,
)


def _rounded(canvas, x1, y1, x2, y2, radius, **kwargs):
    # Aqua's polygon smoothing bevels the corners on small controls. Sample
    # the four arcs explicitly so chip ends stay round at both backing scales.
    points = []
    radius = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
    for cx, cy, start in ((x2 - radius, y1 + radius, -90), (x2 - radius, y2 - radius, 0),
                          (x1 + radius, y2 - radius, 90), (x1 + radius, y1 + radius, 180)):
        for angle in range(start, start + 91, 15):
            points.extend((cx + radius * math.cos(math.radians(angle)),
                           cy + radius * math.sin(math.radians(angle))))
    return canvas.create_polygon(points, **kwargs)


def _arrow(canvas, x, y, colour, *, size):
    mid = y + size / 2
    canvas.create_line(x + 1, mid, x + size - 1, mid, width=1.5, fill=colour)
    canvas.create_line(x + 8, mid - 5, x + size - 1, mid, x + 8, mid + 5,
                       fill=colour, width=1.5, joinstyle=tk.ROUND)


def _sidebar_icon(canvas, x, y, colour, *, size):
    _rounded(canvas, x, y + 1, x + size, y + size - 1, 2, fill="", outline=colour, width=1.3)
    canvas.create_line(x + 5, y + 1, x + 5, y + size - 1, fill=colour, width=1.3)


def _trash(canvas, x, y, colour, *, size):
    canvas.create_line(x, y + 3, x + size, y + 3, fill=colour, width=1.4)
    canvas.create_line(x + 5, y + 1, x + 9, y + 1, fill=colour, width=1.4)
    canvas.create_line(x + 2, y + 4, x + 3, y + 13, x + 11, y + 13,
                       x + 12, y + 4, fill=colour, width=1.4)
    for dx in (6, 8):
        canvas.create_line(x + dx, y + 5, x + dx, y + 11, fill=colour)


def _chevron(canvas, x, y, colour, down=False):
    direction = 1 if down else -1
    canvas.create_line(x - 4, y + 2 * direction, x, y - 2 * direction,
                       x + 4, y + 2 * direction, fill=colour, width=1.4,
                       capstyle=tk.ROUND, joinstyle=tk.ROUND)


class ChatInput(tk.Text):
    """A wrapping Ask composer with the same editing operations as the entry."""

    MIN_LINES = 4
    MAX_LINES = 9

    def __init__(self, parent, **options):
        options.pop("disabledbackground")
        options.pop("disabledforeground")
        super().__init__(parent, height=self.MIN_LINES, wrap="word", spacing2=0, padx=0, pady=2, **options)
        self.bind("<Configure>", self._fit)
        self.bind("<<Modified>>", self._changed)

    def _changed(self, _event):
        if self.edit_modified():
            self.edit_modified(False)
            self._fit()

    def _fit(self, _event=None):
        if self.winfo_width() <= 1:
            return
        count = self.count("1.0", "end-1c", "displaylines")
        lines = max(self.MIN_LINES, min(self.MAX_LINES, 1 + (count[0] if count else 0)))
        if int(self["height"]) != lines:
            self.configure(height=lines)
        if count and count[0] >= self.MAX_LINES:
            self.see("insert")
        else:
            self.yview_moveto(0)

    def get(self, start="1.0", end="end-1c"):
        return super().get(start, end)

    def insert(self, index, text, *tags):
        super().insert("1.0" if index == 0 else index, text, *tags)

    def delete(self, start, end=None):
        super().delete("1.0" if start == 0 else start, end)

    def icursor(self, index):
        self.mark_set("insert", "end-1c" if index == "end" else index)
        self.see("insert")

    def selection_present(self):
        return bool(self.tag_ranges("sel"))


class ChromeAction:
    def __init__(self, command):
        self.command = command

    def invoke(self):
        return self.command()


class WindowAction(tk.Canvas):
    """A keyboard-operable control with the same colors on Aqua and Windows."""

    def __init__(self, parent, owner, text, command, primary, quiet, enabled, chip, icon, width=None, *, activate=True):
        self.owner = owner
        self.command = command
        self.enabled = enabled
        self.activate = activate
        self.text = text
        colors = owner.palette
        self.foreground = colors["on-primary" if primary else "ink-2" if quiet else "ink"]
        if not enabled:
            self.foreground = colors["ink-disabled"]
        self.fill = colors["primary"] if primary else parent["bg"]
        if chip:
            self.fill = colors["sheet-sunken"]
        self.hover = colors["primary-hover" if primary else "hover"]
        self.edge = "" if quiet or primary else colors["control-edge"]
        if chip:
            self.edge = colors["line"]
        self.focus_color = colors["focus"]
        font = owner._font(13)
        width = width or int(parent.tk.call("font", "measure", font, text)) + (14 if quiet else 24)
        if icon:
            width = 28 if not text else width + 20
        height = max(28, int(parent.tk.call("font", "metrics", font, "-linespace")) + 8)
        super().__init__(parent, width=max(28, width), height=height, bg=parent["bg"],
                         cursor="hand2" if enabled else "", highlightthickness=0,
                         bd=0, takefocus=enabled)
        self.face = _rounded(self, 1, 1, max(28, width) - 1, height - 1, height // 2 if chip else 8,
                             fill=self.fill, outline=self.edge)
        if icon:
            icon(self, 10 if text else 7, height / 2 - 7, self.foreground, size=14)
        if text:
            self.caption = self.create_text(max(28, width) / 2 + (10 if icon else 0), height / 2,
                                            text=text, fill=self.foreground, font=font)
        if enabled:
            self.bind("<Enter>", lambda _: self.itemconfig(self.face, fill=self.hover))
            self.bind("<Leave>", lambda _: self.itemconfig(self.face, fill=self.fill))
            self.bind("<FocusIn>", lambda _: self.itemconfig(self.face, outline=self.focus_color, width=2))
            self.bind("<FocusOut>", lambda _: self.itemconfig(self.face, outline=self.edge, width=1))
            self.bind("<ButtonRelease-1>", self._release)
            self.bind("<space>", lambda _: self.invoke())
            self.bind("<Return>", lambda _: self.invoke())

    def _release(self, event):
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def invoke(self):
        if self.enabled:
            if self.activate and not self.owner.window.activated:
                self.owner.window.activate()
            return self.command()


class AskMic(WindowAction):
    """Tap to toggle, or hold to ask. The pill owns the recording state."""

    def __init__(self, parent, owner, enabled):
        super().__init__(parent, owner, "", self.toggle, False, True, enabled, False, None)
        self.pressed_at = None
        self.recording = None
        y = int(self.cget("height")) / 2
        glyphs.mic(self, 7, y - 9, self.foreground, size=14, tags=("mic",))
        _rounded(self, 8, y - 6, 20, y + 6, 2, fill=owner.palette["wrong-mark"],
                 outline="", tags="stop")
        self.sync()
        if enabled:
            self.bind("<ButtonPress-1>", self._press)
            self.bind("<ButtonRelease-1>", self._release)

    def sync(self):
        recording = self.owner.window.ask_recording
        if recording != self.recording:
            self.recording = recording
            self.itemconfigure("mic", state="hidden" if recording else "normal")
            self.itemconfigure("stop", state="normal" if recording else "hidden")

    def toggle(self):
        window = self.owner.window
        if window.ask_recording:
            window.stop_conversation_dictation()
        else:
            window.start_conversation_dictation()
        if self.winfo_exists():
            self.sync()

    def _press(self, event):
        self.pressed_at = None if self.owner.window.ask_recording else time.monotonic()
        self.toggle()

    def _release(self, event):
        started, self.pressed_at = self.pressed_at, None
        if (started is not None and time.monotonic() - started >= PILL_HOLD_SEC
                and self.owner.window.ask_recording):
            self.toggle()


class WindowChrome:
    def __init__(self, owner):
        self.owner = owner
        self.canvas = tk.Canvas(
            owner.tk, width=WINDOW_W, height=STRIP_H, highlightthickness=0, bd=0,
            bg=owner.palette["canvas"],
        )
        self.canvas.pack(fill="x")
        self.canvas.bind("<ButtonPress-1>", owner._clicked, add="+")

    def draw(self):
        owner, w = self.owner, self.owner.window
        c, p = self.canvas, owner.palette
        c.delete("all")
        c.configure(bg=p["canvas"])
        c.create_rectangle(0, STRIP_H - 1, owner.width, STRIP_H,
                           fill=p["line"], outline="")
        left = 12
        if not w.windows:
            colours = ("#E5554B", "#F0B53C", "#5DBE4C") if w.activated else (p["line-strong"],) * 3
            for index, colour in enumerate(colours):
                x = left + index * 18
                tag = ("close-window", "minimise-window", "zoom-window")[index]
                c.create_oval(x, 16, x + 11, 27, fill=colour, outline="", tags=(tag,))
                c.tag_bind(tag, "<Button-1>", lambda _e, i=index: self._light(i))
            left += 62
        right = owner.width - 8
        if w.windows:
            for name, symbol, command in (
                ("windows-close", "✕", owner._close),
                ("windows-max", "▢", owner._windows_max),
                ("windows-min", "—", owner._windows_min),
            ):
                right -= 34
                action = ChromeAction(command)
                owner._register(name, action)
                tag = f"chrome-{name}"
                c.create_rectangle(right, 4, right + 34, 40, fill=p["canvas"],
                                   outline="", tags=(tag,))
                c.create_text(right + 17, 22, text=symbol, fill=p["ink-2"],
                              font=owner._font(12), tags=(tag,))
                c.tag_bind(tag, "<Button-1>", lambda _e, a=action: a.invoke())
        if owner.uses_library:
            self._library(left, right)
            return
        self._action("restore-window" if w.minimised else "minimise-window",
                     right - 28, w.minimise, chevron=w.minimised)
        right -= 34
        self._action("new-note", right - 28 if w.tabs else left, owner._new_note, plus=True)
        right -= 34
        count = max(1, len(w.tabs))
        width = max(68, min(200 if not w.windows else 120, (right - left) // count))
        for index, tab in enumerate(w.tabs):
            x = left + index * (width + 2)
            selected = tab is w.current
            if selected:
                _rounded(c, x, 8, x + width, 45, 7, fill=p["sheet"], outline=p["line"])
            colour = p["ink"] if selected else p["ink-2"]
            icon_colour = p["ink-2"] if not w.activated else p[
                "ask-mark" if tab.kind == "conversation" else "refine-mark"
            ]
            if tab.kind == "conversation":
                glyphs.mode(c, x + 9, 17, icon_colour, "converse", size=13)
            else:
                glyphs.draft(c, x + 9, 17, icon_colour, size=13)
            title = owner._shorten(owner._title(tab), owner._font(13), width - 36)
            item = c.create_text(x + 28, 23, text=title, anchor="w", fill=colour,
                                 font=owner._font(13), tags=(f"tab-{index}",))
            c.tag_bind(item, "<Button-1>", lambda _e, i=index: owner._select_tab(i))

    def _library(self, left, right):
        owner, c = self.owner, self.canvas
        w, p = owner.window, owner.palette
        # The two persistent destinations replace one tab per opened item.
        # Use a bounded size for the strip even at double document text size.
        font = owner._font(13) if owner.text_scale <= 1.25 else ("IBM Plex Sans", -17)
        for mode, label in (("notes", "Notes"), ("ask", "Ask")):
            tag = "library-" + mode
            selected = w.library_mode == mode
            width = c.tk.call("font", "measure", font, label) + 40
            _rounded(c, left, 6, left + width, 38, 8,
                     fill=p["sheet"] if selected else p["canvas"],
                     outline=p["line"] if selected else "", tags=tag)
            if mode == "notes":
                glyphs.draft(c, left + 8, 13, p["refine-mark"], size=18, tags=(tag,))
            else:
                glyphs.mode(c, left + 8, 14, p["ask-mark"], "converse", size=16, tags=(tag,))
            c.create_text(left + 29, 22, text=label, font=font, anchor="w",
                          fill=p["ink" if selected else "ink-2"], tags=tag)
            self._bind_library(tag, lambda mode=mode: w.switch_library(mode))
            left += width + 4
        if w.minimised:
            self._theme_button(right - 50)
            self._action("restore-window", right - 28, w.minimise, chevron=True)
            return
        tag = "toggle-compact"
        text = "Expand" if w.compact else "Compact"
        x = right - c.tk.call("font", "measure", font, text) - 34
        self._theme_button(x - 22)
        c.create_rectangle(x, 6, right, 38, fill=p["canvas"], outline="", tags=tag)
        c.create_text(x + 24, 22, text=text, anchor="w", font=font, fill=p["ink"], tags=tag)
        c.create_line(x + 5, 16, x + 5, 28, x + 17, 28, x + 17, 16, x + 5, 16,
                      fill=p["ink-2"], width=1.4, tags=tag)
        c.create_line(x + 13, 16, x + 13, 28, fill=p["ink-2"], width=1.4, tags=tag)
        self._bind_library(tag, w.toggle_compact)

    def _theme_button(self, x):
        w, p = self.owner.window, self.owner.palette
        if getattr(w.session, "profile", None) is None:
            return
        c, tag = self.canvas, "toggle-theme"
        ink, bg = p["ink-2"], p["canvas"]
        c.create_rectangle(x - 16, 6, x + 16, 38, fill=bg, outline="", tags=tag)
        if p is theme.DARK:
            c.create_oval(x - 4, 18, x + 4, 26, outline=ink, width=1.5, tags=tag)
            for step in range(8):
                angle = step * math.pi / 4
                dx, dy = math.cos(angle), math.sin(angle)
                c.create_line(x + 7 * dx, 22 + 7 * dy, x + 9 * dx, 22 + 9 * dy,
                              fill=ink, width=1.5, capstyle=tk.ROUND, tags=tag)
        else:
            c.create_oval(x - 8, 14, x + 8, 30, fill=ink, outline="", tags=tag)
            c.create_oval(x - 4, 11, x + 10, 25, fill=bg, outline="", tags=tag)
        self._bind_library(tag, w.toggle_theme)

    def _bind_library(self, tag, command):
        def invoke():
            if not self.owner.window.activated:
                self.owner.window.activate()
            command()
        action = self.owner._register(tag, ChromeAction(invoke))
        self.canvas.tag_bind(tag, "<Button-1>", lambda _: action.invoke())
        self.canvas.tag_bind(tag, "<Enter>", lambda _: self.canvas.configure(cursor="hand2"))
        self.canvas.tag_bind(tag, "<Leave>", lambda _: self.canvas.configure(cursor=""))

    def _light(self, index):
        if index == 0:
            self.owner._close()
        elif index == 1:
            self.owner.window.minimise()
        elif self.owner.uses_library:
            self.owner.window.toggle_compact()

    def _action(self, name, x, command, *, chevron=None, plus=False):
        owner, c = self.owner, self.canvas
        action = ChromeAction(lambda: (owner.window.activate(), command()))
        owner._register(name, action)
        tag = f"chrome-{name}"
        c.create_rectangle(x, 8, x + 28, 38, fill=owner.palette["canvas"],
                           outline="", tags=(tag,))
        if plus:
            for coords in ((x + 8, 23, x + 20, 23), (x + 14, 17, x + 14, 29)):
                c.create_line(*coords, fill=owner.palette["ink-2"], width=1.5, tags=(tag,))
        else:
            _chevron(c, x + 14, 23, owner.palette["ink-2"], down=bool(chevron))
            for item in c.find_overlapping(x + 8, 17, x + 20, 29):
                c.itemconfigure(item, tags=(tag,))
        c.tag_bind(tag, "<Button-1>", lambda _e, a=action: a.invoke())


def _panel(parent, colour, outline, *, inset=12, **pack):
    """Fit the rounded background to the content, including after text reflows."""
    edge = tk.Canvas(parent, bg=parent["bg"], highlightthickness=0, bd=0, width=1, height=1)
    edge.pack(**pack)
    inside = tk.Frame(edge, bg=colour)
    inside.pack(fill="both", expand=True, padx=inset, pady=inset)

    def paint(event):
        edge.delete("face")
        _rounded(edge, 1, 1, event.width - 1, event.height - 1, 12,
                 fill=colour, outline=outline, tags="face")

    edge.bind("<Configure>", paint)
    return inside


class ConversationTranscript:
    def __init__(self, parent, palette, owner=None):
        self.palette = palette
        self.owner = owner
        self.frame = tk.Frame(parent, bg=palette["sheet"])
        self.canvas = tk.Canvas(
            self.frame, bg=palette["sheet"], highlightthickness=0, bd=0,
            yscrollcommand=None,
        )
        scrollbar = tk.Canvas(self.frame, width=9, height=1, bg=palette["sheet"],
                              highlightthickness=0, bd=0)

        def move(event):
            track = scrollbar.winfo_height()
            self.canvas.yview_moveto((event.y - scrollbar.grab_offset) / track)
            self._remember_position()

        def grab(event):
            first, last = self.canvas.yview()
            track = scrollbar.winfo_height()
            scrollbar.grab_offset = (event.y - first * track if first * track <= event.y <= last * track
                                     else (last - first) * track / 2)
            move(event)

        scrollbar.bind("<Button-1>", grab)
        scrollbar.bind("<B1-Motion>", move)

        def scroll(first, last):
            scrollbar.delete("all")
            if float(last) - float(first) < 1:
                scrollbar.pack(side="right", fill="y")
                track = scrollbar.winfo_height()
                _rounded(scrollbar, 2, float(first) * track, 8, float(last) * track, 3,
                         fill=palette["line-strong"], outline="")
            else:
                scrollbar.pack_forget()
        scrollbar.bind("<Configure>", lambda _: scroll(*self.canvas.yview()))
        self.canvas.configure(yscrollcommand=scroll)
        self.inner = tk.Frame(self.canvas, bg=palette["sheet"])
        self.window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(height=1, width=1)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", self._region)
        self.canvas.bind("<Configure>", self._width)
        self.plain = []
        self.streaming_widget = None
        self.streaming_fit = None

    def _region(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _width(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)

    def bind_scrolling(self, widget):
        # Keep wheel handling local to this transcript. Global bindings can
        # steal scrolling from the note editor and other Tk windows.
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(event, self._wheel)
        if isinstance(widget, WindowAction):
            widget.bind("<FocusIn>", self._reveal, add="+")
        for child in widget.winfo_children():
            self.bind_scrolling(child)

    def _reveal(self, event):
        top = event.widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = top + event.widget.winfo_height() - self.canvas.winfo_height()
        offset = min(top, 0) or max(bottom, 0)
        if offset:
            self.canvas.yview_moveto((self.canvas.canvasy(0) + offset) / self.inner.winfo_height())

    def _wheel(self, event):
        delta = -1 if event.num == 4 or event.delta > 0 else 1
        self.canvas.yview_scroll(delta, "units")
        self._remember_position()
        return "break"

    def _remember_position(self):
        if self.owner and self.owner.window.current:
            self._anchor = None
            self._position = self.canvas.canvasy(0) if self.canvas.yview()[1] < .995 else None
            if self._position is not None and self._position < 100 and self._start:
                self._prepend()
            self._save_position()
            self._show_jump()

    def _save_position(self):
        self.owner._reading_position = (self.owner.window.current, self._position, self._start)

    def _prepend(self):
        window = self.owner.window
        self._start, entries = window.message_page(self._start)
        existing = self.inner.winfo_children()
        first = self.inner.pack_slaves()[0]
        self._anchor = first, self._position - first.winfo_y()
        previous = self.plain
        self.plain = []
        self._draw_entries(window, entries, older=True)
        self.plain.extend(previous)
        for child in self.inner.winfo_children()[len(existing):]:
            child.pack_configure(before=first)
            self.bind_scrolling(child)

    def _show_jump(self):
        if self._position is None:
            self.jump.place_forget()
        else:
            self.jump.place(relx=.5, rely=1, y=-4, anchor="s")

    def _latest(self):
        self.canvas.yview_moveto(1)
        self._remember_position()

    def _answer_text(self, markdown, streaming=False):
        text = self.owner._text(self.inner, disabled=True, size=14)
        # Start at one line and grow to fit the wrapped answer. Otherwise
        # follow_tail scrolls past the real content using Tk's 24-line
        # placeholder, unmapping the entire transcript before it can resize.
        text.configure(height=1)
        text.pack(fill="x", pady=(5, 6))
        text.configure(state="normal")
        self.owner._render(text, markdown)
        text.configure(spacing1=2, spacing3=3)
        if streaming:
            text.insert("end-2c", "▏", ("stream-cursor",))
            text.tag_config("stream-cursor", foreground=self.palette["ink"])
        text.configure(state="disabled")
        self.plain.append(text.get("1.0", "end-1c"))

        def fit(_event=None):
            if not text.winfo_exists():
                return
            end = "end-2c" if text.get("end-2c", "end-1c") == "\n" else "end-1c"
            lines = text.count("1.0", end, "displaylines")
            height = max(1, (lines[0] if lines else 0) + 1)
            if int(text.cget("height")) != height:
                text.configure(height=height)
        text.bind("<Configure>", fit)
        if streaming:
            self.streaming_widget = text
            self.streaming_fit = fit

    def update_streaming(self, markdown):
        text = self.streaming_widget
        if text is None or not text.winfo_exists():
            return False
        text.configure(state="normal")
        self.owner._render(text, markdown)
        text.insert("end-2c", "▏", ("stream-cursor",))
        text.tag_config("stream-cursor", foreground=self.palette["ink"])
        text.configure(state="disabled")
        if self.streaming_fit is not None:
            self.streaming_fit()
        if self.plain:
            self.plain[-1] = text.get("1.0", "end-1c")
        else:
            self.plain.append(text.get("1.0", "end-1c"))
        self._region()
        if self._position is None:
            self.canvas.yview_moveto(1.0)
        return True

    def _draw_entries(self, window, entries, *, older=False):
        for entry in entries:
            kind = entry.get("kind")
            if kind == ASKED:
                bubble = _panel(self.inner, self.palette["sheet-sunken"], self.palette["line"],
                                anchor="e", padx=(32, 0), pady=(0, 14))
                stamp = self.owner._stamp(entry.get("at"))
                self.owner._label(bubble, "You said" + (f" · {stamp}" if stamp else ""),
                                  size=12, role="ink-3").pack(anchor="w")
                text = entry.get("text", "")
                self.owner._label(bubble, text, size=14, wrap=333 if self.owner.text_scale > 1 else 345).pack(anchor="w")
                self.plain.append(text)
            elif kind == ANSWERED:
                streaming = bool(entry.get("streaming"))
                meta = tk.Frame(self.inner, bg=self.palette["sheet"], height=max(28, round(22 * self.owner.text_scale)))
                meta.pack(fill="x", pady=(0, 2))
                meta.pack_propagate(False)
                provider = self.owner._provider()
                stamp = "answering" if streaming else self.owner._stamp(entry.get("at"))
                caption = self.owner._label(meta, provider + (f" · {stamp}" if stamp else ""),
                                            size=12, role="ink-3")
                if streaming:
                    self.owner._register("answer-elapsed", caption)
                    self.owner._register("stop-streaming", self.owner._button(
                        meta, "■  Stop", window.stop_streaming, activate=False,
                    ))
                    self.owner.widgets["stop-streaming"].pack(side="right")
                    self.owner._update_elapsed()
                caption.pack(side="left", fill="x", expand=True)
                if not older:
                    self.owner._register("answer-meta", meta)
                if streaming or entry.get("text"):
                    self._answer_text(entry.get("text", ""), streaming)

    def render(self, window):
        for child in self.inner.winfo_children():
            child.destroy()
        self.plain = []
        self.streaming_widget = None
        self.streaming_fit = None
        self._anchor = None
        tab, position, start = getattr(self.owner, "_reading_position", (None, None, 0))
        self._position = position if tab is window.current else None
        if self._position is None:
            self._start, entries = window.message_page()
        else:
            self._start = min(start, len(window.current_exchanges))
            entries = window.current_exchanges[self._start:]
        if window.streaming or window.session.asking:
            entries.append({"kind": ANSWERED, "text": window.streaming, "streaming": True})
        self._draw_entries(window, entries)
        self._region()
        if self.owner:
            if not hasattr(self, "jump"):
                self.jump = self.owner._button(self.frame, "↓ Jump to latest", lambda: self.owner.transcript._latest())
            self._show_jump()

            def follow_tail(_event):
                self._region()
                height = max(1, self.inner.winfo_height())
                if self._anchor:
                    child, offset = self._anchor
                    self._position = child.winfo_y() + offset
                    self._save_position()
                self.canvas.yview_moveto(1.0 if self._position is None else self._position / height)
            self.inner.bind("<Configure>", follow_tail)
            self.canvas.bind("<Configure>", lambda event: (self._width(event), follow_tail(event)))


class TkFlowWindow:
    def __init__(self, window, root):
        _load_fonts()
        self.window = window
        self.session = window.session
        self.palette = self._palette()
        self.text_scale = 1.0
        self.widgets = {}
        self.tk = tk.Toplevel(root)
        self.tk.withdraw()
        self.tk.title("Flow")
        self.tk.configure(bg=self.palette["sheet"])
        self.tk.attributes("-topmost", True)
        _bare_window(self.tk)
        self.tk.protocol("WM_DELETE_WINDOW", self.hide)
        self.no_activate = _no_activate(self.tk)
        self.mac_panel = False
        self._editor = None
        self._saving_editor = False
        self._save_after = None
        self._entry = None
        self._focus_after = None
        self._restore_focus_after = None
        self._plan_after = None
        self._tick_after = None
        self._placed = False
        self._refreshing = False
        self._live_available = False
        self._entry_placeholder = ""
        self._last_placeholder = ""
        self.width = WINDOW_W
        self._entry_tab = None
        self._note_capture = ""
        self._ask_capture = ""
        self._in_home_dirty = False
        self._rendered_stream_state = None
        self._cached_voices = None
        self._voices_loading = False
        self._edited_at = 0.0
        self._link_tip = None
        # Closing a tab only hides it from the strip. Preserve its paste target
        # and unsent Ask composer until reopened or explicitly deleted.
        self._drafts = window.composer_drafts
        self.chrome = WindowChrome(self)
        self.header = self.chrome.canvas
        self.content = tk.Frame(self.tk, bg=self.palette["sheet"])
        self.library = None
        if self.uses_library:
            from .flow_library_tk import LibrarySidebar
            self.library = LibrarySidebar(self.content, self)
        self.pane = tk.Frame(self.content, bg=self.palette["sheet"])
        self.pane.pack(side="left", fill="both", expand=True)
        self.banner = tk.Frame(self.pane, bg=self.palette["sheet"], height=1)
        self.notice_bar = tk.Frame(
            self.pane, bg=self.palette["sheet-sunken"],
            highlightthickness=1, highlightbackground=self.palette["line"],
        )
        self.head = tk.Frame(self.pane, bg=self.palette["sheet"])
        self.head.pack(fill="x", padx=16, pady=(12, 10))
        self.body = tk.Frame(self.pane, bg=self.palette["sheet"])
        self.composer = tk.Frame(self.pane, bg=self.palette["sheet"])
        # Reserve the footer before the expanding body. A Text widget otherwise
        # consumes the remaining height and Tk silently unmaps later siblings.
        self.composer.pack(side="bottom", fill="x", padx=12, pady=(10, 12))
        self.body.pack(fill="both", expand=True, padx=16, pady=(16, 0))
        self.tk.bind("<Destroy>", self._destroyed)
        self.tk.bind("<Unmap>", self._unmapped)
        if self.uses_library:
            modifier = "Command" if sys.platform == "darwin" else "Control"
            for key in ("n", "t", "f", "w"):
                self.tk.bind(f"<{modifier}-{key}>", self._note_key)
        self._tick_after = self.tk.after(50, self._tick)

    def has_focus(self):
        focused = self.tk.focus_get()
        return focused is not None and focused.winfo_toplevel() is self.tk

    def _note_key(self, event):
        if self.window.library_mode != "notes" or self.window.capture_mode:
            return
        if event.keysym.lower() == "w":
            self._close()
        elif event.keysym.lower() == "f":
            self._search_notes()
        else:
            self._new_item()
        return "break"

    @property
    def uses_library(self):
        return sys.platform in ("win32", "darwin")

    @property
    def _pane_width(self):
        sidebar = 304 if (self.uses_library and self.window.sidebar_visible and not self.window.compact) else 0
        rail = 72 if self.widget("note-rail") is not None else 0
        return max(320, self.width - sidebar - rail)

    def _palette(self):
        return self.window.palette

    def _font(self, size, bold=False, mono=False):
        return ("IBM Plex Mono" if mono else "IBM Plex Sans",
                -max(1, round(size * getattr(self, "text_scale", 1.0))), "bold" if bold else "normal")

    def set_text_scale(self, scale):
        self.text_scale = min(2.0, max(1.0, float(scale)))
        self.refresh()

    def widget(self, name):
        return self.widgets.get(name)

    def _register(self, name, widget):
        self.widgets[name] = widget
        return widget

    def _sync_palette(self):
        palette = self._palette()
        if palette is self.palette:
            return False
        self.palette = palette
        self.tk.configure(bg=palette["sheet"])
        for frame in (self.content, self.pane, self.head, self.body, self.composer):
            frame.configure(bg=palette["sheet"])
        self.notice_bar.configure(bg=palette["sheet-sunken"], highlightbackground=palette["line"])
        return True

    def _unmapped(self, event):
        if event.widget is self.tk:
            self.window.stop_live()

    def _destroyed(self, event):
        if event.widget is not self.tk:
            return
        self.window.stop_live()
        for name in ("_tick_after", "_save_after", "_focus_after", "_restore_focus_after", "_plan_after"):
            callback = getattr(self, name, None)
            if callback is not None:
                try:
                    self.tk.after_cancel(callback)
                except tk.TclError:
                    pass
                setattr(self, name, None)

    def _update_elapsed(self):
        label = self.widget("answer-elapsed")
        stop = self.widget("stop-streaming")
        if label is None or not label.winfo_exists() or stop is None or not self.window.ask_progress:
            return
        waited = getattr(self.session, "waited", 0)
        if isinstance(waited, (float, int)):
            suffix = " · " + self.window.ask_progress.lower()
            font = self._font(12)
            room = self._pane_width - 64 - stop.winfo_reqwidth()
            provider = self._shorten(self._provider(), font, room - self.tk.tk.call("font", "measure", font, suffix))
            text = provider + suffix
            if label.cget("text") != text:
                label.configure(text=text)

    def _tick(self):
        self._tick_after = None
        if not self.tk.winfo_exists():
            return
        try:
            self._poll_window()
        except Exception:
            # A failed UI poll must never strand a running microphone.
            self.window.stop_live()
            raise
        finally:
            if self.tk.winfo_exists():
                self._tick_after = self.tk.after(50, self._tick)

    def _poll_window(self):
        self.window.pump_events()
        live = self.window.ask_live
        if live is not None:
            available = self.window.live_available
            if live.enabled and not available:
                self.window.stop_live()
            if available and self._cached_voices is None and not self._voices_loading:
                self._warm_voices()
            was_hands_free = getattr(live, "hands_free", False)
            live.tick()
            if was_hands_free and not live.enabled:
                self.refresh()
            if self.window.visible and not self.window.minimised and available != self._live_available:
                self.refresh()
            elif self.window.visible and (self.widget("live-toggle") is not None or getattr(live, "hands_free", False)):
                has_status = self.widget("live-status") is not None
                showing_live = self.widget("composer-mic") is None
                if showing_live != live.enabled or has_status != bool(live.enabled or live.status):
                    self.refresh()
                elif has_status:
                    self._sync_live_status(live)
        mic = self.widget("composer-mic")
        if mic is not None:
            mic.sync()
        self._update_elapsed()
        if self._sync_palette():
            self.refresh()

    def _reserve_space(self, bounds):
        if sys.platform == "darwin":
            reserve = getattr(self.tk.master, "_reserve_flow_window", None)
            if reserve:
                reserve(bounds)

    def hide(self):
        if eye := vars(self.session).get("desktop_eye"):
            eye.stop()
        self.window.stop_live()
        self._flush_editor()
        self.window.visible = False
        self.window.activated = False
        self.window.minimised = False
        self.tk.withdraw()
        self._reserve_space(None)

    def activate(self):
        if sys.platform == "win32":
            _allow_activate(self.tk)
            self.no_activate = False
        elif sys.platform == "darwin":
            mac_allow_activation(self.tk)
            self.mac_panel = False
        self.refresh()
        target = self._entry if getattr(self, "_clicked_entry", False) else self._editor
        if self.window.capture_mode:
            target = self.widget("capture-input") or self._entry
        target = target or self._entry or self.tk
        if self._focus_after is not None:
            try:
                self.tk.after_cancel(self._focus_after)
            except tk.TclError:
                pass
        self._focus_after = self.tk.after(20, self._take_focus, target)

    def _take_focus(self, target):
        self._focus_after = None
        if not self.tk.winfo_exists():
            return
        if self.window.in_home or not self.window.visible or not self.window.activated:
            return
        try:
            # A note action can redraw the editor before this timer runs.
            # Leave any explicitly focused control alone after a redraw.
            if not target.winfo_exists():
                target = self.widget("capture-input") or self._editor or self._entry
                if target is None or self.tk.focus_get() not in (None, self.tk):
                    return
            if self.library is not None and self.library.search is not None and self.tk.focus_get() is self.library.search:
                return
            self.tk.lift()
            target.focus_force()
        except tk.TclError:
            pass

    def _clicked(self, _event=None):
        if not self.window.activated:
            self._clicked_entry = _event is not None and _event.widget is self._entry
            try:
                self.window.activate()
            finally:
                self._clicked_entry = False

    def _activate_children(self, widget):
        # Activating redraws the view. Actions must keep their press target
        # alive until release, so they activate themselves on invocation.
        if not isinstance(widget, WindowAction) and not getattr(widget, "_activation_bound", False):
            widget._activation_bound = True
            widget.bind("<ButtonPress-1>", self._clicked, add="+")
        for child in widget.winfo_children():
            self._activate_children(child)

    def _close(self):
        self._flush_editor()
        self.window.close()

    def _new_note(self):
        try:
            self._flush_editor()
            self.window.new_note()
        except (ValueError, OSError) as exc:
            self.window.notice = str(exc)
            self.refresh()

    def _select_tab(self, index):
        if index < len(self.window.tabs):
            try:
                self._flush_editor()
                self.window.select_tab(self.window.tabs[index])
                self.window.activate()
            except (ValueError, OSError, KeyError) as exc:
                self.window.notice = str(exc)
                self.refresh()

    def _windows_min(self):
        self.tk.iconify()

    def _windows_max(self):
        try:
            self.tk.state("normal" if self.tk.state() == "zoomed" else "zoomed")
        except tk.TclError:
            pass

    def _composer_snapshot(self):
        if self._entry is None or not self._entry.winfo_exists():
            return "", False
        text = "" if self._entry_placeholder else self._entry.get()
        return text, self.tk.focus_get() is self._entry

    def _update_streaming_in_place(self):
        w = self.window
        if not (w.visible and not w.minimised and not w.in_home and not w.capture_mode):
            return False
        if w.current is None or w.current.kind != "conversation" or w.ask_drawer or w.job_rows or not w.can_ask:
            return False
        expected = (w.current, len(w.current_exchanges), w.can_ask, bool(w.streaming or self.session.asking))
        if self._rendered_stream_state != expected:
            return False
        transcript = getattr(self, "transcript", None)
        if transcript is None or not transcript.update_streaming(w.streaming):
            return False
        self._update_elapsed()
        return True

    def _sync_home_state(self):
        current = self.window.current
        if self.uses_library:
            if self._entry is not None and self._entry_tab is not None and not self._in_home_dirty:
                composer_text = self._composer_snapshot()[0]
                if composer_text and any((t.kind, t.id) == self._entry_tab for t in self.window.tabs):
                    self._drafts[self._entry_tab] = composer_text
                    self._ask_capture = composer_text
                else:
                    self._drafts.pop(self._entry_tab, None)
            tab_key = (current.kind, current.id) if current else None
            if tab_key != self._entry_tab:
                if self._entry_tab is not None and self._ask_capture:
                    if any((t.kind, t.id) == self._entry_tab for t in self.window.tabs):
                        self._drafts[self._entry_tab] = self._ask_capture
                    else:
                        self._drafts.pop(self._entry_tab, None)
                self._ask_capture = self._drafts.get(tab_key, "")
                self._entry_tab = tab_key
            elif not self._in_home_dirty and self._entry is not None:
                self._ask_capture = self._composer_snapshot()[0]
        elif self._entry is not None and not self._in_home_dirty:
            self._ask_capture = self._composer_snapshot()[0]
        self._in_home_dirty = True

    def _on_link_hover(self, url, spoofed_host):
        if self._link_tip is not None:
            try:
                self._link_tip.destroy()
            except tk.TclError:
                pass
            self._link_tip = None
        if not url or not self.tk.winfo_exists():
            return
        prefix = "Cmd+Click" if sys.platform == "darwin" else "Ctrl+Click"
        tip_text = f"⚠ Points to {spoofed_host}: {url}" if spoofed_host else f"{prefix} to open: {url}"
        tip = tk.Label(
            self.tk, text=tip_text, font=self._font(11),
            fg=self.palette["ink-2"], bg=self.palette["raised"],
            padx=8, pady=3, highlightthickness=1, highlightbackground=self.palette["line-strong"],
        )
        tip._flow_overlay = True
        tip.place(relx=0, rely=1, x=12, y=-8, anchor="sw")
        self._link_tip = tip

    def _dismiss_notice(self):
        self.window.dismiss_notice()

    def _draw_notice_bar(self):
        if not self.tk.winfo_exists():
            return
        for child in self.notice_bar.winfo_children():
            child.destroy()
        current = self.window.current
        text = self.window.notice
        if current and current.kind == "note" and current.refine_notice == text:
            text = ""
        if not text or self.window.capture_mode or self.window.minimised:
            self.notice_bar.pack_forget()
            return
        self.notice_bar.configure(bg=self.palette["sheet-sunken"], highlightbackground=self.palette["line"])
        slaves = [s for s in self.pane.pack_slaves() if s is not self.notice_bar]
        if slaves:
            self.notice_bar.pack(before=slaves[0], fill="x", padx=16, pady=(8, 0))
        else:
            self.notice_bar.pack(fill="x", padx=16, pady=(8, 0))
        self._register("notice-dismiss", self._button(
            self.notice_bar, "✕", self._dismiss_notice, quiet=True, activate=False,
        )).pack(side="right", padx=(6, 6), pady=4)
        self._register("notice-text", self._label(
            self.notice_bar, text, size=12, role="ink-2", wrap=max(160, self._pane_width - 76),
        )).pack(side="left", fill="x", expand=True, padx=(10, 0), pady=4)

    def refresh(self):
        if self._refreshing or self._saving_editor or not self.tk.winfo_exists():
            return
        self._refreshing = True
        try:
            if getattr(self.window, "_partial_refresh", False) and self._update_streaming_in_place():
                return
            self._sync_palette()
            self._place()
            height = STRIP_H if self.window.minimised else self._expanded_height
            x, y = self._spot
            self.tk.geometry(f"{self.width}x{height}+{x}+{y}")
            self._reserve_space((x, y, x + self.width, y + height)
                                if self.window.visible and not self.window.in_home else None)
            if not self.window.visible:
                self._rendered_stream_state = None
                self.tk.withdraw()
                self.chrome.draw()
                return
            if self.window.in_home:
                # Keep the same draft controls and capture callbacks alive while
                # Home presents the document. Never raise the panel behind it.
                self._rendered_stream_state = None
                self.tk.withdraw()
                self._sync_home_state()
                if self._editor is not None and self._editor.winfo_exists():
                    self._editor.edit_modified(False)
                return
            if not self.window.activated:
                if sys.platform == "win32" and not self.no_activate:
                    self.no_activate = _no_activate(self.tk)
                elif sys.platform == "darwin" and not self.mac_panel:
                    self.mac_panel = mac_panel(self.tk, size=(self.width, height))
            self.tk.deiconify()
            self.tk.attributes("-topmost", not self.uses_library or self.window.compact)
            if self.window.minimised:
                self._rendered_stream_state = None
                self.content.pack_forget()
                rail = self.widget("note-rail")
                if rail is not None:
                    rail.destroy()
                self.widgets.clear()
                self.chrome.draw()
                return
            # A mouse hold belongs to the widget that received the press. A
            # full redraw here destroys that widget and loses its release.
            mic = self.widget("composer-mic")
            if (self.uses_library and self.window.capture_mode == "ask"
                    and mic is not None and mic.pressed_at is not None
                    and not self.window.capture_finishing):
                if self.widget("capture-status") is None:
                    self._capture_banner()
                mic.sync()
                return
            ended = not self.window.capture_mode and self.widget("capture-status") is not None
            capture_field = self.widget("capture-input")
            capture_focus = capture_field is not None and self.tk.focus_get() is capture_field
            if self.window.capture_mode == "notes" and capture_field is not None:
                self._note_capture = self.capture_input()
            elif self.window.capture_mode != "notes":
                self._note_capture = ""
            composer_text, composer_focus = (
                (self._ask_capture, False) if self._in_home_dirty else self._composer_snapshot()
            )
            current = self.window.current
            editor_focus = self._editor is not None and self.tk.focus_get() is self._editor
            if self.uses_library:
                if not self._in_home_dirty and self._entry is not None and self._entry_tab is not None:
                    if composer_text and any((t.kind, t.id) == self._entry_tab for t in self.window.tabs):
                        self._drafts[self._entry_tab] = composer_text
                    else:
                        self._drafts.pop(self._entry_tab, None)
                tab_key = (current.kind, current.id) if current else None
                if tab_key != self._entry_tab:
                    editor_focus = False
                if tab_key != self._entry_tab or self._entry is None:
                    composer_text = self._drafts.get(tab_key, "")
                    composer_focus = False
                self._entry_tab = tab_key
            self._in_home_dirty = False
            scroll = self._editor.yview()[0] if editor_focus and self.uses_library else None
            caret = self._editor.index("insert") if editor_focus else None
            self._flush_editor()
            if not self.content.winfo_manager():
                self.content.pack(fill="both", expand=True)
            for frame in (self.banner, self.notice_bar, self.head, self.body, self.composer):
                for child in frame.winfo_children():
                    child.destroy()
            for overlay in self.tk.winfo_children():
                if isinstance(overlay, tk.Frame) and getattr(overlay, "_flow_overlay", False):
                    overlay.destroy()
            rail = self.widget("note-rail")
            if rail is not None:
                rail.destroy()
            self.widgets.clear()
            self._live_available = self.window.live_available
            self._editor = None
            self._entry = None
            self._rendered_stream_state = None
            if self._layout_library():
                self._draw_notice_bar()
                self.chrome.draw()
                self._activate_children(self.pane)
                if capture_focus and self.window.activated and not self.window.in_home:
                    field = self.widget("capture-input")
                    if field is not None:
                        field.mark_set("insert", "end-1c")
                        field.focus_set()
                return
            if current is None:
                self._show_empty()
            elif current.kind == "note":
                self._show_note(current)
            else:
                self._show_conversation(current)
                if self.window.can_ask and not self.window.ask_drawer and not self.window.job_rows:
                    self._rendered_stream_state = (
                        current, len(self.window.current_exchanges), self.window.can_ask,
                        bool(self.window.streaming or self.session.asking),
                    )
            self._draw_notice_bar()
            self.chrome.draw()
            self._activate_children(self.pane)
            if self._entry is not None and composer_text:
                self._entry_placeholder = ""
                self._entry.delete(0, "end")
                self._entry.insert(0, composer_text)
                self._entry.configure(fg=self.palette["ink"])
            if capture_focus and self.window.activated and self._editor is not None:
                self._editor.mark_set("insert", "end-1c")
                self._editor.focus_set()
            elif composer_focus and self.window.activated and self._entry is not None:
                self._entry.focus_set()
                self._entry.icursor("end")
            elif editor_focus and self.window.activated and self._editor is not None:
                self._editor.mark_set("insert", caret)
                self._editor.focus_set()
                if scroll is not None:
                    self._editor.yview_moveto(scroll)
            if ended and self.window.activated and not self.window.in_home:
                # Stop can rebuild twice before Aqua maps the replacement field.
                if self._restore_focus_after is not None:
                    try:
                        self.tk.after_cancel(self._restore_focus_after)
                    except tk.TclError:
                        pass
                self._restore_focus_after = self.tk.after(20, self._restore_editor_focus)
        finally:
            self._refreshing = False

    def _restore_editor_focus(self):
        self._restore_focus_after = None
        if not self.tk.winfo_exists():
            return
        if (self.window.visible and not self.window.in_home and self.window.activated
                and self.tk.focus_get() in (None, self.tk)):
            target = self._editor or self._entry
            if target is not None and target.winfo_exists():
                if self.tk.focus_get() is None:
                    target.focus_force()
                else:
                    target.focus_set()

    def _capture_banner(self):
        w = self.window
        self.banner.configure(bg=self.palette["hearing-tint"])
        self.banner.pack_forget()
        self.banner.pack(before=self.pane.pack_slaves()[0], fill="x")
        target = "New note" if w.capture_mode == "notes" else "Ask"
        status = "Finishing" if w.capture_finishing else "Listening"
        self._register("capture-status", self._label(
            self.banner, f"●   {status} · {target}", size=14, role="hearing-text",
        )).pack(side="left", padx=18, pady=10)
        if not w.capture_finishing:
            self._register("capture-stop", self._button(
                self.banner, "Stop", w.stop_capture, quiet=True, activate=False,
            )).pack(side="right", padx=12)

    def _layout_library(self):
        w = self.window
        if self.library is not None:
            self.library.frame.pack_forget()
        if not self.pane.winfo_manager():
            self.pane.pack(side="left", fill="both", expand=True)
        self.wide = self.uses_library and not w.compact
        self.body.pack_configure(padx=40 if self.wide else 16)
        if not self.uses_library:
            return False
        self.banner.pack_forget()
        if w.sidebar_visible and not (w.compact and w.capture_mode):
            if not getattr(w, "_partial_refresh", False):
                self.library.refresh()
            if w.compact:
                self.pane.pack_forget()
                self.library.frame.pack(fill="both", expand=True)
                return True
            self.library.frame.pack(side="left", fill="y", before=self.pane)
        if w.capture_mode:
            self._capture_banner()
            if w.capture_mode == "notes":
                self.head.pack_forget()
                self._label(self.body, "New note", size=24, bold=True).pack(anchor="w", pady=12)
                field = self._register("capture-input", self._text(self.body, size=17 if self.wide else 15))
                field.pack(fill="both", expand=True, pady=(18, 0))
                field.insert("1.0", getattr(self, "_note_capture", ""))
                field.see("end")
                return True
        return False

    def _place(self):
        expanded = self.uses_library and not self.window.compact
        if self._placed and self._expanded == expanded:
            return
        self._expanded = expanded
        _full, work = _pointer_monitor(
            self.tk.winfo_screenwidth(), self.tk.winfo_screenheight(), self.tk)
        left, top, right, bottom = work
        self.width = WINDOW_W
        self._expanded_height = WINDOW_H
        offset = 40
        if self.uses_library:
            # Fit the entire window inside the available work area. Take space from the
            # margins first, then from the expanding editor, never the composer.
            available = bottom - top
            self.width = min(1080 if expanded else WINDOW_W, right - left - 24)
            self._expanded_height = min(740 if expanded else WINDOW_H, max(STRIP_H, available - 24))
            offset = min(offset, max(0, (available - self._expanded_height) // 2))
        x = (left + right - self.width) // 2 if expanded else max(left + 12, right - self.width - 40)
        self._spot = (x, top + offset)
        self._placed = True

    def _title(self, tab):
        if tab.kind != "note":
            return tab.title
        title = re.sub(r"\[([^]]+)]\(https?://[^)]+\)", r"\1", tab.title)
        return re.sub(r"\*\*(.+?)\*\*|`([^`]+)`", r"\1\2", title)

    def _shorten(self, value, font, width):
        if self.tk.tk.call("font", "measure", font, value) <= width:
            return value
        lo, hi = 0, len(value)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.tk.tk.call("font", "measure", font, value[:mid] + "…") <= width:
                lo = mid
            else:
                hi = mid - 1
        return value[:lo].rstrip() + "…"

    def _label(self, parent, text, *, size=13, role="ink", bold=False, wrap=0):
        return tk.Label(
            parent, text=text, font=self._font(size, bold), fg=self.palette[role],
            bg=parent["bg"], anchor="w", justify="left", wraplength=wrap,
            highlightthickness=0, bd=0, padx=0, pady=0,
        )

    def _button(self, parent, text, command, *, primary=False, quiet=False, enabled=True, chip=False, icon=None, width=None, activate=True):
        return WindowAction(parent, self, text, command, primary and self.window.activated,
                            quiet, enabled, chip, icon, width, activate=activate)

    def _text(self, parent, *, disabled=False, dark=False, size=13):
        bg = self.palette["preview-bg"] if dark else self.palette["sheet"]
        fg = self.palette["preview-ink"] if dark else self.palette["ink"]
        text = tk.Text(
            parent, wrap="word", undo=not disabled, font=self._font(size),
            bg=bg, fg=fg, insertbackground=fg, relief="flat", bd=0,
            highlightthickness=0, padx=10 if dark else 0, pady=8 if dark else 0, width=1,
            spacing2=2, spacing3=2,
        )
        if disabled:
            text.configure(state="disabled")
        return text

    def _render(self, widget, markdown, *, clear=True, insert_at="end", trailing_newline=True):
        render_answer(
            widget, markdown, clear=clear, palette=self.palette,
            editable=widget is self._editor, insert_at=insert_at,
            trailing_newline=trailing_newline, on_link_hover=self._on_link_hover,
        )
        widget.tag_config("heading", font=self._font(16, True), spacing1=0)
        widget.tag_config("heading-2", font=self._font(15, True), spacing1=0)
        widget.tag_config("heading-3", font=self._font(14, True), spacing1=0)
        widget.tag_config("bold", font=self._font(14, True))
        widget.tag_config("italic", font=(*self._font(15)[:2], "italic"))
        widget.tag_config("underline", underline=True)
        widget.tag_config("code", font=self._font(13, mono=True))
        widget.tag_config("list", lmargin1=4, lmargin2=20, spacing1=3)
        widget.tag_config("code-block", lmargin1=12, lmargin2=12)

    def _document_icon(self, parent, *, conversation):
        icon = tk.Canvas(parent, bg=parent["bg"], width=16, height=16, highlightthickness=0, bd=0)
        if conversation:
            glyphs.mode(icon, 0, 0, self.palette["ask-mark"], "converse", size=16)
        else:
            glyphs.draft(icon, 0, 0, self.palette["refine-mark"], size=16)
        icon.pack(side="left", padx=(0, 4))

    def _show_empty(self):
        if self.uses_library:
            self._heading()
            if self.window.empty_notes:
                self._label(self.body, "Your notes", size=24, bold=True).pack(anchor="w", pady=12)
                self._label(self.body, "Use + to start a note or click Notes on the pill to speak.",
                            role="ink-3", size=15, wrap=max(200, self._pane_width - 80)).pack(anchor="w", pady=8)
                return
        else:
            self.head.pack_forget()
        empty = tk.Frame(self.body, bg=self.palette["sheet"], padx=4, pady=12)
        empty.pack(fill="both", expand=True)
        self._label(empty, "Nothing open", size=17, bold=True).pack(anchor="w", pady=(0, 10))
        self._label(empty, "Dictate a question in Ask, or start a note.",
                    role="ink-2", wrap=self._pane_width - 64).pack(anchor="w", pady=(0, 14))
        self._button(empty, "+  New note", self._new_note, primary=True).pack(anchor="w")
        recent = self.window.recent_items()
        if recent:
            self._label(empty, "Recent", size=12, role="ink-3").pack(anchor="w", pady=(18, 4))
        times = {(kind, item): self._recent_time(kind, item) for kind, item, _ in recent}
        for kind, item, title in sorted(recent, key=lambda row: times[row[:2]], reverse=True):
            tk.Frame(empty, bg=self.palette["line"], height=1).pack(fill="x")
            row = tk.Frame(empty, bg=self.palette["sheet"])
            row.pack(fill="x", pady=3)
            self._document_icon(row, conversation=kind == "conversations")
            when = self._label(row, self._recent_when(times[kind, item]), size=12, role="ink-3")
            when.pack(side="right", padx=(8, 0))
            label = self._shorten(title, self._font(13), self._pane_width - 100 - when.winfo_reqwidth())
            button = self._button(row, label, lambda k=kind, i=item: self._open_item(k, i), quiet=True)
            button.pack(side="left", padx=5)
        self._make_composer("Ask anything")

    def _open_item(self, kind, item):
        try:
            self.window.open(kind, item)
        except (ValueError, OSError, KeyError) as exc:
            self.window.notice = str(exc) if isinstance(exc, ValueError) else "Couldn’t open that item."
            self.refresh()

    def _recent_time(self, kind, item):
        if kind == "notes":
            try:
                return self.window.notes.get(item).versions[-1].at
            except (OSError, KeyError):
                return 0
        conversations = self.window.conversations.list() if self.window.conversations else []
        return next((row.get("last", 0) for row in conversations if row.get("conv") == item), 0)

    def _recent_when(self, at):
        if not at:
            return ""
        then = datetime.date.fromtimestamp(at)
        age = (datetime.date.today() - then).days
        if age == 0:
            return self._stamp(at)
        return "Yesterday" if age == 1 else then.strftime("%d %b").lstrip("0")

    def _new_item(self):
        try:
            self.window.new_library_item()
        except (ValueError, OSError) as exc:
            self.window.notice = str(exc) if isinstance(exc, ValueError) else "Couldn’t create a new item."
            self.refresh()
            return
        target = self._editor or self._entry
        if target:
            target.focus_set()

    def _heading(self):
        self.head.pack(before=self.composer, fill="x", pady=(12, 0))
        heading = tk.Frame(self.head, bg=self.palette["sheet"])
        heading.pack(fill="x", padx=16, pady=(0, 14))
        tk.Frame(self.head, bg=self.palette["line"], height=1).pack(fill="x")
        if self.uses_library:
            self._register("toggle-sidebar", self._button(
                heading, "", self.window.toggle_sidebar, quiet=True, icon=_sidebar_icon,
                enabled=not self.window.capture_mode,
            )).pack(side="left", padx=(0, 4))
            if not self.window.sidebar_visible:
                self._register("new-library-item", self._button(
                    heading, "", self._new_item, quiet=True, icon=glyphs.plus,
                    enabled=not self.window.capture_mode,
                )).pack(side="left", padx=(0, 12))
        return heading, tk.Frame(heading, bg=self.palette["sheet"])

    def _heading_title(self, titles, tab):
        title = self._title(tab)
        label = self._label(titles, title, size=15, bold=True)
        label.pack(fill="x", pady=(0, 3))
        titles.bind("<Configure>", lambda e: label.configure(
            text=self._shorten(title, self._font(15, True), e.width)))
        return label

    def flush_note(self):
        self._flush_editor()

    def _copy_note(self):
        self.flush_note()
        note = self.window.current_note
        if note is None:
            self.refresh()
            return
        self._copy(note.text)
        self.window.current.refine_notice = "Copied"
        self.refresh()

    def _insert_note(self):
        # Insert returns focus to the destination even on a first click.
        if self._focus_after is not None:
            try:
                self.tk.after_cancel(self._focus_after)
            except tk.TclError:
                pass
            self._focus_after = None
        tab = self.window.current
        problem = self.window.send_note()
        if tab is not None and tab.refine_notice != (problem or "Pasted"):
            tab.refine_notice = problem or "Pasted"
            self.refresh()

    def _custom_style_menu(self):
        button = self.widget("style-custom")
        if button is None or not button.winfo_exists():
            return
        menu = tk.Menu(button, tearoff=False)
        for key in kinds.keys():
            if kinds.is_custom(key):
                menu.add_command(label=kinds.get(key).label,
                                 command=lambda k=key: self.window.preview_refinement(k))
        try:
            menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
        finally:
            menu.destroy()

    def _show_styles(self):
        # Bound the height even with many user-defined styles.
        actions = [(key, kinds.get(key).label, lambda k=key: self.window.preview_refinement(k))
                   for key in kinds.ORDER]
        if any(kinds.is_custom(key) for key in kinds.keys()):
            actions.append(("custom", "My styles ▾", self._custom_style_menu))
        room = 0
        for key, name, command in actions:
            width = int(self.tk.tk.call("font", "measure", self._font(13), name)) + 30
            if room < width:
                row = tk.Frame(self.body, bg=self.palette["sheet"])
                row.pack(fill="x", pady=(0, 6))
                rail = self.widget("note-rail")
                room = self._pane_width - 32
                if rail is not None:
                    room -= max(child.winfo_reqwidth() for child in rail.winfo_children()) + 4
            self._register("style-" + key, self._button(
                row, name, command, chip=True,
            )).pack(side="left", padx=(0, 5))
            room -= width

    def _show_refinement(self, preview):
        box = tk.Frame(self.body, bg=self.palette["sheet-sunken"], padx=10, pady=8)
        box.pack(side="bottom", fill="x", pady=(6, 0))
        actions = tk.Frame(box, bg=box["bg"])
        actions.pack(fill="x")
        if preview.result:
            self._register("refine-accept", self._button(
                actions, "Use version", self.window.accept_refinement, primary=True,
            )).pack(side="right")
        self._register("refine-discard", self._button(
            actions, "Discard", self.window.discard_refinement, quiet=True,
        )).pack(side="right", padx=4)
        label = preview.style + " preview" if preview.result else "Rewriting…"
        title = self._shorten(label, self._font(13, True), 196 if self.text_scale == 1 else 100)
        self._label(actions, title, bold=True).pack(side="left")
        if preview.result:
            result = self._register("refine-preview", self._text(box, size=14))
            result.configure(bg=box["bg"], height=6 if self.text_scale == 1 else 2)
            result.insert("1.0", preview.result)
            result.configure(state="disabled")
            result.pack(fill="x", pady=(6, 0))

    def _search_notes(self):
        if not self.window.sidebar_visible:
            self.window.toggle_sidebar()
        self.library.search.focus_force()
        self.library.search.selection_range(0, "end")

    def _note_rail(self):
        rail = self._register("note-rail", tk.Frame(self.content, bg=self.palette["sheet-sunken"]))
        rail.pack(side="left", fill="y", before=self.pane)
        for name, icon, action in (
            ("toggle-sidebar", _sidebar_icon, self.window.toggle_sidebar),
            ("new-library-item", glyphs.plus, self._new_item),
            ("note-search", glyphs.search, self._search_notes),
        ):
            self._register(name, self._button(rail, "", action, quiet=True, icon=icon)).pack(pady=5)
        self._register("note-insert", self._button(
            rail, "Paste into app", self._insert_note, quiet=True, activate=False,
        )).pack(side="bottom", pady=8)
        self._register("note-refine", self._button(
            rail, "Rewrite", self.window.show_refine_styles, quiet=True,
        )).pack(side="bottom", padx=2)

    def _show_note(self, tab: FlowTab):
        note = self.window.current_note
        if note is None:
            self._show_empty()
            return
        compact = (self.uses_library and self.text_scale == 1 and not self.window.sidebar_visible
                   and not self.window.previewing and not self.window.ask_drawer and not self.window.capture_mode)
        if compact:
            self._note_rail()
        else:
            heading, titles = self._heading()
        latest = note.versions[-1]
        latest_time = self._stamp(latest.at)
        subtitle = tab.subtitle
        if self.uses_library and self.text_scale == 1:
            if not compact:
                # The title is the first editable line of a note. Keep the tools
                # above the document so saved notes don't get a second title bar.
                version_label = "↶  " + latest_time + " ▾"
                self._register("note-versions", self._button(
                    heading, version_label, self.window.show_versions, quiet=True,
                )).pack(side="left")
                refine = self._register("note-refine", self._button(
                    heading, "Rewrite ▴" if tab.choose_style else "Rewrite ▾",
                    self.window.show_refine_styles, quiet=True, icon=glyphs.edit,
                ))
                refine.fill = self.palette["refine-tint-line"]
                refine.itemconfigure(refine.face, fill=refine.fill)
                refine.pack(side="right", padx=(8, 0))
                self._register("note-insert", self._button(
                    heading, "Paste into app", self._insert_note, quiet=True, activate=False,
                )).pack(side="right")
                self._register("note-copy", self._button(
                    heading, "Copy", self._copy_note, quiet=True, icon=glyphs.copy,
                )).pack(side="right", padx=6)
            metadata = tk.Frame(self.body, bg=self.palette["sheet"])
            metadata.pack(fill="x", pady=(0, 12))
            if subtitle:
                self._label(metadata, subtitle, size=12, role="ink-3").pack(side="right")
            self._register("note-title", self._label(
                metadata, latest.label, size=12, role="ink-3",
            )).pack(side="left")
        else:
            self._register("note-title", self._heading_title(titles, tab))
            if subtitle:
                self._label(titles, self._shorten(subtitle, self._font(12), 190), size=12, role="ink-3").pack(anchor="w")
            self._register("note-insert", self._button(
                heading, "Paste into app", self._insert_note, primary=True, icon=_arrow, activate=False,
            )).pack(side="right", padx=(6, 0))
            self._register("note-copy", self._button(
                heading, "Copy", self._copy_note, icon=glyphs.copy,
            )).pack(side="right")
            titles.pack(side="left", fill="x", expand=True)
            tools = tk.Frame(self.body, bg=self.palette["sheet"])
            tools.pack(fill="x", pady=(0, 8))
            refine = self._register("note-refine", self._button(
                tools, "Rewrite ▴" if tab.choose_style else "Rewrite ▾",
                self.window.show_refine_styles, quiet=True, icon=glyphs.edit,
            ))
            refine.pack(side="right")
            font = self._font(13)
            suffix = f", {latest_time} ▾"
            room = self._pane_width - 54 - refine.winfo_reqwidth()
            prefix = "↶  " if self.text_scale == 1 else ""
            label = self._shorten(prefix + latest.label, font,
                                  room - self.tk.tk.call("font", "measure", font, suffix))
            self._register("note-versions", self._button(
                tools, label + suffix, self.window.show_versions, quiet=True,
            )).pack(side="left")
        if tab.refine_notice:
            self._label(self.body, tab.refine_notice, role="ink-2", wrap=self._pane_width - 44).pack(
                anchor="w", pady=(0, 6))
        if tab.choose_style:
            self._show_styles()
        if tab.refinement is not None and not self.window.ask_drawer:
            self._show_refinement(tab.refinement)
        if self.window.previewing:
            self._label(self.body, "Paste preview",
                        size=12, role="ink-3", wrap=self._pane_width - 32).pack(anchor="w")
            terminal = _panel(self.body, self.palette["preview-bg"], "", inset=7, fill="x", pady=10)
            preview = self._register("send-preview", self._text(terminal, disabled=True, dark=True, size=12))
            preview.pack(fill="x")
            preview.configure(font=self._font(13, mono=True), state="normal", height=4 if self.text_scale > 1 else 9)
            preview.insert("1.0", note.text)
            preview.configure(state="disabled")
            self._register("back-to-editing", self._button(
                self.body, "↶  Back to editing", self.window.back_to_editing, quiet=True,
            )).pack(anchor="w")
        else:
            if self.uses_library and self.text_scale == 1 and not self.window.ask_drawer:
                footer = tk.Frame(self.body, bg=self.palette["sheet"])
                footer.pack(side="bottom", fill="x", pady=(6, 0))
                self._register("note-saved", self._label(
                    footer, "✓  Saved", size=12, role="ink-3",
                )).pack(side="left")
                words = note_tools_tk.words(note.text)
                self._register("note-delete", self._button(
                    footer, "" if compact else "Delete note", lambda: self.library.confirm_delete("note", tab.id, tab.title),
                    quiet=True, enabled=not self.window.capture_mode, icon=_trash if compact else None,
                )).pack(side="right", padx=(8, 0))
                if compact:
                    self._register("note-versions", self._button(
                        footer, "↶  " + latest_time + " ▴", self.window.show_versions, quiet=True,
                    )).pack(side="right")
                    self._register("note-copy", self._button(
                        footer, "Copy", self._copy_note, quiet=True, icon=glyphs.copy,
                    )).pack(side="right", padx=4)
                self._register("note-words", self._label(
                    footer, f"{words} word" if words == 1 else f"{words} words",
                    size=12, role="ink-3")).pack(side="right")
            self._editor = self._register("note-editor", self._text(self.body, size=17 if self.wide else 15))
            self._editor.pack(fill="both", expand=True)
            self._editor.configure(state="normal", spacing2=4, insertbackground=self.palette["focus"])
            source = note.text
            self._render(self._editor, source)
            # The transcript renderer terminates each paragraph. In the editor,
            # continue a plain final line at its actual end, preserving the
            # boundary after a Markdown block so new text is outside the block.
            if source and not source.endswith("\n") and not self._editor.tag_names("end-2c"):
                self._editor.delete("end-2c", "end-1c")
            if self.uses_library and self.text_scale == 1:
                self._editor.tag_config("heading", font=self._font(24, True), spacing3=9)
                self._editor.tag_config("heading-2", font=self._font(20, True), spacing3=7)
                self._editor.tag_config("heading-3", font=self._font(17, True), spacing3=5)
                self._editor.configure(spacing2=6, spacing3=5)
            if not tab.subtitle and "\n\n" in source:
                title_size = 15
                if self.uses_library and self.text_scale == 1 and len(source.splitlines()[0]) < 72:
                    title_size = 26 if self.wide else 21
                self._editor.tag_config("lead", font=self._font(title_size, True), spacing1=6)
                self._editor.tag_add("lead", "1.0", "1.end")
                self._editor.tag_lower("lead")
            self._editor.mark_set("insert", "end-1c")
            self._editor.edit_reset()
            self._editor.edit_modified(False)
            self._editor.bind("<KeyRelease>", self._edited)
            self._editor.bind("<<Modified>>", self._edited)
            self._editor.bind("<FocusOut>", self._flush_editor)
            note_tools_tk.attach_tasks(self._editor, self.palette)
            if compact:
                note_tools_tk.NoteTools(self, self._editor, self.widget("note-rail"))
        if self.window.ask_drawer:
            self._show_note_drawer()
        else:
            self._make_composer("Ask about this draft" if tab.subtitle else "Ask about this note")
        if self.window.versions_open:
            self._show_versions()

    def _show_note_drawer(self):
        drawer = self._register("drawer-composer", tk.Frame(
            self.composer, bg=self.palette["sheet-sunken"], padx=8, pady=8,
            highlightthickness=1, highlightbackground=self.palette["line"],
        ))
        drawer.pack(fill="x")
        heading = tk.Frame(drawer, bg=self.palette["sheet-sunken"])
        heading.pack(fill="x")
        perspective = self._current_perspective_label()
        self._register("drawer-close", self._button(
            heading, "✕", self.window.close_ask_drawer, quiet=True,
        )).pack(side="right")
        self._document_icon(heading, conversation=True)
        title = "Ask about this note" if self.text_scale == 1 else "Ask about note"
        caption = self._shorten(f"{title} · {perspective}", self._font(13, True), 342)
        self._label(heading, caption, size=13, bold=True).pack(side="left")
        answer = self.window.drawer_answer
        if answer:
            card = _panel(drawer, self.palette["sheet"], self.palette["line"], inset=8, fill="x", pady=8)
            text = self._text(card, disabled=True, size=14)
            text.pack(fill="x")
            text.configure(state="normal", height=5 if self.text_scale > 1 else 3)
            self._render(text, answer)
            text.configure(state="disabled")
            actions = tk.Frame(card, bg=self.palette["sheet"])
            actions.pack(fill="x", pady=(6, 0))
            self._register("drawer-add", self._button(
                actions, "+  Add to note", self.window.add_drawer_answer_to_note,
            )).pack(side="left", padx=(0, 4))
            self._register("drawer-copy", self._button(
                actions, "Copy", lambda: self._copy(answer), icon=glyphs.copy,
            )).pack(side="left")
        self._make_composer("Ask about this note", parent=drawer, drawer=True)

    def _show_versions(self):
        pop = self._register("versions-popover", tk.Frame(
            self.tk, bg=self.palette["raised"], padx=6, pady=6,
            highlightthickness=1, highlightbackground=self.palette["line-strong"],
        ))
        pop._flow_overlay = True
        anchor = self.widget("note-versions")
        above = self.widget("note-rail") is not None
        if above:
            pop.place(in_=anchor.master, relx=1, y=-4, anchor="se", width=330)
        else:
            pop.place(in_=anchor, x=-4, rely=1, y=4, width=330 if self.text_scale == 1 else WINDOW_W - 24)
        history = ConversationTranscript(pop, {**self.palette, "sheet": self.palette["raised"]})
        history.frame.pack(fill="x")

        def fit(_event):
            available = (anchor.winfo_rooty() - self.tk.winfo_rooty() - 120 if above
                         else self.tk.winfo_height() - pop.winfo_y() - 88)
            history.canvas.configure(height=min(max(44, available), history.inner.winfo_reqheight()))

        pop.bind("<Configure>", fit, add="+")
        history.inner.bind("<Configure>", fit, add="+")
        all_rows = self.window.version_rows()
        page_size = 30
        rendered = 0
        more_button = None

        def render_batch():
            nonlocal rendered, more_button
            if more_button is not None:
                more_button.destroy()
                more_button = None
            batch = all_rows[rendered:rendered + page_size]
            for row in batch:
                frame = tk.Frame(history.inner, bg=self.palette["selected"] if row.current else self.palette["raised"])
                frame.pack(fill="x", pady=1, ipady=7)
                self._label(frame, row.time, size=12, role="ink-3").pack(side="left", padx=4, anchor="n")
                text = tk.Frame(frame, bg=frame["bg"])
                self._label(text, row.label, size=13, bold=True, wrap=220).pack(anchor="w")
                snippet = self._shorten(row.snippet, self._font(12), 350 if self.text_scale == 1 else 440)
                self._label(text, snippet, size=12, role="ink-2", wrap=180 if self.text_scale == 1 else 230).pack(anchor="w")
                if row.current:
                    self._register("version-current", self._label(frame, "✓ Current", size=10, role="ink-2")).pack(
                        side="right", anchor="n", padx=(0, 12))
                else:
                    def choose(_event, i=row.id):
                        self.window.select_version(i)
                        return "break"

                    frame.configure(takefocus=True, highlightthickness=1, highlightcolor=self.palette["focus"],
                                    highlightbackground=frame["bg"])
                    frame.bind("<FocusIn>", history._reveal)
                    frame.bind("<Return>", choose)
                    frame.bind("<space>", choose)
                    if row.id == self.window.selected_version:
                        self._label(frame, "✓", size=12).pack(side="right", padx=(4, 12))
                    for child in (frame, *frame.winfo_children(), *text.winfo_children()):
                        child.configure(cursor="hand2")
                        child.bind("<Button-1>", choose)
                text.pack(side="left", fill="x", expand=True, padx=4)
            rendered += len(batch)
            remaining = len(all_rows) - rendered
            if remaining > 0:
                more_button = self._button(
                    history.inner, f"Show older versions ({remaining} more)",
                    render_batch, quiet=True,
                )
                more_button.pack(anchor="w", padx=4, pady=4)
            history.bind_scrolling(history.canvas)

        render_batch()
        self._register("version-restore", self._button(
            pop, self.window.restore_label, self.window.restore_selected_version, enabled=bool(self.window.selected_version),
        )).pack(anchor="e", pady=(6, 0))

    def _workspace_menu(self, button):
        current, paths = self.window.ask_workspaces()
        tab = self.window.current
        menu = tk.Menu(button, tearoff=False)
        for path in ["", *paths]:
            menu.add_command(label=("✓ " if path == current else "") + (path or "No workspace"),
                             command=lambda p=path: self._change_workspace(tab, current, p))
        menu.add_separator()
        menu.add_command(label="Choose folder…", command=lambda: self._change_workspace(tab, current, None))
        try:
            menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
        finally:
            menu.destroy()

    def _change_workspace(self, tab, current, path):
        from tkinter import filedialog, messagebox

        if path is None:
            path = filedialog.askdirectory(parent=self.tk, mustexist=True, title="Choose workspace")
            if not path:
                return
        if path == current:
            return
        if not messagebox.askokcancel("Start a new conversation?",
                f"Switch to {path or 'no workspace'}? Your unsent draft will move to a new chat. "
                "Only saved conversations can be reopened.", parent=self.tk):
            return
        try:
            if tab is not self.window.current or current != self.window.ask_workspaces()[0]:
                raise ValueError("The conversation changed. Choose again.")
            self.window.switch_ask_workspace(path)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Workspace unchanged", str(exc), parent=self.tk)

    def _show_conversation(self, tab: FlowTab):
        heading, titles = self._heading()
        self._heading_title(titles, tab)
        workspace = os.path.basename(getattr(self.session, "workspace", "") or "")
        detail = f"In {workspace}" if self.window.job_rows and workspace else f"About {workspace}" if workspace else "Ask"
        if self.uses_library:
            detail = ""
            path = self.window.ask_workspaces()[0]
            name = os.path.basename(os.path.normpath(path)) or path if path else "No workspace"
            switch = self._register("workspace", self._button(
                self.head, "Workspace  " + self._shorten(name, self._font(14), 168) + " ▾",
                lambda: self._workspace_menu(switch), quiet=True,
                enabled=not (self.window.capture_mode or self.window.streaming or
                             getattr(self.session, "agent_busy", False) or self.session.asking),
            ))
            switch.pack(anchor="w", padx=12, pady=3)
        if not self.uses_library and self.window.can_ask and not self.window.job_rows:
            detail += f" · {self._current_perspective_label()}"
        if detail:
            self._label(titles, detail, size=12, role="ink-3",
                        wrap=270 if self.text_scale > 1 else 350).pack(anchor="w")
        if self.window.can_ask and not self.window.job_rows:
            style = next((r.label for r in self.window.answer_style_rows() if r.current), "Default")
            style_button = self._button(heading, style[:18] + " ▾",
                                        lambda: self._answer_style_menu(style_button), quiet=True)
            style_button.pack(side="right")
            self._button(heading, self._current_perspective_label()[:18] + " ▾",
                         self.window.toggle_perspective_choices, quiet=True).pack(side="right")
        titles.pack(side="left", fill="x", expand=True)
        self.transcript = ConversationTranscript(self.body, self.palette, self)
        self.transcript.frame.pack(fill="both", expand=True)
        self.transcript.render(self.window)
        if (self.uses_library and self.window.can_ask and not self.transcript.plain
                and not self.window.streaming and not self.window.job_rows):
            self._register("ask-welcome", self._label(
                self.transcript.inner, "What would you like to ask?", size=22, bold=True,
                wrap=380 if not self.wide else 560,
            )).pack(anchor="w", pady=16)
        if not self.window.can_ask:
            banner = _panel(self.transcript.inner, self.palette["needs-you-tint"],
                            self.palette["needs-you-tint-line"], fill="x", pady=6)
            self._label(banner, "⚠  No agent to answer.", size=14, role="needs-you-text", bold=True).pack(anchor="w")
            provider = self._provider()
            agent = "The agent" if provider == "Flow" else provider
            self._label(banner, f"{agent} isn’t available on this computer.", size=14,
                        role="ink-2", wrap=self._pane_width - 80).pack(anchor="w")
            self._register("choose-agent", self._button(
                banner, "Choose an agent", self._choose_agent, primary=True,
            )).pack(anchor="w", pady=(8, 0))
            self.transcript.bind_scrolling(self.transcript.canvas)
            self._make_composer("Ask again once an agent is chosen", enabled=False)
            return
        for job in self.window.job_rows:
            if getattr(job, "question", None) is not None:
                self._job_card(job)
        answer = self.window.current_answer
        if answer and not (self.window.streaming or self.window.perspectives_open or self.window.job_rows):
            actions = tk.Frame(self.transcript.inner, bg=self.palette["sheet"])
            actions.pack(fill="x", pady=(0, 6))
            labels = (("Use as prompt", _arrow), ("To a note", glyphs.draft), ("▱  Keep", None))
            for (label, icon), (name, action, primary) in zip(labels, self.window.answer_actions(answer)):
                key = {"Use as prompt": "use-as-prompt", "To a note": "to-a-note", "Keep": "keep"}[name]
                self._register(key, self._button(
                    actions, label, action, primary=primary, icon=icon,
                    activate=(name != "Use as prompt"),
                ))
            self._register("answer-more", self._button(
                actions, "⋯", self.window.toggle_more,
            ))
            columns = 2 if self.text_scale > 1 else 4
            for i, button in enumerate(actions.winfo_children()):
                button.grid(row=i // columns, column=i % columns, padx=2, pady=2, sticky="w")
            if self.window.more_open:
                self._answer_menu(self.transcript.inner)
        self.transcript.bind_scrolling(self.transcript.canvas)
        self._make_composer("Ask anything" if self.widget("ask-welcome") else "Ask a follow-up")

    def _job_card(self, job):
        view = self.window.job_view(job)
        card = _panel(self.transcript.inner, self.palette["sheet"], self.palette["line"],
                      inset=14, fill="x", pady=6)
        self._label(card, view.title, size=14, bold=True).pack(anchor="w", pady=(0, 6))
        files = self._register("job-files", tk.Frame(card, bg=self.palette["sheet"]))
        files.pack(fill="x", pady=5)
        total = sum(self.tk.tk.call("font", "measure", self._font(12, mono=True), name) + 16
                    for name in view.files)
        for name in view.files:
            chip = self._label(files, name, size=12, role="ink-2", wrap=self._pane_width - 100)
            chip.configure(bg=self.palette["sheet-sunken"], font=self._font(12, mono=True), padx=5, pady=2)
            chip.pack(side="top" if total > self._pane_width - 90 else "left", anchor="w", padx=3, pady=1)
        detail = re.sub(r"`[^`\n]+`", "", view.detail).strip(" ;,.")
        self._label(card, detail, size=14, role="ink-2", wrap=self._pane_width - 80).pack(anchor="w", pady=6)
        if self.window.job_changes_open:
            self._register("job-changes", self._label(
                card, view.detail, size=11, role="ink-2", wrap=self._pane_width - 80,
            )).pack(anchor="w", pady=(6, 0))
        actions = tk.Frame(card, bg=self.palette["sheet"])
        actions.pack(fill="x", pady=(6, 0))
        self._register("job-see-changes", self._button(
            actions, "See the changes", lambda: self.window.show_job_changes(view.number),
        )).pack(side="left", padx=3)
        for option in view.options:
            if option.label == "See the changes":
                continue
            self._button(actions, option.label,
                         lambda option_id=option.id: self.window.answer_job(view.number, option_id),
                         primary=option.label == "Go ahead").pack(side="left", padx=3)

    def _warm_voices(self):
        if self._voices_loading:
            return
        self._voices_loading = True

        def load():
            from . import speak
            try:
                voices = list(speak.installed_voices())
            except Exception:
                voices = []
            self._cached_voices = voices
            self._voices_loading = False

        threading.Thread(target=load, daemon=True).start()

    def _live_voice_menu(self):
        from . import speak

        live = self.window.ask_live
        button = self.widget("live-voice")
        if not live or not live.enabled or button is None or not button.winfo_exists():
            return
        previous = getattr(button, "voice_menu", None)
        if previous:
            previous.destroy()
        menu = button.voice_menu = tk.Menu(button, tearoff=False)
        selected = menu.selection = tk.StringVar(master=button, value=live.voice_choice or "")

        def option(parent, label, key):
            parent.add_radiobutton(label=label, variable=selected, value=key,
                                   command=lambda: live.choose_voice(key or None))

        option(menu, "Automatic", "")
        if live.has_qwen:
            for name in ("Ryan", "Aiden", "Serena", "Vivian"):
                option(menu, f"{name} · Qwen", "qwen:" + name.lower())
        native = tk.Menu(menu, tearoff=False)
        voices = self._cached_voices
        if voices is None and speak._CACHE is not None:
            voices = self._cached_voices = list(speak._CACHE)
        if voices is None:
            self._warm_voices()
            native.add_command(label="Loading voices…", state="disabled")
        else:
            for voice in voices:
                if voice.engine == "say":
                    option(native, voice.name, "say:" + voice.name)
        menu.add_cascade(label="Mac voices", menu=native)
        menu.add_separator()
        if live.has_amphion:
            auto = menu.auto = tk.BooleanVar(master=button, value=live.auto_reflect)
            menu.add_checkbutton(label="Reflect after a pause", variable=auto,
                                 command=lambda: live.set_auto_reflect(auto.get()))
        menu.add_command(label="Preview voice", command=live.preview_voice,
                         state="disabled" if self.session.asking or live.speaking else "normal")
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def _make_live_draft(self, parent):
        # The local transcript is distinct from both the conversation history
        # and the editable composer. It never goes through composer key bindings.
        panel = _panel(parent, self.palette["sheet-sunken"], self.palette["line"],
                       inset=10, fill="x", pady=(0, 6))
        title = tk.Frame(panel, bg=panel["bg"])
        title.pack(fill="x")
        heading = "Local draft" if self.text_scale <= 1.5 else "Local"
        self._label(title, heading, size=12, bold=True, role="ask-mark").pack(side="left")
        self._register("live-actions", tk.Frame(title, bg=panel["bg"])).pack(side="right")
        self._live_field(panel, "live-draft")
        self._live_field(panel, "live-reflection")
        self._draft_text = self._reflection = self._live_actions = None

    def _live_field(self, panel, key):
        row = tk.Frame(panel, bg=panel["bg"])
        text = self._register(key, self._text(row, disabled=True))
        text.configure(bg=row["bg"], height=1,
                       spacing2=0, spacing3=0, takefocus=False, cursor="arrow", exportselection=False)
        text.pack(side="left", fill="x", expand=True)
        bar = tk.Scrollbar(row, command=text.yview, takefocus=False)

        def scroll(first, last):
            if float(last) - float(first) < 1:
                if not bar.winfo_manager():
                    bar.pack(side="right", fill="y", before=text)
                bar.set(first, last)
            else:
                bar.pack_forget()

        text.configure(yscrollcommand=scroll)
        text.bind("<Configure>", lambda _: self._fit_live_field(text))

    def _fit_live_field(self, text):
        if text.winfo_width() <= 1:
            return
        lines = text.count("1.0", "end-1c", "displaylines")
        height = min(2 if self.text_scale > 1 else 3, (lines[0] if lines else 0) + 1)
        if text.cget("height") != height:
            text.configure(height=height)
        text.see("end-1c" if text is self.widget("live-draft") else "1.0")

    def _set_live_text(self, key, value, role):
        text = self.widget(key)
        text.configure(state="normal", fg=self.palette[role])
        text.delete("1.0", "end")
        if value:
            text.insert("end", value)
            text.master.pack(fill="x", pady=(6, 0))
            self._fit_live_field(text)
        else:
            text.master.pack_forget()
        text.configure(state="disabled")

    def _sync_live_draft(self, live):
        # Only touch a changed field. A 50 ms refresh must not reset a
        # selection, the scroll position or an unfinished typed question.
        if live.draft != self._draft_text:
            self._draft_text = live.draft
            from .voice_turn import trigger_words
            hint = f"Say “{trigger_words(self.session)[1]}” on its own to send this draft."
            self._set_live_text("live-draft", live.draft or hint, "ink" if live.draft else "ink-2")
        if live.reflection != self._reflection:
            self._reflection = live.reflection
            self._set_live_text("live-reflection", live.reflection, "ask-mark")
        actions = (bool(live.draft), live.has_amphion, live.can_reflect, live.can_handoff)
        if actions == self._live_actions:
            return
        self._live_actions = actions
        can_clear, show_reflect, can_reflect, can_send = actions
        group = self.widget("live-actions")
        for key in ("live-clear", "live-reflect", "live-handoff"):
            previous = self.widgets.pop(key, None)
            if previous is not None:
                previous.destroy()
        self._register("live-clear", self._button(
            group, "Clear", live.clear_draft, enabled=can_clear, quiet=True,
        )).pack(side="left")
        if show_reflect:
            self._register("live-reflect", self._button(
                group, "Reflect", live.reflect, enabled=can_reflect, quiet=True,
            )).pack(side="left")
        self._register("live-handoff", self._button(
            group, "Send", live.handoff, enabled=can_send, primary=can_send,
        )).pack(side="left", padx=(4, 0))

    def _sync_live_status(self, live):
        if live.enabled and not getattr(live, "hands_free", False):
            self._sync_live_draft(live)
        label = self.widget("live-status")
        meter = self.widget("live-meter")
        if meter is not None:
            level = getattr(live, "level_db", -180)
            for i in range(8):
                active = level > -84 + 8 * i
                meter.itemconfigure(str(i + 1), fill=self.palette["ask-mark" if active else "control-edge"])
        text = live.status or "Listening…"
        recover = self.widget("recover-answer")
        if recover is not None:
            action = live.recovery
            if action:
                recover.text = action
                recover.itemconfigure(recover.caption, text=action)
                if not recover.winfo_manager():
                    recover.pack(side="right", before=label)
            elif recover.winfo_manager():
                recover.pack_forget()
        stop = self.widget("stop-voice")
        if label.cget("text") != text:
            label.configure(text=text)
        choice = self.widget("live-voice")
        if live.speaking and not stop.winfo_manager():
            if choice is not None:
                choice.pack_forget()
            label.configure(wraplength=self._pane_width - 86 - stop.winfo_reqwidth())
            stop.pack(side="right", before=label)
        elif not live.speaking and stop.winfo_manager():
            stop.pack_forget()
            if choice is not None:
                choice.pack(side="right", before=label)
        if choice is not None and not live.speaking:
            width = self._pane_width - 86 - choice.winfo_reqwidth()
            if int(label.cget("wraplength")) != width:
                label.configure(wraplength=width)

    def _live_switch(self, box, live):
        def switch(canvas, x, y, colour, *, size):
            track = self.palette["ask-mark" if live.enabled else "control-edge"]
            _rounded(canvas, x - 2, y + 1, x + 18, y + 13, 6, fill=track)
            left = x + 8 if live.enabled else x
            canvas.create_oval(left, y + 3, left + 8, y + 11, fill=self.palette["sheet"], outline="")

        self._register("live-toggle", self._button(
            box, "Live", self.window.toggle_live, chip=True, icon=switch,
        )).pack(side="left", padx=4)

    def _answer_menu(self, parent):
        overflow = tk.Frame(parent, bg=self.palette["raised"], padx=5, pady=5,
                            highlightthickness=1, highlightbackground=self.palette["line"])
        overflow.pack(fill="x", pady=(0, 6))
        actions = self.window.answer_actions(self.window.current_answer)[3:]
        for name, action, _primary in actions:
            key = "read-aloud" if name == "Read aloud" else "again-as"
            self._register(key, self._button(
                overflow, name, action, activate=(name != "Read aloud"),
            )).pack(fill="x", pady=1)
        if self.window.current_exchanges and not self.session.asking:
            self._register("export-session", self._button(
                overflow, "Export session (.md)", self._export_session)).pack(fill="x", pady=1)
        if self.window.native_session_id and not self.session.asking:
            def copy_session():
                self.window.copy_session_id()
                copy_button.itemconfigure(copy_button.caption, text="Session ID copied")

            copy_button = self._button(overflow, "Copy session ID", copy_session)
            self._register("copy-session", copy_button).pack(fill="x", pady=1)
        if self.window.plan_answer:
            self._button(overflow, "Make code change…",
                         lambda: self._confirm_plan(self.window.plan_answer)).pack(fill="x")

    def _export_session(self):
        from tkinter import messagebox

        try:
            name = self.window.export_session()
        except ValueError as exc:
            messagebox.showerror("Export session", str(exc), parent=self.tk)
        else:
            messagebox.showinfo("Export session", f"Saved {name} in Downloads.", parent=self.tk)

    def _confirm_plan(self, answer_id):
        self._plan_after = None
        if not self.tk.winfo_exists():
            return
        from tkinter import messagebox
        if answer_id != self.window.plan_answer:
            return
        if messagebox.askyesno("Plan Mode", "Should I make the code change?", parent=self.tk):
            try:
                self.window.implement_plan(answer_id)
            except ValueError as exc:
                messagebox.showerror("Plan Mode", str(exc), parent=self.tk)

    def _make_composer(self, placeholder, enabled=True, parent=None, drawer=False):
        parent = parent or self.composer
        plan = self.window.plan_answer if not drawer else ""
        if (plan and self.window.current_exchanges[-1].get("plan_ready")
                and plan != getattr(self, "_reviewed_plan", "")):
            self._reviewed_plan = plan
            if self._plan_after is not None:
                try:
                    self.tk.after_cancel(self._plan_after)
                except tk.TclError:
                    pass
            self._plan_after = self.tk.after_idle(lambda: self._confirm_plan(plan))
        if self.window.perspectives_open and not drawer:
            self._show_perspectives(parent)
        suggestions = self.window.suggestions() if not drawer and self.window.current is not None \
            and self.window.current.kind == "conversation" else []
        is_ask = not drawer and (self.window.current is None or self.window.current.kind == "conversation")
        live = self.window.ask_live if is_ask and enabled and self.window.can_ask and self._live_available else None
        controller = self.window.ask_live if is_ask and enabled and self.window.can_ask and not self.window.capture_mode else None
        hands_free = bool(controller and getattr(controller, "hands_free", False))
        if controller and controller.status and not live:
            self._label(parent, controller.status, role="wrong-mark", wrap=self._pane_width - 44).pack()
        if live is not None and (live.enabled or live.status):
            if live.enabled and not hands_free:
                self._make_live_draft(parent)
            row = tk.Frame(parent, bg=self.palette["sheet"])
            row.pack(fill="x", pady=(0, 7))
            if live.enabled and not hands_free:
                self._register("live-voice", self._button(
                    row, "Voice ▾", self._live_voice_menu, quiet=True,
                )).pack(side="right")
            if live.enabled:
                meter = self._register("live-meter", tk.Canvas(
                    row, width=32, height=14, bg=self.palette["sheet"], highlightthickness=0))
                meter.pack(side="left", padx=(5, 1))
                for i in range(8):
                    meter.create_rectangle(i * 4, 2, i * 4 + 2, 12, outline="")
            if hands_free:
                self._register("recover-answer", self._button(
                    row, "Replay", lambda: live.recover_answer(self.widget("recover-answer").text),
                    quiet=True))
            self._register("stop-voice", self._button(row, "Stop voice", live.interrupt, activate=False))
            self._register("live-status", self._label(
                row, "", role="ask-mark" if live.enabled else "wrong-mark", wrap=self._pane_width - 44,
            )).pack(side="left", fill="x", expand=True, padx=5)
            self._sync_live_status(live)
        elif suggestions and enabled and not self.window.perspectives_open and not self.window.job_rows:
            row = self._register("suggestions", tk.Frame(parent, bg=self.palette["sheet"]))
            row.pack(fill="x", pady=(0, 7))
            for question in suggestions:
                self._button(row, question, lambda q=question: self._ask_question(q), quiet=True, chip=True).pack(
                    side="top" if self.text_scale > 1 else "left", padx=2, anchor="w")
        edge = tk.Canvas(parent, bg=parent["bg"], bd=0, highlightthickness=0)
        edge.pack(fill="x")
        box = tk.Frame(edge, bg=self.palette["sheet"] if enabled else self.palette["sheet-sunken"])
        box.pack(fill="x", padx=10, pady=9)

        def outline(event):
            edge.delete("border")
            _rounded(edge, 1, 1, event.width - 1, event.height - 1, 12, fill=box["bg"],
                     outline=self.palette["control-edge"], tags="border")
        edge.bind("<Configure>", outline)
        if not drawer:
            self._register("composer", box)
        input_class = ChatInput if is_ask and self.uses_library else tk.Entry
        self._last_placeholder = placeholder
        self._entry_placeholder = placeholder
        if not enabled and self.text_scale > 1:
            self._entry = None
            self._label(box, placeholder, size=14, role="ink-3", wrap=312).pack(
                side="left", fill="x", expand=True, padx=(0, 6))
        else:
            self._entry = self._register("composer-entry", input_class(
                box, width=1, highlightthickness=0, font=self._font(14), bg=box["bg"], fg=self.palette["ink-3"],
                insertbackground=self.palette["ink"], relief="flat", bd=0,
                disabledbackground=box["bg"], disabledforeground=self.palette["ink-3"],
            ))
            if isinstance(self._entry, ChatInput):
                self._entry.pack(fill="x", pady=(0, 6))
            else:
                self._entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
            self._entry.insert(0, placeholder)
            self._entry.configure(state="normal" if enabled else "disabled")
            self._entry.bind("<FocusIn>", self._edit_entry)
            self._entry.bind("<FocusOut>", self._restore_entry_placeholder)
            self._entry.bind("<KeyRelease>", self._composer_changed)
            def submit(_event):
                self._ask_entry(placeholder)
                return "break"
            if not isinstance(self._entry, ChatInput):
                self._entry.bind("<Return>", submit)
        if isinstance(self._entry, ChatInput):
            controls = tk.Frame(box, bg=box["bg"])
            controls.pack(anchor="e")
        else:
            controls = box
        if is_ask:
            eye = vars(self.session).get("desktop_eye")
            if eye and eye.available and not hands_free:
                self._register("desktop-eye", self._button(
                    controls, "Display", eye.open, chip=True, icon=glyphs.eye,
                )).pack(side="left", padx=2)
            if controller and (hands_free or not controller.enabled):
                self._register("hands-free", self._button(
                    controls, "End hands-free" if hands_free else "Hands-free",
                    self.window.toggle_hands_free, chip=True,
                )).pack(side="left", padx=2)
            if live is not None and not hands_free:
                self._live_switch(controls, live)
            if live is None or not live.enabled:
                self._register("composer-mic", AskMic(controls, self, enabled and not (self.uses_library and self.window.capture_finishing))).pack(side="left", padx=2)
        else:
            mic = self._button(box, "", lambda: None, quiet=True, enabled=enabled, icon=glyphs.mic)
            if enabled:
                mic.bind("<ButtonPress-1>", self._start_mic)
                mic.bind("<ButtonRelease-1>", self._stop_mic)
                mic.bind("<KeyPress-space>", self._start_mic)
                mic.bind("<KeyRelease-space>", self._stop_mic)
            mic.pack(side="left", padx=2)
        if isinstance(self._entry, ChatInput):
            self._register("composer-send", self._button(
                controls, "Send", lambda: self._ask_entry(placeholder), primary=True,
                enabled=enabled and not self.window.capture_mode)).pack(side="left")
        else:
            self._button(box, "", lambda: self._ask_entry(placeholder), enabled=enabled, icon=_arrow).pack(side="left")

    def _answer_style_menu(self, button):
        menu = tk.Menu(button, tearoff=False)
        menu.add_command(label="Answer styles", state="disabled")
        for row in self.window.answer_style_rows():
            menu.add_command(label=("✓ " if row.current else "") + row.label,
                             command=lambda key=row.key: self.window.choose_answer_style(key))
        try:
            menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
        finally:
            menu.destroy()

    def _show_perspectives(self, parent):
        panel = self._register("perspective-list", tk.Frame(
            parent, bg=self.palette["raised"], padx=5, pady=5,
            highlightthickness=1, highlightbackground=self.palette["line-strong"],
        ))
        panel.pack(fill="x", pady=(0, 7))
        self._label(panel, "Perspectives", size=12, role="ink-3").pack(anchor="w", padx=5)
        for row in self.window.perspective_rows():
            line = tk.Frame(panel, bg=self.palette["selected"] if row.current else self.palette["raised"])
            line.pack(fill="x", pady=2)
            check = self._register("perspective-current", self._label(line, "✓" if row.current else "", size=11)) \
                if row.current else self._label(line, "", size=11)
            check.pack(side="left", padx=4)
            self._register(f"perspective-{row.key}", self._button(
                line, row.label, lambda key=row.key: self._perspective_selected(key), quiet=True,
            )).pack(side="left")
            self._label(line, row.description, size=12, role="ink-3").pack(side="right", padx=5)

    def _perspective_selected(self, key):
        if self.window.perspective_repeat:
            self.window.again_as(key)
        else:
            self.window.choose_perspective(key)

    def capture_input(self):
        """The transient Refine editor or the current Ask composer, regardless of focus."""
        if self.window.capture_mode == "notes":
            field = self.widget("capture-input")
            return field.get("1.0", "end-1c") if field is not None else self._note_capture
        if self.window.in_home and getattr(self, "_in_home_dirty", False):
            return self._ask_capture
        return self._composer_snapshot()[0]

    def set_capture_input(self, value):
        # Update in place: rebuilding the window here would interrupt a mic
        # press, move focus, and reset the writer's selection.
        if self.window.capture_mode == "notes":
            self._note_capture = value
            field = self.widget("capture-input")
            if field is not None:
                field.replace("1.0", "end-1c", value)
                field.mark_set("insert", "end-1c")
                field.see("end")
            return
        self.window.composer_text = value
        self._ask_capture = value
        if self._entry is not None and self._entry.winfo_exists():
            self._edit_entry()
            self._entry.delete(0, "end")
            self._entry.insert(0, value)
            self._entry.icursor("end")
            if not isinstance(self._entry, ChatInput):
                self._entry.xview_moveto(1)

    def insert_dictation(self, text):
        """Insert only in the focused field without synthesizing a global paste."""
        target = self.tk.focus_get()
        if target is None or target not in (self._editor, self._entry):
            return False
        if not target.winfo_viewable() or str(target.cget("state")) != "normal":
            return False
        if target is self._editor:
            if target.tag_ranges("sel"):
                target.delete("sel.first", "sel.last")
            previous = target.get("insert-1c", "insert")
            if previous and not previous.isspace() and text[:1].isalnum():
                text = " " + text
            target.insert("insert", text)
            target.see("insert")
            # Save the whole current buffer, including edits whose debounce
            # has not fired yet. A later key belongs to a new typed version.
            self._flush_editor(dictated=True)
            return True
        if target is self._entry:
            self._edit_entry()
            if target.selection_present():
                target.delete("sel.first", "sel.last")
            previous = (target.get("1.0", "insert") if isinstance(target, ChatInput)
                        else target.get()[:target.index("insert")])
            if previous and not previous[-1].isspace() and text[:1].isalnum():
                text = " " + text
            target.insert("insert", text)
            self._composer_changed()
            return True
        return False

    def _edit_entry(self, _event=None):
        if self._entry is None or not self._entry_placeholder:
            return
        self._entry_placeholder = ""
        self._entry.delete(0, "end")
        self._entry.configure(fg=self.palette["ink"])

    def _restore_entry_placeholder(self, _event=None):
        if self._entry is None or self._entry.get().strip():
            return
        self._entry_placeholder = self._last_placeholder or "Ask a follow-up"
        self._entry.delete(0, "end")
        self._entry.insert(0, self._entry_placeholder)
        self._entry.configure(fg=self.palette["ink-3"])

    def _composer_changed(self, _event=None):
        if self._entry is None or self._entry_placeholder:
            return
        text = self._entry.get()
        if (text == "/") != self.window.perspectives_open:
            self.window.update_composer(text)
        else:
            self.window.composer_text = text

    def _start_mic(self, _event=None):
        if self.window.current is not None and self.window.current.kind == "note":
            self.window.start_dictation()
        else:
            self.window.start_conversation_dictation()

    def _stop_mic(self, _event=None):
        if self.window.current is not None and self.window.current.kind == "note":
            self.window.stop_dictation()
        else:
            self.window.stop_conversation_dictation()

    def _capture_warning(self):
        warning = "Finish recording first"
        status = self.widget("capture-status")
        if status is not None:
            status.configure(text="●   " + warning)
        return warning

    def _ask_question(self, question):
        if self.window.capture_mode:
            return self._capture_warning()
        if isinstance(self._entry, ChatInput):
            draft = self.capture_input()
            self.set_capture_input(draft + (" " if draft and not draft[-1].isspace() else "") + question)
            self._entry.focus_set()
            return ""
        if self.window.current is None:
            self.window.open_conversation()
        self.window.composer_text = ""
        return self.window.ask(question)

    def _ask_entry(self, placeholder):
        if self._entry is None or self._entry_placeholder:
            return ""
        question = self._entry.get().strip()
        if not question or question == "/":
            return ""
        if self.window.capture_mode:
            return self._capture_warning()
        if self.window.current is None:
            self.window.open_conversation()
        if getattr(self.window.ask_live, "hands_free", False):
            return "" if self.window.ask_live.send_now() else "Wait for Flow"
        if self.window.current.kind == "note":
            why = self.window.ask_about_note(question)
        else:
            why = self.window.ask(question)
        self.window.composer_text = "" if not why else question
        if not why and self._entry.winfo_exists():
            self._entry.delete(0, "end")
        return why

    def _edited(self, event=None):
        if not self.tk.winfo_exists() or self._editor is None or not self._editor.edit_modified():
            return
        now = time.monotonic()
        if event is not None and getattr(event, "type", None) == tk.EventType.KeyRelease:
            if now - self._edited_at < 0.02:
                return
        self._edited_at = now
        saved = self.widget("note-saved")
        if saved is not None and saved.cget("text") != "Saving…":
            saved.configure(text="Saving…")
        if self._save_after is not None:
            try:
                self.tk.after_cancel(self._save_after)
            except tk.TclError:
                pass
        self._save_after = self.tk.after(500, self._flush_editor)

    def _flush_editor(self, _event=None, *, dictated=False):
        if self._save_after is not None:
            try:
                self.tk.after_cancel(self._save_after)
            except tk.TclError:
                pass
            self._save_after = None
        if not self.tk.winfo_exists():
            return
        if self._editor is None or not self._editor.winfo_exists() or not self._editor.edit_modified():
            return
        note_tools_tk.decorate(self._editor)
        text = self.note_markdown()
        # Recreating the editor on each autosave or dictation destroys selection
        # and native undo history. Only update the changing metadata in place.
        self._saving_editor = True
        try:
            note = self.window.dictate_note(text) if dictated else self.window.type_note(text)
        except (OSError, ValueError) as exc:
            if hasattr(self, "widgets") and self.widget("note-saved") is not None:
                self.widget("note-saved").configure(text="Save failed")
            self.window.notice = f"Could not save note: {exc}"
            if hasattr(self, "notice_bar"):
                self._draw_notice_bar()
            return
        finally:
            self._saving_editor = False
        self._editor.edit_modified(False)
        if hasattr(self, "widgets") and self.widget("note-saved") is not None:
            self.widget("note-saved").configure(text="✓  Saved")
            count = note_tools_tk.words(text)
            self.widget("note-words").configure(text=f"{count} word" if count == 1 else f"{count} words")
            versions_list = getattr(note, "versions", ())
            if versions_list and isinstance(getattr(versions_list[-1], "at", None), (int, float)):
                latest = versions_list[-1]
                self.widget("note-title").configure(text=latest.label)
                versions = self.widget("note-versions")
                arrow = " ▴" if self.widget("note-rail") is not None else " ▾"
                versions.itemconfigure(versions.caption, text="↶  " + self._stamp(latest.at) + arrow)
        if getattr(self, "library", None) and self.window.sidebar_visible and not getattr(self, "_refreshing", False):
            self.library.refresh()

    @staticmethod
    def _serialize_inline_spans(line, spans):
        if not spans:
            return line
        links = [sp for sp in spans if sp[4] == "link"]
        if links:
            adjusted = []
            for s, e, p, suf, kind in spans:
                if kind == "link":
                    adjusted.append((s, e, p, suf, kind))
                    continue
                pieces = [(s, e)]
                for ls, le, _lp, _lsuf, _lk in links:
                    next_pieces = []
                    for ps, pe in pieces:
                        if ps < ls < pe < le:
                            next_pieces.extend(((ps, ls), (ls, pe)))
                        elif ls < ps < le < pe:
                            next_pieces.extend(((ps, le), (le, pe)))
                        else:
                            next_pieces.append((ps, pe))
                    pieces = next_pieces
                for ps, pe in pieces:
                    if ps < pe:
                        adjusted.append((ps, pe, p, suf, kind))
            spans = adjusted
        rank = {"link": 0, "bold": 1, "underline": 2, "italic": 3, "code": 4}
        pts = sorted({0, len(line), *(s for s, _e, *_ in spans), *(e for _s, e, *_ in spans)})
        out = []
        stack = []
        for idx in range(len(pts) - 1):
            seg_s, seg_e = pts[idx], pts[idx + 1]
            if seg_s >= seg_e:
                continue
            desired = sorted(
                (sp for sp in spans if sp[0] <= seg_s and sp[1] >= seg_e),
                key=lambda sp: (-sp[1], rank.get(sp[4], 9), sp[0]),
            )
            desired_set = set(desired)
            keep = len(stack)
            for k, open_sp in enumerate(stack):
                if open_sp not in desired_set:
                    keep = k
                    break
            for open_sp in reversed(stack[keep:]):
                out.append(open_sp[3])
            stack = stack[:keep]
            for sp in desired:
                if sp not in stack:
                    out.append(sp[2])
                    stack.append(sp)
            out.append(line[seg_s:seg_e])
        for open_sp in reversed(stack):
            out.append(open_sp[3])
        return "".join(out)

    def _scan_inline_spans(self, editor, last):
        per_line = {n: [] for n in range(1, last + 1)}
        present = set(editor.tag_names())
        specs = [("bold", "**", "**", "bold"), ("code", "`", "`", "code"),
                 ("italic", "*", "*", "italic"), ("underline", "<u>", "</u>", "underline")]
        for tag, url in getattr(editor, "_flow_links", {}).items():
            specs.append((tag, "[", f"]({url})", "link"))
        for tag, prefix, suffix, kind in specs:
            if tag not in present:
                continue
            ranges = editor.tag_ranges(tag)
            for i in range(0, len(ranges), 2):
                sl, sc = map(int, str(ranges[i]).split("."))
                el, ec = map(int, str(ranges[i + 1]).split("."))
                for num in range(max(1, sl), min(last, el) + 1):
                    line_len = int(editor.index(f"{num}.end").split(".")[1])
                    s_col = sc if num == sl else 0
                    e_col = ec if num == el else line_len
                    s_col = max(0, min(s_col, line_len))
                    e_col = max(0, min(e_col, line_len))
                    if s_col < e_col:
                        per_line[num].append((s_col, e_col, prefix, suffix, kind))
        return per_line

    def note_markdown(self):
        editor = self._editor
        if editor is None:
            return ""
        last = int(editor.index("end-1c").split(".")[0])
        line_spans = self._scan_inline_spans(editor, last)
        output = []
        in_code = False
        code_lang = ""
        for number in range(1, last + 1):
            line = editor.get(f"{number}.0", f"{number}.end")
            tags = set(editor.tag_names(f"{number}.0"))
            if "code-block" in tags and editor.tag_nextrange("code-block", f"{number}.0", f"{number}.end + 1 char"):
                start, end = editor.tag_nextrange("code-block", f"{number}.0", f"{number}.end + 1 char")
                whole = editor.compare(start, "==", f"{number}.0") and (
                    editor.compare(end, "==", f"{number}.end")
                    or editor.compare(end, "==", f"{number}.end + 1 char")
                )
            else:
                whole = False
            if whole:
                lang = next((t[10:] for t in tags if t.startswith("code-lang-")), "")
                if not in_code:
                    output.append(f"```{lang}")
                    in_code = True
                    code_lang = lang
                elif lang != code_lang:
                    output.append("```")
                    output.append(f"```{lang}")
                    code_lang = lang
                output.append(line)
                continue
            if in_code:
                output.append("```")
                in_code = False
                code_lang = ""
            inline_text = self._serialize_inline_spans(line, line_spans.get(number, ()))
            if "heading" in tags:
                level = next((int(t[8:]) for t in tags if t.startswith("heading-") and t[8:].isdigit()), 1)
                output.append("#" * level + " " + inline_text)
            elif "list" in tags or line.startswith(("☑ ", "☐ ", "• ")):
                output.append(note_tools_tk.markdown_item(inline_text))
            elif not line:
                output.append("")
            else:
                output.append(inline_text)
        if in_code:
            output.append("```")
        return "\n".join(output).rstrip("\n")

    def _inline_markdown(self, editor, number, line):
        spans = []
        present = set(editor.tag_names())
        specs = [("bold", "**", "**", "bold"), ("code", "`", "`", "code"),
                 ("italic", "*", "*", "italic"), ("underline", "<u>", "</u>", "underline")]
        for tag, url in getattr(editor, "_flow_links", {}).items():
            specs.append((tag, "[", f"]({url})", "link"))
        for tag, prefix, suffix, kind in specs:
            if tag not in present:
                continue
            ranges = editor.tag_ranges(tag)
            for i in range(0, len(ranges), 2):
                sl, sc = map(int, str(ranges[i]).split("."))
                el, ec = map(int, str(ranges[i + 1]).split("."))
                if sl <= number <= el:
                    s_col = sc if number == sl else 0
                    e_col = ec if number == el else len(line)
                    s_col = max(0, min(s_col, len(line)))
                    e_col = max(0, min(e_col, len(line)))
                    if s_col < e_col:
                        spans.append((s_col, e_col, prefix, suffix, kind))
        return self._serialize_inline_spans(line, spans)

    def _copy(self, text):
        err = _copy_to_clipboard(self.tk, text)
        self.window.notice = err or "Copied"

    def _choose_agent(self):
        home = getattr(self.session, "home", None)
        if home is None:
            return "Flow Home is not available"
        return home.open("settings", section="agent")

    def _provider(self):
        from .agents import conversation_cli
        cli = conversation_cli(self.session)
        name = getattr(cli, "name", None) or getattr(self.session, "provider", "") or "Flow"
        return {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity",
                "kiro-cli": "Kiro CLI", "kimi": "Kimi Code"}.get(name, name)

    def _stamp(self, at):
        return time.strftime("%H:%M", time.localtime(at)) if at else ""

    def _current_perspective_label(self):
        current = next((row for row in self.window.perspective_rows() if row.current), None)
        return current.label if current is not None else "Plain"

    def transcript_text(self):
        return "\n".join(getattr(self.transcript, "plain", []))
