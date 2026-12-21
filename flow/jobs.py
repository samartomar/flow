"""Hand-off jobs: "go do it" gives the task to an agent that works in the background
(decisions.md 2026-12-04, "Companions").

**Plan, then ask** (chosen by the owner, 2026-12-04). A job starts in the agent's
read-only or plan mode, looks at the code, and stops with a plan. The pill says it needs
you; the card shows the plan; nothing changes until you say go ahead. Then the job moves
to the agent's mode that edits files but still asks before anything else, and every
later request - a command to run, a question - comes back to the card the same way.

The same shape works for every agent measured (2026-12-04, "add a line to README.md"),
though they show their plan two ways:

- **as a permission request** - claude ("Approve Plan") and Kimi ("ExitPlanMode") ask
  to leave plan mode, with the plan in the request. The request is held open until you
  answer: refusing it ends claude's turn with no text at all, and Kimi re-plans in a loop.
- **as the end of a turn** - codex (`read-only`) and opencode (`plan`) answer with the
  plan and stop. Going ahead is moving them to an editing mode and saying so.

Each job has an agent process of its own, apart from the warm one Refine and Ask share:
a job runs for minutes and waits on a person, and neither may hold up a rewrite.

Every change of state is reported through `on_change(job)`, on whichever thread it
happened: the session hops to its own.
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Callable, NamedTuple

from . import acp

#: What a job is told, around the task.
HANDOFF = (
    "Flow is handing you this task from a spoken conversation. Look into it, then reply "
    "with a short plan: what you would change and how you would check it. You are in a "
    "read-only mode - change nothing until the plan is approved.\n\n{task}"
)
APPROVED = (
    "The plan is approved. Go ahead: make the changes and check them. Ask before "
    "anything that is not part of the plan."
)

WORKING, NEEDS_YOU, DONE, FAILED, STOPPED = "working", "needs you", "done", "failed", "stopped"

#: The labels on the card's two buttons for a plan that ended a turn.
GO, NOT = "Go ahead", "Not this"

#: Options the card never offers, whatever the agent puts on the list: they would stop
#: the agent asking at all, which is not what "plan, then ask" agreed to.
_NEVER = re.compile(r"bypass|yolo|full.?access|auto mode|use auto", re.I)


class Option(NamedTuple):
    id: str
    label: str
    #: ACP's kind: allow_once, allow_always, reject_once, reject_always.
    kind: str

    @property
    def allows(self) -> bool:
        return self.kind.startswith("allow")


class Question(NamedTuple):
    """What a job needs you for."""

    #: "a plan for fixing the hotkey test", "run npm test".
    title: str
    #: The plan, the command, the diff - what to read before answering.
    detail: str
    #: Go ahead first, Not this last.
    options: tuple[Option, ...]
    #: Approving it ends the read-only plan (the job may change files from then on).
    plan: bool
    #: The id of the agent's request held open, or None for a plan that ended a turn.
    rid: object = None


class Job:
    def __init__(self, num: int, agent: str, task: str, title: str, cwd: str):
        self.num, self.agent, self.task, self.title, self.cwd = num, agent, task, title, cwd
        self.state = WORKING
        #: The agent's latest words: the plan, then the report of what it did.
        self.text = ""
        #: What it is doing now, from its tool calls ("Read README.md").
        self.doing = ""
        self.question: Question | None = None
        self.reason = ""
        self.started = time.time()
        self.ended: float | None = None
        #: "plan" until a plan is approved, then "edit".
        self.phase = "plan"
        self._agent: acp.Agent | None = None
        self._sid = ""
        self._options: list[dict] = []
        self._answered = threading.Event()
        self._choice: Option | None = None
        self._stop = threading.Event()
        self._in_turn = False

    @property
    def open(self) -> bool:
        return self.state in (WORKING, NEEDS_YOU)


def _text_of(tool_call: dict) -> str:
    """The readable part of a permission request: a plan, a command, a diff."""
    raw = tool_call.get("rawInput")
    if isinstance(raw, dict):
        for key in ("plan", "command", "cmd"):
            if isinstance(raw.get(key), str) and raw[key].strip():
                return raw[key].strip()
    parts = []
    for block in tool_call.get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "diff":
            parts.append(f"{block.get('path', '')}\n- {block.get('oldText', '')}\n"
                         f"+ {block.get('newText', '')}".strip())
        inner = block.get("content")
        if isinstance(inner, dict) and inner.get("type") == "text":
            parts.append(str(inner.get("text", "")).strip())
    return "\n\n".join(p for p in parts if p)


def _options(raw: list) -> tuple[Option, ...]:
    """The agent's options as the card offers them: one way on, one way back.

    A plain yes/no (claude's "Approve Plan", a command to run) keeps its first allow and
    its first reject. An agent asking a question with several answers (Kimi's
    AskUserQuestion arrives as a permission request whose options are the answers) keeps
    them all, in its order, so `Job.detail` can list them."""
    opts = [Option(str(o.get("optionId")), str(o.get("name") or o.get("optionId")),
                   str(o.get("kind") or ""))
            for o in raw if isinstance(o, dict) and o.get("optionId") is not None]
    opts = [o for o in opts if not _NEVER.search(f"{o.id} {o.label}")]
    allows = [o for o in opts if o.allows]
    rejects = [o for o in opts if not o.allows]
    once = [o for o in allows if o.kind == "allow_once"]
    if len(once) > 1:
        return tuple(once + rejects[:1])
    first = once[:1]
    return tuple(first + rejects[:1])


class Jobs:
    """The hand-off jobs of one Flow session."""

    def __init__(self, on_change: Callable[[Job], None],
                 resolver: Callable[[str], tuple[str, ...] | None] = acp.resolve_route,
                 env: Callable[[str], dict] | None = None):
        self.on_change, self.resolver, self.env = on_change, resolver, env or acp._env
        self.jobs: list[Job] = []
        self._lock = threading.RLock()

    # -- what the pill reads ---------------------------------------------------------

    def working(self) -> int:
        with self._lock:
            return sum(1 for j in self.jobs if j.state == WORKING)

    def waiting(self) -> list[Job]:
        """The jobs that need you, oldest first."""
        with self._lock:
            return [j for j in self.jobs if j.state == NEEDS_YOU]

    def get(self, num: int) -> Job | None:
        with self._lock:
            return next((j for j in self.jobs if j.num == num), None)

    def can_run(self, agent: str) -> bool:
        return self.resolver(agent) is not None

    # -- what the person does --------------------------------------------------------

    def start(self, agent: str, task: str, title: str, cwd: str | None,
              model: str = "", effort: str = "") -> Job:
        with self._lock:
            job = Job(len(self.jobs) + 1, agent, task, title, cwd or os.getcwd())
            self.jobs.append(job)
        threading.Thread(target=self._run, args=(job, model, effort), daemon=True,
                         name=f"job-{job.num}").start()
        return job

    def answer(self, num: int, option_id: str) -> bool:
        """Answer what job `num` asked, with one of its question's options."""
        notify = False
        with self._lock:
            job = next((j for j in self.jobs if j.num == num), None)
            if job is None or not job.open or job.state != NEEDS_YOU or job.question is None:
                return False
            q = job.question
            pick = next((o for o in q.options if o.id == option_id), None)
            if pick is None:
                return False
            job.question = None
            if q.rid is None:
                job._choice = pick
                job.state = WORKING
                job._answered.set()
                notify = True
            agent = job._agent
        if q.rid is None:
            if notify:
                self._changed(job)
            return True
        if agent is None:
            self._end(job, FAILED, f"{job.agent} is not running")
            job._stop.set()
            return True
        if q.plan and pick.allows:
            try:
                switched = self._to_edit_mode(job, wait=True)
            except acp.AgentError as exc:
                try:
                    agent.reply(q.rid, {"outcome": {"outcome": "cancelled"}})
                except acp.AgentError:
                    pass
                self._end(job, FAILED, str(exc))
                job._stop.set()
                return True
            if not switched:
                try:
                    agent.reply(q.rid, {"outcome": {"outcome": "cancelled"}})
                except acp.AgentError:
                    pass
                self._end(job, FAILED, f"{job.agent} offers no mode that edits and still asks")
                job._stop.set()
                return True
        if not (q.plan and not pick.allows):
            changed = False
            with self._lock:
                if job.open and job.question is None and job.state == NEEDS_YOU:
                    if q.plan and pick.allows:
                        job.phase = "edit"
                    job.state = WORKING
                    changed = True
            if changed:
                self._changed(job)
        try:
            agent.reply(q.rid, {"outcome": {"outcome": "selected", "optionId": pick.id}})
        except acp.AgentError as exc:
            self._end(job, FAILED, str(exc))
            job._stop.set()
            return True
        if q.plan and not pick.allows:
            # "Not this" on a plan: the job is over, not sent back to plan again.
            self._end(job, STOPPED, "you turned the plan down")
            job._stop.set()
            return True
        return True

    def stop(self, num: int) -> bool:
        with self._lock:
            job = next((j for j in self.jobs if j.num == num), None)
            if job is None or not job.open:
                return False
            q, job.question = job.question, None
            agent = job._agent
            in_turn = job._in_turn
            job.state, job.reason, job.ended = STOPPED, "stopped", time.time()
            job._stop.set()
            job._answered.set()
        if q is not None and q.rid is not None and agent is not None:
            try:
                agent.reply(q.rid, {"outcome": {"outcome": "cancelled"}})
            except acp.AgentError:
                pass
        if not in_turn and agent is not None:
            agent.close()
        self._changed(job)
        return True

    def shutdown(self) -> None:
        with self._lock:
            snapshot = list(self.jobs)
            agents = []
            for job in snapshot:
                if job.open:
                    job._stop.set()
                    job._answered.set()
                if job._agent is not None:
                    agents.append(job._agent)
        for agent in agents:
            agent.close()

    # -- the job's own thread --------------------------------------------------------

    def _changed(self, job: Job) -> None:
        try:
            self.on_change(job)
        except Exception:
            pass  # a listener's failure is not the job's

    def _end(self, job: Job, state: str, reason: str = "") -> None:
        changed = False
        with self._lock:
            if job.open:
                job.state, job.reason, job.ended = state, reason, time.time()
                job.question = None
                changed = True
        if changed:
            self._changed(job)

    def _to_edit_mode(self, job: Job, wait: bool) -> bool:
        with self._lock:
            options = list(job._options)
            agent = job._agent
            sid = job._sid
        pick = acp.edit_mode(options)
        if pick is None or agent is None:
            return False
        params = {"sessionId": sid, "configId": pick[0], "value": pick[1]}
        if wait:
            agent.request("session/set_config_option", params, min(5.0, acp.START_SEC))
        else:
            # On a permission answer: send without waiting, and do not retain the response id.
            agent.send_request("session/set_config_option", params, forget=True)
        return True

    def _run(self, job: Job, model: str, effort: str) -> None:
        argv = self.resolver(job.agent)
        if not argv:
            self._end(job, FAILED, f"{job.agent} has no ACP route here")
            return
        route = acp.ROUTES.get(job.agent)
        agent = acp.Agent(job.agent, argv, self.env(job.agent),
                          route.meta if route else {})
        with self._lock:
            if not job.open or job._stop.is_set():
                return
            job._agent = agent
        try:
            agent.start()
            session = agent.new_session(job.cwd)
            sid = session["sessionId"]
            options = session.get("configOptions") or []
            with self._lock:
                job._sid = sid
                job._options = options
            if not any(isinstance(o, dict) and o.get("category") == "mode" for o in options):
                self._end(job, FAILED, f"{job.agent} has no read-only mode to plan in")
                return
            modes = {o.get("id") for o in options if isinstance(o, dict) and o.get("category") == "mode"}
            applied_modes: dict[str, str] = {}
            for cid, value in acp.choose_config(options, model, effort):
                try:
                    agent.request("session/set_config_option",
                                  {"sessionId": sid, "configId": cid, "value": value},
                                  acp.START_SEC)
                    if cid in modes:
                        applied_modes[cid] = value
                except acp.AgentError as exc:
                    if cid in modes:
                        self._end(job, FAILED, f"{job.agent} would not stay read-only: {exc}")
                        return
            if not acp.has_read_only_mode(options, applied_modes):
                self._end(job, FAILED, f"{job.agent} has no read-only mode to plan in")
                return
            agent.ask_with(sid, lambda msg: self._asked(job, msg))
            agent.listen(sid, lambda msg: self._update(job, msg))
            prompt = HANDOFF.format(task=job.task)
            while True:
                with self._lock:
                    if not job.open or job._stop.is_set():
                        return
                    job._in_turn = True
                try:
                    stop = self._turn(job, prompt)
                finally:
                    with self._lock:
                        job._in_turn = False
                with self._lock:
                    if not job.open:
                        return
                    if stop == "cancelled":
                        cancelled = True
                    else:
                        cancelled = False
                    editing = job.phase == "edit"
                if cancelled:
                    self._end(job, STOPPED, f"{job.agent} stopped")
                    return
                if editing:
                    self._end(job, DONE)
                    return
                # A plan that ended the turn: ask, and wait as long as it takes.
                with self._lock:
                    if not job.open or job._stop.is_set():
                        return
                    job.question = Question(f"{job.agent}'s plan for {job.title}", job.text,
                                            (Option("go", GO, "allow_once"),
                                             Option("not", NOT, "reject_once")), True)
                    job.state = NEEDS_YOU
                self._changed(job)
                job._answered.wait()
                job._answered.clear()
                with self._lock:
                    if not job.open:
                        return
                    choice = job._choice
                if choice is None or not choice.allows:
                    self._end(job, STOPPED, "you turned the plan down")
                    return
                if not self._to_edit_mode(job, wait=True):
                    self._end(job, FAILED, f"{job.agent} offers no mode that edits and "
                                           f"still asks")
                    return
                with self._lock:
                    if not job.open:
                        return
                    job.phase = "edit"
                prompt = APPROVED
        except acp.AgentError as exc:
            self._end(job, FAILED, str(exc))
        finally:
            agent.close()

    def _turn(self, job: Job, prompt: str) -> str:
        """One prompt, waited for; its stop reason, or "cancelled" once stopped."""
        with self._lock:
            agent = job._agent
            sid = job._sid
            job.text = ""
        rid = agent.send_request("session/prompt", {
            "sessionId": sid, "prompt": [{"type": "text", "text": prompt}]})
        while True:
            if job._stop.is_set():
                try:
                    agent.notify("session/cancel", {"sessionId": sid})
                    agent.response(rid, acp.CANCEL_GRACE_SEC)
                except acp.AgentError:
                    pass
                return "cancelled"
            result = agent.response(rid, 0.1)
            if result is not None:
                return str(result.get("stopReason") or "end_turn")

    def _update(self, job: Job, msg: dict) -> None:
        update = (msg.get("params") or {}).get("update") or {}
        kind = update.get("sessionUpdate")
        with self._lock:
            if kind == "agent_message_chunk":
                content = update.get("content") or {}
                if content.get("type") == "text":
                    piece = content.get("text", "")
                    if isinstance(piece, str) and piece and len(job.text) < acp.OUTPUT_MAX_CHARS:
                        job.text += piece[:acp.OUTPUT_MAX_CHARS - len(job.text)]
            elif kind == "tool_call" and update.get("title"):
                job.doing = str(update["title"])[:80]

    def _asked(self, job: Job, msg: dict) -> None:
        """A permission request: held open, and put to the person."""
        params = msg.get("params") or {}
        call = params.get("toolCall") or {}
        options = _options(params.get("options") or [])
        with self._lock:
            agent = job._agent
            if not job.open or not options:
                asked = False
            else:
                title = str(call.get("title") or "a request")
                kind = str(call.get("kind") or "")
                raw = call.get("rawInput")
                plan = (
                    job.phase == "plan"
                    and (
                        kind == "switch_mode"
                        or (
                            kind in ("", "plan")
                            and isinstance(raw, dict)
                            and isinstance(raw.get("plan"), str)
                            and bool(raw["plan"].strip())
                        )
                    )
                )
                detail = _text_of(call)
                if len(options) > 2:
                    detail = (detail + "\n\n" if detail else "") + "\n".join(
                        f"{i}. {o.label}" for i, o in enumerate(options[:-1], 1))
                job.question = Question(f"{job.agent}'s plan for {job.title}" if plan
                                        else f"{job.agent} asks: {title}", detail or job.text,
                                        options, plan, msg["id"])
                job.state = NEEDS_YOU
                asked = True
        if not asked:
            if agent is not None:
                try:
                    agent.reply(msg["id"], {"outcome": {"outcome": "cancelled"}})
                except acp.AgentError:
                    pass
            return
        self._changed(job)
