"""Paste into the app you were looking at, on macOS.

`inject.py` is Win32 to the bone — `SendInput`, `OpenClipboard`, window handles — and
none of it exists here. This is its opposite number, satisfying the same two-function
contract `__main__.on_send` is written against: `paste(text, submit=…) -> bool`, and
`take_warnings()` for the reasons behind a False.

**Why it had to exist.** Off Windows Flow ran in Lite, where Send copies the draft to the
clipboard and stops. That is a fine fallback and a poor product: the whole point is to
speak into the window you are already working in, and "now press Cmd-V yourself" is the
step Flow was built to remove. Everything else about the Mac was made to work first — the
window stays up, takes clicks, sits above the Dock — and the thing it all leads to still
handed you a clipboard.

**Two routes, and the helper is preferred.** When `keys_mac`'s helper is running
(`use_helper`), the Cmd-V is a `CGEventPost` from inside it: no process per paste, no
Apple Events, and the target is the app that was in front *before* Flow — which is what
makes a click on the pill harmless (see `_paste_with_helper`). Without the helper (no
Swift toolchain, `--no-paste` aside) the `osascript` route below is unchanged: on every
Mac, no dependency (R16 holds at three), and the one docs/mac-plan.md kept for the first
build.

**The permission is the thing that will actually bite.** Synthesising keystrokes needs
Accessibility, and macOS grants it to the *responsible* process — the terminal Flow was
started from, not Python and not Flow. Denied, System Events fails with `-1719` or `1002`
and does nothing at all, which from the user's side is indistinguishable from the Send
button being broken. So that case is detected by its error number and answered with the
exact path through System Settings, rather than left as a silent no-op (invariant 4).
"""

import base64
import contextlib
import re
import subprocess
import threading
import time

from . import keys_mac, landing, takeback, windows_mac

#: How long the target app gets to read the clipboard before Flow puts the old contents
#: back. `inject.py`'s reasoning applies unchanged: the keystroke is queued, not waited
#: on, so restoring immediately would hand back the old text before the new text had been
#: read. The number was copied from `inject.py` when that said 8 s; Windows has since
#: measured its way down to 0.6 s, and nobody has measured a Mac. Left long, because a
#: restore that lands before the app reads pastes the *old* text — and the guard in
#: `_restore_worker` is what makes long safe: a copy made in the meantime is kept.
RESTORE_DELAY_SEC = 8.0

#: How long any one `osascript` call may take. Generous for a process that normally
#: answers in well under a second, and finite so a wedged System Events cannot hang the
#: send — the property `refine.sane_timeout` exists to protect, applied here too.
SCRIPT_TIMEOUT_SEC = 10.0

#: What System Events says when the terminal has not been granted Accessibility. `-1719`
#: is "not allowed assistive access" and `1002` is the keystroke-specific refusal; both
#: appear on stderr with the number in them. Matched on the numbers rather than the
#: prose, which is localised.
DENIED_CODES = ("-1719", "1002", "-25211")

#: What `osascript` says when the terminal may not send Apple Events to System Events at
#: all — the *Automation* permission, a separate switch from Accessibility and asked for
#: by its own prompt on the first `tell application "System Events"`. Declined, every
#: script here fails with -1743 ("not authorized to send Apple events"), and the note
#: for Accessibility would send the user to the wrong list.
AUTOMATION_CODES = ("-1743",)

#: Bundle identifiers of the terminals a dictated line must never be allowed to *run*
#: in. `inject.py` classifies its target by window class or process name and this is the
#: same rule on the platform that has neither: `prepare` there strips a draft's trailing
#: newline for a terminal, because a trailing newline in a shell does not paste, it runs.
#: macOS had no such guard at all until now — the whole of `inject_mac` aimed at whatever
#: was frontmost and pasted it verbatim.
#:
#: **These are identifiers, not invocation shapes.** They come from each app's own
#: documentation rather than from a measurement here, which is a weaker warrant than this
#: repository usually accepts — so the match falls back to the process *name* containing
#: "term", and a terminal missed by both costs the guarantee rather than breaking the
#: paste. A list that is too eager costs a trailing newline somebody has to press Enter
#: for; too shy costs a line that runs. The asymmetry is the reason for the fallback.
TERMINAL_IDS = frozenset({
    "com.apple.Terminal",
    "com.googlecode.iterm2",
    "io.alacritty",
    "net.kovidgoyal.kitty",
    "com.github.wez.wezterm",
    "co.zeit.hyper",
    "org.tabby",
    "com.mitchellh.ghostty",
    "dev.warp.Warp-Stable",
    "com.raphaelamorim.rio",
})

