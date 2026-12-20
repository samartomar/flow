"""One mouse or headset button as a Dictate or Ask hold, on either OS."""

from __future__ import annotations


class ButtonHold:
    """The chord surface for a native `b`/`B` button-down/up stream."""

    def __init__(self, presses, button: str, *, action: str = "talk",
                 warm_action: str = "warm", end_action: str = "talk-end",
                 gesture: str | None = None, toggle_action: str = "toggle") -> None:
        self.presses = presses
        self.button = button
        self.action = action
        self.warm_action = warm_action
        self.end_action = end_action
        self.toggle_action = toggle_action
        self.gesture = gesture if gesture in ("hold", "toggle") else "hold"
        self.installed = False
        self.mods = frozenset()
        self.riders = []
        self.trace = None
        self._down = False

    def start(self, _timeout: float = 2.0) -> bool:
        self.installed = True
        return True

    def stop(self) -> None:
        self.installed = False
        if self._down:
            self._down = False
            if self.gesture != "toggle":
                if self.trace is not None:
                    self.trace("chord", effect="stop", armed=False, talking=False)
                self.presses.put(self.end_action)

    def describe(self) -> str:
        return self.button

    def feed(self, kind: str, name: str | None = None) -> None:
        if not self.installed or name != self.button:
            return
        if kind == "b" and not self._down:
            self._down = True
            if self.gesture == "toggle":
                if self.trace is not None:
                    self.trace("chord", effect="idle", armed=True, talking=False)
            else:
                if self.trace is not None:
                    self.trace("chord", effect="start", armed=True, talking=True)
                self.presses.put(self.warm_action)
                self.presses.put(self.action)
        elif kind == "B" and self._down:
            self._down = False
            if self.gesture == "toggle":
                if self.toggle_action:
                    if self.trace is not None:
                        self.trace("chord", effect="latch", armed=False, talking=False)
                    self.presses.put(self.toggle_action)
            else:
                if self.trace is not None:
                    self.trace("chord", effect="stop", armed=False, talking=False)
                self.presses.put(self.end_action)


def button_hold(presses, button: str, *, ask: bool = False,
                gesture: str | None = None) -> ButtonHold:
    return ButtonHold(
        presses,
        button,
        action="ask" if ask else "talk",
        end_action="ask-end" if ask else "talk-end",
        gesture=gesture,
        toggle_action="ask-toggle" if ask else "toggle",
    )
