"""Open Flow Home as a window of its own, and bring an open one forward.

On Windows that window is Microsoft Edge in app mode: `--app=<url>` draws the page with
no tabs, no address bar and no browser chrome, and Edge ships with Windows 11 — so Flow
gets a real application window without a single new Python dependency (decisions.md
2026-09-22, "Flow Home"). Its own `--user-data-dir` under `~/.flow/home` keeps it apart
from the person's browsing: no extensions, no history mixed into theirs, no sign-in.

Without Edge, the same isolated window comes from another Chromium browser — Chrome, then
Brave, then Chromium — found where each installs itself on Windows, macOS and Linux. Only
when none is there does the page open in the default browser, and that is said rather
than done quietly: the address carries Home's token in its fragment, and the extensions of
somebody's everyday browser can read every page it opens (decisions.md 2026-11-08).
"""

from __future__ import annotations

import html
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from .. import fs_safe

#: Where Edge keeps this window's profile. Flow's own folder, so deleting `~/.flow`
#: removes it with everything else Flow wrote.
PROFILE_DIR = Path.home() / ".flow" / "home"

#: The first size the window opens at. Edge remembers where somebody moved it.
SIZE = (1200, 800)

#: What `launch` says it did. Truthy both, so a caller asking "did a window open?" still
#: gets a yes for either; `SHARED` is the one that has to be said out loud.
ISOLATED = "window"
SHARED = "browser"

#: What the person is told when only `SHARED` was possible. The pill shows it.
SHARED_NOTICE = ("Flow Home opened in your default browser - its extensions can see the "
                 "page. Install Edge or Chrome to keep it in a window of its own.")
if sys.platform == "darwin":
    # Safari is the Mac's default and has no app mode, so the remedy is Chrome first:
    # Edge is the Windows default and the less likely of the two to be on a Mac.
    SHARED_NOTICE = ("Flow Home opened in your default browser - its extensions can see "
                     "the page. Install Chrome or Edge to keep it in a window of its own.")

#: The other Chromium browsers, after Edge, by the name their profile folder takes and
#: where each puts itself. Chromium because `--app`, `--user-data-dir` and
#: `--disable-extensions` are Chromium's flags; Firefox has no equivalent of the first.
_WINDOWS = {  # (App Paths name, path under %ProgramFiles%, (x86) and %LOCALAPPDATA%)
    "chrome": ("chrome.exe", r"Google\Chrome\Application\chrome.exe"),
    "brave": ("brave.exe", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
    "chromium": (None, r"Chromium\Application\chrome.exe"),
}
_MACOS = {
    "edge": "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "chrome": "Google Chrome.app/Contents/MacOS/Google Chrome",
    "brave": "Brave Browser.app/Contents/MacOS/Brave Browser",
    "chromium": "Chromium.app/Contents/MacOS/Chromium",
}
_LINUX = {
    "edge": ("microsoft-edge", "microsoft-edge-stable"),
    "chrome": ("google-chrome", "google-chrome-stable"),
    "brave": ("brave-browser", "brave"),
    "chromium": ("chromium", "chromium-browser"),
}


def _edge_candidates() -> list[str]:
    """Where Edge lives, most authoritative first: the registry's App Paths, then the
    two install folders every current Edge uses."""
    found: list[str] = []
    if sys.platform == "win32":
        try:
            import winreg

            for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion"
                                              r"\App Paths\msedge.exe") as key:
                        value, _ = winreg.QueryValueEx(key, "")
                        if value:
                            found.append(value)
                except OSError:
                    continue
        except ImportError:
            pass
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                found.append(str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
    return found


def find_edge() -> str | None:
    """The path to msedge.exe, or None when this is not Windows or Edge is not there."""
    for path in _edge_candidates():
        if path and Path(path).is_file():
            return path
    return None


def _app_path(exe: str) -> str | None:
    """What the registry's App Paths says `exe` is, or None."""
    try:
        import winreg
    except ImportError:
        return None
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion"
                                      "\\App Paths\\" + exe) as key:
                value, _ = winreg.QueryValueEx(key, "")
                if value:
                    return value
        except OSError:
            continue
    return None


