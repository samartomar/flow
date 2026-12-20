"""Standalone fake, prefixed with a shebang and MODE by test_deskdive."""
import base64, struct, zlib
import json
import os
import sys

assert os.path.samefile(os.environ["HOME"], os.getcwd())
assert set(os.environ) <= {"PATH", "HOME", "TMPDIR", "LC_CTYPE", "LANG", "XPC_FLAGS", "XPC_SERVICE_NAME", "__CF_USER_TEXT_ENCODING"}
assert sys.argv[1:] == ["mcp"]
schemas = dict(desktop_observe="monitor_id max_size", desktop_act="action envelope update",
               overlay_annotate="shapes envelope base_revision", session_stop="",
               session_resume="", session_status="")
def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def observe(args):
    assert args == {"monitor_id": "1", "max_size": [1600, 1600]}
    bounds = dict(x=-2, y=0, width=2, height=2)
    header = struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0)
    png = (bytes.fromhex("89504e470d0a1a0a") + chunk(b"IHDR", header)
           + chunk(b"IDAT", zlib.compress(bytes(18))) + chunk(b"IEND", b""))
    envelope = dict(session_id="session", generation_id=1, command_id="mcp-1",
                    observation_id=1, scene_revision=0, seq=1)
    meta = dict(bounds=bounds, width=2, height=2, observation_id=1, envelope=envelope,
                monitors=[dict(id="1", bounds=bounds)])
    if MODE == "wrong_monitor":
        meta["monitors"][0]["id"] = "2"
    if MODE == "wrong_bounds":
        bounds["x"] = 0
    if MODE == "huge":
        meta["height"] = 10000000
    if MODE == "corrupt":
        png = png[:-1]
    if MODE == "foreign":
        envelope["session_id"] = "unrelated"
    if MODE == "aspect":
        meta["width"] = 15
    return dict(content=[dict(type="text", text=json.dumps(meta)),
                         dict(type="image", mimeType="image/png", data=base64.b64encode(png).decode())])


types = dict(monitor_id="string", max_size="array", shapes="array", base_revision="integer")
if MODE in ("v4", "v41"):
    schemas["desktop_observe"] += " roi since_observation_id"
    types["since_observation_id"] = "integer"
state = "ready"
for line in sys.stdin:
    q = json.loads(line)
    if "id" not in q:
        continue
    if q["method"] == "initialize":
        result = dict(protocolVersion="2025-06-18", capabilities={"tools": {}},
                      serverInfo=dict(name="deskdive", version={"v4": "0.4.0", "v41": "0.4.1"}.get(MODE, "0.3.0")))
    elif q["method"] == "tools/list":
        result = dict(tools=[dict(name=k, inputSchema=dict(type="object",
                            properties={key: dict(type=types.get(key, "object")) for key in v.split()})) for k, v in schemas.items()])
    else:
        name = q["params"]["name"]
        if name == "session_stop":
            state = "terminated"
            if MODE == "wait":
                print(json.dumps(late), flush=True)
        if name == "session_resume":
            state = "running"
        result = dict(structuredContent=dict(state=state, session_id="session",
                      generation_id=1, scene_revision=0, next_seq=1))
        args = q["params"]["arguments"]
        if name == "desktop_observe":
            if MODE == "hang":
                import time
                time.sleep(20)
            if MODE in ("pause", "editing"):
                state = "paused" if MODE == "pause" else "editing"
            result = observe(args)
        if name == "desktop_act":
            assert args["envelope"]["observation_id"] == 1
            if MODE == "wait":
                late = dict(jsonrpc="2.0", id=q["id"], result=dict(structuredContent={"status": "executed"}))
                continue
            if "update" in args:
                assert args["update"]["semantic_action"]["intent"] == "focus_window"
                state = "reviewing"
                result = dict(structuredContent={"status": "reviewing"})
            else:
                result = dict(structuredContent=dict(status="verified", verdict={"uncertain": {}}))
        if name == "overlay_annotate":
            if args["shapes"]:
                assert args["envelope"]["command_id"] == "mcp-1"
            else:
                assert args["base_revision"] == 0
            result = dict(structuredContent={"status": "executed"})
    if MODE == "version" and "serverInfo" in result:
        result["serverInfo"]["version"] = "9.9.9"
    if MODE == "schema" and "tools" in result:
        result["tools"][0]["inputSchema"]["properties"]["monitor_id"] = {"type": "integer"}
    if MODE == "wrong_id":
        q["id"] += 1
    if MODE == "exit":
        sys.exit(1)
    if MODE == "malformed":
        print("{", flush=True)
        break
    if MODE == "oversized":
        print("a" * (17 * 1024 * 1024), flush=True)
        break
    print(json.dumps(dict(jsonrpc="2.0", id=q["id"], result=result)), flush=True)
