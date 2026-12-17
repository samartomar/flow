"""Flow Home's API: what each page shows, and the changes it can make.

Every route is a method taking the request's JSON body and returning a dict, so the
whole surface is testable without a socket (`tests/test_home_api.py`). Reads of live
session state and every change go through `Bridge.call`, which runs them on the
session's own thread; reads of files (stats, the model cache, the device list) run here,
on the request's thread, because they touch nothing the session owns.

Settings apply now wherever the session can apply them now, and say "next launch" where
it cannot — the keyboard hook and the registered hotkeys are built once at startup, and
re-registering them from a settings page is the one change here that the OS may refuse
halfway (see `ui.Pill._gesture_menu` for why the gesture, alone, is live).
"""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from contextvars import ContextVar
from datetime import date
from pathlib import Path

from .. import answer_styles, kinds, perspectives, stats
from ..clean import TOKEN_LOGPROB_MIN, WORD_CONF_MIN
from ..edits import SEND_WORD_PRESETS, enter_word
from ..history import (
    ANSWERED,
    ASKED,
    DICTATED,
    DICTATION,
    HANDED,
    KEEP,
    OFF,
    REFINED,
    SET_ASIDE,
    NullHistory,
    matches,
)
from ..history import DAYS as HISTORY_DAYS
from ..profile import SCREEN_DEFAULT, SCREEN_MODES, STYLES_MAX
from .. import agents, agent_catalog
from ..refine import EFFORTS, NAME_MAX, STYLE_MAX, named, selectable as available, style_text
from ..session import CONVERSE, DICTATE, REFINE, RECENT_ANSWERED, RECENT_ASKED
from ..snapshot import build_snapshot
from ..version import check_update, version
from .bridge import CALL_TIMEOUT_SEC, Busy
from .models import BY_NAME, BY_RETIRED, BY_VARIANT, PARAKEET_SPECS, SPECS, human
from .voice import accuracy_summary

# Native ONNX startup on Windows can delay the session pump even though the
# model loads on a worker. Give the build request and its response reads one
# shared grace period. Other requests keep the normal menu timeout.
_BUILD_DEADLINE = ContextVar("build_deadline", default=None)
_BUILD_WAIT_SEC = 10.0


#: Session mode -> the word the pages use. The product has two sides, Dictate and Ask;
#: Refine is Dictate with a polish step, and says so.
MODE_KEYS = {DICTATE: "dictate", REFINE: "refine", CONVERSE: "ask"}

#: What each hotkey action is called on the page, in the order the page lists them.
HOTKEY_LABELS = {
    "toggle": "Start or stop listening",
    "send": "Send the draft",
    "cancel": "Cancel",
    "mode": "Switch mode",
    "paste_last": "Paste last",
    "rewrite": "Rewrite what I just said",
    "open_notes": "Open notes",
    "quit": "Quit Flow",
}
if sys.platform in ("darwin", "win32"):
    HOTKEY_LABELS.update(refine_once="Start or stop dictation in Notes", ask_once="Start or stop dictation in Ask")

#: What this machine is called in a sentence: "on this PC" was written on Windows and
#: read wrong on the first Mac to open Home. One name, so a message cannot say both.
HERE = "this Mac" if sys.platform == "darwin" else "this PC"


def access_all(access: dict | None) -> bool:
    return isinstance(access, dict) and all(access.get(key) == "on"
                                            for key in ("mic", "listen", "ax"))


def _shortcut(body: dict, default=""):
    return body.get("shortcut", body.get("combo", default))


def _key_name(shortcut) -> str:
    if not isinstance(shortcut, str):
        return ""
    names = {"control": "ctrl", "command": "cmd", "meta": "cmd", "option": "opt",
             "windows": "win"}
    return "+".join(names.get(part.strip().lower(), part.strip().lower())
                    for part in shortcut.split("+") if part.strip())


def _native_group() -> str:
    """The group a voice with no known engine falls into: this machine's own voices —
    `speak.NATIVE`, which is `say` on a Mac and `sapi` elsewhere, rather than Windows'
    name on every machine."""
    try:
        from ..speak import NATIVE
    except Exception:
        NATIVE = "say" if sys.platform == "darwin" else "sapi"
    return VOICE_ENGINES.get(NATIVE, VOICE_ENGINES["sapi"])


#: How a chord is spelled in an error, by the names this machine's keys have
#: (`flow.keys_mac`: win is Command, alt is Option, shown as cmd and opt).
CHORD_EXAMPLE = "ctrl+cmd" if sys.platform == "darwin" else "ctrl+win"
ASK_CHORD_EXAMPLE = "ctrl+opt+cmd" if sys.platform == "darwin" else "ctrl+alt+win"

#: The voice engines, as somebody choosing between them needs to hear it.
VOICE_ENGINES = {
    "sapi": "Windows voices",
    # `speak.py`'s Mac engine (`say`): the voices System Settings > Spoken Content has.
    "say": "Mac voices",
    "piper": f"Piper - on {HERE}",
    "edge": "Natural - the text goes to Microsoft",
}

#: How long a press of Preview or Read aloud waits to learn whether the voice will be
#: heard (`Api._say`). Measured 2026-11-23 against Microsoft's service: a refusal came
#: back in 0.7 s and a first chunk of sound in 1.8 s. Long enough for both with room,
#: short enough that a dead network does not hold the button for the engine's own 10 s.
SAY_WAIT_SEC = 5.0

#: The History page's filters, by the name its buttons send.
HISTORY_FILTERS = {
    "all": (*DICTATION, ASKED),
    "dictated": (DICTATED,),
    "refined": (REFINED,),
    "set_aside": (SET_ASIDE,),
}

#: How many entries one History load carries. A day of heavy dictation is a hundred or
#: two; past this the page says how many more there are and the search box finds them.
HISTORY_PAGE = 300

#: The longest question the composer takes. `refine.ask` keeps the tail of anything
#: longer than the CLI's budget, so this is a bound on a paste gone wrong, not on a
#: question: a whole log file in the box is refused rather than silently cut.
MAX_QUESTION_CHARS = 20_000

#: What people call the programs Flow pastes into most often. Anything else is its own
#: executable's name, tidied the way the pill's row tidies it (`ui.app_label`).
AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex", "kimi": "Kimi Code",
               "opencode": "OpenCode", "copilot": "Copilot", "kiro-cli": "Kiro CLI",
               "agy": "Antigravity"}

