"""What Flow learns about one person, on their machine and nowhere else (P8, R9).

Three things are learned, and each exists because a fixed constant was measured to be
wrong for somebody:

  **The room.** The speech gate ships with a starting noise floor of −55 dB and a
  −70 dB lower bound. The first live-microphone run met a quiet room with a good USB
  mic at **−96.7 dB**, which the gate could not descend to, so it never opened at all.
  The bound is fixed now, but the deeper answer is not to guess a room: measure it once
  and remember it.

  **The voice.** `clean.LOW_CONFIDENCE` is one number for every speaker, and
  `avg_logprob` is not comparable between speakers. Measured across 200 accent clips,
  Spanish-accented English sits at a median of −0.62 against −0.27…−0.32 for the other
  four groups — so a threshold tuned on one voice quietly means something different for
  another. A per-user reading turns an absolute bar into a relative one.

  **The words.** Repeated edits become suggested Dictionary corrections.
  Only the corrections the user accepts change future dictation.

Everything is a plain JSON file under `~/.flow/`, readable and deletable by hand. It
never leaves the machine — R9 is not a policy here, it is that there is no code in this
module that could send anything anywhere.
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Sequence

from .clean import CLEANUP_LEVELS, DEFAULT_CLEANUP
from . import transforms, answer_styles, ask_choices, edits, kinds, perspectives
from .history import CHOICES as HISTORY_CHOICES
from .history import DAYS as HISTORY_DAYS
from .history import DAYS_DEFAULT as HISTORY_DAYS_DEFAULT
from .history import retry_sharing
from .languages import CODES as LANGUAGE_CODES
from . import agents
from .refine import EFFORT_DEFAULT, EFFORTS, MAX_TIMEOUT_SEC


# -- per-field validation ---------------------------------------------------
#
# The schema number was checked and the fields were not, so a file that is
# *syntactically* perfect and semantically nonsense — what a hand-edit or a half-written
# sync produces — took the app down inside `Profile()`, before the pill existed. Worse in
# the quiet cases: a string where a number belongs loads clean and detonates later, in
# gate arithmetic a long way from the cause.
#
# Each of these answers "is this usable as the thing it claims to be", never "can I coerce
# it into one". Coercion is how `"false"` became `True` and how `"C:/one"` became five
# one-character workspaces — both silent, both worse than the crash they avoided.


def _text(value, default=None):
    """A non-blank string, or `default`."""
    return value.strip() if isinstance(value, str) and value.strip() else default


def _keys(value, default=None):
    """A chord as written, the empty string included, or `default`.

    Not `_text`, which reads "" as absent: the empty string is how a chord is turned
    off, and reading it as absent put the shipped chord back on the next launch — and
    named a fault for a choice somebody made on purpose, from Flow Home's own box.
    """
    return value.strip() if isinstance(value, str) else default


def _number(value, default=None):
    """A finite real number, or `default`.

    Returned as stored rather than coerced to float, so a hand-written integer survives a
    load/save round trip unchanged — a validator that quietly rewrites the file it is
    protecting has not protected it.

    `bool` is excluded deliberately: it is a subclass of `int` in Python, so `True` would
    otherwise pass as the number 1 and calibrate a room to 1 dB. Non-finite is excluded
    because NaN and inf survive `json.loads` as genuine floats and then poison every
    comparison they reach — NaN is not equal to itself.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return value if math.isfinite(value) else default


def _flag(value, default: bool) -> bool:
    """A real boolean, or `default`. A string is a wrong type, not a truthy."""
    return value if isinstance(value, bool) else default


def _auto_train_last(value, default=None) -> dict:
    """Bounded summary of the last 7-day local auto-training run, or `{}`."""
    if not isinstance(value, dict):
        return {} if default is None else dict(default)
    out: dict = {}
    for num_key in ("at", "mined_until", "speech_sec"):
        raw_num = value.get(num_key)
        if not isinstance(raw_num, bool) and isinstance(raw_num, (int, float)) and math.isfinite(raw_num) and raw_num >= 0:
            out[num_key] = float(raw_num)
    for int_key in ("clips", "pairs_learned"):
        raw_int = value.get(int_key)
        if not isinstance(raw_int, bool) and isinstance(raw_int, int) and raw_int >= 0:
            out[int_key] = raw_int
    cal = value.get("calibration_updated")
    if isinstance(cal, bool):
        out["calibration_updated"] = cal
    low = value.get("low_confidence")
    if isinstance(low, list):
        out["low_confidence"] = [
            item.strip()[:40] for item in low[:8]
            if isinstance(item, str) and item.strip()
        ]
    summary = value.get("summary")
    if isinstance(summary, str) and summary.strip():
        out["summary"] = summary.strip()[:240]
    return out


def _count(value, default=0) -> int:
    """A running total: a whole number, never negative, or `default`.

    Separate from `_number` because a total is not a measurement. A float here would
    accumulate representation error over years of `+=` and then print a lifetime word
    count with a decimal point in it, and a *negative* one is not a smaller total, it is
    a corrupt file — the only arithmetic that could produce one is a hand edit.

    `bool` is excluded for the same reason `_number` excludes it: `True` is an `int` in
    Python, and a profile whose word count had been overwritten with `true` would
    otherwise report one word dictated ever.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return default
    return value


def _text_list(value, cap: int) -> list[str]:
    """Non-blank strings from a list, bounded. Anything else is an empty list.

    The `isinstance` check is the whole fix for the workspaces case: iterating a *string*
    yields its characters, so `"C:/one"` filled the recents menu with `C`, `:`, `/`, `o`,
    `n` and raised nothing at all.
    """
    if not isinstance(value, list):
        return []
    return [t for t in (_text(v) for v in value) if t][:cap]


def _trusted_workspaces(value, _default=None) -> list[str]:
    """Validated canonical absolute paths for locally trusted workspaces."""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        raw = _text(item)
        if not raw or "\x00" in raw or not os.path.isabs(raw):
            continue
        real = os.path.realpath(raw)
        key = path_key(real)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(real)
        if len(out) >= MAX_WORKSPACES:
            break
    return out


def _pair(value) -> list[int] | None:
    """A pair of whole numbers, or None. Never raises, for anything.

    The shape only — whether the point is *on a screen* is `ui._mic_spot`'s question and
    `Pill._placed`'s clamp, for the reason `panel` and `place` are judged there. What is
    settled here is what `save` may write, and the invariant behind that is the suite's:
    no shape of any field, however hand-edited, may raise on the way out. `inf` found
    this — a float is not iterable and `list()` on one is a `TypeError` thrown while
    writing somebody's profile.
    """
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    a, b = value
    if (isinstance(a, bool) or isinstance(b, bool)
            or not isinstance(a, (int, float)) or not isinstance(b, (int, float))
            or not (math.isfinite(a) and math.isfinite(b))):
        return None
    return [int(a), int(b)]


def _text_set(value) -> set[str]:
    if not isinstance(value, (list, tuple, set)):
        return set()
    return {t for t in (_text(v) for v in value) if t}


def _hotkeys(value) -> dict:
    """The hotkey overrides as written: a table, or nothing.

    The one validator here that stops at the shape and does not read the contents, and
    the reason is a line this file cannot cross. Which names are actions and which
    strings are combos is `flow/hotkey.py`'s knowledge — and `flow/hotkey.py` calls
    `ctypes.WinDLL("user32")` at import, so it cannot be imported on a Mac, while this
    module is loaded on every launch including Lite's. Answering "is this usable" here
    would mean a second copy of the key table living on this side of that line, and two
    tables of key names that could disagree is exactly the drift the validators above
    exist to prevent.

    So the entries are carried through untouched — including a value that is not a
    string, which registration refuses by name rather than this dropping it silently.
    That also leaves a typo'd action where its author can see it: Flow declines to use
    the entry and says so, and the file still says what they meant to say, which is the
    same bargain `lexicon.txt` strikes with every line it never reformats.
    """
    return dict(value) if isinstance(value, dict) else {}


def _apps(value) -> dict:
    """The per-app instructions as written: a table, or nothing.

    Shape only, exactly like `_hotkeys`, and the line it stops at is the same one. What
    counts as an application name is `flow/inject.py`'s knowledge — it is whatever
    `Target.process` reports — and that module binds `user32` at import, so it cannot be
    read on a Mac while this one is loaded on every launch including Lite's.

    But the second half of `_hotkeys`' argument does not apply here, and the difference
    is worth being clear about: an action name has five right answers and a typo is
    knowable, whereas an executable name has as many right answers as there are programs
    on the machine. There is no table to check against and no such thing as a name Flow
    can prove wrong — an entry for an app that is not installed is not a mistake, it is
    somebody who has not opened it yet. So nothing here refuses an entry by name the way
    registration does, and a key that never matches simply never fires.

    Values are carried through untouched, including ones that are not strings. The
    instruction is judged where it is used, which is the only place that knows whether it
    has anything to say.
    """
    return dict(value) if isinstance(value, dict) else {}


def _styles(value) -> list[dict]:
    return _own(value, kinds.CUSTOM_PREFIX, kinds.NAME_MAX)


def _own(value, prefix: str, name_max: int) -> list[dict]:
    """The user's own styles: well-formed entries only, at most `STYLES_MAX`, no repeats.

    An entry needs a key under `kinds.CUSTOM_PREFIX`, a name and instructions, all text.
    Anything else is passed over rather than refused as a whole, so one bad hand-edit
    costs that style and not the others."""
    out: list[dict] = []
    seen: set[str] = set()
    for entry in value if isinstance(value, list) else []:
        if not isinstance(entry, dict):
            continue
        key, name, text = entry.get("key"), entry.get("name"), entry.get("instructions")
        if not (isinstance(key, str) and key.startswith(prefix)
                and isinstance(name, str) and name.strip()
                and isinstance(text, str) and text.strip()) or key in seen:
            continue
        seen.add(key)
        out.append({"key": key, "name": " ".join(name.split())[:name_max],
                    "instructions": text.strip()})
        if len(out) >= STYLES_MAX:
            break
    return out


def _style_edits(value) -> dict[str, str]:
    """Edited built-in styles: a built-in's key to non-empty text. Others are dropped."""
    return _edits(value, kinds.ORDER)


