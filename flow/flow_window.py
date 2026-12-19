"""The core-process Flow window: notes and Ask conversations beside the work.

The controller is usable with a recording canvas and fake session. The optional
Tk view, installed by :func:`attach_tk`, is only an adapter over this public
behaviour, which keeps drawing and actions testable without a desktop.
"""

from __future__ import annotations

import queue
import re
import secrets
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass, field
from typing import Callable

from . import kinds, theme
from .exports import save_download
from .flow_notes import ASK_LINE, REFINE_PROMPT, NoteStore, YOU_SAID, YOU_TYPED
from .flow_window_model import JobView, answer_style_rows, job_view, perspective_rows, version_rows

WINDOW_W, WINDOW_H, STRIP_H = 460, 640, 44
_SYSTEM_THEME = [0.0, False]
_LINK = re.compile(r"\[([^]]+)]\((https?://[^)]+)\)")
_INLINE = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*)")
_NOTE_INLINE = re.compile(r"`[^`]+`|\*\*[^*]+\*\*|(?<!\*)\*[^*]+\*(?!\*)|<u>[^<]+</u>")


def _system_dark() -> bool:
    now = time.monotonic()
    if now - _SYSTEM_THEME[0] < 1:
        return _SYSTEM_THEME[1]
    dark = False
    try:
        if sys.platform == "darwin":
            answer = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=1, check=False,
            )
            dark = answer.returncode == 0 and answer.stdout.strip() == "Dark"
        elif sys.platform == "win32":
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                dark = winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        dark = False
    _SYSTEM_THEME[:] = [now, dark]
    return dark


def render_answer(widget, markdown: str, open_link=None, clear: bool = True,
                  palette=None, *, editable=False) -> None:
    """Render a Markdown answer as Tk text, with semantic tags and real links."""
    opener = open_link or webbrowser.open
    if clear:
        widget.delete("1.0", "end")
    colors = palette or theme.LIGHT
    widget.tag_config("heading", font=("IBM Plex Sans", 16, "bold"),
                      foreground=colors["ink"], spacing1=8, spacing3=6)
    widget.tag_config("list", lmargin1=16, lmargin2=30, spacing3=3)
    widget.tag_config("code", font=("IBM Plex Mono", 12),
                      foreground=colors["ink-2"], background=colors["sheet-sunken"])
    widget.tag_config("bold", font=("IBM Plex Sans", 14, "bold"))
    widget.tag_config("link", foreground=colors["waiting-text"], underline=True)
    link_count = 0
    link_prefix = secrets.token_hex(6)
    links = getattr(widget, "_flow_links", None)
    if clear or links is None:
        links = {}
        widget._flow_links = links

    def inline(text: str, tags=()) -> None:
        nonlocal link_count
        pos = 0
        for match in _LINK.finditer(text):
            _plain(text[pos:match.start()], tags)
            link_count += 1
            unique = f"link-{link_prefix}-{link_count}"
            url = match.group(2)
            links[unique] = url
            callback = lambda _event=None, dest=url: opener(dest)
            widget.insert("end", match.group(1), (*tags, "link", unique))
            widget.tag_bind(unique, "<Button-1>", callback)
            pos = match.end()
        _plain(text[pos:], tags)

    def _plain(text: str, tags=()) -> None:
        pos = 0
        for match in (_NOTE_INLINE if editable else _INLINE).finditer(text):
            if match.start() > pos:
                widget.insert("end", text[pos:match.start()], tags)
            token = match.group(0)
            if token.startswith("`"):
                widget.insert("end", token[1:-1], (*tags, "code"))
            elif token.startswith("**"):
                widget.insert("end", token[2:-2], (*tags, "bold"))
            elif token.startswith("<u>"):
                widget.insert("end", token[3:-4], (*tags, "underline"))
            else:
                widget.insert("end", token[1:-1], (*tags, "italic"))
            pos = match.end()
        if pos < len(text):
            widget.insert("end", text[pos:], tags)

    in_code = False
    for raw in (markdown or "").splitlines():
        if raw.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            widget.insert("end", raw + "\n", ("code", "code-block"))
        elif raw.startswith("#"):
            heading = raw.lstrip("#").strip()
            inline(heading, ("heading",))
            widget.insert("end", "\n", ("heading",))
        elif re.match(r"^\s*([-+*]|\d+[.)])\s+", raw):
            item = re.sub(r"^\s*([-+*]|\d+[.)])\s+", "", raw)
            if editable and re.match(r"^\[([ xX])\] ", item):
                inline(("☐ " if item[1] == " " else "☑ ") + item[4:], ("list",))
            elif editable and re.match(r"^\d+[.)] ", raw):
                inline(raw, ("list",))
            else:
                inline("• " + item, ("list",))
            widget.insert("end", "\n", ("list",))
        elif not raw.strip():
            widget.insert("end", "\n")
        else:
            inline(raw)
            widget.insert("end", "\n")


class ConversationStore:
    """Kept conversations behind the same History choice as the rest of Flow."""

    def __init__(self, history) -> None:
        self.history = history

    def list(self) -> list[dict]:
        if getattr(self.history, "choice", "") != "keep":
            return []
        return self.history.conversations()

    def resume(self, session, conversation: str) -> str:
        if getattr(self.history, "choice", "") != "keep":
            return "that conversation is not kept while History is off"
        entries = self.history.conversation(conversation)
        if not entries:
            return "that conversation is no longer kept"
        return session.resume(conversation, entries)


class PillLanding:
    """The pill's captured target and existing hold landing path, for other surfaces."""

    def __init__(self, pill) -> None:
        self.pill = pill

    def capture(self):
        return (getattr(self.pill, "paste_target", None),
                getattr(self.pill.session, "target_app", "") or "")

    def preview(self, target) -> str:
        return getattr(self.pill.session, "target_app", "") or ""

    def land(self, text: str, target) -> str:
        return self.pill.deliver_to(text, target)

    def start_dictation(self) -> None:
        self.pill._talk_start()

    def stop_dictation(self) -> None:
        self.pill._talk_end(send=False)

    @property
    def ask_recording(self) -> bool:
        window = getattr(self.pill, "_click_window", None)
        if window is not None:
            return window.capture_mode == "ask" and (self.pill._handsfree or self.pill._press_talking)
        return (self.pill._click_utterance and self.pill._press_talking
                and self.pill.session.mode == "converse")

    def start_ask(self) -> None:
        if not self.ask_recording:
            self.pill._toggle_capture("converse")

    def stop_notes(self) -> None:
        if self.pill._click_window is not None and self.pill._click_window.capture_mode == "notes":
            self.pill._toggle_capture("refine")

    def stop_ask(self) -> None:
        if self.ask_recording:
            self.pill._toggle_capture("converse")


@dataclass
class Refinement:
    source_version: str
    style: str
    label: str
    result: str = ""


@dataclass
class FlowTab:
    id: str
    kind: str
    title: str
    target: object = None
    target_app: str = ""
    exchanges: list = field(default_factory=list)
    answer: str = ""
    streaming: str = ""
    subtitle: str = ""
    drawer_answer: str = ""
    choose_style: bool = False
    refinement: Refinement | None = None
    refine_notice: str = ""


