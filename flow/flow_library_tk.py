"""The Notes and Ask lists for the Mac Flow window."""

from __future__ import annotations

import bisect
import datetime as dt
import tkinter as tk
from tkinter import messagebox
from typing import NamedTuple

from . import glyphs


class _Row(NamedTuple):
    item: dict
    top: float
    bottom: float
    group: str
    stamp: str


def _when(at, today):
    if not at:
        return "Earlier", ""
    try:
        stamp = dt.datetime.fromtimestamp(at)
    except (TypeError, ValueError, OverflowError, OSError):
        return "Earlier", ""
    age = (today - stamp.date()).days
    if age in (0, 1):
        return ("Today", "Yesterday")[age], stamp.strftime("%I:%M %p").lstrip("0")
    return "Earlier", stamp.strftime("%b %d" if stamp.year == today.year else "%b %d, %Y")


def _matches(item, query):
    return query in item["title"].casefold() or query in (item["text"] or "").casefold()


def _excerpt(title, text, query=""):
    # A note's first line is already used for the title.
    lines = text.lstrip().split("\n", 1)
    if lines[0].lstrip("#").strip() == title:
        text = lines[1] if len(lines) > 1 else ""
    excerpt = " ".join(text.split())
    if query:
        match = excerpt.casefold().find(query.casefold())
        if match > 18:
            return "…" + excerpt[match-14:]
    return excerpt