#: The terminals above that hand a multi-line paste to the shell as one block (bracketed
#: paste), so a draft's interior lines arrive as text rather than as commands: Windows'
#: `inject.BRACKETED_PASTE`, by bundle id (Mac parity slice 3, 2026-12-09). Each
#: supports it in its own documentation, and zsh — the Mac's shell since 10.15 — turns
#: it on by default (zsh 5.9 on the M5 Pro sets `zle_bracketed_paste` to ESC[?2004h /
#: ESC[?2004l). Not yet watched by hand in a terminal: that is a desk check.
#: A terminal on the list whose shell has it off would run line one; one missing from
#: the list costs a refusal and a Cmd-V by hand, which is the safe side.
BRACKETED_IDS = frozenset({
    "com.apple.Terminal",
    "com.googlecode.iterm2",
    "io.alacritty",
    "net.kovidgoyal.kitty",
    "com.github.wez.wezterm",
    "co.zeit.hyper",
    "org.tabby",
    "com.mitchellh.ghostty",
    "dev.warp.Warp-Stable",
})

#: Editors that host a terminal in the same window: Windows' `inject.EDITOR_HOSTS`, by
#: bundle id. Flow cannot see whether the caret is in a file or in the integrated
#: terminal, so these get the half of the terminal rule that costs an editor nothing:
#: the trailing newline is stripped, and a multi-line paste is never followed by Return.
EDITOR_HOST_IDS = frozenset({
    "com.microsoft.VSCode",
    "com.microsoft.VSCodeInsiders",
    "com.vscodium",
    "com.todesktop.230313mzl4w4u92",  # Cursor
    "com.exafunction.windsurf",
    "com.trae.app",
    "co.posit.positron",
    "dev.zed.Zed",
    "dev.kiro.desktop",
    "com.kiro.desktop",
    "com.google.android.studio",
})
#: JetBrains IDEs share one prefix, and every one of them has a terminal panel.
EDITOR_HOST_PREFIXES = ("com.jetbrains.",)

_MAC_BROWSER_IDS = frozenset({
    "com.apple.Safari",
    "com.google.Chrome",
    "com.microsoft.edgemac",
    "org.mozilla.firefox",
    "company.thebrowser.Browser",
    "com.brave.Browser",
    "com.operasoftware.Opera",
    "com.vivaldi.Vivaldi",
})

#: How long after the helper's paste the pasteboard is put back. The keystroke is posted
#: when the helper answers `ok`; the target reads the pasteboard as it handles it.
#: Windows measured its way down to 0.6 s; this is the same order, and a restore is
#: only ever made while the pasteboard is still Flow's (the helper's change count).
HELPER_RESTORE_MS = 500

#: Names a frontmost process can have when the thing in front is Flow itself. Flow
#: pasting into its own draft box is the one outcome that would destroy the text being
#: sent, and `ui._bare_window` is what should make it impossible — this is the belt to
#: that pair of braces.
FLOW_NAMES = ("python", "python3", "flow", "tk", "wish")

#: Warnings from the last paste, drained by the UI. A module-level queue for `inject.py`'s
#: reason: `paste` already returns success, and a caller that ignores the warning must
#: still see it. Locked because the restore runs on its own thread.
_warnings: list[str] = []
_lock = threading.Lock()


def _warn(line: str) -> None:
    with _lock:
        _warnings.append(line)


def take_warnings() -> list[str]:
    with _lock:
        out, _warnings[:] = list(_warnings), []
    return out


def _run(argv: list[str], stdin: str | None = None) -> tuple[bool, str]:
    """One child process. Returns `(ok, output-or-reason)` and never raises.

    A send that dies on an OSError from a helper nobody has heard of is worse than one
    that reports what it could not do, so everything below treats failure as a sentence
    to show the user rather than an exception to propagate.
    """
    try:
        done = subprocess.run(
            argv, input=stdin, capture_output=True, text=True,
            timeout=SCRIPT_TIMEOUT_SEC, encoding="utf-8", errors="replace",
        )
    except OSError as exc:
        return False, f"{argv[0]} would not start: {exc}"
    except subprocess.TimeoutExpired:
        return False, f"{argv[0]} did not answer in {SCRIPT_TIMEOUT_SEC:.0f}s"
    if done.returncode != 0:
        return False, (done.stderr or done.stdout or "").strip() or f"{argv[0]} failed"
    return True, done.stdout or ""


def target_problem(hwnd=0) -> str:
    """The refusal macOS can prove before a paste, or "" when it cannot tell."""
    try:
        if windows_mac.is_secure_input() or windows_mac.is_password_field(hwnd):
            return landing.SECURE_INPUT
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    try:
        editable = windows_mac.focused_editable(hwnd)
    except (OSError, ValueError, TypeError, AttributeError):
        editable = None
    return landing.NOT_PASTED if editable is False else ""


def denied(reason: str) -> bool:
    return any(code in reason for code in DENIED_CODES)


def automation_denied(reason: str) -> bool:
    return any(code in reason for code in AUTOMATION_CODES)


def automation_note() -> str:
    """-1743's sentence: the other switch, under the other heading."""
    from .audio import mac_host_app

    return keys_mac.name_host("not pasted: macOS has not allowed the terminal you started Flow from to "
            "control System Events. Open System Settings > Privacy & Security > "
            "Automation, switch on System Events under that terminal, then try again. "
            "The text is on the clipboard, so Cmd-V works in the meantime.", mac_host_app())