def _edits(value, built_in) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {k: v.strip() for k, v in value.items()
            if k in built_in and isinstance(v, str) and v.strip()}


def _style_used(value) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    return {k: float(v) for k, v in value.items()
            if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) and v > 0}


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            tmp = Path(handle.name)
            if os.name == "posix":
                os.fchmod(handle.fileno(), 0o600)
            handle.write(text)
        retry_sharing(lambda: tmp.replace(path))
    except BaseException:
        if tmp is not None:
            try:
                retry_sharing(lambda: tmp.unlink(missing_ok=True))
            except OSError:
                pass
        raise


def _counter(value) -> Counter:
    """`{phrase: positive count}`. Entries that are not that shape are dropped.

    Per-entry rather than per-field: one unparseable row in a learned-words file should
    not cost every other word the user has taught this profile.
    """
    if not isinstance(value, dict):
        return Counter()
    out: Counter[str] = Counter()
    for key, count in value.items():
        name = _text(key)
        if name is None or isinstance(count, bool) or not isinstance(count, int):
            continue
        if count > 0:
            out[name] = count
    return out

DEFAULT_PATH = Path.home() / ".flow" / "profile.json"

#: Bounded like everything else in this project (R8). A profile is a summary, not a log:
#: it must not grow with session length, so the confusion pairs are capped and the
#: least-seen are dropped first.
MAX_PAIRS = 64
MAX_MISROUTES = 32

#: A pair has to recur before it is trusted. One "change X to Y" is as likely to be the
#: user changing their mind as the model mishearing; twice is a pattern.
PROMOTE_AFTER = 2

SCHEMA = 1

#: How many workspaces the recents submenu may carry. The same budget that caps the
#: correction offers at three and the trigger presets at six: the menu is a native
#: modal loop with a measured stall, so nothing offered in it may grow with usage.
MAX_WORKSPACES = 5


#: The shipped modifier-only chord (see `flow/hotkey.py`, `Chord`).
#:
#: Canonical *here* rather than in `flow/hotkey.py`, and the direction is deliberate:
#: this module is imported on every launch including Lite and on a Mac, while
#: `flow.hotkey` binds `user32` at import and cannot be imported at all off Windows. A
#: default the profile could not read without Win32 would be a default Lite could not
#: write back, and a field that vanishes from the file on one platform is worse than one
#: nobody can edit. `flow.hotkey` owns what the string *means*; this owns what it is.
CHORD_DEFAULT = "ctrl+win"

#: Ask's own hold (decisions.md 2026-09-22, decision 4): ctrl+alt+win, the keys Wispr
#: Flow users already hold for its command mode. A second chord rather than a mode the
#: first one reads, so the hand picks the side and the pill's tint no longer has to be
#: read before a hold. Spelled here for `CHORD_DEFAULT`'s reason; judged in
#: `flow/hotkey.py`.
ASK_CHORD_DEFAULT = "ctrl+alt+win"

#: The shipped panel width, by name. Spelled here and not imported from `flow/ui.py`
#: for the reason `CHORD_DEFAULT` is not imported from `flow/hotkey.py`: this module is
#: loaded on every launch including Lite's, and a default it could not read without the
#: UI would be a default Lite could not write back. `ui.panel_width` maps the name to
#: pixels and treats an unknown one as this, so the two cannot disagree about anything
#: except the spelling of a word — which `tests/test_overlay.py` checks.
PANEL_DEFAULT = "regular"

#: Where the stack sits, by name — bottom-centre of the monitor under the pointer, or
#: the bottom-right corner Flow shipped. Spelled here rather than imported from
#: `flow/ui.py` for `PANEL_DEFAULT`'s reason, and judged there for the same one.
PLACE_DEFAULT = "bottom"

#: Which gesture the chord is: `"hold"` for push-to-talk, `"toggle"` for the original
#: press-and-release. Spelled here rather than imported from `flow/hotkey.py` for
#: `CHORD_DEFAULT`'s reason — that module binds user32 at import and cannot load on a
#: Mac, and this one is read on every launch including Lite's.
GESTURE_DEFAULT = "hold"

#: Which UI design launches: `"current"` is the pill and bubble Flow shipped,
#: `"compact"` is the wordless pill specced in `design/compact/`. Spelled here rather
#: than imported from either UI module for `PANEL_DEFAULT`'s reason: this module is read
#: on every launch including Lite's, where neither surface may be imported, and a
#: default the profile could not read would be one it could not write back.
#: `flow/__main__.py` maps the name to a class and treats an unknown one as this.
#:
#: **Compact since 2026-09-23** (decisions.md, "The first run"), step 4 of the plan in
#: docs/one-surface.md: the surface the owner uses, now with Flow Home behind it, is
#: what a new profile launches. A profile that already names a design keeps it — every
#: save writes the field, so nobody who has launched Flow before is moved — and the
#: Classic pill stays one choice away on Flow Home's Settings page for a release.
DESIGN_DEFAULT = "compact"
DESIGNS = ("current", "compact")
THEME_DEFAULT = "light"
THEMES = ("light", "dark", "system")

#: When Ask may carry a picture of your window (decisions.md 2026-12-04). "click": the
#: eye in the Ask panel, one question at a time - the default, because the user chooses
#: and Flow does not guess (2026-08-02). "always": every Ask hold pictures the window,
#: and the outline round it says so before a word is sent. "never": no eye at all.
SCREEN_DEFAULT = "click"
SCREEN_MODES = ("click", "always", "never")

#: The style selected when nobody has chosen one: Prompt, the product's first promise.
#: "auto" (read the window) was the default until 2026-11-24 and is no longer a value:
#: the user chooses and Flow does not guess (decisions.md), so a profile that says
#: "auto" reads as Prompt. `REFINE_KINDS` is the built-ins; the user's own styles are
#: valid too, and are checked against `styles` when the profile is read.
REFINE_KIND_DEFAULT = kinds.PROMPT
REFINE_FALLBACKS = ("notes", "direct", "clipboard")
REFINE_KINDS = kinds.ORDER

#: How many styles of their own somebody may keep. A picker, not a library.
STYLES_MAX = 24

ENGINES = ("parakeet",)
#: Which build of Parakeet: "auto" is the most accurate one that is on this PC (fp32, else
#: int8), and fp32 to be downloaded when neither is. Kept as a literal here so the profile
#: never imports the engine; `flow.parakeet.VARIANT_CHOICES` is the same list.
PARAKEET_MODELS = ("auto", "fp32", "int8", "gpu", "v2-int8", "v2-gpu", "koyal-hi-int8", "qwen3-0.6b")

#: How many model names the settings menu will remember. A ceiling rather than a
#: judgement: this list is only ever appended to, by hand, one name at a time, and a menu
#: is not a place for an unbounded list.
CLI_MODEL_CAP = 12