class LibrarySidebar:
    """Keep the query and scroll position independent of editor redraws."""

    def __init__(self, parent, view):
        self.view = view
        self.window = view.window
        self.frame = tk.Frame(parent, width=304)
        self.frame.pack_propagate(False)
        self.search = None
        self._layout = None
        self._queries = {}
        self._last_selection = {}
        self._items = []
        self._selected = None
        self._rows = []
        self._row_bottoms = []
        self._bg_items = {}
        self._text_cache = {}
        self._text_cache_meta = None
        self._cursor = self._hovered = -1

    def refresh(self):
        mode = self.window.library_mode
        current = self.window.current
        selected = current.id if current and self.window.capture_mode != "notes" else None
        layout = mode, self.window.compact, self.view.text_scale, self.view.palette
        rebuilt = layout != self._layout
        if rebuilt:
            self._layout = layout
            self._build(mode)
        for name, widget in self.controls.items():
            self.view._register("library-" + name, widget)
        self.view._register("new-library-item", self.controls["new"])
        items = self.window.library_items()
        if rebuilt or self._items != items or self._selected != selected:
            reveal = rebuilt or selected != self._selected
            self._items, self._selected = items, selected
            # A voice capture or deep link can open a note outside the current
            # search. Preserve each mode's query when revisiting the same item.
            if selected and selected != self._last_selection.get(mode):
                self._last_selection[mode] = selected
                query = self._query.get().strip().casefold()
                if query and not any(row["id"] == selected and _matches(row, query)
                                     for row in items):
                    self._query.set("")
            self._draw(reveal=reveal)

    def _build(self, mode):
        from .flow_window_tk import _rounded

        self.mode = mode
        self.ask = mode == "ask"
        view, colors = self.view, self.view.palette
        bg = colors["sheet-sunken"]
        if self.search is not None:
            self._query.trace_remove("write", self._trace)
        for child in self.frame.winfo_children():
            child.destroy()
        self.frame.configure(bg=bg)
        tk.Frame(self.frame, bg=colors["line"], width=1).pack(side="right", fill="y")
        header = tk.Frame(self.frame, bg=bg)
        header.pack(fill="x", padx=18, pady=(17, 13))
        new = view._button(header, "", self._new, quiet=True, icon=glyphs.plus)
        new.pack(side="right")
        self.controls = {"new": new}
        if self.window.compact:
            back = view._button(header, "Back", self.window.toggle_sidebar, quiet=True)
            back.pack(side="right")
            self.controls["back"] = back
        name = "Conversations" if self.ask else "All notes"
        title = view._label(header, name, size=20, bold=True)
        title.pack(side="left", expand=True, fill="x")
        title.bind("<Configure>", lambda e: title.config(
            text=view._shorten(name, view._font(20, True), e.width)))
        search_bg = colors["selected"]
        height = round(35 * view.text_scale)
        box = tk.Canvas(self.frame, bg=bg, height=height, width=1, highlightthickness=0)
        box.pack(fill="x", padx=16, pady=(0, 8))
        self._query = tk.StringVar(self.frame, self._queries.get(mode, ""))
        self.search = tk.Entry(box, textvariable=self._query, font=view._font(14),
                               bg=search_bg, fg=colors["ink"], insertbackground=colors["ink"],
                               relief="flat", bd=0, highlightthickness=0)
        self.search.place(x=34, rely=.5, anchor="w", relwidth=1, width=-46)
        self.controls["search"] = self.search
        self.hint = view._label(box, "Search conversations" if self.ask else "Search notes",
                                role="ink-3")
        self.hint.configure(bg=search_bg)
        self.hint.lift()

        def paint(_event):
            box.delete("all")
            border = colors["focus"] if self.search.focus_get() == self.search else ""
            _rounded(box, 1, 1, box.winfo_width() - 1, height - 1, 9, fill=search_bg, outline=border)
            glyphs.search(box, 10, height / 2 - 8, colors["ink-3"], size=16)
            if self.search.get() or border:
                self.hint.place_forget()
            else:
                self.hint.place(x=34, rely=.5, anchor="w")

        for widget in (box, self.search, self.hint):
            widget.bind("<Button-1>", self._focus_search)
        self.search.bind("<FocusIn>", paint)
        self.search.bind("<FocusOut>", paint)
        self.search.bind("<Escape>", lambda _: self._query.set(""))
        box.bind("<Configure>", paint)
        self._trace = self._query.trace_add("write", self._filter)

        self.notice = view._label(self.frame, "", role="wrong-text", wrap=260)
        self.canvas = tk.Canvas(self.frame, bg=bg, width=1, height=1,
                                bd=0, highlightthickness=0, takefocus=True)
        self.controls["list"] = self.canvas
        self.canvas.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        # Aqua's native scrollbar always shows a light rail in a dark panel.
        self.scrollbar = tk.Canvas(self.frame, bg=bg, width=10, height=1,
                                   highlightthickness=0, bd=0)
        self._grab_offset = 0
        self.controls["scrollbar"] = self.scrollbar
        self.scrollbar.bind("<Configure>", lambda _: self._paint_thumb())
        self.scrollbar.bind("<Button-1>", self._grab_thumb)
        self.scrollbar.bind("<B1-Motion>", self._drag_thumb)
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.scrollbar.bind(event, self._wheel)
            self.canvas.bind(event, self._wheel)
        self.canvas.configure(yscrollcommand=self._scroll)
        self.canvas.bind("<Configure>", lambda _: self._draw(reveal=True))
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Delete>", lambda _: self._delete(self._cursor))
        self.canvas.bind("<Motion>", self._hover)
        self.canvas.bind("<Leave>", self._hover)
        for widget in (self.search, self.canvas):
            widget.bind("<Return>", lambda _: self._open())
            widget.bind("<Up>", lambda _: self._step(-1))
            widget.bind("<Down>", lambda _: self._step(1))

    def _focus_search(self, _event):
        if not self.window.activated:
            self.window.activate()
        self.search.focus_force()

    def _filter(self, *_):
        self._queries[self.mode] = self._query.get()
        self.canvas.yview_moveto(0)
        self.notice.pack_forget()
        self._draw()
        if self._query.get() or self.search.focus_get() == self.search:
            self.hint.place_forget()
        else:
            self.hint.place(x=34, rely=.5, anchor="w")

    def _draw(self, *, reveal=False):
        self._rows = []
        self._row_bottoms = []
        self._cursor = self._hovered = -1
        group = None
        today = dt.date.today()
        raw_query = self._query.get().strip()
        query = raw_query.casefold()
        scale = self.view.text_scale
        meta = (self.ask, query, scale, id(self._items))
        if meta != self._text_cache_meta:
            self._text_cache.clear()
            self._text_cache_meta = meta
        y = 0
        for item in self._items:
            if query and not _matches(item, query):
                continue
            when, stamp = _when(item["at"], today)
            heading = ""
            if not self.ask and when != group:
                heading = group = when
                y += 33 * scale
            height = 44 if self.ask and not item["text"] and not stamp else 86
            bottom = y + height * scale
            self._rows.append(_Row(item, y, bottom, heading, stamp))
            self._row_bottoms.append(bottom)
            y = bottom
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), y))
        if reveal:
            for row in self._rows:
                if row.item["id"] == self._selected:
                    self._reveal(row)
                    break
        self._paint_rows()

    def _thumb(self):
        first, last = self.canvas.yview()
        height = self.scrollbar.winfo_height()
        span = last - first
        size = min(height, max(24, height * span))
        # The minimum thumb size shortens the distance available for dragging.
        track = (height - size) / (1 - span) if span < 1 else 0
        return first * track, size, track

    def _paint_thumb(self):
        from .flow_window_tk import _rounded

        top, size, _ = self._thumb()
        self.scrollbar.delete("all")
        _rounded(self.scrollbar, 1, top, 7, top + size, 3,
                 fill=self.view.palette["line-strong"], outline="")

    def _grab_thumb(self, event):
        top, size, _ = self._thumb()
        self._grab_offset = event.y - top if top <= event.y <= top + size else size / 2
        self._drag_thumb(event)

    def _drag_thumb(self, event):
        _, _, track = self._thumb()
        if track:
            self.canvas.yview_moveto((event.y - self._grab_offset) / track)

    def _scroll(self, first, last):
        if float(last) - float(first) < 1:
            if not self.scrollbar.winfo_manager():
                self.scrollbar.pack(before=self.canvas, side="right", fill="y", pady=(0, 8))
            self._paint_thumb()
        else:
            self.scrollbar.pack_forget()
        self._paint_rows()

    def _paint_rows(self):
        # Only measure and paint visible excerpts. Tk font measurement crosses
        # into Tcl for each trial, and typing must stay cheap for long libraries.
        from .flow_window_tk import _rounded

        view, c = self.view, self.canvas
        colors, scale = view.palette, view.text_scale
        width, start = c.winfo_width(), c.canvasy(0)
        end = start + c.winfo_height()
        raw_query = self._query.get().strip()
        self._bg_items = {}
        c.delete("all")
        if not self._rows:
            label = "No matches" if raw_query else (
                "No conversations yet" if self.ask else "No notes yet")
            c.create_text(14, 22, text=label, anchor="w", font=view._font(13), fill=colors["ink-3"])
        stamp_pad = max(96, round(86 * scale))
        for index, row in enumerate(self._rows):
            if row.bottom < start:
                continue
            if row.top - 33 * scale > end:
                break
            y, item = row.top, row.item
            if row.group:
                c.create_text(14, y - 16 * scale, text=row.group, font=view._font(12, True),
                              fill=colors["ink-3"], anchor="w")
            fill = colors["selected"] if index == self._hovered else ""
            if item["id"] == self._selected:
                fill = colors["ask-tint-line" if self.ask else "refine-tint-line"]
            self._bg_items[index] = _rounded(
                c, 2, y + 2, width - 2, row.bottom - 2, 11, fill=fill,
                outline=colors["focus"] if index == self._cursor else "",
            )
            if not self.ask or item["text"] or row.stamp:
                c.create_text(width - 15, y + 65 * scale, anchor="e", text="Delete",
                              font=view._font(12), fill=colors["wrong-text"])
            cache_key = (item["id"], item["at"], item["title"], item["text"], width, scale, raw_query)
            cached = self._text_cache.get(cache_key)
            if cached is None:
                title = " ".join(item["title"].split())
                excerpt = _excerpt(title, item["text"] or "", raw_query)
                cached = (
                    view._shorten(title, view._font(14, True), width - 30) if title else "",
                    view._shorten(excerpt, view._font(13), width - 30) if excerpt else "",
                    view._shorten(row.stamp, view._font(12), width - stamp_pad) if row.stamp else "",
                )
                self._text_cache[cache_key] = cached
            for line, size, offset, role in ((cached[0], 14, 21, "ink"),
                                              (cached[1], 13, 43, "ink-2"),
                                              (cached[2], 12, 65, "ink-3")):
                if not line:
                    continue
                font = view._font(size, offset == 21)
                c.create_text(15, y + offset * scale, anchor="w",
                              text=line, font=font, fill=colors[role])

    def _reveal(self, row):
        c = self.canvas
        start, height = c.canvasy(0), c.winfo_height()
        if row.top < start or row.bottom > start + height:
            c.yview_moveto(max(0, row.top - 33 * self.view.text_scale) / self._rows[-1].bottom)

    def _wheel(self, event):
        num = getattr(event, "num", 0)
        delta = getattr(event, "delta", 0)
        if num == 4:
            step = -1
        elif num == 5:
            step = 1
        elif abs(delta) >= 120:
            step = -int(delta / 120)
        elif delta:
            step = -1 if delta > 0 else 1
        else:
            return "break"
        self.canvas.yview_scroll(step, "units")
        return "break"

    def _hit(self, event):
        y = self.canvas.canvasy(event.y)
        index = bisect.bisect_right(self._row_bottoms, y)
        if 0 <= index < len(self._rows) and self._rows[index].top <= y < self._rows[index].bottom:
            return index
        return -1

    def _hover(self, event):
        index = -1 if event.type == tk.EventType.Leave else self._hit(event)
        if index == self._hovered:
            return
        self.canvas.configure(cursor="hand2" if index >= 0 else "")
        previous, self._hovered = self._hovered, index
        colors = self.view.palette
        for idx, hovered in ((previous, False), (index, True)):
            item_id = self._bg_items.get(idx)
            if item_id is None or idx < 0 or idx >= len(self._rows):
                continue
            if self._rows[idx].item["id"] == self._selected:
                continue
            self.canvas.itemconfigure(item_id, fill=colors["selected"] if hovered else "")

    def _click(self, event):
        index = self._hit(event)
        if index >= 0:
            row = self._rows[index]
            scale = self.view.text_scale
            if ((not self.ask or row.item["text"] or row.stamp)
                    and event.x >= self.canvas.winfo_width() - round(66 * scale)
                    and abs(self.canvas.canvasy(event.y) - row.top - 65 * scale) <= round(13 * scale)):
                self._delete(index)
            else:
                self._open(index)

    def _delete(self, index):
        if 0 <= index < len(self._rows):
            item = self._rows[index].item
            if self.ask and not item["text"] and not self._rows[index].stamp:
                return "break"
            kind = "conversation" if self.ask else "note"
            self.confirm_delete(kind, item["id"], item["title"])
        return "break"

    def confirm_delete(self, kind, item_id, title):
        detail = "all its messages" if kind == "conversation" else "all its versions"
        if messagebox.askyesno(f"Delete {kind}?", f'Delete “{title}” and {detail}?',
                               default="no", parent=self.canvas.winfo_toplevel()):
            self._run(lambda: self.window.delete_library_item(kind, item_id))

    def _step(self, delta):
        if self._rows:
            self._cursor = max(0, min(len(self._rows) - 1, self._cursor + delta))
            self._reveal(self._rows[self._cursor])
            self._paint_rows()
        return "break"

    def _open(self, index=None):
        if self._rows:
            row = self._rows[max(0, self._cursor) if index is None else index]
            if self._run(lambda: self.window.select_library_item(row.item["id"])):
                target = self.view._entry if self.ask else self.view._editor
                if target is not None:
                    target.focus_set()
        return "break"

    def _new(self):
        self._query.set("")
        if self._run(self.window.new_library_item):
            target = self.view._entry if self.ask else self.view._editor
            if target is not None:
                target.focus_set()

    def _run(self, action):
        try:
            if self.window.capture_mode:
                raise ValueError("Finish recording first")
            if not self.window.activated:
                self.window.activate()
            self.notice.pack_forget()
            action()
            return True
        except (OSError, KeyError, ValueError) as exc:
            self.notice.configure(text=str(exc) if isinstance(exc, ValueError)
                                  else "Couldn’t open this item. Try again.")
            self.notice.pack(before=self.canvas, fill="x", padx=18, pady=6)
