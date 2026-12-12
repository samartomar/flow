"""One mouse or headset button as a Dictate or Ask hold, on either OS."""

from __future__ import annotations


class ButtonHold:
    """The chord surface for a native `b`/`B` button-down/up stream."""

    def __init__(self, presses, button: str, *, action: str = "talk",
                 warm_action: str = "warm", end_action: str = "talk-end") -> None:
        self.presses = presses
        self.button = button
        self.action = action
        self.warm_action = warm_action
        self.end_action = end_action
        self.gesture = "hold"
        self.installed = False
        self.mods = frozenset()
        self.riders = []
        self._down = False

    def start(self, _timeout: float = 2.0) -> bool:
        self.installed = True
        return True

    def stop(self) -> None:
        self.installed = False
        self._down = False

    def describe(self) -> str:
        return self.button

    def feed(self, kind: str, name: str | None = None) -> None:
        if name != self.button:
            return
        if kind == "b" and not self._down:
            self._down = True
            self.presses.put(self.warm_action)
            self.presses.put(self.action)
        elif kind == "B" and self._down:
            self._down = False
            self.presses.put(self.end_action)


def button_hold(presses, button: str, *, ask: bool = False) -> ButtonHold:
    return ButtonHold(
        presses,
        button,
        action="ask" if ask else "talk",
        end_action="ask-end" if ask else "talk-end",
    )
