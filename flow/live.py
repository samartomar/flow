"""Live voice: codex's realtime voice talks, your agent does the work (decisions.md
2026-12-04, "Companions").

Off by default, and an extra (R16): `uv pip install -e ".[live]"` adds aiortc, the only
WebRTC stack for Python. With it on, Ask is a conversation rather than a question and an
answer read out: what you say while holding the keys streams to codex's realtime voice,
which answers small talk itself and hands everything else to Flow. Flow asks the agent
Ask would have asked - your open session's copy, or a side chat - and gives the voice the
result to say. The voice never does the work and never sees the project.

Measured on 2026-12-04 with codex 0.172 on a ChatGPT sign-in (no API key):

- **Transport.** `thread/realtime/start` with `version: "v3"` and a WebRTC offer; the
  answer arrives as `thread/realtime/sdp`. The WebSocket transport refuses without an
  API key. First audio 0.74-0.79 s after a question.
- **The voice only.** `clientManagedHandoffs` keeps codex's own answers out of the
  voice; a hand-off arrives on the data channel as `delegation.created`. codex still
  starts a turn of its own on its thread, which Flow interrupts at once - and the thread
  is read-only, in Flow's own folder, with approvals refused, so that turn can do
  nothing before then.
- **No made-up results.** Without instructions the voice invented one ("forty-two
  files"). With `VOICE_PROMPT` and the result appended as a developer message it said
  "On it" and then the agent's answer, 0.78 s after it arrived (claude, Kimi, opencode).
- **Interrupting.** The voice stops by itself 1.3 s after you start talking over it;
  Flow does better by owning the speaker: a press of the keys silences it at once.

Half-duplex, like the rest of Flow: the microphone goes to the voice while you hold the
keys, or while it is not talking - so it never hears itself.
"""

from __future__ import annotations

import asyncio
import fractions
import importlib.util
import queue
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from . import SAMPLE_RATE
from . import codex_daemon as cd

#: WebRTC's audio clock, and one 20 ms frame of it.
RATE = 48_000
FRAME = 960
#: How long after its last sound the voice still counts as talking: the gap between
#: two of its sentences, so the microphone does not open in it and hear the next one.
TALKING_TAIL_SEC = 0.4
#: How long the connection may take, from starting codex to the voice being ready.
#: Measured 6.4-6.9 s, of which ~5.3 s is `thread/realtime/start` itself: starting the
#: thread early, or without codex's MCP servers, did not shorten it.
CONNECT_SEC = 30.0
#: What is said while it connects is kept, up to this much, and sent once it is ready:
#: the first question of a conversation is usually said into the connect.
BACKLOG_SEC = 20.0

VOICE_PROMPT = (
    "You are the voice of Flow, a desk assistant in front of the person's coding agent. "
    "Keep every reply to a sentence or two. For any question about their project, files "
    "or code, for any question about what is on their screen or in a window (Flow shows "
    "the agent a picture of it), and for any task, delegate it, in their words; never say "
    "you cannot see their screen. While it runs, say only that "
    "it is in progress, in a few words. Never state, estimate or guess a result until a "
    "developer message gives it to you; then say it briefly and plainly, and summarise "
    "anything long, because it is on their screen in full. Short commands to Flow itself, "
    "such as 'go do it', 'new conversation', 'take it', 'note that' or 'wrap up', are "
    "handled by Flow: do not answer them."
)


def available() -> str:
    """"" when the live voice can run here, otherwise why not, in a sentence."""
    if importlib.util.find_spec("aiortc") is None:
        return 'the live voice needs the live extra: uv pip install -e ".[live]"'
    if cd._codex() is None:
        return "the live voice needs codex installed and signed in"
    return ""


def to_wire(block: np.ndarray) -> np.ndarray:
    """A microphone block (16 kHz float) as WebRTC's 48 kHz int16, interpolated."""
    block = np.asarray(block, dtype=np.float32).reshape(-1)
    if not block.size:
        return np.zeros(0, np.int16)
    n = block.size * RATE // SAMPLE_RATE
    up = np.interp(np.arange(n) * (SAMPLE_RATE / RATE), np.arange(block.size), block)
    return (np.clip(up, -1.0, 1.0) * 32767).astype(np.int16)


