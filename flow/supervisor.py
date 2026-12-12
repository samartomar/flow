"""The launcher's crash loop: one silent restart, then Stopped (R4)."""

from __future__ import annotations

MIN_RUNTIME_SEC = 30.0
CRASH_WINDOW_SEC = 600.0


def run_supervised(start_process, monotonic, on_stopped, notify) -> int:
    """Run child processes through the decided crash timing.

    ``start_process`` returns an object with ``wait()``. The launcher owns all
    process and OS details; this loop owns only restart history and timing.
    """
    crashes: list[float] = []
    while True:
        started = monotonic()
        process = start_process()
        status = int(process.wait())
        if status == 0:
            return status
        ended = monotonic()
        crashes = [at for at in crashes if ended - at <= CRASH_WINDOW_SEC]
        crashes.append(ended)
        may_restart = ended - started >= MIN_RUNTIME_SEC and len(crashes) == 1
        if may_restart:
            continue
        on_stopped(status)
        notify("core_crashed")
        return status
