"""Reaching agent CLIs over the Agent Client Protocol (decisions.md 2026-12-04, "Companions").

Refine and Ask used to start a fresh CLI for every call and wait for all of it: 6.4 s
for a one-line rewrite with `claude -p`, measured. ACP keeps one agent process warm and a
session open before it is needed, so a call pays only for the answer. Measured on
2026-12-04 on six CLIs (claude and codex through their adapters; kiro-cli, Copilot,
opencode and Kimi Code built in): a follow-up in a warm session began answering in 0.9 to
4.8 s, and every one stopped within 0.03 s of a cancel.

**Standard library only (R16).** ACP is newline-delimited JSON-RPC over the agent's
stdio; the official Python SDK needs pydantic, and the probe that measured all six agents
needed nothing but `json` and `subprocess`. The two adapters, `claude-agent-acp` and
`codex-acp`, are npm packages the user installs like the CLIs themselves; Flow never
downloads one. Where a route's command is not on PATH, the CLI is reached the old way.

**Read-only, as before.** `--safe-mode` and codex's read-only sandbox made Refine and Ask
unable to change anything; an agent that asks for permission here is told no.

**A clean profile.** An agent started with the user's own hooks and settings is slower
and noisier: claude's session took 4.0 s to open with them and its answer began with a
hook's notice, against 0.7 s and none without (measured 2026-12-04). `Route.meta` says
how each agent is asked to leave them out.

Nothing starts unless a caller asks for it: `refine` uses this only when the session
passes `use_acp`, which it takes from the profile, so a test that never builds one
starts no agent.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from typing import Callable, NamedTuple


class Route(NamedTuple):
    """How one agent CLI is reached over ACP."""

    command: tuple[str, ...]
    #: Sent as `session/new`'s `_meta`: agent-specific options, here only the clean profile.
    meta: dict = {}


#: The six agents measured on 2026-12-04, keyed by `refine.Cli.name`.
#: `claude-agent-acp` accepts `claudeCode.options.settingSources: []` to skip user hooks
#: and settings; `codex-acp`, `kiro-cli`, `copilot`, `opencode`, and `kimi` have no
#: documented clean-profile or no-persistence ACP flag/meta option (checked via CLI
#: `--help`), and `Pool.invoke` / `Jobs._run` fail closed via `has_read_only_mode`
#: whenever an agent offers no read-only mode.
ROUTES: dict[str, Route] = {
    "claude": Route(("claude-agent-acp",), {"claudeCode": {"options": {"settingSources": []}}}),
    "codex": Route(("codex-acp",)),
    "kiro-cli": Route(("kiro-cli", "acp")),
    "copilot": Route(("copilot", "--acp")),
    "opencode": Route(("opencode", "acp")),
    "kimi": Route(("kimi", "acp")),
}

#: How long an agent may take to start and say hello, and to open a session. Measured
#: worst cases were 3.8 s and 4.0 s; a cold npm adapter on a slow disk is slower.
START_SEC = 30.0
#: After a cancel, how long to wait for the agent to confirm the turn ended.
CANCEL_GRACE_SEC = 3.0
_POLL_SEC = 0.05
_MAX_LINE_BYTES = 16 * 1024 * 1024
OUTPUT_MAX_CHARS = 1_000_000

#: Every session Flow opened itself while it runs: side chats, spares, hand-off jobs.
#: opencode's service lists them beside the person's own and nothing tells them apart,
#: so `sessions.opencode_sessions` leaves these out rather than take one for theirs.
OWN_SESSIONS: set[str] = set()
#: Where `OWN_SESSIONS` is kept between runs, or None to keep it in memory only (every
#: test). Set at startup beside the profile: a side chat from yesterday's Flow is still
#: Flow's. Session ids only - never a word that was said or answered.
OWN_FILE = None
#: How many ids the file keeps; the oldest go first.
OWN_KEEP = 500
_OWN_LOCK = threading.Lock()


def is_own_session(session_id: str) -> bool:
    with _OWN_LOCK:
        return session_id in OWN_SESSIONS


def remember_own(path) -> None:
    """Load Flow's own session ids from `path`, and keep new ones there from now on."""
    global OWN_FILE
    lines: list[str] = []
    try:
        with open(path, encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
    except OSError:
        pass
    with _OWN_LOCK:
        OWN_FILE = path
        OWN_SESSIONS.update(lines)


def _own(session_id: str) -> None:
    with _OWN_LOCK:
        OWN_SESSIONS.add(session_id)
        path = OWN_FILE
        if path is None:
            return
        try:
            with open(path, encoding="utf-8") as f:
                kept = [line.strip() for line in f if line.strip()]
        except OSError:
            kept = []
        kept = (kept + [session_id])[-OWN_KEEP:]
        parent = os.path.dirname(os.fspath(path)) or "."
        tmp_path = None
        try:
            os.makedirs(parent, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".own-", dir=parent)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(kept) + "\n")
            os.replace(tmp_path, path)
            tmp_path = None
        except OSError:
            pass  # remembered for this run; the next one may mistake it, as before
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass


