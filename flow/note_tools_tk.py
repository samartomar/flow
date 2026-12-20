"""Inline controls attached to one instance of the compact note editor."""
import queue
import re
import secrets
import sys
import threading
import tkinter as tk

from . import transforms

_LIST = re.compile(r"^(?:[•☑☐]|\d+[.)]) ")


def words(text):
    return len(re.sub(r"^[ \t]*(?:#{1,6}|[-*+](?: \[[ xX]\])?|\d+[.)])[ \t]+", "", text, flags=re.M).split())


def markdown_item(item):
    if item.startswith(("☐ ", "☑ ")):
        return ("- [x] " if item.startswith("☑") else "- [ ] ") + item[2:]
    if re.match(r"^\d+[.)] ", item):
        return item
    return "- " + re.sub(r"^[•\s]+", "", item)


def decorate(editor):
    for tag in ("task", "completed"):
        editor.tag_remove(tag, "1.0", "end")
    start = "1.0"
    while pos := editor.search("^[☐☑] ", start, "end", regexp=True):
        start = pos + " + 1 line linestart"
        if "code-block" in editor.tag_names(pos):
            continue
        editor.tag_add("task", pos, pos + " + 1 char")
        if editor.get(pos) == "☑":
            editor.tag_add("completed", pos + " + 2 chars", pos + " lineend")


def attach_tasks(editor, palette):
    editor.tag_config("task", foreground=palette["ask-text"])
    editor.tag_config("completed", overstrike=True, foreground=palette["ink-3"])

    def toggle(event):
        pos = editor.index(f"@{event.x},{event.y} linestart")
        cursor = editor.index("insert")
        editor.replace(pos, pos + " + 1 char", "☑" if editor.get(pos) == "☐" else "☐", ("list",))
        editor.mark_set("insert", cursor)
        editor.focus_set()
        decorate(editor)
        return "break"

    editor.tag_bind("task", "<Button-1>", toggle)
    editor.tag_bind("task", "<Enter>", lambda _: editor.configure(cursor="hand2"))
    editor.tag_bind("task", "<Leave>", lambda _: editor.configure(cursor="xterm"))
    decorate(editor)


