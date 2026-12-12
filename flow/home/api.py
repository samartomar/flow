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
import re
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

from .. import kinds, languages, lenses, stats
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
from ..refine import EFFORTS, NAME_MAX, STYLE_MAX, available, named, style_text
from ..session import CONVERSE, DICTATE, REFINE, RECENT_ANSWERED, RECENT_ASKED
from ..snapshot import build_snapshot
from ..version import check_update, version
from .bridge import Busy
from .models import BY_NAME, BY_RETIRED, BY_VARIANT, PARAKEET_SPECS, SPECS, human
from .voice import accuracy_summary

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

#: What this machine is called in a sentence: "on this PC" was written on Windows and
#: read wrong on the first Mac to open Home. One name, so a message cannot say both.
HERE = "this Mac" if sys.platform == "darwin" else "this PC"


def access_all(access: dict | None) -> bool:
    return isinstance(access, dict) and all(access.get(key) == "on"
                                            for key in ("mic", "listen", "ax"))


def _key_name(combo) -> str:
    if not isinstance(combo, str):
        return ""
    names = {"control": "ctrl", "command": "cmd", "meta": "cmd", "option": "opt",
             "windows": "win"}
    return "+".join(names.get(part.strip().lower(), part.strip().lower())
                    for part in combo.split("+") if part.strip())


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
               "opencode": "OpenCode", "copilot": "Copilot", "kiro-cli": "Kiro CLI"}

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
    "filler": "what speech models write when they hear only the room",
    "unconfident": "Flow was not sure these were words",
    "unconfident-tokens": "Flow was not sure these were words",
    "unconfident-words": "Flow was not sure these were words",
    "unconfirmed-quiet-word": "The recording did not confirm the quiet word",
    "empty": "nothing but noise",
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


def _day(at: float, now: float) -> str:
    """The heading an entry is grouped under: Today, Yesterday, or the date."""
    midnight = _midnight(now)
    if at >= midnight:
        return "Today"
    if at >= _midnight(midnight - 3600):
        return "Yesterday"
    d = time.localtime(at)
    return f"{time.strftime('%A', d)} {d.tm_mday} {time.strftime('%B', d)}"


def _when(at: float, now: float) -> str:
    """A conversation's time, the way a list of them reads it."""
    d = time.localtime(at)
    midnight = _midnight(now)
    if at >= midnight:
        return f"Today, {time.strftime('%H:%M', d)}"
    if at >= _midnight(midnight - 3600):
        return "Yesterday"
    if at >= midnight - 6 * 86400:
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
    outcome = e.get("outcome") or (
        "set_aside" if e["kind"] == SET_ASIDE else
        "not_pasted" if e.get("how") in ("not pasted", "not copied") else
        "refined" if e["kind"] == REFINED else
        "asked" if e["kind"] == ASKED else "dictated"
    )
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


def _lenses(profile) -> dict:
    """What the Lenses page needs (decisions.md 2026-11-24): every lens with the
    instructions a question carries through it, which is selected, and when each was
    last used. The Styles page's shape, for Ask."""
    selected = getattr(profile, "lens", lenses.NONE) if profile is not None else lenses.NONE
    edits = getattr(profile, "lens_edits", {}) or {} if profile is not None else {}
    used = getattr(profile, "lens_used", {}) or {} if profile is not None else {}
    own = getattr(profile, "lenses", []) or [] if profile is not None else []
    rows = []
    for key in lenses.ORDER:
        lens = lenses.BUILT_IN[key]
        rows.append({"key": key, "label": lens.label, "builtin": True,
                     "plain": key == lenses.NONE, "edited": bool(edits.get(key)),
                     "instructions": edits.get(key) or lens.instructions,
                     "used": used.get(key)})
    for entry in own:
        if isinstance(entry, dict) and "key" in entry:
            rows.append({"key": entry["key"], "label": entry.get("name", ""),
                         "builtin": False, "plain": False, "edited": False,
                         "instructions": entry.get("instructions", ""),
                         "used": used.get(entry["key"])})
    if selected not in [r["key"] for r in rows]:
        selected = lenses.NONE
    return {"selected": selected, "lenses": rows}