def resolve_route(name: str) -> tuple[str, ...] | None:
    """The full command for `name`'s route, or None when its program is not on PATH."""
    route = ROUTES.get(name)
    if route is None:
        return None
    from .refine import _which, trusted
    exe = trusted(_which(route.command[0]))
    return (exe, *route.command[1:]) if exe else None


def choose_model(offered: list[str], current: str | None, model: str, effort: str) -> str | None:
    """The model id to switch to, or None to leave the agent's choice alone.

    codex lists models with the effort folded into the id (`gpt-6.2-astra[low]`), which is
    how a cheap effort is asked for when the user's own config says `xhigh`. A model the
    user named wins; otherwise the agent's current model is kept and only its effort moves.
    """
    def base(m: str) -> str:
        return m.split("[", 1)[0]

    if model and model in offered:
        return model if model != current else None
    want = model or (base(current) if current else "")
    if not want:
        return None
    if effort and effort != "default":
        pick = f"{want}[{effort}]"
        if pick in offered:
            return pick if pick != current else None
    if model:
        same = [m for m in offered if base(m) == model]
        if same:
            return same[0] if same[0] != current else None
    return None


#: The mode values that keep an agent from changing anything, best first, matched against
#: what each agent offers under the `mode` category. Measured 2026-12-04: codex offers
#: `read-only`; claude, opencode, Kimi and kiro-cli offer `plan`; Copilot offers a URL
#: ending in `#plan`. claude's session *started* in `auto`, which acts without asking.
_READ_ONLY = ("read-only", "readonly", "plan")

#: The mode values that let an agent change files and still ask before anything else,
#: best first - what a hand-off job moves to once its plan is approved (`flow.jobs`).
#: Measured 2026-12-04, handing each agent "add a line to README.md": claude's
#: `acceptEdits`, codex's `workspace-write`, opencode's `build` and Kimi's `default` each
#: made the edit and nothing else. Never the modes that stop asking altogether - claude's
#: `auto` and `bypassPermissions`, codex's `agent-full-access`, Kimi's `yolo`.
_EDITS = ("acceptedits", "workspace-write", "build", "default", "agent")


def mode_value(values: list, words: tuple[str, ...]) -> str | None:
    """The first of `values` that names one of `words`, best word first.

    A value matches its word exactly or as a URL's fragment (Copilot's modes are URLs
    ending in `#plan` and `#agent`)."""
    for word in words:
        hit = next((v for v in values if isinstance(v, str)
                    and (v.lower() == word or v.lower().endswith("#" + word))), None)
        if hit:
            return hit
    return None


def edit_mode(options: list[dict]) -> tuple[str, str] | None:
    """`(configId, value)` for the mode that edits but still asks, or None if none is
    offered."""
    for opt in options:
        if opt.get("category") == "mode" and opt.get("id"):
            values = [v.get("value") for v in opt.get("options") or [] if isinstance(v, dict)]
            hit = mode_value(values, _EDITS)
            if hit:
                return opt["id"], hit
    return None


