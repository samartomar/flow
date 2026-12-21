"""Cohesive page services behind Home's public API router."""

from __future__ import annotations

from . import api as _api
from .api import ApiError
from .editor import editor_action
from .services import SERVICES, call_mutating
from .services import refine as _refine
from .services import transforms as _transforms
from .services.today import TodayService
from .services.notes import NotesService  # noqa: F401 - self-registering compatibility import
from .services.dictate import DictateService
from .services.onboarding import OnboardingService
from .services.ask import AskService
from .services.settings import SettingsService


from .services.history import HistoryService


@SERVICES.register
class FlowWindowService:
    METHODS = ('open_flow_window', 'flow_editor')

    def __init__(self, api) -> None:
        self.api = api

    def open_flow_window(self, body: dict) -> dict:
        tab = body.get("tab")
        item = body.get("item", "")
        if tab not in ("notes", "conversations") or not isinstance(item, str):
            raise ApiError("choose Notes or Conversations")
        window = getattr(self.api.home, "flow_window", None)
        if window is None:
            raise ApiError("the Flow window is not available in this session")
        def show():
            if body.get("inline") is True and getattr(window, "view", None) is not None:
                if window.capture_mode:
                    raise ApiError("Finish recording first")
                window.in_home = True
                window.compact = False
                window.open(tab, item)
                return {"ok": True, "editor": window.library_mode}
            window.open(tab, item)
            return {"ok": True}
        return call_mutating(self.api, show)

    def flow_editor(self, body: dict) -> dict:
        window = getattr(self.api.home, "flow_window", None)
        if window is None or not getattr(window, "view", None):
            raise ApiError("The Flow editor is unavailable")
        if body.get("action") == "pick-workspace":
            # Run the modal chooser off the UI thread. Choosing alone never switches.
            return {"path": _api.pick_folder()}
        try:
            mutating = body.get("action", "read") != "read"
            if mutating:
                return call_mutating(self.api, lambda: editor_action(window, body))
            return self.api._call(lambda: editor_action(window, body))
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        except (KeyError, OSError) as exc:
            raise ApiError("The Flow editor could not complete that request.") from exc
