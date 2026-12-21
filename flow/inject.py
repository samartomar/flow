"""Put the finished draft into the app the user was working in (R1).

Not "whatever has focus", which is what this said and what it did, and the difference
is the whole of stage 12: at the moment Send runs, the click that ran it may already
have moved the focus. The caller says which window it meant; `resolve()` is where that
is reconciled with what the OS reports.

Clipboard + Ctrl-V rather than typing the text character by character: pasting is one
event regardless of length, survives IME and autocomplete, and does not race with the
target app's input handling.

stdlib `ctypes` only — no `pyautogui`, no `pywin32`, no `keyboard` (R16).
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

from . import landing
from .takeback import TAKE_BACK_MAX, backspaces  # noqa: F401 - re-exported

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Every signature below is declared explicitly, and that is not stylistic. ctypes
# defaults an undeclared restype to C `int` — 32 bits — so on x64 a returned HANDLE or
# pointer is silently truncated. The first version of this file omitted them and
# dereferencing the truncated GlobalLock pointer crashed the interpreter outright
# (access violation, exit 0xC0000005).
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.restype = wintypes.UINT
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL

CF_UNICODETEXT = 13
#: The rest of the standard formats this module has an opinion about. `CF_TEXT`,
#: `CF_OEMTEXT` and `CF_LOCALE` are *synthesised* by Windows from `CF_UNICODETEXT` — put
#: the text back and they come back with it — which is what makes the one format Flow
#: saves enough for an ordinary clipboard. Measured on this machine: a plain text
#: clipboard enumerates exactly those four and nothing else.
CF_TEXT = 1
CF_BITMAP = 2
CF_OEMTEXT = 7
CF_DIB = 8
CF_HDROP = 15
CF_LOCALE = 16
CF_DIBV5 = 17

CLIPBOARD_EXCLUSION_FORMATS = (
    "ExcludeClipboardContentFromMonitorProcessing",
    "CanIncludeInClipboardHistory",
    "CanUploadToCloudClipboard",
)

_IMAGE_FORMATS = frozenset({CF_BITMAP, CF_DIB, CF_DIBV5})
_TEXT_FORMATS = frozenset({CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE})

GMEM_MOVEABLE = 0x0002
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
VK_SHIFT, VK_CONTROL, VK_INSERT, VK_V, VK_RETURN = 0x10, 0x11, 0x2D, 0x56, 0x0D
SUBMIT_SETTLE_SEC = 0.025
ERROR_INSUFFICIENT_BUFFER = 122

#: How many events each burst is, so `SendInput`'s return value can be read as an answer
#: rather than discarded. It reports how many it *inserted*, and a short count is not a
#: slow paste — it is a refused one. UIPI is the ordinary way to get a zero: a
#: non-elevated process cannot synthesise input into an elevated window, and Windows says
#: so only here. Both numbers are the length of their own literal argument list below;
#: named because a check against a magic 4 is a check nobody can verify by reading it.
PASTE_KEYS = 4
SUBMIT_KEYS = 2

#: What every keystroke Flow sends carries in `dwExtraInfo` — "FLOW" in ASCII. The
#: keyboard hook reads it to tell Flow's own keys from a person's (`Chord.touched`): a
#: correction after a Type paste is only safe while nobody has typed since, and
#: `LLKHF_INJECTED` alone cannot say *who* injected — an on-screen keyboard or a text
#: expander injects too, and their keys move the caret as surely as a hand's.
INPUT_MARK = 0x464C4F57

VK_BACK = 0x08

_MODIFIER_VKS = (
    0x10, 0xA0, 0xA1,  # VK_SHIFT, VK_LSHIFT, VK_RSHIFT
    0x11, 0xA2, 0xA3,  # VK_CONTROL, VK_LCONTROL, VK_RCONTROL
    0x12, 0xA4, 0xA5,  # VK_MENU, VK_LMENU, VK_RMENU
    0x5B, 0x5C,        # VK_LWIN, VK_RWIN
)


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        # ULONG_PTR: an integer the width of a pointer, so the mark is written as a
        # number and read back as one in the hook.
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short


def _key(vk: int, up: bool = False) -> INPUT:
    return INPUT(
        type=INPUT_KEYBOARD,
        u=_UNION(ki=KEYBDINPUT(wVk=vk, dwFlags=KEYEVENTF_KEYUP if up else 0,
                               dwExtraInfo=INPUT_MARK)),
    )


def _send(*inputs: INPUT) -> int:
    arr = (INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _modifiers_held() -> bool:
    get_state = getattr(user32, "GetAsyncKeyState", None)
    if get_state is None:
        return False
    try:
        for vk in _MODIFIER_VKS:
            state = get_state(vk)
            if isinstance(state, int) and (state & 0x8000):
                return True
    except (OSError, TypeError, ValueError, ctypes.ArgumentError):
        return False
    return False


def _wait_for_modifiers_release(timeout: float = 0.25) -> bool:
    if not _modifiers_held():
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.01)
        if not _modifiers_held():
            return True
    return not _modifiers_held()


def _open_clipboard() -> bool:
    for attempt in range(3):
        if user32.OpenClipboard(None):
            return True
        if attempt < 2:
            time.sleep(0.005)
    return False


def get_clipboard_text() -> str | None:
    if not _open_clipboard():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.c_wchar_p(ptr).value
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def clipboard_formats() -> list[int]:
    """Which formats the clipboard holds. Presence only — no data is read or copied.

    The distinction matters: knowing an image is there costs one enumeration, while
    *saving* it means asking for the handle and taking a copy, which ends with Flow
    owning somebody's screenshot for the life of the process.
    """
    if not _open_clipboard():
        return []
    try:
        found: list[int] = []
        fmt = 0
        while True:
            fmt = int(user32.EnumClipboardFormats(fmt))
            if not fmt:
                return found
            found.append(fmt)
    finally:
        user32.CloseClipboard()


def unrestorable(formats) -> str:
    """What a text paste is about to destroy that putting the text back will not undo.

    Empty when the loss is nothing worth a sentence, and the line between the two is a
    judgement rather than a fact, so it is written down here.

    An **image** and a **file selection** are total losses: nothing survives the
    `EmptyClipboard()`, and there is no text underneath to come back. Those are named.

    A registered format travelling *with* `CF_UNICODETEXT` — "HTML Format", "Rich Text
    Format", which is the ordinary result of copying out of a browser or a word processor
    — is not. The content returns; the styling does not. Warning there would fire on very
    nearly every paste, and a line that appears every time is one nobody is still reading
    by the time it matters. The same format with **no** text beside it is the total loss
    again, and is named as one.
    """
    present = set(formats)
    kinds = []
    if present & _IMAGE_FORMATS:
        kinds.append("an image")
    if CF_HDROP in present:
        kinds.append("files")
    if not kinds and CF_UNICODETEXT not in present and present - _TEXT_FORMATS:
        kinds.append("its contents")
    return " and ".join(kinds)


_EXCLUSION_CACHE_FUNC = None
_EXCLUSION_CACHE_IDS: dict[str, int] = {}
_EXCLUSION_CACHE_LOCK = threading.Lock()


def _exclusion_format_ids() -> dict[str, int]:
    global _EXCLUSION_CACHE_FUNC
    reg = getattr(user32, "RegisterClipboardFormatW", None)
    if reg is None:
        return {}
    with _EXCLUSION_CACHE_LOCK:
        if reg is not _EXCLUSION_CACHE_FUNC:
            _EXCLUSION_CACHE_IDS.clear()
            _EXCLUSION_CACHE_FUNC = reg
        for name in CLIPBOARD_EXCLUSION_FORMATS:
            if name not in _EXCLUSION_CACHE_IDS:
                try:
                    fmt = int(reg(name) or 0)
                except (OSError, TypeError, ValueError, ctypes.ArgumentError):
                    fmt = 0
                if fmt:
                    _EXCLUSION_CACHE_IDS[name] = fmt
        return {name: _EXCLUSION_CACHE_IDS[name]
                for name in CLIPBOARD_EXCLUSION_FORMATS if name in _EXCLUSION_CACHE_IDS}


def _has_exclusion_formats(formats) -> bool:
    if not formats or not any(fmt > CF_DIBV5 for fmt in formats):
        return False
    ids = set(_exclusion_format_ids().values())
    return bool(ids and (set(formats) & ids))


def _exclude_from_history() -> bool:
    ids = _exclusion_format_ids()
    for name in CLIPBOARD_EXCLUSION_FORMATS:
        format_id = ids.get(name, 0)
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, 4) if format_id else 0
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        zero = ctypes.c_uint32(0)
        ctypes.memmove(ptr, ctypes.byref(zero), 4)
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(format_id, handle):
            kernel32.GlobalFree(handle)
            return False
    return True


def set_clipboard_text(text: str, *, exclude_history: bool = True) -> bool:
    """Replace the clipboard with `text`. False if Windows would not let us.

    The buffer is allocated and filled **before** the clipboard is opened, which is not
    the obvious order and is the point. `EmptyClipboard()` used to run first, so an
    allocation or lock failure after it left the user with nothing at all — their
    clipboard destroyed on behalf of a write that never happened. Filling first means
    that by the time anything destructive can run, the replacement already exists, and
    the emptying and the setting are adjacent.
    """
    buf = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(buf)
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
    if not handle:
        return False
    ptr = kernel32.GlobalLock(handle)
    if not ptr:
        kernel32.GlobalFree(handle)
        return False
    try:
        ctypes.memmove(ptr, buf, size)
    finally:
        kernel32.GlobalUnlock(handle)

    if not _open_clipboard():
        kernel32.GlobalFree(handle)
        return False
    try:
        if not user32.EmptyClipboard():
            kernel32.GlobalFree(handle)
            return False
        # Ownership transfers to the clipboard only on success; on failure it is still
        # ours to free, or it leaks for the life of the process.
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        if exclude_history and not _exclude_from_history():
            user32.EmptyClipboard()
            return False
        return True
    finally:
        user32.CloseClipboard()


def clipboard_sequence() -> int:
    """Windows' clipboard change counter, or 0 if it will not say. Never raises.

    The only way to ask "does the clipboard still hold what Flow put there" without
    reading the contents — which would not answer it anyway, since the user could have
    copied the same text, and reading costs an `OpenClipboard` that can fail.
    """
    try:
        return int(user32.GetClipboardSequenceNumber())
    except OSError:
        return 0


#: How long the target app gets to read the clipboard before Flow hands it back. The
#: paste is asynchronous — `SendInput` queues a keystroke, it does not wait for the app
#: to process it — so restoring immediately would put the old text back before the new
#: text had been read.
RESTORE_DELAY_SEC = 0.6

class _Borrowed:
    """The single clipboard transaction: what Flow owes back, and who gives it.

    Two sends inside `RESTORE_DELAY_SEC` used to be two independent borrowings, and the
    second one asked the *clipboard* what it owed — at a moment when the clipboard held
    Flow's own payload from the first send. So B restored A's text and the user's real
    clipboard was gone permanently, with nothing on screen about it, because from B's
    point of view nothing anomalous had happened.

    `clipboard_sequence` cannot catch this and it is worth saying why, since it looks
    like exactly the guard for it: the counter *did* move between A's write and B's
    read. It moved because of Flow. A stamp answers "is this still mine", not "was the
    thing I found also mine".

    So the borrowing happens once per burst. A send arriving while a restore is pending
    inherits what is already owed rather than reading; the last send to arrive sets the
    deadline; one worker wakes, re-reads that deadline, and commits when it has finally
    passed. That also retires the thread-per-send — the audit measured 300 sleeping
    threads for 300 rapid pastes, and this reproduces at 100 for 100.
    """

    def __init__(self) -> None:
        # Re-entrant because the commit path holds it across `set_clipboard_text`, which
        # keeps a restore and a `paste` from interleaving inside one clipboard.
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        #: What the user had before Flow's *first* borrow of this burst, or None when
        #: nothing is owed. Not a stack: Flow owes the user one clipboard, not one per
        #: send it made in between.
        self.owed: str | None = None
        #: Whether the borrowed clipboard carried Windows clipboard-history exclusion
        #: formats, so restoring it preserves privacy rather than exposing secrets.
        self.owed_excluded: bool = False
        #: The counter reading from the most recent send, so a copy made during the
        #: pause is still detected — that guard is unchanged and pre-dates this.
        self.stamp = 0
        self.due = 0.0
        self.generation = 0
        self.active = 0
        self.worker: threading.Thread | None = None


_BORROWED = _Borrowed()


#: Warnings raised by the last paste, drained by the UI. A module-level queue rather
#: than a return value because `paste` already returns success, and a caller that
#: ignores the warning must still see it — the whole point is that the user is told.
#:
#: Locked because the restore runs on its own thread, `RESTORE_DELAY_SEC` after `paste`
#: has returned. `list.append` is atomic, but `take_warnings` copies and then clears,
#: and a line appended between those two statements would be dropped without trace —
#: which is the one thing a warning queue may not do.
_WARNINGS: list[str] = []
_WARNINGS_LOCK = threading.Lock()


def _warn(line: str) -> None:
    with _WARNINGS_LOCK:
        _WARNINGS.append(line)


def take_warnings() -> list[str]:
    with _WARNINGS_LOCK:
        out = list(_WARNINGS)
        _WARNINGS.clear()
        return out


def _borrow(restore: bool, formats=None) -> tuple[str | None, bool]:
    """Register one send against the transaction, and answer `(owed, initiated)`."""
    with _BORROWED.lock:
        if not restore:
            return None, False
        _BORROWED.active += 1
        _BORROWED.generation += 1
        _BORROWED.due = time.monotonic() + RESTORE_DELAY_SEC
        initiated = _BORROWED.owed is None and (
            _BORROWED.worker is None or not _BORROWED.worker.is_alive()
        )
        if _BORROWED.owed is None:
            # Only ever asked when nothing is pending. This single condition is the
            # whole fix: while a restore is outstanding the clipboard holds Flow's text,
            # so reading it here is what mistook send A's payload for the user's.
            if formats is None:
                formats = clipboard_formats()
            _BORROWED.owed_excluded = _has_exclusion_formats(formats)
            _BORROWED.owed = get_clipboard_text()
        _BORROWED.cv.notify_all()
        return _BORROWED.owed, initiated


def _abort_borrow(initiated: bool) -> None:
    """Roll back an un-started borrow when writing the payload failed."""
    with _BORROWED.lock:
        if initiated and (_BORROWED.worker is None or not _BORROWED.worker.is_alive()):
            _BORROWED.owed = None
            _BORROWED.owed_excluded = False
            _BORROWED.generation += 1
            _BORROWED.cv.notify_all()


def _end_borrow() -> None:
    with _BORROWED.lock:
        if _BORROWED.active > 0:
            _BORROWED.active -= 1
        _BORROWED.cv.notify_all()


def _release() -> None:
    """Give the transaction up without restoring — the payload is staying, deliberately.

    Every refusal below leaves Flow's text on the clipboard and says so, because the
    recovery on offer is the user pressing Ctrl-V. Once that has been said, owing the old
    clipboard back is a debt that must not be paid: the next send, possibly an hour
    later, would restore over the very text they were told to paste by hand.
    """
    with _BORROWED.lock:
        _BORROWED.owed = None
        _BORROWED.owed_excluded = False
        _BORROWED.generation += 1
        _BORROWED.cv.notify_all()


def _schedule_restore(stamp: int, *, end_active: bool = False) -> None:
    """Arm — or re-arm — the one restore worker."""
    with _BORROWED.lock:
        if end_active and _BORROWED.active > 0:
            _BORROWED.active -= 1
        if _BORROWED.owed is None:
            _BORROWED.cv.notify_all()
            return
        _BORROWED.stamp = stamp
        _BORROWED.due = time.monotonic() + RESTORE_DELAY_SEC
        _BORROWED.generation += 1
        _BORROWED.cv.notify_all()
        if _BORROWED.worker is not None and _BORROWED.worker.is_alive():
            return  # it re-reads `due` when it wakes; a second thread would add nothing
        _BORROWED.worker = threading.Thread(
            target=_restore_worker, daemon=True, name="clipboard-restore"
        )
        _BORROWED.worker.start()


def _restore_worker() -> None:
    while True:
        with _BORROWED.lock:
            if _BORROWED.owed is None:
                _BORROWED.worker = None
                return
            wait = _BORROWED.due - time.monotonic()
            if wait <= 0 and _BORROWED.active == 0:
                previous = _BORROWED.owed
                excluded = _BORROWED.owed_excluded
                stamp = _BORROWED.stamp
                _BORROWED.owed = None
                _BORROWED.owed_excluded = False
                _BORROWED.worker = None
                now = clipboard_sequence()
                if stamp and now and now != stamp:
                    # Somebody copied something during that pause. Putting the old text
                    # back now would not be a restore — it would be Flow deleting a thing
                    # the user did *after* the paste, which is the one clipboard write
                    # nobody could explain. A zero on either reading means the counter was
                    # unavailable, not that nothing happened, so it is not taken as proof.
                    _warn("kept what you copied since - the clipboard Flow borrowed was "
                          "not put back")
                    return
                for attempt in range(3):
                    if set_clipboard_text(previous, exclude_history=excluded):
                        return
                    if attempt < 2:
                        time.sleep(0.02)
                _warn("could not put your clipboard back")
                return
            if wait <= 0:
                wait = 0.01
            _BORROWED.cv.wait(timeout=wait)


def _paste_keys(target: Target) -> tuple[INPUT, ...]:
    proc = target.process.lower()
    if proc in _SHIFT_INSERT_TERMINALS or target.window_class.lower() == "mintty":
        return (_key(VK_SHIFT), _key(VK_INSERT), _key(VK_INSERT, up=True), _key(VK_SHIFT, up=True))
    if proc in _CTRL_SHIFT_V_TERMINALS:
        return (
            _key(VK_CONTROL), _key(VK_SHIFT), _key(VK_V),
            _key(VK_V, up=True), _key(VK_SHIFT, up=True), _key(VK_CONTROL, up=True),
        )
    return (_key(VK_CONTROL), _key(VK_V), _key(VK_V, up=True), _key(VK_CONTROL, up=True))


def paste(
    text: str,
    *,
    hwnd: int | None = None,
    restore_clipboard: bool = True,
    submit: bool = False,
    remove: str = "",
) -> bool:
    """Place `text` on the clipboard and send Ctrl-V to the window it is aimed at.

    `hwnd` is the window the caller believes it is pasting into, and passing one is
    strongly preferred: see `resolve()` for why asking the OS at this moment is not a
    question that can be trusted.

    Returns False if the paste was refused or the clipboard could not be taken — another
    process can hold it briefly, and silently doing nothing would look like the Send
    button is broken. Every False leaves a line in `take_warnings()` saying which.

    `remove` is a correction after a Type paste (decisions.md 2026-09-23, "Correcting a
    Type paste"): the tail of Flow's own last paste to take back first, one Backspace a
    character, in the same `SendInput` as the Ctrl-V — so nothing a hand does can land
    between them. `text` may then be empty, which takes back and pastes nothing. The
    caller has already made sure nobody typed or clicked since that paste; what is
    checked here is only what this module can see.

    Known limitation: an elevated target window will not accept synthetic input from a
    non-elevated process (UIPI). The text is still on the clipboard, so a manual Ctrl-V
    works — which is why the clipboard is written before the keystroke is attempted.
    """
    # Said as "not changed" for a correction: nothing was being pasted from scratch, and
    # "not pasted" is the words History reads as a Send that did not land.
    refused = "not changed" if remove else "not pasted"
    # P7: the target decides what is safe to send. Classified *before* the clipboard
    # is touched, because knowing the target is what tells us whether the trailing
    # newline would press Enter in a shell.
    target = resolve(hwnd)
    if target.is_flow:
        # Invariant: Flow does not paste into itself. Reaching here means the click
        # took the foreground after all, so the Ctrl-V is going to land on a Tk canvas
        # whatever this function believes — and that is a defect to report, not a paste
        # to attempt. This is exactly the state that used to return True.
        _warn(f"{refused}: Flow had the focus, not the window you were aiming at")
        return False
    if target.stale:
        # Same refusal, one window over: something took the foreground between the poll
        # and the click, so the Ctrl-V would land there — carrying a payload prepared
        # for the window the user was actually aiming at.
        _warn(
            f"{refused}: the target window changed before Send"
            + (f" - {target.process} has the focus now" if target.process else "")
        )
        return False

    back: list[INPUT] = []
    if remove:
        count = backspaces(remove)
        if count is None or count > TAKE_BACK_MAX:
            _warn(f"{refused}: Flow cannot count its way back over those characters")
            return False
        back = [_key(VK_BACK), _key(VK_BACK, up=True)] * count
    if not text:
        # A take-back and nothing after it: no clipboard to borrow at all.
        if back:
            if not _wait_for_modifiers_release():
                _warn(f"{refused}: modifier keys are still held")
                return False
            again = resolve(hwnd)
            if again.is_flow:
                _warn(f"{refused}: Flow had the focus, not the window you were aiming at")
                return False
            if again.stale:
                _warn(
                    f"{refused}: the target window changed before Send"
                    + (f" - {again.process} has the focus now" if again.process else "")
                )
                return False
        taken = _send(*back) if back else 0
        if taken != len(back):
            _warn(f"{refused}: Windows took {taken} of {len(back)} keystrokes")
            return False
        return True

    payload, warning = prepare(text, target)

    # Text only, and that is a real limit rather than an oversight: a clipboard holding
    # an image or a file list reads as None here, so there is nothing to put back — and
    # `set_clipboard_text` empties it on the way in, so what was there is gone rather
    # than restored. Capturing arbitrary formats means enumerating and copying every one
    # of them, which is a great deal of ctypes for a path that ends with Flow owning a
    # copy of the user's screenshot.
    seq_before = clipboard_sequence()
    formats = clipboard_formats()
    previous, initiated = _borrow(restore_clipboard, formats)
    if clipboard_sequence() != seq_before:
        formats = clipboard_formats()
        if initiated:
            with _BORROWED.lock:
                _BORROWED.owed_excluded = _has_exclusion_formats(formats)
                _BORROWED.owed = get_clipboard_text()
                previous = _BORROWED.owed
    scheduled = False
    try:
        # So the limit is said out loud instead. It lived in the comment above for the life
        # of this file, which is the one place the user is guaranteed never to read it.
        #
        # Before the write and not after: said afterwards this is a report of something that
        # already happened. It warns rather than refuses, because the user pressed Send and
        # the draft is what they asked for — the clipboard is the collateral, and naming
        # collateral is not the same as declining to act.
        lost = unrestorable(formats)
        if lost:
            _warn(f"your clipboard held {lost} - it will not be restored after this paste")
        if not set_clipboard_text(payload):
            _abort_borrow(initiated)
            _warn(f"{refused}: could not take the clipboard")
            return False
        if runs_on_arrival(payload, target):
            # P7's second half, and it is a refusal rather than the warning it used to be.
            # The Ctrl-V *is* the execution here — a bare terminal runs line one while line
            # two is still arriving — so a message about it is written after the fact by
            # construction, however promptly the bubble paints it.
            #
            # Refused *after* the clipboard write, which is the whole recovery: pasting by
            # hand is the same keystroke Flow just declined to synthesise, and doing it
            # deliberately is exactly the difference between the two. Flow does not get to
            # decide that a script may never be pasted into cmd.exe — only that it will not
            # be the one to press the key. No restore, for the same reason it is skipped on a
            # refused insertion: it would take away the thing the hand needs.
            _warn(f"{refused}: {warning} - the text is on the clipboard, so Ctrl-V is yours")
            _release()
            return False

        if warning:
            _warn(warning)

        # Stamped the moment Flow's own text lands, so anything that moves the counter from
        # here on is somebody else.
        stamp = clipboard_sequence()

        if not _wait_for_modifiers_release():
            _warn(
                f"{refused}: modifier keys are still held - the text is on the clipboard, "
                f"so Ctrl-V is yours"
            )
            _release()
            return False

        again = resolve(hwnd)
        if again.is_flow:
            _warn(
                f"{refused}: Flow had the focus, not the window you were aiming at"
                " - the text is on the clipboard, so Ctrl-V is yours"
            )
            _release()
            return False
        if again.stale:
            _warn(
                f"{refused}: the target window changed before Send"
                + (f" - {again.process} has the focus now" if again.process else "")
                + " - the text is on the clipboard, so Ctrl-V is yours"
            )
            _release()
            return False

        # The take-back rides in front of the paste keystroke in one call: `SendInput`'s
        # events are never interleaved with anybody else's, so no keystroke of the person's
        # can land between the last Backspace and the paste.
        paste_keys = _paste_keys(target)
        expected = len(back) + len(paste_keys)
        inserted = _send(*back, *paste_keys)
        if inserted != expected:
            # The count was always computed and always thrown away, which is how an Enter
            # could follow a Ctrl-V that inserted nothing — into a shell, running whatever
            # was already on the prompt. That is the failure P7 exists to prevent, arriving
            # one layer below where P7 looks.
            #
            # Returning here also means the clipboard is *not* put back, and that is the
            # point rather than an oversight: the recovery this function's docstring promises
            # for the UIPI case is the user pressing Ctrl-V themselves, and a restore would
            # take away the thing they need to press it on.
            _warn(
                f"{refused}: Windows took {inserted} of {expected} keystrokes"
                f" - the text is on the clipboard, so Ctrl-V puts it in"
            )
            _release()
            return False

        if submit:
            # After the paste and never instead of it. Every refusal above has already run,
            # so an Enter can only be sent into a window that took the text — a stray one
            # would run whatever was already sitting on a shell prompt.
            #
            # This is the only place Flow presses Enter, and it does so *because it was
            # asked to*, which is what keeps P7 intact rather than breaking it: the payload
            # still lost its trailing newline above, so there is exactly one submit and the
            # user is the one who called for it. Under bracketed paste the block stays inert
            # until this keystroke, which is deliberate execution done deliberately.
            #
            # Asked again, because those refusals ran before a clipboard write and a
            # `SendInput` round trip. A window arriving inside that gap would receive a bare
            # Enter with nothing pasted under it, which is the same defect the count above
            # catches reached by a different road.
            #
            # And one case is declined on the payload rather than the window: a multi-line
            # block in an editor that hosts a terminal (`EDITOR_HOSTS`). Under bracketed
            # paste the block sat inert, and this Enter is the keystroke that would run all
            # of it — or, in a source file, add one line break the user did not need. Flow
            # cannot tell which panel has the caret, so the block is left where it landed and
            # the user presses Enter if it was a command. A single line still submits: that
            # is a chat box or a prompt, and a send is what was asked for.
            time.sleep(SUBMIT_SETTLE_SEC)
            if target.hosts_terminal and ("\n" in payload or "\r" in payload):
                _warn(
                    f"pasted, but not submitted: {target.process} may have a terminal "
                    f"focused, and Enter would run every line - press it yourself"
                )
            elif not _wait_for_modifiers_release(0.15):
                _warn("pasted, but not submitted: modifier keys are still held - press Enter yourself")
            else:
                again = resolve(hwnd)
                if again.is_flow:
                    _warn("pasted, but not submitted: Flow took the focus back")
                elif again.stale:
                    _warn(
                        "pasted, but not submitted: the window changed after the paste"
                        + (f" - {again.process} has the focus now" if again.process else "")
                    )
                else:
                    entered = _send(_key(VK_RETURN), _key(VK_RETURN, up=True))
                    if entered != SUBMIT_KEYS:
                        # A different failure from the one above and reported as one: the text is
                        # in the window, so the Send worked and only the submit is missing. Saying
                        # "not pasted" here would send the user looking for text that is already
                        # in front of them.
                        _warn(
                            f"pasted, but Enter did not go in ({entered} of {SUBMIT_KEYS}) - "
                            f"press it yourself"
                        )

        if previous is not None:
            _schedule_restore(stamp, end_active=True)
            scheduled = True
        return True
    finally:
        if restore_clipboard and not scheduled:
            _end_borrow()


# -- P7: knowing what you are pasting into ---------------------------------

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.GetCurrentProcessId.argtypes = []
kernel32.GetCurrentProcessId.restype = wintypes.DWORD

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

#: Window classes that are a console, whoever is hosting them.
TERMINAL_CLASSES = {
    "consolewindowclass",  # conhost: cmd.exe, legacy PowerShell
    "cascadia_hosting_window_class",  # Windows Terminal
    "mintty",  # Git Bash
    "vtwin32class",
}

#: Process names that are a terminal even when the window class is generic.
TERMINAL_PROCESSES = {
    "windowsterminal.exe", "wt.exe", "conhost.exe", "cmd.exe", "powershell.exe",
    "pwsh.exe", "powershell_ise.exe", "mintty.exe", "bash.exe", "alacritty.exe",
    "wezterm-gui.exe", "kitty.exe", "hyper.exe", "conemu64.exe", "conemu.exe",
    "cmder.exe", "tabby.exe", "ghostty.exe", "warp.exe", "putty.exe",
    "wsl.exe", "ubuntu.exe", "debian.exe", "kali.exe", "mobaxterm.exe",
    "securecrt.exe", "ttermpro.exe", "rio.exe",
}

#: Terminals that implement bracketed paste, so the *shell* receives a multi-line
#: paste as literal text instead of running each line as it arrives. The terminal adds
#: the markers itself on Ctrl-V — Flow must not add them to the clipboard, or the app
#: would see a second, literal pair.
BRACKETED_PASTE = {
    "windowsterminal.exe", "wt.exe", "mintty.exe", "alacritty.exe",
    "wezterm-gui.exe", "kitty.exe", "hyper.exe", "conemu64.exe", "conemu.exe",
    "tabby.exe", "ghostty.exe", "warp.exe",
}

_MULTI_SHELL_HOSTS = frozenset({
    "windowsterminal.exe", "wt.exe", "conemu64.exe", "conemu.exe", "cmder.exe",
    "alacritty.exe", "wezterm-gui.exe", "kitty.exe", "ghostty.exe", "warp.exe",
    "tabby.exe", "hyper.exe", "mintty.exe",
})
_SHIFT_INSERT_TERMINALS = frozenset({"mintty.exe", "putty.exe"})
_CTRL_SHIFT_V_TERMINALS = frozenset({
    "alacritty.exe", "wezterm-gui.exe", "kitty.exe", "hyper.exe",
    "tabby.exe", "ghostty.exe", "warp.exe",
})
_BROWSER_PROCESSES = frozenset({
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
    "opera_gx.exe", "vivaldi.exe", "arc.exe", "zen.exe", "librewolf.exe",
    "chromium.exe", "dia.exe", "comet.exe", "duckduckgo.exe",
})

#: Editors that also host a terminal inside the same top-level window: VS Code and its
#: forks, and the JetBrains IDEs. Classification here reads the top-level window, and
#: that window belongs to the editor process whether the caret is in a source file or in
#: the integrated terminal panel — so for the life of P7 these classified as editors and
#: a dictated "ls\n" pasted with its newline, which in that panel is an Enter that runs
#: the line. Telling the two apart means identifying the focused child through UI
#: Automation, which is the dependency-shaped decision R16 keeps out.
#:
#: So these get the half of P7 that costs an editor nothing: the trailing newline is
#: always stripped, the way it is for a terminal. A source file loses one newline the
#: user can press for; a terminal panel no longer runs the line. Interior newlines stay,
#: because refusing every multi-line paste would take dictation into the editor away.
#: That leaves a residue, stated rather than hidden: the terminals in both families
#: (xterm.js, JediTerm) deliver interior lines as text only when the shell has turned on
#: bracketed paste, which modern PowerShell and bash do and cmd.exe never does. VS Code
#: also asks before a multi-line paste into its terminal by default
#: (`terminal.integrated.enableMultiLinePasteWarning`); JetBrains has not been measured.
#: What none of them gets is an automatic Enter after a multi-line block; see `paste`.
#:
#: Matched by process name, lowercase like the tables above. A missing fork costs the
#: guarantee for that one editor; an extra entry costs a trailing newline in an editor.
EDITOR_HOSTS = {
    # VS Code and its forks
    "code.exe", "code - insiders.exe", "codium.exe", "vscodium.exe", "cursor.exe",
    "windsurf.exe", "positron.exe", "trae.exe", "kiro.exe", "antigravity.exe",
    # Other modern editors / IDEs with integrated terminals
    "zed.exe", "devenv.exe",
    # JetBrains, 64-bit launchers and the plain names some installs use
    "idea64.exe", "idea.exe", "pycharm64.exe", "pycharm.exe", "webstorm64.exe",
    "webstorm.exe", "rider64.exe", "rider.exe", "goland64.exe", "goland.exe",
    "clion64.exe", "clion.exe", "phpstorm64.exe", "phpstorm.exe", "rubymine64.exe",
    "rubymine.exe", "datagrip64.exe", "datagrip.exe", "dataspell64.exe",
    "rustrover64.exe", "aqua64.exe", "fleet.exe", "studio64.exe", "studio.exe",
}


#: The taskbar and the notification area's own windows. Clicking the tray icon makes the
#: taskbar the foreground for a moment, and a pill that tracked it would aim the next
#: paste at the taskbar — which is exactly where "Paste last" from the tray menu is
#: chosen. None of these ever takes text, so the trackers skip them and keep the window
#: somebody was working in.
SHELL_CLASSES = {
    "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
    "TopLevelWindowForOverflowXamlIsland",
}


class Target:
    """What is about to be pasted into, and what that means for the payload."""

    def __init__(
        self, window_class: str = "", process: str = "", is_flow: bool = False,
        stale: bool = False, title: str = "", hosts_terminal: bool = False,
    ) -> None:
        self.window_class = window_class
        self.process = process
        #: This window belongs to Flow. Decided by process id rather than by name,
        #: because Flow is a `python.exe` like any other and the target might be too.
        self.is_flow = is_flow
        #: The caller named a window and a different one holds the foreground now, so
        #: this describes who would actually receive the keystroke rather than who was
        #: aimed at. Like `is_flow`, a refusal rather than a target.
        self.stale = stale
        self.title = title
        self._hosts_terminal = hosts_terminal

    @property
    def is_terminal(self) -> bool:
        return (
            self.window_class.lower() in TERMINAL_CLASSES
            or self.process.lower() in TERMINAL_PROCESSES
        )

    @property
    def hosts_terminal(self) -> bool:
        """An editor whose window may have an integrated terminal focused inside it.
        Not `is_terminal`, deliberately: see `EDITOR_HOSTS` for what each one changes."""
        proc = self.process.lower()
        if self._hosts_terminal or proc in EDITOR_HOSTS:
            return True
        if proc in _BROWSER_PROCESSES and self.title:
            return landing.is_web_terminal_title(self.title)
        return False

    @property
    def brackets_paste(self) -> bool:
        proc = self.process.lower()
        if proc not in BRACKETED_PASTE:
            return False
        if proc in _MULTI_SHELL_HOSTS and self.title and landing.is_unbracketed_shell_title(self.title):
            return False
        return True

    @property
    def is_shell(self) -> bool:
        """The taskbar or the tray: never a paste target. See `SHELL_CLASSES`."""
        return self.window_class in SHELL_CLASSES

    def __repr__(self) -> str:
        return (f"Target(class={self.window_class!r}, process={self.process!r}"
                + (", flow" if self.is_flow else "")
                + (", stale" if self.stale else "") + ")")


def _pid_of(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def owned_by_flow(hwnd) -> bool:
    """True when `hwnd` is one of Flow's own windows.

    By process id, which covers the pill, the bubble and the right-click menu without
    any of them having to register themselves anywhere.
    """
    try:
        return bool(hwnd) and _pid_of(hwnd) == kernel32.GetCurrentProcessId()
    except OSError:
        return False


def foreground_hwnd() -> int:
    """Whatever has the foreground right now, or 0. Never raises."""
    try:
        return user32.GetForegroundWindow() or 0
    except OSError:
        return 0


def _process_name(hwnd) -> str:
    pid = _pid_of(hwnd)
    if not pid:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        cap = 1024
        while cap <= 32768:
            size = wintypes.DWORD(cap)
            buf = ctypes.create_unicode_buffer(cap)
            ctypes.set_last_error(0)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return buf.value.rsplit("\\", 1)[-1]
            if ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER or cap >= 32768:
                return ""
            cap *= 2
        return ""
    finally:
        kernel32.CloseHandle(handle)


def classify(hwnd) -> Target:
    """Classify one window. Never raises: an unknown target is treated as ordinary,
    which is the behaviour Flow had before any of this existed."""
    try:
        if not hwnd:
            return Target()
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        cls = buf.value
        process = _process_name(hwnd)
        proc_lower = process.lower()
        title = window_title(hwnd) if (
            proc_lower in _MULTI_SHELL_HOSTS or proc_lower in _BROWSER_PROCESSES
        ) else ""
        is_term = cls.lower() in TERMINAL_CLASSES or proc_lower in TERMINAL_PROCESSES
        unreadable = not process and not is_term and not cls
        return Target(
            cls, process, is_flow=owned_by_flow(hwnd), title=title,
            hosts_terminal=unreadable,
        )
    except OSError:
        return Target()


def foreground_target() -> Target:
    """Classify whatever has the foreground."""
    return classify(foreground_hwnd())


def resolve(hwnd: int | None = None) -> Target:
    """Decide what is being pasted into, given what the caller was aiming at.

    Two windows are consulted and they answer different questions.

    The **live foreground** is who will physically receive the keystroke, so if that is
    Flow, no belief of the caller's can make the paste land anywhere else. It is checked
    first and it is a refusal, not a target.

    The **caller's window** is what gets classified, and that is the fix rather than a
    nicety. `GetForegroundWindow()` at paste time is a question asked after the click
    that started the Send, and for the whole life of this app the answer was Flow's own
    window — so `prepare()` classified a Tk canvas, decided it was not a terminal, and
    skipped the newline strip that is P7's one guarantee. The caller polls the same
    question 30 ms earlier and keeps the last answer that was not Flow.

    But it is a claim to check, not an answer to trust. Flow was the only foreground
    this refused for; anything else that took focus in those 30 ms — a notification, a
    switcher, an installer finishing — got the keystroke, prepared for a window it was
    never going to reach. So a live foreground that is neither Flow nor the window the
    caller named is the third refusal, including when no foreground window is active
    (`0`) while the caller tracked a target window.
    """
    live_hwnd = foreground_hwnd()
    live = classify(live_hwnd)
    if live.is_flow or not hwnd:
        return live
    if live_hwnd != hwnd:
        return Target(live.window_class, live.process, stale=True)
    return classify(hwnd)


def runs_on_arrival(payload: str, target: Target) -> bool:
    """True when pasting `payload` into `target` executes something as it lands.

    A terminal with bracketed paste hands the whole block to the shell as literal text;
    one without runs each line the moment it arrives. So an interior newline aimed at a
    bare terminal is not a risk of execution, it *is* execution, and it happens during
    the `SendInput` rather than after it.

    One predicate, asked by both `prepare` — which describes the hazard for the probe
    scripts that print it — and `paste`, which refuses on it. Two copies of this rule
    would drift the day a terminal joins `BRACKETED_PASTE`, leaving one half of the pair
    still acting on the old answer.
    """
    return target.is_terminal and not target.brackets_paste and ("\n" in payload or "\r" in payload)


def prepare(text: str, target: Target) -> tuple[str, str]:
    """(payload, warning) for pasting `text` into `target`.

    Two rules, and both are now guarantees — the second one was not, and that is what
    changed on 2026-08-03:

    **Never submit for the user.** A draft ending in a newline pastes as text plus
    Enter, which in a shell runs it. The trailing newline is always stripped for a
    terminal; the user presses Enter when they mean to.

    **Never let a bare terminal execute interior lines on arrival.** This used to say
    "report it instead of pretending", and reporting is what it did: the warning goes
    into `take_warnings()` and reaches the bubble on the pill's next frame, by which time
    the shell has run the first line. `paste` refuses on `runs_on_arrival` now; this
    function still returns the sentence, because that sentence is the reason, and the two
    probe scripts print it without pasting anything.

    Flow still does not rewrite the text to make it safe. Adding bracket markers to the
    clipboard would be doubly wrong — the terminal adds its own — and stripping interior
    newlines would be Flow editing a draft to fit a window.

    **An editor that hosts a terminal gets the first rule only** (`EDITOR_HOSTS`): Flow
    cannot see whether the caret is in a file or in the integrated terminal, so the
    trailing newline goes as it would for a terminal, and the interior ones stay so that
    dictating a paragraph into the editor still works. Silent, because there is nothing
    to warn about — a stripped newline is not a hazard in either place.
    """
    text = landing.strip_unsafe_controls(text)
    if target.hosts_terminal and not target.is_terminal:
        return text.rstrip("\r\n"), ""
    if not target.is_terminal:
        return text, ""
    payload = text.rstrip("\r\n")
    if runs_on_arrival(payload, target):
        return payload, (
            f"{target.process or 'this terminal'} runs each line as it arrives - "
            "paste is not bracketed here"
        )
    return payload, ""


# -- a pinned window: bringing it to the front to paste ---------------------

user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

SW_RESTORE = 9

#: How long `bring_forward` waits for Windows to finish the switch it asked for. The
#: call returns before the switch is done, and a paste sent into that gap would land
#: in the window being left.
FORWARD_WAIT_SEC = 0.3


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


GWL_STYLE = -16
ES_PASSWORD = 0x0020

user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG


def target_problem(hwnd=0) -> str:
    """A focus refusal Windows can prove without assuming a custom control is read-only."""
    try:
        window = hwnd or foreground_hwnd()
        if not window:
            return ""
        thread = user32.GetWindowThreadProcessId(window, None)
        info = _GUITHREADINFO()
        info.cbSize = ctypes.sizeof(info)
        if not thread or not user32.GetGUIThreadInfo(thread, ctypes.byref(info)):
            return ""
        focus = info.hwndFocus or window
        focus_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(focus, focus_buf, 256)
        focus_cls = focus_buf.value.lower()
        if "edit" in focus_cls:
            style = user32.GetWindowLongW(focus, GWL_STYLE)
            if isinstance(style, int) and (style & ES_PASSWORD) != 0:
                return landing.SECURE_INPUT
        if not info.hwndFocus:
            target = classify(window)
            if (target.is_terminal or target.hosts_terminal
                    or target.process.lower() in _BROWSER_PROCESSES
                    or target.window_class.lower().startswith("chrome_widgetwin")):
                return ""
            return landing.NOT_PASTED
        non_editors = {
            "button", "syslistview32", "systreeview32", "toolbarwindow32",
            "shell_traywnd", "progman", "workerw", "msctls_statusbar32",
        }
        return landing.NOT_PASTED if focus_cls in non_editors else ""
    except (OSError, ctypes.ArgumentError, TypeError, ValueError):
        return ""


def window_pid(hwnd) -> int:
    """The process that owns `hwnd`, or 0. Never raises."""
    try:
        return _pid_of(hwnd) if hwnd else 0
    except OSError:
        return 0


#: The most of a window's title worth reading. A site's own name is in the last two or
#: three segments, and a tab whose page title runs past this has put them out of reach
#: anyway - which reads as a page Flow does not recognise, the cheap answer.
TITLE_CHARS = 512


def window_title(hwnd) -> str:
    """The caption of one top-level window, or "". Never raises.

    Read for `flow/kinds.py`, which needs it for one thing: a browser is a single
    process whether the tab is mail, chat or an AI, and the tab's title is where the
    site names itself. `classify` cannot answer that, and the alternative that can - UI
    Automation, for the focused child - is the dependency R16 keeps out.

    Not folded into `classify`, deliberately. That one is asked on the *edge*, when the
    foreground window changes, because it opens a process handle; a title changes while
    the window stays the same one, every time a tab is switched. So this is its own call
    and its caller asks it at the moment the answer is used.

    It cannot hang on a busy app, which is the property a call made from the UI thread
    needs: for a window that belongs to another process `GetWindowTextW` reads the
    caption Windows itself keeps, and sends that window no message.

    **The title is returned to a caller that classifies it and lets it go.** Nothing in
    this module stores it, and `diag.NEVER` refuses `title` and `window` as trace fields
    by name, so it cannot be logged by accident either.
    """
    try:
        if not hwnd:
            return ""
        buf = ctypes.create_unicode_buffer(TITLE_CHARS)
        user32.GetWindowTextW(hwnd, buf, TITLE_CHARS)
        return buf.value
    except (OSError, ctypes.ArgumentError, TypeError, ValueError):
        # Not only what Windows can refuse: a handle that is not one - a stale value, a
        # fixture's stand-in - is refused by ctypes before the call is made. "Never
        # raises" has to cover the argument as well as the answer.
        return ""


def window_alive(hwnd, pid: int = 0) -> bool:
    """Whether `hwnd` is still a window, and still `pid`'s when a pid is given.

    The pid is the half that matters for a window kept a long time: Windows hands a
    closed window's handle out again, so a pinned Notepad closed and a browser tab
    opened later can share a number. Never raises.
    """
    try:
        return (bool(hwnd) and bool(user32.IsWindow(hwnd))
                and (not pid or _pid_of(hwnd) == pid))
    except OSError:
        return False


def bring_forward(hwnd, wait: float = FORWARD_WAIT_SEC) -> bool:
    """Give `hwnd` the foreground, and say whether it has it once the switch settles.

    Windows lets a process move the foreground only while it has the last input event,
    and after a hotkey Flow does not: the talk keys went through a keyboard hook to
    whatever window was in front. So the plain call comes first, for the case where
    Windows allows it, and then the documented way round it: this thread shares the
    input state of the thread in front for as long as one `SetForegroundWindow` takes,
    which makes the call come from the foreground's side. Shared only for that long,
    because a thread attached to one that stops responding stops with it.

    A minimised window is restored first: one that stays minimised takes the foreground
    and no keystrokes. Never raises; False means the paste has nowhere safe to go.
    """
    if not window_alive(hwnd):
        return False
    switched = foreground_hwnd() == hwnd
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        if not switched:
            switched = bool(user32.SetForegroundWindow(hwnd))
            if not switched and foreground_hwnd() != hwnd:
                front = foreground_hwnd()
                ours = kernel32.GetCurrentThreadId()
                theirs = user32.GetWindowThreadProcessId(front, None) if front else 0
                joined = bool(theirs) and theirs != ours and bool(
                    user32.AttachThreadInput(ours, theirs, True))
                try:
                    user32.BringWindowToTop(hwnd)
                    switched = bool(user32.SetForegroundWindow(hwnd))
                finally:
                    if joined:
                        user32.AttachThreadInput(ours, theirs, False)
    except OSError:
        return False
    if foreground_hwnd() == hwnd:
        return True
    if not switched or wait <= 0:
        return False
    end = time.monotonic() + wait
    step = 0.005
    while True:
        remaining = end - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(step, remaining))
        if foreground_hwnd() == hwnd:
            return True
        step = min(step * 2, 0.02)