def has_read_only_mode(options: list[dict], applied: dict[str, str] | None = None) -> bool:
    """Whether every `mode` option is already read-only or was switched to read-only."""
    applied = applied or {}
    mode_opts = [o for o in options if isinstance(o, dict) and o.get("category") == "mode"]
    if not mode_opts:
        return False
    for opt in mode_opts:
        cid = opt.get("id")
        val = applied.get(cid, opt.get("currentValue")) if cid else opt.get("currentValue")
        if mode_value([val], _READ_ONLY) is None:
            return False
    return True


def choose_config(options: list[dict], model: str, effort: str) -> list[tuple[str, str]]:
    """The `(configId, value)` pairs to set on a new session, by ACP category.

    Every agent measured describes its settings as `configOptions` with a category:
    `model`, `thought_level` (effort, whatever the agent calls it: `effort`,
    `reasoning_effort`, `thinking`) and `mode`. So Flow asks by category and never by a
    vendor's name for it:

    - **mode**: the agent's read-only or plan mode. Refine and Ask change nothing, as
      `--safe-mode` and codex's read-only sandbox guaranteed for the one-shot CLIs.
    - **thought_level**: the effort Flow was asked for, where the agent offers it. Kimi
      started at `max`, claude at its own default.
    - **model**: the model the user named, where the agent offers it.
    """
    picks: list[tuple[str, str]] = []
    for opt in options:
        cid, cat, cur = opt.get("id"), opt.get("category"), opt.get("currentValue")
        values = [v.get("value") for v in opt.get("options") or [] if isinstance(v, dict)]
        want = None
        if cat == "mode":
            want = mode_value(values, _READ_ONLY)
        elif cat == "thought_level" and effort and effort != "default":
            want = effort if effort in values else None
        elif cat == "model" and model:
            want = model if model in values else None
        if cid and want is not None and want != cur:
            picks.append((cid, want))
    return picks


class AgentError(Exception):
    """The agent refused, failed or went away; the message is the reason, for the pill."""