APP_NAMES = {
    "windowsterminal.exe": "Windows Terminal", "wt.exe": "Windows Terminal",
    "cmd.exe": "Command Prompt", "powershell.exe": "PowerShell", "pwsh.exe": "PowerShell",
    "code.exe": "VS Code", "cursor.exe": "Cursor", "idea64.exe": "IntelliJ IDEA",
    "pycharm64.exe": "PyCharm", "devenv.exe": "Visual Studio",
    "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox",
    "slack.exe": "Slack", "ms-teams.exe": "Teams", "teams.exe": "Teams",
    "discord.exe": "Discord", "whatsapp.exe": "WhatsApp", "zoom.exe": "Zoom",
    "outlook.exe": "Outlook", "olk.exe": "Outlook", "winword.exe": "Word",
    "excel.exe": "Excel", "powerpnt.exe": "PowerPoint", "onenote.exe": "OneNote",
    "notepad.exe": "Notepad", "explorer.exe": "File Explorer", "obsidian.exe": "Obsidian",
    "notion.exe": "Notion", "claude.exe": "Claude", "chatgpt.exe": "ChatGPT",
}

#: What the Speech model row calls an engine that has no model names of its own.
LEGACY_ROW = "sherpa-onnx-legacy"
#: What the Whisper tab's "Remove N models Flow no longer lists" sends: every retired model
#: that is on this PC and not in use, through the same delete as a row's trash can.
UNLISTED_ROW = "unlisted-whisper"


def _update_ready():
    from .. import version as release

    return release.UPDATE_READY


def parakeet_models_dir() -> Path:
    from .. import parakeet

    return parakeet.MODELS_DIR


def _loaded_detail(live: dict) -> str:
    """The Speech model row once something is loaded: the model, and where it runs."""
    if live["engine"] == "parakeet":
        return _parakeet_detail(live)
    if not live["device"]:
        return live["final"]
    return f"{live['final']}, on the {'GPU' if live['device'] == 'cuda' else 'CPU'}"


def _parakeet_detail(live: dict) -> str:
    """The Speech model row for Parakeet: "Parakeet, on the CPU" or "...on the GPU (CUDA)"."""
    device = live["device"]
    if device in ("cuda", "vulkan"):
        return f"Parakeet, on the GPU ({'CUDA' if device == 'cuda' else 'Vulkan'})"
    return "Parakeet, on the CPU"


ENGINE_NAMES = {"parakeet": "Parakeet", "native": "Apple speech"}

#: Why the speech filter set words aside, as somebody reading History needs to hear it.
#: The reasons are `clean.invented_reason`'s.
SET_ASIDE_WHY = {
    "filler": "Possible background noise",
    "unconfident": "Speech was unclear",
    "unconfident-tokens": "Speech was unclear",
    "unconfident-words": "Speech was unclear",
    "unconfirmed-quiet-word": "Audio was too quiet",
    "empty": "No clear speech",
}


def app_name(process) -> str:
    """`WindowsTerminal.exe` -> `Windows Terminal`; "" for nothing."""
    if not isinstance(process, str) or not process.strip():
        return ""
    process = process.strip()
    known = APP_NAMES.get(process.lower())
    if known:
        return known
    stem = process.rsplit(".", 1)[0] if process.lower().endswith(".exe") else process
    return stem[:1].upper() + stem[1:] if stem.islower() else stem


def _midnight(now: float) -> float:
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def _days_ago(at: float, now: float) -> int:
    # Local calendar dates also work across DST and near the Windows epoch.
    return (date.fromtimestamp(now) - date.fromtimestamp(at)).days


def _day(at: float, now: float) -> str:
    """The heading an entry is grouped under: Today, Yesterday, or the date."""
    days_ago = _days_ago(at, now)
    if days_ago <= 0:
        return "Today"
    if days_ago == 1:
        return "Yesterday"
    d = time.localtime(at)
    return f"{time.strftime('%A', d)} {d.tm_mday} {time.strftime('%B', d)}"


def _when(at: float, now: float) -> str:
    """A conversation's time, the way a list of them reads it."""
    d = time.localtime(at)
    days_ago = _days_ago(at, now)
    if days_ago <= 0:
        return f"Today, {time.strftime('%H:%M', d)}"
    if days_ago == 1:
        return "Yesterday"
    if days_ago <= 6:
        return time.strftime("%A", d)
    return f"{d.tm_mday} {time.strftime('%b', d)}"


def _size(items) -> int:
    try:
        return len(items)
    except TypeError:
        return 0


def _leaf(path) -> str:
    """A workspace's own name: the folder, not the path to it. "" for none."""
    if not isinstance(path, str) or not path.strip():
        return ""
    return Path(path).name or path


def _entry_view(e: dict, now: float) -> dict:
    """One kept entry as the pages draw it: the stored fields a person reads, the time
    in their clock, and the program's name in their words."""
    view = {"id": e["id"], "kind": e["kind"], "text": e["text"], "at": e["at"],
            "time": time.strftime("%H:%M", time.localtime(e["at"])),
            "day": _day(e["at"], now)}
    if e.get("app"):
        view["app"] = app_name(e["app"])
    for key in ("words", "how", "note", "heard", "cli", "secs", "fixed", "via", "failed",
                "ws", "conv", "style", "corrected"):
        if key in e:
            view[key] = e[key]
    # "dictated" and "refined" describe the content, even on older rows
    # whose handoff failed. Never report failure as a successful paste.
    label = {"kept": "Kept in History", "inserted": "Inserted in Flow",
             "mixed": "Multiple destinations",
             "copied": "Copied to clipboard"}.get(e.get("how"))
    if label:
        view["landing"] = label
    outcome = e.get("outcome") or (
        "set_aside" if e["kind"] == SET_ASIDE else
        "refined" if e["kind"] == REFINED else
        "asked" if e["kind"] == ASKED else "dictated"
    )
    if e.get("how") in ("not pasted", "not copied"):
        outcome = "not_pasted"
    view["outcome"] = outcome
    view["recover"] = outcome in ("set_aside", "not_pasted", "cancelled", "kept_as_said")
    if e["kind"] == SET_ASIDE:
        view["why"] = SET_ASIDE_WHY.get(e.get("reason", ""), "")
    return view


def _app_rows(profile) -> list[dict]:
    """Every program Flow has a setting for: its instruction, its kind, or both.

    One row a program, from the union of the two tables, because that is how somebody
    thinks about it - "what does Flow do in Slack" - and two lists would show a
    program twice.
    """
    if profile is None:
        return []
    notes = getattr(profile, "apps", {}) or {}
    chosen = getattr(profile, "kinds", {}) or {}
    rows = []
    for exe in sorted({*notes, *chosen}, key=str):
        note, kind = notes.get(exe), chosen.get(exe)
        rows.append({"exe": exe,
                     "instruction": note if isinstance(note, str) else "",
                     "kind": kind if kinds.valid(kind) else kinds.AUTO})
    return rows


