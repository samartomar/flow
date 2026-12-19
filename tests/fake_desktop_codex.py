"""A native app-server peer for a single ephemeral desktop turn."""
import json
import sys

assert sys.argv[1:] == ["app-server"]


def emit(**msg):
    print(json.dumps(dict(jsonrpc="2.0", **msg)), flush=True)


def response():
    return json.loads(sys.stdin.readline())


def request(name, args, call, thread="eye"):
    emit(id=80, method="item/tool/call", params=dict(threadId=thread, turnId="one",
         callId=call, tool=name, arguments=args))
    return response()["result"]


for line in sys.stdin:
    msg = json.loads(line)
    method = msg["method"]
    if method == "initialize":
        emit(id=msg["id"], result={})
    if method == "thread/start":
        start = msg["params"]
        assert start["ephemeral"] and start["sandbox"] == "read-only"
        assert start["config"]["web_search"] == "disabled"
        for feature in ("shell_tool", "unified_exec", "apps", "hooks", "multi_agent"):
            assert start["config"]["features." + feature] is False
        tools = {tool["name"] for tool in start["dynamicTools"]}
        emit(id=msg["id"], result=dict(thread={"id": "eye"}, model="fake"))
    if method == "turn/start":
        params = msg["params"]
        assert params["input"][1]["url"].startswith("data:image/png;base64,")
        emit(id=msg["id"], result={"turn": {"id": "one"}})
        args = {"action": {"text": "test"}}
        assert not request("flow_action", args, "foreign", "another")["success"]
        if "flow_action" in tools:
            assert params["collaborationMode"]["mode"] == "default"
            assert request("flow_action", args, "first")["success"]
            assert not request("flow_action", args, "first")["success"]
            image = request("flow_observe", {}, "next")
            assert image["contentItems"][1]["type"] == "inputImage"
        else:
            assert tools == {"flow_highlight"}
            assert params["collaborationMode"]["mode"] == "plan"
            assert not request("flow_action", args, "unauthorized")["success"]
        emit(method="item/agentMessage/delta", params=dict(threadId="eye", delta="interim"))
        emit(method="item/started", params=dict(threadId="eye", item={"type": "agentMessage"}))
        emit(method="item/agentMessage/delta", params=dict(threadId="eye", delta="Done"))
        emit(method="turn/completed", params=dict(threadId="eye", turn={"status": "completed"}))