class Agent:
    """One agent process and the sessions opened in it."""

    def __init__(self, name: str, argv: tuple[str, ...], env: dict, meta: dict):
        self.name, self.argv, self.env, self.meta = name, argv, env, meta
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._ready = threading.Condition(self._lock)
        self._responses: dict[int, dict] = {}
        self._listeners: dict[str, Callable[[dict], None]] = {}
        self._spares: dict[str, dict] = {}
        self._warming: set[str] = set()
        #: Who answers a session's permission requests, when not Flow's "no" (`flow.jobs`).
        self._askers: dict[str, Callable[[dict], None]] = {}
        self._ignored: set[int] = set()
        self._next = 0
        self._dead = ""
        self._closed = False
        #: What the agent said it takes in a prompt at `initialize`
        #: (`agentCapabilities.promptCapabilities`): `image` is what a screenshot needs.
        self.prompt_caps: dict = {}

    # -- the process -----------------------------------------------------------------

    def start(self) -> None:
        from .refine import SHIM_SUFFIXES, safe_shim_args

        if (self.argv and os.path.splitext(self.argv[0])[1].lower() in SHIM_SUFFIXES
                and not safe_shim_args(self.argv)):
            raise AgentError(f"{self.name} over ACP refused unsafe arguments for a .cmd/.bat launcher")
        try:
            proc = subprocess.Popen(
                list(self.argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                bufsize=1, env=self.env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                start_new_session=os.name != "nt")
        except OSError as exc:
            raise AgentError(f"{self.name} over ACP failed to start: {exc}") from exc
        with self._lock:
            self.proc = proc
            closed = self._closed
        if closed:
            from .refine import _kill_tree
            _kill_tree(proc)
            raise AgentError(f"{self.name} over ACP stopped")
        threading.Thread(target=self._read, daemon=True, name=f"acp-{self.name}").start()
        hello = self.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "flow", "version": "0"}}, START_SEC) or {}
        caps = (hello.get("agentCapabilities") or {}).get("promptCapabilities") or {}
        self.prompt_caps = caps if isinstance(caps, dict) else {}

    @property
    def alive(self) -> bool:
        with self._lock:
            proc, dead, closed = self.proc, self._dead, self._closed
        return proc is not None and proc.poll() is None and not dead and not closed

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._dead = self._dead or f"{self.name} over ACP stopped"
            self._ignored.clear()
            self._ready.notify_all()
            proc = self.proc
        if proc is None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if proc.poll() is None:
            from .refine import _kill_tree  # the one way Flow ends a CLI and its children
            _kill_tree(proc)
        try:
            proc.wait(timeout=CANCEL_GRACE_SEC)
        except subprocess.TimeoutExpired:
            pass
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except (OSError, ValueError):
                pass

    def _read(self) -> None:
        proc = self.proc
        overflow = False
        try:
            if proc is not None and proc.stdout is not None:
                while True:
                    line = proc.stdout.readline(_MAX_LINE_BYTES + 1)
                    if not line:
                        break
                    if len(line) > _MAX_LINE_BYTES:
                        overflow = True
                        break
                    self._take(line)
        except (OSError, ValueError):
            pass  # the pipe was closed under us: `close` ended this agent
        if overflow and proc is not None:
            from .refine import _kill_tree
            _kill_tree(proc)
        with self._lock:
            if overflow:
                self._dead = f"{self.name} over ACP exceeded max line size"
            else:
                self._dead = self._dead or f"{self.name} over ACP stopped"
            self._ready.notify_all()

    def _take(self, line: str) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            return  # an agent's stray log line is not a message
        if not isinstance(msg, dict):
            return
        if "method" in msg and "id" in msg:
            self._answer(msg)
        elif "method" in msg:
            params = msg.get("params")
            sid = params.get("sessionId") if isinstance(params, dict) else None
            with self._lock:
                listener = self._listeners.get(sid)
            if listener is not None:
                listener(msg)
        else:
            rid = msg.get("id")
            with self._lock:
                if rid in self._ignored:
                    self._ignored.discard(rid)
                    return
                self._responses[rid] = msg
                self._ready.notify_all()

    def _answer(self, msg: dict) -> None:
        """The agent asking Flow something. Refine and Ask are read-only: decline.

        A hand-off job (`flow.jobs`) answers its own session's requests instead: the
        question is put to the person, and the reply goes back with `reply` later."""
        if msg["method"] == "session/request_permission":
            params = msg.get("params")
            sid = params.get("sessionId") if isinstance(params, dict) else None
            with self._lock:
                asker = self._askers.get(sid)
            if asker is not None:
                asker(msg)
                return
            self._send({"jsonrpc": "2.0", "id": msg["id"],
                        "result": {"outcome": {"outcome": "cancelled"}}})
        else:
            self._send({"jsonrpc": "2.0", "id": msg["id"],
                        "error": {"code": -32601, "message": "Flow does not offer that"}})

    def _send(self, msg: dict) -> None:
        with self._lock:
            proc = self.proc
            if self._closed or self._dead or proc is None or proc.stdin is None:
                raise AgentError(self._dead or f"{self.name} over ACP is not running")
            try:
                proc.stdin.write(json.dumps(msg) + "\n")
                proc.stdin.flush()
            except (OSError, ValueError) as exc:
                raise AgentError(f"{self.name} over ACP stopped") from exc

    # -- requests --------------------------------------------------------------------

    def send_request(self, method: str, params: dict, *, forget: bool = False) -> int:
        with self._lock:
            self._next += 1
            rid = self._next
            if forget:
                self._ignored.add(rid)
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        except AgentError:
            if forget:
                with self._lock:
                    self._ignored.discard(rid)
            raise
        return rid

    def response(self, rid: int, timeout: float) -> dict | None:
        """The response to `rid`, waiting at most `timeout`; None if it has not come."""
        end = time.monotonic() + timeout
        with self._lock:
            while rid not in self._responses:
                if self._dead:
                    raise AgentError(self._dead)
                left = end - time.monotonic()
                if left <= 0:
                    return None
                self._ready.wait(left)
            msg = self._responses.pop(rid)
        if msg.get("error") is not None:
            err = msg["error"]
            detail = err.get("message", err) if isinstance(err, dict) else err
            raise AgentError(f"{self.name}: {detail}"[:200])
        return msg.get("result") or {}

    def request(self, method: str, params: dict, timeout: float) -> dict:
        rid = self.send_request(method, params)
        result = self.response(rid, timeout)
        if result is None:
            with self._lock:
                self._ignored.add(rid)
                self._responses.pop(rid, None)
            raise AgentError(f"{self.name} did not answer {method} in {timeout:.0f}s")
        return result

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def reply(self, rid, result: dict) -> None:
        """Answer a request the agent sent, such as a permission request held open."""
        self._send({"jsonrpc": "2.0", "id": rid, "result": result})

    def ask_with(self, sid: str, fn: Callable[[dict], None] | None) -> None:
        """Send `sid`'s permission requests to `fn` rather than declining them."""
        with self._lock:
            if fn is None:
                self._askers.pop(sid, None)
            else:
                self._askers[sid] = fn

    def listen(self, sid: str, fn: Callable[[dict], None] | None) -> None:
        with self._lock:
            if fn is None:
                self._listeners.pop(sid, None)
            else:
                self._listeners[sid] = fn

    # -- sessions --------------------------------------------------------------------

    def new_session(self, cwd: str) -> dict:
        params = {"cwd": cwd, "mcpServers": []}
        if self.meta:
            params["_meta"] = self.meta
        session = self.request("session/new", params, START_SEC)
        if session.get("sessionId"):
            _own(str(session["sessionId"]))
        return session

    def take_session(self, cwd: str) -> dict:
        """A ready session for `cwd`: the spare opened earlier, or a new one now."""
        with self._lock:
            spare = self._spares.pop(cwd, None)
        return spare if spare is not None else self.new_session(cwd)

    def warm(self, cwd: str) -> None:
        """Open the next session for `cwd` in the background, so the next call skips it."""
        with self._lock:
            if cwd in self._spares or cwd in self._warming:
                return
            self._warming.add(cwd)

        def work():
            try:
                session = self.new_session(cwd)
                with self._lock:
                    self._spares.setdefault(cwd, session)
            except AgentError:
                pass
            finally:
                with self._lock:
                    self._warming.discard(cwd)

        threading.Thread(target=work, daemon=True, name=f"acp-warm-{self.name}").start()


