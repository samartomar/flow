"""Session-wide ownership of the Flow desktop and its reopen requests.

Win32 objects on Windows (`DesktopLaunch`); `flock` and a request file elsewhere
(`PosixDesktopLaunch`). `for_this_platform` picks.
"""

import ctypes
import mmap
import os
import struct
from contextlib import ExitStack
from ctypes import wintypes


class DesktopLaunch:
    def __init__(self, name: str = r"Local\SamarTomar.Flow") -> None:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateEventW
        create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        create.restype = wintypes.HANDLE
        self._signal = kernel.SetEvent
        self._signal.argtypes = (wintypes.HANDLE,)
        self._signal.restype = wintypes.BOOL
        self._wait = kernel.WaitForSingleObject
        self._wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self._wait.restype = wintypes.DWORD
        self._close = kernel.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        self._close.restype = wintypes.BOOL

        mutex = kernel.CreateMutexW
        mutex.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        mutex.restype = wintypes.HANDLE
        self._release = kernel.ReleaseMutex
        self._release.argtypes = (wintypes.HANDLE,)
        self._release.restype = wintypes.BOOL

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._allow_foreground = user32.AllowSetForegroundWindow
        self._allow_foreground.argtypes = (wintypes.DWORD,)
        self._allow_foreground.restype = wintypes.BOOL
        # Open the signal before the mutex so a repeat launch can queue a
        # reopen even if the first launch has yet to build its window.
        with ExitStack() as resources:
            self._event = create(None, False, False, name + ".OpenHome")
            if not self._event:
                raise ctypes.WinError(ctypes.get_last_error())
            resources.callback(self._close, self._event)
            self._owner = resources.enter_context(mmap.mmap(-1, 4, tagname=name + ".Owner"))
            running = mutex(None, True, name + ".Running")
            error = ctypes.get_last_error()
            if not running:
                raise ctypes.WinError(error)
            resources.callback(self._close, running)
            self._running = running
            self.primary = error != 183  # ERROR_ALREADY_EXISTS
            if self.primary:
                struct.pack_into("I", self._owner, 0, os.getpid())
            self._resources = resources.pop_all()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        if self.primary:
            self._release(self._running)
        self._resources.close()

    def _take_over_if_idle(self) -> bool:
        # WAIT_OBJECT_0 or WAIT_ABANDONED means the previous owner has quit.
        if self._wait(self._running, 0) not in (0, 0x80):
            return False
        self.primary = True
        struct.pack_into("I", self._owner, 0, os.getpid())
        return True

    def reopen(self) -> bool:
        """True if sent to the running app, False if this launch took over."""
        if self._take_over_if_idle():
            return False
        # The launch from Explorer can give the existing Flow process its
        # foreground permission. If Windows denies it, the request still runs.
        owner, = struct.unpack_from("I", self._owner)
        if owner:
            self._allow_foreground(owner)
        if not self._signal(self._event):
            raise ctypes.WinError(ctypes.get_last_error())
        return not self._take_over_if_idle()

    def requested(self) -> bool:
        # WAIT_OBJECT_0 means a request arrived. Reading it resets the event.
        return self._wait(self._event, 0) == 0


class PosixDesktopLaunch:
    """`DesktopLaunch` for macOS (and any POSIX desktop): one Flow per user, and a second
    launch that opens the first one's Home instead of starting another.

    **Why it is needed.** Without it a Mac starts a second Flow beside the first: two
    pills, two microphones open on one device, two decoders loaded (two Parakeet helpers
    is ~2 GB of the Mac's memory), and two histories appending to one file. Windows has
    had this since v0.8.4; nothing about the reason is Windows-specific.

    **How.** The same three parts as the Win32 one, from POSIX pieces:

    - *the running mutex* is `flock(LOCK_EX | LOCK_NB)` on `~/.flow/desktop.lock`. The
      kernel releases a `flock` when the process ends for any reason, a crash and a
      `kill -9` included, so a lock is never left behind by a Flow that is gone - which
      is the property the Win32 mutex's WAIT_ABANDONED gives, without a stale-pid check;
    - *the owner's pid* is written into that file, for whoever wants to read it;
    - *the reopen event* is a file beside it, `desktop.open`: a second launch creates
      it, and `requested()` - which `__main__` already polls - consumes it.

    Same interface as `DesktopLaunch`: a context manager with `primary`, `reopen()` and
    `requested()`, so the caller's branch is the only thing that has to know which.
    """

    def __init__(self, folder=None) -> None:
        import fcntl
        from pathlib import Path

        self._fcntl = fcntl
        self.folder = Path(folder) if folder is not None else Path.home() / ".flow"
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock_path = self.folder / "desktop.lock"
        self.request_path = self.folder / "desktop.open"
        # "a+" and not "w": opening for writing would truncate the running owner's pid
        # before this launch has found out whether it is the owner.
        self._file = open(self.lock_path, "a+", encoding="utf-8")
        self.primary = self._try_lock()

    def _try_lock(self) -> bool:
        try:
            self._fcntl.flock(self._file.fileno(), self._fcntl.LOCK_EX | self._fcntl.LOCK_NB)
        except OSError:
            return False
        self._file.seek(0)
        self._file.truncate()
        self._file.write(f"{os.getpid()}\n")
        self._file.flush()
        # A request left by a launch that raced the previous owner's exit is not this
        # Flow's to honour: it opens Home anyway if that is what it was started with.
        self._consume()
        return True

    def _consume(self) -> bool:
        try:
            self.request_path.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        try:
            if self.primary:
                self._fcntl.flock(self._file.fileno(), self._fcntl.LOCK_UN)
        finally:
            self._file.close()

    def reopen(self) -> bool:
        """True if sent to the running app, False if this launch took over."""
        if self._try_lock():
            self.primary = True
            return False
        try:
            flags = os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self.request_path, flags, 0o600)
            os.close(fd)
        except OSError:
            return False
        # The owner may have quit between the lock check and the touch: then nobody will
        # read the request, and this launch is the one that should run.
        if self._try_lock():
            self.primary = True
            return False
        return True

    def requested(self) -> bool:
        """Whether a second launch asked for Home since the last call. Consumes it."""
        return self.primary and self._consume()


def for_this_platform():
    """The single-instance guard for this OS: Win32's, or the POSIX one elsewhere."""
    import sys

    if sys.platform == "win32":
        return DesktopLaunch()
    return PosixDesktopLaunch()
