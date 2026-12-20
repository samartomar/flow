"""Which agent session is already open for the project (decisions.md 2026-12-04, "Companions").

Ask talks to the session you already have open for the project when there is one, and
starts a side chat otherwise. This module answers the first half: is one open, which,
and is it working right now.

claude is the agent that says so reliably: `claude agents --json --all` lists every
session the machine has open - the ones in a terminal (`kind: interactive`, `status:
idle | busy`) and background agents (`kind: background`, `state: working | blocked |
done | failed | stopped`) - with the folder each was started in. Measured at 0.3 s on
2026-12-04, so it is asked at the moment of each question rather than cached.

What the answer means for reaching it is the caller's business (`Session._start_ask`):
a claude session in a terminal can only be reached as a copy, which is safe while it is
idle and could split the conversation while it is busy.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from typing import Callable, NamedTuple

#: How long the lookup may take before Ask goes ahead without it.
LOOKUP_SEC = 5.0
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


class Open(NamedTuple):
    """One agent session open on this machine."""

    agent: str
    session_id: str
    cwd: str
    #: Working, or waiting on its user: reaching a copy of it now could split it.
    busy: bool
    #: "interactive" (a terminal) or "background".
    kind: str
    name: str
    started: float


def same_dir(a: str, b: str) -> bool:
    """Whether two paths name one folder, the way Windows compares them."""
    if not a or not b:
        return False
    return _norm(a) == _norm(b)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.realpath(path)))


def parse_claude(text: str) -> list[Open]:
    """`claude agents --json --all`, as the sessions that are open. Bad JSON is none."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    items = data if isinstance(data, list) else (data.get("sessions") or data.get("agents") or [])
    found = []
    for it in items:
        if not isinstance(it, dict) or not it.get("sessionId") or not it.get("cwd"):
            continue
        kind = it.get("kind") or ""
        if kind == "interactive":
            status = it.get("status")
            if status not in ("idle", "busy"):
                continue
            busy = status == "busy"
        elif kind == "background":
            state = it.get("state")
            if state not in ("working", "blocked"):
                continue  # done, failed or stopped: not open
            busy = True
        else:
            continue
        try:
            started = float(it.get("startedAt") or 0)
        except (TypeError, ValueError):
            started = 0.0
        found.append(Open("claude", str(it["sessionId"]), str(it["cwd"]), busy, kind,
                          str(it.get("name") or ""), started))
    return found


