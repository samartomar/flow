"""A stand-in agent that speaks the Agent Client Protocol over stdio, for tests.

No real CLI is ever started by the ACP tests: this answers `initialize`, `session/new`,
`session/set_model`, `session/prompt` and `session/cancel` the way the six agents
measured on 2026-12-04 did, and its behaviour is steered by environment variables so a
test can make it slow, crash, ask for permission or offer models.

    FAKE_ACP_LOG       file that receives one JSON line per request, with this pid
    FAKE_ACP_DELAY     seconds between answer chunks (default 0)
    FAKE_ACP_CHUNKS    how many chunks the answer is split into (default 3)
    FAKE_ACP_CRASH     "start" exits before answering initialize; "prompt" exits mid-prompt
    FAKE_ACP_PERMIT    "1" asks the client for permission before answering
    FAKE_ACP_MODELS    comma-separated model ids to offer; the first is current
    FAKE_ACP_CONFIG    JSON list of configOptions to offer on session/new
    FAKE_ACP_REFUSE    a configId whose set_config_option is refused
    FAKE_ACP_PLAN      a hand-off job's plan, shown the way the real agents show it:
                       "turn" ends the turn with it (codex, opencode), "permission"
                       asks to leave plan mode with it (claude, Kimi). Read-only modes
                       are `plan` and `read-only`; in any other mode the task is done.
    FAKE_ACP_EDIT_ASK  "1": once editing, ask to run a command before finishing
    FAKE_ACP_NO_IMAGE  "1": say at initialize that prompts take no images

The answer is "ANSWER: " followed by the prompt's text in upper case, so a test can see
which prompt it is reading, and nothing else.
"""

import json
import os
import sys
import threading
import time

LOG = os.environ.get("FAKE_ACP_LOG", "")
DELAY = float(os.environ.get("FAKE_ACP_DELAY", "0") or 0)
CHUNKS = max(1, int(os.environ.get("FAKE_ACP_CHUNKS", "3") or 3))
CRASH = os.environ.get("FAKE_ACP_CRASH", "")
PERMIT = os.environ.get("FAKE_ACP_PERMIT", "") == "1"
MODELS = [m for m in os.environ.get("FAKE_ACP_MODELS", "").split(",") if m]
CONFIG = json.loads(os.environ.get("FAKE_ACP_CONFIG", "[]") or "[]")
REFUSE = os.environ.get("FAKE_ACP_REFUSE", "")
PLAN = os.environ.get("FAKE_ACP_PLAN", "")
EDIT_ASK = os.environ.get("FAKE_ACP_EDIT_ASK", "") == "1"
NO_IMAGE = os.environ.get("FAKE_ACP_NO_IMAGE", "") == "1"
READ_ONLY = ("plan", "read-only")

out_lock = threading.Lock()
cancelled: set[str] = set()
answers: dict[int, dict] = {}
answer_ready = threading.Condition()
sessions = 0
modes: dict[str, str] = {}


log_lock = threading.Lock()


def log(**fields):
    # Locked: a hand-off job's turn logs from its own thread while the main one logs
    # requests, and two appends at once could interleave into a line nobody can read.
    if LOG:
        with log_lock, open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), **fields}) + "\n")


def send(msg):
    with out_lock:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def update(sid, text):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {
        "sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk",
                                     "content": {"type": "text", "text": text}}}})


_asked = [900000]

RUN = {"toolCallId": "t1", "title": "Run npm test", "kind": "execute",
       "rawInput": {"command": "npm test"}}
ALLOW_DENY = [{"optionId": "allow", "name": "Allow", "kind": "allow_once"},
              {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]
#: claude's "Approve Plan", trimmed: the bypass option is one Flow must never offer.
APPROVE_PLAN = {"toolCallId": "p1", "title": "Approve Plan", "kind": "switch_mode",
                "rawInput": {"plan": "PLAN: step one, then step two"}}
PLAN_OPTIONS = [
    {"optionId": "exit-plan-default", "name": "Yes, manually approve edits", "kind": "allow_once"},
    {"optionId": "exit-plan-bypass", "name": "Yes, and bypass permissions", "kind": "allow_always"},
    {"optionId": "reject", "name": "No, keep planning", "kind": "reject_once"}]


def ask_permission(sid, call=None, options=None, timeout=10):
    _asked[0] += 1
    rid = _asked[0]
    send({"jsonrpc": "2.0", "id": rid, "method": "session/request_permission", "params": {
        "sessionId": sid, "toolCall": call or RUN, "options": options or ALLOW_DENY}})
    with answer_ready:
        answer_ready.wait_for(lambda: rid in answers, timeout=timeout)
        return answers.get(rid, {})


def chosen(reply):
    outcome = (reply.get("result") or {}).get("outcome") or {}
    return outcome.get("optionId") if outcome.get("outcome") == "selected" else None


def say_all(sid, rid, answer):
    update(sid, answer)
    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})


