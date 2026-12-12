"""Tk adapter for the core Flow window. One Toplevel in the pill's process."""

from __future__ import annotations

import sys
import tkinter as tk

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


class ConversationTranscript:
    def __init__(self, parent, palette) -> None:
        self.palette = palette
        self.frame = tk.Frame(parent, bg=palette["sheet"])
        scrollbar = tk.Scrollbar(self.frame, orient="vertical")
        self.text = tk.Text(
            self.frame, wrap="word", font=("IBM Plex Sans", 13),
            bg=palette["sheet"], fg=palette["ink"], insertbackground=palette["ink"],
            relief="flat", bd=0, highlightthickness=0, padx=8, pady=8,
            yscrollcommand=scrollbar.set,
        )
        scrollbar.configure(command=self.text.yview)
        self.text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.text.tag_config(
            "question", justify="right", background=palette["sheet-sunken"],
            foreground=palette["ink"], lmargin1=100, lmargin2=100, rmargin=8,
            spacing1=4, spacing3=12,
        )
        self.text.tag_config(
            "question-meta", justify="right", foreground=palette["ink-3"],
            font=("IBM Plex Sans", 10), spacing1=8,
        )
        self.text.tag_config(
            "answer-meta", foreground=palette["ink-3"],
            font=("IBM Plex Sans", 10), spacing1=8, spacing3=4,
        )

    def render(self, window) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for entry in window.current_exchanges:
            if entry.get("kind") == ASKED:
                self.text.insert("end", "You said\n", ("question-meta",))
                self.text.insert("end", entry.get("text", "") + "\n\n", ("question",))
            elif entry.get("kind") == ANSWERED:
                self.text.insert("end", "Flow\n", ("answer-meta",))
                render_answer(self.text, entry.get("text", ""), clear=False,
                              palette=self.palette)
                self.text.insert("end", "\n")
        if window.streaming:
            self.text.insert("end", "Flow\n", ("answer-meta",))
            render_answer(self.text, window.streaming, clear=False, palette=self.palette)
        self.text.configure(state="disabled")
        self.text.see("end")