def permission_note() -> str:
    """The one message worth getting right, because it is the only one most people see.

    Names the terminal rather than Flow or Python, because that is what the permission is
    actually attached to — macOS assigns it to the responsible process — and looking for
    "Flow" in that list is a dead end.
    """
    from .audio import mac_host_app

    return keys_mac.name_host(
        "not pasted: macOS has not granted permission to send keystrokes. Open "
        "System Settings > Privacy & Security > Accessibility and switch on the "
        "terminal you started Flow from, then try again. The text is on the "
        "clipboard, so Cmd-V works in the meantime.", mac_host_app())


def _frontmost_checked() -> tuple[bool, str, str, str]:
    """`(ok, name, bundle id, error)` of the frontmost app via System Events."""
    # `|` rather than a newline between the two: AppleScript string literals cannot
    # contain a raw line break, so joining them with one is a script that does not
    # compile. A pipe cannot appear in a bundle identifier, and a name carrying one still
    # splits correctly because only the *last* field is the identifier.
    script = chr(10).join([
        'tell application "System Events"',
        "set p to first process whose frontmost is true",
        "set b to bundle identifier of p",
        'if b is missing value then set b to ""',
        'get (name of p) & "|" & b',
        "end tell",
    ])
    ok, out = _run(["/usr/bin/osascript", "-e", script])
    if not ok:
        return False, "", "", out
    name, sep, bundle = out.strip().rpartition("|")
    if not sep:
        return False, "", "", out.strip()
    return True, name.strip(), bundle.strip(), ""


def frontmost() -> tuple[str, str]:
    """`(name, bundle id)` of the app that will receive the paste, or `("", "")`.

    Both in one `osascript`, because each call is a process launch and this one is on the
    path of every send. The bundle id is what identifies a terminal; the name is what a
    warning has to be readable with, and what the Flow-has-the-focus check reads.
    """
    ok, name, bundle, _err = _frontmost_checked()
    return (name, bundle) if ok else ("", "")


_REAL_FRONTMOST = frontmost


def _query_frontmost() -> tuple[bool, str, str, str]:
    if frontmost is not _REAL_FRONTMOST:
        name, bundle = frontmost()
        return bool(name or bundle), name, bundle, ""
    return _frontmost_checked()


def is_terminal(name: str, bundle: str) -> bool:
    """Whether a paste into this app can execute what it lands on."""
    return bundle in TERMINAL_IDS or "term" in (name or "").lower()


def brackets_paste(bundle: str, title: str = "") -> bool:
    """A terminal that hands a multi-line paste to the shell as one block."""
    if bundle not in BRACKETED_IDS:
        return False
    if title and landing.is_unbracketed_shell_title(title, include_bash=True):
        return False
    return True


def hosts_terminal(bundle: str, title: str = "") -> bool:
    """An editor or browser web-terminal whose window may have a terminal focused."""
    if bundle in EDITOR_HOST_IDS or bundle.startswith(EDITOR_HOST_PREFIXES):
        return True
    if bundle in _MAC_BROWSER_IDS and title:
        return landing.is_web_terminal_title(title)
    return False


def _window_title(window: int = 0) -> str:
    if not window:
        return ""
    try:
        title = windows_mac.window_title(window)
    except Exception:
        return ""
    return title if isinstance(title, str) else ""


def prepare(text: str, name: str, bundle: str, title: str = "") -> tuple[str, str]:
    """`(payload, warning)` for pasting `text` into that app. `inject.prepare`'s rule.

    **Never submit for the user.** A draft ending in a newline pastes as text plus
    Return, which in a shell runs it. The trailing newline is stripped for a terminal;
    the user presses Return when they mean to.

    **Refuse when the lines may run on arrival.** This used to warn rather than refuse,
    on the grounds that nothing here has measured which macOS terminals bracket pastes
    and a refusal built on a guess would block a paste that was always safe. That had the
    asymmetry backwards, and it is the same mistake Windows corrected on 2026-08-03: the
    warning reaches the bubble after the Cmd-V, so in a terminal that does not bracket,
    the first line has already run by the time anybody reads it. A guess that refuses
    costs one Cmd-V by hand; a guess that proceeds costs a command. So the sentence below
    is now the reason `paste` declines, after the clipboard write — still worded "may",
    because it still does not claim which behaviour this terminal has.
    """
    text = landing.strip_unsafe_controls(text)
    if hosts_terminal(bundle, title=title) and not is_terminal(name, bundle):
        # Windows' rule for an editor that hosts a terminal: the trailing newline goes,
        # the interior ones stay, so dictating a paragraph into the editor still works.
        return text.rstrip(chr(13) + chr(10)), ""
    if not is_terminal(name, bundle):
        return text, ""
    payload = text.rstrip(chr(13) + chr(10))
    if (chr(10) in payload or chr(13) in payload) and not brackets_paste(bundle, title=title):
        return payload, (
            f"{name or 'this terminal'} may run each line as it arrives, if it does "
            "not bracket pastes"
        )
    return payload, ""