def job_prompt(rid, sid):
    """A hand-off job's turn: plan while read-only, do the work otherwise."""
    if modes.get(sid) in READ_ONLY:
        if PLAN == "turn":
            say_all(sid, rid, "PLAN: step one, then step two")
            return
        reply = ask_permission(sid, APPROVE_PLAN, PLAN_OPTIONS, timeout=60)
        log(method="plan_answer", result=reply.get("result"))
        pick = chosen(reply)
        if not pick or pick == "reject":
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
            return
        modes[sid] = "default"
    if EDIT_ASK:
        reply = ask_permission(sid, timeout=60)
        log(method="permission_answer", result=reply.get("result"))
        if sid in cancelled:
            cancelled.discard(sid)
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
            return
    say_all(sid, rid, f"DONE: changed it in {modes.get(sid)} mode")


def prompt(rid, params):
    sid = params["sessionId"]
    text = " ".join(b.get("text", "") for b in params.get("prompt", []) if b.get("type") == "text")
    if PLAN:
        job_prompt(rid, sid)
        return
    if PERMIT:
        reply = ask_permission(sid)
        log(method="permission_answer", result=reply.get("result"))
    if CRASH == "prompt":
        os._exit(3)
    answer = "ANSWER: " + text.upper()
    size = max(1, len(answer) // CHUNKS + 1)
    for i in range(0, len(answer), size):
        if sid in cancelled:
            cancelled.discard(sid)
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
            return
        update(sid, answer[i:i + size])
        if DELAY:
            time.sleep(DELAY)
    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})


def main():
    global sessions
    if CRASH == "start":
        sys.exit(2)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method is None:  # a response to one of our own requests
            with answer_ready:
                answers[rid] = msg
                answer_ready.notify_all()
            continue
        log(method=method, params=params)
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": 1, "agentInfo": {"name": "fake", "version": "0"},
                "agentCapabilities": {"loadSession": True,
                                      "promptCapabilities": {"image": not NO_IMAGE}}}})
        elif method == "session/new":
            sessions += 1
            result = {"sessionId": f"s{os.getpid()}-{sessions}"}
            if CONFIG:
                result["configOptions"] = CONFIG
            if MODELS:
                result["models"] = {"currentModelId": MODELS[0],
                                    "availableModels": [{"modelId": m, "name": m} for m in MODELS]}
            send({"jsonrpc": "2.0", "id": rid, "result": result})
        elif method == "session/load":
            sid = params.get("sessionId")
            # History is replayed before the answer, as claude's adapter does.
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "sessionId": sid, "update": {"sessionUpdate": "user_message_chunk",
                                             "content": {"type": "text", "text": "old question"}}}})
            update(sid, "OLD HISTORY ")
            result = {"configOptions": CONFIG} if CONFIG else {}
            send({"jsonrpc": "2.0", "id": rid, "result": result})
        elif method == "session/set_model":
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/set_config_option":
            if params.get("configId") == REFUSE:
                send({"jsonrpc": "2.0", "id": rid, "error": {
                    "code": -32602, "message": f"{REFUSE} cannot be set"}})
            else:
                if params.get("configId") == "mode":
                    modes[params.get("sessionId")] = params.get("value")
                send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/prompt":
            threading.Thread(target=prompt, args=(rid, params), daemon=True).start()
        elif method == "session/cancel":
            cancelled.add(params.get("sessionId"))
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid,
                  "error": {"code": -32601, "message": f"{method} not supported"}})


if __name__ == "__main__":
    main()
