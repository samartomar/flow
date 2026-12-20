"""Run a Mac transform where the user is typing. Open a window only on request."""
import os
import queue
import secrets
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk

from . import transforms
from .ui import mac_activate
from .windows_mac import foreground_hwnd, restore_panel_target, selected_text


@dataclass
class Change:
    item: dict
    original: str
    undo_text: str
    result: str
    applied: bool


def run_shortcut(root, home, key):
    if vars(root).get("transform_job"):
        return
    if key == transforms.VIEW_CHANGES:
        change = vars(root).get("transform_change")
        if change and change[-1].applied:
            show_changes(root)
        else:
            root._say("No recent changes to review.")
        return
    item = transforms.catalog(home.profile).get(key)
    if not item:
        return
    recent, at = getattr(home.session, "recent_dictation", ("", 0))
    owner = foreground_hwnd()
    if not owner:
        root._say("Focus an editable window first.")
        return
    selection = selected_text(allow_field=True, recent=recent if time.monotonic() - at < 60 else "")
    if not selection:
        root._say("Select text to apply a transform.")
        return
    _run(root, home, item, selection, owner)


def cancel(root):
    job = vars(root).get("transform_job")
    if job:
        api = vars(root).pop("transform_api", None)
        home = vars(root).pop("transform_home", None)
        if api is None:
            if home is None:
                home = getattr(getattr(root, "session", None), "home", None)
            api = getattr(home, "api", None)
        root.transform_job = None
        root.hotkeys.transform_escape(False)
        if api is not None:
            api.cancel_transform({"id": job})
        root._say("Rewrite cancelled")
        return True
    return False


def _run(root, home, item, selection, owner, *, previous=None, retry=False):
    if vars(root).get("transform_job"):
        return
    job = root.transform_job = secrets.token_hex(12)
    api = home.api
    root.transform_api = api
    root.transform_home = home
    root._say(item["name"] + "…", frames=1800, action="cancel_transform", action_label="Cancel")
    root.hotkeys.transform_escape(True)
    replies = queue.SimpleQueue()
    original = selection.text
    undo_text = selection.field if selection.whole else original
    if previous:
        original = previous.original if retry else previous.result
        undo_text = previous.undo_text if retry else previous.result
    body = dict(item, text=original, id=job)

    def worker():
        try:
            replies.put(api.preview_transform(body)["text"])
        except Exception as exc:
            replies.put(exc)

    def receive():
        if root.transform_job != job:
            return
        try:
            result = replies.get_nowait()
        except queue.Empty:
            root.after(50, receive)
            return
        root.transform_job = None
        root.transform_api = None
        root.transform_home = None
        root.hotkeys.transform_escape(False)
        # The helper may have received Escape before this poll, with its
        # queued action still waiting for the next hotkey drain.
        if root.hotkeys.transform_cancelled.is_set() is True:
            root._say("Rewrite cancelled")
            return
        if isinstance(result, Exception) or not result.strip() or "\x00" in result:
            root._say("Couldn’t rewrite. Your text is unchanged.")
            return
        if result == (previous.result if previous else selection.text):
            root._say("Your text looks good!")
            return
        safe = (not home.session.capturing and foreground_hwnd() == owner and selection.focused())
        applied = safe and (selection.update(result) if previous else selection.replace(result))
        change = (home, selection, owner, Change(item, original, undo_text, result, applied))
        root.transform_change = change
        root.after(120000, lambda: expire(root, job))
        root.transform_change_id = job
        root._say("Done." if applied else "Text changed or unavailable.", frames=320,
                  action="transform_changes", action_label="See changes" if applied else "Copy result")

    threading.Thread(target=worker, daemon=True).start()
    root.after(50, receive)


def expire(root, job):
    if root.transform_change_id == job:
        root.transform_change = None


def show_changes(root):
    change = vars(root).get("transform_change")
    if not change:
        return
    home, selection, owner, edit = change
    result = edit.result
    if not edit.applied:
        root.clipboard_clear()
        root.clipboard_append(result)
        root._say("Copied")
        return
    existing = vars(root).get("transform_window")
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.destroy()
        except tk.TclError:
            pass
        root.transform_window = None
    win = root.transform_window = tk.Toplevel(root)
    win.title(edit.item["name"])
    win.attributes("-topmost", True)
    for label, text in (("Original", edit.original), ("Rewrite", result)):
        ttk.Label(win, text=label).pack(anchor="w", padx=16, pady=(12, 4))
        field = tk.Text(win, width=50, height=6, wrap="word", relief="flat", padx=10, pady=8)
        field.insert("1.0", text)
        field.configure(state="disabled")
        field.pack(expand=True, fill="both", padx=16)
    status = tk.StringVar(win)
    ttk.Label(win, textvariable=status).pack(anchor="w", padx=16)
    bar = ttk.Frame(win)
    bar.pack(fill="x", padx=12, pady=(0, 12))

    def close(event=None):
        if vars(root).get("transform_window") is win:
            root.transform_window = None
        try:
            win.destroy()
        except tk.TclError:
            pass
        restore_panel_target(owner)

    def finish_undo(deadline):
        try:
            if not win.winfo_exists():
                return
        except tk.TclError:
            return
        if root.transform_change is not change or root.transform_job or home.session.capturing:
            status.set("This change is no longer available.")
            return
        if foreground_hwnd() == owner:
            if selection.focused() and selection.update(edit.undo_text):
                root.transform_change = None
                close()
                root._say("Original restored")
            else:
                status.set("Text changed or unavailable. Use Undo in the original app.")
            return
        if time.monotonic() < deadline:
            root.after(25, lambda: finish_undo(deadline))
            return
        status.set("Text changed or unavailable. Use Undo in the original app.")

    def undo():
        if root.transform_change is not change or root.transform_job or home.session.capturing:
            status.set("This change is no longer available.")
            return
        restore_panel_target(owner)
        if foreground_hwnd() == owner:
            finish_undo(time.monotonic())
        else:
            root.after(25, lambda: finish_undo(time.monotonic() + 0.5))

    def again(item, retry=False):
        if root.transform_change is change and not root.transform_job and not home.session.capturing:
            close()
            _run(root, home, item, selection, owner, previous=edit, retry=retry)
        else:
            status.set("This change is no longer available.")

    def copy():
        root.clipboard_clear()
        root.clipboard_append(result)
        status.set("Copied")

    menu = ttk.Menubutton(bar, text="Transform again")
    choices = tk.Menu(menu, tearoff=False)
    for item in transforms.catalog(home.profile).values():
        choices.add_command(label=item["name"], command=lambda item=item: again(item))
    menu.configure(menu=choices)
    menu.pack(side="left", expand=True)
    for label, command in (("Undo", undo), ("Retry", lambda: again(edit.item, True)), ("Copy", copy), ("Done", close)):
        ttk.Button(bar, text=label, command=command).pack(side="left", expand=True)
    win.bind("<Escape>", close)
    win.protocol("WM_DELETE_WINDOW", close)
    win.lift()
    mac_activate(os.getpid())
