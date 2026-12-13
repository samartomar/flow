"""Cohesive page services behind Home's public API router."""

from __future__ import annotations

from . import api as _api
from .services import SERVICES
from .services import refine as _refine
from .services.today import TodayService
from .services.notes import NotesService  # noqa: F401 - self-registering compatibility import
from .services.dictate import DictateService
from .services.onboarding import OnboardingService
from .services.ask import AskService
from .services.settings import SettingsService


from .services.history import HistoryService


@SERVICES.register
class FlowWindowService:
    METHODS = ('open_flow_window',)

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
        self.api._call(lambda: window.open(tab, item))
        return {"ok": True}

# Home's API imports this module after its utility namespace is complete.
globals().update({name: value for name, value in vars(_api).items()
                  if name not in {"Api", "_page_services"}})