def _writing(profile) -> dict:
    """What the Styles page needs (decisions.md 2026-11-24): every style with the
    instructions Refine sends for it, which programs use it, and when it was last used;
    which one is selected; and the name an email is signed with.

    A built-in's instructions are its brief as shipped (`refine.style_text`) unless the
    user edited it, and the page says which. The selected style is a real style: the
    retired "auto" and a deleted style both read as Prompt, as `kinds.resolve` reads them.
    """
    name = (getattr(profile, "name", "") or "") if profile is not None else ""
    edits = getattr(profile, "style_edits", {}) or {} if profile is not None else {}
    used = getattr(profile, "style_used", {}) or {} if profile is not None else {}
    own = getattr(profile, "styles", []) or [] if profile is not None else []
    table = getattr(profile, "kinds", {}) or {} if profile is not None else {}
    shortcuts = getattr(profile, "style_shortcuts", {}) or {} if profile is not None else {}
    keys = [*kinds.ORDER, *(e["key"] for e in own if isinstance(e, dict) and "key" in e)]
    selected = getattr(profile, "refine_kind", kinds.PROMPT) if profile is not None else kinds.PROMPT
    if selected not in keys:
        selected = kinds.PROMPT

    def programs(key: str) -> list[str]:
        return sorted(exe for exe, k in table.items() if k == key and isinstance(exe, str))

    styles = []
    for key in kinds.ORDER:
        edited = edits.get(key)
        styles.append({"key": key, "label": kinds.KINDS[key].label, "builtin": True,
                       "edited": bool(edited),
                       "instructions": edited or style_text(key, name),
                       "programs": programs(key), "used": used.get(key),
                       "shortcut": shortcuts.get(key) or None})
    for entry in own:
        if not isinstance(entry, dict) or "key" not in entry:
            continue
        styles.append({"key": entry["key"], "label": entry.get("name", ""), "builtin": False,
                       "edited": False, "instructions": entry.get("instructions", ""),
                       "programs": programs(entry["key"]), "used": used.get(entry["key"]),
                       "shortcut": shortcuts.get(entry["key"]) or None})
    return {"selected": selected, "default": selected, "name": name, "styles": styles,
            "max": STYLES_MAX,
            "kinds": [{"key": st["key"], "label": st["label"]} for st in styles]}


def _ask_choices(profile, catalog) -> dict:
    field = catalog.FIELD
    selected = getattr(profile, field, catalog.NONE)
    edits = getattr(profile, field + "_edits", {}) or {}
    used = getattr(profile, field + "_used", {}) or {}
    own = getattr(profile, field + "s", []) or []
    rows = []
    for key in catalog.ORDER:
        choice = catalog.BUILT_IN[key]
        rows.append({"key": key, "label": choice.label, "builtin": True,
                     "plain": key == catalog.NONE, "edited": bool(edits.get(key)),
                     "instructions": edits.get(key) or choice.instructions,
                     "used": used.get(key)})
    for entry in own:
        if isinstance(entry, dict) and "key" in entry:
            rows.append({"key": entry["key"], "label": entry.get("name", ""),
                         "builtin": False, "plain": False, "edited": False,
                         "instructions": entry.get("instructions", ""),
                         "used": used.get(entry["key"])})
    if selected not in [r["key"] for r in rows]:
        selected = catalog.NONE
    for row in rows:
        row["summary"] = (row["instructions"] if row["edited"] else
                          catalog.SUMMARIES.get(row["key"], row["instructions"]))
    return {"selected": selected, field + "s": rows}