class FlowWindow:
    def __init__(self, session, notes: NoteStore, landing=None) -> None:
        self.session = session
        self.notes = notes
        self.landing = landing
        history = getattr(session, "history", None)
        self.conversations = ConversationStore(history) if history is not None else None
        self.tabs: list[FlowTab] = []
        self.composer_drafts: dict[tuple[str, str], str] = {}
        self.current: FlowTab | None = None
        self.empty_notes = False
        self.native_notes = False
        self.in_home = False
        self._home_ask_focus = None
        self._home_note_focus = None
        self._home_note_caret = None
        self.compact = sys.platform == "win32"
        self._compact_library = False
        self._expanded_library = True
        self._last_note: FlowTab | None = None
        self.capture_mode = ""
        self.capture_finishing = False
        self.visible = False
        self.activated = False
        self.windows = sys.platform == "win32"
        self.minimised = False
        self.previewing = False
        self.ask_drawer = False
        self.versions_open = False
        self.selected_version = ""
        self.perspectives_open = False
        self.perspective_repeat = False
        self.more_open = False
        self.composer_text = ""
        self.job_changes_open = False
        self.streaming = ""
        self.answer = ""
        self.notice = ""
        self.view = None
        self._sync: Callable[[], None] = lambda: None
        self._events: queue.SimpleQueue = queue.SimpleQueue()
        self._refining_note = ""
        self._dictating_note = ""
        self._dictation_stopping = False
        self._live_tab: FlowTab | None = None
        self._streaming_stopped = False

    @property
    def palette(self):
        profile = getattr(self.session, "profile", None)
        choice = getattr(profile, "theme", "light")
        return theme.DARK if choice == "dark" or (choice == "system" and _system_dark()) else theme.LIGHT

    def toggle_theme(self) -> None:
        profile = getattr(self.session, "profile", None)
        if profile is None:
            return
        previous = profile.theme
        profile.theme = "light" if self.palette is theme.DARK else "dark"
        if not profile.save():
            profile.theme = previous
            self.notice = "Could not save the theme."
        self._sync()

    @property
    def library_mode(self) -> str:
        if self.capture_mode:
            return self.capture_mode
        return "ask" if self.current and self.current.kind == "conversation" else "notes"

    @property
    def sidebar_visible(self) -> bool:
        return self._compact_library if self.compact else self._expanded_library

    def home_note_focus(self, item, version, selection):
        self._home_note_focus = None
        if (self.in_home and self.current and self.current.kind == "note"
                and self.current.id == item and not self.capture_mode
                and isinstance(selection, list) and len(selection) == 2
                and all(type(i) is int for i in selection)):
            self._home_note_focus = (item, version, *selection, time.monotonic())

    def home_note_caret(self, note):
        caret = self._home_note_caret
        if caret and caret[:2] == (note.id, note.versions[-1].id):
            return caret[2]

    def insert_home_note(self, text: str) -> bool:
        if not self._home_note_focus or not self.in_home or not self.visible or self.capture_mode:
            return False
        item, version, start, end, seen = self._home_note_focus
        note = self.current_note
        if (time.monotonic() - seen > 2 or not note or note.id != item
                or note.versions[-1].id != version or self.current.refinement):
            return False
        # WebKit textarea offsets count UTF-16 code units, including emoji.
        raw = note.text.encode("utf-16-le")
        if not 0 <= start <= end <= len(raw) // 2:
            return False
        try:
            before = raw[:2 * start].decode("utf-16-le")
            after = raw[2 * end:].decode("utf-16-le")
        except UnicodeDecodeError:
            return False
        if before and not before[-1].isspace() and text[:1].isalnum():
            before += " "
        if after[:1].isalnum() and text and not text[-1].isspace():
            after = " " + after
        updated = self.dictate_note(before + text + after)
        caret = len((before + text).encode("utf-16-le")) // 2
        version = updated.versions[-1].id
        self._home_note_caret = (item, version, caret)
        self._home_note_focus = (item, version, caret, caret, seen)
        return True

    def home_ask_focus(self, item, focused: bool) -> None:
        # A withdrawn Tk editor is also the backing store for Home. Its own
        # keyboard focus cannot tell us which document is active in WebKit.
        if (focused and self.in_home and self.current and self.current.kind == "conversation"
                and self.current.id == item and not self.capture_mode):
            self._home_ask_focus = (item, time.monotonic())
        elif self._home_ask_focus and self._home_ask_focus[0] == item:
            self._home_ask_focus = None

    def insert_home_ask(self, text: str) -> bool:
        if not self._home_ask_focus or not self.in_home or not self.visible or not self.view:
            return False
        item, seen = self._home_ask_focus
        if (time.monotonic() - seen > 2 or self.capture_mode or not self.current
                or self.current.kind != "conversation" or self.current.id != item):
            return False
        before = self.view.capture_input()
        gap = " " if before and not before[-1].isspace() and text[:1].isalnum() else ""
        self.view.set_capture_input(before + gap + text)
        return True

    def dock_in_home(self) -> bool:
        home = getattr(self.session, "home", None)
        if getattr(home, "flow_window", None) is not self:
            return False
        self._flush_note()
        why = home.open(self.library_mode, section="editor")
        if why:
            self.notice = why
            return False
        self.in_home = True
        self.compact = self.activated = self._compact_library = False
        self._refresh()
        return True

    def toggle_compact(self) -> None:
        if self.compact and self.dock_in_home():
            return
        returning_to_note = self.in_home and self.library_mode == "notes" and not self.capture_mode
        self.in_home = False
        self._flush_note()
        self.compact = not self.compact
        self._compact_library = False
        self._refresh()
        if returning_to_note:
            self.activate()

    def toggle_sidebar(self) -> None:
        if self.capture_mode:
            return
        self._flush_note()
        if self.compact:
            self._compact_library = not self._compact_library
        else:
            self._expanded_library = not self._expanded_library
        self._refresh()

    def unsent_questions(self) -> dict[str, str]:
        """Return short labels for draft-only tabs, without persisting them in History."""
        labels = {}
        for tab in self.tabs:
            if tab.kind != "conversation" or tab.exchanges:
                continue
            text = self.composer_drafts.get((tab.kind, tab.id), "")
            if tab is self.current and self.view and not self.capture_mode:
                text = self.view.capture_input()
            if isinstance(text, str) and text.strip():
                labels[tab.id] = text.strip()[:80]
        return labels

    def library_items(self) -> list[dict]:
        """Keep Notes independent of History. Include the current unsaved Ask."""
        if self.library_mode == "notes":
            rows = [dict(id=n.id, title=n.title, text=n.text, at=n.versions[-1].at)
                    for n in self.notes.list()]
        else:
            kept = self.conversations.list() if self.conversations else []
            chats = {c["conv"]: dict(id=c["conv"], title=c.get("title") or "New conversation",
                                     text=c.get("ws", ""), at=c.get("last", 0))
                     for c in kept}
            for tab in self.tabs:
                if tab.kind != "conversation":
                    continue
                # A cleared or expired conversation must not reappear via
                # an old in-memory tab. The active conversation stays usable.
                if tab is not self.current and tab.id not in chats:
                    draft = self.composer_drafts.get((tab.kind, tab.id), "")
                    if not tab.exchanges and draft.strip():
                        chats[tab.id] = dict(id=tab.id, title="Unsent draft", text=draft, at=0)
                    continue
                recent = tab.exchanges[-1] if tab.exchanges else {}
                row = chats.setdefault(tab.id, dict(id=tab.id, title=tab.title, text="",
                                                     at=recent.get("at", 0)))
                if recent.get("text") and recent["text"] != row["title"]:
                    row["text"] = recent["text"]
            rows = list(chats.values())
        return sorted(rows, key=lambda row: row["at"], reverse=True)

    def switch_library(self, mode: str) -> None:
        if self.capture_mode:
            return
        self._flush_note()
        self._compact_library = False
        self._close_transients()
        self.visible, self.minimised = True, False
        if mode == "ask":
            self.open_conversation()
        elif self._last_note is not None:
            self.select_tab(self._last_note)
        else:
            self.open("notes")

    def select_library_item(self, item_id: str) -> None:
        if self.capture_mode:
            return
        self._flush_note()
        self._compact_library = False
        self._close_transients()
        if self.library_mode == "notes":
            self.open_note(item_id)
        elif self.current is None or self.current.id != item_id:
            if getattr(self.session, "agent_busy", False) is True:
                raise ValueError("Wait for the current answer before changing conversations")
            self.open_conversation(item_id)
        else:
            self._refresh()

    def delete_library_item(self, kind: str, item_id: str) -> None:
        """Remove the selected item and retire any tabs that could reopen it."""
        if not item_id or kind not in ("note", "conversation"):
            raise ValueError("Choose a note or conversation first")
        if self.capture_mode or self._dictating_note or self._live_tab is not None:
            raise ValueError("Finish recording first")
        if self._refining_note or getattr(self.session, "agent_busy", False) or self.session.asking:
            raise ValueError("Wait for the current answer first")
        self._flush_note()
        selected = self.current and (self.current.kind, self.current.id) == (kind, item_id)
        if kind == "note":
            self.notes.delete(item_id)
            if self._last_note and self._last_note.id == item_id:
                self._last_note = None
        else:
            active = self.session.conversation == item_id
            removed = self.conversations and self.conversations.history.remove_conversation(item_id)
            if active:
                self.session.new_conversation()
            elif not removed and not self.composer_drafts.get((kind, item_id)):
                raise ValueError("This conversation is already gone")
        self.composer_drafts.pop((kind, item_id), None)
        self.tabs[:] = [t for t in self.tabs if (t.kind, t.id) != (kind, item_id)]
        if selected:
            self.current = None
            self._close_transients()
            if kind == "conversation":
                self.answer = self.streaming = self.composer_text = ""
                self.open_conversation()
                return
            remaining = self.notes.list()
            if remaining:
                self.open_note(max(remaining, key=lambda n: n.versions[-1].at).id)
                return
            self.empty_notes = True
        self._refresh()

    def ask_workspaces(self):
        """Use the running agent's folder, even if the saved preference differs."""
        from .profile import path_key

        current = getattr(self.session, "workspace", None) or ""
        recent = getattr(getattr(self.session, "profile", None), "workspaces", ()) or ()
        choices = {}
        for path in (current, *recent):
            if path:
                choices.setdefault(path_key(path), path)
        return current, list(choices.values())

    def switch_ask_workspace(self, path: str) -> None:
        """Move only the unsent text across the session's conversation boundary."""
        from pathlib import Path
        from .profile import path_key

        s, tab = self.session, self.current
        if self.capture_mode or self.library_mode != "ask" or not tab or tab.id != s.conversation:
            raise ValueError("Return to the active chat after recording to change workspace.")
        if getattr(s, "agent_busy", False) or s.asking or self.streaming:
            raise ValueError("Wait for the answer before switching workspace.")
        if path_key(path or None) == path_key(s.workspace):
            return
        if path and not Path(path).is_dir():
            raise ValueError("That folder is no longer available. Choose another workspace.")
        draft = self.view.capture_input()
        self._keep_current_conversation()
        if not s.set_workspace(path or None):
            raise ValueError("Workspace unchanged. Check the folder and try again.")
        # set_workspace starts a fresh thread but can retain the previous reply.
        s.reply = ""
        self.open_conversation()
        self.view.set_capture_input(draft)
        self.composer_drafts.pop((tab.kind, tab.id), None)

    def new_library_item(self) -> None:
        if self.capture_mode:
            return
        self._flush_note()
        self._compact_library = False
        self._close_transients()
        if self.library_mode == "ask":
            if getattr(self.session, "agent_busy", False) is True:
                raise ValueError("Wait for the current answer before starting a conversation")
            self._keep_current_conversation()
            self.session.new_conversation()
            self.open_conversation()
        else:
            self.new_note()

    def begin_capture(self, mode: str) -> None:
        # Keep the editor transient until Stop so silence creates no empty note.
        self._flush_note()
        self._compact_library = False
        self._capture_spoken = ""
        self._capture_prefix = ""
        self._capture_display = ""
        self.capture_mode = mode
        self.capture_finishing = False
        if mode == "ask":
            self.open("conversation")
        else:
            self._close_transients()
            self.visible = True
            self.minimised = self.activated = False
            self._refresh()

        if sys.platform == "darwin" and not self.in_home:
            self.activate()

    def preview_dictation(self, text: str) -> None:
        """Revise only the current utterance. A rejected decode removes its preview."""
        self.update_capture(text, interim=True)

    def append_dictation(self, text: str) -> None:
        self.preview_dictation(text)
        # Each settled phrase belongs to the editor, including on Stop.
        self._capture_spoken = ""

    def update_capture(self, spoken: str, *, interim=False) -> None:
        """Draft events are cumulative. Interim words instead replace one phrase."""
        if not self.capture_mode or self.view is None or spoken == self._capture_spoken:
            return
        current = self.view.capture_input()
        previous = self._capture_spoken
        if not previous:
            self._capture_prefix = current
        if interim and previous:
            # Replace the last prediction only. Preserve edits before and after
            # it, and never restore an outdated prefix over the writer's changes.
            span = self._capture_display[len(self._capture_prefix):]
            start = len(self._capture_prefix)
            if not current.startswith(self._capture_display):
                if not span or current.count(span) != 1:
                    return
                start = current.index(span)
            suffix = current[start + len(span):]
            prefix = self._capture_prefix = current[:start]
            space = " " if prefix and not prefix[-1].isspace() and spoken[:1].isalnum() else ""
            self._capture_display = prefix + space + spoken
            self._capture_spoken = spoken
            self.view.set_capture_input(self._capture_display + suffix)
            return
        if previous and current == self._capture_display and current.endswith(previous):
            # A correction or undo can replace a whole settled phrase.
            current = current[:-len(previous)]
            if current == self._capture_prefix + " ":
                current = self._capture_prefix
            addition = spoken
        elif spoken.startswith(previous):
            # Typing between bursts must survive the next cumulative decode.
            addition = spoken[len(previous):]
        elif previous and previous in current:
            start = current.rfind(previous)
            current = current[:start] + spoken + current[start + len(previous):]
            addition = ""
        else:
            # The writer has edited the spoken text itself. Keep their edits.
            addition = ""
        if current and not current[-1].isspace() and addition[:1].isalnum():
            current += " "
        self._capture_spoken = spoken
        self._capture_display = current + addition
        self.view.set_capture_input(self._capture_display)

    def commit_capture(self) -> None:
        """Include the last decode and any field edits in the single Stop action."""
        if not self.capture_mode or self.view is None:
            return
        draft = self.session.draft
        self.update_capture(draft.text)
        composed = self.view.capture_input()
        if composed != draft.text:
            draft.set(composed)

    def capture_sent(self) -> None:
        if self.capture_mode == "ask" and self.view is not None:
            self.view.set_capture_input("")
            self._capture_spoken = ""

    def finishing_capture(self) -> None:
        if self.capture_mode:
            self.capture_finishing = True
            self._refresh()

    def stop_capture(self) -> None:
        if self.capture_mode and not self.capture_finishing:
            stop = self.landing.stop_ask if self.capture_mode == "ask" else self.landing.stop_notes
            stop()

    def finish_note_dictation(self) -> None:
        if self.capture_mode == "notes" and self.view is not None:
            self.preview_dictation("")
            text = self.view.capture_input()
            if text.strip():
                self.capture_mode = ""
                self.capture_finishing = False
                self.new_note(text, YOU_SAID)

    def end_capture(self) -> None:
        if self.capture_mode:
            if self.capture_mode == "ask":
                self.preview_dictation("")
            self.capture_mode = ""
            self.capture_finishing = False
            self._refresh()

    def _capture_target(self):
        capture = getattr(self.landing, "capture", None)
        return capture() if callable(capture) else (None, "")

    def new_note(self, text: str = "", label: str = YOU_TYPED,
                 target=None, target_app: str = "", *, choose_style=False):
        self._flush_note()
        self._compact_library = False
        if target is None or (not target_app and not choose_style):
            captured, app = self._capture_target()
            target = captured if target is None else target
            target_app = target_app or app
        note = self.notes.create(text, label)
        tab = FlowTab(note.id, "note", note.title, target, target_app, choose_style=choose_style)
        self.tabs.append(tab)
        self.current = tab
        self.previewing = False
        self._refresh()
        return note

    def _flush_note(self):
        if self.view is not None:
            self.view.flush_note()

    def open_refine_note(self, text: str, *, target=None, target_app=""):
        """Save the spoken original and let the user choose how to write it."""
        self.capture_mode = ""
        self.capture_finishing = False
        self._flush_note()
        self._keep_current_conversation()
        self._close_transients()
        self.visible = True
        self.minimised = self.activated = False
        return self.new_note(text, YOU_SAID, target, target_app, choose_style=True)

    def show_refine_styles(self, show=None):
        self._flush_note()
        tab = self.current
        if tab is None or tab.kind != "note":
            return
        self._close_transients()
        tab.choose_style = not tab.choose_style if show is None else show
        tab.refine_notice = ""
        self._refresh()

    def preview_refinement(self, style: str) -> bool:
        self._flush_note()
        note, tab = self.current_note, self.current
        if not note or not kinds.valid(style):
            return False
        if tab.refinement and not tab.refinement.result:
            return False
        if not note.text.strip():
            tab.refine_notice = "Add some words before refining."
            self._refresh()
            return False
        preview = Refinement(note.versions[-1].id, kinds.get(style).label,
                             "Rewrite " + kinds.written(style))
        tab.refinement = preview
        tab.choose_style = False
        tab.refine_notice = ""

        def complete(text, error):
            if tab.refinement is not preview:
                return
            if text:
                preview.result = text
            else:
                tab.refinement = None
                tab.choose_style = True
                tab.refine_notice = error or "No refinement returned. Try again."
            if self.current is tab:
                self._refresh()

        refine = getattr(self.session, "refine_writing", None)
        if not callable(refine) or not refine(note.text, style, complete=complete):
            complete(None, "Rewrite is unavailable. Try again shortly.")
            return False
        self._refresh()
        return True

    def discard_refinement(self):
        self.current.refinement = None
        self.current.refine_notice = ""
        self._refresh()

    def accept_refinement(self):
        self._flush_note()
        tab = self.current
        preview = tab.refinement
        if not preview or not preview.result:
            return
        tab.refinement = None
        if preview.source_version != self.current_note.versions[-1].id:
            tab.refine_notice = "Note changed. Choose a style to refine the latest version."
            tab.choose_style = True
            self._refresh()
            return
        tab.refine_notice = ""
        self._update_note(preview.result, preview.label)

    def start_dictation(self) -> bool:
        note = self.current_note
        start = getattr(self.landing, "start_dictation", None)
        if note is None or not callable(start):
            return False
        choose = getattr(self.session, "toggle_mode", None)
        if callable(choose):
            choose(to="dictate")
        self._dictating_note = note.id
        start()
        return True

    def stop_dictation(self) -> None:
        if not self._dictating_note:
            return
        self.pump_events()
        stop = getattr(self.landing, "stop_dictation", None)
        if callable(stop):
            stop()
        self._dictation_stopping = True

    @property
    def ask_recording(self) -> bool:
        return getattr(self.landing, "ask_recording", False) is True

    @property
    def ask_live(self):
        return vars(self.session).get("ask_live")

    @property
    def live_available(self) -> bool:
        live = self.ask_live
        return live is not None and (getattr(live, "hands_free", False) is True or
                                     (sys.platform == "darwin" and getattr(live, "available", True)))

    def toggle_hands_free(self) -> None:
        live = self.ask_live
        if live is None:
            return
        if live.enabled:
            self.stop_live()
        elif (self.can_ask and not self.capture_mode and not self.ask_recording
              and not self.session.agent_busy and self.visible and not self.minimised
              and (self.current is None or self.current.kind == "conversation")):
            live.toggle(hands_free=True)
            self._live_tab = self.current if live.enabled else None
        self._refresh()

    def toggle_live(self) -> None:
        live = self.ask_live
        if live is None:
            return
        if live.enabled:
            self.stop_live()
        elif (self.live_available and self.visible and not self.minimised and self.can_ask and not self.ask_recording
              and (self.current is None or self.current.kind == "conversation")):
            live.toggle()
            self._live_tab = self.current if live.enabled else None
        self._refresh()

    def live_stopped(self) -> None:
        self._live_tab = None

    def stop_live(self) -> None:
        self.live_stopped()
        live = self.ask_live
        if live is not None and live.enabled:
            live.stop()

    def start_conversation_dictation(self) -> bool:
        live = self.ask_live
        if live is not None and live.enabled:
            return False
        start = getattr(self.landing, "start_ask", None)
        # The empty window has an "Ask anything" composer too.
        if (self.current is not None and self.current.kind != "conversation") or not callable(start):
            return False
        self._streaming_stopped = False
        start()
        return True

    def stop_conversation_dictation(self) -> None:
        stop = getattr(self.landing, "stop_ask", None)
        if callable(stop):
            stop()

    def expand_draft(self, text: str = "", target=None, target_app: str = ""):
        draft = getattr(self.session, "draft", None)
        text = text or getattr(draft, "text", "")
        note = self.new_note(text, YOU_SAID, target, target_app)
        if self.current is not None:
            self.current.subtitle = "From the held draft"
            since = getattr(draft, "held_since", None)
            if since is not None and text == draft.text:
                minutes = int((time.monotonic() - since) // 60)
                if minutes > 0:
                    self.current.subtitle = f"From the draft held {minutes} min ago"
            self.current.title = "Held draft"
        clear = getattr(draft, "clear", None)
        if callable(clear):
            clear()
        self.visible = True
        self.activated = False
        self._refresh()
        return note

    @property
    def current_note(self):
        if self.current is None or self.current.kind != "note":
            return None
        return self.notes.get(self.current.id)

    def _update_note(self, text: str, label: str):
        note = self.current_note
        if note is None:
            raise ValueError("choose a note first")
        changed = self.notes.update(note.id, text, label)
        self.current.title = changed.title
        self.current.refine_notice = ""
        self._refresh()
        return changed

    def type_note(self, text: str):
        return self._update_note(text, YOU_TYPED)

    def dictate_note(self, text: str):
        return self._update_note(text, YOU_SAID)

    def refine_note(self, text: str):
        return self._update_note(text, REFINE_PROMPT)

    def refine_current_note(self) -> bool:
        note = self.current_note
        refine = getattr(self.session, "refine_writing", None)
        if note is None or not callable(refine):
            return False
        if not refine(note.text, "prompt"):
            return False
        self._refining_note = note.id
        return True

    def add_line_to_note(self, text: str):
        note = self.current_note
        if note is None:
            raise ValueError("choose a note first")
        joined = note.text + ("\n" if note.text and not note.text.endswith("\n") else "") + text
        return self._update_note(joined, ASK_LINE)

    def preview_send(self) -> str:
        if self.current_note is None:
            return ""
        self.previewing = True
        self._refresh()
        return "Paste preview"

    def back_to_editing(self) -> None:
        self.previewing = False
        self._refresh()

    def _land(self, text: str) -> str:
        if self.current is None or self.landing is None:
            return "not pasted: no target window is available"
        land = getattr(self.landing, "land", None)
        if not callable(land):
            return "not pasted: no landing is available"
        problem = land(text, self.current.target) or ""
        self.notice = problem
        if not problem:
            self.previewing = False
        self._refresh()
        return problem

    def send_note(self) -> str:
        self._flush_note()
        note = self.current_note
        if note is not None and not self.current.target:
            return "No app is available to paste into. Use Copy instead."
        return self._land(note.text) if note is not None else "not pasted: choose a note first"

    def use_as_prompt(self, text: str) -> str:
        return self._land(text)

    def to_note(self, text: str):
        current = self.current
        target = getattr(current, "target", None)
        app = getattr(current, "target_app", "")
        return self.new_note(text, ASK_LINE, target, app)

    def keep(self, text: str):
        current = self.current
        note = self.to_note(text)
        self.current = current
        self._refresh()
        return note

    def read_aloud(self, text: str) -> bool:
        live = self.ask_live
        if live is not None and live.enabled:
            # Use the player that mutes capture to avoid transcribing our own voice.
            return live.read_aloud(text)
        speaker = getattr(self.session, "speaker", None)
        say = getattr(speaker, "say", None)
        if not callable(say):
            return False
        say(text)
        return True

    def ask(self, question: str, *, spoken=False) -> str:
        if self.capture_mode:
            return "Finish recording first"
        if not self.can_ask:
            return "no agent CLI found - choose an agent first"
        why = self.session.ask(question, spoken=True) if spoken else self.session.ask(question)
        self.notice = why
        if not why:
            self._streaming_stopped = False
        self._refresh()
        return why

    def ask_about_note(self, question: str) -> str:
        self._flush_note()
        note = self.current_note
        if note is None:
            return "choose a note first"
        self.current.choose_style = False
        self.ask_drawer = True
        prompt = (f"{question}\n\nAnswer about this Markdown note:\n"
                  f"<note>\n{note.text}\n</note>")
        return self.ask(prompt)

    @property
    def drawer_answer(self) -> str:
        return self.current.drawer_answer if self.current is not None else ""

    def close_ask_drawer(self) -> None:
        self.ask_drawer = False
        if self.current is not None:
            self.current.drawer_answer = ""
        self.answer = ""
        self.streaming = ""
        self._refresh()

    def add_drawer_answer_to_note(self):
        answer = self.drawer_answer
        if not answer:
            raise ValueError("ask about the note first")
        return self.add_line_to_note(answer)

    @property
    def current_exchanges(self) -> list:
        if self.current is not None and self.current.kind == "conversation":
            return self.current.exchanges
        return []

    @property
    def ask_progress(self):
        if not self.session.asking and not self.streaming:
            return ""
        stage = getattr(getattr(self.session, "_voice_conversation", None), "progress", "")
        stage = stage or ("Answering" if self.streaming else "Waiting for reply")
        return f"{stage} · {int(getattr(self.session, 'waited', 0))} s"

    def message_page(self, before=None):
        """Page backwards by absolute entry position, stable while new replies arrive."""
        entries = self.current_exchanges
        end = len(entries) if before is None else before
        if type(end) is not int or not 0 <= end <= len(entries):
            raise ValueError("The conversation changed. Reopen it to continue.")
        start = max(0, end - 24)
        return start, entries[start:end]

    @property
    def current_answer(self) -> str:
        if self.current is None or self.current.kind != "conversation":
            return ""
        return self.answer or self.current.answer or next(
            (e.get("text", "") for e in reversed(self.current_exchanges)
             if e.get("kind") == "answered" and e.get("text")), "")

    def toggle_more(self) -> None:
        self.more_open = not self.more_open
        self.perspectives_open = False
        self._refresh()

    def suggestions(self) -> list[str]:
        if self.streaming or not self.current_answer:
            return []
        return ["What breaks if the worker crashes?", "Write the test first"]

    def update_composer(self, text: str) -> None:
        self.composer_text = text
        self.perspectives_open = text == "/" and self.current is not None \
            and self.current.kind == "conversation"
        if self.perspectives_open:
            self.perspective_repeat = False
        self._refresh()

    def answer_style_rows(self):
        return answer_style_rows(getattr(self.session, "profile", None))

    def choose_answer_style(self, key: str) -> bool:
        if not self.session.select_answer_style(key):
            return False
        self._refresh()
        return True

    def perspective_rows(self):
        return perspective_rows(getattr(self.session, "profile", None))

    def choose_perspective(self, perspective: str) -> bool:
        if not self.session.select_perspective(perspective):
            return False
        self.perspectives_open = False
        self.more_open = False
        self._refresh()
        return True

    def toggle_perspectives(self) -> None:
        self.perspectives_open = not self.perspectives_open
        self.perspective_repeat = self.perspectives_open
        self.more_open = False
        self._refresh()

    def toggle_perspective_choices(self) -> None:
        self.perspectives_open = not self.perspectives_open
        self.perspective_repeat = False
        self.more_open = False
        self._refresh()

    @property
    def native_session_id(self):
        last = next((e for e in reversed(self.current_exchanges)
                     if e.get("kind") == "answered" and not e.get("failed")), {})
        return last.get("native_id", "")

    def export_session(self):
        """Export the full conversation independently of either view's scroll position."""
        if self.session.asking:
            raise ValueError("Wait for the reply to finish before exporting.")
        messages = []
        for entry in self.current_exchanges:
            if entry.get("kind") == "asked":
                speaker = "You"
            elif entry.get("kind") == "answered":
                speaker = entry.get("cli") or "Assistant"
            else:
                continue
            text = entry.get("text") or entry.get("failed")
            if text:
                messages.append(f"## {speaker}\n\n{text}")
        if not messages:
            raise ValueError("No messages to export.")
        header = "# Flow Ask"
        if self.native_session_id:
            header += f"\n\nSession ID `{self.native_session_id}`"
        markdown = "\n\n".join([header, *messages]) + "\n"
        try:
            return save_download(time.strftime("Flow-Ask-%Y%m%d-%H%M%S"), ".md",
                                 markdown.encode("utf-8"))
        except OSError as exc:
            raise ValueError("Could not save the conversation in Downloads.") from exc

    def copy_session_id(self):
        session_id = self.native_session_id
        if not session_id or self.session.asking:
            raise ValueError("Wait for the agent to return a session ID.")
        self.view._copy(session_id)
        self.notice = "Session ID copied"

    @property
    def plan_answer(self):
        """Bind the switch to the visible answer and its native workspace session."""
        from .profile import path_key

        entries = self.current_exchanges
        if not entries or self.capture_mode or self.session.asking:
            return ""
        last = entries[-1]
        if (last.get("kind") == "answered" and last.get("native_id")
                and last.get("ws") and path_key(last["ws"]) == path_key(self.session.workspace)
                and not last.get("implemented")):
            return last["id"]
        return ""

    def implement_plan(self, answer_id):
        active = self.session.exchanges
        if (not answer_id or self.plan_answer != answer_id
                or not active or active[-1].get("id") != answer_id):
            raise ValueError("The plan changed. Check the latest answer.")
        why = self.session.ask("Yes, implement this plan.", implement=True)
        if why:
            raise ValueError(why)
        self._streaming_stopped = False
        self._refresh()

    def answer_actions(self, text: str) -> list[tuple[str, Callable, bool]]:
        return [
            ("Use as prompt", lambda: self.use_as_prompt(text), True),
            ("To a note", lambda: self.to_note(text), False),
            ("Keep", lambda: self.keep(text), False),
            ("Read aloud", lambda: self.read_aloud(text), False),
            ("Again as", self.toggle_perspectives, False),
        ]

    def again_as(self, perspective: str) -> str:
        question = next((e.get("text", "") for e in reversed(
            self.current_exchanges) if e.get("kind") == "asked"), "")
        if not question:
            return "ask something first"
        if not self.session.select_perspective(perspective):
            return "that perspective is not available"
        self.perspectives_open = False
        self.perspective_repeat = False
        self.more_open = False
        return self.ask(question)

    def restore_version(self, version_id: str):
        note = self.current_note
        if note is None:
            raise ValueError("choose a note first")
        restored = self.notes.restore(note.id, version_id)
        self.current.title = restored.title
        self.versions_open = False
        self._refresh()
        return restored

    def version_rows(self):
        note = self.current_note
        return version_rows(note) if note is not None else []

    @property
    def restore_label(self) -> str:
        row = next((row for row in self.version_rows() if row.id == self.selected_version), None)
        return f"Restore {row.time}" if row is not None else "Restore"

    def select_version(self, version_id: str) -> None:
        if version_id not in {row.id for row in self.version_rows()}:
            raise KeyError(version_id)
        self.selected_version = version_id
        self._refresh()

    def restore_selected_version(self):
        if not self.selected_version:
            raise ValueError("choose a version first")
        return self.restore_version(self.selected_version)

    def show_versions(self) -> None:
        self.versions_open = not self.versions_open
        if self.versions_open:
            noncurrent = [row for row in self.version_rows() if not row.current]
            self.selected_version = noncurrent[-1].id if noncurrent else ""
        self._refresh()

    def job_view(self, job) -> JobView:
        return job_view(job)

    def show_job_changes(self, number: int) -> str:
        job = next((job for job in self.job_rows if job.num == number), None)
        if job is None or getattr(job, "question", None) is None:
            raise KeyError(number)
        self.job_changes_open = not self.job_changes_open
        self._refresh()
        return job.question.detail if self.job_changes_open else ""

    def _close_transients(self) -> None:
        self.previewing = False
        self.ask_drawer = False
        self.versions_open = False
        self.perspectives_open = False
        self.more_open = False
        self.selected_version = ""
        self.job_changes_open = False

    def open_notes_shortcut(self) -> None:
        """A tap hides focused Notes or resumes the most recent note ready for typing."""
        if self.capture_mode or self._dictating_note:
            return
        if (self.visible and self.activated and not self.minimised and not self.in_home
                and self.library_mode == "notes" and self.view and self.view.has_focus()):
            self._flush_note()
            self.close()
            return
        # Undocked Mac shortcuts open the small writing panel. A docked
        # editor can still have an autosave pending, so leave it in Home.
        if sys.platform == "darwin" and not self.in_home:
            self.compact = True
        already_home = self.in_home
        self.open("notes")
        if self.current is None:
            self.new_note()
        if self.in_home:
            if already_home:
                self.dock_in_home()
        else:
            self.activate()

    def open(self, tab: str = "", item: str = "") -> None:
        if self.capture_mode and (item or self.capture_mode != "ask" or tab != "conversation"):
            return
        self._flush_note()
        self._compact_library = False
        self.visible = True
        self.activated = False
        self.minimised = False
        self._close_transients()
        if item:
            kind = "note" if tab == "notes" else "conversation"
            found = next((t for t in self.tabs if t.id == item and t.kind == kind), None)
            known_other_kind = any(t.id == item for t in self.tabs)
            if found is None and not known_other_kind and tab == "notes":
                found = self.open_note(item)
            elif found is None and not known_other_kind and tab == "conversations":
                found = self.open_conversation(item)
            if found is not None and found.kind == "conversation":
                # A Home deep link must switch the live session and answer
                # actions along with the tab shown in the transcript.
                self.select_tab(found)
                return
            if found is not None:
                self.current = found
        elif tab == "notes":
            note_tab = self._last_note
            if note_tab is None:
                stored = self.notes.list()
                if stored:
                    note_tab = self.open_note(max(stored, key=lambda n: n.versions[-1].at).id)
            self.current = note_tab
            self.empty_notes = note_tab is None
        elif tab in ("conversations", "conversation"):
            self.open_conversation()
        self._refresh()

    def open_note(self, note_id: str) -> FlowTab:
        note = self.notes.get(note_id)
        tab = next((t for t in self.tabs if t.kind == "note" and t.id == note_id), None)
        if tab is None:
            target, target_app = self._capture_target()
            tab = FlowTab(note.id, "note", note.title, target, target_app)
            self.tabs.append(tab)
        self.current = tab
        self.previewing = False
        self._refresh()
        return tab

    def activate(self) -> None:
        self.activated = True
        if self.view is not None:
            self.view.activate()

    def minimise(self) -> None:
        self.minimised = not self.minimised
        self._refresh()

    def close(self) -> None:
        if eye := vars(self.session).get("desktop_eye"):
            eye.stop()
        self.visible = False
        self.activated = False
        self.minimised = False
        if self.view is not None:
            self.view.hide()
        else:
            self._refresh()

    @property
    def job_rows(self) -> list:
        return list(getattr(getattr(self.session, "jobs", None), "jobs", []) or [])

    def answer_job(self, number: int, option: str) -> bool:
        return bool(self.session.answer_job(number, option))

    @property
    def can_ask(self) -> bool:
        return bool(getattr(self.session, "provider", "") or getattr(self.session, "cli", None))

    def _keep_current_conversation(self) -> None:
        tab = self.current
        if (tab is None or tab.kind != "conversation"
                or tab.id != getattr(self.session, "conversation", "")):
            return
        tab.exchanges = list(getattr(self.session, "exchanges", []))
        if tab.title == "New conversation":
            tab.title = next((e["text"] for e in tab.exchanges
                              if e.get("kind") == "asked" and e.get("text")), tab.title)
        tab.answer = self.answer or getattr(self.session, "reply", "") or tab.answer
        tab.streaming = self.streaming

    def select_tab(self, tab: FlowTab) -> None:
        if tab not in self.tabs:
            raise ValueError("that tab is not open")
        self._close_transients()
        if tab is self.current:
            self._refresh()
            return
        self._keep_current_conversation()
        if tab.kind == "conversation" and tab.id != getattr(self.session, "conversation", ""):
            if not tab.exchanges and self.composer_drafts.get((tab.kind, tab.id)):
                if self.session.asking or getattr(self.session, "agent_busy", False) is True:
                    raise ValueError("Wait for the current answer before changing conversations")
                # A never-sent question has no history to resume. Start with a
                # clean thread and restore the original in-memory composer.
                self.session.new_conversation()
                self.session.conversation = tab.id
            elif self.conversations is not None:
                why = self.conversations.resume(self.session, tab.id)
                if why:
                    raise ValueError(why)
            else:
                self.session.conversation = tab.id
                self.session.exchanges = list(tab.exchanges)
                self.session.reply = tab.answer
            tab.exchanges = list(getattr(self.session, "exchanges", []))
            if not tab.answer:
                tab.answer = next((e.get("text", "") for e in reversed(tab.exchanges)
                                   if e.get("kind") == "answered" and e.get("text")), "")
        self.current = tab
        self.answer = tab.answer
        self.streaming = tab.streaming
        self.previewing = False
        self._refresh()

    def open_conversation(self, conversation: str = "") -> FlowTab:
        self._streaming_stopped = False
        found = next((t for t in self.tabs if t.kind == "conversation"
                      and t.id == conversation), None) if conversation else None
        if (conversation and found is None
                and conversation != getattr(self.session, "conversation", "")):
            if self.conversations is None:
                raise ValueError("that conversation is not kept")
            why = self.conversations.resume(self.session, conversation)
            if why:
                raise ValueError(why)
        conv = str(conversation or getattr(self.session, "conversation", "conversation"))
        tab = found or next((t for t in self.tabs if t.kind == "conversation" and t.id == conv), None)
        if tab is None:
            exchanges = list(getattr(self.session, "exchanges", []))
            title = next((e.get("text", "") for e in exchanges
                          if e.get("kind") == "asked"), "New conversation")
            target, target_app = self._capture_target()
            tab = FlowTab(conv, "conversation", title or "New conversation",
                          target, target_app, exchanges=exchanges,
                          answer=getattr(self.session, "reply", "") or "")
            self.tabs.append(tab)
        self.select_tab(tab)
        self.previewing = False
        self._refresh()
        return tab

    def stop_streaming(self) -> bool:
        stop = getattr(self.session, "stop_ask", None)
        if not callable(stop):
            return False
        stopped = bool(stop())
        if stopped:
            self._streaming_stopped = True
            self.streaming = ""
            self._refresh()
        return stopped

    def offer_event(self, event) -> None:
        self._events.put(event)

    def pump_events(self) -> None:
        pending = []
        attached = getattr(self.session, "flow_window", None) is self
        if attached:
            while True:
                try:
                    pending.append(self._events.get_nowait())
                except queue.Empty:
                    break
        else:
            events = getattr(self.session, "events", None)
            if callable(events):
                pending = events()
        # Deltas are cumulative. Draw only the newest one per UI frame.
        partial = False
        for event in pending:
            kind, text = event.kind, event.text
            if kind == "draft" and self._dictating_note and text.strip():
                note_id = self._dictating_note
                note = self.notes.get(note_id)
                changed = self.notes.update(
                    note_id,
                    note.text + ("\n" if note.text and not note.text.endswith("\n") else "") + text,
                    YOU_SAID,
                )
                tab = next((t for t in self.tabs if t.id == note_id), None)
                if tab is not None:
                    tab.title = changed.title
            elif kind == "reply" and self._refining_note:
                note_id, self._refining_note = self._refining_note, ""
                changed = self.notes.update(note_id, text, REFINE_PROMPT)
                tab = next((t for t in self.tabs if t.id == note_id), None)
                if tab is not None:
                    tab.title = changed.title
            elif attached and kind in ("reply", "reply_partial"):
                # Attached Ask uses answer/window_partial. A pill result
                # must never replace the text used by conversation actions.
                continue
            elif kind in ("reply_partial", "window_partial"):
                if self._streaming_stopped:
                    continue
                self.streaming = text
                if self.ask_drawer:
                    self.answer = text
                    if self.current is not None:
                        self.current.drawer_answer = text
                partial = True
                continue
            elif kind in ("reply", "answer"):
                partial = False
                self.streaming = ""
                self.answer = text
                if self.ask_drawer and self.current is not None:
                    self.current.drawer_answer = text
            elif kind == "error":
                if not self.session.asking:
                    self.streaming = ""
                    partial = False
                self.notice = text
            elif kind == "conversation":
                self.answer = ""
                self.streaming = ""
            elif kind == "mode" and self.ask_recording:
                # Rebuilding the mic under a held press loses its release on Aqua.
                continue
            elif kind in ("state", "draft", "partial", "disarm", "note"):
                # The pill owns these updates. Rebuilding Notes on every
                # dictation frame destroys the focused editor before delivery.
                continue
            self._refresh()
        if partial:
            self._refresh()
        if self._dictation_stopping and not getattr(self.session, "busy", False):
            clear = getattr(getattr(self.session, "draft", None), "clear", None)
            if callable(clear):
                clear()
            self._dictating_note = ""
            self._dictation_stopping = False
            self._refresh()

    def recent_items(self) -> list[tuple[str, str, str]]:
        items = [("notes", note.id, note.title) for note in self.notes.list()[-3:]]
        if self.conversations is not None:
            items += [("conversations", c["conv"], c.get("title", "") or "(no question)")
                      for c in self.conversations.list()[:3]]
        return items

    def draw(self, canvas) -> None:
        """Draw the current public state through the canvas's Tk-shaped interface."""
        canvas.delete("all")
        self._keep_current_conversation()
        colors = self.palette
        canvas.create_rectangle(0, 0, WINDOW_W, STRIP_H,
                                fill=colors["canvas"], outline=colors["line"])
        x = 12
        for tab in self.tabs:
            title = tab.title if len(tab.title) <= 24 else tab.title[:23] + "…"
            canvas.create_text(x, 22, text=title, anchor="w",
                               fill=colors["ink"] if tab is self.current else colors["ink-2"],
                               font=("IBM Plex Sans", 13))
            x += 150
        canvas.create_text(WINDOW_W - 144, 22, text="+", anchor="center",
                           fill=colors["ink-2"], font=("IBM Plex Sans", 16))
        canvas.create_text(WINDOW_W - 92, 22,
                           text="Show" if self.minimised else "Minimise",
                           anchor="e", fill=colors["ink-2"], font=("IBM Plex Sans", 10))
        canvas.create_text(WINDOW_W - 12, 22, text="Close", anchor="e",
                           fill=colors["ink-2"], font=("IBM Plex Sans", 10))
        if self.windows:
            canvas.create_text(WINDOW_W - 198, 22, text="—   □", anchor="center",
                               fill=colors["ink-2"], font=("IBM Plex Sans", 12))
        if self.minimised:
            return
        if self.current is None:
            canvas.create_text(20, 82, text="Nothing open", anchor="w",
                               fill=colors["ink"], font=("IBM Plex Sans", 17, "bold"))
            canvas.create_text(20, 112,
                               text="Hold the Ask keys to ask a question, or start a note.",
                               anchor="w", fill=colors["ink-2"], font=("IBM Plex Sans", 13))
            canvas.create_text(20, 154, text="New note", anchor="w",
                               fill=colors["ink"], font=("IBM Plex Sans", 13, "bold"))
            y = 202
            for _kind, _item, title in self.recent_items():
                canvas.create_text(20, y, text=title, anchor="w",
                                   fill=colors["ink-2"], font=("IBM Plex Sans", 12))
                y += 30
            return
        canvas.create_text(16, 66, text=self.current.title, anchor="w",
                           fill=colors["ink"], font=("IBM Plex Sans", 15, "bold"))
        if self.current.kind == "note":
            note = self.notes.get(self.current.id)
            if self.previewing:
                canvas.create_text(16, 96, text="Paste preview",
                                   anchor="w", fill=colors["ink-3"],
                                   font=("IBM Plex Sans", 12))
                canvas.create_text(16, 126, text="Back to editing", anchor="w",
                                   fill=colors["ink"], font=("IBM Plex Sans", 12, "bold"))
            canvas.create_text(16, 100 if not self.previewing else 154,
                               text=note.text, anchor="nw", width=WINDOW_W - 32,
                               fill=colors["ink"], font=("IBM Plex Sans", 14))
            if self.versions_open:
                y = 124
                for version in reversed(note.versions):
                    canvas.create_text(24, y, text=version.label, anchor="w",
                                       fill=colors["ink-2"], font=("IBM Plex Sans", 12))
                    y += 24
                canvas.create_text(24, y + 8, text="Restore", anchor="w",
                                   fill=colors["ink"], font=("IBM Plex Sans", 12, "bold"))
        elif not self.can_ask:
            canvas.create_text(16, 108, text="No agent to answer.", anchor="w",
                               fill=colors["needs-you-text"],
                               font=("IBM Plex Sans", 14, "bold"))
            canvas.create_text(16, 140, text="Choose an agent", anchor="w",
                               fill=colors["ink"], font=("IBM Plex Sans", 13, "bold"))
            canvas.create_text(16, WINDOW_H - 34,
                               text="Ask again once an agent is chosen", anchor="w",
                               fill=colors["ink-3"], font=("IBM Plex Sans", 12))
        else:
            y = 100
            for entry in self.current_exchanges:
                text = entry.get("text", "")
                if entry.get("kind") == "asked":
                    lines = max(1, (len(text) + 43) // 44)
                    height = 26 + lines * 20
                    canvas.create_rectangle(WINDOW_W - 374, y - 8, WINDOW_W - 16,
                                            y + height, fill=colors["sheet-sunken"],
                                            outline=colors["line"])
                    canvas.create_text(WINDOW_W - 28, y + 8, text=text, anchor="ne",
                                       width=326, fill=colors["ink"],
                                       font=("IBM Plex Sans", 13))
                    y += height + 22
                else:
                    canvas.create_text(16, y, text=text, anchor="nw",
                                       width=WINDOW_W - 32, fill=colors["ink-2"],
                                       font=("IBM Plex Sans", 13))
                    y += 70
            for job in self.job_rows:
                question = getattr(job, "question", None)
                if question is not None:
                    canvas.create_text(16, y, text=question.title, anchor="nw",
                                       width=WINDOW_W - 32, fill=colors["ink"],
                                       font=("IBM Plex Sans", 13, "bold"))
                    canvas.create_text(16, y + 26, text=question.detail, anchor="nw",
                                       width=WINDOW_W - 32, fill=colors["ink-2"],
                                       font=("IBM Plex Sans", 12))
                    for option in question.options:
                        canvas.create_text(16, y + 58, text=option.label, anchor="w",
                                           fill=colors["ink"], font=("IBM Plex Sans", 12, "bold"))
                    y += 100
            if self.streaming:
                canvas.create_text(16, y, text=self.streaming, anchor="nw",
                                   width=WINDOW_W - 32, fill=colors["ink"],
                                   font=("IBM Plex Sans", 13))
                canvas.create_text(16, WINDOW_H - 54, text="Stop", anchor="w",
                                   fill=colors["ink"], font=("IBM Plex Sans", 12, "bold"))
            else:
                answer = self.current_answer
                if answer:
                    x = 16
                    for label, _action, _primary in self.answer_actions(answer):
                        canvas.create_text(x, WINDOW_H - 72, text=label, anchor="w",
                                           fill=colors["ink-2"], font=("IBM Plex Sans", 11))
                        x += 86

    def _refresh(self) -> None:
        # External Notes entry points share Home's editor. Keep Tk available
        # for capture input and as a fallback if Home cannot start.
        if self.native_notes and self.visible and not self.in_home and self.library_mode == "notes":
            self.notice = self.session.home.open("notes", section="editor")
            self.in_home = not self.notice
        if self.current is not None:
            self.empty_notes = False
            if self.current.kind == "note":
                self._last_note = self.current
        if self._live_tab is not None and (
            self.current is not self._live_tab or not self.visible or self.minimised or not self.can_ask
        ):
            self.stop_live()
        self._keep_current_conversation()
        self._sync()


def attach_tk(window: FlowWindow, root) -> None:
    """Attach the real Tk view in the process that owns ``root``."""
    from .flow_window_tk import TkFlowWindow

    if sys.platform == "darwin":
        from .desktop_eye import DesktopEye
        if previous := vars(window.session).get("desktop_eye"):
            previous.stop()
            if inline := getattr(previous, "inline", None):
                inline.splash.stop()
        window.session.desktop_eye = DesktopEye(window.session, root)
        if hasattr(type(root), "after"):
            root.after(500, window.session.desktop_eye.refresh)
    window.view = TkFlowWindow(window, root)
    window._sync = window.view.refresh
    window._refresh()