class ApiError(Exception):
    """A request the page made that cannot be done, said the way the page shows it."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class Api:
    """The routes, over one `Home`."""

    def __init__(self, home) -> None:
        self.home = home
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
            ("POST", "/api/replies"): self.replies,
            ("POST", "/api/replies/preview"): self.replies_preview,
            ("POST", "/api/voices/engine"): self.voice_engine,
            ("POST", "/api/voices/piper"): self.piper_voice,
            ("GET", "/api/dictate"): self.dictate_page,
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
            ("POST", "/api/history/heard"): self.history_heard,
            ("POST", "/api/history/recover"): self.history_recover,
            ("POST", "/api/history/choice"): self.history_choice,
            ("POST", "/api/history/days"): self.history_days,
            ("POST", "/api/history/pause"): self.history_pause,
            ("POST", "/api/history/delete"): self.history_delete,
            ("POST", "/api/history/clear"): self.history_clear,
            ("POST", "/api/history/fix"): self.history_fix,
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
            ("POST", "/api/settings/languages"): self.set_languages,
            ("POST", "/api/settings/mic-order"): self.set_mic_order,
            ("POST", "/api/settings/this-mac"): self.set_this_mac,
            ("POST", "/api/settings/report-preview"): self.report_preview,
            ("POST", "/api/settings/build"): self.settings_build,
            ("POST", "/api/settings/recorder/validate"): self.recorder_validate,
            ("POST", "/api/settings/recorder"): self.record_shortcut,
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
            ("POST", "/api/settings/lens"): self.set_lens,
            ("POST", "/api/settings/lens/new"): self.new_lens,
            ("POST", "/api/settings/flows"): self.set_flows,
            ("POST", "/api/update"): self.update,
            ("POST", "/api/open"): self.open_folder,
            ("POST", "/api/flow-window/open"): self.open_flow_window,
        }

    def handle(self, method: str, path: str, body: dict) -> tuple[int, dict]:
        route = self.routes.get((method, path))
        if route is None:
            return 404, {"error": "no such page"}
        try:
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
        data["navigate"] = self.home.take_navigate()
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

    def _receipt_items(self) -> list[dict]:
        now = time.time()
        midnight = _midnight(now)
        h = self._history()
        entries = h.entries((REFINED, ASKED)) if h.choice == KEEP else \
            list(getattr(self.session, "egress", []))
        items = []
        for e in entries:
            agent = e.get("cli", "")
            if e["at"] < midnight or not agent:
                continue
            if e["kind"] == ASKED:
                text = e["text"]
                kind = "audio" if e.get("via") == "live" else "question"
            else:
                text = e.get("corrected") or e.get("heard") or e["text"]
                kind = "refine"
            items.append({"id": e["id"], "at": e["at"],
                          "agent": "OpenAI" if kind == "audio" else AGENT_NAMES.get(agent, agent),
                          "kind": kind, "text": text})
        return items

    def _receipt_summary(self) -> dict:
        items = self._receipt_items()
        audio = sum(item["kind"] == "audio" for item in items)
        texts = len(items) - audio
        agents: dict[str, int] = {}
        for item in items:
            if item["kind"] != "audio":
                agents[item["agent"]] = agents.get(item["agent"], 0) + 1
        audio_line = (f"Your audio never left {HERE}." if not audio else
                      f"{audio} audio question{'' if audio == 1 else 's'} went to OpenAI.")
        text_line = (f"{texts} text{'' if texts == 1 else 's'} went to "
                     + ", ".join(agents) + ".") if texts else "No texts left " + HERE + "."
        return {"texts": texts, "audio": audio,
                "agents": [{"name": name, "texts": count} for name, count in agents.items()],
                "sentence": audio_line + " " + text_line}

    def home_receipt(self, _body: dict) -> dict:
        return {**self._receipt_summary(), "items": self._receipt_items()}

    def home_page(self, _body: dict) -> dict:
        s = self.session
        profile = self.profile

        def read() -> dict:
            asr = getattr(s, "asr", None)
            lexicon = getattr(asr, "lexicon", None)
            try:
                terms = len(lexicon.terms()) if lexicon is not None else 0
                corrections = len(lexicon.pairs()) if lexicon is not None else 0
            except Exception:
                terms = corrections = 0
            names = getattr(asr, "names", None)
            engine = getattr(asr, "engine", "whisper")
            return {
                "read_aloud": "unavailable" if getattr(s, "speaker", None) is None else
                              "off" if getattr(s, "muted", True) else "on",
                "recent": [{"kind": role, "text": text}
                           for role, text in list(getattr(s, "recent", []))[:8]],
                "workspace": getattr(s, "workspace", None),
                "cli": getattr(s, "provider", "") or "",
                "mic": getattr(getattr(s, "mic", None), "device_name", "") or "",
                "loaded": bool(getattr(asr, "loaded", False)),
                "loading": bool(getattr(asr, "loading", False)),
                # The Speech model row's name, which reads ", on the CPU" after it: an
                # engine with no tier names (Parakeet, Apple's) is named as itself.
                "final": names[1] if isinstance(names, tuple)
                else ENGINE_NAMES.get(engine, ""),
                "backend": getattr(asr, "device", "") if engine == "parakeet" else "",
                "engine": engine,
                "device": getattr(asr, "device", "") if asr is not None else "",
                "terms": terms,
                "corrections": corrections,
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
            }

        live = self._call(read)
        calibrated = bool(profile is not None and profile.calibrated)
        first_run = self.home.firstrun.public() if self.home.firstrun is not None else {
            "steps": [], "current": "done", "records": [], "last": None}
        latest = {row["step"]: row for row in first_run["records"]}
        older_profile = not latest and bool(profile is not None and profile.welcomed)

        def proved(step: str) -> bool:
            return latest.get(step, {}).get("outcome") == "passed"

        tuned = ""
        if calibrated and profile.calibrated_at:
            tuned = time.strftime("%d %b", time.localtime(profile.calibrated_at))
        setup = [
            {"id": "mic", "title": "Microphone",
             "done": proved("mic") or older_profile and bool(live["mic"]),
             "detail": live["mic"] or "no microphone found", "page": "settings"},
            {"id": "model", "title": "Speech model", "done": live["loaded"],
             "detail": (_loaded_detail(live) if live["loaded"]
                        else "loading" if live["loading"] else "not loaded yet"),
             "page": "models"},
            {"id": "agent", "title": "Ask and Refine", "done": bool(live["cli"]),
             "detail": (f"{live['cli']} found on {HERE}" if live["cli"]
                        else "install claude or codex to ask questions and refine prompts"),
             "page": "models"},
            {"id": "workspace", "title": "A workspace for Ask", "done": bool(live["workspace"]),
             "detail": live["workspace"] or "the project folder answers are about",
             "page": "settings"},
            {"id": "voice", "title": "Tune Flow to your voice", "done": calibrated,
             "detail": f"tuned {tuned}" if tuned else "60 seconds of reading aloud",
             "page": "voice"},
            {"id": "words", "title": "Fix the names Flow mishears",
             "done": live["corrections"] > 0,
             "detail": (f"{live['corrections']} correction"
                        + ("" if live["corrections"] == 1 else "s") if live["corrections"]
                        else 'say "change X to Y", or add a correction on Dictate'),
             "page": "dictate"},
            {"id": "permissions", "title": "Permissions",
             "done": proved("permissions") or older_profile,
             "detail": "checked during the first run", "page": "settings"},
            {"id": "languages", "title": "Languages you speak",
             "done": proved("languages") or older_profile and bool(getattr(profile, "languages", ())),
             "detail": "your answer is saved, but does not narrow detection yet",
             "page": "settings"},
            {"id": "history", "title": "History",
             "done": proved("history") or older_profile and getattr(profile, "history", None) is not None,
             "detail": "your keeping choice from the first run", "page": "history"},
        ]
        # Both paths passed, never defaulted: the files this session actually uses, which
        # under a test or the demo are not the ones in the user's home folder.
        reading = stats.read(trace=self.home.trace_path, profile=profile.path) \
            if profile is not None else stats.Reading()
        today, life = reading.today, reading.life
        saved = max(0, round(today.words / stats.TYPING_WPM - today.ms / 60000))
        now = time.time()
        h = self._history()
        if h.choice == KEEP:
            recent = [_entry_view(e, now) for e in h.entries(HISTORY_FILTERS["all"])
                      if e["at"] >= _midnight(now)][:7]
            for row in recent:
                row["side"] = "ask" if row["kind"] == ASKED else "dictate"
        else:
            recent = []
            for index, item in enumerate(live["recent"]):
                side = "ask" if item["kind"] in (RECENT_ASKED, RECENT_ANSWERED) else "dictate"
                recent.append({"id": f"memory-{index}", "side": side,
                               "kind": item["kind"], "text": item["text"],
                               "outcome": "asked" if side == "ask" else "dictated",
                               "recover": False})
        snapshot = build_snapshot(s, self.home.surface)
        return {
            "stats": {
                "today_words": today.words,
                "today_minutes": round(today.ms / 60000, 1),
                "saved_minutes": saved,
                "typing_wpm": stats.TYPING_WPM,
                "since": (time.strftime("%H:%M", time.localtime(today.since))
                          if today.since else None),
                "all_words": life.words if life.counted else None,
            },
            "read_aloud": live["read_aloud"],
            "setup": setup,
            "first_run": first_run,
            "recent": recent,
            "mode": live["mode"],
            "workspace": live["workspace"],
            "cli": live["cli"],
            "shortcuts": self._shortcut_names(),
            "history": self._history_state(),
            "receipt": self._receipt_summary(),
            "running": snapshot["health"] != "stopped",
            "health": snapshot["health"],
            "accuracy": accuracy_summary(self.home),
            "day_one": not recent,
            "model": snapshot["model"],
            "agent_available": bool(live["cli"]),
            "tips": ([] if not recent else [{
                "id": "fix-word", "title": "Fix a word by saying it",
                "text": "Hold the keys and say “change cube control to kubectl”.",
            }]),
        }

    def _history_state(self) -> dict:
        """What the other pages say about History: whether it keeps, and for how long."""
        h = self._history()
        return {"choice": h.choice, "keeping": h.keeping, "days": h.days,
                "paused": h.paused}

    def _shortcut_names(self) -> dict:
        """The keys the Home page names for each side, as they registered here."""
        hotkeys = self.home.hotkeys
        chord = getattr(hotkeys, "chord", None) if hotkeys is not None else None
        ask = getattr(hotkeys, "ask_chord", None) if hotkeys is not None else None
        return {
            "dictate": chord.describe() if chord is not None else "",
            "gesture": getattr(chord, "gesture", "") if chord is not None else "",
            # Ask's own hold (decisions.md 2026-09-23, "Ask's own hold"), as it
            # installed this launch — "" when it is off or its hook was refused.
            "ask": ask.describe() if ask is not None else "",
            # Whether a Type paste can be corrected by voice this launch: that
            # watches the keyboard through a chord's hook, so with no chord it
            # cannot (decisions.md 2026-09-23, "Correcting a Type paste").
            "corrects": getattr(hotkeys, "hook", None) is not None
            if hotkeys is not None else False,
            "toggle": (getattr(hotkeys, "chosen", {}) or {}).get("toggle", "")
            if hotkeys is not None else "",
            "mode": (getattr(hotkeys, "chosen", {}) or {}).get("mode", "")
            if hotkeys is not None else "",
            "paste_last": (getattr(hotkeys, "chosen", {}) or {}).get("paste_last", "")
            if hotkeys is not None else "",
            "rewrite": (getattr(hotkeys, "chosen", {}) or {}).get("rewrite", "")
            if hotkeys is not None else "",
        }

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
                "model": getattr(s, "cli_model", "") or "",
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
        active = self.session.engine_variant
        requested = self.home.requested_build
        builds = []
        for key in self.home.build_choices:
            variant = parakeet.VARIANTS[key]
            size = variant.bytes
            if key == "gpu":
                size += parakeet.RUNTIMES[parakeet.gpu_backend()[0]].zip.size
            builds.append({"key": key, "language": variant.language,
                           "precision": variant.precision, "size_text": human(size),
                           "installed": parakeet.model_present(key)})
        status = self.session.engine_switch()
        if requested:
            job = self.home.models.downloads.jobs().get(BY_VARIANT[requested].name)
            if job is not None and job.state in ("running", "failed"):
                status = {**job.public(),
                          "state": "downloading" if job.state == "running" else "failed",
                          "engine": "parakeet", "variant": requested, "reason": job.error,
                          "downloaded": human(job.done), "download_size": human(job.total)}
        usable = active and parakeet.model_present(active)
        failed = status and status["state"] == "failed" and status["variant"] == active
        if active not in self.home.build_choices or (
                requested == active and (failed or getattr(profile, "speech_build", "") != active)):
            usable = usable and self.session.asr.loaded
        cleanup = (parakeet.legacy_bytes() if profile is not None and usable
                   and profile.speech_build == active and not profile.speech_cleanup_decided else 0)
        active_build = next((build for build in builds if build["key"] == active), None)
        if usable and active_build is None:
            variant = parakeet.VARIANTS[active]
            active_build = {"language": variant.language, "precision": variant.precision,
                            "size_text": human(variant.bytes)}
        return {"options": builds, "active": active if usable else "",
                "active_build": active_build if usable else None,
                "engine": self.session.engine, "default": self.home.default_build,
                "backend": self.session.asr.device if self.session.engine == "parakeet" else "",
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

    def dictate_page(self, _body: dict) -> dict:
        from .voice import accuracy_measurements

        page = self.voice_page({})
        dictionary = page["dictionary"]
        counts = {key.casefold(): value for key, value in
                  (getattr(self.profile, "pairs", {}) or {}).items()} \
            if self.profile is not None else {}
        pairs = [{"wrong": row["wrong"], "right": row["right"],
                  "used": counts.get(f"{row['wrong']} -> {row['right']}".casefold(), 0),
                  "source": "You added it"}
                 for row in dictionary["corrections"]]
        chain = getattr(self.home.voice, "chain", None)
        chain_public = chain.public() if chain is not None else {
            "state": "idle", "error": "",
            "steps": [{"name": name, "state": "waiting", "detail": ""}
                      for name in ("Microphone", "Hearing", "Corrections", "Landing")],
        }
        return {
            "corrections": {
                "enabled": dictionary["enabled"], "pairs": pairs,
                "learned": dictionary["learned"], "used": dictionary["used"],
                "legacy_lines": len(dictionary["terms"]), "cap": dictionary["cap"],
            },
            "commands": page["commands"], "send": page["send"],
            "voice": {"tune": page["tune"], "check": page["check"],
                      "history": accuracy_measurements(self.home),
                      "accuracy": accuracy_summary(self.home)},
            "chain": chain_public,
        }

    def dictate_correction(self, body: dict) -> dict:
        from ..lexicon import append_pair

        wrong, right = body.get("wrong"), body.get("right")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("a correction is what Flow writes, and what to write instead")
        why = append_pair(self._writable_lexicon(), wrong, right)
        if why:
            raise ApiError(why)
        return self.dictate_page({})

    def chain_test(self, body: dict) -> dict:
        action = body.get("action")
        task = self.home.voice.chain
        if action == "start":
            self.home.voice.listen.stop()
            busy = self.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start()
            if why:
                raise ApiError(why)
        elif action == "cancel":
            task.cancel()
        else:
            raise ApiError("the action is start or cancel")
        return self.dictate_page({})

    def _lexicon_path(self) -> Path | None:
        """The dictionary file this session reads, or None when `--no-lexicon` turned it
        off — in which case nothing on the page may write to one."""
        from ..lexicon import NUL_PATH

        path = self.home.lexicon_path
        if path is None or Path(path) == NUL_PATH:
            return None
        return Path(path)

    def _writable_lexicon(self) -> Path:
        path = self._lexicon_path()
        if path is None:
            raise ApiError("the dictionary is off for this launch (--no-lexicon)")
        return path

    def voice_page(self, _body: dict) -> dict:
        from ..help import COMMANDS
        from ..lexicon import MAX_TERMS, entries

        path = self._lexicon_path()
        terms: list[str] = []
        corrections: list[tuple[str, str]] = []
        exists = False
        if path is not None:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
                exists = True
            except OSError:
                text = ""
            terms, corrections = entries(text)
        profile = self.profile
        declared = {w.lower() for w, _r in corrections}

        def read() -> dict:
            if profile is None:
                return {"learned": [], "last": None}
            rows = []
            for wrong, right, times in profile.learned_pairs():
                key = f"{wrong.lower()} -> {right}"
                status = ("fixed" if wrong.lower() in declared
                          else "declined" if key in profile.dismissed else "offer")
                rows.append({"wrong": wrong, "right": right, "times": times, "status": status})
            last = None
            if profile.calibrated:
                last = {"floor_db": profile.floor_db, "speech_db": profile.speech_db,
                        "gap_db": round(profile.speech_db - profile.floor_db, 1),
                        "confidence": profile.confidence,
                        "at": (time.strftime("%d %b %Y", time.localtime(profile.calibrated_at))
                               if profile.calibrated_at else ""),
                        "device": profile.calibrated_device or ""}
            return {"learned": rows, "last": last}

        live = self._call(read)
        s = self.session
        # A name the check offered and the person then added is not offered twice.
        check = self.home.voice.check.public()
        known = {t.lower() for t in terms}
        check["offers"] = [w for w in check["offers"] if w.lower() not in known]
        for score in check["scores"]:
            score["offer"] = [w for w in score["offer"] if w.lower() not in known]
        return {
            "dictionary": {
                "enabled": path is not None,
                "exists": exists,
                "path": str(path) if path is not None else "",
                "terms": terms,
                "corrections": [{"wrong": w, "right": r} for w, r in corrections],
                "used": len(terms) + len(corrections),
                "cap": MAX_TERMS,
                "learned": live["learned"],
            },
            "tune": {**self.home.voice.tune.public(), "last": live["last"],
                     "profile": profile is not None},
            "check": check,
            "commands": [{"say": say, "does": does} for say, does, _route in COMMANDS],
            "send": {"word": s.send_words[0], "enter_word": s.send_words[1],
                     "pastes": bool(getattr(s, "pastes", True))},
        }

    def add_word(self, body: dict) -> dict:
        from ..lexicon import append_term

        term = body.get("term")
        if not isinstance(term, str):
            raise ApiError("type a word first")
        why = append_term(self._writable_lexicon(), term)
        if why:
            raise ApiError(why)
        return self.voice_page({})

    def remove_word(self, body: dict) -> dict:
        from ..lexicon import remove_entry

        term = body.get("term")
        if not isinstance(term, str) or not term.strip():
            raise ApiError("name the word to remove")
        why = remove_entry(self._writable_lexicon(), term=term)
        if why:
            raise ApiError(why)
        return self.voice_page({})

    def add_correction(self, body: dict) -> dict:
        from ..lexicon import append_pair

        wrong, right = body.get("wrong"), body.get("right")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("a correction is what Flow hears, and what to write instead")
        why = append_pair(self._writable_lexicon(), wrong, right)
        if why:
            raise ApiError(why)
        return self.voice_page({})

    def remove_correction(self, body: dict) -> dict:
        from ..lexicon import remove_entry

        wrong = body.get("wrong")
        if not isinstance(wrong, str) or not wrong.strip():
            raise ApiError("name the correction to remove")
        why = remove_entry(self._writable_lexicon(), wrong=wrong)
        if why:
            raise ApiError(why)
        return self.voice_page({})

    def learned(self, body: dict) -> dict:
        """What to do with a pair Flow learned from the person's fixes.

        `fix` declares it — one arrow line appended to the dictionary, the same act as
        the draft menu's offer. `never` stops the offer and keeps the learned spelling
        listened for (`dismiss_pair` — asking is what needed consent, biasing never did).
        `forget` unlearns it: the count goes, and the bias with it.
        """
        from ..lexicon import append_pair

        wrong, right, action = body.get("wrong"), body.get("right"), body.get("action")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("name the pair")
        profile = self._need_profile()
        if action == "fix":
            why = append_pair(self._writable_lexicon(), wrong, right)
            if why:
                raise ApiError(why)
        elif action == "never":
            self._call(lambda: profile.dismiss_pair(wrong, right))
            self._save()
        elif action == "forget":
            if not self._call(lambda: profile.forget_pair(wrong, right)):
                raise ApiError("Flow had not learned that one")
            self._save()
        else:
            raise ApiError("the action is fix, never or forget")
        return self.voice_page({})

    def tune(self, body: dict) -> dict:
        """Tuning Flow to this voice: start, finish ("done reading"), cancel."""
        task = self.home.voice.tune
        action = body.get("action")
        if action == "start":
            # The first run's microphone test is a meter and nothing else; a tuning
            # asked for ends it rather than being refused by it.
            self.home.voice.listen.stop()
            busy = self.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start()
            if why:
                raise ApiError(why)
        elif action == "finish":
            task.finish()
        elif action == "cancel":
            task.cancel()
        else:
            raise ApiError("the action is start, finish or cancel")
        return self.voice_page({})

    def check(self, body: dict) -> dict:
        """The accuracy check: start, record the current sentence, stop it, cancel."""
        task = self.home.voice.check
        action = body.get("action")
        if action == "start":
            self.home.voice.listen.stop()
            busy = self.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start()
        elif action == "record":
            why = task.record()
        elif action == "stop":
            task.stop()
            why = ""
        elif action == "cancel":
            task.cancel()
            why = ""
        else:
            raise ApiError("the action is start, record, stop or cancel")
        if why:
            raise ApiError(why)
        return self.voice_page({})

    # -- History --------------------------------------------------------------

    def _history(self):
        history = getattr(self.session, "history", None)
        return history if history is not None else NullHistory()

    def history_page(self, body: dict) -> dict:
        """What was handed over and set aside, newest first — when it is kept.

        One read of every dictation entry, filtered here rather than on the writer: the
        counts under the filter buttons and "today" both need the unfiltered list, and a
        second trip through the writer's queue would be the same copy twice.
        """
        h = self._history()
        kind = body.get("kind") if body.get("kind") in HISTORY_FILTERS else "all"
        query = body.get("query") if isinstance(body.get("query"), str) else ""
        query = " ".join(query.split())[:200]
        now = time.time()
        everything = h.entries(HISTORY_FILTERS["all"]) if h.choice == KEEP else []
        wanted = HISTORY_FILTERS[kind]
        shown = [e for e in everything if e["kind"] in wanted and matches(e, query)]
        midnight = _midnight(now)
        today = [e for e in everything if e["at"] >= midnight and e["kind"] in HANDED]
        profile = self.profile
        reading = stats.read(trace=self.home.trace_path, profile=profile.path) \
            if profile is not None else stats.Reading()
        hotkeys = self.home.hotkeys
        return {
            "profile": profile is not None,
            "choice": h.choice,
            "keeping": h.keeping,
            "paused": h.paused,
            "days": h.days,
            "day_choices": list(HISTORY_DAYS),
            "error": h.error,
            "unreadable": h.unreadable,
            "path": str(h.path) if h.path else "",
            "kind": kind,
            "query": query,
            "counts": {k: sum(1 for e in everything if e["kind"] in kinds)
                       for k, kinds in HISTORY_FILTERS.items()},
            "entries": [_entry_view(e, now) for e in shown[:HISTORY_PAGE]],
            "more": max(0, len(shown) - HISTORY_PAGE),
            "today": {"words": reading.today.words, "pastes": len(today)},
            "paste_last": ((getattr(hotkeys, "chosen", {}) or {}).get("paste_last", "")
                           if hotkeys is not None else ""),
            "lexicon": self._lexicon_path() is not None,
        }

    def _history_view(self, body: dict) -> dict:
        """The page again, with the filter the request was made under."""
        return self.history_page({"kind": body.get("kind"), "query": body.get("query")})

    def _memory_entry(self, entry_id) -> dict | None:
        if not isinstance(entry_id, str):
            return None
        match = re.fullmatch(r"memory-(\d+)", entry_id)
        if match is None:
            return None
        index = int(match.group(1))
        recent = self._call(lambda: list(getattr(self.session, "recent", [])))
        if index >= len(recent):
            return None
        kind, text = recent[index]
        return {"id": entry_id, "kind": kind, "text": text}

    def history_recover(self, body: dict) -> dict:
        entry_id = body.get("id")
        entry = self._memory_entry(entry_id)
        if entry is None:
            entry = self._history().get(entry_id) if isinstance(entry_id, str) else None
        if entry is None:
            raise ApiError("that entry is gone", 404)
        surface = self.home.surface
        if surface is None or not callable(getattr(surface, "_paste_last", None)):
            raise ApiError("Paste it from the pill while Flow is running")
        text = entry["text"]
        self._call(lambda: surface._paste_last(text=text))
        return self._history_view(body)

    def history_heard(self, body: dict) -> dict:
        entry_id = body.get("id")
        entry = self._memory_entry(entry_id)
        if entry is None:
            entry = self._history().get(entry_id) if isinstance(entry_id, str) else None
        if entry is None:
            raise ApiError("that entry is gone", 404)
        heard = entry.get("heard") or entry["text"]
        corrected = entry.get("corrected") or heard
        words = []
        for item in entry.get("word_scores", []):
            gate = TOKEN_LOGPROB_MIN if item["scale"] == "token" else WORD_CONF_MIN
            words.append({**item, "unsure": item["score"] < gate})
        return {"id": entry["id"], "heard": heard, "corrected": corrected,
                "landed": entry["text"], "words": words,
                "lexicon": self._lexicon_path() is not None}

    def history_choice(self, body: dict) -> dict:
        """Keep, or stop keeping. Only ever from a press — nothing else sets this.

        "Off" deletes what was kept, because "Don't keep it" is a promise about the
        disk and not only about the future: a file of last month's words left behind
        by somebody who chose off would be the opposite of what they chose. The page
        asks before it sends this.
        """
        choice = body.get("choice")
        if choice not in (KEEP, OFF):
            raise ApiError("choose to keep history, or not")
        profile = self._need_profile()
        h = self._history()

        def apply() -> bool:
            profile.history = choice
            return profile.save()

        # Delete first, then save "off". The other order kept the file for good when the
        # save timed out on the bridge (which still runs it later) or the delete failed:
        # once "off" is saved every History method returns early, so nothing tried again.
        # Failing this way round leaves "keep" with nothing kept, which a press retries;
        # `History._sweep` covers whatever still slips past (decisions.md 2026-11-08).
        if choice == OFF and not h.forget():
            raise ApiError(h.error or "could not delete the history file")
        if choice == OFF:
            for name in ("accuracy.json", "accuracy.tmp"):
                try:
                    (profile.path.parent / name).unlink(missing_ok=True)
                except OSError as exc:
                    raise ApiError(f"could not delete accuracy history: {exc}")
        if not self._call(apply):
            raise ApiError(f"could not save {profile.path}")
        h.paused = False
        return self.history_page({})

    def history_days(self, body: dict) -> dict:
        days = body.get("days")
        if isinstance(days, bool) or days not in HISTORY_DAYS:
            raise ApiError("keep history for 7, 30 or 90 days")
        profile = self._need_profile()

        def apply() -> bool:
            profile.history_days = days
            return profile.save()

        if not self._call(apply):
            raise ApiError(f"could not save {profile.path}")
        return self._history_view(body)

    def history_pause(self, body: dict) -> dict:
        """Stop keeping until resumed or until Flow quits. The choice is untouched."""
        self._history().paused = bool(body.get("paused"))
        return self._history_view(body)

    def history_delete(self, body: dict) -> dict:
        entry_id = body.get("id")
        memory = self._memory_entry(entry_id)
        if memory is not None:
            index = int(entry_id.rsplit("-", 1)[1])

            def remove() -> bool:
                recent = self.session._recent
                position = len(recent) - 1 - index
                if position < 0 or recent[position][1] != memory["text"]:
                    return False
                del recent[position]
                return True

            if not self._call(remove):
                raise ApiError("that entry is already gone")
            return self._history_view(body)
        if not isinstance(entry_id, str) or not self._history().remove(entry_id):
            raise ApiError("that entry is already gone")
        return self._history_view(body)

    def history_clear(self, body: dict) -> dict:
        """Every dictation entry. Conversations are the Conversations page's to delete."""
        self._history().clear(DICTATION)
        return self._history_view(body)

    def history_fix(self, body: dict) -> dict:
        """Fix a word here, or add a correction after the person confirms it.

        The correction goes through `lexicon.append_pair`, the Voice page's own door, so
        every rule that guards the file guards it here too; it is written before the
        entry is changed, so a refused correction leaves the entry as it was.
        """
        h = self._history()
        entry_id, wrong, right = body.get("id"), body.get("wrong"), body.get("right")
        if not all(isinstance(v, str) for v in (entry_id, wrong, right)):
            raise ApiError("say what Flow wrote, and what you said")
        wrong, right = " ".join(wrong.split()), " ".join(right.split())
        if not wrong or not right:
            raise ApiError("say what Flow wrote, and what you said")
        if wrong == right:
            raise ApiError("those are the same words")
        memory = self._memory_entry(entry_id)
        entry = memory if memory is not None else h.get(entry_id)
        if entry is None or (memory is None and entry["kind"] not in HANDED):
            raise ApiError("that entry is gone", 404)
        pattern = re.compile(r"(?<!\w)" + re.escape(wrong) + r"(?!\w)", re.IGNORECASE)
        if not pattern.search(entry["text"]):
            raise ApiError(f"“{wrong}” is not in this entry")
        if body.get("always") and body.get("confirmed") is not True:
            from ..lexicon import _unwritable

            why = _unwritable(wrong) or _unwritable(right)
            if why:
                raise ApiError(why)
            return {"confirmation": f"Always write {wrong} as {right}?",
                    "id": entry_id, "wrong": wrong, "right": right}
        if body.get("always"):
            from ..lexicon import append_pair

            why = append_pair(self._writable_lexicon(), wrong, right)
            if why:
                raise ApiError(why)
        # A function, not a string: `right` is the user's text, and a replacement
        # string would read its backslashes as group references.
        corrected = pattern.sub(lambda _m: right, entry["text"])
        if memory is not None:
            index = int(entry_id.rsplit("-", 1)[1])

            def fix_memory() -> bool:
                recent = self.session._recent
                position = len(recent) - 1 - index
                if position < 0 or recent[position][1] != memory["text"]:
                    return False
                recent[position] = (recent[position][0], corrected)
                return True

            if not self._call(fix_memory):
                raise ApiError("that entry is gone", 404)
            return self._history_view(body)
        h.update(entry_id, text=corrected, fixed=True)
        return self._history_view(body)

    # -- Refine -----------------------------------------------------------------

    def refine_page(self, _body: dict) -> dict:
        writing = _writing(self.profile)
        shortcuts = getattr(self.profile, "style_shortcuts", {}) \
            if self.profile is not None else {}
        results = {
            "prompt": "Tell the team the release moves to Thursday: the decode bug isn’t fixed yet.\nAsk who can pair on it tomorrow.",
            "email": "Hi team,\n\nThe release is moving to Thursday because the decode bug isn’t fixed yet. Could someone pair with me on it tomorrow?\n\nThanks",
            "message": "heads up: release slips to Thursday, decode bug isn’t fixed yet. anyone free to pair tomorrow?",
            "tidy": "The release is slipping to Thursday because the decode bug isn’t fixed yet. Can you tell the team and ask who can pair on it tomorrow?",
        }
        styles = [{**row, "result": results.get(row["key"],
                   f"See how {row['label']} writes the sentence with Preview."),
                   "shortcut": shortcuts.get(row["key"]) or None}
                  for row in writing["styles"]]
        return {**writing, "styles": styles,
                "sample": "so the release is slipping to thursday because uh the decode bug isn’t fixed yet, can you let the team know and ask if anyone can pair on it tomorrow",
                "apps": _app_rows(self.profile)}

    def _refresh_style_keys(self) -> None:
        from ..shortcuts import DEFAULT_BINDINGS, with_style_keys

        hotkeys = self.home.hotkeys
        if hotkeys is None:
            return
        table = getattr(hotkeys, "shortcuts", None)
        if table is not None:
            table.bindings = with_style_keys(DEFAULT_BINDINGS, self.profile.style_shortcuts)
            table.register()
        elif callable(getattr(hotkeys, "rebind_styles", None)):
            hotkeys.rebind_styles(self.profile.style_shortcuts)

    def set_refine_key(self, body: dict) -> dict:
        from ..recorder import validate

        profile = self._need_profile()
        key, combo = body.get("key"), body.get("combo", "")
        if key not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if not isinstance(combo, str):
            raise ApiError("record a shortcut, or leave it unbound")
        combo = combo.strip().lower()
        if combo:
            result = validate(combo, owned=self._owned_bindings())
            if not result["accepted"]:
                raise ApiError(result["reason"])
            combo = result["binding"]

        def apply() -> None:
            table = dict(profile.style_shortcuts)
            if combo:
                table[key] = combo
            else:
                table.pop(key, None)
            profile.style_shortcuts = table

        self._call(apply)
        self._save()
        self._refresh_style_keys()
        return self.refine_page({})

    def run_refine(self, body: dict) -> dict:
        style = body.get("style")
        if style not in self._need_profile().style_keys():
            raise ApiError("that is not one of your styles")
        self._call(lambda: self.session.rewrite_last(style))
        return self.refine_page({})

    # -- Conversations ----------------------------------------------------------

    def ask_page(self, body: dict) -> dict:
        """The conversation on screen — always, from memory — and the kept ones.

        `conv` names a kept conversation to show instead of the live one: read-only
        until somebody carries it on (`ask_continue`), because asking into it means
        making it the thread the pill asks into as well.
        """
        s = self.session
        h = self._history()

        def read() -> dict:
            notes = getattr(s, "notes", None)
            return {
                "conv": getattr(s, "conversation", ""),
                "exchanges": [dict(e) for e in getattr(s, "exchanges", [])],
                "asking": bool(getattr(s, "asking", False)),
                "workspace": getattr(s, "workspace", None),
                "cli": getattr(s, "provider", "") or "",
                "effort": getattr(s, "cli_effort", "") or "",
                "model": getattr(s, "cli_model", "") or "",
                "notes": len(notes) if notes is not None else 0,
                "speaker": getattr(s, "speaker", None) is not None,
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
            }

        live = self._call(read)
        now = time.time()
        live["title"] = next((e["text"] for e in live["exchanges"] if e["kind"] == ASKED), "")
        live["exchanges"] = [_entry_view(e, now) for e in live["exchanges"]]
        live["workspace_leaf"] = _leaf(live["workspace"])
        past = [c for c in h.conversations() if c["conv"] != live["conv"]]
        viewing = None
        conv = body.get("conv")
        if isinstance(conv, str) and conv and conv != live["conv"]:
            entries = h.conversation(conv)
            if entries:
                asked = [e for e in entries if e["kind"] == ASKED]
                ws = next((e["ws"] for e in asked if e.get("ws")), "")
                viewing = {"conv": conv, "title": asked[0]["text"] if asked else "",
                           "ws": ws, "ws_leaf": _leaf(ws),
                           "when": _when(entries[0]["at"], now),
                           "exchanges": [_entry_view(e, now) for e in entries]}
        return {
            "current": live,
            "past": [{"conv": c["conv"], "title": c["title"], "when": _when(c["last"], now),
                      "ws": c["ws"], "ws_leaf": _leaf(c["ws"]), "asked": c["asked"]}
                     for c in past],
            "viewing": viewing,
            "choice": h.choice,
            "keeping": h.keeping,
            "days": h.days,
            "profile": self.profile is not None,
            "conversations": {"current": live,
                              "past": [{**c, "ws_leaf": _leaf(c["ws"]),
                                        "when": _when(c["last"], now)} for c in past]},
            "lenses": _lenses(self.profile),
            "project": {"current": live["workspace"],
                        "recent": list(getattr(self.profile, "workspaces", []) or [])
                        if self.profile is not None else []},
            "open_surface": "flow-window",
        }

    def ask_question(self, body: dict) -> dict:
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ApiError("type a question first")
        if len(text) > MAX_QUESTION_CHARS:
            raise ApiError(f"that is {len(text):,} characters - keep a question under "
                           f"{MAX_QUESTION_CHARS:,}")
        why = self._call(lambda: self.session.ask(text))
        if why:
            raise ApiError(why)
        return self.ask_page({})

    def ask_new(self, _body: dict) -> dict:
        self._call(self.session.new_conversation)
        return self.ask_page({})

    def ask_continue(self, body: dict) -> dict:
        conv = body.get("conv")
        entries = self._history().conversation(conv) if isinstance(conv, str) else []
        if not entries:
            raise ApiError("that conversation is no longer kept", 404)
        why = self._call(lambda: self.session.resume(conv, entries))
        if why:
            raise ApiError(why)
        return self.ask_page({})

    def ask_delete(self, body: dict) -> dict:
        conv = body.get("conv")
        if not isinstance(conv, str) or not conv:
            raise ApiError("name the conversation to delete")
        if conv == self._call(lambda: getattr(self.session, "conversation", "")):
            raise ApiError("that is the conversation on screen - start a new one first")
        if not self._history().remove_conversation(conv):
            raise ApiError("that conversation is already gone")
        return self.ask_page({})

    def _answer(self, body: dict) -> tuple[str, str]:
        """The answer `body` names and the question it answered, from the live
        conversation or from the kept one the page is showing."""
        entry_id, conv = body.get("id"), body.get("conv")
        pool = self._call(lambda: [dict(e) for e in getattr(self.session, "exchanges", [])])
        if not any(e["id"] == entry_id for e in pool) and isinstance(conv, str) and conv:
            pool = self._history().conversation(conv)
        for i, e in enumerate(pool):
            if e["id"] == entry_id and e["kind"] == ANSWERED and e["text"]:
                question = next((q["text"] for q in reversed(pool[:i])
                                 if q["kind"] == ASKED), "")
                return e["text"], question
        raise ApiError("that answer is not here any more", 404)

    def ask_note(self, body: dict) -> dict:
        text, question = self._answer(body)
        if not self._call(lambda: self.session.keep_note(text, question=question)):
            raise ApiError("could not keep that note")
        return self.ask_page({"conv": body.get("conv")})

    def ask_wrap(self, body: dict) -> dict:
        s = self.session
        held = self._call(lambda: len(s.notes))
        if not held:
            raise ApiError("nothing kept yet - press Keep note under an answer first")
        if not self._call(lambda: s.wrap_up(pill=False)):
            raise ApiError("could not write the notes - they are still kept")
        doc, path = self._call(lambda: (s.reply, getattr(s, "wrapped_to", "")))
        page = self.ask_page({"conv": body.get("conv")})
        page["wrapped"] = {"doc": doc, "path": path, "count": held}
        return page

    def ask_say(self, body: dict) -> dict:
        """Read one answer aloud, on request — typed questions are not read on their
        own. `stop` cuts whatever is being said short."""
        s = self.session
        if body.get("stop"):
            self._call(s.stop_speaking)
            return self.ask_page({"conv": body.get("conv")})
        speaker = getattr(s, "speaker", None)
        if speaker is None:
            raise ApiError(f"no voice on {HERE} - answers are shown and not read")
        text, _question = self._answer(body)
        self._say(speaker, text)
        return self.ask_page({"conv": body.get("conv")})

    # -- The first run -----------------------------------------------------------

    def start_page(self, _body: dict) -> dict:
        """The eight proofs, their live state, local records and the model send-off."""
        from ..audio import input_devices

        s = self.session
        profile = self.profile

        def read() -> dict:
            mic = getattr(s, "mic", None)
            asr = getattr(s, "asr", None)
            names = getattr(asr, "names", None) if asr is not None else None
            last = None
            if profile is not None and profile.calibrated:
                last = {"floor_db": profile.floor_db, "speech_db": profile.speech_db,
                        "gap_db": round(profile.speech_db - profile.floor_db, 1)}
            return {
                "mic": getattr(mic, "device_name", "") or "",
                "names": names if isinstance(names, tuple) and len(names) == 2 else None,
                "loaded": bool(getattr(asr, "loaded", False)),
                "engine": getattr(asr, "engine", "whisper"),
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
                "last": last,
                "lent": getattr(s, "mic_on_loan", "") or "",
                "target_app": getattr(s, "target_app", "") or "",
            }

        live = self._call(read)
        if self.home.firstrun is not None:
            self.home.firstrun.refresh(s)
        speech = self.home.models.snapshot()
        rows = {m["name"]: m for m in speech["models"]}
        partial, final = live["names"] or (speech["automatic"]["partial"],
                                           speech["automatic"]["final"])

        def model(name: str) -> dict:
            row = rows.get(name) or {"name": name, "installed": True, "size_text": "",
                                     "speed": None, "download": None}
            return {"name": name, "installed": bool(row.get("installed")),
                    "size_text": row.get("size_text", ""), "speed": row.get("speed"),
                    "download": row.get("download")}

        tiers = {"partial": model(partial), "final": model(final)}
        # The smaller pair — the CPU's own defaults — offered where the recommendation
        # is something bigger: "short on space or time" (the canvas's step 3).
        from ..asr import default_models
        from .models import complete

        small = default_models("cpu")
        alternative = None
        if final not in small and all(n in BY_NAME for n in small):
            missing = sum(BY_NAME[n].size for n in small if not complete(BY_NAME[n].repo))
            alternative = {"partial": small[0], "final": small[1],
                           "size_text": human(missing) if missing else ""}
        if alternative:
            for tier in tiers.values():
                download = tier.get("download") or {}
                if download.get("slow"):
                    download["actions"] = [*download.get("actions", []), "smaller"]
        page = {
            "profile": profile is not None,
            "first_run": self.home.firstrun.public() if self.home.firstrun is not None else {
                "steps": [], "current": "done", "records": [], "last": None},
            "lite": bool(self.home.lite),
            "target_app": live["target_app"],
            "keys": self._shortcut_names(),
            "mode": live["mode"],
            "mic": {"current": live["mic"], "devices": input_devices(),
                    "chosen": getattr(profile, "mic_device", None) if profile else None,
                    "listen": self.home.voice.listen.public(), "lent": live["lent"]},
            "model": {
                **tiers,
                "ready": tiers["partial"]["installed"] and tiers["final"]["installed"],
                "downloading": any((t["download"] or {}).get("state") == "running"
                                   for t in tiers.values()),
                "loaded": live["loaded"],
                "loading": speech["loading"],
                "device": speech["device"],
                "gpu": speech["gpu"],
                "measured_on": speech["measured_on"],
                "alternative": alternative,
            },
            "tune": {**self.home.voice.tune.public(), "last": live["last"],
                     "profile": profile is not None},
            "history": {**self._history_state(), "path": str(self._history().path or "")},
            "languages": self._languages(),
            "writing": self.refine_page({}),
            "practice": self.home.voice.chain.public(),
            # The send word, so step 5 can name the word this profile actually uses. The
            # onboarding sentence reads it rather than hardcoding "send": it is a setting
            # with a tested preset list behind it, and telling somebody to say a word they
            # changed teaches them the wrong one on their first evening. Read through
            # getattr off the live session for the same reason `settings()` does - the
            # session carries the resolved pair, the profile only the stored half.
            "send": {"word": self._send_word()},
            # Under Flow.app: the three Mac permissions, as the app reports them, for the
            # first run's own step (Mac parity slice 4). None anywhere else.
            "mac_access": self._mac_access(),
        }
        if getattr(self.home, "build_choices", ()):
            key = self.home.default_build
            row = rows[BY_VARIANT[key].name]
            builds = self._call(self._speech_builds)
            loaded = bool(live["loaded"]) and builds["active"] == key
            status = builds["switch"] or {}
            single = model(row["name"])
            smaller = BY_VARIANT["int8"] if key != "int8" and "int8" in self.home.build_choices \
                else None
            page["model"] = {
                "partial": single, "final": single, "single": True,
                "ready": row["installed"] and status.get("state") not in ("downloading", "failed"),
                "loaded": loaded, "loading": status.get("state") in ("waiting", "loading"),
                "downloading": status.get("state") == "downloading",
                "alternative": {"partial": smaller.name, "final": smaller.name,
                                "size_text": human(smaller.size)} if smaller else None,
                "device": row["backend"].lower() if key == "gpu" else "cpu",
                "gpu": speech["gpu"], "measured_on": speech["measured_on"],
                "switch": status,
            }
            if smaller and (single["download"] or {}).get("slow"):
                single["download"]["actions"] = [*single["download"]["actions"], "smaller"]
        elif self._gpu_first_run():
            page["model"] = self._gpu_model(live, speech)
        return page

    @staticmethod
    def _mac_link():
        if sys.platform != "darwin":
            return None
        from .. import mac_app  # noqa: PLC0415

        return mac_app.current

    def _mac_access(self) -> dict | None:
        link = self._mac_link()
        access = getattr(link, "access", None)
        return dict(access) if isinstance(access, dict) else None

    def start_access(self, body: dict) -> dict:
        """Ask Flow.app to ask macOS for one permission, or to relaunch Flow."""
        from .. import mac_app  # noqa: PLC0415

        which = body.get("which")
        link = self._mac_link()
        if link is None:
            raise ApiError("Only Flow.app asks for Mac permissions")
        if which == "relaunch":
            link.emit("relaunch")
        elif which in mac_app.ACCESS:
            link.emit("ask", which)
        else:
            raise ApiError("Unknown permission")
        return self.start_page({})

    def _send_word(self) -> str:
        """The word that ends a hands-free utterance, defaulting to the shipped one.

        `SEND_WORD` is the fallback rather than a display of it: a first run with no
        profile still has to tell the truth, and the shipped default is the word that is
        actually going to work.
        """
        from ..edits import SEND_WORD

        words = getattr(self.session, "send_words", None)
        if isinstance(words, (tuple, list)) and words and isinstance(words[0], str):
            return words[0]
        return SEND_WORD

    def start_listen(self, body: dict) -> dict:
        """The microphone test: start listening, or stop."""
        task = self.home.voice.listen
        action = body.get("action")
        if action == "start":
            busy = self.home.voice.busy()
            if busy and not task.busy:
                raise ApiError(busy)
            why = task.start()
            if why:
                raise ApiError(why)
        elif action == "stop":
            task.stop()
        else:
            raise ApiError("the action is start or stop")
        return self.start_page({})

    def start_mic(self, body: dict) -> dict:
        """Choose the microphone from the first run, with the test listening to it after.

        The test is stopped — its stream closed — before the switch, because a switch
        refreshes PortAudio and that is only safe with no stream open (`Mic.use`).
        """
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise ApiError("a microphone is named by its name")
        task = self.home.voice.listen
        was_listening = task.busy
        task.stop()
        if not self._call(lambda: self.session.set_microphone(name or None)):
            raise ApiError("the microphone did not change - the note on the pill says why")
        if was_listening:
            task.start()
        return self.start_page({})

    def _gpu_first_run(self) -> bool:
        """Whether this launch's model step is Parakeet's GPU build and not Whisper's pair.

        `Home.gpu_auto` is `--engine auto`'s own answer for the launch, and a person who has
        since said no (`_cancel_download`, or choosing Whisper) has a saved "whisper" and
        gets Whisper's step back. Nothing here re-derives the precedence.
        """
        saved = getattr(self.profile, "engine", "") if self.profile is not None else ""
        return bool(self.home.gpu_auto) and saved in ("", "parakeet")

    def _gpu_model(self, live: dict, speech: dict) -> dict:
        """`start_page`'s model step on a PC where Parakeet's GPU build is the engine.

        One model does the preview and the pasted words, so the page draws one line
        (`single`). Its download is the job the background fetch started - read, never
        started a second time - and "ready" is the build being installed. The smaller
        alternative is the CPU Whisper pair, as everywhere else.
        """
        from .. import parakeet
        from ..asr import default_models
        from .models import PARAKEET_GPU, complete

        row = next(m for m in speech["models"] if m["name"] == PARAKEET_GPU.name)
        job = self.home.models.downloads.jobs().get(PARAKEET_GPU.name)
        shown = {"name": PARAKEET_GPU.name, "installed": bool(row["installed"]),
                 "size_text": row["size_text"], "speed": row["speed"],
                 "download": row["download"]}
        small = default_models("cpu")
        missing = sum(BY_NAME[n].size for n in small if not complete(BY_NAME[n].repo))
        return {
            "partial": shown, "final": shown, "single": True,
            "ready": shown["installed"],
            "downloading": job is not None and job.state == "running",
            "loaded": bool(live["loaded"]) and live["engine"] == "parakeet",
            "loading": speech["loading"],
            "device": parakeet.gpu_backend()[0] or speech["device"],
            "gpu": speech["gpu"],
            "measured_on": speech["measured_on"],
            "alternative": {"partial": small[0], "final": small[1],
                            "size_text": human(missing) if missing else ""},
        }

    def start_models(self, body: dict) -> dict:
        """Get the speech models ready: the ones this PC will use, or the smaller pair.

        "download" fetches whichever of the session's own models are missing — without
        pinning them, so a later GPU still gets what suits it — and warms the session
        once they are all here. "smaller" is a choice, and is saved as one, through the
        Models page's own route. "cancel" stops what is downloading.
        """
        action = body.get("action")
        if action in ("pause", "resume", "keep"):
            name = body.get("name")
            if name not in SPECS:
                raise ApiError("name the model download")
            changed = (self.home.models.downloads.pause(name) if action == "pause"
                       else self.home.models.downloads.resume(name) if action == "resume"
                       else self.home.models.downloads.keep_going(name))
            if not changed:
                raise ApiError("that download is not in a state for this action")
            return self.start_page({})
        if getattr(self.home, "build_choices", ()):
            if action == "download":
                self._call(lambda: self.home.stage_build(self.home.default_build))
            elif action == "smaller" and self.home.default_build != "int8" \
                    and "int8" in self.home.build_choices:
                self._call(lambda: self.home.stage_build("int8"))
            elif action == "cancel":
                self._call(self.home.cancel_build)
            else:
                raise ApiError("the action is download, a validated smaller build or cancel")
            return self.start_page({})
        names = self._call(lambda: getattr(getattr(self.session, "asr", None), "names", None))
        names = names if isinstance(names, tuple) else ()
        from .models import PARAKEET_GPU, complete

        if self._gpu_first_run() and action in ("download", "cancel"):
            # Parakeet's GPU build is this launch's model: the same download the background
            # fetch started (`start` returns the running job rather than a second one), with
            # the same switch when it lands. Whisper's `warm` is not this engine's business.
            if action == "download":
                from .. import parakeet

                if parakeet.model_present("gpu"):
                    warm = getattr(self.session, "warm", None)
                    if callable(warm):
                        self._call(warm)
                else:
                    self.home.models.downloads.start(PARAKEET_GPU, then_use="engine")
            else:
                self._cancel_download(PARAKEET_GPU)
            return self.start_page({})
        if action == "download":
            missing = [BY_NAME[n] for n in names if n in BY_NAME and not complete(BY_NAME[n].repo)]
            if missing:
                self.home.warm_when_ready = True
                for spec in missing:
                    self.home.models.downloads.start(spec)
            else:
                warm = getattr(self.session, "warm", None)
                if callable(warm):
                    self._call(warm)
        elif action == "smaller":
            from ..asr import default_models

            partial, final = default_models("cpu")
            if self._gpu_first_run():
                # Asking for the smaller Whisper pair declines the Parakeet build, the way
                # cancelling its download does.
                self._cancel_download(PARAKEET_GPU)
                self._remember_whisper()
            self.model_use({"partial": partial, "final": final})
        elif action == "cancel":
            self.home.warm_when_ready = False
            for name in names:
                if name in BY_NAME:
                    self.home.models.downloads.cancel(name)
        else:
            raise ApiError("the action is download, smaller or cancel")
        return self.start_page({})

    def start_step(self, body: dict) -> dict:
        records = self.home.firstrun
        if records is None:
            raise ApiError("the first run needs a profile")
        step, action = body.get("step"), body.get("action")
        if step != records.public()["current"]:
            raise ApiError("finish the first-run steps in order")

        def failed(code: str) -> dict:
            records.record(step, "failed", code)
            return self.start_page({})

        if action == "skip":
            records.record(step, "skipped")
        elif step == "welcome" and action == "continue":
            records.record(step, "passed")
        elif step == "permissions" and action == "verify":
            access = self._mac_access()
            if sys.platform == "darwin" and not access_all(access):
                return failed("permission_off")
            records.record(step, "passed")
        elif step == "keys" and action == "pressed":
            expected = self._shortcut_names()["dictate"]
            if not expected or _key_name(body.get("combo")) != _key_name(expected):
                return failed("key_mismatch")
            records.record(step, "passed")
        elif step == "mic" and action == "verify":
            from ..audio import input_devices

            listen = self.home.voice.listen
            error = listen.error.lower()
            if not input_devices():
                return failed("mic_gone")
            if "busy" in error or "in use" in error or "another app" in error:
                return failed("mic_busy")
            if listen.state == "failed":
                return failed("mic_open_failed")
            if not listen.heard:
                return failed("mic_silent")
            records.record(step, "passed")
        elif step == "languages" and action == "save":
            self.set_languages({"selected": body.get("selected")})
            records.record(step, "passed")
        elif step == "style" and action == "choose":
            key = body.get("key")
            self.set_writing({"default": key})
            app = body.get("app")
            if app is not None:
                if not isinstance(app, str) or not app.strip():
                    raise ApiError("name the app this style is for")
                self.set_app({"exe": app, "kind": key})
            records.record(step, "passed")
        elif step == "practice" and action == "land":
            chain = self.home.voice.chain.public()
            if chain["state"] != "done":
                return failed("practice_not_landed")
            records.record(step, "landed")
        elif step == "practice" and action == "refine":
            if records.public()["last"].get("outcome") != "landed":
                return failed("practice_not_landed")
            self.run_refine({"style": body.get("key")})
            records.record(step, "passed")
        elif step == "history" and action == "choose":
            self.history_choice({"choice": body.get("choice")})
            records.record(step, "passed")
        else:
            raise ApiError("that is not an action for this first-run step")
        return self.start_page({})

    def start_done(self, body: dict) -> dict:
        """The first run is over — finished or skipped. It does not open again.

        Whatever the steps left listening is stopped: a first run closed half-way
        through a tuning must not keep the pill's microphone.
        """
        profile = self._need_profile()
        self.home.voice.listen.stop()
        self.home.voice.tune.cancel()
        self.home.voice.chain.cancel()
        if body.get("skipped") is True and self.home.firstrun is not None:
            self.home.firstrun.skip_remaining()

        def apply() -> bool:
            profile.welcomed = True
            return profile.save()

        if not self._call(apply):
            raise ApiError(f"could not save {profile.path}")
        return self.start_page({})

    # -- Settings -------------------------------------------------------------

    def settings(self, _body: dict) -> dict:
        from ..audio import input_devices

        s = self.session
        profile = self.profile
        hotkeys = self.home.hotkeys
        chord = getattr(hotkeys, "chord", None) if hotkeys is not None else None
        ask_chord = getattr(hotkeys, "ask_chord", None) if hotkeys is not None else None

        def read() -> dict:
            mic = getattr(s, "mic", None)
            return {
                "current": getattr(mic, "device_name", "") or "",
                "last_silent_blocks": getattr(self.home.surface, "last_silent_blocks", None),
                # A device index with no name behind it came from `--device`: the page
                # says so, because that is the one choice this page did not make.
                "flag": (getattr(mic, "pinned", None) is not None
                         and not getattr(mic, "want", None)),
                "workspace": getattr(s, "workspace", None),
                "agent": getattr(s, "provider", "") or "",
                "read_answers": not bool(getattr(s, "muted", True)),
            }

        live = self._call(read)
        chosen = getattr(hotkeys, "chosen", {}) if hotkeys is not None else {}
        overrides = getattr(profile, "hotkeys", {}) if profile is not None else {}
        table = getattr(hotkeys, "shortcuts", None) if hotkeys is not None else None
        notes = dict(getattr(table, "clashes", {}) or {})
        for action in getattr(table, "voiceover", ()) or ():
            notes[action] = ("off while VoiceOver runs: it uses Control+Option, and Flow "
                             "gives those keys back until it stops")
        rows = [{"action": action, "label": label, "combo": chosen.get(action, ""),
                 "override": overrides.get(action, "") if isinstance(overrides.get(action), str)
                 else "", "note": notes.get(action, "")}
                for action, label in HOTKEY_LABELS.items()]
        mic_order = list(getattr(profile, "mic_order", []) or []) if profile is not None else []
        devices = input_devices()
        if live["current"] and all(dev["name"] != live["current"] for dev in devices):
            devices.append({"index": -1, "name": live["current"], "default": True})
        devices.sort(key=lambda dev: (mic_order.index(dev["name"])
                                      if dev["name"] in mic_order else len(mic_order),
                                      not dev.get("default", False), dev["name"]))
        listen = self.home.voice.listen.public()
        paths = {
            "settings": str(profile.path.parent) if profile is not None else "",
            "trace": str(Path(self.home.trace_path).parent) if self.home.trace_path else "",
            "lexicon": str(self.home.lexicon_path or ""),
        }
        return {
            "mic": {
                "devices": [{**dev, "level_db": listen.get("level_db", -90)
                             if dev["name"] == (listen.get("device") or live["current"]) else -90,
                             "listening": listen.get("state") == "listening"
                             and dev["name"] == (listen.get("device") or live["current"])}
                            for dev in devices],
                "order": mic_order,
                "listen": listen,
                "current": live["current"],
                "chosen": getattr(profile, "mic_device", None) if profile is not None else None,
                "flag": live["flag"],
                "last_silent_blocks": live["last_silent_blocks"],
            },
            "shortcuts": {
                "available": hotkeys is not None,
                "lite": bool(self.home.lite),
                "chord": {
                    "keys": getattr(profile, "chord", "") if profile is not None else "",
                    "active": chord is not None,
                    "describe": chord.describe() if chord is not None else "",
                    "gesture": getattr(chord, "gesture", None)
                    or (getattr(profile, "gesture", "hold") if profile is not None else "hold"),
                },
                "ask_chord": {
                    "keys": getattr(profile, "ask_chord", "") if profile is not None else "",
                    "active": ask_chord is not None,
                    "describe": ask_chord.describe() if ask_chord is not None else "",
                },
                "hotkeys": rows,
            },
            "send": {
                "word": s.send_words[0],
                "enter_word": s.send_words[1],
                "presets": list(SEND_WORD_PRESETS),
                "pastes": bool(getattr(s, "pastes", True)),
            },
            "workspaces": {
                "current": live["workspace"],
                "recent": list(getattr(profile, "workspaces", []) or []) if profile else [],
            },
            "ask": {"read_answers": live["read_answers"],
                    "speaks": getattr(s, "speaker", None) is not None},
            "startup": {
                "warm": bool(getattr(profile, "warm", True)) if profile else True,
                # Read the same way `warm` is - through getattr, defaulting to the safe
                # answer when there is no profile at all, which is what a demo or a
                # `--no-profile` launch hands this page. Off is the answer that can
                # never be wrong about somebody's privacy.
                "check": bool(getattr(profile, "check_update", False)) if profile else False,
            },
            # No "design" and no "classic" here since 2026-11-23: Flow has one pill
            # (decisions.md, "One surface"), so the page has no Design row to draw, no
            # Classic panel to size or place, and no route for either.
            # Whether Refine and Ask raise a panel while you talk (the earlier flow).
            "flows": {"panel": bool(getattr(profile, "panel_flows", False)) is True
                      if profile is not None else False},
            "apps": _app_rows(profile),
            "writing": _writing(profile),
            "style_shortcuts": dict(getattr(profile, "style_shortcuts", {}) or {}) if profile else {},
            "lenses": _lenses(profile),
            "paths": paths,
            "profile": profile is not None,
            "theme": getattr(profile, "theme", "light") if profile is not None else "light",
            "version": version(),
            "history": self._history_state(),
            "languages": self._languages(),
            "recorder": {"undo": getattr(self.home, "recorder_undo_token", None)},
            "speech_model": self._speech_card(),
            "agent": {"current": live["agent"],
                      "label": AGENT_NAMES.get(live["agent"], live["agent"] or "None")},
            "projects": {"current": live["workspace"],
                         "recent": list(getattr(profile, "workspaces", []) or []) if profile else []},
            "updates": {"version": version(),
                        "ready": getattr(self.home, "update_ready", None) or _update_ready(),
                        "check": bool(getattr(profile, "check_update", False)) if profile else False},
            "this_mac": {
                "sounds": bool(getattr(profile, "sounds", False)) if profile else False,
                "pause_media": bool(getattr(profile, "pause_media", False)) if profile else False,
                "ignored_apps": list(getattr(profile, "ignored_apps", []) or []) if profile else [],
                "sound_files": ["start.wav", "stop.wav"],
            },
        }

    def _speech_card(self) -> dict:
        asr = getattr(self.session, "asr", None)
        engine = getattr(asr, "engine", "") or ""
        variant = getattr(asr, "variant", "") or getattr(self.profile, "speech_build", "") \
            if self.profile is not None else getattr(asr, "variant", "") or ""
        names = getattr(asr, "names", ()) if engine == "whisper" else ()
        active = variant or (names[-1] if names else ENGINE_NAMES.get(engine, engine or "Speech model"))
        spec = BY_VARIANT.get(variant)
        choices = list(getattr(self.home, "build_choices", ()) or ())
        return {"active": active, "engine": engine,
                "state": "loading" if getattr(asr, "loading", False)
                else "ready" if getattr(asr, "loaded", False) else "not loaded",
                "size_text": human(spec.size) if spec is not None else "",
                "choices": choices if len(choices) >= 2 else [],
                "show_selector": len(choices) >= 2}

    def _owned_bindings(self) -> list[str]:
        profile = self.profile
        if profile is None:
            return []
        return [profile.chord, profile.ask_chord,
                *getattr(profile, "hotkeys", {}).values(),
                *getattr(profile, "style_shortcuts", {}).values()]

    def recorder_validate(self, body: dict) -> dict:
        from ..recorder import validate

        action = body.get("action", "")
        return validate(body.get("combo"), platform=body.get("platform"),
                        owned=self._owned_bindings(),
                        allow_modifier_only=action in ("dictate", "ask"))

    def _refresh_hold(self, action: str) -> bool:
        if action not in ("dictate", "ask"):
            return True
        hotkeys = self.home.hotkeys
        if hotkeys is None:
            return True
        from ..recorder import BUTTONS

        combo = self._recorded_value(action)
        attr = "chord" if action == "dictate" else "ask_chord"
        previous = getattr(hotkeys, attr, None)
        ask = action == "ask"
        if combo in BUTTONS:
            from ..buttons import ButtonHold

            new = ButtonHold(hotkeys.presses, combo, action="ask" if ask else "talk",
                             end_action="ask-end" if ask else "talk-end",
                             break_action="ask-break" if ask else "talk-break")
            new.start()
        elif sys.platform == "darwin":
            from ..keys_mac import MacChord, parse_chord

            mods, _why = parse_chord(combo)
            if mods is None:
                return False
            new = MacChord(hotkeys.presses, mods, gesture="hold", action="ask" if ask else "talk",
                           end_action="ask-end" if ask else "talk-end",
                           break_action="ask-break" if ask else "talk-break",
                           toggle_action="ask-toggle" if ask else "toggle")
            new.installed = True
        else:
            from ..hotkey import ASK_ACTIONS, Chord, parse_chord

            mods, _why = parse_chord(combo)
            if mods is None:
                return False
            options = ASK_ACTIONS if ask else {"gesture": getattr(self.profile, "gesture", "hold")}
            new = Chord(hotkeys.presses, mods, **options)
            if not new.start():
                return False
        setattr(hotkeys, attr, new)
        mouse = getattr(hotkeys, "button_hook", None)
        if mouse is not None:
            mouse.listeners = [listener for listener in mouse.listeners if listener is not previous]
            if combo in BUTTONS:
                mouse.listeners.append(new)
        if previous is not None:
            previous.stop()
        return True

    def record_shortcut(self, body: dict) -> dict:
        import secrets

        from ..recorder import validate

        profile = self._need_profile()
        if "undo" in body:
            token = body.get("undo")
            previous = getattr(self.home, "recorder_undo", {}).get(token)
            if previous is None:
                raise ApiError("that recording has already been undone or is too old")
            action, combo = previous

            def restore() -> None:
                self._assign_recorded(action, combo)

            self._call(restore)
            self._save()
            if not self._refresh_hold(action):
                raise ApiError("the previous hold could not be restored; restart Flow to use it")
            self.home.recorder_undo.pop(token, None)
            self.home.recorder_undo_token = None
            self._refresh_style_keys()
            return self.settings({})
        action = body.get("action")
        if action not in ("dictate", "ask", *HOTKEY_LABELS) \
                and not str(action).startswith("style:"):
            raise ApiError("record the Dictate or Ask hold, a Flow shortcut, or a style key")
        result = validate(body.get("combo"), owned=self._owned_bindings(),
                          allow_modifier_only=action in ("dictate", "ask"))
        if not result["accepted"]:
            return {**self.settings({}), "recorder": {"undo": None, **result}}
        previous = self._recorded_value(action)

        def apply() -> None:
            self._assign_recorded(action, result["binding"])

        self._call(apply)
        self._save()
        if not self._refresh_hold(action):
            self._call(lambda: self._assign_recorded(action, previous))
            self._save()
            raise ApiError("that hold could not start; the previous one is still active")
        token = secrets.token_urlsafe(18)
        if not hasattr(self.home, "recorder_undo"):
            self.home.recorder_undo = {}
        self.home.recorder_undo = {token: (action, previous)}
        self.home.recorder_undo_token = token
        self._refresh_style_keys()
        page = self.settings({})
        page["recorder"].update(result)
        return page

    def _recorded_value(self, action: str) -> str:
        if action == "dictate":
            return self.profile.chord
        if action == "ask":
            return self.profile.ask_chord
        if action in HOTKEY_LABELS:
            return getattr(self.profile, "hotkeys", {}).get(action, "")
        return getattr(self.profile, "style_shortcuts", {}).get(action.split(":", 1)[1], "")

    def _assign_recorded(self, action: str, combo: str) -> None:
        if action == "dictate":
            self.profile.chord = combo
        elif action == "ask":
            self.profile.ask_chord = combo
        elif action in HOTKEY_LABELS:
            table = dict(self.profile.hotkeys)
            if combo:
                table[action] = combo
            else:
                table.pop(action, None)
            self.profile.hotkeys = table
        else:
            key = action.split(":", 1)[1]
            if key not in self.profile.style_keys():
                raise ApiError("that is not one of your styles")
            table = dict(self.profile.style_shortcuts)
            if combo:
                table[key] = combo
            else:
                table.pop(key, None)
            self.profile.style_shortcuts = table

    def settings_build(self, body: dict) -> dict:
        self.model_build(body)
        return self.settings({})

    def report_preview(self, _body: dict) -> dict:
        from .report import build

        return {"text": build(self.home, self._mac_access()), "previewed": True}

    def set_this_mac(self, body: dict) -> dict:
        profile = self._need_profile()
        ignored = body.get("ignored_apps", getattr(profile, "ignored_apps", []))
        if not isinstance(ignored, list) or len(ignored) > 64 \
                or any(not isinstance(app, str) or not app.strip() or len(app) > 80
                       or "/" in app or "\\" in app for app in ignored):
            raise ApiError("name the apps Flow ignores, one at a time")

        def apply() -> None:
            if "sounds" in body:
                profile.sounds = bool(body["sounds"])
            if "pause_media" in body:
                profile.pause_media = bool(body["pause_media"])
            profile.ignored_apps = list(dict.fromkeys(app.strip().lower() for app in ignored))

        self._call(apply)
        self._save()
        return self.settings({})

    def set_mic_order(self, body: dict) -> dict:
        names = body.get("names")
        if not isinstance(names, list) or len(names) > 32 \
                or any(not isinstance(name, str) or not name.strip() for name in names) \
                or len(set(names)) != len(names):
            raise ApiError("order the microphones by name, without duplicates")
        profile = self._need_profile()
        self._call(lambda: setattr(profile, "mic_order", list(names)))
        self._save()
        return self.settings({})

    def _languages(self) -> dict:
        selected = list(getattr(self.profile, "languages", languages.CODES)) \
            if self.profile is not None else list(languages.CODES)
        return {
            "choices": [{"code": code, "name": name, "selected": code in selected}
                        for code, name in languages.CHOICES],
            "selected": selected,
            "narrows_detection": languages.NARROWS_DETECTION,
            "note": languages.NARROWING_NOTE,
            "unsupported": languages.UNSUPPORTED_NOTE,
        }

    def set_languages(self, body: dict) -> dict:
        selected = body.get("selected")
        if not isinstance(selected, list) or not selected \
                or any(code not in languages.CODES for code in selected) \
                or len(set(selected)) != len(selected):
            raise ApiError("choose one or more of the 25 languages")
        profile = self._need_profile()
        self._call(lambda: setattr(profile, "languages",
                                   [code for code in languages.CODES if code in selected]))
        self._save()
        return self.settings({})

    def set_theme(self, body: dict) -> dict:
        theme = body.get("theme")
        if theme not in ("light", "dark", "system"):
            raise ApiError("the theme is light, dark or system")
        profile = self._need_profile()
        self._call(lambda: setattr(profile, "theme", theme))
        self._save()
        return self.settings({})

    def set_mic(self, body: dict) -> dict:
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise ApiError("a microphone is named by its name")
        if not self._call(lambda: self.session.set_microphone(name or None)):
            raise ApiError("the microphone did not change - the note on the pill says why")
        return self.settings({})

    def set_gesture(self, body: dict) -> dict:
        gesture = body.get("gesture")
        if gesture not in ("hold", "toggle"):
            raise ApiError("the gesture is hold or toggle")
        chord = getattr(self.home.hotkeys, "chord", None) if self.home.hotkeys else None
        profile = self._need_profile()

        def apply() -> None:
            # The same one-line change `ui.Pill._gesture_menu` makes: the hook reads the
            # attribute on every key event, so assigning it is the whole switch.
            if chord is not None:
                chord.gesture = gesture
            profile.gesture = gesture

        self._call(apply)
        self._save()
        return self.settings({})

    def set_hotkey(self, body: dict) -> dict:
        action = body.get("action")
        combo = body.get("combo", "")
        if action not in HOTKEY_LABELS:
            raise ApiError("there is no shortcut by that name")
        if not isinstance(combo, str):
            raise ApiError("a shortcut is written like ctrl+alt+space")
        combo = combo.strip().lower()
        profile = self._need_profile()
        if combo:
            parse = _hotkey_module("parse")
            if parse is not None:
                binding, why = parse(combo)
                if binding is None:
                    raise ApiError(f"{combo}: {why}")

        def apply() -> None:
            table = dict(profile.hotkeys)
            if combo:
                table[action] = combo
            else:
                table.pop(action, None)
            profile.hotkeys = table

        self._call(apply)
        self._save()
        return self.settings({})

    def set_chord(self, body: dict) -> dict:
        keys = body.get("keys", "")
        if not isinstance(keys, str):
            raise ApiError(f"the chord is written like {CHORD_EXAMPLE}")
        keys = keys.strip().lower()
        profile = self._need_profile()
        if keys:
            parse_chord = _hotkey_module("parse_chord")
            if parse_chord is not None:
                mods, why = parse_chord(keys)
                if mods is None:
                    raise ApiError(f"{keys}: {why}")
                ask, _why = parse_chord(getattr(profile, "ask_chord", "") or "")
                if ask is not None and ask == mods:
                    raise ApiError(f"{keys}: those are the Ask keys - one press would "
                                   "start both")

        def apply() -> None:
            profile.chord = keys

        self._call(apply)
        self._save()
        return self.settings({})

    def set_ask_chord(self, body: dict) -> dict:
        """Ask's keys, as `set_chord` sets the talk keys: judged by `parse_chord`, empty
        for off, applied at the next start. The talk keys' own shape is refused — one
        press would start both holds."""
        keys = body.get("keys", "")
        if not isinstance(keys, str):
            raise ApiError(f"the Ask keys are written like {ASK_CHORD_EXAMPLE}")
        keys = keys.strip().lower()
        profile = self._need_profile()
        if keys:
            parse_chord = _hotkey_module("parse_chord")
            if parse_chord is not None:
                mods, why = parse_chord(keys)
                if mods is None:
                    raise ApiError(f"{keys}: {why}")
                talk, _why = parse_chord(getattr(profile, "chord", "") or "")
                if talk is not None and talk == mods:
                    raise ApiError(f"{keys}: those are the talk keys - one press would "
                                   "start both")

        def apply() -> None:
            profile.ask_chord = keys

        self._call(apply)
        self._save()
        return self.settings({})

    def set_send(self, body: dict) -> dict:
        word = body.get("word")
        profile = self._need_profile()
        # The presets only, as the menu offers: each passed the 0-of-580 corpus gate that
        # "boom" did (`edits.SEND_WORD_PRESETS`), and a word typed into a box cannot be
        # measured before it is live. A word already set by hand is kept, not refused.
        if word not in SEND_WORD_PRESETS and word != profile.send_word:
            raise ApiError("choose one of the listed words - each was tested so it does not "
                           "fire by accident")

        def apply() -> None:
            profile.send_word = word
            profile.send_enter_word = enter_word(word)

        self._call(apply)
        self._save()
        return self.settings({})

    def set_workspace(self, body: dict) -> dict:
        path = body.get("path")
        if path is not None and not isinstance(path, str):
            raise ApiError("a workspace is a folder path")
        if path and not Path(path).is_dir():
            raise ApiError(f"{path} is not a folder on {HERE}")
        self._switch_workspace(path or None)
        return self.settings({})

    def add_workspace(self, body: dict) -> dict:
        path = body.get("path")
        if path in (None, ""):
            path = pick_folder()
            if not path:
                return self.settings({})
        if not isinstance(path, str) or not Path(path).is_dir():
            raise ApiError(f"{path} is not a folder on {HERE}")
        self._switch_workspace(path)
        return self.settings({})

    def _switch_workspace(self, path: str | None) -> None:
        """Move Ask to `path`, or say that it stayed.

        `Session.set_workspace` answers False both for the folder it is already in, which
        is no refusal at all, and for a switch it refused — the folder has gone, or an
        answer is still in flight — with a note on the pill saying which. Only the second
        is an error here: the page must not report a change that the next question will
        not be grounded in.
        """
        from ..profile import path_key

        s = self.session

        def switch() -> bool:
            return bool(s.set_workspace(path)) or \
                path_key(getattr(s, "workspace", None)) == path_key(path)

        if not self._call(switch):
            raise ApiError("the workspace did not change - the note on the pill says why")

    def forget_workspace(self, body: dict) -> dict:
        path = body.get("path")
        profile = self._need_profile()
        from ..profile import path_key

        def apply() -> None:
            profile.workspaces = [w for w in profile.workspaces if path_key(w) != path_key(path)]

        self._call(apply)
        self._save()
        return self.settings({})

    def set_read_answers(self, body: dict) -> dict:
        """Whether Ask's answers are read aloud (decisions.md 2026-11-24). Off by
        default; the same switch as the Voice page's mute, remembered in the profile."""
        want = bool(body.get("on"))
        s = self.session
        if getattr(s, "speaker", None) is None:
            raise ApiError(f"spoken replies are not available on {HERE}")
        self._call(lambda: s.toggle_speech() if (not bool(s.muted)) != want else None)
        return self.settings({})

    def set_warm(self, body: dict) -> dict:
        profile = self._need_profile()
        want = bool(body.get("on"))

        def apply() -> None:
            profile.warm = want

        self._call(apply)
        self._save()
        return self.settings({})

    def set_check_update(self, body: dict) -> dict:
        """Turn the startup update check on or off, and save it.

        A separate handler from `set_warm` rather than another key on it, because the two
        are not the same kind of setting and the difference is the whole reason this one
        defaults off: `warm` decides whether this machine spends CPU, and `check` decides
        whether it opens a connection to somebody else's. Saving it is the moment the
        promise changes, so it goes through `_call` like any other write rather than
        being applied to the object behind the bridge's back.

        Takes effect on the next launch, and says so in the page text rather than here:
        the thread is started in `__main__` before this page can exist, so nothing this
        handler does can reach the check that already ran or not run.
        """
        profile = self._need_profile()
        want = bool(body.get("on"))

        def apply() -> None:
            profile.check_update = want

        self._call(apply)
        self._save()
        return self.settings({})

    def set_flows(self, body: dict) -> dict:
        """Turn the earlier panel flow on or off, now: the pill on screen is told as
        well as the profile, so the next hold is already the flow that was chosen."""
        profile = self._need_profile()
        panel = body.get("panel")
        if not isinstance(panel, bool):
            raise ApiError("say true or false")
        surface = self.home.surface
        session = self.session

        def apply() -> None:
            profile.panel_flows = panel
            # Only a surface that has the flow is told. The shipped surface has no
            # such attribute and keeps its own.
            if surface is not None and hasattr(type(surface), "panel_flows"):
                surface.panel_flows = panel
                session.refine_says_more = panel
                session.refine_lands = not panel

        self._call(apply)
        self._save()
        return self.settings({})

    def set_app(self, body: dict) -> dict:
        """One program's two settings: the kind Refine writes there, and an extra
        instruction for it. Each is changed only when the request names it, so the
        page's kind picker cannot wipe an instruction and the reverse.

        An instruction that is absent keeps its old meaning - remove the entry - only
        when no kind is named either, which is the request every caller made before
        kinds existed.
        """
        profile = self._need_profile()
        exe = str(body.get("exe") or "").strip().lower()
        text = body.get("instruction")
        kind = body.get("kind")
        if not exe.endswith(".exe") or len(exe) > 80 or "\\" in exe or "/" in exe:
            raise ApiError("name the program as its file is called, like code.exe")
        if text is not None and (not isinstance(text, str) or len(text) > 400):
            raise ApiError("keep the instruction to a sentence or two")
        if kind is not None and kind not in ("", kinds.AUTO) and not kinds.valid(kind):
            raise ApiError("that is not one of your styles")

        def apply() -> None:
            if text is not None or kind is None:
                table = dict(profile.apps)
                if text and text.strip():
                    table[exe] = text.strip()
                else:
                    table.pop(exe, None)
                profile.apps = table
            if kind is not None:
                chosen = dict(getattr(profile, "kinds", {}) or {})
                if kinds.valid(kind):
                    chosen[exe] = kind
                else:
                    # "" and "auto" both mean: let Flow work it out from the window.
                    chosen.pop(exe, None)
                profile.kinds = chosen

        self._call(apply)
        self._save()
        return self.settings({})

    def _styles_changed(self) -> None:
        """A style was added, renamed or deleted: every caller of `kinds` sees it now."""
        kinds.register(getattr(self.profile, "styles", None))

    def set_style(self, body: dict) -> dict:
        """Change one style (decisions.md 2026-11-24): its instructions, a built-in back
        to the original, one of yours renamed, or one of yours deleted.

        A deleted style that was selected, or chosen for a program, falls back to Prompt
        there, as `kinds.resolve` would read it anyway - said by the page, not guessed.
        """
        profile = self._need_profile()
        key = body.get("key")
        text, name = body.get("instructions"), body.get("name")
        if key not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if text is not None and (not isinstance(text, str) or not text.strip()
                                 or len(text) > STYLE_MAX):
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        builtin = key in kinds.ORDER
        if name is not None:
            if builtin:
                raise ApiError("a built-in style keeps its name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > kinds.NAME_MAX:
                raise ApiError(f"give it a name of at most {kinds.NAME_MAX} characters")
        if body.get("delete") and builtin:
            raise ApiError("a built-in style cannot be deleted - put it back to the original")

        def apply() -> None:
            if body.get("delete"):
                profile.styles = [e for e in profile.styles if e["key"] != key]
                profile.kinds = {exe: k for exe, k in profile.kinds.items() if k != key}
                profile.style_used.pop(key, None)
                if profile.refine_kind == key:
                    profile.refine_kind = kinds.PROMPT
                return
            if builtin:
                edits = dict(profile.style_edits)
                if body.get("reset"):
                    edits.pop(key, None)
                elif text is not None:
                    edits[key] = text.strip()
                profile.style_edits = edits
                return
            for entry in profile.styles:
                if entry["key"] == key:
                    if text is not None:
                        entry["instructions"] = text.strip()
                    if name is not None:
                        entry["name"] = " ".join(name.split())

        self._call(apply)
        self._styles_changed()
        self._save()
        return self.settings({})

    def new_style(self, body: dict) -> dict:
        """A style of your own: a name you can pick it by, and instructions."""
        profile = self._need_profile()
        name, text = body.get("name"), body.get("instructions")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > kinds.NAME_MAX:
            raise ApiError(f"give it a name of at most {kinds.NAME_MAX} characters")
        if not isinstance(text, str) or not text.strip() or len(text) > STYLE_MAX:
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        if len(profile.styles) >= STYLES_MAX:
            raise ApiError(f"that is {STYLES_MAX} styles already - delete one first")
        clean = " ".join(name.split())
        if any(e["name"].lower() == clean.lower() for e in profile.styles) or any(
                kinds.KINDS[k].label.lower() == clean.lower() for k in kinds.ORDER):
            raise ApiError("there is a style with that name already")
        base = key = kinds.custom_key(clean)
        n = 2
        while key in profile.style_keys():
            key = f"{base}-{n}"
            n += 1

        def apply() -> None:
            profile.styles = [*profile.styles,
                              {"key": key, "name": clean, "instructions": text.strip()}]

        self._call(apply)
        self._styles_changed()
        self._save()
        return self.settings({})

    def set_lens(self, body: dict) -> dict:
        """Select a lens, change its instructions, put a built-in back, or rename or
        delete one of yours (decisions.md 2026-11-24). No lens has nothing to change."""
        profile = self._need_profile()
        key = body.get("key")
        text, name = body.get("instructions"), body.get("name")
        if key not in profile.lens_keys():
            raise ApiError("that is not one of your lenses")
        builtin = key in lenses.BUILT_IN
        if key == lenses.NONE and (text is not None or body.get("reset") or name is not None
                                   or body.get("delete")):
            raise ApiError("No lens is the plain answer - there is nothing to change")
        if text is not None and (not isinstance(text, str) or not text.strip()
                                 or len(text) > lenses.TEXT_MAX):
            raise ApiError(f"a lens needs instructions, at most {lenses.TEXT_MAX} characters")
        if name is not None:
            if builtin:
                raise ApiError("a built-in lens keeps its name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > lenses.NAME_MAX:
                raise ApiError(f"give it a name of at most {lenses.NAME_MAX} characters")
        if body.get("delete") and builtin:
            raise ApiError("a built-in lens cannot be deleted - put it back to the original")

        def apply() -> None:
            if body.get("select"):
                profile.lens = key
            if body.get("delete"):
                profile.lenses = [e for e in profile.lenses if e["key"] != key]
                profile.lens_used.pop(key, None)
                if profile.lens == key:
                    profile.lens = lenses.NONE
                return
            if builtin:
                edits = dict(profile.lens_edits)
                if body.get("reset"):
                    edits.pop(key, None)
                elif text is not None:
                    edits[key] = text.strip()
                profile.lens_edits = edits
                return
            for entry in profile.lenses:
                if entry["key"] == key:
                    if text is not None:
                        entry["instructions"] = text.strip()
                    if name is not None:
                        entry["name"] = " ".join(name.split())

        self._call(apply)
        self._save()
        return self.settings({})

    def new_lens(self, body: dict) -> dict:
        """A lens of your own: a name and how to look at a question."""
        profile = self._need_profile()
        name, text = body.get("name"), body.get("instructions")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > lenses.NAME_MAX:
            raise ApiError(f"give it a name of at most {lenses.NAME_MAX} characters")
        if not isinstance(text, str) or not text.strip() or len(text) > lenses.TEXT_MAX:
            raise ApiError(f"a lens needs instructions, at most {lenses.TEXT_MAX} characters")
        if len(profile.lenses) >= STYLES_MAX:
            raise ApiError(f"that is {STYLES_MAX} lenses already - delete one first")
        clean = " ".join(name.split())
        taken = [profile.lens_label(k).lower() for k in profile.lens_keys()]
        if clean.lower() in taken:
            raise ApiError("there is a lens with that name already")
        base = key = lenses.custom_key(clean)
        n = 2
        while key in profile.lens_keys():
            key = f"{base}-{n}"
            n += 1

        def apply() -> None:
            profile.lenses = [*profile.lenses,
                              {"key": key, "name": clean, "instructions": text.strip()}]

        self._call(apply)
        self._save()
        return self.settings({})

    def set_writing(self, body: dict) -> dict:
        """What Refine writes when no program's own entry decides it, and the name an
        email is signed with."""
        profile = self._need_profile()
        default, name = body.get("default"), body.get("name")
        if default is not None and default not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if name is not None and (not isinstance(name, str) or len(name.strip()) > NAME_MAX):
            raise ApiError(f"keep the name under {NAME_MAX} characters")

        def apply() -> None:
            if default is not None:
                profile.refine_kind = default
            if name is not None:
                profile.name = " ".join(name.split())

        self._call(apply)
        self._save()
        return self.settings({})

    def update(self, _body: dict) -> dict:
        line, ran = check_update()
        return {"line": line, "ran": ran}

    def open_flow_window(self, body: dict) -> dict:
        tab = body.get("tab")
        item = body.get("item", "")
        if tab not in ("notes", "conversations") or not isinstance(item, str):
            raise ApiError("choose Notes or Conversations")
        window = getattr(self.home, "flow_window", None)
        if window is None:
            raise ApiError("the Flow window is not available in this session")
        self._call(lambda: window.open(tab, item))
        return {"ok": True}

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