#: What a bundle identifier may contain before Flow will spell it into AppleScript.
_BUNDLE_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_"
)
_SAFE_NAME_RE = re.compile(r"\A[A-Za-z0-9 ._+-]{1,120}\Z")


def _safe_bundle(bundle: str) -> bool:
    """Whether `bundle` can go inside an AppleScript string literal as it is. No quote,
    no backslash, no line break — nothing that could end the literal early."""
    return bool(bundle) and all(ch in _BUNDLE_CHARS for ch in bundle)


def _guard(bundle: str, number: int, name: str = "") -> list[str]:
    """AppleScript lines that stop the script unless `bundle` (or `name`) is still frontmost."""
    if bundle:
        return [
            "set p to first process whose frontmost is true",
            f'if bundle identifier of p is not "{bundle}" then error number {number}',
        ]
    if name and _SAFE_NAME_RE.match(name):
        return [
            "set p to first process whose frontmost is true",
            f'if name of p is not "{name}" then error number {number}',
        ]
    return []


def get_clipboard_text() -> str | None:
    ok, out = _run(["pbpaste"])
    return out if ok else None


_CLIPBOARD_JXA = r'''
function run(argv) {
  ObjC.import("AppKit");
  const board = $.NSPasteboard.generalPasteboard;
  board.clearContents;
  const item = $.NSPasteboardItem.alloc.init;
  const bytes = $.NSData.alloc.initWithBase64EncodedStringOptions(argv[0], 0);
  const text = $.NSString.alloc.initWithDataEncoding(bytes, $.NSUTF8StringEncoding);
  item.setStringForType(text, "public.utf8-plain-text");
  item.setDataForType($.NSData.data, "org.nspasteboard.ConcealedType");
  item.setDataForType($.NSData.data, "org.nspasteboard.TransientType");
  item.setDataForType($.NSData.data, "org.nspasteboard.AutoGeneratedType");
  return board.writeObjects([item]) ? "true" : "false";
}
'''

_CLIPBOARD_TYPES_JXA = r'''
function run() {
  ObjC.import("AppKit");
  const board = $.NSPasteboard.generalPasteboard;
  const types = ObjC.unwrap(board.types) || [];
  return types.map(function (t) { return ObjC.unwrap(t); }).join("\n");
}
'''

_RESTORE_CLIPBOARD_JXA = r'''
function run(argv) {
  ObjC.import("AppKit");
  const board = $.NSPasteboard.generalPasteboard;
  board.clearContents;
  const item = $.NSPasteboardItem.alloc.init;
  const bytes = $.NSData.alloc.initWithBase64EncodedStringOptions(argv[0], 0);
  const text = $.NSString.alloc.initWithDataEncoding(bytes, $.NSUTF8StringEncoding);
  item.setStringForType(text, "public.utf8-plain-text");
  item.setDataForType($.NSData.data, "org.nspasteboard.TransientType");
  return board.writeObjects([item]) ? "true" : "false";
}
'''


def _clipboard_has_concealed() -> bool:
    ok, out = _run(["/usr/bin/osascript", "-l", "JavaScript", "-e", _CLIPBOARD_TYPES_JXA])
    return ok and "org.nspasteboard.ConcealedType" in out.splitlines()


def _write_clipboard(text: str, *, exclude_history: bool = True,
                     transient: bool = False) -> bool:
    if exclude_history or transient:
        script = _CLIPBOARD_JXA if exclude_history else _RESTORE_CLIPBOARD_JXA
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        ok, reason = _run(["/usr/bin/osascript", "-l", "JavaScript", "-e", script, payload])
        if ok and reason.strip().lower() == "false":
            ok, reason = False, "pasteboard writeObjects failed"
    else:
        ok, reason = _run(["pbcopy"], stdin=text)
    if not ok:
        _warn(f"could not reach the clipboard: {reason}")
    return ok


def set_clipboard_text(text: str, *, exclude_history: bool = True,
                       transient: bool = False) -> bool:
    """Write text to the native pasteboard, concealed unless it is being restored.

    Tk owns its selection only while the interpreter lives. `pbcopy` persists but cannot
    carry `org.nspasteboard.ConcealedType` / `TransientType` / `AutoGeneratedType`, so
    dictation and restore use NSPasteboard through the live helper or JXA.
    """
    helper = _helper
    if exclude_history and not transient and helper is not None and getattr(helper, "alive", False):
        helper_lock = getattr(helper, "_paste_lock", None) or contextlib.nullcontext()
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        with _helper_paste_lock, helper_lock:
            why = helper.clipboard("clip", 0, payload)
        if why is None:
            return True
        _warn(f"could not reach the clipboard: {why}")
        return False
    return _write_clipboard(text, exclude_history=exclude_history, transient=transient)