class Live:
    """One live conversation with codex's voice. `on_event(kind, text)` is called from
    Flow's own threads, never the caller's:

    - "ready": the voice is listening.
    - "heard": what the voice heard you say, a turn at a time.
    - "saying": what the voice is saying, so far; "said" once it is done.
    - "task": the voice handed something over; answer it with `result`.
    - "closed": the conversation ended; `text` says why when it was not asked to.
    """

    def __init__(self, on_event: Callable[[str, str], None], *, cwd: str | None = None,
                 server_factory: Callable[[], object] | None = None,
                 rtc_factory: Callable[..., object] | None = None,
                 player_factory: Callable[[], object] | None = None):
        self._on_event = on_event
        self._cwd = cwd or str(Path.home() / ".flow")
        self._server_factory = server_factory or (lambda: cd.Daemon(own=True))
        self._rtc_factory = rtc_factory or Rtc
        self._player_factory = player_factory or Player
        self._jobs: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self.ready = False
        self.thread_id = ""
        self._rtc = None
        self._player = None
        self._speaking_to = False
        self._speaker_lock = threading.Lock()
        #: Silenced by a press of the keys or a command Flow handled, until the voice
        #: answers something new: once you start talking again and the answer that was
        #: cut off has ended, or for a result. Measured order of events: an answer's
        #: sound begins before its own turn is announced and before yours is marked
        #: done, so the start of your turn is the signal, and a cut answer's end.
        self._muted = False
        self._unmute_next = False
        self._answer_open = False
        self._cut_open = False
        self._saying = ""
        self._last_sound = 0.0
        self._early: list = []
        self._lock = threading.Lock()

    # -- the caller's side -----------------------------------------------------------

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="live").start()

    @property
    def talking(self) -> bool:
        """True while the voice is being heard, and for a breath after."""
        return time.monotonic() - self._last_sound < TALKING_TAIL_SEC

    def feed(self, blocks) -> None:
        """Microphone blocks, as `audio.Mic` gives them, for the voice to hear. Before it
        is ready they are kept (`BACKLOG_SEC`) and go when it is."""
        with self._lock:
            rtc = self._rtc
            if rtc is None or not self.ready:
                self._early.extend(blocks)
                kept = 0
                for i in range(len(self._early) - 1, -1, -1):
                    kept += len(self._early[i])
                    if kept > BACKLOG_SEC * SAMPLE_RATE:
                        del self._early[:i + 1]
                        break
                return
        for block in blocks:
            rtc.send(to_wire(block))

    def hush(self) -> None:
        """Stop talking now: a press of the keys, or a command Flow handled. What the
        voice says next to something new is heard again."""
        self._muted, self._unmute_next = True, False
        self._cut_open = self._answer_open or self.talking
        self._last_sound = 0.0
        player = self._player
        if player is not None:
            player.flush()

    def result(self, text: str) -> None:
        """The answer to a "task", for the voice to say."""
        self._muted = False
        self._jobs.put(("thread/realtime/appendText",
                        {"role": "developer", "text": text}))

    def release_speaker(self) -> None:
        """Close the speaker before Flow resets PortAudio, which it does on every arm
        (`audio.refresh_devices`). The reset frees every open stream, so one left open
        is dead afterwards: measured, the voice went silent from the first press on."""
        with self._speaker_lock:
            player, self._player = self._player, None
            if player is not None:
                player.close()

    def reopen_speaker(self) -> None:
        """A fresh speaker once the reset is done, if the voice is still on."""
        with self._speaker_lock:
            if self._speaking_to and self._player is None and not self._stop.is_set():
                self._player = self._player_factory()

    def stop(self) -> None:
        self._stop.set()
        self._jobs.put(None)

    # -- the conversation's own thread ----------------------------------------------

    def _emit(self, kind: str, text: str = "") -> None:
        try:
            self._on_event(kind, text)
        except Exception:
            pass

    def _run(self) -> None:
        why = ""
        server = None
        try:
            server = self._server_factory()
            why = self._converse(server)
        except cd.DaemonError as exc:
            why = str(exc)
        except Exception as exc:  # aiortc, the sound device: anything ends it, said
            why = f"{type(exc).__name__}: {exc}"[:200]
        finally:
            with self._speaker_lock:
                self.ready = self._speaking_to = False
                for part in (self._rtc, self._player, server):
                    try:
                        if part is not None:
                            part.close()
                    except Exception:
                        pass
                self._rtc = self._player = None
            self._emit("closed", "" if self._stop.is_set() else why)

    def _converse(self, server) -> str:
        thread = server.call("thread/start", {
            "cwd": self._cwd, "ephemeral": True, "sandbox": "read-only",
            "approvalPolicy": "never"}, timeout=CONNECT_SEC)
        tid = self.thread_id = (thread.get("thread") or {}).get("id", "")
        if not tid:
            return "codex would not start a conversation"
        with self._speaker_lock:
            self._player = self._player_factory()
            self._speaking_to = True
        self._rtc = self._rtc_factory(on_message=self._on_message, on_audio=self._on_audio)
        server.call("thread/realtime/start", {
            "threadId": tid, "outputModality": "audio", "version": "v3",
            "clientManagedHandoffs": True, "includeStartupContext": False,
            "prompt": VOICE_PROMPT,
            "transport": {"type": "webrtc", "sdp": self._rtc.offer()}}, timeout=CONNECT_SEC)
        end = time.monotonic() + CONNECT_SEC
        while True:
            if self._stop.is_set():
                return ""
            if time.monotonic() >= end:
                return "codex's voice did not answer"
            note = server.next_note(0.1)
            if note is None:
                continue
            params = note.get("params") or {}
            if note.get("method") == "thread/realtime/sdp" and params.get("sdp"):
                self._rtc.answer(params["sdp"])
                break
            why = self._server_note(server, tid, note)
            if why:
                return why
        while not self._stop.is_set():
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                job = False
            if job is None:
                break
            if job:
                method, params = job
                server.call(method, {"threadId": tid, **params})
            note = server.next_note(0.05)
            if note is not None:
                why = self._server_note(server, tid, note)
                if why:
                    return why
        try:
            server.call("thread/realtime/stop", {"threadId": tid})
        except cd.DaemonError:
            pass
        return ""

    def _server_note(self, server, tid: str, note: dict) -> str:
        """Act on one notification from codex; a reason when it ends the conversation."""
        method = note.get("method", "")
        params = note.get("params") or {}
        if params.get("threadId") not in (tid, None):
            return ""
        if method == "turn/started":
            # codex working on the hand-off itself: the work is the agent's.
            turn = (params.get("turn") or {}).get("id")
            if turn:
                try:
                    server.call("turn/interrupt", {"threadId": tid, "turnId": turn})
                except cd.DaemonError:
                    pass
        elif method == "thread/realtime/error":
            return str(params.get("message") or params.get("error") or "codex's voice failed")[:200]
        elif method == "thread/realtime/closed":
            return str(params.get("reason") or "codex's voice hung up")[:200]
        return ""

    # -- the voice's side (aiortc's thread) -----------------------------------------

    def _on_audio(self, samples: np.ndarray) -> None:
        player = self._player  # once: `release_speaker` can clear it from another thread
        if self._muted or player is None:
            return
        if samples.size and int(np.abs(samples).max()) > 300:
            self._last_sound = time.monotonic()
        player.push(samples)

    def _on_message(self, event: dict) -> None:
        kind = event.get("type", "")
        turn = event.get("turn") or {}
        if kind == "session.started":
            with self._lock:
                early, self._early = self._early, []
                if self._rtc is not None:
                    for block in early:
                        self._rtc.send(to_wire(block))
                self.ready = True
            self._emit("ready")
        elif kind == "turn.created" and turn.get("role") == "user":
            if self._muted:
                self._unmute_next = True
                self._unmute()
        elif kind == "turn.done" and turn.get("role") == "user":
            words = str(turn.get("transcript", "")).strip()
            if words:
                self._emit("heard", words)
        elif kind == "turn.created" and turn.get("role") == "assistant":
            self._answer_open = True
        elif kind == "output_transcript.added" and not self._muted:
            # Measured: a turn's first words can arrive before the turn does, so the
            # words so far are reset when a turn ends, not when one begins.
            self._saying += str((event.get("item") or {}).get("text", ""))
            self._emit("saying", self._saying.strip())
        elif kind == "turn.done" and turn.get("role") == "assistant":
            self._saying = ""
            said = str(turn.get("transcript", "")).strip()
            if said and not self._muted:
                self._emit("said", said)
            self._answer_open = self._cut_open = False
            self._unmute()
        elif kind == "delegation.created":
            parts = (event.get("item") or {}).get("content") or [{}]
            task = str((parts[0] or {}).get("text", "")).strip()
            if task:
                self._emit("task", task)


    def _unmute(self) -> None:
        if self._muted and self._unmute_next and not self._cut_open:
            self._muted = self._unmute_next = False


