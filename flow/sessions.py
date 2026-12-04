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
import subprocess
from typing import Callable, NamedTuple

#: How long the lookup may take before Ask goes ahead without it.
LOOKUP_SEC = 5.0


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
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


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
    from .refine import named, resolve

    cli = named("claude")
    exe = resolve(cli) if cli is not None else None
    if not exe:
        return []
    try:
        done = (run or subprocess.run)(
            [exe, "agents", "--json", "--all"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=LOOKUP_SEC,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_claude(done.stdout or "") if done.returncode == 0 else []


#: The agents whose open sessions Flow can see, by `refine.Cli.name`.
FINDERS: dict[str, Callable[[], list[Open]]] = {"claude": claude_sessions}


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
    here = []
    for agent in agents:
        finder = finders.get(agent)
        if finder is not None:
            here += [s for s in finder() if same_dir(s.cwd, cwd)]
    if not here:
        return None
    return sorted(here, key=lambda s: (s.busy, s.kind != "interactive", -s.started))[0]