# -- the clipboard Flow borrows -------------------------------------------------------
#
# `inject.py`'s `_Borrowed`, for the two faults it fixed on Windows and that this file
# still had:
#
#   **Two sends inside the restore delay lost the user's clipboard.** The second send
#   read the clipboard to learn what it owed — while the clipboard held the *first*
#   send's text — so its restore put Flow's own words back and what the user had copied
#   was gone. Here the delay is 8 s, so two quick sentences were enough. Now a send that
#   arrives while a restore is pending inherits what is already owed instead of reading.
#
#   **A copy made during the delay was overwritten.** Windows stamps the clipboard's
#   sequence number; `pbpaste` has no such counter, so the restore compares the contents
#   instead: if the clipboard no longer holds what Flow wrote, somebody copied something
#   and it is kept. (Copying the very same text is indistinguishable, and harmless.)

class _Borrowed:
    def __init__(self) -> None:
        # Re-entrant because the restore holds it across `set_clipboard_text`.
        self.lock = threading.RLock()
        #: True from the first send of a burst until its restore runs or is given up.
        self.pending = False
        #: What the user had before that first send, or None when nothing is owed.
        self.owed: str | None = None
        #: Whether the borrowed pasteboard carried org.nspasteboard.ConcealedType.
        self.owed_concealed = False
        #: What Flow last wrote, so the restore can tell whether it is still there.
        self.written: str | None = None
        self.due = 0.0
        self.worker: threading.Thread | None = None


_BORROWED = _Borrowed()
_osascript_paste_lock = threading.Lock()


def _borrow(restore: bool) -> str | None:
    """What this send owes back: read from the clipboard, unless a restore is already
    pending, in which case the clipboard holds Flow's text and the debt is inherited."""
    if not restore:
        return None
    with _BORROWED.lock:
        if _BORROWED.pending:
            # The deadline moves *now*, not after this send's paste returns: otherwise a
            # restore due while this Cmd-V is in flight puts the user's old clipboard
            # back under it, and the keystroke pastes that instead (review 2026-12-06,
            # reproduced with a 0.3 s paste arriving 0.1 s before the deadline).
            _BORROWED.due = max(_BORROWED.due, time.monotonic() + RESTORE_DELAY_SEC)
            return _BORROWED.owed
    previous = get_clipboard_text()
    if not previous:
        return None
    concealed = _clipboard_has_concealed()
    with _BORROWED.lock:
        if not _BORROWED.pending:
            _BORROWED.owed_concealed = concealed
    # Empty is an empty clipboard or one holding an image or files, which `pbpaste`
    # cannot tell apart: either way there is no text to give back, and writing "" over
    # Flow's text would only take away the thing just dictated.
    return previous


def _write(text: str) -> bool:
    ok = set_clipboard_text(text)
    if ok:
        with _BORROWED.lock:
            _BORROWED.written = text
    return ok


def _release() -> None:
    """Give the debt up: the text is staying on the clipboard on purpose, because the
    user was just told to press Cmd-V. `inject._release`'s reason: restoring later would
    take that away."""
    with _BORROWED.lock:
        _BORROWED.pending = False
        _BORROWED.owed = None
        _BORROWED.owed_concealed = False


def _restore_later(previous: str | None) -> None:
    """Put the old clipboard back once the paste has had time to happen — one worker per
    burst, re-reading its deadline, and only if the clipboard is still Flow's.

    A daemon thread, so quitting Flow between the paste and the restore does not hold the
    process open. The cost of losing the restore is the draft staying on the clipboard,
    which is the state Lite mode leaves it in anyway.
    """
    if previous is None:
        return
    with _BORROWED.lock:
        _BORROWED.pending = True
        _BORROWED.owed = previous
        _BORROWED.due = time.monotonic() + RESTORE_DELAY_SEC
        if _BORROWED.worker is not None and _BORROWED.worker.is_alive():
            return
        _BORROWED.worker = threading.Thread(
            target=_restore_worker, name="flow-clipboard-restore", daemon=True)
        _BORROWED.worker.start()


def _restore_worker() -> None:
    while True:
        with _BORROWED.lock:
            wait = _BORROWED.due - time.monotonic()
            if wait <= 0:
                if not _BORROWED.pending or _BORROWED.owed is None:
                    _BORROWED.pending = False
                    _BORROWED.owed = None
                    _BORROWED.owed_concealed = False
                    _BORROWED.worker = None
                    return
        if wait > 0:
            time.sleep(wait)
            continue
        with _osascript_paste_lock:
            now = get_clipboard_text()
            with _BORROWED.lock:
                if not _BORROWED.pending or _BORROWED.owed is None:
                    _BORROWED.worker = None
                    return
                if _BORROWED.due - time.monotonic() > 0:
                    continue
                owed = _BORROWED.owed
                written = _BORROWED.written
                concealed = _BORROWED.owed_concealed
                kept = now is not None and written is not None and now != written
                _BORROWED.pending = False
                _BORROWED.owed = None
                _BORROWED.owed_concealed = False
                _BORROWED.worker = None
            if kept:
                _warn("kept what you copied since - the clipboard Flow borrowed was "
                      "not put back")
                return
            set_clipboard_text(owed, exclude_history=concealed, transient=True)
            return


# -- the helper route -------------------------------------------------------------------

#: The running `keys_mac.Helper`, when `__main__` started one. Module state for
#: `_warnings`' reason: `paste` is the two-function contract `on_send` is written
#: against, and a third argument would be one more thing Windows' `inject.paste` had to
#: accept and ignore.
_helper = None
_helper_paste_lock = threading.RLock()