class NoteTools:
    """Keep tools and outstanding rewrites scoped to the originating widget."""

    def __init__(self, view, editor, rail):
        self.view = view
        self.editor = editor
        self.job = self.poll = self._suggest_idle = None
        self.api = getattr(getattr(view.session, "home", None), "api", None)
        self.bar = tk.Frame(view.body, bg=view.palette["sheet"])
        self.format = tk.Frame(self.bar, bg=self.bar["bg"])
        self.rewrite = tk.Frame(self.bar, bg=self.bar["bg"])
        self.status = view._label(self.bar, "", size=12, role="ink-2", wrap=295)
        self.cancel_button = view._button(self.bar, "Cancel", self.cancel, quiet=True)
        for name, label, panel in (("format", "Aa", self.format), ("transforms", "✦", self.rewrite)):
            control = view._button(rail, label, lambda p=panel: self.toggle(p), quiet=True)
            view._register("note-" + name, control).pack(side="bottom", pady=3)
        for key, label in (("bold", "B"), ("italic", "I"), ("underline", "U"), ("code", "<>"),
                           ("bullet", "• List"), ("number", "1."), ("task", "☑")):
            action = view._button(self.format, label, lambda k=key: self.apply_format(k), quiet=True)
            view._register("format-" + key, action).pack(side="left")
        modifier = "Command" if sys.platform == "darwin" else "Control"
        for key, style in (("b","bold"), ("i","italic"), ("u","underline")):
            editor.bind(f"<{modifier}-{key}>", lambda _, k=style: self.apply_format(k))
        editor.bind("<Return>", self.enter)
        editor.bind("<Escape>", self.dismiss)
        editor.bind("<Destroy>", self.cancel, add="+")
        # Keep the note selection even while typing a custom instruction.
        editor.configure(exportselection=False)
        self.chips = tk.Frame(self.rewrite, bg=self.bar["bg"])
        self.chips.pack(fill="x")
        prompt = tk.Frame(self.rewrite, bg=view.palette["sheet-sunken"])
        prompt.pack(fill="x", pady=(4, 0))
        view._label(prompt, "Rewrite", size=12, role="ink-2").pack(side="left", padx=5)
        self.request = view._register("transform-instructions", tk.Entry(
            prompt, font=view._font(14), bg=prompt["bg"], fg=view.palette["ink"],
            insertbackground=view.palette["ink"], width=1, relief="flat", exportselection=False))
        self.request.pack(side="left", fill="x", expand=True, padx=4)
        submit = view._button(prompt, "Apply", self.custom, quiet=True)
        view._register("transform-submit", submit).pack(side="right")
        self.request.bind("<Return>", self.custom)
        self.request.bind("<Escape>", lambda _: editor.focus_set())
        self.offset = 0
        self.previous = self.context = self.shown = None
        editor._flow_note_tools = self
        for event in ("<<Selection>>", "<<Modified>>", "<KeyRelease>"):
            editor.bind(event, self.context_changed, add="+")

    def context_changed(self, _event=None):
        if not self.rewrite.winfo_manager():
            return
        if self.editor.edit_modified():
            self.previous = None
        if self._suggest_idle is None:
            self._suggest_idle = self.editor.after_idle(self._run_suggest)

    def _run_suggest(self):
        self._suggest_idle = None
        if self.editor.winfo_exists() and self.rewrite.winfo_manager():
            self.suggest()

    def suggest(self, rotate=False):
        selection = tuple(map(str, self.editor.tag_ranges("sel")))
        start, end = selection or ("1.0", "end-1c")
        limit = start + " + 4096 chars"
        text = self.editor.get(start, limit if self.editor.compare(limit, "<", end) else end)
        text = text.strip()
        priority = next(keys for pattern, keys in transforms.NOTE_PRIORITIES
                        if re.search(pattern, text, re.I | re.M))
        context = (priority, selection)
        if context != self.context:
            self.offset = 0
            self.context = context
        catalog = {key[3:]: item for key, item in transforms.catalog(
            getattr(self.view.session, "profile", None)).items()}
        catalog.update(transforms.NOTE_ACTIONS)
        names = [key for key in dict.fromkeys((*priority, *catalog)) if key != self.previous]
        if rotate:
            self.offset = (self.offset + 3) % len(names)
        shown = (names[self.offset:] + names[:self.offset])[:3]
        # Keep keyboard focus and in-progress clicks alive when nothing changed.
        if shown == self.shown:
            return
        self.shown = shown
        for child in self.chips.winfo_children():
            child.destroy()
        refresh = self.view._button(self.chips, "↻", self.rotate, quiet=True)
        self.view._register("transform-refresh", refresh).pack(side="right")
        for name in shown:
            item = catalog[name]
            label = self.view._shorten(item["name"], self.view._font(13), 82)
            action = self.view._button(self.chips, label, lambda i=item, k=name: self.transform(i, k), chip=True)
            self.view._register("transform-" + name, action).pack(side="left", padx=2)

    def rotate(self):
        self.suggest(rotate=True)
        self.editor.focus_set()

    def custom(self, event=None):
        instructions = self.request.get().strip()
        if instructions:
            self.transform(dict(name="Rewrite", instructions=instructions, rules=[]))
        else:
            self.request.focus_set()
        return "break"

    def toggle(self, panel):
        hide = panel.winfo_manager()
        self.format.pack_forget()
        self.rewrite.pack_forget()
        if not hide:
            if panel is self.rewrite:
                self.offset = 0
                self.suggest()
            self.bar.pack(side="bottom", fill="x", before=self.editor, pady=4)
            panel.pack(fill="x")
        elif not self.job:
            self.bar.pack_forget()
        self.editor.focus_set()

    def dismiss(self, event):
        if self.job:
            self.cancel()
        else:
            self.bar.pack_forget()
            self.format.pack_forget()
            self.rewrite.pack_forget()
        return "break"

    def apply_format(self, kind):
        ed = self.editor
        ed.focus_set()
        selection = ed.tag_ranges("sel")
        inline = ("bold", "code", "italic", "underline")
        if kind in inline:
            if not selection:
                self.message("Select text to format.")
                return "break"
            start, end = selection
            if (ed.tag_nextrange("code-block", start, end) or ed.tag_nextrange("link", start, end)
                    or "\n" in ed.get(start, end)):
                self.message("Select plain text on one line.")
                return "break"
            if ed.compare(start, "==", f"{start} linestart"):
                marker = _LIST.match(ed.get(start, f"{start} lineend"))
                if marker:
                    start = ed.index(f"{start} + {len(marker[0])} chars")
            if ed.compare(start, "<", end):
                remove = kind in ed.tag_names(start)
                if remove:
                    ed.tag_remove(kind, start, end)
                else:
                    if kind == "code":
                        for previous in ("bold", "italic", "underline"):
                            ed.tag_remove(previous, start, end)
                    else:
                        ed.tag_remove("code", start, end)
                    ed.tag_add(kind, start, end)
                ed.edit_modified(True)
                self.status.pack_forget()
            return "break"
        start, end = selection or (ed.index("insert"), ed.index("insert"))
        first = int(ed.index(start).split(".")[0])
        last = int(ed.index(end).split(".")[0])
        if last > first and ed.index(end).endswith(".0"):
            last -= 1
        rows = []
        for number in range(first, last + 1):
            pos = f"{number}.0"
            if "code-block" in ed.tag_names(pos):
                continue
            match = _LIST.match(ed.get(pos, f"{number}.end"))
            marker = match[0] if match else ""
            rows.append((number, marker))
        desired = {"task": "☐ ", "bullet": "• ", "number": "1. "}[kind]
        remove = all((m[0].isdigit() if m and kind == "number" else m.replace("☑", "☐") == desired)
                     for _, m in rows)
        ed.edit_separator()
        ed.configure(autoseparators=False)
        try:
            for number, old in rows:
                marker = f"{number-first+1}. " if kind == "number" else desired
                if kind == "task" and old == "☑ ":
                    marker = old
                pos = f"{number}.0"
                ed.tag_remove("heading", pos, f"{number+1}.0")
                ed.tag_remove("list", pos, f"{number+1}.0")
                ed.replace(pos, f"{number}.{len(old)}", "" if remove else marker, ())
                if not remove:
                    ed.tag_add("list", pos, f"{number}.end")
        finally:
            ed.configure(autoseparators=True)
            ed.edit_separator()
        decorate(ed)
        return "break"

    def enter(self, event):
        ed = self.editor
        if ed.tag_ranges("sel"):
            return
        line = ed.get("insert linestart", "insert")
        match = _LIST.match(line)
        if not match or "code-block" in ed.tag_names("insert linestart"):
            return
        if match[0] == line and ed.compare("insert", "==", "insert lineend"):
            ed.delete("insert linestart", "insert")
        else:
            marker = match[0].replace("☑", "☐")
            if marker[0].isdigit():
                marker = str(int(marker[:-2]) + 1) + marker[-2:]
            ed.insert("insert", "\n" + marker, ("list",))
        ed.see("insert")
        return "break"

    def message(self, text):
        self.status.configure(text=text)
        self.status.pack(side="left")

    def cancel(self, event=None):
        if self._suggest_idle is not None:
            try:
                self.editor.after_cancel(self._suggest_idle)
            except tk.TclError:
                pass
            self._suggest_idle = None
        if self.job:
            job, self.job = self.job, None
            if self.poll:
                try:
                    self.editor.after_cancel(self.poll)
                except tk.TclError:
                    pass
                self.poll = None
            self.api.cancel_transform({"id": job})
            if event is None:
                self.cancel_button.pack_forget()
                self.message("Cancelled")

    def transform(self, item, key=None):
        if self.job:
            return
        if not self.api:
            self.message("Transforms are unavailable in this session.")
            return
        ed = self.editor
        ed.focus_set()
        self.view.flush_note()
        window = self.view.window
        note = window.current_note
        selection = ed.tag_ranges("sel")
        text = ed.get(*selection) if selection else note.text
        if not text.strip():
            self.message("Write something first.")
            return
        self.message(item["name"] + "…")
        self.cancel_button.pack(side="right")
        replies = queue.SimpleQueue()
        job = self.job = secrets.token_hex(12)

        def worker():
            try:
                replies.put(self.api.preview_transform(dict(item, text=text, id=job))["text"])
            except Exception as error:
                replies.put(error)

        def receive():
            self.poll = None
            if not ed.winfo_exists() or self.job != job:
                return
            try:
                result = replies.get_nowait()
            except queue.Empty:
                self.poll = ed.after(60, receive)
                return
            self.job = None
            self.cancel_button.pack_forget()
            current = window.current_note
            if isinstance(result, Exception):
                self.message(str(result))
            elif (ed.edit_modified() or not current or current.id != note.id
                  or current.versions[-1].id != note.versions[-1].id):
                self.message("The note changed. Try again with the latest text.")
            elif result == text:
                self.message("No changes needed.")
            elif selection:
                if key is None and self.request.get().strip() == item["instructions"]:
                    self.request.delete(0, "end")
                # Keep a follow-up scoped to the new wording instead of silently
                # switching to the entire note after the first replacement.
                start_idx = ed.index(selection[0])
                ed.mark_set("_tx_start", start_idx)
                ed.mark_gravity("_tx_start", "left")
                ed.mark_set("_tx_end", start_idx)
                ed.mark_gravity("_tx_end", "right")
                try:
                    ed.delete(selection[0], selection[1])
                    self.view._render(
                        ed, result, clear=False, insert_at="_tx_end",
                        trailing_newline=result.endswith("\n"),
                    )
                    decorate(ed)
                    ed.tag_remove("sel", "1.0", "end")
                    ed.tag_add("sel", "_tx_start", "_tx_end")
                finally:
                    ed.mark_unset("_tx_start", "_tx_end")
                ed.edit_modified(True)
                self.view.flush_note()
                self.follow_up(key)
            else:
                reopen = bool(self.rewrite.winfo_manager())
                draft = self.request.get()
                if key is None and draft.strip() == item["instructions"]:
                    draft = ""
                clean_name = "".join(c for c in " ".join(str(item["name"] or "").split()) if c.isprintable())
                label = ("Rewrite as " + (clean_name or "note"))[:80]
                window._update_note(result, label)
                if self.view._editor:
                    self.view._editor.focus_set()
                    tools = getattr(self.view._editor, "_flow_note_tools", None)
                    if reopen and tools:
                        tools.toggle(tools.rewrite)
                        tools.request.insert(0, draft)
                        tools.follow_up(key)

        threading.Thread(target=worker, daemon=True).start()
        self.poll = ed.after(60, receive)

    def follow_up(self, key):
        self.previous, self.offset = key, 0
        self.suggest()
        self.message("Done")