def _other_candidates() -> list[tuple[str, str]]:
    """Every other Chromium browser's likely path, as (name, path), in preference order:
    Edge where the platform has it outside Windows, then Chrome, Brave, Chromium."""
    found: list[tuple[str, str]] = []
    if sys.platform == "win32":
        bases = [b for b in (os.environ.get("ProgramFiles"),
                             os.environ.get("ProgramFiles(x86)"),
                             os.environ.get("LOCALAPPDATA")) if b]
        for name, (exe, rel) in _WINDOWS.items():
            if exe and (registered := _app_path(exe)):
                found.append((name, registered))
            found += [(name, str(Path(base) / rel)) for base in bases]
    elif sys.platform == "darwin":
        for name, rel in _MACOS.items():
            for apps in (Path("/Applications"), Path.home() / "Applications"):
                found.append((name, str(apps / rel)))
    else:
        # The agent CLIs' widened PATH (`refine.search_path`): a desktop launcher's PATH
        # is not the shell's. It is `base` unchanged off a Mac, so this is a no-op here
        # today; the Mac branch above needs no PATH, its browsers live at fixed bundles.
        from ..refine import search_path, trusted

        wide = search_path()
        for name, commands in _LINUX.items():
            found += [(name, path) for c in commands if (path := trusted(shutil.which(c, path=wide)))]
    return found


def find_browser() -> tuple[str, str] | None:
    """A Chromium browser to open Home's isolated window with, as (name, path): Edge
    first, then the others in `_other_candidates`' order. None when there is none."""
    edge = find_edge()
    if edge is not None:
        return "edge", edge
    for name, path in _other_candidates():
        if path and Path(path).is_file():
            return name, path
    return None


def profile_dir(name: str) -> Path:
    """Each browser's own profile folder. Edge keeps the one it always had; the others
    get a sibling, because one browser's profile is not another's to open."""
    return PROFILE_DIR if name == "edge" else PROFILE_DIR.with_name(f"home-{name}")


def edge_args(edge: str, url: str, profile: Path | None = None) -> list[str]:
    """The command line that opens `url` as an app window, for Edge or any Chromium
    browser. Its own function so the flags can be read — and tested — without starting
    a browser. The profile and `--disable-extensions` are the isolation: nothing the
    person installed into their own browser runs beside Home's token."""
    width, height = SIZE
    return [
        edge,
        f"--app={url}",
        f"--user-data-dir={profile or PROFILE_DIR}",
        f"--window-size={width},{height}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
    ]


_BOOTSTRAP_LOCK = threading.Lock()
_BOOTSTRAPS: set[Path] = set()


def cleanup_bootstraps() -> None:
    """Remove any pending local bootstrap redirect files after code redemption."""
    with _BOOTSTRAP_LOCK:
        paths = list(_BOOTSTRAPS)
        _BOOTSTRAPS.clear()
    for target in paths:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass


def _write_bootstrap(url: str, profile: Path) -> Path:
    """Write a 0600 local redirect page so the bearer token stays out of browser argv."""
    target = profile / "launch.html"
    escaped = html.escape(url, quote=True)
    content = (
        "<!doctype html><meta charset=\"utf-8\">"
        f"<meta http-equiv=\"refresh\" content=\"0;url={escaped}\">"
    )
    fs_safe.atomic_write_private(target, content)
    with _BOOTSTRAP_LOCK:
        _BOOTSTRAPS.add(target)
    return target