def use_helper(helper) -> None:
    """Paste through `helper` from now on (None to go back to `osascript`)."""
    global _helper
    _helper = helper
    if helper is not None:
        helper.on_kept = _kept


def _kept() -> None:
    _warn("kept what you copied since - the clipboard Flow borrowed was not put back")


def _live_helper(aimed: bool = False):
    """The helper when it can paste. `aimed`: the target is known already, so the helper
    need not have seen an app come to the front."""
    helper = _helper
    if helper is None or not getattr(helper, "alive", False):
        return None
    if not aimed and getattr(helper, "front", None) is None:
        # No app other than Flow has come to the front since the helper started, so
        # there is nothing to aim at that `osascript` could not aim at better.
        return None
    return helper


def _aimed_at(hwnd) -> tuple[int, str, str] | None:
    """`(pid, bundle, name)` of the app that owns window number `hwnd`, or None when
    there is no such window or it is Flow's (`flow.windows_mac`). What lets a pinned paste
    go to the pinned window's app rather than to the last app in front."""
    if not hwnd:
        return None
    try:
        from . import windows_mac  # noqa: PLC0415 - darwin only, like this module
    except ImportError:
        return None
    pid = windows_mac.window_pid(hwnd)
    if not pid or windows_mac.owned_by_flow(hwnd):
        return None
    exe, bundle, _shown = windows_mac.app_names(pid)
    return pid, bundle, exe


def _take_back(text: str, remove: str, hwnd, restore_clipboard: bool,
               submit: bool) -> bool:
    """`paste(remove=...)`: Backspaces over `remove`, then `text` if there is any.

    Every refusal says "not changed", `inject.paste`'s word for a correction that did
    not go in, and comes before the clipboard is touched when it can.
    """
    count = takeback.backspaces(remove)
    if count is None or count > takeback.TAKE_BACK_MAX:
        _warn("not changed: Flow cannot count its way back over those characters")
        return False
    aimed = _aimed_at(hwnd)
    helper = _live_helper(aimed=True) if aimed is not None else None
    if helper is None:
        _warn("not changed: Flow does not know which window that paste went to"
              if aimed is None else "not changed: the key helper is not running")
        return False
    if not text:
        helper_lock = getattr(helper, "_paste_lock", None) or contextlib.nullcontext()
        with _helper_paste_lock, helper_lock:
            return _helper_answer(helper.paste(aimed[0], back=count, window=int(hwnd), v=False),
                                  aimed[2], "not changed")
    return _paste_with_helper(helper, text, restore_clipboard, submit, aimed,
                              back=count, window=int(hwnd))


def _helper_answer(why: str | None, name: str, refused: str) -> bool:
    """A take-back with no paste after it: no clipboard was borrowed, so the answer is
    all there is to say."""
    if why is None:
        return True
    if why == "access":
        _warn(permission_note())
        return False
    reason = keys_mac.PASTE_REASONS.get(why) or f"the key helper said {why}"
    _warn(f"{refused}: {reason.format(name=name or 'that app')}")
    return False


def _paste_with_helper(helper, text: str, restore_clipboard: bool,
                       submit: bool, front: tuple[int, str, str] | None = None,
                       back: int = 0, window: int = 0) -> bool:
    """The Cmd-V, posted by the helper into the last app that was in front before Flow.

    **This is the focus answer docs/mac-plan.md asked for** (Phase 3, option (a)). The
    pill is a Tk window, and a click on it can make Python the frontmost app — at which
    point "paste into whatever is frontmost" pastes into Flow, and the `osascript` route
    can only refuse. The helper watches `NSWorkspace` activations and remembers the last
    app that was not Flow (`Helper.front`); the paste brings that app back to the front
    if it has to, checks it *is* in front, and only then presses the keys. A hold of the
    chord never moves the front at all, so there the bring-forward is a no-op.

    The terminal guard, the clipboard write-before-keystroke and the refusal sentences
    are the `osascript` route's, so the two cannot disagree about what is safe.
    """
    refused = "not changed" if back else "not pasted"
    pid, bundle, name = front or helper.front
    title = _window_title(window)
    text, hazard = prepare(text, name, bundle, title=title)
    if not text:
        _warn(f"{refused}: nothing left to paste")
        return False
    suppressed_submit = (
        submit and hosts_terminal(bundle, title=title) and ("\n" in text or "\r" in text)
    )
    if suppressed_submit:
        # Windows' `paste`: a terminal may be focused inside the editor, and Return
        # there would run every line. The paste goes in; the Return is the person's.
        submit = False
    # The pasteboard is the helper's (NSPasteboard): every type of what was there is
    # kept, not only text, and put back only while nobody has copied since.
    helper_lock = getattr(helper, "_paste_lock", None) or contextlib.nullcontext()
    with _helper_paste_lock, helper_lock:
        if helper.clipboard("clip", 1 if restore_clipboard else 0,
                            base64.b64encode(text.encode("utf-8")).decode("ascii")) is not None:
            _warn(f"{refused}: could not take the clipboard")
            return False
        if hazard:
            _warn(f"{refused}: {hazard} - the text is on the clipboard, so Cmd-V is yours")
            helper.clipboard("forget")
            return False
        options = {"window": window} if window else {}
        if back:
            options["back"] = back
        why = helper.paste(pid, submit=submit, **options)
        if why is None or why == "submit":
            if why == "submit":
                _warn("pasted, but not submitted: the window changed after the paste")
            elif suppressed_submit:
                _warn(f"pasted, but not submitted: {name or 'that editor'} may have a terminal "
                      "focused, and Return would run every line - press it yourself")
            if restore_clipboard:
                helper.clipboard("restore", HELPER_RESTORE_MS)
            return True
        helper.clipboard("forget")
        if why == "access":
            _warn(permission_note())
            return False
        reason = keys_mac.PASTE_REASONS.get(why) or f"the key helper said {why}"
        _warn(f"{refused}: {reason.format(name=name or 'that app')}"
              " - the text is on the clipboard, so Cmd-V puts it in")
        return False


