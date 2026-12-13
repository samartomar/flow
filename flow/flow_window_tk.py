"""Drawn Tk components for the core-process Flow window."""

from __future__ import annotations

import os
import re
import sys
import time
import tkinter as tk

from . import glyphs
from .flow_window import FlowTab, STRIP_H, WINDOW_H, WINDOW_W, render_answer
from .history import ANSWERED, ASKED
from .ui import (
    _allow_activate,
    _bare_window,
    _no_activate,
    _pointer_monitor,
    mac_allow_activation,
    mac_panel,
)


def _rounded(canvas, x1, y1, x2, y2, radius, **kwargs):
    points = [
        x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=16, **kwargs)


def _chevron(canvas, x, y, colour, down=False):
    direction = 1 if down else -1
    canvas.create_line(x - 4, y + 2 * direction, x, y - 2 * direction,
                       x + 4, y + 2 * direction, fill=colour, width=1.4,
                       capstyle=tk.ROUND, joinstyle=tk.ROUND)


class ChromeAction:
    def __init__(self, command):
        self.command = command

    def invoke(self):
        return self.command()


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
        c.create_rectangle(0, STRIP_H - 1, WINDOW_W, STRIP_H,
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
        right = WINDOW_W - 8
        self._action("restore-window" if w.minimised else "minimise-window",
                     right - 28, w.minimise, chevron=w.minimised)
        right -= 34
        self._action("new-note", right - 28, owner._new_note, plus=True)
        right -= 34
        if w.windows:
            for name, symbol, command in (
                ("windows-close", "✕", owner._close),
                ("windows-max", "▢", owner._windows_max),
                ("windows-min", "—", owner._windows_min),
            ):
                right -= 42
                action = ChromeAction(command)
                owner._register(name, action)
                tag = f"chrome-{name}"
                c.create_rectangle(right, 4, right + 42, 40, fill=p["canvas"],
                                   outline="", tags=(tag,))
                c.create_text(right + 21, 22, text=symbol, fill=p["ink-2"],
                              font=owner._font(12), tags=(tag,))
                c.tag_bind(tag, "<Button-1>", lambda _e, a=action: a.invoke())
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
            title = tab.title
            while title and c.tk.call("font", "measure", owner._font(12), title) > width - 42:
                title = title[:-2]
            if title != tab.title:
                title = title.rstrip() + "…"
            item = c.create_text(x + 28, 23, text=title, anchor="w", fill=colour,
                                 font=owner._font(12, selected), tags=(f"tab-{index}",))
            c.tag_bind(item, "<Button-1>", lambda _e, i=index: owner._select_tab(i))

    def _light(self, index):
        if index == 0:
            self.owner._close()
        elif index == 1:
            self.owner.window.minimise()

    def _action(self, name, x, command, *, chevron=None, plus=False):
        owner, c = self.owner, self.canvas
        action = ChromeAction(lambda: (owner.window.activate(), command()))
        owner._register(name, action)
        tag = f"chrome-{name}"
        c.create_rectangle(x, 8, x + 28, 38, fill=owner.palette["canvas"],
                           outline="", tags=(tag,))
        if plus:
            glyphs.new(c, x + 7, 15, owner.palette["ink-2"], size=14, tags=(tag,))
        else:
            _chevron(c, x + 14, 23, owner.palette["ink-2"], down=bool(chevron))
            for item in c.find_overlapping(x + 8, 17, x + 20, 29):
                c.itemconfigure(item, tags=(tag,))
        c.tag_bind(tag, "<Button-1>", lambda _e, a=action: a.invoke())


class ConversationTranscript:
    def __init__(self, parent, palette, owner=None):
        self.palette = palette
        self.owner = owner
        self.frame = tk.Frame(parent, bg=palette["sheet"])
        self.canvas = tk.Canvas(
            self.frame, bg=palette["sheet"], highlightthickness=0, bd=0,
            yscrollcommand=None,
        )
        scrollbar = tk.Scrollbar(self.frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.inner = tk.Frame(self.canvas, bg=palette["sheet"])
        self.window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.inner.bind("<Configure>", self._region)
        self.canvas.bind("<Configure>", self._width)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)
        self.plain = []

    def _region(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _width(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)

    def _bind_wheel(self, _event=None):
        self.canvas.bind_all("<MouseWheel>", self._wheel)
        self.canvas.bind_all("<Button-4>", self._wheel)
        self.canvas.bind_all("<Button-5>", self._wheel)

    def _unbind_wheel(self, _event=None):
        self.canvas.unbind_all("<MouseWheel>")
        self.canvas.unbind_all("<Button-4>")
        self.canvas.unbind_all("<Button-5>")

    def _wheel(self, event):
        delta = -1 if getattr(event, "num", None) == 4 or event.delta > 0 else 1
        self.canvas.yview_scroll(delta, "units")

    def _answer_text(self, markdown, streaming=False):
        text = self.owner._text(self.inner, disabled=True, size=13)
        text.pack(fill="x", padx=(0, 8), pady=(0, 10))
        text.configure(state="normal")
        render_answer(text, markdown, clear=False, palette=self.palette)
        if streaming:
            text.insert("end", "▏", ("stream-cursor",))
            text.tag_config("stream-cursor", foreground=self.palette["ink"])
        text.configure(state="disabled")
        self.plain.append(text.get("1.0", "end-1c"))
        self.frame.update_idletasks()
        lines = text.count("1.0", "end", "displaylines")
        text.configure(height=max(1, lines[0] if lines else 1))

    def render(self, window):
        for child in self.inner.winfo_children():
            child.destroy()
        self.plain = []
        entries = list(window.current_exchanges)
        if window.streaming:
            entries.append({"kind": ANSWERED, "text": window.streaming, "streaming": True})
        for entry in entries:
            kind = entry.get("kind")
            if kind == ASKED:
                bubble = tk.Frame(self.inner, bg=self.palette["sheet-sunken"], padx=10, pady=7)
                bubble.pack(anchor="e", padx=(62, 0), pady=(0, 14))
                stamp = self.owner._stamp(entry.get("at"))
                self.owner._label(bubble, "You said" + (f" · {stamp}" if stamp else ""),
                                  size=10, role="ink-3").pack(anchor="e")
                text = entry.get("text", "")
                self.owner._label(bubble, text, size=13, wrap=310).pack(anchor="e")
                self.plain.append(text)
            elif kind == ANSWERED:
                streaming = bool(entry.get("streaming"))
                meta = tk.Frame(self.inner, bg=self.palette["sheet"], height=28)
                meta.pack(fill="x", pady=(0, 2))
                meta.pack_propagate(False)
                provider = self.owner._provider()
                stamp = "answering" if streaming else self.owner._stamp(entry.get("at"))
                self.owner._label(meta, provider + (f" · {stamp}" if stamp else ""),
                                  size=10, role="ink-3").pack(side="left")
                if streaming:
                    self.owner._register("stop-streaming", self.owner._button(
                        meta, "■  Stop", window.stop_streaming, quiet=True,
                    ))
                    self.owner.widgets["stop-streaming"].pack(side="right")
                self.owner._register("answer-meta", meta)
                self._answer_text(entry.get("text", ""), streaming)
        self._region()
        self.canvas.yview_moveto(1.0)


class TkFlowWindow:
    def __init__(self, window, root):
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
        self._save_after = None
        self._entry = None
        self._focus_after = None
        self._tick_after = None
        self._placed = False
        self._refreshing = False
        self._entry_placeholder = ""
        self._last_placeholder = ""
        self.chrome = WindowChrome(self)
        self.header = self.chrome.canvas
        self.content = tk.Frame(self.tk, bg=self.palette["sheet"])
        self.head = tk.Frame(self.content, bg=self.palette["sheet"])
        self.head.pack(fill="x", padx=16, pady=(12, 10))
        self.body = tk.Frame(self.content, bg=self.palette["sheet"])
        self.body.pack(fill="both", expand=True, padx=16)
        self.composer = tk.Frame(self.content, bg=self.palette["sheet"])
        self.composer.pack(fill="x", padx=12, pady=(10, 12))
        self.tk.bind("<Destroy>", self._destroyed)
        self._tick_after = self.tk.after(50, self._tick)

    def _palette(self):
        return self.window.palette

    def _font(self, size, bold=False, mono=False):
        return ("IBM Plex Mono" if mono else "IBM Plex Sans",
                max(1, int(round(size * getattr(self, "text_scale", 1.0)))), "bold" if bold else "normal")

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
        for frame in (self.content, self.head, self.body, self.composer):
            frame.configure(bg=palette["sheet"])
        return True

    def _destroyed(self, event):
        if event.widget is not self.tk:
            return
        for name in ("_tick_after", "_save_after", "_focus_after"):
            callback = getattr(self, name)
            if callback is not None:
                try:
                    self.tk.after_cancel(callback)
                except tk.TclError:
                    pass
                setattr(self, name, None)

    def _tick(self):
        self._tick_after = None
        if not self.tk.winfo_exists():
            return
        self.window.pump_events()
        if self._sync_palette():
            self.refresh()
        self._tick_after = self.tk.after(50, self._tick)

    def hide(self):
        self._flush_editor()
        self.window.visible = False
        self.window.activated = False
        self.window.minimised = False
        self.tk.withdraw()

    def activate(self):
        if sys.platform == "win32":
            _allow_activate(self.tk)
            self.no_activate = False
        elif sys.platform == "darwin":
            mac_allow_activation(self.tk)
            self.mac_panel = False
        target = self._editor or self._entry or self.tk
        if self._focus_after is not None:
            try:
                self.tk.after_cancel(self._focus_after)
            except tk.TclError:
                pass
        self._focus_after = self.tk.after(20, self._take_focus, target)
        self.refresh()

    def _take_focus(self, target):
        self._focus_after = None
        try:
            self.tk.lift()
            target.focus_force()
        except tk.TclError:
            pass

    def _clicked(self, _event=None):
        self.window.activate()

    def _activate_children(self, widget):
        widget.bind("<ButtonPress-1>", self._clicked, add="+")
        for child in widget.winfo_children():
            self._activate_children(child)

    def _close(self):
        self._flush_editor()
        self.window.close()

    def _new_note(self):
        self._flush_editor()
        self.window.new_note()

    def _select_tab(self, index):
        if index < len(self.window.tabs):
            self._flush_editor()
            self.window.select_tab(self.window.tabs[index])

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

    def refresh(self):
        if self._refreshing or not self.tk.winfo_exists():
            return
        self._refreshing = True
        try:
            self._sync_palette()
            self._place()
            height = STRIP_H if self.window.minimised else WINDOW_H
            x, y = self._spot
            self.tk.geometry(f"{WINDOW_W}x{height}+{x}+{y}")
            if not self.window.visible:
                self.tk.withdraw()
                self.chrome.draw()
                return
            if not self.window.activated:
                if sys.platform == "win32" and not self.no_activate:
                    self.no_activate = _no_activate(self.tk)
                elif sys.platform == "darwin" and not self.mac_panel:
                    self.mac_panel = mac_panel(self.tk, size=(WINDOW_W, height))
            self.tk.deiconify()
            self.tk.attributes("-topmost", True)
            if self.window.minimised:
                self.content.pack_forget()
                self.widgets.clear()
                self.chrome.draw()
                return
            composer_text, composer_focus = self._composer_snapshot()
            self._flush_editor()
            if not self.content.winfo_ismapped():
                self.content.pack(fill="both", expand=True)
            for frame in (self.head, self.body, self.composer):
                for child in frame.winfo_children():
                    child.destroy()
            for overlay in self.tk.winfo_children():
                if isinstance(overlay, tk.Frame) and getattr(overlay, "_flow_overlay", False):
                    overlay.destroy()
            self.widgets.clear()
            self._editor = None
            self._entry = None
            current = self.window.current
            if current is None:
                self._show_empty()
            elif current.kind == "note":
                self._show_note(current)
            else:
                self._show_conversation(current)
            self.chrome.draw()
            self._activate_children(self.content)
            if self._entry is not None and composer_text:
                self._entry_placeholder = ""
                self._entry.delete(0, "end")
                self._entry.insert(0, composer_text)
                self._entry.configure(fg=self.palette["ink"])
            if composer_focus and self.window.activated and self._entry is not None:
                self._entry.focus_set()
                self._entry.icursor("end")
        finally:
            self._refreshing = False

    def _place(self):
        if self._placed:
            return
        _full, work = _pointer_monitor(
            self.tk.winfo_screenwidth(), self.tk.winfo_screenheight(), self.tk)
        right, top = work[2], work[1]
        self._spot = (max(work[0] + 20, right - WINDOW_W - 40), top + 40)
        self._placed = True

    def _label(self, parent, text, *, size=13, role="ink", bold=False, wrap=0):
        return tk.Label(
            parent, text=text, font=self._font(size, bold), fg=self.palette[role],
            bg=parent["bg"], anchor="w", justify="left", wraplength=wrap,
        )

    def _button(self, parent, text, command, *, primary=False, quiet=False, enabled=True):
        primary = primary and self.window.activated
        bg = self.palette["primary"] if primary else parent["bg"]
        fg = self.palette["on-primary"] if primary else self.palette["ink-2" if quiet else "ink"]
        button = tk.Button(
            parent, text=text, command=command, font=self._font(11, primary),
            bg=bg, fg=fg, activebackground=self.palette["primary-hover" if primary else "hover"],
            activeforeground=fg, disabledforeground=self.palette["ink-disabled"],
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground=self.palette["control-edge"], padx=8 if not quiet else 4,
            pady=4, cursor="hand2", takefocus=True, state="normal" if enabled else "disabled",
        )
        return button

    def _text(self, parent, *, disabled=False, dark=False, size=13):
        bg = self.palette["preview-bg"] if dark else self.palette["sheet"]
        fg = self.palette["preview-ink"] if dark else self.palette["ink"]
        text = tk.Text(
            parent, wrap="word", undo=not disabled, font=self._font(size),
            bg=bg, fg=fg, insertbackground=fg, relief="flat", bd=0,
            highlightthickness=0, padx=8, pady=8, width=52,
        )
        if disabled:
            text.configure(state="disabled")
        return text

    def _show_empty(self):
        for child in (self.head,):
            child.pack_forget()
        empty = tk.Frame(self.body, bg=self.palette["sheet"], padx=4, pady=12)
        empty.pack(fill="both", expand=True)
        self._label(empty, "Nothing open", size=17, bold=True).pack(anchor="w", pady=(0, 10))
        self._label(empty, "Hold the Ask keys ⌃⌥⌘ to ask a question, or start a note.",
                    role="ink-2", wrap=WINDOW_W - 64).pack(anchor="w", pady=(0, 14))
        self._button(empty, "+  New note", self.window.new_note, primary=True).pack(anchor="w")
        recent = self.window.recent_items()
        if recent:
            self._label(empty, "Recent", size=10, role="ink-3").pack(anchor="w", pady=(18, 4))
        for kind, item, title in reversed(recent):
            row = tk.Frame(empty, bg=self.palette["sheet"])
            row.pack(fill="x", pady=3)
            icon = "?" if kind == "conversations" else "▤"
            self._label(row, icon, role="ask-mark" if kind == "conversations" else "refine-mark").pack(side="left")
            button = self._button(row, title, lambda k=kind, i=item: self.window.open(k, i), quiet=True)
            button.pack(side="left", fill="x", expand=True, padx=5)
            self._label(row, self._recent_when(kind, item), size=10, role="ink-3").pack(side="right")
        self._make_composer("Ask anything")

    def _recent_when(self, kind, item):
        if kind == "notes":
            try:
                return time.strftime("%H:%M", time.localtime(self.window.notes.get(item).versions[-1].at))
            except (OSError, KeyError):
                return ""
        conversations = self.window.conversations.list() if self.window.conversations else []
        found = next((row for row in conversations if row.get("conv") == item), None)
        if not found:
            return ""
        then = time.localtime(found.get("last", 0))
        return "Yesterday" if time.localtime().tm_yday - then.tm_yday == 1 else time.strftime("%d %b", then)

    def _show_note(self, tab: FlowTab):
        self.head.pack(fill="x", padx=16, pady=(12, 10))
        heading = tk.Frame(self.head, bg=self.palette["sheet"])
        heading.pack(fill="x")
        titles = tk.Frame(heading, bg=self.palette["sheet"])
        titles.pack(side="left", fill="x", expand=True)
        self._register("note-title", self._label(titles, tab.title, size=15, bold=True)).pack(anchor="w")
        subtitle = tab.subtitle or (f"Sends to {tab.target_app}" if tab.target_app else "Choose where it lands")
        self._label(titles, subtitle, size=10, role="ink-3").pack(anchor="w")
        if tab.subtitle:
            self._button(heading, "Refine ▾", self.window.refine_current_note).pack(side="right", padx=4)
        send = self.window.send_note if self.window.previewing else self.window.preview_send
        self._button(heading, "→  Send", send, primary=True).pack(side="right", padx=(8, 0))
        if not tab.subtitle:
            tools = tk.Frame(self.body, bg=self.palette["sheet"])
            tools.pack(fill="x", pady=(0, 8))
            current = self.window.version_rows()[0]
            self._button(tools, f"↶  {current.label}, {current.time}  ▾",
                         self.window.show_versions, quiet=True).pack(side="left")
            self._button(tools, "Refine ▾", self.window.refine_current_note,
                         quiet=True).pack(side="right")
        if self.window.previewing:
            app = tab.target_app or "the target window"
            self._label(self.body, f"Preview: lands in {app} exactly like this",
                        size=10, role="ink-3").pack(anchor="w")
            preview = self._register("send-preview", self._text(self.body, disabled=True, dark=True, size=12))
            preview.pack(fill="both", expand=True, pady=8)
            preview.configure(font=self._font(12, mono=True), state="normal")
            preview.insert("1.0", self.window.current_note.text)
            preview.configure(state="disabled")
            self._register("back-to-editing", self._button(
                self.body, "↶  Back to editing", self.window.back_to_editing, quiet=True,
            )).pack(anchor="w")
        else:
            self._editor = self._register("note-editor", self._text(self.body, size=15))
            self._editor.pack(fill="both", expand=True)
            self._editor.configure(state="normal")
            render_answer(self._editor, self.window.current_note.text, palette=self.palette)
            self._editor.edit_modified(False)
            self._editor.bind("<KeyRelease>", self._edited)
            self._editor.bind("<FocusOut>", self._flush_editor)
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
        lens = self._current_lens_label()
        self._label(heading, f"Ask about this note · {lens}", size=12, bold=True).pack(side="left")
        self._register("drawer-close", self._button(
            heading, "✕", self.window.close_ask_drawer, quiet=True,
        )).pack(side="right")
        answer = self.window.drawer_answer
        if answer:
            card = tk.Frame(drawer, bg=self.palette["sheet"], padx=8, pady=8,
                            highlightthickness=1, highlightbackground=self.palette["line"])
            card.pack(fill="x", pady=8)
            text = self._text(card, disabled=True, size=12)
            text.pack(fill="x")
            text.configure(state="normal", height=3)
            render_answer(text, answer, palette=self.palette)
            text.configure(state="disabled")
            actions = tk.Frame(card, bg=self.palette["sheet"])
            actions.pack(fill="x", pady=(6, 0))
            self._register("drawer-add", self._button(
                actions, "+  Add to note", self.window.add_drawer_answer_to_note,
            )).pack(side="left", padx=(0, 4))
            self._register("drawer-copy", self._button(
                actions, "Copy", lambda: self._copy(answer),
            )).pack(side="left")
        self._make_composer("Ask about this note", parent=drawer, drawer=True)

    def _show_versions(self):
        pop = self._register("versions-popover", tk.Frame(
            self.tk, bg=self.palette["raised"], padx=6, pady=6,
            highlightthickness=1, highlightbackground=self.palette["line-strong"],
        ))
        pop._flow_overlay = True
        pop.place(x=12, y=136, width=336)
        for row in self.window.version_rows():
            frame = tk.Frame(pop, bg=self.palette["selected"] if row.current else self.palette["raised"])
            frame.pack(fill="x", pady=1)
            self._label(frame, row.time, size=10, role="ink-3").pack(side="left", padx=4)
            text = tk.Frame(frame, bg=frame["bg"])
            text.pack(side="left", fill="x", expand=True, padx=4)
            self._label(text, row.label, size=11, bold=row.current).pack(anchor="w")
            self._label(text, row.snippet, size=9, role="ink-2", wrap=170).pack(anchor="w")
            if row.current:
                self._register("version-current", self._label(frame, "✓ Current", size=10, role="ink-2")).pack(side="right")
            else:
                self._button(frame, "Choose", lambda i=row.id: self.window.select_version(i), quiet=True).pack(side="right")
        self._register("version-restore", self._button(
            pop, self.window.restore_label, self.window.restore_selected_version, enabled=bool(self.window.selected_version),
        )).pack(anchor="e", pady=(6, 0))

    def _show_conversation(self, tab: FlowTab):
        self.head.pack(fill="x", padx=16, pady=(12, 10))
        heading = tk.Frame(self.head, bg=self.palette["sheet"])
        heading.pack(fill="x")
        titles = tk.Frame(heading, bg=self.palette["sheet"])
        titles.pack(side="left", fill="x", expand=True)
        self._label(titles, tab.title, size=15, bold=True).pack(anchor="w")
        workspace = os.path.basename(getattr(self.session, "workspace", "") or "")
        detail = f"In {workspace}" if self.window.job_rows and workspace else f"About {workspace}" if workspace else "Ask"
        if self.window.can_ask:
            detail += f" · answers as {self._current_lens_label()}"
        self._label(titles, detail, size=10, role="ink-3").pack(anchor="w")
        if self.window.can_ask:
            self._button(heading, self._current_lens_label() + " ▾",
                         self.window.toggle_lens_choices, quiet=True).pack(side="right")
        self.transcript = ConversationTranscript(self.body, self.palette, self)
        self.transcript.frame.pack(fill="both", expand=True)
        self.transcript.render(self.window)
        if not self.window.can_ask:
            banner = tk.Frame(self.body, bg=self.palette["needs-you-tint"], padx=10, pady=10,
                              highlightthickness=1, highlightbackground=self.palette["needs-you-tint-line"])
            banner.pack(fill="x", pady=6)
            self._label(banner, "No agent to answer.", size=13, role="needs-you-text", bold=True).pack(anchor="w")
            self._label(banner, "The agent isn’t available on this computer.", size=11,
                        role="ink-2", wrap=WINDOW_W - 80).pack(anchor="w")
            self._register("choose-agent", self._button(
                banner, "Choose an agent", self._choose_agent, primary=True,
            )).pack(anchor="w", pady=(8, 0))
            self._make_composer("Ask again once an agent is chosen", enabled=False)
            return
        for job in self.window.job_rows:
            if getattr(job, "question", None) is not None:
                self._job_card(job)
        answer = self.window.current_answer
        if answer and not self.window.streaming:
            actions = tk.Frame(self.body, bg=self.palette["sheet"])
            actions.pack(fill="x", pady=(0, 6))
            labels = ("→  Use as prompt", "▤  To a note", "▱  Keep")
            for label, (name, action, primary) in zip(labels, self.window.answer_actions(answer)):
                key = {"Use as prompt": "use-as-prompt", "To a note": "to-a-note", "Keep": "keep"}[name]
                self._register(key, self._button(actions, label, action, primary=primary)).pack(side="left", padx=2)
            self._register("answer-more", self._button(
                actions, "⋯", self.window.toggle_more,
            )).pack(side="left", padx=2)
        self._make_composer("Ask a follow-up")

    def _job_card(self, job):
        view = self.window.job_view(job)
        card = tk.Frame(self.body, bg=self.palette["sheet"], padx=10, pady=10,
                        highlightthickness=1, highlightbackground=self.palette["line"])
        card.pack(fill="x", pady=6)
        self._label(card, view.title, size=12, bold=True).pack(anchor="w")
        files = self._register("job-files", tk.Frame(card, bg=self.palette["sheet"]))
        files.pack(fill="x", pady=5)
        for name in view.files:
            self._label(files, name, size=10, role="ink-2").pack(side="left", padx=3)
        detail = re.sub(r"`[^`\n]+`", "", view.detail).strip(" ;,.")
        self._label(card, detail, size=11, role="ink-2", wrap=WINDOW_W - 80).pack(anchor="w")
        if self.window.job_changes_open:
            self._register("job-changes", self._label(
                card, view.detail, size=11, role="ink-2", wrap=WINDOW_W - 80,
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

    def _make_composer(self, placeholder, enabled=True, parent=None, drawer=False):
        parent = parent or self.composer
        if self.window.more_open and not drawer:
            overflow = tk.Frame(parent, bg=self.palette["raised"], padx=5, pady=5,
                                highlightthickness=1, highlightbackground=self.palette["line"])
            overflow.pack(fill="x", pady=(0, 6))
            actions = self.window.answer_actions(self.window.current_answer)[3:]
            for name, action, _primary in actions:
                key = "read-aloud" if name == "Read aloud" else "again-as"
                self._register(key, self._button(overflow, name, action)).pack(fill="x", pady=1)
        if self.window.lenses_open and not drawer:
            self._show_lenses(parent)
        suggestions = self.window.suggestions() if not drawer and self.window.current is not None \
            and self.window.current.kind == "conversation" else []
        if suggestions:
            row = self._register("suggestions", tk.Frame(parent, bg=self.palette["sheet"]))
            row.pack(fill="x", pady=(0, 7))
            for question in suggestions:
                self._button(row, question, lambda q=question: self._ask_question(q), quiet=True).pack(
                    side="left", padx=2)
        box = tk.Frame(parent, bg=self.palette["sheet"] if enabled else self.palette["sheet-sunken"],
                       padx=8, pady=6, highlightthickness=1,
                       highlightbackground=self.palette["control-edge"])
        box.pack(fill="x")
        if not drawer:
            self._register("composer", box)
        self._entry = self._register("composer-entry", tk.Entry(
            box, font=self._font(12), bg=box["bg"], fg=self.palette["ink-3"],
            insertbackground=self.palette["ink"], relief="flat", bd=0,
            disabledbackground=box["bg"], disabledforeground=self.palette["ink-3"],
        ))
        self._entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._last_placeholder = placeholder
        self._entry_placeholder = placeholder
        self._entry.insert(0, placeholder)
        self._entry.configure(state="normal" if enabled else "disabled")
        self._entry.bind("<FocusIn>", self._edit_entry)
        self._entry.bind("<FocusOut>", self._restore_entry_placeholder)
        self._entry.bind("<KeyRelease>", self._composer_changed)
        self._entry.bind("<Return>", lambda _event: self._ask_entry(placeholder))
        mic = self._button(box, "♩", lambda: None, quiet=True, enabled=enabled)
        mic.pack(side="left", padx=2)
        mic.bind("<ButtonPress-1>", self._start_mic)
        mic.bind("<ButtonRelease-1>", self._stop_mic)
        self._button(box, "→", lambda: self._ask_entry(placeholder), quiet=True, enabled=enabled).pack(side="left")

    def _show_lenses(self, parent):
        panel = self._register("lens-list", tk.Frame(
            parent, bg=self.palette["raised"], padx=5, pady=5,
            highlightthickness=1, highlightbackground=self.palette["line-strong"],
        ))
        panel.pack(fill="x", pady=(0, 7))
        self._label(panel, "Answer as", size=10, role="ink-3").pack(anchor="w", padx=5)
        for row in self.window.lens_rows():
            line = tk.Frame(panel, bg=self.palette["selected"] if row.current else self.palette["raised"])
            line.pack(fill="x", pady=1)
            check = self._register("lens-current", self._label(line, "✓" if row.current else "", size=11)) \
                if row.current else self._label(line, "", size=11)
            check.pack(side="left", padx=4)
            self._register(f"lens-{row.key}", self._button(
                line, row.label, lambda key=row.key: self._lens_selected(key), quiet=True,
            )).pack(side="left")
            self._label(line, row.description, size=10, role="ink-3").pack(side="right", padx=5)

    def _lens_selected(self, key):
        if self.window.lens_repeat:
            self.window.again_as(key)
        else:
            self.window.choose_lens(key)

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
        if (text == "/") != self.window.lenses_open:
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

    def _ask_question(self, question):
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
        if self.window.current is None:
            self.window.open_conversation()
        if self.window.current.kind == "note":
            why = self.window.ask_about_note(question)
        else:
            why = self.window.ask(question)
        self.window.composer_text = "" if not why else question
        if not why and self._entry.winfo_exists():
            self._entry.delete(0, "end")
        return why

    def _edited(self, _event=None):
        if self._save_after is not None:
            self.tk.after_cancel(self._save_after)
        self._save_after = self.tk.after(500, self._flush_editor)

    def _flush_editor(self, _event=None):
        if self._save_after is not None:
            try:
                self.tk.after_cancel(self._save_after)
            except tk.TclError:
                pass
            self._save_after = None
        if self._editor is None or not self._editor.winfo_exists() or not self._editor.edit_modified():
            return
        text = self.note_markdown()
        self._editor.edit_modified(False)
        self.window.type_note(text)

    def note_markdown(self):
        editor = self._editor
        if editor is None:
            return ""
        last = int(editor.index("end-1c").split(".")[0])
        output = []
        in_code = False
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
                if not in_code:
                    output.append("```")
                    in_code = True
                output.append(line)
                continue
            if in_code:
                output.append("```")
                in_code = False
            if "heading" in tags:
                output.append("# " + self._inline_markdown(editor, number, line))
            elif "list" in tags:
                item = self._inline_markdown(editor, number, line)
                output.append("- " + re.sub(r"^[•\s]+", "", item))
            elif not line:
                output.append("")
            else:
                output.append(self._inline_markdown(editor, number, line))
        if in_code:
            output.append("```")
        return "\n".join(output).rstrip("\n")

    def _inline_markdown(self, editor, number, line):
        ranges = []
        for tag, marker in (("bold", "**"), ("code", "`")):
            found = editor.tag_nextrange(tag, f"{number}.0", f"{number}.end")
            while found:
                start, end = found
                ranges.append((int(start.split(".")[1]), int(end.split(".")[1]), marker, marker))
                found = editor.tag_nextrange(tag, end, f"{number}.end")
        for tag, url in getattr(editor, "_flow_links", {}).items():
            found = editor.tag_nextrange(tag, f"{number}.0", f"{number}.end")
            while found:
                start, end = found
                ranges.append((int(start.split(".")[1]), int(end.split(".")[1]), "[", f"]({url})"))
                found = editor.tag_nextrange(tag, end, f"{number}.end")
        for start, end, prefix, suffix in sorted(ranges, reverse=True):
            line = line[:end] + suffix + line[end:]
            line = line[:start] + prefix + line[start:]
        return line

    def _copy(self, text):
        self.tk.clipboard_clear()
        self.tk.clipboard_append(text)
        self.window.notice = "Copied"

    def _choose_agent(self):
        home = getattr(self.session, "home", None)
        if home is None:
            return "Flow Home is not available"
        return home.open("settings", section="agent")

    def _provider(self):
        name = str(getattr(self.session, "cli", "") or getattr(self.session, "provider", "") or "Flow")
        return {"claude": "Claude Code", "codex": "Codex", "kimi": "Kimi Code"}.get(name, name)

    def _stamp(self, at):
        return time.strftime("%H:%M", time.localtime(at)) if at else ""

    def _current_lens_label(self):
        current = next((row for row in self.window.lens_rows() if row.current), None)
        return current.label if current is not None else "Plain"

    def transcript_text(self):
        return "\n".join(getattr(self.transcript, "plain", []))

    def _lenses(self):
        return [(row.key, row.label) for row in self.window.lens_rows()]

    def _again(self, key):
        self.window.again_as(key)
