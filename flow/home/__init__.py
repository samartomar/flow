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
        #: A model choice waiting on a download: (partial, final, device). Applied by
        #: `_downloaded` when the model it needs lands. See `Api.model_use`.
        self.pending_models: tuple | None = None
        #: Warm the session once the models it uses are all on this PC — set by the first
        #: run's Download, which fetches the models the session will use without pinning
        #: them in the profile, so it cannot ride on `pending_models`.
        self.warm_when_ready = False
        #: What `--engine auto` decided about the Parakeet GPU build for this launch:
        #: "use" (installed, running), "fetch" (Whisper until the background download
        #: lands) or "" (not on this path). Set by `__main__` from the same `_gpu_auto`
        #: that chose the engine, so the first run's model step cannot disagree with it.
        self.gpu_auto = ""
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
        self.api = Api(self)
        self._server: HomeServer | None = None
        self._opened_window = False
        self._lock = threading.Lock()
        self._navigate: str | None = None

    # -- the window ------------------------------------------------------------

    def server(self) -> HomeServer:
        """The server, started the first time it is needed."""
        with self._lock:
            if self._server is None:
                server = HomeServer(self.api.handle)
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
        return f"{server.origin}/#token={server.token}&page={page}{selected}"

    def open(self, page: str = "home", *, section: str | None = None) -> str:
        """Open the window at `page`, or bring the open one forward there.

        Returns "" when a window is on its way, or a sentence saying why not — which the
        pill shows, because a menu row that silently does nothing is the failure this
        product is being rebuilt to stop.
        """
        # Native menu commands carry the whole route in one argument.
        if page.startswith("settings/") and page[9:] in SETTINGS_SECTIONS:
            page, section = page.split("/", 1)
        page = page if page in PAGES else "home"
        route = _route(page, section)
        try:
            server = self.server()
        except OSError as exc:
            return f"Flow Home could not start: {exc}"
        link = _app_link()
        if link is not None:
            # Under Flow.app, Home is a window of the app's own (WKWebView), not a
            # browser: a Mac app's settings live in the app (Mac parity slice 4).
            if self._opened_window:
                self._navigate = route
            url = self.url(page, section=section)
            link.emit("home", url.replace("/#", f"/?{server.window_query}#", 1))
            self._opened_window = True
            return ""
        if self._opened_window and window.focus(server.window_title):
            # A minimized browser can pause polling. Use its window to decide
            # whether to reopen, then navigate when polling resumes.
            self._navigate = route
            return ""
        url = self.url(page, section=section)
        app_url = url.replace("/#", f"/?{server.window_query}#", 1)
        how = window.launch(url, app_url=app_url)
        if how == window.ISOLATED:
            self._opened_window = True
        if how == window.SHARED:
            # Opened, but not apart from the person's browsing: said on the pill and the
            # console, not left for somebody to notice (decisions.md 2026-11-08).
            print(f"Flow Home: {window.SHARED_NOTICE}", flush=True)
            return window.SHARED_NOTICE
        if how:
            return ""
        # The whole address, token and all, on the console — the one place long enough
        # for it — so a machine with no browser Flow can start is not a dead end.
        print(f"Flow Home: {url}", flush=True)
        return f"could not open a window - Flow Home's address is on the console ({server.origin})"

    def take_navigate(self) -> str | None:
        """The page or Settings section an open window should move to, once."""
        page, self._navigate = self._navigate, None
        return page

    def close(self) -> None:
        if getattr(self, "sync", None):
            self.sync.close()
        self.api.catalog.close()
        # A tuning or a check still listening gives the microphone back first; the
        # process is going, but a stream left open is a stream Windows shows as in use.
        self.voice.tune.cancel()
        self.voice.check.cancel()
        self.voice.listen.stop()
        self.voice.chain.cancel()
        with self._lock:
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
        if previous and previous != key:
            self.models.downloads.cancel(BY_VARIANT[previous].name)
        result = self.session.engine_switch() or {}
        repair = result.get("state") == "failed" and result.get("variant") == key
        self.requested_build = key
        self.session.cancel_engine_switch()
        if reason := parakeet.missing_runtime(key):
            self.session.fail_build(key, reason)
        elif parakeet.model_present(key) and not repair:
            self.session.set_engine("parakeet", key)
        else:
            self.models.downloads.start(BY_VARIANT[key], then_use="build", repair=repair)

    def cancel_build(self) -> None:
        from .models import BY_VARIANT

        if self.requested_build:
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
        choices = parakeet.qualified_builds("cpu")
        fallback = parakeet.preferred_build(english=key == "v2-gpu", cpu=True)
        if fallback in choices:
            self.build_choices = choices
            self.default_build = fallback
            self.stage_build(fallback)

    def _downloaded(self, job) -> None:
        """A model somebody chose before it was here has arrived: use it now.

        Runs on the download's thread, so the swap is posted rather than waited on — the
        session applies it at its next frame, and the page sees it at its next poll.
        """
        self.models.forget_scan()
        if self.warm_when_ready and self.models_ready():
            # The first run's models are all here: load them now, so the first thing
            # somebody says is not also the load.
            self.warm_when_ready = False
            warm = getattr(self.session, "warm", None)
            if callable(warm):
                self.session.post(warm)
        if job.then_use == "build":
            from .models import SPECS

            key = SPECS[job.name].variant

            def activate() -> None:
                if (self.requested_build == key
                        and self.models.downloads.jobs().get(job.name) is job):
                    self.session.set_engine("parakeet", key)

            self.session.post(activate)
            return
        if job.then_use == "engine":
            # Parakeet was chosen before its model was here ("downloads first, then
            # takes over", as the tier dropdowns do). Posted, so the session applies it —
            # and refuses it, with a note, if the person is mid-sentence by now.
            from .models import SPECS

            spec = SPECS.get(job.name)
            variant = getattr(spec, "variant", "") or None
            self.session.post(lambda: self.session.set_engine("parakeet", variant))
            return
        pending = self.pending_models
        if not job.then_use or pending is None:
            return
        partial, final, device = pending
        wanted = {"partial": partial, "final": final}
        if wanted.get(job.then_use) != job.name:
            return
        from .models import BY_NAME, complete

        # Both tiers may have been waiting; swap only once everything asked for is here.
        # A name outside the catalogue (a retired model already on this PC) needs nothing.
        for name in (partial, final):
            if name in BY_NAME and not complete(BY_NAME[name].repo):
                return
        self.pending_models = None
        self.session.post(lambda: self.session.set_models(partial, final, device))

    def models_ready(self) -> bool:
        """Whether every model the session will decode with is on this PC.

        A name outside the catalogue (a flag, a hand-edited profile) cannot be checked
        and is taken as present: the check exists to decide whether to *offer* a
        download, and offering one for a model Flow cannot fetch would be a dead button.
        """
        from .models import BY_NAME, complete

        names = getattr(getattr(self.session, "asr", None), "names", None)
        if not isinstance(names, tuple):
            return True
        return all(complete(BY_NAME[n].repo) for n in names if n in BY_NAME)


__all__ = ["Home", "PAGES"]


def _app_link():
    """Flow.app's link, when this core runs under it (`mac_app.current`)."""
    from .. import mac_app  # noqa: PLC0415 - a Mac-only module, imported on use

    return mac_app.current