def paste(
    text: str,
    *,
    hwnd: int | None = None,
    restore_clipboard: bool = True,
    submit: bool = False,
    remove: str = "",
) -> bool:
    """Put `text` on the clipboard and send Cmd-V to the app you were working in.

    `hwnd` is a window number (`flow.windows_mac`, 2026-12-09): the paste goes to the app
    that owns it, which is what a pinned paste needs. With no such window, the target is
    the helper's last non-Flow app when the helper is running, and whatever is frontmost
    when it is not.

    `remove` is a correction after a Type paste (decisions.md 2026-09-23): the tail of
    Flow's own last paste to take back first, counted by Windows' rule
    (`takeback.backspaces`), and posted by the helper in the same command as the Cmd-V
    only while window `hwnd` is the one in front. `text` may then be empty, which takes
    back and pastes nothing. The caller has already made sure nobody typed or clicked
    since (`MacHotkeys.hook`); it needs the helper, because only it can post the keys
    next to the check.

    **The clipboard is written before the keystroke is attempted**, deliberately, and it
    is the same decision `inject.py` made: if the keystroke is refused, the text is still
    somewhere the user can reach with their own Cmd-V.
    """
    if remove:
        return _take_back(text, remove, hwnd, restore_clipboard, submit)
    if not text:
        return False
    aimed = _aimed_at(hwnd)
    if hwnd not in (None, 0) and aimed is None:
        helper = _live_helper(False)
        if helper is not None:
            try:
                from . import windows_mac as _wm  # noqa: PLC0415

                flow_owned = bool(_wm.owned_by_flow(hwnd))
            except Exception:
                flow_owned = False
            if flow_owned:
                _warn("not pasted: Flow had the focus, not the window you were aiming at")
                return False
            clean = landing.strip_unsafe_controls(text)
            if not clean:
                _warn("not pasted: nothing left to paste")
                return False
            helper_lock = getattr(helper, "_paste_lock", None) or contextlib.nullcontext()
            with _helper_paste_lock, helper_lock:
                copied = helper.clipboard(
                    "clip", 0, base64.b64encode(clean.encode("utf-8")).decode("ascii")
                ) is None
            if copied:
                _warn("not pasted: the target window is no longer available"
                      " - the text is on the clipboard, so Cmd-V puts it in")
            else:
                _warn("not pasted: the target window is no longer available")
            return False
    helper = _live_helper(aimed is not None)
    if helper is not None:
        return _paste_with_helper(helper, text, restore_clipboard, submit, aimed,
                                  window=int(hwnd) if aimed else 0)
    return _paste_with_osascript(text, restore_clipboard, submit)


# The pid of the last app in front that was not Flow, as the pill keeps it
# (`CompactPill.mac_last_front`), or None when no pill has said. Set by the pill rather
# than imported from it, so this module stays free of Tk.
last_front = None
# Long enough for an activation the window server has accepted to show in System Events'
# answer; a human cannot type into the app in this time anyway.
GIVE_BACK_SETTLE_SEC = 0.15


def _give_back() -> bool:
    """Flow is in front (a click on the pill): hand the front back to the app before it.

    The helper route does this itself; this is the same answer for the `osascript` route
    (no Swift toolchain, so no helper), and `ui.mac_activate` needs no permission. True
    only when an activation was asked for, so the caller asks System Events again.
    """
    pid = 0
    try:
        pid = int(last_front() or 0) if callable(last_front) else 0
    except Exception:
        pid = 0
    if not pid:
        return False
    try:
        from .ui import mac_activate
    except Exception:
        return False
    if not mac_activate(pid):
        return False
    time.sleep(GIVE_BACK_SETTLE_SEC)
    return True


