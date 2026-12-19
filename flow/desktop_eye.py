"""Native consent and emergency controls. The web editor can only open this dialog."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk

from . import desktop_local, desktop_mac, desktop_release, refine
from .deskdive import Binary, DeskDiveError
from .desktop_ask import DesktopTurn
from .desktop_native import NativeSession
from .ui import mac_activate, mac_front_pid


_MAC_DIGEST = desktop_release.DIGEST


def verified_binary(path, approved):
    candidate = Binary.approve(path)
    if candidate.sha256 not in desktop_release.BUILDS or (approved and candidate != approved):
        raise DeskDiveError("DeskDive changed. Review the executable again.")
    return candidate


class DesktopEye:
    def __init__(self, session, root, settings=None, candidate=None):
        self.session, self.root = session, root
        self.settings = settings or Path.home() / ".flow" / "deskdive.json"
        self.candidate = candidate or next(
            (p for p in (Path.home() / ".local/bin/deskdive", Path("/opt/homebrew/bin/deskdive"),
                         Path("/usr/local/bin/deskdive")) if p.is_file()), Path.home() / ".local/bin/deskdive")
        self.endpoint = self.saved_api = None
        self.setup_generation = 0
        self.ready = False
        self.probing = False
        self.native = NativeSession()
        self.native_status = ""
        self.warming = None
        self.flow_voice = False
        self.talkback = False
        self.speech_port = None
        self.native_enabled = False
        self.read_only = False
        self.local = False
        self.binary = None
        self.dialog = self.bar = self.preview = None
        self.pending = self.active = None
        self.hidden = []
        self.notice = ""
        self.enabled = True
        self.installing = False
        self.configured = False
        self.latest_version = None
        self.checking = False
        try:
            if self.settings.is_symlink() or not self.settings.is_file() or self.settings.stat().st_size > 8192:
                return
            data = json.loads(self.settings.read_text())
            self.configured = bool(data.get("sha256")) or data.get("configured") is True
            candidate = Path(data["path"])
            if not candidate.is_absolute() or any(ord(ch) < 32 for ch in str(candidate)):
                return
            self.candidate = candidate
            self.enabled = data.get("enabled", True) is True
            if data.get("sha256") in desktop_release.BUILDS:
                self.binary = Binary(self.candidate, data["sha256"])
                self.read_only = data.get("read_only") is True
                self.local = data.get("local") is True
                self.native_enabled = data.get("native_enabled", self.local) is True
                self.talkback = data.get("talkback") is True
                self.flow_voice = data.get("flow_voice") is True
                speech = data.get("speech_port")
                if type(speech) is int and 1024 <= speech <= 65535:
                    self.speech_port = speech
                if data.get("api") is not None:
                    if not isinstance(data["api"], list) or len(data["api"]) != 2:
                        self.local = False
                        return
                    port, model = data["api"]
                    if (type(port) is int and 1024 <= port <= 65535 and isinstance(model, str)
                            and model.isprintable() and 0 < len(model) <= 180):
                        self.saved_api = port, model
                        if data.get("use_api", True) is True:
                            self.endpoint = self.saved_api
                    else:
                        self.local = False
        except (ValueError, OSError, TypeError, KeyError):
            pass

    @property
    def installed(self):
        return self.binary is not None or self.candidate.is_file() or self.configured

    @property
    def available(self):
        return self.enabled and getattr(self.session, "screen_mode", "never") != "never" and self.installed

    @property
    def label(self):
        if self.dialog:
            return "Close picker"
        if self.active:
            return "Stop"
        if self.pending:
            return "Control armed" if self.pending.control else "Share armed"
        return "Display"

    @property
    def installed_version(self):
        if self.binary and self.binary.path.is_file():
            return desktop_release.BUILDS.get(self.binary.sha256)
        return None

    def _save(self):
        self.configured = self.configured or self.binary is not None
        temp = None
        try:
            self.settings.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=self.settings.parent, delete=False) as f:
                temp = Path(f.name)
                json.dump(dict(path=str(self.candidate), enabled=self.enabled, local=self.local, read_only=self.read_only,
                               configured=self.configured, native_enabled=self.native_enabled or self.local,
                               flow_voice=self.flow_voice,
                               speech_port=self.speech_port, talkback=self.talkback,
                               api=self.endpoint or self.saved_api, use_api=self.endpoint is not None,
                               sha256=self.binary.sha256 if self.binary else ""), f)
            temp.replace(self.settings)
        except OSError:
            self.binary = None
            self.notice = "Could not save the connection. Check your Flow settings folder."
        finally:
            if temp:
                temp.unlink(missing_ok=True)

    def set_enabled(self, enabled):
        self.enabled = enabled
        self.ready = False
        if not enabled:
            self.warming = None
            self.stop()
            self.native.stop()
        self._save()
        self.probe()
        self._render()

    def _release(self, install=False):
        if self.checking:
            return
        if install and (self.candidate != desktop_release.TARGET or self.native.running()
                        or self.active or self.pending):
            self.notice = "Stop DeskDive before updating the local installation."
            self._render()
            return
        self.installing = install
        self.checking = True
        self.notice = ""
        self._render()

        def finish(result):
            self.installing = self.checking = False
            if isinstance(result, Binary):
                self.binary = result
                self.ready = False
                self._save()
                if self.binary:
                    self.notice = f"Installed DeskDive {desktop_release.VERSION}."
                    self.probe()
            elif result:
                self.latest_version = result
                current = self.installed_version
                self.notice = ("DeskDive is up to date." if current == result else
                               f"Latest release · {result}")
            else:
                self.notice = ("Update failed. Check the installation path and connection."
                               if install else "Could not check GitHub. Try again later.")
            if self.show_settings:
                self._render()

        def work():
            try:
                result = desktop_release.install() if install else desktop_release.latest()
            except Exception:
                result = None
            self.session.post(lambda: finish(result))

        threading.Thread(target=work, name="deskdive-update", daemon=True).start()

    def _connect(self):
        if self.checking:
            return
        self.checking = True
        path = self.candidate
        self._render()

        def check():
            try:
                binary = verified_binary(path, None)
                asyncio.run(binary.check())
            except (DeskDiveError, OSError):
                binary = None
            self.session.post(lambda: self._checked(path, binary))

        threading.Thread(target=check, name="desktop-check", daemon=True).start()

    def _checked(self, path, binary):
        self.checking = False
        if self.candidate != path or not self.dialog:
            return
        self.binary = binary
        self.notice = (f"Connected · DeskDive {desktop_release.BUILDS[binary.sha256]}" if binary else
                       "Connection failed or the executable changed. Review its source and version before trusting it.")
        if binary:
            self.candidate = binary.path
            self._save()
            self.probe()
        self._render()

    def _locate(self):
        path = filedialog.askopenfilename(parent=self.dialog, title="Select the DeskDive executable")
        if path:
            self.stop()
            self.binary = None
            self.candidate = Path(path)
            self.notice = "Select the official Apple silicon DeskDive executable."
            self._render()

    def _disconnect(self):
        self.warming = None
        self.native.stop()
        self.stop()
        self.binary = None
        self.ready = False
        self.notice = "Disconnected. DeskDive remains installed."
        self._save()
        self._render()

    def _dismiss(self):
        if self.dialog:
            self.dialog.destroy()
            self.dialog = None

    @property
    def destination(self):
        if not self.endpoint:
            return "Ollama · " + desktop_local.MODEL
        port, model = self.endpoint
        return f"{model} · 127.0.0.1:{port}"

    def refresh(self):
        if self.session.desktop_eye is not self:
            return
        self.root.after(30000, self.refresh)
        self.probe()

    def probe(self):
        if not self.binary or not self.enabled or not self.native_enabled:
            self.ready = False
            return
        if self.probing or self.active or self.pending or self.native.running():
            return
        self.probing = True
        binary, endpoint = self.binary, self.endpoint

        async def check():
            verified_binary(binary.path, binary)
            if not desktop_mac.displays():
                return False
            if endpoint:
                # Setup already tested vision. Native DeskDive does not use Ask's JSON schema.
                return endpoint[1] in await desktop_local.discover(endpoint[0])
            await desktop_local.check_ollama()
            return True

        def finish(ok):
            self.probing = False
            self.ready = bool(ok and self.binary == binary and self.endpoint == endpoint
                              and self.enabled and self.native_enabled)

        def run():
            try:
                ok = asyncio.run(check())
            except Exception:
                ok = False
            self.session.post(lambda: finish(ok))

        threading.Thread(target=run, daemon=True, name="local-readiness").start()

    def select_provider(self, index):
        if index == 2 and not self.saved_api:
            return
        self.local = index != 1
        if self.local:
            self.native_enabled = True
            self.endpoint = self.saved_api if index == 2 else None
        self.ready = False
        self.notice = ""
        self._save()
        self.probe()
        self._render()

    def setup(self):
        from tkinter import messagebox, simpledialog
        import subprocess
        import webbrowser
        parent = self.dialog
        existing = messagebox.askyesnocancel("Local AI", "Already running a local vision model?\n"
            "Yes connects an OpenAI-compatible API such as Splash. No helps set up Ollama.",
            parent=parent)
        if existing is None:
            return
        if not existing:
            try:
                ram = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"])) >> 30
            except (OSError, ValueError, subprocess.SubprocessError):
                ram = 0
            advice = ("For this Mac try ollama pull qwen3-vl:30b (about 19 GB)."
                      if ram >= 32 else "Try a smaller model such as qwen3-vl:4b via a local vision API.")
            if messagebox.askyesno("Ollama", f"Memory in GiB: {ram or 'unknown'}. {advice}\n"
                    "Start the server, then select Ollama for 30B or connect port 11434 for another model. "
                    "Open the Ollama download page?", parent=parent):
                webbrowser.open("https://ollama.com/download/mac")
            return
        port = simpledialog.askinteger("Local API", "127.0.0.1 port for /v1 (Splash on demand uses 18870). "
            "Only use a trusted offline server. A proxy may forward your screen.",
            initialvalue=self.saved_api[0] if self.saved_api else 18870,
            minvalue=1024, maxvalue=65535, parent=parent)
        if port is None:
            return

        self.notice = "Looking for local models…"
        self._render()
        generation = self.setup_generation

        def current():
            return (parent is self.dialog and generation == self.setup_generation
                    and not self.active and not self.pending and self.binary)

        def checked(endpoint):
            if not current():
                return
            if endpoint:
                self.native_enabled = True
                self.saved_api = endpoint
                self.endpoint, self.local, self.ready = endpoint, True, False
                self.notice = "Vision check passed. Your local model is ready."
                self._save()
                self.probe()
            else:
                self.notice = "Could not verify local vision. Check the server, model and port."
            self._render()

        def verify(endpoint):
            try:
                asyncio.run(desktop_local.verify_api(endpoint))
            except Exception:
                endpoint = None
            self.session.post(lambda: checked(endpoint))

        def choose(models):
            if not current():
                return
            if not models:
                checked(None)
                return
            nonlocal generation
            self.notice = "Choose a model below to test it before sharing."
            self._render()
            generation = self.setup_generation
            box = ttk.Combobox(parent, values=models, width=48, state="readonly")
            box.current(0)
            box.pack(pady=4)
            def connect():
                nonlocal generation
                endpoint = port, box.get()
                self.notice = "Testing with a synthetic image…"
                self._render()
                generation = self.setup_generation
                threading.Thread(target=verify, args=(endpoint,), daemon=True).start()
            ttk.Button(parent, text="Test and use this model", command=connect).pack(pady=6)

        def fetch():
            try:
                models = asyncio.run(desktop_local.discover(port))
            except Exception:
                models = []
            self.session.post(lambda: choose(models))

        threading.Thread(target=fetch, daemon=True).start()

    def settings_dialog(self):
        if self.dialog:
            self._dismiss()
        self.open(settings=True)

    def open_desktop(self, notify):
        """Launch the real interactive app. Only Ask uses DesktopTurn and MCP."""
        if not self.enabled or self.installing:
            return
        if self.native.running():
            notify(self.native_status or "DeskDive is already running")
            return
        if not (self.ready and self.enabled and self.binary and self.native_enabled):
            notify("Check DeskDive and local AI in Settings")
            return

        if self.flow_voice:
            from .parakeet import ParakeetGpuTranscriber, NotAvailable
            asr = self.session.asr
            if isinstance(asr, ParakeetGpuTranscriber) and not asr.loaded:
                if self.warming:
                    return
                self.warming = ticket = object()
                notify("Starting Parakeet…")

                def resume():
                    if self.warming is ticket:
                        self.warming = None
                        if asr is self.session.asr and asr.loaded:
                            self.open_desktop(notify)
                        else:
                            self._launch_native(notify, mic_unavailable=True)

                def warm():
                    try:
                        asr.load()
                    except (NotAvailable, OSError):
                        pass
                    finally:
                        self.session.post(resume)

                threading.Thread(target=warm, name="desktop-parakeet", daemon=True).start()
                return
        self._launch_native(notify)

    def _launch_native(self, notify, mic_unavailable=False):
        if not self.enabled or self.installing or not self.ready or not self.binary:
            return
        ended = threading.Event()
        playback = None
        voice = None

        def notice(text):
            def display():
                if not ended.is_set():
                    notify(text)
            self.session.post(display)

        def respond(text):
            nonlocal playback
            if ended.is_set():
                return
            notify(text)
            speaker = getattr(self.session, "speaker", None)
            if self.talkback:
                if speaker and speaker.say(text):
                    playback = speaker, speaker.playback_id
                else:
                    notify("DeskDive · Talkback unavailable. Check Flow’s voice settings.")

        def stop_playback():
            nonlocal playback
            if playback:
                speaker, identity = playback
                playback = None
                if speaker.playback_id is identity:
                    speaker.stop()

        def interrupt(stopped):
            # Native status arrives before stdout drains and the process exits.
            if stopped:
                ended.set()
            self.session.post(stop_playback)

        def finished(status):
            interrupt(True)
            if status:
                self.session.post(lambda: notify("DeskDive exited with an error. Check Settings."))
            if voice:
                voice.close()

        try:
            binary = verified_binary(self.candidate, self.binary)
            model = "Ollama" if not self.endpoint else (
                "Splash" if self.endpoint[0] in (18869, 18870) else f"Local API {self.endpoint[0]}")
            mic = "Voice enabled" if self.speech_port else "Mic off"
            speech = self.speech_port
            if mic_unavailable:
                speech = None
                mic = "Mic unavailable"
            elif self.flow_voice:
                from .parakeet import ParakeetGpuTranscriber, NotAvailable
                if isinstance(self.session.asr, ParakeetGpuTranscriber):
                    try:
                        speech = self.session.asr.transcription_port()
                    except (NotAvailable, OSError):
                        speech = None
                        mic = "Mic unavailable"
                    else:
                        mic = "Mic on · Parakeet"
                else:
                    # CPU recognizers have no HTTP server of their own.
                    from .desktop_voice import FlowVoice
                    voice = FlowVoice(self.session)
                    voice.notice = notice
                    speech = voice.endpoint
                    mic = "Mic on · Flow Parakeet"
            if self.native.launch(binary, self.endpoint, speech,
                                  lambda text: self.session.post(lambda: respond(text)), finished,
                                  warning=notice, interrupt=interrupt):
                hint = "Speak or type in the top bar" if speech else "Type in the top bar"
                self.native_status = f"DeskDive · {model} · {mic} · {hint}"
                notify(self.native_status)
            elif voice:
                voice.close()
        except (OSError, DeskDiveError, ValueError):
            if voice:
                voice.close()
            self.ready = False
            notify("Cannot launch DeskDive. Check the connection in Settings.")

    def configure_voice(self):
        from tkinter import simpledialog
        port = simpledialog.askinteger("DeskDive voice", "Local Whisper-compatible /v1 port "
            "for microphone input (0 for off). Use a trusted local transcription server.",
            initialvalue=self.speech_port or 0, minvalue=0, maxvalue=65535, parent=self.dialog)
        if port is None:
            return
        if 0 < port < 1024:
            self.notice = "Choose a port between 1024 and 65535."
        else:
            self.flow_voice = False
            self.speech_port = port or None
            self.notice = ""
            self._save()
        self._render()

    def open(self, *, settings=False):
        if not settings and (not self.enabled or self.installing):
            return
        if not settings and (self.active or self.pending):
            self.stop()
            return
        if self.dialog:
            self._dismiss()
            return
        session = vars(self).get("session")
        window = None if settings else getattr(session, "flow_window", None)
        self.original = (window.view.capture_input() if window and window.view
                         and window.library_mode == "ask" and not window.capture_mode else "")
        self.task = tk.StringVar(master=self.root, value=self.original) if self.root else None
        self.show_settings = settings or not getattr(self, "binary", None)
        self.notice = ""
        self.dialog = tk.Toplevel(self.root)
        self.dialog.title("DeskDive settings" if settings else "Ask · DeskDive")
        self.dialog.resizable(False, False)
        self.dialog.protocol("WM_DELETE_WINDOW", self._dismiss)
        self.dialog.bind("<Escape>", lambda _: self._dismiss())
        self._render()
        self.dialog.lift()
        self.dialog.focus_force()

    def _render(self):
        self.setup_generation += 1
        if not self.dialog:
            return
        for child in self.dialog.winfo_children():
            child.destroy()
        body = ttk.Frame(self.dialog, padding=18)
        body.pack(fill="both")
        def line(text, **kw):
            ttk.Label(body, text=text, wraplength=430, justify="left", **kw).pack(anchor="w", pady=4)
        heading = "DeskDive settings" if self.show_settings else (
            "Preview display" if self.read_only else "Desktop control")
        line(heading, font=("Helvetica", 17, "bold"))
        if self.show_settings:
            if self.checking:
                line("Checking DeskDive…")
                return
            enabled = tk.BooleanVar(master=body, value=self.enabled)
            ttk.Checkbutton(body, text="Enable DeskDive in Flow", variable=enabled,
                            command=lambda: self.set_enabled(enabled.get())).pack(anchor="w")
            if not self.enabled:
                line("Desktop and the Ask eye are off. Your setup is saved.")
                return
            if self.active or self.pending:
                line("Ask is using DeskDive. Turn it off to end sharing or finish the request to change setup.")
                return
            version = self.installed_version
            found = self.candidate.is_file()
            if not found:
                line("DeskDive is not installed", font=("Helvetica", 13, "bold"))
                line("Install the separate app to use desktop control and share a display in Ask. "
                     "Then connect a local vision model to show the Desktop pill.")
            else:
                line(f"{version or 'Not connected'} · {self.candidate}")
            row = ttk.Frame(body)
            row.pack(anchor="w")
            local_path = self.candidate == desktop_release.TARGET and not self.candidate.is_symlink()
            if not found and local_path:
                ttk.Button(row, text=f"Install DeskDive {desktop_release.VERSION}",
                           command=lambda: self._release(True)).pack(side="left")
            ttk.Button(row, text="Locate…", command=self._locate).pack(side="left")
            if found:
                ttk.Button(row, text="Check connection" if self.binary else "Trust and connect",
                           command=self._connect).pack(side="left")
            if version:
                ttk.Button(row, text="Disconnect", command=self._disconnect).pack(side="left")
            updates = ttk.Frame(body)
            updates.pack(anchor="w")
            ttk.Button(updates, text="Check for updates", command=self._release).pack(side="left")
            if self.latest_version and self.latest_version != version:
                if self.latest_version == desktop_release.VERSION and local_path:
                    if found:
                        ttk.Button(updates, text=f"Install {self.latest_version}",
                                   command=lambda: self._release(True)).pack(side="left")
                else:
                    import webbrowser
                    ttk.Button(updates, text="View release…", command=lambda: webbrowser.open(
                        desktop_release.RELEASES + "/latest")).pack(side="left")
        if self.notice:
            line(self.notice)
        if not self.installed_version:
            if self.candidate.is_file():
                line("Connect to verify the Apple silicon build before setup.")
            else:
                line("For Apple silicon Macs. Already installed? Choose Locate to select the executable.")
            ttk.Button(body, text="Done", command=self._dismiss).pack(anchor="e")
            return
        if not self.show_settings and self.session.screen_mode == "never":
            line("Screen sharing is off. Change Never in Settings to use the eye.")
            return
        if self.show_settings:
            ttk.Button(body, text="Set up local AI…", command=self.setup).pack(anchor="w")
            providers = ["Local AI · Ollama · Qwen3-VL 30B", "Codex · cloud"]
            if self.saved_api:
                port, model = self.saved_api
                providers.append(f"Local API · {model} · {port}")
            provider = ttk.Combobox(body, values=providers,
                                    state="readonly", width=34)
            provider.current((2 if self.endpoint else 0) if self.local else 1)
            provider.pack(anchor="w", pady=5)
            provider.bind("<<ComboboxSelected>>", lambda _: self.select_provider(provider.current()))
            if self.native.running():
                line(self.native_status)
                line("Stop DeskDive before reopening it to apply model or microphone changes.")
            line("Third pill · DeskDive opens directly with " + self.destination
                 if self.native_enabled else "Select a local model to enable the third pill.")
            microphone = tk.BooleanVar(master=body, value=self.flow_voice)
            def save_microphone():
                self.flow_voice = microphone.get()
                self.speech_port = None
                self._save()
                self._render()
            ttk.Checkbutton(body, text="Listen with Flow Parakeet while DeskDive is open",
                            variable=microphone, command=save_microphone).pack(anchor="w")
            voice = f"Voice · port {self.speech_port}" if self.speech_port else "Use another transcription server…"
            ttk.Button(body, text=voice, command=self.configure_voice).pack(anchor="w")
            talkback = tk.BooleanVar(master=body, value=self.talkback)
            def save_talkback():
                self.talkback = talkback.get()
                self._save()
            ttk.Checkbutton(body, text="Talkback · read DeskDive replies with Flow’s voice",
                            variable=talkback, command=save_talkback).pack(anchor="w", pady=4)
            preview = tk.BooleanVar(master=body, value=self.read_only)
            def save_mode():
                self.read_only = preview.get()
                self._save()
            ttk.Checkbutton(body, text="Ask only · preview before sharing (read only)", variable=preview,
                            command=save_mode).pack(anchor="w", pady=6)
            line("Ask uses MCP. The third pill uses DeskDive’s own controls. Changes apply on the next launch.")
            ttk.Button(body, text="Done", command=self._dismiss).pack(anchor="e")
            return
        if self.session.asking or (not self.local and (
                self.session._provider() != "codex" or not refine.resolve(refine.named("codex")))):
            line("Use a Codex conversation and finish the current answer first.")
            return
        try:
            choices = desktop_mac.displays()
        except (DeskDiveError, OSError):
            choices = []
        if not choices:
            line("No display available. Check Screen Recording access.")
            return
        names = [f"Display {d.id}   ·   {d.width} × {d.height}" for d in choices]
        picker = ttk.Combobox(body, values=names, state="readonly", width=34)
        picker.current(0)
        if len(choices) > 1:
            picker.pack(anchor="w", pady=6)
        display = f"Display {choices[0].id}" if len(choices) == 1 else "Selected display"
        line(display + " · " + (self.destination if self.local else "Codex · cloud"))
        apps = desktop_mac.running_apps()
        targets = ttk.Combobox(body, state="readonly", width=40,
                               values=["Switch apps myself"] + [name for name, _ in apps])
        targets.current(0)
        targets.pack(anchor="w", pady=4)
        line("Task")
        entry = ttk.Entry(body, textvariable=self.task, width=48)
        entry.pack(fill="x", pady=4)
        line("Shares the whole display, including notifications." +
             ("" if self.local else " Codex may retain it.") +
             (" Review before sending." if self.read_only else " Allows clicks and typing until Stop or task completion."))
        actions = ttk.Frame(body)
        actions.pack(anchor="e", pady=(8, 0))
        def start():
            index = targets.current()
            self.start_task(choices[picker.current()], not self.read_only,
                            apps[index - 1] if index > 0 else None)
        ttk.Button(actions, text="Preview image" if self.read_only else "Start control",
                   command=start).pack(side="right")
        entry.focus_set()

    def start_task(self, display, control, target_app):
        if self.active or self.pending or not self.dialog:
            return
        question = self.task.get().strip()
        window = getattr(self.session, "flow_window", None)
        if not question:
            self.notice = "Enter a task before starting."
        elif self.session.asking or self.session.screen_mode == "never" or not self.binary:
            self.notice = "Check desktop access and finish any current answer."
        elif window and (window.capture_mode or getattr(window.ask_live, "enabled", False)):
            self.notice = "Finish recording or turn off Live first."
        elif target_app and target_app not in desktop_mac.running_apps():
            self.notice = "The selected app closed. Choose an open app."
        else:
            self.arm(display, control, target_app)
            turn = self.pending
            if not turn:
                return
            why = self.session.ask(question)
            if why or self.active is not turn:
                self.stop()
                self.open()
                self.task.set(question)
                self.notice = why or "Could not start desktop control."
                self._render()
                return
            if (window and window.view and window.library_mode == "ask"
                    and self.original.strip() == question
                    and window.view.capture_input() == self.original):
                window.view.set_capture_input("")
            if target_app:
                mac_activate(target_app[1])
            return
        self._render()

    def arm(self, display, control, target_app=None):
        if (not self.enabled or self.installing or not self.binary or self.session.asking or self.session.screen_mode == "never"
                or (not self.local and self.session._provider() != "codex") or self.active or self.pending):
            return
        try:
            layout = frozenset(desktop_mac.displays())
        except (DeskDiveError, OSError):
            layout = frozenset()
        if display not in layout:
            self.notice = "Display changed. Choose an available display."
            self._render()
            return
        self._dismiss()
        self.session.want_screen(False)
        self.notice = ""
        turn = self.pending = DesktopTurn(self.binary, display, control=control, local=self.local)
        turn.target_app = target_app
        if self.local and self.endpoint:
            turn.endpoint = self.endpoint
            turn.engine = "local-api"
        def target():
            pid, window = desktop_mac.focus()
            if pid in (0, os.getpid(), os.getppid()):
                raise DeskDiveError("Switch to the target application first.")
            return pid, window
        turn.bind(lambda: layout == frozenset(desktop_mac.displays()), target)
        self.context = (self.session.conversation, self.session.workspace)
        self.expires = time.monotonic() + 120
        bar = self.bar = tk.Toplevel(self.root)
        bar.title("Flow · Desktop control" if control else "Flow · Share once")
        bar.resizable(False, False)
        bar.attributes("-topmost", True)
        bar.protocol("WM_DELETE_WINDOW", self.stop)
        bar.bind("<Escape>", lambda _: self.stop())
        self.caption = ttk.Label(bar, padding=(10, 8), wraplength=242)
        self.caption.pack(side="left")
        def toggle_pause():
            if turn is not self.active:
                return
            if turn.status == "Paused":
                # Clicking the bar transfers focus to Flow. Return it to the
                # observed application before the worker requests a fresh image.
                if turn.focus:
                    mac_activate(turn.focus[0])
                turn.resume.set()
            elif not turn.pause.is_set():
                turn.pause.set()
        self.resume_button = ttk.Button(bar, text="Pause", command=toggle_pause)
        ttk.Button(bar, text="Stop", command=self.stop).pack(side="right", padx=6)
        bar.geometry(f"+{max(0, bar.winfo_screenwidth() - 540)}+{max(55, bar.winfo_screenheight()-105)}")
        bar.bind("<Unmap>", lambda event: self.stop() if event.widget is self.bar else None)
        self._tick(turn)

    def take(self):
        turn = self.pending
        if turn:
            if (time.monotonic() > self.expires or (not turn.local and self.session._provider() != "codex")
                    or self.context != (self.session.conversation, self.session.workspace)):
                self.stop()
                return turn  # cancelled, never fall back to another route
            self.active, self.pending = turn, None
            self.start_at = time.monotonic() + 3
            self.expires = time.monotonic() + 60
            self._hide()
        return turn

    def _hide(self):
        # Keep the stop surface visible. Do not close or discard a composer draft.
        for win in [self.root, *self.root.winfo_children()]:
            if win is self.bar or not isinstance(win, (tk.Tk, tk.Toplevel)):
                continue
            if win.winfo_viewable():
                self.hidden.append((win, win.attributes("-alpha")))
                win.attributes("-alpha", 0)

    def _show_preview(self, turn):
        win = self.preview = tk.Toplevel(self.root)
        win.title(f"Send this display to {self.destination}?" if turn.local else "Share this display with Codex?")
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", self.stop)
        win.bind("<Escape>", lambda _: self.stop())
        photo = tk.PhotoImage(data=turn.preview.png, format="png")
        factor = max(1, (photo.width()+719)//720, (photo.height()+449)//450)
        win.picture = photo.subsample(factor, factor)
        ttk.Label(win, image=win.picture).pack(padx=12, pady=12)
        def send():
            if turn is self.active:
                win.destroy()
                self.preview = None
                mac_activate(turn.focus[0])
                turn.approved.set()
        ttk.Button(win, text="Send once", command=send).pack(side="right", padx=10, pady=8)
        ttk.Button(win, text="Discard", command=self.stop).pack(side="right")

    def _tick(self, turn):
        if turn is not self.active and turn is not self.pending:
            return
        if (turn.finished or not self.bar.winfo_exists() or self.session.screen_mode == "never"
                or (not turn.local and self.session._provider() != "codex")
                or self.context != (self.session.conversation, self.session.workspace)
                or (not turn.ready.is_set() and time.monotonic() > self.expires)):
            self.stop()
            return
        status = "Ready for next Ask"
        if self.active:
            remaining = self.start_at - time.monotonic()
            if remaining > 0:
                status = f"Switch to target app · {int(remaining)+1}"
            elif not turn.ready.is_set():
                status = "Switch to target app"
                front = mac_front_pid()
                if turn.target_app:
                    status = "Switch to " + turn.target_app[0]
                if (front not in (0, os.getpid(), os.getppid())
                        and (not turn.target_app or front == turn.target_app[1])):
                    turn.ready.set()
            else:
                status = turn.status
            if turn.preview and not self.preview and not turn.approved.is_set():
                try:
                    self._show_preview(turn)
                except tk.TclError:
                    self.stop()
                    return
        if turn.control and turn.sent:
            self.resume_button.configure(text="Resume Flow" if status == "Paused" else "Pause",
                                         state="normal" if status == "Paused" or (
                                             not turn.pause.is_set() and not turn._reviewing) else "disabled")
            self.resume_button.pack(side="right")
        else:
            self.resume_button.pack_forget()
        mode = "Control" if turn.control else "Share once"
        provider = "Local AI" if turn.local else "Codex"
        self.caption.configure(text=f"{provider} · {mode} · {turn.display.id} · {status}")
        self.root.after(125, self._tick, turn)

    def stop(self):
        turn = self.active or self.pending
        if turn:
            turn.cancelled.set()
        self.active = self.pending = None
        windows = self.bar, self.preview
        self.bar = self.preview = None
        for win in windows:
            if win and win.winfo_exists():
                win.destroy()
        for win, alpha in self.hidden:
            if win.winfo_exists():
                win.attributes("-alpha", alpha)
        self.hidden.clear()
        if turn and not turn.sent and turn.question:
            window = vars(self.session).get("flow_window")
            if (window and window.view and self.context == (self.session.conversation, self.session.workspace)
                    and window.library_mode == "ask" and not window.view.capture_input()):
                window.view.set_capture_input(turn.question)