def claude_sessions(run: Callable | None = None) -> list[Open]:
    """The claude sessions open on this machine, or none if claude cannot say."""
    from .refine import _agent_env, named, resolve

    cli = named("claude")
    exe = resolve(cli) if cli is not None else None
    if not exe:
        return []
    try:
        done = (run or subprocess.run)(
            [exe, "agents", "--json", "--all"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=LOOKUP_SEC,
            cwd=os.path.abspath(os.sep), env=_agent_env(cli),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_claude(done.stdout or "") if done.returncode == 0 else []


def codex_sessions(threads: Callable[[], list[dict]] | None = None) -> list[Open]:
    """The codex sessions open in a terminal, from the daemon they run on
    (`flow.codex_daemon`); none when no codex terminal has started it."""
    from . import codex_daemon

    try:
        listed = (threads or codex_daemon.open_threads)()
    except codex_daemon.DaemonError:
        return []
    found = []
    for t in listed:
        cwd = t.get("cwd") or ""
        status = (t.get("status") or {}).get("type")
        if not t.get("id") or not cwd or status not in ("idle", "active"):
            continue
        name = t.get("name") or (t.get("preview") or "")[:60]
        try:
            started = float(t.get("createdAt") or 0)
        except (TypeError, ValueError):
            started = 0.0
        found.append(Open("codex", str(t["id"]), str(cwd), status == "active",
                          "interactive", str(name), started))
    return found


#: How recently an opencode session must have been used to count as the one somebody
#: has open. opencode's service keeps every session it ever ran and says only which are
#: running *right now* (`/api/session/active`, "sessions whose agent is running right
#: now in this server process") - nothing marks a session as open in a terminal. So the
#: session in the folder that is working, or was used within the hour, stands for it.
#: The gap left: a side chat from an earlier run of Flow, used within the hour, looks
#: like the person's own - this run remembers only the sessions it opened itself.
OPENCODE_RECENT_SEC = 3600.0


def _opencode_api(*args: str, run: Callable | None = None) -> dict | None:
    """One request to the opencode service through `opencode api` (it holds the key)."""
    from .refine import _agent_env, named, resolve

    cli = named("opencode")
    exe = resolve(cli) if cli is not None else None
    if not exe:
        return None
    try:
        done = (run or subprocess.run)(
            [exe, "api", *args], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=LOOKUP_SEC,
            cwd=os.path.abspath(os.sep), env=_agent_env(cli),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        data = json.loads(done.stdout or "")
    except ValueError:
        return None
    return data if isinstance(data, dict) and done.returncode == 0 else None


def opencode_sessions(api: Callable[..., dict | None] | None = None,
                      now: float | None = None) -> list[Open]:
    """The opencode session in each folder that is working or was just used."""
    from . import acp

    api = api or _opencode_api
    listed = (api("GET", "/api/session") or {}).get("data") or []
    if not isinstance(listed, list) or not listed:
        return []
    running = (api("GET", "/api/session/active") or {}).get("data") or {}
    if not isinstance(running, (dict, list, set)):
        running = {}
    now = time.time() if now is None else now
    found = []
    for it in listed:
        if not isinstance(it, dict) or not str(it.get("id", "")).startswith("ses"):
            continue
        sid = it["id"]
        if acp.is_own_session(sid) or not it.get("outcome"):
            # Flow's own (a side chat, a spare, a job), or one that has never answered:
            # the spare an ACP connection opens ahead of time is exactly that, and was
            # the first "open session" this found - which then could not be forked.
            continue
        loc = it.get("location")
        cwd = (loc.get("directory") if isinstance(loc, dict) else None) or ""
        times = it.get("time")
        times = times if isinstance(times, dict) else {}
        busy = sid in running
        try:
            updated = float(times.get("updated") or 0) / 1000.0
            started = float(times.get("created") or 0) / 1000.0
        except (TypeError, ValueError):
            continue
        if not cwd or not (busy or now - updated <= OPENCODE_RECENT_SEC):
            continue
        found.append(Open("opencode", sid, cwd, busy, "interactive",
                          str(it.get("title") or ""), started))
    return found


#: The agents whose open sessions Flow can see, by `refine.Cli.name`.
FINDERS: dict[str, Callable[[], list[Open]]] = {
    "claude": claude_sessions, "codex": codex_sessions, "opencode": opencode_sessions}


def ask_copy(agent: str, session_id: str, prompt: str, *, timeout: float,
             cwd: str | None = None, cancel: threading.Event | None = None,
             model: str = "", effort: str = "", on_chunk=None,
             api: Callable[..., dict | None] | None = None,
             image: str | None = None) -> tuple[str | None, str]:
    """Ask a copy of an open session, never the session itself.

    A copy knows the whole conversation and leaves the person's own session as it was:
    nothing added to its history, its mode and permissions untouched. How each agent
    gives one (measured 2026-12-04):

    - **claude**: ACP `session/load` is itself a copy; the terminal does not show it.
    - **codex**: an ephemeral, read-only fork through its daemon (`flow.codex_daemon`).
    - **opencode**: ACP `session/load` is *not* a copy - it asked the real session and
      left it in plan mode - so the service forks it first (0.6 s), the fork is asked,
      and the fork is deleted afterwards.
    """
    from . import acp

    if agent == "codex":
        from . import codex_daemon
        return codex_daemon.ask_copy(session_id, prompt, timeout=timeout, cancel=cancel,
                                     on_chunk=on_chunk, image=image)
    if agent == "opencode":
        if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
            return None, "opencode would not copy that session"
        api = api or _opencode_api
        fork = (api("POST", f"/api/session/{session_id}/fork", "-d", "{}") or {}).get("data")
        fid = fork.get("id") if isinstance(fork, dict) else None
        if not isinstance(fid, str) or not _SESSION_ID.fullmatch(fid):
            return None, "opencode would not copy that session"
        try:
            out, reason, _ = acp.POOL.invoke("opencode", prompt, timeout=timeout, cwd=cwd,
                                             cancel=cancel, model=model, effort=effort,
                                             on_chunk=on_chunk, session_id=fid,
                                             image=image)
        finally:
            api("DELETE", f"/api/session/{fid}")
        return out, reason
    out, reason, _ = acp.POOL.invoke(agent, prompt, timeout=timeout, cwd=cwd, cancel=cancel,
                                     model=model, effort=effort, on_chunk=on_chunk,
                                     session_id=session_id, image=image)
    return out, reason


def find(cwd: str | None, agents: list[str], finders: dict | None = None) -> Open | None:
    """The session to talk to for the project at `cwd`, or None for a side chat.

    Only sessions started in that very folder count: the project is the folder Flow's
    workspace names. Of several, an idle one beats a busy one, a terminal beats a
    background job (that is the conversation somebody is having; a job was handed off),
    and the most recently started wins after that.
    """
    if not cwd:
        return None
    finders = FINDERS if finders is None else finders
    enabled = [(agent, finders[agent]) for agent in agents if finders.get(agent) is not None]
    if not enabled:
        return None
    lock = threading.Lock()
    done = threading.Condition(lock)
    remaining = len(enabled)
    here: list[Open] = []

    def probe(finder: Callable[[], list[Open]]) -> None:
        nonlocal remaining
        found: list[Open] = []
        try:
            found = [s for s in finder() if same_dir(s.cwd, cwd)]
        except Exception:
            found = []
        with lock:
            if found:
                here.extend(found)
            remaining -= 1
            done.notify_all()

    if len(enabled) == 1:
        probe(enabled[0][1])
    else:
        for agent, finder in enabled:
            threading.Thread(target=probe, args=(finder,), daemon=True,
                             name=f"session-find-{agent}").start()
        deadline = time.monotonic() + LOOKUP_SEC
        with lock:
            while remaining > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                done.wait(left)
            snapshot = list(here)
        here = snapshot
    if not here:
        return None
    return sorted(here, key=lambda s: (s.busy, s.kind != "interactive", -s.started))[0]
