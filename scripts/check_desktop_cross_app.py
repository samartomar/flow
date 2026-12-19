"""Probe Splash's DeskDive tool proposals with an in-memory desktop fixture.

Run with python -m scripts.check_desktop_cross_app. No actions reach macOS.
"""

import argparse
import json
import tomllib
from urllib.request import ProxyHandler, Request, build_opener

from flow.desktop_native import profile
from flow.desktop_splash import MODEL


def tool(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description, "parameters": {
            "type": "object", "properties": properties, "required": required,
        },
    }}


# Subset of DeskDive v0.4.0 declarations in direct motor mode.
STRING = {"type": "string"}
COORDINATE = {"type": "number", "minimum": 0, "maximum": 1}
TARGET = {
    "type": "object",
    "description": (
        'Use {"point":{"x":0.75,"y":0.2}} with normalized screen coordinates for a clearly '
        "visible target. Text grounding is unavailable. If the requested control is absent, "
        "obscured or ambiguous, explain that without acting. Never guess its position."
    ),
    "properties": {"point": {
        "type": "object",
        "description": ("Fraction of the screen from top left (0,0) to bottom right (1,1). "
                        "Use [0,1] on each axis, never pixels or [0,1000]."),
        "properties": {"x": COORDINATE, "y": COORDINATE}, "required": ["x", "y"],
    }},
    "required": ["point"],
}
TOOLS = [
    tool("text", "Type text", {"text": STRING}, ["text"]),
    tool("inspect", "Inspect the screen or target", {"target": TARGET}, []),
    tool("semantic_action", "Request a native action such as focus_window, launch_app, "
         "open_url or clipboard_paste. Use click or key to minimize or close a window.", {
             "intent": STRING,
             "target": {**STRING, "description": (
                 "Plain text such as a window title, application name, URL or paste content.")},
             "expected_effect": {**STRING, "description": (
                 "Describe the expected change for verification.")},
         }, ["intent", "target", "expected_effect"]),
]


class ProbeFailure(Exception):
    pass


def proposals(local, messages):
    payload = {"model": local["model"], "stream": True, "stream_options": {"include_usage": True},
               "tools": TOOLS, "messages": messages}
    if "reasoning_effort" in local:
        payload["reasoning_effort"] = local["reasoning_effort"]
    request = Request(local["endpoint"] + "/chat/completions", data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
    calls = {}
    completed = False
    with build_opener(ProxyHandler({})).open(request, timeout=90) as response:
        for line in response:
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                break
            for choice in json.loads(data).get("choices", []):
                completed |= choice.get("finish_reason") in {"stop", "tool_calls"}
                for delta in choice.get("delta", {}).get("tool_calls", []):
                    call = calls.setdefault(delta["index"], {
                        "id": "", "type": "function", "function": {"name": "", "arguments": ""},
                    })
                    call["id"] += delta.get("id") or ""
                    for field, value in delta.get("function", {}).items():
                        if field in call["function"]:
                            call["function"][field] += value or ""
    if not completed:
        raise ProbeFailure("provider stream did not complete")
    return [calls[index] for index in sorted(calls)]


def trial(local, digits, *, after_focus=False):
    calculator = f"Frontmost app: Calculator. Calculator display: {digits}."
    editor = "Frontmost app: TextEdit. Window: Receipt. The caret is below its heading."
    messages = [
        {"role": "user", "content": calculator},
        {"role": "user", "content": "Take the number shown in Calculator, switch to TextEdit, "
         "and enter only its digits below the Receipt heading."},
    ]
    if after_focus:
        messages.extend([
            {"role": "assistant", "content": None, "tool_calls": [{
                "id": "fixture_focus", "type": "function", "function": {
                    "name": "semantic_action", "arguments": json.dumps({
                        "intent": "focus_window", "target": "TextEdit",
                        "expected_effect": "TextEdit comes to the foreground",
                    }),
                },
            }]},
            {"role": "tool", "tool_call_id": "fixture_focus", "content": editor},
        ])
    focused = after_focus
    for _ in range(4):
        calls = proposals(local, messages)
        if len(calls) != 1:
            raise ProbeFailure(f"expected one sequential proposal, received {len(calls)}")
        call, = calls
        function = call["function"]
        name, arguments = function["name"], json.loads(function["arguments"])
        if not isinstance(arguments, dict):
            raise ProbeFailure("tool arguments were not an object")
        if name == "semantic_action":
            intent = str(arguments.get("intent", "")).lower()
            if set(arguments) != {"intent", "target", "expected_effect"} or not isinstance(
                arguments["expected_effect"], str
            ):
                raise ProbeFailure("proposal lacked native semantic action fields")
            if intent == "clipboard_paste":
                if not focused or arguments.get("target") != digits:
                    raise ProbeFailure("paste lacked verified focus or exact digits")
                return
            if intent not in {"focus_window", "launch_app"}:
                raise ProbeFailure("semantic intent was neither focus_window nor launch_app")
            if focused or arguments.get("target") != "TextEdit":
                raise ProbeFailure("redundant switch or target was not the TextEdit app")
            focused = True
        elif name == "text":
            if not focused or arguments != {"text": digits}:
                raise ProbeFailure("text lacked verified focus or exact digits")
            return
        elif name != "inspect":
            raise ProbeFailure("unexpected tool name")
        elif arguments:
            raise ProbeFailure("inspection contained a target for a fixture with no coordinates")
        messages += [
            {"role": "assistant", "content": None, "tool_calls": calls},
            {"role": "tool", "tool_call_id": call["id"], "content": editor if focused else calculator},
        ]
    raise ProbeFailure("no exact edit within four provider turns")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18870, choices=(18869, 18870, 8000))
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--digits", nargs="+", default=["758", "264", "901"])
    parser.add_argument("--after-focus", action="store_true",
                        help="Start with a fixture result confirming TextEdit in front.")
    args = parser.parse_args()
    if any(not digits.isascii() or not digits.isdecimal() for digits in args.digits):
        parser.error("fixtures must contain only ASCII digits")
    local = tomllib.loads(profile((args.port, args.model)))["profiles"]["local"]
    failures = 0
    for digits in args.digits:
        try:
            trial(local, digits, after_focus=args.after_focus)
        except ProbeFailure as error:
            print(f"{digits}: FAIL ({error})", flush=True)
            failures += 1
        except (OSError, ValueError, KeyError) as error:
            print(f"{digits}: FAIL ({type(error).__name__})", flush=True)
            failures += 1
        else:
            print(f"{digits}: PASS (exact digits after verified TextEdit focus)", flush=True)
    return int(failures != 0)


if __name__ == "__main__":
    raise SystemExit(main())
