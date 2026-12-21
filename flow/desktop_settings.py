"""Inline DeskDive setup. All state transitions run on the session thread."""
import asyncio
import threading

from . import desktop_local, desktop_release, desktop_splash


class DesktopSettings:
    def __init__(self, eye):
        self.eye = eye
        self.splash = desktop_splash.Server()
        self.restore_attempted = False
        self.restoring = False
        self.missing = False
        self.port = None
        self.models = []
        self.testing = False
        self.brew_present = False
        self.splash_present = False
        self.refresh_paths()

    def refresh_paths(self):
        if hasattr(self.eye, "_refresh_paths"):
            self.eye._refresh_paths()
        self.brew_present = desktop_splash.BREW.is_file()
        self.splash_present = desktop_splash.CLI.is_file()

    def snapshot(self):
        eye = self.eye
        running = bool(eye.native.running() or eye.active or eye.pending or eye.dialog)
        return dict(enabled=eye.enabled, version=eye.installed_version,
                    found=getattr(eye, "candidate_present", False), release=desktop_release.VERSION,
                    supported=list(desktop_release.SUPPORTED),
                    patched=bool(eye.binary and eye.binary.sha256 in desktop_release.PATCHED),
                    managed=eye.candidate == desktop_release.TARGET and not eye.candidate.is_symlink(),
                    latest=eye.latest_version, notice=eye.notice, running=running,
                    busy=eye.checking or self.testing, probing=eye.probing,
                    ready=eye.ready, endpoint=eye.endpoint, local=eye.local, speech_port=eye.speech_port,
                    native=eye.native_enabled, installing=eye.installing,
                    destination=eye.destination, provider=eye.provider_label, missing=self.missing,
                    brew=self.brew_present, splash=self.splash_present,
                    port=self.port, models=self.models, voice=eye.flow_voice,
                    talkback=eye.talkback, preview=eye.read_only)

    def change(self, body):
        eye = self.eye
        action = body.get("action")
        if action == "status":
            return self.snapshot()
        self.refresh_paths()
        state = self.snapshot()
        if state["busy"]:
            raise ValueError("A DeskDive check is already running.")
        self.restore_attempted = False
        if action == "enabled" and type(body.get("on")) is bool:
            eye.set_enabled(body["on"])
        elif not eye.enabled or state["running"]:
            raise ValueError("Enable DeskDive and finish any active session before changing setup.")
        elif action == "install" and state["managed"] and not state["patched"]:
            version = body.get("version", state["release"])
            if version not in state["supported"]:
                raise ValueError("Choose a supported DeskDive release.")
            eye._release(True, version)
        elif action == "updates":
            eye._release()
        elif action == "connect" and state["found"]:
            eye.notice = "Checking connection…"
            eye._connect()
        elif action == "locate":
            eye.checking = True

            def locate():
                try:
                    eye._locate()
                finally:
                    eye.checking = False
            eye.session.post(locate)
        elif not eye.installed_version:
            raise ValueError("Install or connect DeskDive first.")
        elif action == "splash":
            self._find_splash()
        elif action == "install-splash" and self.missing and state["brew"] and not state["splash"]:
            self._find_splash(install=True)
        elif action == "start-splash" and self.missing and state["splash"]:
            self._find_splash(start=True)
        elif action == "ask_local" and eye.native_enabled and type(body.get("on")) is bool:
            eye.select_provider((2 if eye.endpoint else 0) if body["on"] else 1)
        elif action == "speech":
            port = body.get("port")
            if type(port) is not int or (port != 0 and not 1024 <= port <= 65535):
                raise ValueError("Enter a local speech port from 1024 to 65535, or 0 for off.")
            eye.flow_voice = False
            eye.speech_port = port or None
            eye._save()
        elif action == "disconnect":
            eye._disconnect()
        elif action in ("voice", "talkback", "preview") and type(body.get("on")) is bool:
            if action == "voice":
                eye.flow_voice = body["on"]
                eye.speech_port = None
            elif action == "talkback":
                eye.talkback = body["on"]
            else:
                eye.read_only = body["on"]
            eye._save()
        elif action in ("discover", "test"):
            port, model = body.get("port"), body.get("model")
            if type(port) is not int or not 1024 <= port <= 65535:
                raise ValueError("Enter a local port from 1024 to 65535.")
            if action == "test":
                if port != self.port or model not in self.models:
                    raise ValueError("Find models and select one from this server first.")
            else:
                self.missing = False
                self.models = []
                self.port = port
                model = None
            self._check(port, model)
        else:
            raise ValueError("Unknown DeskDive setting.")
        return self.snapshot()

    async def restore_splash(self):
        """Restart only a server Flow started, using already downloaded weights."""
        for _ in range(30):
            try:
                ready = desktop_splash.MODEL in await desktop_local.discover(desktop_splash.PORT, owner="splash")
            except (desktop_local.LocalError, TimeoutError):
                ready = False
            if ready:
                self.restore_attempted = False
                return True
            if not self.eye.enabled or not self.eye.managed_splash:
                return False
            if not self.splash.running():
                if self.restore_attempted:
                    return False
                try:
                    self.splash.start(offline=True)
                except desktop_splash.PortInUse:
                    return False
                self.restore_attempted = True
            await asyncio.sleep(1)
        return False

    def trigger_restore_splash(self):
        if self.restoring or self.restore_attempted or not self.eye.enabled or not self.eye.managed_splash:
            return
        self.restoring = True

        def work():
            try:
                ok = asyncio.run(self.restore_splash())
            except Exception:
                ok = False

            def done():
                self.restoring = False
                if ok and self.eye.enabled and self.eye.managed_splash:
                    self.eye.probe()

            self.eye.session.post(done)

        threading.Thread(target=work, name="deskdive-splash-restore", daemon=True).start()

    def _find_splash(self, *, install=False, start=False):
        eye = self.eye
        self.testing = True
        self.missing = False
        self.models = []
        self.port = None
        eye.notice = ("Installing Splash with Homebrew…" if install else
                      "Preparing Swift-Qwen4. The first download may take several minutes." if start else
                      "Looking for Splash…")

        def finish(result):
            self.testing = False
            self.refresh_paths()
            if isinstance(result, str):
                self.missing = True
                eye.notice = result
                return
            if result:
                self.port, self.models = result
                eye.notice = f"Found local models on port {self.port}. Select a model to test."
                return
            preparing = self.splash.running()
            self.missing = not preparing
            if preparing:
                eye.notice = ("Splash is running in the background. Choose Find Splash models "
                              "again after the download finishes. Quit Flow to stop it.")
            elif install:
                eye.notice = "Splash installation failed. Check Homebrew and macOS compatibility."
            elif start:
                detail = self.splash.last_error()
                eye.notice = ("Splash is not ready. Check disk space and the network, then find models again."
                              + (f" ({detail})" if detail else ""))
            else:
                eye.notice = "No models on ports 18870 or 8000. Start Splash or enter another port."

        async def find():
            result = await desktop_splash.find()
            if result:
                return result
            if install:
                if desktop_splash.install():
                    return "Splash installed. Start a model below."
                return None
            if start:
                try:
                    child = self.splash.start()
                except desktop_splash.PortInUse:
                    return (f"Port {desktop_splash.PORT} is already in use. "
                            "Connect to an existing server or free the port to start Splash.")
                # Keep Settings usable during large first-run downloads.
                for _ in range(10):
                    if child.poll() is not None:
                        break
                    await asyncio.sleep(2)
                    try:
                        models = await desktop_local.discover(desktop_splash.PORT, owner="splash")
                    except (desktop_local.LocalError, TimeoutError, ValueError, TypeError):
                        continue
                    if desktop_splash.MODEL in models and child.poll() is None:
                        return desktop_splash.PORT, models
            return None

        self._background(find, finish)

    def _check(self, port, model):
        eye = self.eye
        self.testing = True
        binary = eye.binary
        eye.notice = "Testing with a sample image…" if model else "Looking for local models…"

        def finish(result):
            self.testing = False
            if not eye.enabled or binary != eye.binary:
                eye.notice = ""
                return
            if not result:
                eye.notice = ("Vision test failed. Try another vision model." if model else
                              f"No models found. Start the local server on port {port} and try again.")
            elif model:
                eye.use_verified_model((port, model))
            else:
                self.models = result
                eye.notice = "Choose a model to test with a sample image."

        async def check():
            if not model:
                return await desktop_local.discover(port)
            await desktop_local.verify_api((port, model))
            return True

        self._background(check, finish)

    def _background(self, task, finish):
        def work():
            try:
                result = asyncio.run(task())
            except Exception:
                result = None
            self.eye.session.post(lambda: finish(result))

        threading.Thread(target=work, name="deskdive-setup", daemon=True).start()
