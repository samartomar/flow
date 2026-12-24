"""Flow Home: one window for everything that isn't talking (decisions.md 2026-09-22).

The pill is where somebody talks, and it never grows a setting. Everything else a
product has to offer — which speech model, which microphone, which shortcut, which
project Ask answers about, what Flow has heard and learned — lives here, in a window of
its own, instead of in command-line flags and files nobody should have to edit.

The window is HTML, served from this process on 127.0.0.1 (`server.py`) and shown in an
Edge app window (`window.py`); the page talks to `api.py`, and `api.py` talks to the
session only through `bridge.py`, on the session's own thread. The server does not start
until somebody opens the window, so a session that never does never listens on a port.
"""

from __future__ import annotations

import threading

from . import window
from .api import Api
from .bridge import Bridge
from .firstrun import FirstRun
from .models import ModelManager
from .server import HomeServer

#: The pages the window has, by the name the URL and the rail use. "start" is the first
#: run, which the rail does not list: it is opened once, by `__main__`, and left for good.
PAGES = ("home", "history", "notes", "dictate", "refine", "transforms", "voice", "styles", "ask",
         "answer-styles", "perspectives", "models", "settings", "start")
SETTINGS_SECTIONS = frozenset({"everyday", "microphone", "languages", "shortcuts", "speech",
                               "agent", "mac", "data", "updates"})


def _route(page: str, section: str | None = None) -> str:
    if page in ("ask", "notes") and section == "editor":
        return f"{page}/editor"
    if page == "settings" and section in SETTINGS_SECTIONS:
        return f"settings/{section}"
    return page


#: Maximum time `Home.open()` waits synchronously for window focus/launch on the UI thread.
OPEN_WAIT_SEC = 0.5