class Rtc:
    """The WebRTC half: a microphone track out, the voice's audio and events in.

    aiortc is asyncio; this keeps its loop on a thread of its own so Flow's threads can
    call in. Imported here and nowhere else, because it is an extra."""

    def __init__(self, on_message: Callable[[dict], None],
                 on_audio: Callable[[np.ndarray], None]):
        import av  # faster-whisper's own dependency, so always here with aiortc
        from aiortc import MediaStreamTrack, RTCPeerConnection

        self._on_message, self._on_audio = on_message, on_audio
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True, name="live-rtc").start()
        self._lock = threading.Lock()
        self._buf = np.zeros(0, np.int16)
        self._av = av
        rtc = self

        class Mic(MediaStreamTrack):
            kind = "audio"

            def __init__(self):
                super().__init__()
                self.pts, self.t0 = 0, None

            async def recv(self):
                # Paced by the clock, silence when there is nothing to send: the voice
                # hears a microphone, not a burst.
                if self.t0 is None:
                    self.t0 = time.monotonic()
                wait = self.t0 + self.pts / RATE - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
                with rtc._lock:
                    chunk, rtc._buf = rtc._buf[:FRAME], rtc._buf[FRAME:]
                if chunk.size < FRAME:
                    chunk = np.concatenate([chunk, np.zeros(FRAME - chunk.size, np.int16)])
                frame = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16",
                                                   layout="mono")
                frame.sample_rate, frame.pts = RATE, self.pts
                frame.time_base = fractions.Fraction(1, RATE)
                self.pts += FRAME
                return frame

        async def build():
            # On the loop it will run on: aiortc looks for the running loop.
            pc = RTCPeerConnection()
            pc.addTrack(Mic())
            dc = pc.createDataChannel("oai-events")
            dc.on("message", self._message)
            pc.on("track", self._track)
            return pc, dc
        self._pc, self._dc = self._wait(build())

    def _wait(self, coro, timeout: float = CONNECT_SEC):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def offer(self) -> str:
        async def make():
            await self._pc.setLocalDescription(await self._pc.createOffer())
            return self._pc.localDescription.sdp
        return self._wait(make())

    def answer(self, sdp: str) -> None:
        from aiortc import RTCSessionDescription
        self._wait(self._pc.setRemoteDescription(RTCSessionDescription(sdp, "answer")))

    def send(self, samples: np.ndarray) -> None:
        with self._lock:
            # Bounded: what was said while it connected goes (`BACKLOG_SEC`), but a
            # stalled connection does not replay minutes of speech when it recovers.
            self._buf = np.concatenate([self._buf, samples])[-int(BACKLOG_SEC * RATE):]

    def _message(self, msg) -> None:
        import json
        try:
            event = json.loads(msg)
        except (TypeError, ValueError):
            return
        if isinstance(event, dict):
            self._on_message(event)

    def _track(self, track) -> None:
        if track.kind != "audio":
            return
        mono = self._av.AudioResampler(format="s16", layout="mono", rate=RATE)

        async def drain():
            while True:
                try:
                    frame = await track.recv()
                except Exception:
                    return
                for out in mono.resample(frame):
                    self._on_audio(out.to_ndarray().reshape(-1).astype(np.int16))
        asyncio.ensure_future(drain(), loop=self._loop)

    def close(self) -> None:
        try:
            self._wait(self._pc.close(), timeout=5)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)


class Player:
    """The voice, out of the default speakers. `flush` drops what is still to come."""

    def __init__(self):
        import sounddevice as sd

        self._lock = threading.Lock()
        self._buf = np.zeros(0, np.int16)
        self._stream = sd.OutputStream(samplerate=RATE, channels=1, dtype="int16",
                                       blocksize=FRAME, callback=self._fill)
        self._stream.start()

    def _fill(self, out, frames, _time, _status) -> None:
        with self._lock:
            chunk, self._buf = self._buf[:frames], self._buf[frames:]
        out[:chunk.size, 0] = chunk
        out[chunk.size:, 0] = 0

    def push(self, samples: np.ndarray) -> None:
        with self._lock:
            self._buf = np.concatenate([self._buf, samples])

    def flush(self) -> None:
        with self._lock:
            self._buf = np.zeros(0, np.int16)

    def close(self) -> None:
        try:
            # `abort`, not `stop`: stop waits for the device to drain, measured 245 ms
            # on the UI thread at every press; abort 5-14 ms.
            self._stream.abort()
            self._stream.close()
        except Exception:
            pass
