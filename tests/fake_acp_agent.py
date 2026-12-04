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

out_lock = threading.Lock()
cancelled: set[str] = set()
answers: dict[int, dict] = {}
answer_ready = threading.Condition()
sessions = 0


def log(**fields):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), **fields}) + "\n")


def send(msg):
    with out_lock:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def update(sid, text):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {
        "sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk",
                                     "content": {"type": "text", "text": text}}}})


def ask_permission(sid):
    rid = 900000 + int(time.time() * 1000) % 1000
    send({"jsonrpc": "2.0", "id": rid, "method": "session/request_permission", "params": {
        "sessionId": sid, "toolCall": {"toolCallId": "t1", "title": "Run npm test"},
        "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]}})
    with answer_ready:
        answer_ready.wait_for(lambda: rid in answers, timeout=10)
        return answers.get(rid, {})


def prompt(rid, params):
    sid = params["sessionId"]
    text = " ".join(b.get("text", "") for b in params.get("prompt", []) if b.get("type") == "text")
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
                                      "promptCapabilities": {"image": True}}}})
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