class ApiError(Exception):
    """A request the page made that cannot be done, said the way the page shows it."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class Api:
    """The routes, over one `Home`."""

    def __init__(self, home) -> None:
        self.home = home
        self.catalog = agent_catalog.Catalog()
        self._bind_page_services()
        self.routes = {
            ("GET", "/api/state"): self.state,
            ("POST", "/api/failure/fix"): self.failure_fix,
            ("GET", "/api/home"): self.home_page,
            ("POST", "/api/home/receipt"): self.home_receipt,
            ("GET", "/api/models"): self.models,
            ("POST", "/api/models/download"): self.model_download,
            ("POST", "/api/models/cancel"): self.model_cancel,
            ("POST", "/api/models/delete"): self.model_delete,
            ("POST", "/api/models/use"): self.model_use,
            ("POST", "/api/models/engine"): self.model_engine,
            ("POST", "/api/models/build"): self.model_build,
            ("POST", "/api/models/build/cancel"): self.model_build_cancel,
            ("POST", "/api/models/cleanup"): self.model_cleanup,
            ("POST", "/api/models/engine/cancel"): self.model_engine_cancel,
            ("POST", "/api/agent"): self.agent,
            ("POST", "/api/agents/catalog"): self.agent_catalog,
            ("POST", "/api/agents/login"): self.agent_login,
            ("POST", "/api/agents/preferences"): self.agent_preferences,
            ("POST", "/api/replies"): self.replies,
            ("POST", "/api/replies/preview"): self.replies_preview,
            ("POST", "/api/voices/engine"): self.voice_engine,
            ("POST", "/api/voices/piper"): self.piper_voice,
            ("GET", "/api/dictate"): self.dictate_page,
            ("POST", "/api/dictate/cleanup"): self.dictate_cleanup,
            ("POST", "/api/dictate/cleanup/preview"): self.dictate_cleanup_preview,
            ("POST", "/api/dictate/snippet"): self.dictate_snippet,
            ("POST", "/api/dictate/correction"): self.dictate_correction,
            ("POST", "/api/dictate/chain"): self.chain_test,
            ("GET", "/api/voice"): self.voice_page,
            ("POST", "/api/voice/word"): self.add_word,
            ("POST", "/api/voice/word/remove"): self.remove_word,
            ("POST", "/api/voice/correction"): self.add_correction,
            ("POST", "/api/voice/correction/remove"): self.remove_correction,
            ("POST", "/api/voice/learned"): self.learned,
            ("POST", "/api/voice/tune"): self.tune,
            ("POST", "/api/voice/check"): self.check,
            ("GET", "/api/history"): self.history_page,
            ("POST", "/api/history/list"): self.history_page,
            ("POST", "/api/history/audio"): self.history_audio,
            ("POST", "/api/history/export-audio"): self.history_export_audio,
            ("POST", "/api/history/playback"): self.history_playback,
            ("POST", "/api/history/heard"): self.history_heard,
            ("POST", "/api/history/recover"): self.history_recover,
            ("POST", "/api/history/choice"): self.history_choice,
            ("POST", "/api/history/days"): self.history_days,
            ("POST", "/api/history/pause"): self.history_pause,
            ("POST", "/api/history/delete"): self.history_delete,
            ("POST", "/api/history/clear"): self.history_clear,
            ("POST", "/api/history/fix"): self.history_fix,
            ("GET", "/api/transforms"): self.transforms_page,
            ("POST", "/api/transforms/save"): self.save_transform,
            ("POST", "/api/transforms/cancel"): self.cancel_transform,
            ("POST", "/api/transforms/preview"): self.preview_transform,
            ("POST", "/api/transforms/source"): self.transform_source,
            ("POST", "/api/transforms/replace"): self.replace_selection,
            ("GET", "/api/refine"): self.refine_page,
            ("POST", "/api/refine/key"): self.set_refine_key,
            ("POST", "/api/refine/run"): self.run_refine,
            ("GET", "/api/ask"): self.ask_page,
            ("POST", "/api/ask/view"): self.ask_page,
            ("POST", "/api/ask/question"): self.ask_question,
            ("POST", "/api/ask/new"): self.ask_new,
            ("POST", "/api/ask/continue"): self.ask_continue,
            ("POST", "/api/ask/delete"): self.ask_delete,
            ("POST", "/api/ask/note"): self.ask_note,
            ("POST", "/api/ask/wrap"): self.ask_wrap,
            ("POST", "/api/ask/say"): self.ask_say,
            ("GET", "/api/start"): self.start_page,
            ("POST", "/api/start/listen"): self.start_listen,
            ("POST", "/api/start/mic"): self.start_mic,
            ("POST", "/api/start/models"): self.start_models,
            ("POST", "/api/start/step"): self.start_step,
            ("POST", "/api/start/done"): self.start_done,
            ("POST", "/api/start/access"): self.start_access,
            ("GET", "/api/settings"): self.settings,
            ("POST", "/api/settings/mic"): self.set_mic,
            ("POST", "/api/settings/mic-order"): self.set_mic_order,
            ("POST", "/api/settings/this-mac"): self.set_this_mac,
            ("POST", "/api/settings/report-preview"): self.report_preview,
            ("POST", "/api/settings/build"): self.settings_build,
            ("POST", "/api/settings/ask-live"): self.settings_ask_live,
            ("POST", "/api/settings/recorder/validate"): self.recorder_validate,
            ("POST", "/api/settings/recorder"): self.record_shortcut,
            ("POST", "/api/settings/name"): self.set_display_name,
            ("POST", "/api/settings/sync"): self.google_sync,
            ("POST", "/api/settings/transfer"): self.transfer,
            ("POST", "/api/settings/theme"): self.set_theme,
            ("POST", "/api/settings/gesture"): self.set_gesture,
            ("POST", "/api/settings/read_answers"): self.set_read_answers,
            ("POST", "/api/settings/hotkey"): self.set_hotkey,
            ("POST", "/api/settings/chord"): self.set_chord,
            ("POST", "/api/settings/ask_chord"): self.set_ask_chord,
            ("POST", "/api/settings/send"): self.set_send,
            ("POST", "/api/settings/workspace"): self.set_workspace,
            ("POST", "/api/settings/workspace/add"): self.add_workspace,
            ("POST", "/api/settings/workspace/forget"): self.forget_workspace,
            ("POST", "/api/settings/warm"): self.set_warm,
            ("POST", "/api/settings/check-update"): self.set_check_update,
            ("POST", "/api/settings/apps"): self.set_app,
            ("POST", "/api/settings/writing"): self.set_writing,
            ("POST", "/api/settings/style"): self.set_style,
            ("POST", "/api/settings/style/new"): self.new_style,
            ("POST", "/api/settings/answer-style"): self.set_answer_style,
            ("POST", "/api/settings/answer-style/new"): self.new_answer_style,
            ("POST", "/api/settings/perspective"): self.set_perspective,
            ("POST", "/api/settings/perspective/new"): self.new_perspective,
            ("POST", "/api/settings/flows"): self.set_flows,
            ("POST", "/api/update"): self.update,
            ("POST", "/api/open"): self.open_folder,
            ("POST", "/api/flow-window/open"): self.open_flow_window,
            ("POST", "/api/flow-window/editor"): self.flow_editor,
        }

    def _bind_page_services(self) -> None:
        _services.bind(self)

    def _send_word(self) -> str:
        return _page_services.OnboardingService._send_word(self)

    def start_page(self, body: dict) -> dict:
        return self._page_routes["start_page"](body)

    def __getattr__(self, name: str):
        if name != "_page_routes":
            try:
                object.__getattribute__(self, "_page_routes")
            except AttributeError:
                self._bind_page_services()
        if name not in self._page_routes:
            raise AttributeError(name)
        return lambda *args: _services.dispatch(self, name, *args)

    def handle(self, method: str, path: str, body: dict) -> tuple[int, dict]:
        route = self.routes.get((method, path))
        if route is None:
            return 404, {"error": "no such page"}
        try:
            if method == "POST" and path in ("/api/models/build", "/api/settings/build"):
                token = _BUILD_DEADLINE.set(time.monotonic() + _BUILD_WAIT_SEC)
                try:
                    return 200, route(body)
                finally:
                    _BUILD_DEADLINE.reset(token)
            return 200, route(body)
        except ApiError as exc:
            return exc.status, {"error": str(exc)}
        except (Busy, TimeoutError) as exc:
            return 503, {"error": str(exc)}
        except Exception as exc:
            traceback.print_exc()
            return 500, {"error": f"that did not work: {exc}"}

    # -- helpers --------------------------------------------------------------

    @property
    def session(self):
        return self.home.session

    @property
    def profile(self):
        return self.home.profile

    def _call(self, fn):
        deadline = _BUILD_DEADLINE.get()
        if deadline is not None:
            return self.home.bridge.call(fn, timeout=max(CALL_TIMEOUT_SEC, deadline - time.monotonic()))
        return self.home.bridge.call(fn)

    #: Whether this process has already asked Microsoft for its natural-voice catalogue.
    _edge_asked = False

    def _edge_catalogue_once(self) -> None:
        """Fetch the Edge voice catalogue the first time someone opens the voice list.

        `edge.voices()` no longer fetches on a cold cache, so a fresh download - which
        ships the edge extra - would list no natural voices at all and nobody could
        choose one (decisions.md 2026-11-08). Opening the voice list in Flow Home is
        something a person did, which is the rule `edge.voices` keeps for asking the
        service; it is asked once per process and only while the cache is empty. The
        request carries no reply text: it is the catalogue, not speech.
        """
        if Api._edge_asked:
            return
        Api._edge_asked = True
        try:
            from .. import edge, speak

            if not (edge.available() and not edge.voices()):
                return
        except Exception:
            return

        def fetch() -> None:
            try:
                speak.voices_changed("edge")
            except Exception:
                pass  # an offline machine still lists Windows' voices

        # In the background: the page must not wait on Microsoft's service to draw. The
        # natural voices appear on the next refresh of the list.
        threading.Thread(target=fetch, name="edge-catalogue", daemon=True).start()

    def _save(self) -> None:
        """Save the profile on the session's thread, and say so when it cannot."""
        if self.profile is None:
            raise ApiError("Flow was started with --no-profile, so nothing can be saved")
        if not self._call(self.profile.save):
            raise ApiError(f"could not save {self.profile.path}")

    def _need_profile(self):
        if self.profile is None:
            raise ApiError("Flow was started with --no-profile, so nothing can be saved")
        return self.profile

    # -- the live strip every page polls --------------------------------------

    def state(self, _body: dict) -> dict:
        s = self.session

        def read() -> dict:
            asr = getattr(s, "asr", None)
            activity = getattr(s, "activity", None)
            loading = bool(getattr(asr, "loading", False))
            names = getattr(asr, "names", None) if not loading else None
            return {
                "theme": getattr(self.profile, "theme", None),
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
                "capturing": bool(getattr(s, "capturing", False)),
                "hearing": bool(getattr(s, "hearing", False)),
                "level_db": round(float(getattr(s, "level_db", -90.0) or -90.0), 1),
                "activity": activity.label if activity else "",
                "speaking": bool(getattr(s, "talking", False)),
                "muted": bool(getattr(s, "muted", False)),
                "workspace": getattr(s, "workspace", None),
                "loading": loading,
                "models": list(names) if isinstance(names, tuple) else None,
                "engine": getattr(asr, "engine", "whisper"),
                "mic": getattr(getattr(s, "mic", None), "device_name", "") or "",
                "cli": getattr(s, "provider", "") or "",
                "lent": getattr(s, "mic_on_loan", "") or "",
                "asking": bool(getattr(s, "asking", False)),
                "conversation": str(getattr(s, "conversation", "") or ""),
                # How many turns the live conversation has: the Conversations page
                # re-reads when this moves, so a question asked from the pill shows up.
                "exchanges": _size(getattr(s, "exchanges", ())),
            }

        data = self._call(read)
        from .. import mac_app

        link = mac_app.current if mac_app.active() else None
        stalled = any(job.public()["slow"]
                      for job in self.home.models.downloads.jobs().values())
        data.update(build_snapshot(
            s, self.home.surface, access=link.access if link is not None else None,
            extra_failures=({"code": "download_stalled"},) if stalled else ()))
        data["mic_check"] = self.home.voice.listen.public()
        data["last_silent_blocks"] = getattr(self.home.surface, "last_silent_blocks", None)
        hotkeys = self.home.hotkeys
        events = getattr(hotkeys, "button_events", None)
        if events is None:
            events = getattr(getattr(hotkeys, "button_hook", None), "button_events", None)
        try:
            kind, name = events.get_nowait() if events is not None else ("", "")
        except queue.Empty:
            kind, name = "", ""
        data["button_event"] = name if kind == "b" else ""
        data["navigate"] = self.home.take_navigate()
        request = getattr(self.home, "transform_request", None)
        if request:
            if request.expired():
                self.home.transform_request = None
            else:
                data["transform_request"] = request.token
        data["version"] = version()
        data["lite"] = bool(self.home.lite)
        return data

    def failure_fix(self, body: dict) -> dict:
        action = body.get("action", "")
        surface = self.home.surface
        pages = {
            "check_microphone": "settings", "choose_microphone": "settings",
            "open_agent_settings": "models", "download_model": "models",
            "continue_download": "models",
        }
        if action in pages and surface is not None:
            self._call(lambda: surface._open_home(pages[action]))
        elif action == "paste_last" and surface is not None:
            self._call(surface._paste_last)
        elif action == "open_permissions":
            from .. import mac_app

            link = mac_app.current
            if link is not None:
                for name, state in (link.access or {}).items():
                    if state == "off":
                        link.emit("ask", name)
            elif surface is not None:
                self._call(lambda: surface._open_home("start"))
        elif action == "restart_dictation":
            from .. import mac_app

            if mac_app.current is not None:
                mac_app.current.emit("relaunch")
            elif callable(getattr(surface, "_restart_dictation", None)):
                self._call(surface._restart_dictation)
            else:
                raise ApiError("Restart Flow from its launcher")
        elif action == "secure_input_help":
            webbrowser.open("https://support.apple.com/guide/mac-help/secure-keyboard-entry-mchlp1031/mac")
        elif action == "report_crash":
            webbrowser.open("https://github.com/samartomar/flow/issues/new")
        else:
            raise ApiError("that fix is not available")
        return {"ok": True}

    # -- Home -----------------------------------------------------------------







    # -- Models ---------------------------------------------------------------

    def models(self, _body: dict) -> dict:
        speech = self.home.models.snapshot()
        if getattr(self.home, "build_choices", ()):
            speech["builds"] = self._call(self._speech_builds)
        s = self.session

        def read() -> dict:
            pinned = getattr(s, "cli", None)
            profile = getattr(s, "profile", None)
            speaker = getattr(s, "speaker", None)
            health = getattr(s, "cli_health", None)
            return {
                "pinned": pinned.name if pinned is not None else None,
                "model": agents.config(s)["model"],
                "models": list(getattr(profile, "cli_models", ()) or ()),
                "effort": getattr(s, "cli_effort", "") or "",
                "screen": getattr(s, "screen_mode", "") or SCREEN_DEFAULT,
                "timeout": float(getattr(s, "cli_timeout", 0) or 0),
                "ask_timeout": float(getattr(s, "ask_timeout", 0) or 0),
                # The CLIs being passed over, each with what it said (`refine.Health`).
                # The pill has room for one clipped line about it; this is "the rest".
                "down": dict(health.down()) if health is not None else {},
                "voice": getattr(speaker, "voice", None) if speaker is not None else None,
                "speaks": speaker is not None,
                "muted": bool(getattr(s, "muted", False)),
            }

        live = self._call(read)
        voices = []
        if live["speaks"]:
            try:
                self._edge_catalogue_once()
                listed = list(self.session.voices())
                # The voice in use stays in the list even when the list stopped offering
                # its engine — the 2013 voices leave it once a better one is here, and a
                # choice the list cannot show reads as "the engine's default".
                if live["voice"] and live["voice"] not in [v.name for v in listed]:
                    from ..speak import all_voices

                    listed += [v for v in all_voices() if v.name == live["voice"]][:1]
                for v in listed:
                    voices.append({"name": v.name, "label": v.describe(),
                                   "engine": v.engine,
                                   "group": VOICE_ENGINES.get(v.engine, _native_group())})
            except Exception:
                voices = []
        return {
            "speech": speech,
            "agent": {
                "available": [c.name for c in available()],
                "pinned": live["pinned"],
                "model": live["model"],
                "models": live["models"],
                "effort": live["effort"],
                "efforts": list(EFFORTS),
                "screen": live["screen"],
                "screens": list(SCREEN_MODES),
                "ask_timeout": live["ask_timeout"],
                "down": [{"name": name, "why": why}
                         for name, why in sorted(live["down"].items())],
                "timeout": live["timeout"],
            },
            "voice": {
                "available": live["speaks"],
                "current": live["voice"],
                "muted": live["muted"],
                "voices": voices,
                # Better voices: the two engines and Piper's catalogue.
                "packs": self.home.packs.snapshot(live["voice"])
                if getattr(self.home, "packs", None) is not None else None,
            },
        }

    def _spec(self, body: dict):
        name = body.get("name")
        spec = SPECS.get(name) if isinstance(name, str) else None
        if spec is None:
            raise ApiError("Flow does not know that model")
        return spec

    def model_download(self, body: dict) -> dict:
        if getattr(self.home, "build_choices", ()):
            raise ApiError("Choose an available Parakeet build in Models")
        spec = self._spec(body)
        self.home.models.downloads.start(spec)
        return self.models({})

    def model_cancel(self, body: dict) -> dict:
        spec = self._spec(body)
        self._cancel_download(spec)
        return self.models({})

    def _cancel_download(self, spec) -> bool:
        """Cancel `spec`'s download. A switch that was waiting on it is declined, and that is
        remembered.

        **A cancel is somebody saying no; a failure is not.** The background fetch that
        `--engine auto` starts on a PC with a GPU (decisions.md 2026-10-05) is skipped at the
        next launch only for a person who has chosen an engine, and cancelling it is that
        choice: they are running Whisper, so `profile.engine` becomes "whisper" - the same
        value the Models page's Whisper button saves - unless one is already saved. The
        Models page still offers Download & use. A download that *fails* saves nothing and
        retries at the next launch, once, with its reason in the strip.
        """
        jobs = self.home.models.downloads.jobs()
        job = jobs.get(spec.name)
        was_switching = (job is not None and job.state == "running"
                         and job.then_use == "engine")
        cancelled = self.home.models.downloads.cancel(spec.name)
        if cancelled and was_switching:
            self._remember_whisper()
        return cancelled

    def _remember_whisper(self) -> None:
        """Save "whisper" as the engine unless a choice is already saved, on the session's
        thread. What turns a declined Parakeet fetch into somebody who has chosen."""
        profile = self.profile
        if profile is None:
            return

        def remember() -> None:
            if not profile.engine:
                profile.engine = "whisper"
                profile.save()

        self._call(remember)

    def model_delete(self, body: dict) -> dict:
        if getattr(self.home, "build_choices", ()):
            raise ApiError("Use the cleanup offer to remove obsolete Flow downloads")
        if body.get("name") == LEGACY_ROW:
            # What the first Parakeet (sherpa-onnx) left behind: never read by this
            # runtime, never deleted unasked, removed here when somebody asks.
            from .. import parakeet

            if not parakeet.remove_legacy():
                raise ApiError(f"the old Parakeet files are not on {HERE}")
            return self.models({})
        if body.get("name") == UNLISTED_ROW:
            # Models Flow stopped listing (decisions.md 2026-10-05). Only what nothing is
            # using, and only on this press: the page names them first.
            if not self.home.models.remove_unlisted():
                raise ApiError(f"there are no unlisted models on {HERE}")
            return self.models({})
        spec = self._spec(body)
        if spec.name in self.home.models.in_use():
            raise ApiError(f"{spec.name} is in use - choose another model first")
        job = self.home.models.downloads.jobs().get(spec.name)
        if job is not None and job.state == "running":
            raise ApiError(f"{spec.name} is still downloading - cancel it first")
        from .models import remove

        if not remove(spec):
            raise ApiError(f"{spec.name} is not on {HERE}")
        self.home.models.forget_scan()
        return self.models({})

    def model_use(self, body: dict) -> dict:
        """Choose the models; a model that is not here yet is downloaded first, then used.

        The body carries both tiers — a name, or null for automatic — so the page states
        the whole choice rather than a change to it. `device` is optional.
        """
        partial, final = body.get("partial"), body.get("final")
        device = body.get("device")
        from .models import complete

        if getattr(self.home, "build_choices", ()):
            raise ApiError("Choose an available Parakeet build in Models")
        # A model that left the list is still a model Flow can run, when it is already on
        # this PC: the Models page shows the one the profile names, and a press of "Use
        # these" that changes only the other tier must not be refused for it. Not
        # downloadable, so one that is not here is as unknown as it ever was.
        for value in (partial, final):
            if value is not None and value not in BY_NAME and not (
                    value in BY_RETIRED and complete(BY_RETIRED[value].repo)):
                raise ApiError("Flow does not know that model")
        if device is not None and device not in ("auto", "cuda", "cpu"):
            raise ApiError("the device is auto, cuda or cpu")
        if body.get("installed_only"):
            from ..asr import default_models, resolve_device

            automatic = default_models(resolve_device(device or "auto"))
            for selected in dict.fromkeys((partial or automatic[0], final or automatic[1])):
                spec = BY_NAME.get(selected) or BY_RETIRED.get(selected)
                if spec and not complete(spec.repo):
                    raise ApiError(f"Download {selected} on the Models page first")
            self.home.pending_models = None
            self._call(lambda: self.session.set_models(partial, final, device, installed_only=True))
            return self.models({})
        waiting = []
        for tier, value in (("partial", partial), ("final", final)):
            if value in BY_NAME and not complete(BY_NAME[value].repo):
                self.home.models.downloads.start(BY_NAME[value], then_use=tier)
                waiting.append(tier)
        if waiting:
            # Remember the whole choice now, so the download's finish swaps to exactly
            # what was asked for even if the page is closed by then.
            self.home.pending_models = (partial, final, device)
        else:
            # A choice that applies now also ends one still waiting on a download: that
            # download's finish must not swap back to what was chosen before this.
            self.home.pending_models = None
            self._call(lambda: self.session.set_models(partial, final, device))
        return self.models({})

    def _speech_builds(self) -> dict:
        from .. import parakeet

        profile = self.profile
        active = self.session.engine_variant if self.session.asr.loaded else ""
        requested = self.home.requested_build

        def describe(key):
            variant = parakeet.VARIANTS[key]
            size = parakeet.download_size(key)
            return {"key": key, "language": variant.language,
                    "label": "English only" if variant.english_only else "Multilingual",
                    "english_only": variant.english_only,
                    "precision": variant.precision, "size_text": human(size),
                    "installed": parakeet.model_present(key)}

        builds = [describe(key) for key in dict.fromkeys(self.home.build_choices)
                  if key in BY_VARIANT]
        status = self.session.engine_switch()
        if requested:
            job = self.home.models.downloads.jobs().get(BY_VARIANT[requested].name)
            if job is not None and job.state in ("running", "paused", "failed"):
                status = {**job.public(),
                          "state": "downloading" if job.state == "running" else job.state,
                          "engine": "parakeet", "variant": requested, "reason": job.error,
                          "downloaded": human(job.done), "download_size": human(job.total)}
        cleanup = (parakeet.legacy_bytes() if profile is not None and active in BY_VARIANT
                   and profile.speech_build == active and not profile.speech_cleanup_decided else 0)
        active_build = next((build for build in builds if build["key"] == active), None)
        if active_build is None and active in BY_VARIANT:
            active_build = describe(active)
        return {"options": builds, "active": active, "active_build": active_build,
                "engine": self.session.engine, "default": self.home.default_build,
                "backend": getattr(self.session.asr, "device", "") if active else "",
                "requested": requested, "switch": status, "cleanup": human(cleanup) if cleanup else ""}

    def model_build(self, body: dict) -> dict:
        key = body.get("build")
        if key not in getattr(self.home, "build_choices", ()):
            raise ApiError("Choose a Parakeet build available on this computer")
        self._call(lambda: self.home.stage_build(key))
        return self.models({})

    def model_build_cancel(self, _body: dict) -> dict:
        if getattr(self.home, "build_choices", ()):
            self._call(self.home.cancel_build)
        return self.models({})

    def model_cleanup(self, body: dict) -> dict:
        action = body.get("action")
        if action not in ("remove", "keep"):
            raise ApiError("Choose whether to keep or remove older Parakeet files")

        def decide() -> None:
            from .. import parakeet

            if not self.home.build_choices or not self._speech_builds()["cleanup"]:
                raise ApiError("There are no obsolete Flow model files to remove")
            if action == "remove" and not parakeet.remove_legacy():
                raise ApiError("Could not remove the old Parakeet files")
            self.profile.speech_cleanup_decided = True
            if not self.profile.save():
                self.profile.speech_cleanup_decided = False
                raise ApiError("Could not save the cleanup decision")

        self._call(decide)
        return self.models({})

    def model_engine(self, body: dict) -> dict:
        """Choose the speech engine: Whisper, or Parakeet from NVIDIA.

        **Busy is a queue, not an error.** A choice made while you are talking, a reply is
        playing or a decode is running is remembered and applied the moment the session is
        idle; `speech.switch` in the Models payload is what says so.

        Consistent with the tier dropdowns' "downloads first, then takes over": Parakeet
        with its model missing **starts the download and switches when it lands**, rather
        than refusing or downloading silently on a click that said "use". Everything else
        that can stop a switch — the runtime not installed, the microphone open, a decode
        running, a reply playing — comes back as an error carrying the same sentence the
        session's note would say, so the page shows why and nothing half-happens.
        """
        from ..profile import ENGINES

        from .. import parakeet

        if getattr(self.home, "build_choices", ()):
            raise ApiError("Choose an available Parakeet build in Models")
        name = body.get("engine")
        if name not in ENGINES:
            raise ApiError("the engine is " + " or ".join(ENGINES))
        # Parakeet's build - "fp32" (accurate), "int8" (light) or "gpu" - or None for the profile's.
        variant = body.get("variant")
        if variant is not None and variant not in parakeet.VARIANTS:
            raise ApiError("the Parakeet build is " + " or ".join(parakeet.VARIANTS))
        # Choosing Whisper ends a Parakeet download that was only waiting to switch.
        if name != "parakeet":
            for spec in PARAKEET_SPECS:
                job = self.home.models.downloads.jobs().get(spec.name)
                if job is not None:
                    job.then_use = ""
        s = self.session
        if name == "parakeet":
            asked = variant or self._call(lambda: getattr(s.profile, "parakeet_model", None))
            chosen = BY_VARIANT[parakeet.resolve_variant(asked)]
            why = parakeet.missing_runtime(chosen.variant)
            if why:
                raise ApiError(why)
            if not parakeet.model_present(chosen.variant):
                if body.get("installed_only"):
                    raise ApiError(f"Download {chosen.name} on the Models page first")
                # Other build waiting on its download no longer is: this choice replaces it.
                for spec in PARAKEET_SPECS:
                    other = self.home.models.downloads.jobs().get(spec.name)
                    if other is not None and spec is not chosen:
                        other.then_use = ""
                # A newer choice replaces a switch that was only waiting for idle.
                self._call(s.cancel_engine_switch)
                self.home.models.downloads.start(chosen, then_use="engine")
                return self.models({})

        def change() -> str:
            # Only a refusal waiting cannot cure is an error. Busy is a queue: `set_engine`
            # remembers the choice and applies it when the session is idle, and the page's
            # status strip says so (`speech.switch`).
            why = s.engine_hard_refusal(name, variant)
            if not why:
                s.set_engine(name, variant)
            return why

        why = self._call(change)
        if why:
            raise ApiError(why)
        return self.models({})

    def model_engine_cancel(self, _body: dict) -> dict:
        """Take back a speech-engine switch that is waiting for the session to be idle."""
        self._call(self.session.cancel_engine_switch)
        return self.models({})

    def agent_catalog(self, body):
        name = body.get("refresh", "")
        if name not in ("", *agents.NAMES):
            raise ApiError("Unknown agent.")
        return self.catalog.read(refresh=name)

    def agent_login(self, body):
        name = body.get("provider")
        if name not in agents.NAMES:
            raise ApiError("Unknown agent.")
        return self.catalog.read(login=name)

    def agent_preferences(self, body):
        try:
            return self._call(lambda: agents.update(self.session, body))
        except ValueError as exc:
            raise ApiError(str(exc)) from exc

    def agent(self, body: dict) -> dict:
        s = self.session
        if "cli" in body:
            want = body["cli"]
            if want in (None, "auto"):
                self._call(lambda: s.set_cli(None))
            else:
                cli = named(str(want))
                if cli is None or cli.name not in [c.name for c in available()]:
                    raise ApiError(f"{want} is not installed here")
                self._call(lambda: s.set_cli(cli))
        if "model" in body:
            model = body["model"]
            if not isinstance(model, str) or len(model) > 120:
                raise ApiError("a model name is a short piece of text")
            self._call(lambda: s.set_cli_model(model))
        if "effort" in body:
            if body["effort"] not in EFFORTS:
                raise ApiError(f"effort is one of {', '.join(EFFORTS)}")
            self._call(lambda: s.set_cli_effort(body["effort"]))
        if "screen" in body:
            if body["screen"] not in SCREEN_MODES:
                raise ApiError(f"screen is one of {', '.join(SCREEN_MODES)}")
            self._call(lambda: s.set_screen_mode(body["screen"]))
        if "timeout" in body:
            try:
                seconds = float(body["timeout"])
            except (TypeError, ValueError):
                raise ApiError("the wait is a number of seconds")
            self._call(lambda: s.set_cli_timeout(seconds))
        return self.models({})

    def replies(self, body: dict) -> dict:
        """The voice that reads answers aloud, and whether it does. On the Models page."""
        s = self.session
        if getattr(s, "speaker", None) is None:
            raise ApiError(f"spoken replies are not available on {HERE}")
        if "voice" in body:
            name = body["voice"]
            if name is not None and name not in [v.name for v in s.voices()]:
                raise ApiError("that voice is not installed")
            self._call(lambda: s.set_voice(name))
        if "muted" in body:
            want = bool(body["muted"])
            self._call(lambda: s.toggle_speech() if bool(s.muted) != want else None)
        return self.models({})

    def _say(self, speaker, text: str) -> None:
        """Say `text` because somebody pressed a button to hear it, and raise with the
        reason when they will not.

        A reply read out after an answer may fail quietly: the answer is on the screen.
        A press of Preview or Read aloud asked for sound and nothing else, and silence
        with no word of why is what the owner reported on 2026-11-23 ("Clicking preview
        nothing happens"): Microsoft's service had refused his copy of its voices for six
        weeks. The wait is on this request's own thread, never the session's.
        """
        if self._call(lambda: speaker.say(text)) is False:
            raise ApiError("that voice did not start - choose another in the list on "
                           "the Models page")
        ask = getattr(speaker, "trouble", None)
        why = ask(SAY_WAIT_SEC) if ask is not None else ""
        if not why or not isinstance(why, str):
            return
        from .. import edge

        packs = getattr(self.home, "packs", None)
        if why == edge.REFUSED:
            why += (f" - {HERE}'s copy of the Microsoft voices is too old for it. Update "
                    "them under Better voices on the Models page."
                    if packs is not None and packs.outdated("edge") else
                    ". Choose a Windows or Piper voice for now.")
        raise ApiError(why)

    def replies_preview(self, _body: dict) -> dict:
        s = self.session
        speaker = getattr(s, "speaker", None)
        if speaker is None:
            raise ApiError(f"spoken replies are not available on {HERE}")
        self._say(speaker, "This is how Flow will read its answers to you.")
        return {"ok": True}

    def voice_engine(self, body: dict) -> dict:
        """Models ▸ Better voices: add Piper or the Microsoft voices (`voicepacks`). The
        page names which; the specs are the extras' own, never sent by the page."""
        from .voicepacks import ENGINES

        engine = body.get("engine")
        if engine not in ENGINES:
            raise ApiError("there is no engine by that name")
        self.home.packs.install(engine)
        return self.models({})

    def piper_voice(self, body: dict) -> dict:
        """A voice from Piper's catalogue: download it, stop a download, or delete it."""
        from .voicepacks import BY_KEY

        key, action = body.get("name"), body.get("action")
        if key not in BY_KEY:
            raise ApiError("Flow does not know that voice")
        packs = self.home.packs
        if action == "download":
            packs.download(key)
        elif action == "cancel":
            packs.cancel(key)
        elif action == "delete":
            speaker = getattr(self.session, "speaker", None)
            if getattr(speaker, "voice", None) == f"Piper {key}":
                raise ApiError("that voice is the one Flow speaks with - choose another "
                               "first")
            if not packs.delete(key):
                raise ApiError(f"that voice is not on {HERE}")
        else:
            raise ApiError("the action is download, cancel or delete")
        return self.models({})

    # -- Dictate and Voice ------------------------------------------------------














    # -- History --------------------------------------------------------------













    # -- Refine -----------------------------------------------------------------





    # -- Conversations ----------------------------------------------------------










    # -- The first run -----------------------------------------------------------













    # -- Settings -------------------------------------------------------------







































    def open_folder(self, body: dict) -> dict:
        """Open one of Flow's own folders in the file manager. Only these, never a path
        the page sends: the page names *which* folder, and this decides where that is."""
        what = body.get("what")
        from .models import cache_dir

        folders = {
            "settings": self.profile.path.parent if self.profile is not None else None,
            "trace": Path(self.home.trace_path).parent if self.home.trace_path else None,
            "lexicon": Path(self.home.lexicon_path).parent if self.home.lexicon_path else None,
            "models": Path(cache_dir()) if cache_dir() else None,
            # Parakeet's models are not in the Hugging Face cache: Open folder on the
            # Models page opens the one for the engine in use.
            "parakeet": parakeet_models_dir(),
        }
        folder = folders.get(what) if isinstance(what, str) else None
        if folder is None:
            raise ApiError("there is no folder by that name")
        folder.mkdir(parents=True, exist_ok=True)
        reveal(folder)
        return {"ok": True}