def launch(url: str, *, app_url: str | None = None) -> str:
    """Open `url` as a Flow Home window: `ISOLATED` when a Chromium browser was started
    with Home's own profile, `SHARED` when only the default browser could take it, and
    "" when nothing opened at all. Only the isolated window gets `app_url`."""
    browser = find_browser()
    if browser is not None:
        name, path = browser
        profile = profile_dir(name)
        try:
            fs_safe.ensure_private_dir(profile)
            target_url = app_url or url
            bootstrap = None
            if "code=" in target_url or "token=" in target_url:
                bootstrap = _write_bootstrap(target_url, profile)
                target_url = bootstrap.as_uri()
            flags = 0
            if sys.platform == "win32":
                # Edge must outlive a console Flow was started from, and must not
                # inherit it: its own process group, and no console window of its own.
                flags = (subprocess.CREATE_NEW_PROCESS_GROUP
                         | getattr(subprocess, "CREATE_NO_WINDOW", 0))
            subprocess.Popen(edge_args(path, target_url, profile), close_fds=True,
                             creationflags=flags, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _launched.add(str(profile))
            if bootstrap is not None:
                timer = threading.Timer(30.0, lambda p=bootstrap: p.unlink(missing_ok=True))
                timer.daemon = True
                timer.start()
            return ISOLATED
        except OSError:
            pass
    # The last resort, and a weaker one: the person's own browser, extensions and all.
    # Kept because a Home that cannot open is worse, but the caller says it happened.
    try:
        return SHARED if webbrowser.open(url) else ""
    except Exception:
        return ""


#: The profile folders `launch` opened a browser on, in this process. The Mac has no
#: window caption to find Home by without Screen Recording, so it finds the *browser*:
#: the one started with Home's own `--user-data-dir`, which nothing but Flow starts.
_launched: set[str] = set()


def _mac_browser_pids() -> list[int]:
    """The main process of each browser this process opened Home in, on a Mac.

    `pgrep -o` is the oldest match, which for Chromium is the browser process — its
    helpers inherit the flag and start after it. A profile no longer running answers
    nothing, which is how a window closed by hand stops being "open"."""
    pids: list[int] = []
    for profile in sorted(_launched):
        try:
            # `pgrep -f` reads an extended regex: a home folder with `+` or `(` in its
            # name would otherwise never match (review 2026-12-06).
            pattern = re.sub(r"([.\[\]()*+?{}|^$\\])", r"\\\1", f"--user-data-dir={profile}")
            cmd = ["/usr/bin/pgrep", "-o"]
            if hasattr(os, "getuid"):
                cmd.extend(["-u", str(os.getuid())])
            cmd.extend(["-f", "--", pattern])
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        if out.isdigit():
            pids.append(int(out))
    return pids


def _mac_activate(pid: int) -> bool:
    """Bring app `pid` to the front: `NSRunningApplication activateWithOptions:`, through
    the Objective-C runtime with ctypes (no dependency, R16). Asks for no permission —
    activating another app is what any app may do while it is itself in front, and Flow
    is: somebody has just used its menu."""
    import ctypes

    try:
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_int)(("objc_msgSend", objc))
        activate = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_ulong)(("objc_msgSend", objc))
        app = send(objc.objc_getClass(b"NSRunningApplication"),
                   objc.sel_registerName(b"runningApplicationWithProcessIdentifier:"), pid)
        if not app:
            return False
        # NSApplicationActivateAllWindows (1 << 0): its window, not only its menu bar.
        return bool(activate(app, objc.sel_registerName(b"activateWithOptions:"), 1))
    except (AttributeError, OSError):
        return False


def _home_windows(expected_title: str) -> list[int]:
    """Find this server's app windows by exact caption. Browser tabs have a suffix."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[int] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _lparam) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls, 64)
        if cls.value != "Chrome_WidgetWin_1":
            return True
        title = ctypes.create_unicode_buffer(128)
        user32.GetWindowTextW(hwnd, title, 128)
        if title.value == expected_title:
            found.append(hwnd)
        return True

    user32.EnumWindows(proc(visit), 0)
    return found


def focus(title: str) -> bool:
    """Bring an open Flow Home window to the front. True if one was found.

    Restored first if it was minimised. Windows may still refuse the foreground to a
    process the user did not just click — the window then flashes in the taskbar, which
    is the OS's own answer to "somebody wants your attention".
    """
    if sys.platform == "darwin":
        # Without this a second "Open Flow" opened a second window every time: the
        # caption search below is Win32, so `focus` answered False and `Home.open`
        # launched again — into the running browser, which obliges with another one.
        return any(_mac_activate(pid) for pid in _mac_browser_pids())
    found = _home_windows(title)
    if not found:
        return False
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = found[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def close_all(title: str) -> int:
    """Post a close to each app window for this server. Return the number matched.

    Called when Flow quits (owner's report, 2026-11-24: "Flow close but Open flow window
    remains open"). The window is a browser process Flow started and let go of, so it
    does not end with Flow; left open it could only say that Flow had quit. `WM_CLOSE`
    is posted, not sent, so a busy browser cannot hold Flow's exit, and it is the
    graceful close: the browser still saves where the window was.
    """
    if sys.platform == "darwin":
        # The owner's report, on the platform it was not fixed on: the browser was left
        # showing a Flow that had quit. SIGTERM is Chromium's orderly shutdown on a Mac —
        # the same "save and close" `WM_CLOSE` is below — and the process is one Flow
        # started on a profile nothing else uses, so nothing of the person's goes with it.
        pids = _mac_browser_pids()
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        for profile in list(_launched):
            try:
                (Path(profile) / "launch.html").unlink(missing_ok=True)
            except OSError:
                pass
        _launched.clear()
        return len(pids)
    found = _home_windows(title)
    if not found:
        return 0
    import ctypes

    user32 = ctypes.windll.user32
    for hwnd in found:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    return len(found)