class TkFlowWindow:
    def __init__(self, window, root) -> None:
        self.window = window
        self.session = window.session
        self.palette = self._palette()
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
        self._placed = False
        self.header = tk.Canvas(
            self.tk, width=WINDOW_W, height=STRIP_H, highlightthickness=0, bd=0,
            bg=self.palette["canvas"],
        )
        self.header.pack(fill="x")
        self.header.bind("<ButtonPress-1>", self._chrome_click)
        self.content = tk.Frame(self.tk, bg=self.palette["sheet"])
        self.head = tk.Frame(self.content, bg=self.palette["sheet"])
        self.head.pack(fill="x", padx=16, pady=(12, 10))
        self.body = tk.Frame(self.content, bg=self.palette["sheet"])
        self.body.pack(fill="both", expand=True, padx=16)
        self.composer = tk.Frame(self.content, bg=self.palette["sheet"])
        self.composer.pack(fill="x", padx=12, pady=12)
        self.tk.after(50, self._tick)

    def _palette(self):
        return self.window.palette

    def _sync_palette(self) -> bool:
        palette = self._palette()
        if palette is self.palette:
            return False
        self.palette = palette
        self.tk.configure(bg=palette["sheet"])
        self.header.configure(bg=palette["canvas"])
        for frame in (self.content, self.head, self.body, self.composer):
            frame.configure(bg=palette["sheet"])
        return True

    def _tick(self) -> None:
        self.window.pump_events()
        if self.tk.winfo_exists():
            if self._sync_palette():
                self.refresh()
            self.tk.after(50, self._tick)

    def hide(self) -> None:
        self._flush_editor()
        self.window.visible = False
        self.window.activated = False
        self.window.minimised = False
        self.tk.withdraw()

    def activate(self) -> None:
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

    def _take_focus(self, target) -> None:
        self._focus_after = None
        try:
            self.tk.lift()
            target.focus_force()
        except tk.TclError:
            pass

    def _clicked(self, _event=None) -> None:
        self.window.activate()

    def _activate_children(self, widget) -> None:
        widget.bind("<ButtonPress-1>", self._clicked, add="+")
        for child in widget.winfo_children():
            self._activate_children(child)

    def _chrome_click(self, event) -> None:
        self.window.activate()
        if event.x >= WINDOW_W - 48:
            self._flush_editor()
            self.window.close()
            return
        if event.x >= WINDOW_W - 96:
            self.window.minimise()
            return
        if event.x >= WINDOW_W - 144:
            self._flush_editor()
            self.window.new_note()
            return
        index = max(0, (event.x - 12) // 150)
        if index < len(self.window.tabs):
            self._flush_editor()
            self.window.select_tab(self.window.tabs[index])

    def refresh(self) -> None:
        if not self.tk.winfo_exists():
            return
        self._sync_palette()
        self._place()
        height = STRIP_H if self.window.minimised else WINDOW_H
        x, y = self._spot
        self.tk.geometry(f"{WINDOW_W}x{height}+{x}+{y}")
        self.window.draw(self.header)
        if not self.window.visible:
            self.tk.withdraw()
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
            return
        if not self.content.winfo_ismapped():
            self.content.pack(fill="both", expand=True)
        for frame in (self.head, self.body, self.composer):
            for child in frame.winfo_children():
                child.destroy()
        self._editor = None
        self._entry = None
        current = self.window.current
        if current is None:
            self._show_empty()
        elif current.kind == "note":
            self._show_note(current)
        else:
            self._show_conversation(current)
        self._activate_children(self.content)

    def _place(self) -> None:
        if self._placed:
            return
        full, work = _pointer_monitor(
            self.tk.winfo_screenwidth(), self.tk.winfo_screenheight(), self.tk)
        right, top = work[2], work[1]
        self._spot = (max(work[0] + 20, right - WINDOW_W - 40), top + 40)
        self._placed = True

    def _label(self, parent, text, *, size=13, role="ink", bold=False, wrap=0):
        font = ("IBM Plex Sans", size, "bold") if bold else ("IBM Plex Sans", size)
        return tk.Label(
            parent, text=text, font=font, fg=self.palette[role], bg=parent["bg"],
            anchor="w", justify="left", wraplength=wrap,
        )

    def _button(self, parent, text, command, *, primary=False, quiet=False):
        bg = self.palette["primary"] if primary else parent["bg"]
        fg = self.palette["on-primary"] if primary else self.palette["ink-2" if quiet else "ink"]
        button = tk.Label(
            parent, text=text, font=("IBM Plex Sans", 11, "bold" if primary else "normal"),
            bg=bg, fg=fg, disabledforeground=self.palette["ink-disabled"],
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground=bg if primary else self.palette["control-edge"],
            padx=10 if not quiet else 5, pady=5, cursor="hand2", takefocus=True,
        )

        def invoke(_event=None):
            if button["state"] != "disabled":
                command()

        def hover(_event=None):
            if button["state"] != "disabled":
                button.configure(bg=self.palette["primary-hover" if primary else "hover"])

        def leave(_event=None):
            button.configure(bg=bg)

        button.bind("<Button-1>", invoke)
        button.bind("<Return>", invoke)
        button.bind("<space>", invoke)
        button.bind("<Enter>", hover)
        button.bind("<Leave>", leave)
        return button

    def _text(self, parent, *, disabled=False, dark=False, size=13):
        bg = self.palette["preview-bg"] if dark else self.palette["sheet"]
        fg = self.palette["preview-ink"] if dark else self.palette["ink"]
        text = tk.Text(
            parent, wrap="word", undo=not disabled, font=("IBM Plex Sans", size),
            bg=bg, fg=fg, insertbackground=fg, relief="flat", bd=0,
            highlightthickness=0, padx=8, pady=8,
        )
        if disabled:
            text.configure(state="disabled")
        return text

    def _show_empty(self) -> None:
        self._label(self.head, "Nothing open", size=17, bold=True).pack(anchor="w")
        self._label(
            self.body, "Hold the Ask keys to ask a question, or start a note.",
            role="ink-2", wrap=WINDOW_W - 64,
        ).pack(anchor="w", pady=(8, 16))
        self._button(self.body, "+  New note", self.window.new_note, primary=True).pack(anchor="w")
        recent = self.window.recent_items()
        if recent:
            self._label(self.body, "Recent", size=11, role="ink-3").pack(anchor="w", pady=(20, 4))
        for kind, item, title in reversed(recent):
            self._button(
                self.body, title,
                lambda kind=kind, item=item: self.window.open(kind, item), quiet=True,
            ).pack(fill="x", pady=2)
        self._make_composer("Ask anything")

    def _show_note(self, tab: FlowTab) -> None:
        note = self.window.current_note
        heading = tk.Frame(self.head, bg=self.palette["sheet"])
        heading.pack(fill="x")
        titles = tk.Frame(heading, bg=self.palette["sheet"])
        titles.pack(side="left", fill="x", expand=True)
        self._label(titles, note.title, size=15, bold=True).pack(anchor="w")
        subtitle = f"Sends to {tab.target_app}" if tab.target_app else "Choose where it lands"
        self._label(titles, subtitle, size=11, role="ink-3").pack(anchor="w")
        send = self.window.send_note if self.window.previewing else self.window.preview_send
        self._button(heading, "Send" if not self.window.previewing else "Send now", send,
                     primary=True).pack(side="right", padx=(12, 0))
        tools = tk.Frame(self.body, bg=self.palette["sheet"])
        tools.pack(fill="x", pady=(0, 8))
        latest = note.versions[-1]
        self._button(tools, f"{latest.label}  ▾", self.window.show_versions, quiet=True).pack(side="left")
        self._button(tools, "Refine", self.window.refine_current_note,
                     quiet=True).pack(side="right")
        if self.window.previewing:
            app = tab.target_app or "the target window"
            self._label(self.body, f"Preview: lands in {app} exactly like this",
                        size=11, role="ink-3").pack(anchor="w")
            preview = self._text(self.body, disabled=True, dark=True)
            preview.pack(fill="both", expand=True, pady=8)
            preview.configure(state="normal")
            preview.insert("1.0", note.text)
            preview.configure(state="disabled")
            self._button(self.body, "Back to editing", self.window.back_to_editing,
                         quiet=True).pack(anchor="w")
        else:
            self._editor = self._text(self.body, size=15)
            self._editor.pack(fill="both", expand=True)
            self._editor.insert("1.0", note.text)
            self._editor.edit_modified(False)
            self._editor.bind("<KeyRelease>", self._edited)
            self._editor.bind("<FocusOut>", self._flush_editor)
        if self.window.versions_open:
            versions = tk.Frame(self.body, bg=self.palette["raised"])
            versions.pack(fill="x", pady=8)
            for version in reversed(note.versions):
                row = tk.Frame(versions, bg=self.palette["raised"])
                row.pack(fill="x", pady=2)
                self._label(row, version.label, size=11, role="ink-2").pack(side="left")
                self._button(row, "Restore",
                             lambda version_id=version.id: self.window.restore_version(version_id),
                             quiet=True).pack(side="right")
        if self.window.ask_drawer and self.window.answer:
            self._label(self.body, self.window.answer, role="ink-2", wrap=WINDOW_W - 64).pack(
                anchor="w", pady=8)
        self._make_composer("Ask about this note")

    def _show_conversation(self, tab: FlowTab) -> None:
        self._label(self.head, tab.title, size=15, bold=True).pack(anchor="w")
        workspace = getattr(self.session, "workspace", "") or ""
        self._label(self.head, f"About {workspace}" if workspace else "Ask",
                    size=11, role="ink-3").pack(anchor="w")
        if not self.window.can_ask:
            self._label(self.body, "No agent to answer.", size=14, role="needs-you-text",
                        bold=True).pack(anchor="w", pady=12)
            self._button(self.body, "Choose an agent", self._choose_agent, primary=True).pack(anchor="w")
            self._make_composer("Ask again once an agent is chosen", enabled=False)
            return
        transcript = ConversationTranscript(self.body, self.palette)
        transcript.frame.pack(fill="both", expand=True)
        transcript.render(self.window)
        for job in self.window.job_rows:
            self._job_card(job)
        answer = self.window.current_answer
        if self.window.streaming:
            self._button(self.body, "Stop", self.window.stop_streaming).pack(anchor="w", pady=6)
        elif answer:
            actions = tk.Frame(self.body, bg=self.palette["sheet"])
            actions.pack(fill="x", pady=8)
            for column, (label, action, primary) in enumerate(self.window.answer_actions(answer)):
                self._button(actions, label, action, primary=primary).grid(
                    row=0, column=column, padx=2, pady=2, sticky="w")
        if self.window.lenses_open:
            lenses = tk.Frame(self.body, bg=self.palette["raised"])
            lenses.pack(fill="x", pady=4)
            for key, label in self._lenses():
                self._button(lenses, label,
                             lambda key=key: self._again(key), quiet=True).pack(fill="x")
        self._make_composer("Ask a follow-up")

    def _job_card(self, job) -> None:
        question = getattr(job, "question", None)
        if question is None:
            return
        card = tk.Frame(self.body, bg=self.palette["sheet-sunken"], padx=10, pady=8)
        card.pack(fill="x", pady=6)
        self._label(card, question.title, size=12, bold=True).pack(anchor="w")
        self._label(card, question.detail, size=11, role="ink-2", wrap=WINDOW_W - 80).pack(anchor="w")
        for option in question.options:
            self._button(card, option.label,
                         lambda option_id=option.id: self.window.answer_job(job.num, option_id),
                         primary=option.label == "Go ahead").pack(side="left", padx=3, pady=4)

    def _make_composer(self, placeholder: str, enabled: bool = True) -> None:
        box = tk.Frame(self.composer, bg=self.palette["sheet-sunken"], padx=8, pady=6)
        box.pack(fill="x")
        self._entry = tk.Entry(
            box, font=("IBM Plex Sans", 12), bg=box["bg"], fg=self.palette["ink-3"],
            insertbackground=self.palette["ink"], relief="flat", bd=0,
        )
        self._entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._last_placeholder = placeholder
        self._entry_placeholder = placeholder
        self._entry.insert(0, placeholder)
        self._entry.configure(
            state="normal" if enabled else "disabled",
            disabledforeground=self.palette["ink-3"], disabledbackground=box["bg"],
        )
        self._entry.bind("<FocusIn>", self._edit_entry)
        self._entry.bind("<FocusOut>", self._restore_entry_placeholder)
        self._entry.bind("<Return>", lambda _event: self._ask_entry(placeholder))
        mic = self._button(box, "Mic", lambda: None, quiet=True)
        mic.pack(side="left", padx=2)
        mic.bind("<ButtonPress-1>", self._start_mic)
        mic.bind("<ButtonRelease-1>", self._stop_mic)
        self._button(box, "Ask", lambda: self._ask_entry(placeholder)).pack(side="left")
        if not enabled:
            mic.configure(state="disabled")

    def _edit_entry(self, _event=None) -> None:
        if self._entry is None or not self._entry_placeholder:
            return
        self._entry_placeholder = ""
        self._entry.delete(0, "end")
        self._entry.configure(fg=self.palette["ink"])

    def _restore_entry_placeholder(self, _event=None) -> None:
        if self._entry is None or self._entry.get().strip():
            return
        placeholder = getattr(self, "_last_placeholder", "Ask a follow-up")
        self._entry_placeholder = placeholder
        self._entry.delete(0, "end")
        self._entry.insert(0, placeholder)
        self._entry.configure(fg=self.palette["ink-3"])

    def _start_mic(self, _event=None) -> None:
        if self.window.current is not None and self.window.current.kind == "note":
            self.window.start_dictation()
        else:
            self.window.start_conversation_dictation()

    def _stop_mic(self, _event=None) -> None:
        if self.window.current is not None and self.window.current.kind == "note":
            self.window.stop_dictation()
        else:
            self.window.stop_conversation_dictation()

    def _ask_entry(self, placeholder: str) -> str:
        if self._entry is None or self._entry_placeholder:
            return ""
        question = self._entry.get().strip()
        if not question:
            return ""
        if self.window.current is None:
            self.window.open_conversation()
        if self.window.current.kind == "note":
            why = self.window.ask_about_note(question)
        else:
            why = self.window.ask(question)
        if not why and self._entry.winfo_exists():
            self._entry.delete(0, "end")
        return why

    def _edited(self, _event=None) -> None:
        if self._save_after is not None:
            self.tk.after_cancel(self._save_after)
        self._save_after = self.tk.after(500, self._flush_editor)

    def _flush_editor(self, _event=None) -> None:
        if self._editor is None or not self._editor.winfo_exists():
            return
        if not self._editor.edit_modified():
            return
        text = self._editor.get("1.0", "end-1c")
        self._editor.edit_modified(False)
        self.window.type_note(text)

    def _choose_agent(self) -> None:
        home = getattr(self.session, "home", None)
        if home is not None:
            home.open("settings")

    def _lenses(self):
        profile = getattr(self.session, "profile", None)
        keys = getattr(profile, "lens_keys", None)
        labels = getattr(profile, "lens_label", None)
        if not callable(keys):
            return [("none", "No lens"), ("architecture", "Architect"), ("business", "Business")]
        return [(key, labels(key) if callable(labels) else key) for key in keys()]

    def _again(self, key: str) -> None:
        self.window.lenses_open = False
        self.window.again_as(key)