# -- the machine -----------------------------------------------------------------------


def _hotkey_module(name: str):
    """A function from `flow.hotkey`, or None off Windows — that module binds user32 at
    import, and the checks it offers only mean anything where the hotkeys exist.

    A Mac has a chord too (`flow.keys_mac`, the CGEventTap helper) and its own
    `parse_chord` with the same rules under the Mac's names, so Home judges a typed
    chord there as well; without this every string was saved unchecked and failed
    only at the next start. The shortcuts' `parse` is `flow.shortcuts`', which both
    platforms share (Mac parity slice 2, 2026-12-09)."""
    if name == "parse":
        from .. import shortcuts

        return shortcuts.parse
    if sys.platform == "darwin":
        if name != "parse_chord":
            return None
        try:
            from .. import keys_mac

            return keys_mac.parse_chord
        except Exception:
            return None
    if sys.platform != "win32":
        return None
    try:
        from .. import hotkey

        return getattr(hotkey, name)
    except Exception:
        return None


def reveal(folder: Path) -> None:
    """Show a folder in the platform's file manager."""
    try:
        if sys.platform == "win32":
            os.startfile(str(folder))  # noqa: S606 - a folder of Flow's own
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    except OSError:
        pass


def pick_folder() -> str:
    """Ask for a folder with the platform's own dialog. "" when cancelled or unavailable.

    A process of its own rather than a dialog in Flow's window: this runs on a request
    thread, and a modal dialog on the pill's thread would freeze the pill while it is
    open. PowerShell's folder browser on Windows, AppleScript's chooser on a Mac.
    """
    try:
        if sys.platform == "win32":
            script = (
                "Add-Type -AssemblyName System.Windows.Forms;"
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
                "$d.Description = 'Choose the project folder Ask should answer about';"
                "$d.UseDescriptionForTitle = $true;"
                "if ($d.ShowDialog() -eq 'OK') { [Console]::Out.Write($d.SelectedPath) }"
            )
            out = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", script],
                capture_output=True, text=True, timeout=600,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return out.stdout.strip()
        if sys.platform == "darwin":
            out = subprocess.run(
                ["osascript", "-e", 'POSIX path of (choose folder with prompt '
                                    '"Choose the project folder Ask should answer about")'],
                capture_output=True, text=True, timeout=600,
            )
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


__all__ = ["Api", "ApiError", "human"]

from . import page_services as _page_services
from .services import SERVICES as _services
