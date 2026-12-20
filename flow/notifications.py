"""Once-per-cause OS notification decisions; backends own the OS APIs."""

from __future__ import annotations


class Notifications:
    def __init__(self, backend) -> None:
        self.backend = backend
        self.active: set[str] = set()

    def sync(self, snapshot: dict) -> None:
        """Notify level 4, plus R4's stopped crash, and withdraw fixed causes."""
        current = {
            failure["code"]: failure
            for failure in snapshot.get("failures", ())
            if failure.get("level") == 4 or failure.get("code") == "core_crashed"
        }
        for code in sorted(self.active - set(current)):
            self.backend.withdraw(code)
            self.active.discard(code)
        for code, failure in current.items():
            if code not in self.active:
                self.backend.notify(failure)
                self.active.add(code)