class Pool:
    """The warm agents, one per CLI name, started on first use and ended at quit."""

    def __init__(self, resolver: Callable[[str], tuple[str, ...] | None] = resolve_route,
                 env: Callable[[str], dict] | None = None):
        self.resolver, self.env = resolver, env or _env
        self._agents: dict[str, Agent] = {}
        self._starting: dict[str, threading.Lock] = {}
        self._gen = 0
        self._lock = threading.Lock()

    def _agent(self, name: str) -> Agent:
        with self._lock:
            agent = self._agents.get(name)
            if agent is not None and agent.alive:
                return agent
            gate = self._starting.setdefault(name, threading.Lock())
        with gate:
            with self._lock:
                old = self._agents.get(name)
                if old is not None and old.alive:
                    return old
                gen = self._gen
            if old is not None:
                old.close()
            argv = self.resolver(name)
            if not argv:
                raise AgentError(f"{name} has no ACP route here")
            route = ROUTES.get(name)
            agent = Agent(name, argv, self.env(name), route.meta if route else {})
            try:
                agent.start()
            except AgentError:
                agent.close()
                raise
            with self._lock:
                if self._gen != gen:
                    # shutdown() ran while this agent was starting.
                    close_after = True
                else:
                    self._agents[name] = agent
                    close_after = False
            if close_after:
                agent.close()
                raise AgentError(f"{name} over ACP stopped")
            return agent

    def invoke(self, name: str, prompt: str, *, timeout: float, cwd: str | None = None,
               cancel: threading.Event | None = None, model: str = "",
               effort: str = "", on_chunk: Callable[[str], None] | None = None,
               session_id: str = "", image: str | None = None, conversation=None) -> tuple[str | None, str, bool]:
        """Ask `name` one question in a fresh session, or in `session_id`.

        `session_id` reopens a session that already exists - the one open in the user's
        terminal - with its whole history (`session/load`), so the question is asked of
        the agent that already knows the task. Its replayed history is not part of the
        answer: the listener is attached only once the load has finished.

        `on_chunk` is told the answer so far each time a piece of it arrives, on the
        agent's reader thread: the caller hops threads itself. A listener that raises
        costs its report, never the answer.

        `image` is a PNG's path, sent with the question as an ACP image block. An agent
        that did not say it takes images is not asked at all: an answer about a picture
        it never saw would be fluent and wrong.

        Returns `(answer, "", False)`, or `(None, reason, retry)`: `retry` is True when the
        failure was ACP's own - no route, would not start, died - so the caller may still
        try the one-shot CLI, and False for a timeout or a cancel, where trying again
        would only double the wait the user is already in.
        """
        cwd = cwd or _default_cwd()
        try:
            agent = self._agent(name)
            if session_id:
                params = {"sessionId": session_id, "cwd": cwd, "mcpServers": []}
                if agent.meta:
                    params["_meta"] = agent.meta
                session = {**agent.request("session/load", params, START_SEC),
                           "sessionId": session_id}
            else:
                prior = conversation.acp_session if conversation is not None else None
                if conversation is not None:
                    conversation.acp_session = None
                session = (prior[2] if prior and prior[0] is agent and prior[1] == cwd
                           else agent.take_session(cwd))
        except AgentError as exc:
            return None, str(exc), True
        blocks: list[dict] = [{"type": "text", "text": prompt}]
        if image:
            if not agent.prompt_caps.get("image"):
                return None, f"{name} does not take pictures over ACP", True
            try:
                with open(image, "rb") as f:
                    data = base64.b64encode(f.read()).decode("ascii")
            except OSError as exc:
                return None, f"the picture could not be read ({exc.__class__.__name__})", False
            blocks.append({"type": "image", "mimeType": "image/png", "data": data})
        sid = session["sessionId"]
        models = session.get("models") or {}
        offered = [m.get("modelId") for m in models.get("availableModels") or []]
        options = session.get("configOptions") or []
        modes = {o.get("id") for o in options if o.get("category") == "mode"}
        model_options = [o for o in options if o.get("category") == "model"]
        if model:
            if model_options:
                supported = any(o.get("currentValue") == model or any(
                    isinstance(v, dict) and v.get("value") == model for v in o.get("options") or [])
                    for o in model_options)
            else:
                supported = any(m and m.split("[")[0] == model for m in offered) or model in offered
            if not supported:
                return None, f"{name} does not offer that model over ACP", True
        applied_modes: dict[str, str] = {}
        for cid, value in choose_config(options, model, effort):
            try:
                agent.request("session/set_config_option",
                              {"sessionId": sid, "configId": cid, "value": value}, START_SEC)
                if cid in modes:
                    applied_modes[cid] = value
            except AgentError as exc:
                # Retry through the same provider's CLI before any prompt leaves Flow.
                if any(o.get("id") == cid for o in model_options):
                    return None, f"{name} refused the selected model", True
                if cid in modes:
                    return None, f"{name} would not stay read-only: {exc}", True
        if not has_read_only_mode(options, applied_modes):
            return None, f"{name} has no read-only mode over ACP", True
        if not model_options:
            pick = (choose_model(offered, models.get("currentModelId"), model, effort)
                    if offered else None)
            if pick:
                try:
                    agent.request("session/set_model", {"sessionId": sid, "modelId": pick},
                                  START_SEC)
                except AgentError:
                    if model:
                        return None, f"{name} refused the selected model", True
        chunks: list[str] = []
        total_len = 0
        sent_len = 0
        last_sent = ""

        def on_update(msg: dict) -> None:
            nonlocal total_len, sent_len, last_sent
            update = (msg.get("params") or {}).get("update") or {}
            content = update.get("content") or {}
            if update.get("sessionUpdate") == "agent_message_chunk" and content.get("type") == "text":
                piece = content.get("text", "")
                if not isinstance(piece, str) or not piece or total_len >= OUTPUT_MAX_CHARS:
                    return
                if len(piece) > OUTPUT_MAX_CHARS - total_len:
                    piece = piece[:OUTPUT_MAX_CHARS - total_len]
                chunks.append(piece)
                total_len += len(piece)
                if on_chunk is not None and (
                        not sent_len or total_len - sent_len >= 64
                        or "\n" in piece or re.search(r"[.!?](?:\s|$)", piece)):
                    text = "".join(chunks).strip()
                    if text and text != last_sent:
                        sent_len = total_len
                        last_sent = text
                        try:
                            on_chunk(text)
                        except Exception:
                            pass

        agent.listen(sid, on_update)
        try:
            rid = agent.send_request("session/prompt", {"sessionId": sid, "prompt": blocks})
            deadline = time.monotonic() + timeout
            while True:
                if cancel is not None and cancel.is_set():
                    self._stop(agent, sid, rid)
                    return None, f"{name} was cancelled", False
                if time.monotonic() >= deadline:
                    self._stop(agent, sid, rid)
                    return None, f"{name} timed out after {timeout:.0f}s", False
                result = agent.response(rid, _POLL_SEC)
                if result is not None:
                    break
        except AgentError as exc:
            agent.close()
            return None, str(exc), True
        finally:
            agent.listen(sid, None)
        if not session_id and conversation is None:
            agent.warm(cwd)
        out = "".join(chunks).strip()
        if result.get("stopReason") not in (None, "end_turn") and not out:
            return None, f"{name} stopped: {result.get('stopReason')}", False
        if not out:
            return None, f"{name} answered nothing", False
        if on_chunk is not None and out != last_sent:
            try:
                on_chunk(out)
            except Exception:
                pass
        if conversation is not None and not session_id:
            conversation.acp_session = (agent, cwd, session)
        return out, "", False

    @staticmethod
    def _stop(agent: Agent, sid: str, rid: int) -> None:
        try:
            agent.notify("session/cancel", {"sessionId": sid})
            agent.response(rid, CANCEL_GRACE_SEC)
        except AgentError:
            agent.close()

    def prewarm(self, name: str, cwd: str | None) -> None:
        """Start `name`'s agent and open a session in the background, so the first call
        after somebody switches to Refine or Ask is already warm. Failures are silent
        here: the call itself will say what is wrong, and fall back."""
        if name not in ROUTES:
            return

        def work():
            try:
                self._agent(name).warm(cwd or _default_cwd())
            except AgentError:
                pass

        threading.Thread(target=work, daemon=True, name=f"acp-prewarm-{name}").start()

    def shutdown(self) -> None:
        with self._lock:
            self._gen += 1
            agents, self._agents = list(self._agents.values()), {}
        for agent in agents:
            agent.close()


def _default_cwd() -> str:
    from .refine import _neutral_cwd
    return _neutral_cwd()


def _env(name: str) -> dict:
    """The environment `refine` gives the same CLI: its secrets filtered the same way."""
    from .refine import Cli, _agent_env, named
    return _agent_env(named(name) or Cli(name, (name,)))


POOL = Pool()


def shutdown() -> None:
    POOL.shutdown()
