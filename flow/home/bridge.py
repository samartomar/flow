"""The one way Flow Home's threads touch the session: posted to its thread, and waited on.

The session is driven from one thread by the pull contract both surfaces follow, and it
is not thread-safe. Flow Home's requests arrive on the HTTP server's threads, so every
read of live state and every change goes through `Session.post` and is run by the next
frame's `pump_results`. The request thread waits on the answer here.
"""

from __future__ import annotations

import threading

#: How long a request waits for the pill's next frame. Frames are 30 ms apart, so this
#: is dozens of frames of slack; past it the pill is not pumping at all — a native menu's
#: modal loop, a design switch rebuilding the window — and the page is told to try again
#: rather than left hanging on a socket.
CALL_TIMEOUT_SEC = 2.0


class Busy(Exception):
    """The session did not run the call in time."""


class Bridge:
    """Run a function on the session's thread and hand its answer back.

    `post` is `Session.post`, or anything with its shape — the tests and the demo pass a
    queue they drain by hand, which is the whole reason this takes a function rather
    than a session.
    """

    def __init__(self, post, *, session_thread_id: int | None = None) -> None:
        self._post = post
        self._session_thread_id = session_thread_id
        self._closed = threading.Event()
        self._cond = threading.Condition()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def close(self) -> None:
        """Abort any waiting callers and prevent future queued calls from running."""
        self._closed.set()
        with self._cond:
            self._cond.notify_all()

    def call(self, fn, timeout: float = CALL_TIMEOUT_SEC, *,
             cancelled: threading.Event | None = None):
        """`fn()`, run on the session's thread. Its exception is re-raised here.

        Fails fast if called re-entrantly from the session thread or after `close()`.
        If `cancelled` is provided and the caller times out, `cancelled` is set so a
        late-running closure skips non-idempotent execution.
        """
        caller_tid = threading.get_ident()
        if self._session_thread_id is not None and caller_tid == self._session_thread_id:
            raise RuntimeError("Bridge.call cannot be invoked re-entrantly from the session thread")
        if self._closed.is_set():
            raise Busy("Flow is closing")

        done = [False]
        abandoned = [False]
        box: dict = {}

        def run() -> None:
            run_tid = threading.get_ident()
            if run_tid != caller_tid and self._session_thread_id is None:
                self._session_thread_id = run_tid
            with self._cond:
                if abandoned[0] or self._closed.is_set() or (cancelled is not None and cancelled.is_set()):
                    done[0] = True
                    self._cond.notify_all()
                    return
            try:
                box["value"] = fn()
            except BaseException as exc:  # handed back to the caller, not swallowed
                box["error"] = exc
            finally:
                with self._cond:
                    done[0] = True
                    self._cond.notify_all()

        self._post(run)
        with self._cond:
            finished = self._cond.wait_for(
                lambda: done[0] or self._closed.is_set(), timeout=timeout)
            if not done[0]:
                abandoned[0] = True
                if cancelled is not None:
                    cancelled.set()
        if not done[0]:
            if self._closed.is_set():
                raise Busy("Flow is closing")
            raise Busy("Flow did not answer in time - it may be showing a menu")
        if "error" in box:
            raise box["error"]
        if "value" not in box:
            if cancelled is not None:
                cancelled.set()
            if self._closed.is_set():
                raise Busy("Flow is closing")
            raise Busy("Flow did not answer in time - it may be showing a menu")
        return box["value"]