def _paste_with_osascript(text: str, restore_clipboard: bool, submit: bool) -> bool:
    """The System Events route: what `paste` did before the helper existed, unchanged
    but for the clipboard bookkeeping (`_borrow`, `_release`) and -1743.

    **It cannot restore focus**, and that is the reason the helper route is preferred:
    when the pill has taken the front (a click on it), the frontmost app *is* Flow, and
    the only safe answer here is the refusal below.
    """
    with _osascript_paste_lock:
        # Asked before anything is touched, so the refusal costs no clipboard — and asked
        # *once*, because the answer decides both whether to paste at all and what to paste.
        query_ok, name, bundle, query_err = _query_frontmost()
        if query_ok and name.lower() in FLOW_NAMES and _give_back():
            query_ok, name, bundle, query_err = _query_frontmost()
        if not query_ok or (not name and not bundle):
            clean = landing.strip_unsafe_controls(text)
            if not clean:
                _warn("not pasted: nothing left to paste")
                return False
            copied = _write(clean)
            _release()
            if automation_denied(query_err):
                _warn(automation_note())
            elif denied(query_err):
                _warn(permission_note())
            else:
                suffix = " - the text is on the clipboard, so Cmd-V puts it in" if copied else ""
                _warn(f"not pasted: {query_err or 'could not identify the frontmost window'}{suffix}")
            return False
        if name.lower() in FLOW_NAMES:
            _warn(f"not pasted: {name} had the focus, not the window you were aiming at")
            return False

        title = ""
        try:
            raw_wid = windows_mac.foreground_hwnd()
            if isinstance(raw_wid, int) and not isinstance(raw_wid, bool) and raw_wid:
                title = _window_title(raw_wid)
        except Exception:
            title = ""

        # P7's guarantee, on the platform that had none: a draft ending in a newline does not
        # paste into a shell, it runs. Classified before the clipboard is touched, the same
        # order `inject.paste` uses and for the same reason.
        text, hazard = prepare(text, name, bundle, title=title)
        if not text:
            _warn("not pasted: nothing left to paste")
            return False

        # The bundle id (or unbundled process name) is about to be spelled into AppleScript
        # source, so it is checked before anything is touched.
        if bundle and not _safe_bundle(bundle):
            _warn(f"not pasted: Flow could not identify {name or 'the window in front'} "
                  "safely enough to aim at it")
            return False
        if not bundle and not _SAFE_NAME_RE.match(name):
            _warn(f"not pasted: Flow could not identify {name or 'the window in front'} "
                  "safely enough to aim at it")
            return False

        suppressed_submit = (
            submit and hosts_terminal(bundle, title=title) and ("\n" in text or "\r" in text)
        )
        if suppressed_submit:
            submit = False

        previous = _borrow(restore_clipboard)
        if not _write(text):
            return False

        if hazard:
            # Refused after the clipboard write, and that write is the whole recovery: the
            # Cmd-V Flow declines to synthesise is the one the user can press deliberately.
            # `inject.paste`'s reasoning, word for word. No restore, for the same reason —
            # it would take away the thing the hand needs.
            _warn(f"not pasted: {hazard} - the text is on the clipboard, so Cmd-V is yours")
            _release()
            return False

        # One script rather than two calls: each `osascript` is a process launch, and the gap
        # between a Cmd-V and a Return is exactly where another window could come forward and
        # take the Return.
        #
        # And the target is asked again *inside* that script, because the question above was
        # asked two process launches ago (`pbpaste`, `pbcopy`) and its answer decided the
        # payload. A window that came forward in between would receive a paste prepared for
        # somebody else — the newline kept for an editor, landing in a terminal. Same check
        # `inject.resolve` makes on Windows, done where no further launch can separate it
        # from the keystroke. 9001 means nothing was pasted; 9002 is the same question asked
        # again before the Return, after the paste did land.
        guard = _guard(bundle, 9001, name=name)
        keys = [*guard, 'keystroke "v" using command down']
        if submit:
            # `key code 36` is Return. Spelled as a code because `keystroke return` sends the
            # character, and an app that tells them apart gets a newline instead of a send.
            # The delay lets the paste land first — without it both events arrive in the same
            # turn of the target's run loop and the Return can win.
            keys += ["delay 0.05", *_guard(bundle, 9002, name=name), "key code 36"]
        script = chr(10).join(['tell application "System Events"', *keys, "end tell"])
        ok, reason = _run(["/usr/bin/osascript", "-e", script])
        if not ok:
            if "9002" in reason:
                # The text is in the window; only the Return was declined. Not "not pasted",
                # which would send the user looking for text already in front of them.
                _warn("pasted, but not submitted: the window changed after the paste")
                if restore_clipboard:
                    _restore_later(previous)
                return True
            _release()
            if "9001" in reason:
                _warn("not pasted: the target window changed before Send"
                      " - the text is on the clipboard, so Cmd-V puts it in")
                return False
            if automation_denied(reason):
                _warn(automation_note())
            else:
                _warn(permission_note() if denied(reason) else f"not pasted: {reason}")
            return False

        if suppressed_submit:
            _warn(f"pasted, but not submitted: {name or 'that editor'} may have a terminal "
                  "focused, and Return would run every line - press it yourself")
        if restore_clipboard:
            _restore_later(previous)
        return True