def path_key(path: str | None) -> str | None:
    """One identity for one folder, however it was spelled.

    `D:\\dev\\flow`, `D:/dev/flow` and a trailing slash are the same workspace, and on
    Windows so is a different casing — `normcase+normpath` is the OS's own answer.
    Identity only, never display: the stored spelling stays the user's. None passes
    through so "no workspace" compares like any other value.

    **A Mac folds case too, and `normcase` does not know it.** macOS's default volume
    (APFS, case-insensitive) opens `~/Dev/flow` and `~/dev/flow` as one folder, but
    `os.path.normcase` is the identity on every POSIX system, so the two spellings were
    two workspaces. Folded here on darwin. The cost is a case-*sensitive* APFS volume, an
    opt-in format, where two folders differing only in case would share one key.
    """
    if not path:
        return None
    key = os.path.normcase(os.path.normpath(path))
    if sys.platform == "darwin":
        key = key.casefold()
    return key


def resolve_workspace(flag: str | None, profile) -> tuple[str | None, str]:
    """(the project to ask from, what to say about it). Never raises, never refuses.

    Precedence matches `--voice`: an explicit flag is a decision, a stored value is a
    preference, and neither is the ordinary case. Returned with its own sentence because
    the whole bargain of this setting is that it is *said* — the owner accepted that a
    workspace goes stale silently when a project moves, on the condition that a wrong
    grounding is on screen rather than buried in JSON.

    A path that no longer exists is reported and dropped. A startup that refuses over a
    stale setting is worse than an ungrounded ask: the project moved, and Flow is not the
    thing that should stop working over it.
    """
    stored = getattr(profile, "workspace", None) if profile is not None else None
    chosen = (flag or stored or "").strip()
    if not chosen:
        return None, "workshop: not set - Ask runs without a project"
    if not Path(chosen).is_dir():
        return None, (f"workshop: {chosen} no longer exists - "
                      "Ask runs without a project")
    return chosen, f"workshop: {chosen}"