class Home:
    """Flow Home for one session: the window, its server, and what it can change."""

    def __init__(self, session, *, profile=None, hotkeys=None, lite: bool = False,
                 lexicon_path=None, trace_path=None) -> None:
        self.session = session
        self.profile = profile
        self.hotkeys = hotkeys
        self.lite = lite
        self.lexicon_path = lexicon_path
        self.trace_path = trace_path
        #: The pill on screen. Set by `__main__.build` every time a surface is built.
        self.surface = None
        self.build_choices: tuple[str, ...] = ()
        self.default_build = ""
        self.requested_build = ""
        self.bridge = Bridge(session.post)
        self.models = ModelManager(session, on_downloaded=self._downloaded)
        self.firstrun = FirstRun(profile.path.parent / "firstrun.json") \
            if profile is not None else None
        #: What the Voice page's listening tasks open instead of a real microphone, or
        #: None for the real one. The demo and the suite set it.
        self.mic_factory = None
        from .voice import VoiceTasks
        from .voicepacks import VoicePacks

        self.voice = VoiceTasks(self)
        #: Models ▸ Better voices: the two speech engines, added with a press, and
        #: Piper's voices downloaded (decisions.md 2026-09-23).
        self.packs = VoicePacks(session)
        from ..noca import NocaManager

        self.noca = NocaManager(profile=profile)
        self.api = Api(self)
        self._server: HomeServer | None = None
        self._opened_window = False
        self._lock = threading.Lock()
        self._navigate: str | None = None

    # -- the window ------------------------------------------------------------

    def _state_lock(self) -> threading.Lock:
        lock = getattr(self, "_lock", None)
        if lock is None:
            lock = self._lock = threading.Lock()
        return lock

    def server(self) -> HomeServer:
        """The server, started the first time it is needed."""
        with self._state_lock():
            if self._server is None:
                server = HomeServer(self.api.handle, on_auth=window.cleanup_bootstraps)
                server.start()
                from ..recovery import save_connection

                save_connection(self.profile, server)
                self._server = server
            return self._server

    def url(self, page: str = "home", *, section: str | None = None) -> str:
        server = self.server()
        page = page if page in PAGES else "home"
        route = _route(page, section)
        selected = f"&section={section}" if route != page else ""
        code = server.issue_auth_code()
        return f"{server.origin}/#code={code}&page={page}{selected}"

    def open(self, page: str = "home", *, section: str | None = None) -> str:
        """Open the window at `page`, or bring the open one forward there.

        Returns "" when a window is on its way, or a sentence saying why not — which the
        pill shows, because a menu row that silently does nothing is the failure this
        product is being rebuilt to stop.
        """
        from .models import warm_gpu

        # Native menu commands carry the whole route in one argument.
        if page.startswith("settings/") and page[9:] in SETTINGS_SECTIONS:
            page, section = page.split("/", 1)
        page = page if page in PAGES else "home"
        route = _route(page, section)
        selected = f"&section={section}" if route != page else ""
        try:
            server = self.server()
        except OSError as exc:
            return f"Flow Home could not start: {exc}"
        warm_gpu()
        link = _app_link()
        if link is not None:
            # Under Flow.app, Home is a window of the app's own (WKWebView), not a
            # browser: a Mac app's settings live in the app (Mac parity slice 4).
            url = self.url(page, section=section)
            with self._state_lock():
                if self._opened_window:
                    self._navigate = route
                self._opened_window = True
            link.emit("home", url.replace("/#", f"/?{server.window_query}#", 1))
            return ""
        console_url = f"{server.origin}/#page={page}{selected}"
        done = threading.Event()
        result_box = [""]

        def work() -> None:
            try:
                with self._state_lock():
                    opened = self._opened_window
                if opened and window.focus(server.window_title):
                    # A minimized browser can pause polling. Use its window to decide
                    # whether to reopen, then navigate when polling resumes.
                    with self._state_lock():
                        self._navigate = route
                    result_box[0] = ""
                    return
                url = self.url(page, section=section)
                app_url = url.replace("/#", f"/?{server.window_query}#", 1)
                how = window.launch(url, app_url=app_url)
                if how == window.ISOLATED:
                    with self._state_lock():
                        self._opened_window = True
                if how == window.SHARED:
                    # Opened, but not apart from the person's browsing: said on the pill and
                    # the console, not left for somebody to notice (decisions.md 2026-11-08).
                    print(f"Flow Home: {window.SHARED_NOTICE}", flush=True)
                    result_box[0] = window.SHARED_NOTICE
                    return
                if how:
                    result_box[0] = ""
                    return
                # Print only the origin/page on console — never leak the bearer token.
                print(f"Flow Home: {console_url}", flush=True)
                result_box[0] = (
                    f"could not open a window - Flow Home's address is on the console ({server.origin})"
                )
            finally:
                done.set()

        threading.Thread(target=work, daemon=True, name="home-open").start()
        if done.wait(OPEN_WAIT_SEC):
            return result_box[0]
        return ""

    def take_navigate(self) -> str | None:
        """The page or Settings section an open window should move to, once."""
        with self._state_lock():
            page, self._navigate = self._navigate, None
            return page

    def close(self) -> None:
        from .api import cancel_pick_folder

        if getattr(self, "sync", None):
            self.sync.close()
        if getattr(self, "noca", None) is not None:
            self.noca.close()
        self.api.catalog.close()
        cancel_pick_folder()
        if getattr(self, "bridge", None) is not None:
            self.bridge.close()
        # Stop and bound-join every voice worker so mic streams close before teardown.
        self.voice.stop_all()
        with self._state_lock():
            server, self._server = self._server, None
            opened_window, self._opened_window = self._opened_window, False
        if server is not None:
            link = _app_link()
            if opened_window and link is not None:
                link.emit("home-close")
            elif opened_window:
                try:
                    window.close_all(server.window_title)
                except OSError:
                    pass
            try:
                server.stop()
            except Exception:
                pass

    # -- downloads that finish after the page asked -------------------------------

    def stage_build(self, key: str) -> None:
        """Called on the session thread. Only the most recent request can activate."""
        from .. import parakeet
        from .models import BY_VARIANT

        previous = self.requested_build
        if previous and previous != key and previous in BY_VARIANT:
            self.models.downloads.cancel(BY_VARIANT[previous].name)
        result = self.session.engine_switch() or {}
        repair = result.get("state") == "failed" and result.get("variant") == key
        self.requested_build = key
        self.session.cancel_engine_switch()
        spec = BY_VARIANT.get(key)
        if spec is None:
            return
        if reason := parakeet.missing_runtime(key):
            self.session.fail_build(key, reason)
        elif parakeet.model_present(key) and not repair:
            self.session.set_engine("parakeet", key)
        else:
            self.models.downloads.start(spec, then_use="build", repair=repair)

    def cancel_build(self) -> None:
        from .models import BY_VARIANT

        if self.requested_build and self.requested_build in BY_VARIANT:
            self.models.downloads.cancel(BY_VARIANT[self.requested_build].name)
        self.requested_build = ""
        self.session.cancel_engine_switch()

    def recover_on_cpu(self) -> None:
        """An unusable GPU can fall back to CPU when there is no working recognizer."""
        from .. import parakeet

        key = self.requested_build
        if (not parakeet.is_gpu(key) or self.default_build != key
                or self.session.engine_variant != key or self.session.asr.loaded):
            return
        fallback, choices = parakeet.language_choices("", key, use_cache=False)
        if fallback in choices:
            self.build_choices = choices
            self.default_build = fallback
            self.stage_build(fallback)

    def _downloaded(self, job) -> None:
        """A model somebody chose before it was here has arrived: use it now.

        Runs on the download's thread, so the swap is posted rather than waited on — the
        session applies it at its next frame, and the page sees it at its next poll.
        """
        from .models import SPECS

        with self.models.downloads._lock:
            then_use = job.then_use
        if then_use == "build":
            spec = SPECS.get(job.name)
            if spec is None:
                return
            key = spec.variant

            def activate() -> None:
                if (self.requested_build == key
                        and self.models.downloads.jobs().get(job.name) is job):
                    self.session.set_engine("parakeet", key)

            self.session.post(activate)
            return
        if then_use == "engine":
            spec = SPECS.get(job.name)
            variant = getattr(spec, "variant", "") or None

            def activate_engine() -> None:
                # A newer choice may have arrived while this waited for a frame.
                with self.models.downloads._lock:
                    still_engine = job.then_use == "engine"
                if still_engine:
                    self.session.set_engine("parakeet", variant)

            self.session.post(activate_engine)
            return

    def models_ready(self) -> bool:
        from .. import parakeet

        key = self.default_build or getattr(self.session.asr, "variant", "")
        return not key or parakeet.model_present(key)


__all__ = ["Home", "PAGES"]


def _app_link():
    """Flow.app's link, when this core runs under it (`mac_app.current`)."""
    from .. import mac_app  # noqa: PLC0415 - a Mac-only module, imported on use

    return mac_app.current