class Profile:
    """One person's measured settings and learned words.

    Every field is optional and every read has a fallback, because the first run has no
    profile and a corrupt file must degrade to defaults rather than to a stack trace.
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.floor_db: float | None = None
        self.speech_db: float | None = None
        self.confidence: float | None = None
        self.calibrated_at: float | None = None
        #: The microphone the numbers above were measured through. A calibration is a
        #: measurement of a room *via a device* — the room that broke the shipped gate
        #: read −96.7 dB on a good USB mic, and the same room through a laptop array
        #: reads nothing like it — so the floor, the margin and the confidence baseline
        #: all belong to one microphone. Kept so a swap can be pointed out, never so it
        #: can be refused. Additive: an older profile loads with None and is simply not
        #: compared against anything.
        self.calibrated_device: str | None = None
        #: P9: which voice reads the replies. A name, not an index — the engine's own
        #: identifier, so a voice added or removed between sessions cannot silently
        #: shift the choice onto a different one. No schema bump: every read here has a
        #: fallback, so an older profile loads with no voice and an older Flow ignores
        #: the key it does not know.
        self.voice: str | None = None
        #: Whether Ask's answers are read aloud. **Off unless somebody turns it on**
        #: (decisions.md 2026-11-24): an answer stays on its card, and speech that
        #: starts unasked in a meeting is the worst surprise Flow can give. It replaces
        #: `auto_ask`, which went the same day - it only ever ran while hands-free, and
        #: hands-free no longer asks. An old profile's `auto_ask` is ignored.
        self.read_answers: bool = False
        #: Whether the contextual developer vocabulary post-processor runs after
        #: decoding (`flow/dev_vocab.py`). Purely text- and confidence-driven (no
        #: window-title guessing), and `~/.flow/lexicon.txt` always takes precedence.
        #: Additive, schema stays 1.
        self.dev_vocab: bool = True
        #: Local Privacy Shield: block password managers / sensitive tabs and scrub secrets
        #: before Ask screen capture, Dictation history, or NOCA model requests.
        self.privacy_shield: bool = True
        self.privacy_shield_apps: list[str] = []
        #: Optional Speaker Voice ID gating for hands-free/continuous voice only.
        #: Manual push-to-talk always bypasses verification.
        self.voice_id_enabled: bool = False
        self.voice_id_threshold: float = 0.62
        #: Opt-in NOCA desktop-control third pill (Mac workspace). Zero API keys in
        #: Flow; the local controller bearer token lives only in ~/.flow/noca/creds/.
        self.noca_enabled: bool = False
        self.noca_auto_approve: bool = False
        self.noca_approval_mode: str = ""
        self.noca_execution_mode: str = "act"
        self.noca_talkback: bool = False
        self.noca_continuous: bool = False
        self.noca_debug_log: bool = False
        self.noca_endpoint: str = ""
        self.noca_model: str = ""
        #: Whether a launch asks GitHub whether there is a newer Flow. **Off unless
        #: somebody turns it on**, and that default is the point rather than a shrug:
        #: `flow/version.py` holds the only URL opener in the package so that
        #: `docs/architecture.md` § "What leaves the machine" can be an enumeration
        #: instead of a description of the common case. Making this on-by-default would
        #: turn every claim in that section into "unless you use it the way everyone
        #: does", which is worth less than no claim at all.
        #:
        #: Absence here means *nobody has decided*, and the safe reading of an undecided
        #: privacy setting is the one that sends nothing. So absent is False.
        self.check_update: bool = False
        #: R5/P7: the words that press Send, and Send-then-Enter. Additive, schema stays
        #: 1, and a blank reads as absent rather than as "off" — `""` would match nothing
        #: and disable the feature silently. **The defaults have to work out of the box**: the owner has said they
        #: will not hand-edit this file, so a feature needing an editor before first use
        #: is dead on arrival for its own requester.
        self.send_word: str = edits.SEND_WORD
        self.send_enter_word: str = edits.SEND_ENTER_WORD
        #: P9: the project a converse-mode question is asked *from*. `refine_cwd` has
        #: existed since converse mode did and was never given a value, so every
        #: question was asked from nowhere. Additive, schema stays 1.
        #:
        #: Its cost, argued once and accepted: a workspace set today goes stale silently
        #: when the project moves. The mitigation is visibility rather than cleverness —
        #: startup and the mode-switch note both name it, so a wrong grounding is on
        #: screen rather than in a file.
        self.workspace: str | None = None
        #: The workspaces this person has actually used, most recent first — the menu's
        #: recents list (item 36). Fed by every `--cwd` arrival and by every menu tap;
        #: there is deliberately no other way in, because a path that never resolved on
        #: this machine has no business being one tap from grounding a question.
        #: Additive, schema stays 1, bounded at MAX_WORKSPACES on save *and* load.
        self.workspaces: list[str] = []
        #: Workspaces explicitly trusted on this machine to run hooks, tools, or edits.
        #: Never synced or exported via `portable.py`.
        self.trusted_workspaces: list[str] = []
        #: Count edits so a single change never prompts a correction offer.
        self.pairs: Counter[str] = Counter()
        #: Utterances the router appended that the user then undid — the signature of a
        #: command read as dictation.
        self.misroutes: Counter[str] = Counter()
        #: Pairs the user has been offered and said no to. Kept so the menu does not ask
        #: again about a decision already made — the answer "no" is worth as much as the
        #: answer "yes" and is otherwise the only one Flow forgets. Additive, and schema
        #: stays 1: an older profile loads with an empty set, exactly as `voice` does.
        self.dismissed: set[str] = set()
        #: Whether the welcome card has been shown. First launch only (item 71): the
        #: arm gesture, one line to try, the trigger word by name, and the colour
        #: legend. Absent reads as **not welcomed**, like `converse_seen` and for the
        #: same reason — an upgrade is the first time the card has existed at all, and a
        #: person who has been using Flow for a week still has not been told what the
        #: colours mean. Additive, schema stays 1.
        self.welcomed: bool = False
        #: Whether converse mode has been entered before. One line is shown on the
        #: conversation card the first time it is, saying that a pause sends the question
        #: and naming the setting that stops it (decisions.md 2026-08-03, part 4).
        #:
        #: A field rather than a session flag, because the thing being remembered is that
        #: *this person* has been told — and the reopen bar on auto-ask's default is one
        #: stranger reporting a surprise send, which is a report that can only come from
        #: somebody who was never warned. Absent reads as **not seen**, so an existing
        #: profile gets the notice once rather than never: an upgrade is the first time
        #: this warning has existed at all. Additive, schema stays 1.
        self.converse_seen: bool = False
        self.split_hint_seen: bool = False
        #: How many words have reached the draft from speech on this machine, ever, and
        #: how many milliseconds of speech were behind them. The lifetime half of
        #: `flow --stats`; the today half is derived from the trace, which is the only
        #: file with a clock in it.
        #:
        #: Two integers rather than a per-day table, and that is the whole reason they can
        #: live here at all: this file is a *summary*, forbidden by R8 from growing with
        #: use, and a row per day is a log with a summary's name on it. The trace already
        #: answers "when", is already bounded, and already rotates — so each store is
        #: asked the one question its own bound leaves it able to answer.
        #:
        #: Milliseconds rather than seconds because they are added to per utterance, and
        #: rounding a two-and-a-half second utterance to whole seconds a hundred times a
        #: day is a drift with no upper bound. Additive, schema stays 1: an older profile
        #: loads with zeros, and `flow --stats` says "counting started when this version
        #: first ran" rather than showing somebody a lifetime of nothing.
        self.words_dictated: int = 0
        self.dictated_ms: int = 0
        #: `{action: combo}` — the five global shortcuts, rebound by hand. Absent for
        #: almost everybody, and that is the shape of the feature rather than a shortfall:
        #: the shipped combos work, and this exists for the person one of them collides
        #: with. A settings dialog for it stays refused, so the file somebody already owns
        #: is the surface.
        #:
        #: Only ever the *first* thing tried. Each action keeps its shipped fallbacks
        #: behind whatever is written here, because a chosen combo can be owned by another
        #: program exactly as `ctrl+alt+space` already was on the machine this was built
        #: on — and a rebind that could leave an action with no working combo at all would
        #: be a worse deal than not offering one.
        #:
        #: Additive, schema stays 1: an older profile loads with an empty table and an
        #: older Flow ignores a key it does not know.
        #:
        #: Annotated as the shape a *valid* file holds, and the one caller reads it as
        #: less than that: `_hotkeys` carries an entry whose value is not a string rather
        #: than dropping it, so that registration can refuse it by name.
        self.hotkeys: dict[str, str] = {}
        #: The modifier-only chord, as written. `hotkey.parse_chord` judges what it
        #: means, for the same reason `hotkeys` is judged there: this module is imported
        #: on every launch including Lite, and `flow.hotkey` binds `user32` at import.
        self.chord: str = CHORD_DEFAULT
        #: Ask's chord, as written — a hold that always asks, whatever the pill's mode.
        #: The empty string turns it off, as it does for `chord`.
        self.ask_chord: str = ASK_CHORD_DEFAULT
        #: exe name -> an extra instruction for rewrites made while that app is in front.
        self.apps: dict[str, str] = {}
        #: exe name -> the kind of writing Refine produces there (`flow/kinds.py`):
        #: prompt, email, message or tidy. Empty means Flow works it out from the
        #: window, which it does for the common mail, chat and AI programs; an entry is
        #: somebody saying what detection cannot know - "Notepad is where I draft mail".
        #: Carried as written, `apps`' bargain: what counts as a kind is judged by
        #: `kinds.resolve` where it is used, and an entry it does not recognise is passed
        #: over rather than obeyed.
        self.kinds: dict[str, str] = {}
        # An old explicit rewrite preference is not consent to send every hold.
        self.dictate_default = "clean"
        self.dictate_apps: dict[str, str] = {}
        #: The selected style (decisions.md 2026-11-24): what Refine writes when no
        #: program's own entry above decides it. It stays selected until changed, in
        #: Flow Home or the pill's menu.
        self.refine_kind: str = REFINE_KIND_DEFAULT
        self.cleanup_level = DEFAULT_CLEANUP
        self.refine_fallback = "notes"
        #: The user's own styles: [{"key": "my:...", "name": ..., "instructions": ...}].
        self.styles: list[dict] = []
        #: A built-in style's instructions as the user edited them, by key. Absent means
        #: the built-in as shipped, which is a measured brief; "Back to the original"
        #: removes the entry.
        self.style_edits: dict[str, str] = {}
        #: When each style was last used, seconds since the epoch, for the Styles page.
        self.style_used: dict[str, float] = {}
        self.transforms: dict[str, dict] = {}
        self.style_shortcuts: dict[str, str] = {}
        #: Ask remembers presentation and viewpoint independently.
        self.answer_style: str = answer_styles.NONE
        self.answer_styles: list[dict] = []
        self.answer_style_edits: dict[str, str] = {}
        self.answer_style_used: dict[str, float] = {}
        self.perspective: str = perspectives.NONE
        #: The user's own perspectives, a built-in's edited instructions, and when each was
        #: last used: the same three shapes as the styles above.
        self.perspectives: list[dict] = []
        self.perspective_edits: dict[str, str] = {}
        self.perspective_used: dict[str, float] = {}
        #: What an email Refine writes is signed with, or "" for a sign-off line and no
        #: name. Asked for rather than read from the OS account or from git: a display
        #: name there is often not what somebody signs mail with, and a name Flow guessed
        #: would go out under an email they dictated.
        self.name: str = ""
        #: Whether Refine and Ask raise a panel above the pill while you talk - the flow
        #: before 2026-11-22. Off by default: the result of a Refine lands where you
        #: were typing and an answer shows on a card that needs nothing from you. Kept
        #: as a way back while the new flow is proved at the owner's desk, and named
        #: for what it turns on so that "off" is the plain state.
        self.panel_flows: bool = False
        #: Which of `ui.PANEL_WIDTHS` the draft panel is drawn at. A name and not a
        #: number: three widths that have each been drawn are worth more than an integer
        #: nobody has rendered at, and the meaning is judged in `flow/ui.py` for the same
        #: reason the hotkey table's is judged in `flow/hotkey.py` — this module is read
        #: on every launch and must not need the module that knows what it means.
        self.panel: str = PANEL_DEFAULT
        #: Where the panels open. `"bottom"` is the shipped placement now — bottom-centre
        #: of whichever monitor the pointer is on — and `"corner"` is the bottom-right
        #: Flow used to use, kept for anybody who wants it back rather than removed.
        self.place: str = PLACE_DEFAULT
        #: Whether the pill draws the mic view: the focused app's initial, the mic and
        #: the level bars, with no chips, marks or panel. A view rather than a mode —
        #: nothing in this package or in `flow/session.py` reads it, and `flow/ui.py`
        #: draws fewer of the events the session emits either way.
        self.mic: bool = False
        #: Where that view sits, as an (x, y), or None for wherever `place` would put
        #: it. Its own field and not a third `PLACES` name because the view anchors no
        #: panel: the two placements exist so a 400-580 px stack is guaranteed to fit,
        #: and a 128 px row fits anywhere. Judged in `flow/ui.py` (`_mic_spot`), which
        #: is also where it is re-clamped against the monitor it is opened on.
        self.mic_at: tuple[int, int] | None = None
        #: How the chord behaves. Both gestures ship because neither replaces the other:
        #: a hold is better for a sentence, a toggle is the only one that survives a
        #: paragraph or a pair of hands that cannot hold two keys down. Judged in
        #: `flow/hotkey.py`, which knows what the words mean.
        self.gesture: str = GESTURE_DEFAULT
        #: Which UI design to launch. A name and not a module path, for `panel`'s
        #: reason: this module is read on every launch and must not need the modules
        #: that know what the names draw. Read at launch to pick the first surface, and
        #: written by either surface's Design row — which switches the running surface
        #: in the same press (`switch_design`, 2026-09-04), so this is the preference
        #: the next launch starts from rather than the only way the switch happens.
        self.design: str = DESIGN_DEFAULT
        #: Home's appearance. The pill never reads this: it stays dark in every theme.
        self.theme: str = THEME_DEFAULT
        #: Which model to ask the agent CLI for, "" meaning whatever it defaults to, and
        #: how hard to let it think. Both apply to whichever CLI answers - `refine.tuned`
        #: drops either for a CLI not measured to accept it.
        self.agents = {}
        self.cli_model: str = ""
        self.cli_effort: str = EFFORT_DEFAULT
        #: Reach agent CLIs over the Agent Client Protocol, warm, before falling back to
        #: one process per call (decisions.md 2026-12-04, "Companions"). **Off until Ask
        #: streams its answers**: measured whole-answer times were no better than one
        #: process per call (claude 2.9-5.1 s against 3.3 s; codex 6.2-7.7 s against
        #: 4.9 s), and what ACP does buy - first words in 1.5-2.6 s, an instant stop,
        #: sessions - is only seen once the answer is shown as it arrives.
        self.acp: bool = False
        #: Where words land, per app (decisions.md 2026-12-04, "Companions"): the app's
        #: executable, lower case, to "draft" (they wait as a draft you talk to and then
        #: send) or "paste" (at once). An app not named pastes at once, as Flow always has.
        self.landing: dict[str, str] = {}
        #: When Ask may carry a picture of your window - see `SCREEN_MODES`.
        self.screen: str = SCREEN_DEFAULT
        #: Every model name that has been set, in the order they were first used. The
        #: settings menu has no text field to type one into and is not getting one, so
        #: this list *is* the menu: a name arrives once through `--cli-model` and is a
        #: click from then on.
        self.cli_models: tuple[str, ...] = ()
        #: The settings Flow Home gave a place (decisions.md 2026-09-22, "Flow Home"),
        #: each of which could until then only be set by a flag at every launch. All
        #: additive, schema stays 1, and every one reads absent as "what Flow did before
        #: this field existed", so an older profile launches exactly as it always did.
        #:
        self.engine: str = ""
        #: Auto resolves to English. Only a successful load sets speech_build.
        self.parakeet_model: str = "auto"
        self.speech_build: str = ""
        self.speech_cleanup_decided: bool = False
        #: The microphone, by *name* and never by index — see `Mic.device_name` for why
        #: an index stored across launches comes to mean a different device. None follows
        #: the system default, which is also what a name that is not connected falls back
        #: to, said out loud at launch.
        self.mic_device: str | None = None
        # Retained for portable settings. Recognition uses speech_build alone.
        self.languages: list[str] = list(LANGUAGE_CODES)
        self.mic_order: list[str] = []
        self.pill_shown: bool = True
        self.sounds: bool = False
        self.pause_media: bool = False
        self.ignored_apps: list[str] = []
        #: How long to wait for the agent CLI, in seconds, or None for the shipped
        #: `refine.TIMEOUT_SEC`. `--cli-timeout` wins over it.
        self.cli_timeout: float | None = None
        #: Whether the speech model loads at launch. `--no-warm` still turns it off for
        #: one launch; this is for the machine where paying the load at sign-in is wrong.
        self.warm: bool = True
        #: Whether Flow keeps what was dictated and asked (`flow/history.py`,
        #: decisions.md 2026-09-23, "History"): None until somebody chooses, then
        #: "keep" or "off". None keeps nothing, and nothing in Flow ever sets this but
        #: a person choosing it — which is why it is None rather than False: "never
        #: asked" and "said no" are different facts, and the History page asks only
        #: the first.
        self.history: str | None = None
        # Only the preference persists. Recordings expire after 7 days on disk.
        self.keep_audio_session = True
        self.auto_train: bool = True
        self.auto_train_last: dict = {}
        self.display_name = ""
        #: How long a kept entry lasts, in days: 7, 30 or 90.
        self.history_days: int = HISTORY_DAYS_DEFAULT
        #: Field names that were present in the file and unusable, so a caller can say so
        #: rather than leaving the user to notice their setting reverted. Empty on a first
        #: run and on any valid file.
        self.faults: list[str] = []
        self._io_lock = threading.RLock()
        self.loaded: bool = self.load()

    # -- persistence -------------------------------------------------------

    def begin_transfer(self, staged_dictionary: Path) -> None:
        """The dictionary rename commits a two-file transfer."""
        with self._io_lock:
            previous = self.path.read_text(encoding="utf8") if self.path.exists() else None
            payload = json.dumps([str(staged_dictionary.absolute()), previous], allow_nan=False)
            _atomic_write_text(self.path.with_suffix(".transfer"), payload)

    def finish_transfer(self) -> None:
        with self._io_lock:
            journal = self.path.with_suffix(".transfer")
            try:
                raw_journal = journal.read_text(encoding="utf8")
            except FileNotFoundError:
                return
            try:
                entry = json.loads(raw_journal)
                if not isinstance(entry, list) or len(entry) != 2:
                    raise ValueError("Invalid transfer journal")
                staged, previous = entry
                if not isinstance(staged, str) or (previous is not None and not isinstance(previous, str)):
                    raise TypeError("Invalid transfer journal types")
            except (ValueError, TypeError):
                quarantine = self.path.with_suffix(".transfer.bad")
                try:
                    retry_sharing(lambda: journal.replace(quarantine))
                except OSError:
                    try:
                        retry_sharing(lambda: journal.unlink(missing_ok=True))
                    except OSError:
                        pass
                return
            # Before the dictionary rename, restore only the known profile path.
            # Never write to a path from the journal.
            if Path(staged).exists():
                if previous is None:
                    retry_sharing(lambda: self.path.unlink(missing_ok=True))
                else:
                    _atomic_write_text(self.path, previous)
            retry_sharing(lambda: journal.unlink(missing_ok=True))

    def load(self) -> bool:
        with self._io_lock:
            self.loaded = False
            try:
                self.finish_transfer()
            except (OSError, ValueError, TypeError):
                pass
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
                return False
        # Per field, and per field is the whole design. A calibration is the expensive
        # thing in here and the one nobody can re-create by typing, so a nonsense
        # `send_word` must cost the send word and nothing else. `faults` names what
        # degraded, because a setting that silently reverts is indistinguishable from one
        # that never saved.
            self.faults = []

            def take(key, validate, default=None, stored=None):
                present = key in raw and raw[key] is not None
                value = validate(raw.get(key), default)
                if present and value != default:
                    return value
                # `stored` is the default as the *file* spells it, for a field whose Python
                # default JSON cannot hold: an empty set is written back as [], and
                # [] != set() read every saved profile as confessing a `dismissed` fault it
                # did not have — noise in a channel that exists to be believed.
                baseline = default if stored is None else stored
                if present and value == default and raw[key] != baseline:
                    self.faults.append(key)
                return value

            self.floor_db = take("floor_db", _number)
            self.speech_db = take("speech_db", _number)
            self.confidence = take("confidence", _number)
            self.calibrated_at = take("calibrated_at", _number)
            self.calibrated_device = take("calibrated_device", _text)
            # Absent is False: an undecided profile does not speak unasked.
            self.read_answers = take("read_answers", _flag, False)
            # Absent is False here, and that is the whole safety argument in one line: the
            # setting decides whether Flow opens a connection nobody asked it to open, so an
            # undecided profile has to read as "decided no". `_flag` means a file carrying
            # `"yes"` takes the default rather than being interpreted — `bool("false")` is
            # True, which is the trap that would otherwise turn a bad hand-edit into a
            # launch that phones home.
            self.check_update = take("check_update", _flag, False)
            # Absent means False: the default is "has not been told", so an upgrade shows
            # the notice once.
            self.converse_seen = take("converse_seen", _flag, False)
            self.split_hint_seen = take("split_hint_seen", _flag, False)
            self.welcomed = take("welcomed", _flag, False)
            self.voice = take("voice", _text)
            # Absent, null and blank all mean "use the shipped word", because none of them is
            # somebody choosing silence. A *wrong type* is different and is reported.
            self.send_word = take("send_word", _text, edits.SEND_WORD)
            self.send_enter_word = take("send_enter_word", _text, edits.enter_word(self.send_word))
            if (self.send_word in edits.SEND_WORD_PRESETS and
                    self.send_enter_word.casefold() == f"enter {self.send_word}"):
                self.send_enter_word = edits.enter_word(self.send_word)
            self.workspace = take("workspace", _text)
            # Bounded on load, not only on save: the cap is a menu-stall budget, and a
            # hand-grown file must not buy a longer menu than the flag can.
            self.workspaces = take(
                "workspaces", lambda v, _d: _text_list(v, MAX_WORKSPACES), []
            )
            self.trusted_workspaces = take("trusted_workspaces", _trusted_workspaces, [])
            # Zero is the default *and* a legitimate value, so `take`'s "present but degraded"
            # rule does the right thing here for free: a file carrying `0` reports no fault,
            # and one carrying `-3` or `"lots"` names the field so `--stats` can say the total
            # is unusable instead of printing a zero it made up.
            self.words_dictated = take("words_dictated", _count, 0)
            self.dictated_ms = take("dictated_ms", _count, 0)
            # A `hotkeys` that is not a table degrades to none and is named, like any other
            # wrong type. What is *in* the table is judged at registration, where the key
            # names live — see `_hotkeys`, and `hotkey.overridden` for what it says about
            # each entry it refuses.
            self.hotkeys = take("hotkeys", lambda v, _d: _hotkeys(v), {})
            # Absent means the shipped chord, and the empty string means "off" — somebody
            # who does not want a global keyboard hook needs a way to say so that is not
            # deleting the key, because the next save would write it straight back.
            self.chord = take("chord", _keys, CHORD_DEFAULT)
            # Absent is the shipped chord for a profile written before Ask had one: the keys
            # arrive with the release, and "" is still the way to say no.
            self.ask_chord = take("ask_chord", _keys, ASK_CHORD_DEFAULT)
            # Same bargain as `hotkeys`: a value that is not a table degrades to none and is
            # named, and what is *in* the table is judged where it is used.
            self.apps = take("apps", lambda v, _d: _apps(v), {})
            # The same table shape and the same bargain. `refine_kind` is judged here
            # because, unlike a program's name, it has exactly five right answers.
            self.kinds = take("kinds", lambda v, _d: _apps(v), {})
            self.styles = take("styles", lambda v, _d: _styles(v), [])
            self.style_edits = take("style_edits", lambda v, _d: _style_edits(v), {})
            self.style_used = take("style_used", lambda v, _d: _style_used(v), {})
            allowed = (*kinds.LOCAL_STYLES, *self.style_keys())
            default = take("dictate_default", _text, "clean")
            if default not in allowed:
                self.faults.append("dictate_default")
                default = "clean"
            self.dictate_default = default
            self.dictate_apps = {app.lower(): key for app, key in
                                 take("dictate_apps", lambda v, _d: _apps(v), {}).items()
                                 if isinstance(app, str) and key in allowed}
            self.transforms = take("transforms", lambda v, _d: transforms.saved(v), {})
            self.style_shortcuts = take("style_shortcuts", lambda v, _d: _apps(v), {})
            self.cleanup_level = take("cleanup_level", lambda value, fallback:
                                      value if value in CLEANUP_LEVELS else fallback, DEFAULT_CLEANUP)
            route = take("refine_fallback", _text, "notes")
            if route not in REFINE_FALLBACKS:
                self.faults.append("refine_fallback")
                route = "notes"
            self.refine_fallback = route
            self.refine_kind = take("refine_kind", _text, REFINE_KIND_DEFAULT)
            if self.refine_kind not in self.style_keys():
                self.faults.append("refine_kind")
                self.refine_kind = REFINE_KIND_DEFAULT
            # Read older profiles once. New fields win and only the new names are saved.
            for old, new in (("lens", "perspective"), ("lenses", "perspectives"),
                             ("lens_edits", "perspective_edits"), ("lens_used", "perspective_used")):
                if old in raw and new not in raw:
                    raw[new] = raw[old]
            self.answer_styles = take("answer_styles", lambda v, _d: _own(v, ask_choices.CUSTOM_PREFIX,
                                                             ask_choices.NAME_MAX), [])
            self.answer_style_edits = take("answer_style_edits", lambda v, _d: _edits(
                v, tuple(k for k in answer_styles.ORDER if k != answer_styles.NONE)), {})
            self.answer_style_used = take("answer_style_used", lambda v, _d: _style_used(v), {})
            self.answer_style = take("answer_style", _text, answer_styles.NONE)
            if self.answer_style not in self.answer_style_keys():
                self.faults.append("answer_style")
                self.answer_style = answer_styles.NONE
            self.perspectives = take("perspectives", lambda v, _d: _own(v, ask_choices.CUSTOM_PREFIX,
                                                             ask_choices.NAME_MAX), [])
            self.perspective_edits = take("perspective_edits", lambda v, _d: _edits(
                v, tuple(k for k in perspectives.ORDER if k != perspectives.NONE)), {})
            self.perspective_used = take("perspective_used", lambda v, _d: _style_used(v), {})
            self.perspective = take("perspective", _text, perspectives.NONE)
            if self.perspective not in self.perspective_keys():
                self.faults.append("perspective")
                self.perspective = perspectives.NONE
            self.name = take("name", _text, "")
            self.panel_flows = take("panel_flows", _flag, False)
            self.panel = take("panel", _text, PANEL_DEFAULT)
            self.place = take("place", _text, PLACE_DEFAULT)
            self.mic = take("mic", _flag, False)
            self.mic_at = take("mic_at", lambda v, _d: _pair(v), None)
            self.gesture = take("gesture", _text, GESTURE_DEFAULT)
            self.design = take("design", _text, DESIGN_DEFAULT)
            if self.design not in DESIGNS:
                self.faults.append("design")
                self.design = DESIGN_DEFAULT
            self.theme = take("theme", _text, THEME_DEFAULT)
            if self.theme not in THEMES:
                self.faults.append("theme")
                self.theme = THEME_DEFAULT
            self.agents = take("agents", agents.clean, {})
            self.cli_model = take("cli_model", _text, "")
            if not agents.valid_model(self.cli_model):
                self.faults.append("cli_model")
                self.cli_model = ""
            self.cli_effort = take("cli_effort", _text, EFFORT_DEFAULT)
            self.acp = take("acp", _flag, False)
            landing = take("landing", lambda v, _d=None: v if isinstance(v, dict) else {}, {})
            self.landing = {k.lower(): v for k, v in landing.items()
                            if isinstance(k, str) and v in ("draft", "paste")}
            if self.cli_effort not in EFFORTS:
                self.faults.append("cli_effort")
                self.cli_effort = EFFORT_DEFAULT
            self.screen = take("screen", _text, SCREEN_DEFAULT)
            if self.screen not in SCREEN_MODES:
                self.faults.append("screen")
                self.screen = SCREEN_DEFAULT
            raw_cli_models = take("cli_models", lambda v, _d=None: _text_list(v, CLI_MODEL_CAP), [])
            valid_cli_models = tuple(m for m in raw_cli_models if agents.valid_model(m))
            if len(valid_cli_models) != len(raw_cli_models):
                self.faults.append("cli_models")
            self.cli_models = valid_cli_models
            self.engine = take("engine", _text, "")
            if self.engine and self.engine not in ENGINES:
                self.faults.append("engine")
                self.engine = ""
            self.speech_build = take("speech_build", _text, "")
            self.speech_cleanup_decided = take("speech_cleanup_decided", _flag, False)
            self.parakeet_model = take("parakeet_model", _text, "auto")
            if self.parakeet_model not in PARAKEET_MODELS:
                self.faults.append("parakeet_model")
                self.parakeet_model = "auto"
            self.mic_device = take("mic_device", _text)
            selected = take("languages", lambda v, _d: _text_list(v, len(LANGUAGE_CODES)),
                            list(LANGUAGE_CODES))
            self.languages = ([code for code in LANGUAGE_CODES if code in selected]
                              if selected else list(LANGUAGE_CODES))
            self.mic_order = take("mic_order", lambda v, _d: _text_list(v, 32), [])
            self.pill_shown = take("pill_shown", _flag, True)
            self.sounds = take("sounds", _flag, False)
            self.pause_media = take("pause_media", _flag, False)
            self.ignored_apps = take("ignored_apps", lambda v, _d: _text_list(v, 64), [])
            # A wait is a positive number of seconds no longer than the flag would accept;
            # anything else degrades to the shipped wait and is named, like any wrong type.
            timeout = take("cli_timeout", _number)
            if timeout is not None and not 0 < timeout <= MAX_TIMEOUT_SEC:
                self.faults.append("cli_timeout")
                timeout = None
            self.cli_timeout = timeout
            self.warm = take("warm", _flag, True)
            # A choice that is neither answer is no choice, and is named: reading a stray
            # "yes" as "keep" would be Flow deciding to store somebody's words for them.
            history = take("history", _text)
            if history is not None and history not in HISTORY_CHOICES:
                self.faults.append("history")
                history = None
            self.history = history
            playback = raw.get("playback")
            if playback is None:
                self.keep_audio_session = True
            elif isinstance(playback, bool):
                self.keep_audio_session = playback
            else:
                self.keep_audio_session = False
                self.faults.append("playback")
            self.auto_train = take("auto_train", _flag, True)
            self.auto_train_last = take("auto_train_last", _auto_train_last, {}, stored={})
            self.dev_vocab = take("dev_vocab", _flag, True)
            self.privacy_shield = take("privacy_shield", _flag, True)
            raw_shield_apps = take("privacy_shield_apps", lambda v, _d: v if isinstance(v, list) else [], [], stored=[])
            self.privacy_shield_apps = [
                str(item).strip()[:80] for item in raw_shield_apps[:50] if isinstance(item, str) and str(item).strip()
            ]
            self.voice_id_enabled = take("voice_id_enabled", _flag, False)
            raw_vid_t = take("voice_id_threshold", lambda v, d: float(v) if isinstance(v, (int, float)) else d, 0.62)
            self.voice_id_threshold = max(0.45, min(0.85, float(raw_vid_t)))
            self.noca_enabled = take("noca_enabled", _flag, False)
            self.noca_auto_approve = take("noca_auto_approve", _flag, False)
            raw_am = take("noca_approval_mode", _text, "")
            self.noca_approval_mode = raw_am if raw_am in ("sensitive", "always", "auto") else ""
            raw_em = take("noca_execution_mode", _text, "act")
            self.noca_execution_mode = raw_em if raw_em in ("act", "review", "guide", "dry_run") else "act"
            self.noca_talkback = take("noca_talkback", _flag, False)
            self.noca_continuous = take("noca_continuous", _flag, False)
            self.noca_debug_log = take("noca_debug_log", _flag, False)
            self.noca_endpoint = take("noca_endpoint", _text, "")[:200]
            self.noca_model = take("noca_model", _text, "")[:200]
            self.display_name = take("display_name", _text, "")[:60]
            days = take("history_days", _count, HISTORY_DAYS_DEFAULT)
            if days not in HISTORY_DAYS:
                self.faults.append("history_days")
                days = HISTORY_DAYS_DEFAULT
            self.history_days = days
            self.pairs = take("pairs", lambda v, _d: _counter(v), Counter())
            self.misroutes = take("misroutes", lambda v, _d: _counter(v), Counter())
            # `stored=[]` because JSON has no set: `save` writes this one as a sorted list,
            # so the file's spelling of "nothing dismissed" is [] and must read as clean.
            self.dismissed = take("dismissed", lambda v, _d: _text_set(v), set(), stored=[])
            self.loaded = True
            return True

    def style_keys(self) -> tuple[str, ...]:
        """Every style this profile can select: the built-ins, then the user's own."""
        return (*kinds.ORDER, *(e["key"] for e in self.styles))

    def style_instructions(self, key: str) -> str | None:
        """The instructions Refine sends for `key` when they are not a built-in's own:
        an edited built-in or one of the user's styles. None for a built-in as shipped.
        """
        if key in kinds.ORDER:
            return self.style_edits.get(key) or None
        for entry in self.styles:
            if entry["key"] == key:
                return entry["instructions"]
        return None

    def answer_style_keys(self) -> tuple[str, ...]:
        """Every answer style this profile can select: the built-ins, then the user's own."""
        return (*answer_styles.ORDER, *(e["key"] for e in self.answer_styles))

    def _answer_style_choice(self, key):
        return ask_choices.resolve(answer_styles, key, self.answer_styles, self.answer_style_edits)

    def answer_style_label(self, key: str) -> str:
        return self._answer_style_choice(key).label

    def answer_style_instructions(self, key: str) -> str:
        return self._answer_style_choice(key).instructions

    def perspective_keys(self) -> tuple[str, ...]:
        """Every perspective this profile can select: the built-ins, then the user's own."""
        return (*perspectives.ORDER, *(e["key"] for e in self.perspectives))

    def _perspective_choice(self, key):
        return ask_choices.resolve(perspectives, key, self.perspectives, self.perspective_edits)

    def perspective_label(self, key: str) -> str:
        return self._perspective_choice(key).label

    def perspective_instructions(self, key: str) -> str:
        return self._perspective_choice(key).instructions

    def save(self) -> bool:
        payload = {
            "schema": SCHEMA,
            "floor_db": self.floor_db,
            "speech_db": self.speech_db,
            "confidence": self.confidence,
            "calibrated_at": self.calibrated_at,
            "calibrated_device": self.calibrated_device,
            "voice": self.voice,
            "read_answers": self.read_answers,
            "dev_vocab": self.dev_vocab,
            "privacy_shield": self.privacy_shield,
            "privacy_shield_apps": list(self.privacy_shield_apps[:50]),
            "voice_id_enabled": self.voice_id_enabled,
            "voice_id_threshold": round(self.voice_id_threshold, 2),
            "noca_enabled": self.noca_enabled,
            "noca_auto_approve": self.noca_auto_approve,
            "noca_approval_mode": self.noca_approval_mode,
            "noca_execution_mode": self.noca_execution_mode if self.noca_execution_mode in ("act", "review", "guide", "dry_run") else "act",
            "noca_talkback": self.noca_talkback,
            "noca_continuous": self.noca_continuous,
            "noca_debug_log": self.noca_debug_log,
            "noca_endpoint": self.noca_endpoint,
            "noca_model": self.noca_model,
            "check_update": self.check_update,
            "converse_seen": self.converse_seen,
            "split_hint_seen": self.split_hint_seen,
            "welcomed": self.welcomed,
            "send_word": self.send_word,
            "send_enter_word": self.send_enter_word,
            "workspace": self.workspace,
            "workspaces": list(self.workspaces[:MAX_WORKSPACES]),
            "trusted_workspaces": list(self.trusted_workspaces[:MAX_WORKSPACES]),
            "words_dictated": self.words_dictated,
            "dictated_ms": self.dictated_ms,
            # Written back exactly as it was read, so a hand-edit survives every save
            # Flow makes on its own — and an empty table lands in every profile, which is
            # the only advertisement this feature gets in a project with no settings
            # dialog to put it in.
            "hotkeys": dict(self.hotkeys),
            "chord": self.chord,
            "ask_chord": self.ask_chord,
            # Written back as it was read, so a hand-edit survives every save Flow makes
            # on its own — and an empty table lands in every profile, which is the only
            # advertisement this feature gets in a project with no settings dialog.
            "apps": dict(self.apps),
            "kinds": dict(self.kinds),
            "dictate_default": self.dictate_default,
            "dictate_apps": dict(self.dictate_apps),
            "refine_kind": self.refine_kind,
            "cleanup_level": self.cleanup_level,
            "refine_fallback": self.refine_fallback,
            "styles": [dict(e) for e in self.styles],
            "style_edits": dict(self.style_edits),
            "style_used": dict(self.style_used),
            "transforms": self.transforms,
            "style_shortcuts": dict(self.style_shortcuts),
            "answer_style": self.answer_style,
            "answer_styles": [dict(e) for e in self.answer_styles],
            "answer_style_edits": dict(self.answer_style_edits),
            "answer_style_used": dict(self.answer_style_used),
            "perspective": self.perspective,
            "perspectives": [dict(e) for e in self.perspectives],
            "perspective_edits": dict(self.perspective_edits),
            "perspective_used": dict(self.perspective_used),
            "name": self.name,
            "panel_flows": self.panel_flows,
            "panel": self.panel,
            "place": self.place,
            "mic": self.mic,
            # Through `_pair` on the way out as well as in, because this one is written
            # by the UI between loads — `Pill._remember_mic_at` assigns the tuple a drag
            # ended at — so `save` is not only re-emitting what `load` already judged.
            "mic_at": _pair(self.mic_at),
            "gesture": self.gesture,
            "design": self.design,
            "theme": self.theme if self.theme in THEMES else THEME_DEFAULT,
            "agents": self.agents,
            "cli_model": self.cli_model,
            "cli_effort": self.cli_effort,
            "acp": self.acp,
            "landing": dict(self.landing),
            "screen": self.screen,
            "cli_models": list(self.cli_models),
            "engine": self.engine,
            "parakeet_model": self.parakeet_model,
            "speech_build": self.speech_build,
            "speech_cleanup_decided": self.speech_cleanup_decided,
            "mic_device": self.mic_device,
            "languages": list(self.languages),
            "mic_order": list(self.mic_order),
            "pill_shown": self.pill_shown,
            "sounds": self.sounds,
            "pause_media": self.pause_media,
            "ignored_apps": list(self.ignored_apps),
            "cli_timeout": self.cli_timeout,
            "warm": self.warm,
            "playback": self.keep_audio_session,
            "auto_train": self.auto_train,
            "auto_train_last": _auto_train_last(self.auto_train_last),
            "display_name": self.display_name,
            "history": self.history if self.history in HISTORY_CHOICES else None,
            "history_days": (self.history_days if self.history_days in HISTORY_DAYS
                             else HISTORY_DAYS_DEFAULT),
            "pairs": dict(self.pairs.most_common(MAX_PAIRS)),
            "misroutes": dict(self.misroutes.most_common(MAX_MISROUTES)),
            # Sorted so two saves of the same state produce the same file — a set's
            # iteration order is not stable across runs, and a profile that rewrites
            # itself differently every launch is one nobody can diff.
            "dismissed": sorted(self.dismissed)[:MAX_PAIRS],
        }
        with self._io_lock:
            try:
                text = json.dumps(payload, indent=1, allow_nan=False)
                _atomic_write_text(self.path, text)
                return True
            except (OSError, ValueError):
                return False

    # -- what was measured -------------------------------------------------

    @property
    def calibrated(self) -> bool:
        return self.floor_db is not None and self.speech_db is not None

    def record_calibration(
        self,
        floor_db: float,
        speech_db: float,
        confidence: float | None,
        device: str | None = None,
    ) -> None:
        self.floor_db = round(floor_db, 1)
        self.speech_db = round(speech_db, 1)
        self.confidence = round(confidence, 3) if confidence is not None else None
        self.calibrated_at = time.time()
        self.calibrated_device = device or None

    def margin_db(self, default: float = 10.0) -> float:
        """How far above the floor speech has to rise before the gate opens.

        Derived, not stored: half the measured gap between this room and this voice,
        bounded either side. A speaker who is 40 dB above their room gets a margin that
        ignores keyboard noise; one who is 12 dB above gets a margin that still opens.
        """
        if self.floor_db is None or self.speech_db is None:
            return default
        gap = self.speech_db - self.floor_db
        return max(6.0, min(18.0, gap / 2.0))

    # -- what was learned --------------------------------------------------

    def learn_pair(self, wrong: str, right: str) -> None:
        """Record one spoken correction as a confusion pair.

        Keep case-only fixes such as "priya" to "Priya". Strip punctuation on
        both sides so the same name at the end of a sentence counts toward
        the same Dictionary suggestion.
        """
        edge = ".,!?;:\"'"
        wrong, right = wrong.strip().strip(edge), right.strip().strip(edge)
        if not wrong or not right or wrong == right:
            return
        # A case fix that only *removes* capitals is formatting, not vocabulary:
        # Capitalizing a proper noun can be a useful Dictionary correction.
        #
        # Note this tests the pair, not the case of the result: "cube cuttle" ->
        # "kubectl" is not a case variant at all, and an all-lower-case identifier is
        # one of the most valuable terms there is.
        if wrong.lower() == right.lower() and right == right.lower():
            return
        if len(right) > 40 or len(right.split()) > 4:
            return  # Keep suggestions short.
        self.pairs[f"{wrong.lower()} -> {right}"] += 1
        if len(self.pairs) > MAX_PAIRS:
            for key, _ in self.pairs.most_common()[MAX_PAIRS:]:
                del self.pairs[key]

    def learned_terms(self, promote_after: int = PROMOTE_AFTER) -> list[str]:
        """Distinct replacement spellings from repeated corrections."""
        out = []
        for key, count in self.pairs.most_common():
            if count < promote_after:
                continue
            right = key.split(" -> ", 1)[-1]
            if right not in out:
                out.append(right)
        return out

    #: How many offers the draft's right-click menu may carry. It is a native modal loop
    #: that already costs a measured ~16 s stall at worst and one mic-overflow note, so it
    #: must not grow with the profile. The full list lives on Flow Home's Voice page
    #: (decisions.md 2026-09-22), which asks for it with a larger `limit`.
    MAX_OFFERS = 3

    def offered_pairs(
        self,
        declared: Sequence[tuple[str, str]] = (),
        promote_after: int = PROMOTE_AFTER,
        limit: int = MAX_OFFERS,
    ) -> list[tuple[str, str]]:
        """Inferred corrections worth asking the user to declare.

        Repeated edits qualify for an offer. Only accepted corrections change text.

        `declared` is what the lexicon already contains, matched on the left side the
        way the file itself matches it: case-insensitively. A pair that has been acted
        on stops being offered, so the tap's own consequence clears the menu entry.
        """
        already = {w.strip().lower() for w, _r in declared}
        out: list[tuple[str, str]] = []
        for key, count in self.pairs.most_common():
            if count < promote_after or key in self.dismissed:
                continue
            wrong, _, right = key.partition(" -> ")
            if not wrong or not right or wrong.lower() in already:
                continue
            out.append((wrong, right))
            if len(out) >= limit:
                break
        return out

    def dismiss_pair(self, wrong: str, right: str) -> None:
        """Keep the count but stop offering this correction."""
        self.dismissed.add(f"{wrong.lower()} -> {right}")

    def learned_pairs(self, promote_after: int = PROMOTE_AFTER) -> list[tuple[str, str, int]]:
        """Repeated corrections and counts for review in Flow Home."""
        out = []
        for key, count in self.pairs.most_common():
            if count < promote_after:
                continue
            wrong, _, right = key.partition(" -> ")
            if wrong and right:
                out.append((wrong, right, count))
        return out

    def forget_pair(self, wrong: str, right: str) -> bool:
        """Forget the observation, preserving any declared Dictionary correction."""
        key = f"{wrong.lower()} -> {right}"
        if key not in self.pairs:
            return False
        del self.pairs[key]
        return True

    def note_workspace(self, path: str) -> None:
        """A workspace was chosen — by `--cwd` or by a menu tap. Most recent first.

        Deduplicated by `path_key`, so a relaunch with the same flag spelled
        differently moves the entry to the front instead of growing the list; stored
        as `normpath` so the menu shows one canonical spelling in the user's own case.
        A tap counts as an arrival on purpose: the daily driver switched to from the
        menu must not be evicted by a run of one-off flags. The oldest falling off the
        end is what "recents" means, not a loss.
        """
        path = os.path.normpath((path or "").strip()) if (path or "").strip() else ""
        if not path:
            return
        key = path_key(path)
        self.workspaces = [w for w in self.workspaces if path_key(w) != key]
        self.workspaces.insert(0, path)
        del self.workspaces[MAX_WORKSPACES:]

    def is_workspace_trusted(self, path: str | None) -> bool:
        """Return True if *path* has been explicitly trusted on this machine."""
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            return False
        raw = path.strip()
        if not os.path.isabs(raw):
            return False
        target = path_key(os.path.realpath(raw))
        if not target:
            return False
        return any(path_key(os.path.realpath(w)) == target for w in self.trusted_workspaces)

    def set_workspace_trusted(self, path: str, trusted: bool) -> bool:
        """Trust or untrust an absolute workspace path locally. Return True if changed."""
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            return False
        raw = path.strip()
        if not os.path.isabs(raw):
            return False
        real = os.path.realpath(raw)
        target = path_key(real)
        if not target:
            return False
        kept = [w for w in self.trusted_workspaces if path_key(os.path.realpath(w)) != target]
        if trusted:
            if len(kept) != len(self.trusted_workspaces):
                return False
            self.trusted_workspaces = ([real] + kept)[:MAX_WORKSPACES]
            return True
        if len(kept) == len(self.trusted_workspaces):
            return False
        self.trusted_workspaces = kept
        return True

    def note_misroute(self, utterance: str) -> None:
        """An appended utterance the user immediately undid.

        Kept as a count of the *opening words*, not the whole sentence: the signature of
        a command mis-read as dictation is its verb, and storing whole utterances would
        make this a transcript of everything the user regretted saying.
        """
        head = " ".join(utterance.split()[:3]).lower().strip(" .!?,")
        if not head:
            return
        self.misroutes[head] += 1
        if len(self.misroutes) > MAX_MISROUTES:
            for key, _ in self.misroutes.most_common()[MAX_MISROUTES:]:
                del self.misroutes[key]

    def suspected_aliases(self, promote_after: int = PROMOTE_AFTER) -> list[str]:
        """Openings that repeatedly turned out to be commands, for the alias table.

        This is a *report*, not an automatic rule. Adding to `edits._ALIASES` changes
        what a word means for every future utterance, and the same evidence that says
        "this was a command twice" cannot say "this is never dictation". The audit
        entry is the deliverable; a human decides.
        """
        return [k for k, c in self.misroutes.most_common() if c >= promote_after]

    # -- what was counted --------------------------------------------------

    def note_dictation(self, words: int, seconds: float) -> None:
        """One utterance reached the draft from speech. Add it to the lifetime totals.

        A count and a duration, and neither is reversible into anything: two integers say
        how much was said and for how long, and cannot say what any of it was. That is the
        same line `flow/diag.py` draws with its allow-list, held here by there being
        nothing else to hold.

        Refuses rather than accumulates nonsense. A caller that has miscounted must not be
        able to move a total nothing in the app can correct — there is no UI that edits
        this file, so a bad increment is permanent until somebody deletes their profile.
        `seconds` is allowed to be zero: a replayed utterance has words behind it and no
        audio of its own, and its words still reached the draft.
        """
        if isinstance(words, bool) or not isinstance(words, int) or words <= 0:
            return
        self.words_dictated += words
        if (
            not isinstance(seconds, bool)
            and isinstance(seconds, (int, float))
            and math.isfinite(seconds)
            and seconds > 0
        ):
            self.dictated_ms += int(round(seconds * 1000))
