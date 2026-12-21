"""On-demand CLI discovery. Only normalized status and model choices reach Home."""
import json
import os
import re
import subprocess
import threading
import time

from . import agents, refine

STATUS = {"codex": ["login", "status"], "claude": ["auth", "status", "--json"],
          "agy": ["login", "--status"], "kiro-cli": ["whoami"]}
LOGIN = {"codex": ["login"], "claude": ["auth", "login"], "agy": ["login"],
         "kiro-cli": ["login", "--license", "free"]}


def models(name, output, labels=None):
    if name == "codex":
        rows = json.loads(output)["result"]["data"]
        return {m["model"]: [e["reasoningEffort"] for e in m.get("supportedReasoningEfforts", [])
                             if e["reasoningEffort"] in refine.EFFORTS]
                for m in rows if not m.get("hidden") and agents.valid_model(m["model"])}
    if name == "kiro-cli":
        return {m["model_name"]: [] for m in json.loads(output)["models"]
                if agents.valid_model(m["model_name"])}
    if name == "claude":
        return {alias: ["low", "medium", "high"] for alias in ("sonnet", "opus", "haiku")}
    names = []
    for line in output.splitlines():
        value = re.sub(r"\x1b\[[0-9;]*m", "", line).strip(" •*-\t").split("  ")[0]
        key, sep, label = value.partition("\t")
        if sep and key and agents.valid_model(key) and label.strip():
            names.append(key)
            if labels is not None:
                labels[key] = label.strip()[:120]
        elif value.startswith(("Gemini ", "Claude ", "GPT-")) and agents.valid_model(value):
            names.append(value)
    return dict.fromkeys(names, [])


class Catalog:
    def __init__(self):
        self.lock = threading.RLock()
        self.cache = {}
        self.active = set()
        self.pending_login = set()
        self.children = set()
        self.closed = threading.Event()

    def close(self):
        with self.lock:
            self.closed.set()
            children = list(self.children)
            self.children.clear()
        for child in children:
            refine._kill_tree(child)

    def run(self, name, args, *, rpc=False, login=False):
        cli = refine.named(name)
        path = refine.resolve(cli)
        if not path:
            raise OSError
        with self.lock:
            if self.closed.is_set():
                raise OSError
            child = subprocess.Popen([path, *args], cwd=os.path.abspath(os.sep),
                                     env=refine._agent_env(cli), text=True, encoding="utf8",
                                     errors="replace", stderr=subprocess.DEVNULL,
                                     stdin=subprocess.PIPE if rpc else subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL if login else subprocess.PIPE,
                                     start_new_session=os.name != "nt",
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.children.add(child)
        timer = threading.Timer(180 if login else 15, refine._kill_tree, args=(child,))
        timer.daemon = True
        timer.start()
        try:
            if login:
                return child.wait(), ""
            remaining = 1024 * 1024
            if rpc:
                for message in [{"id": 1, "method": "initialize", "params": {
                        "clientInfo": {"name": "flow", "version": "1.0"}}},
                        {"method": "initialized"}, {"id": 2, "method": "model/list", "params": {}}]:
                    child.stdin.write(json.dumps(message) + "\n")
                    child.stdin.flush()
                    if "id" in message:
                        while True:
                            line = child.stdout.readline(remaining + 1)
                            if not line or len(line) > remaining:
                                raise OSError("Incomplete or oversized model list")
                            remaining -= len(line)
                            try:
                                msg = json.loads(line)
                            except ValueError:
                                continue
                            if isinstance(msg, dict) and msg.get("id") == message["id"]:
                                if message["id"] == 2:
                                    return 0, line
                                break
                raise OSError
            output = child.stdout.read(remaining + 1)
            if len(output) > remaining:
                raise OSError("Oversized agent response")
            return child.wait(), output
        finally:
            timer.cancel()
            refine._kill_tree(child)
            try:
                child.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
            for stream in (child.stdin, child.stdout):
                if stream:
                    stream.close()
            with self.lock:
                self.children.discard(child)

    def discover(self, name, login):
        result = {"status": "unknown", "models": {}}
        try:
            if not refine.resolve(refine.named(name)):
                result["status"] = "missing"
                return
            if login:
                self.run(name, LOGIN[name], login=True)
            code, _ = self.run(name, STATUS[name])
            if code:
                result["status"] = "signed-out" if code == 1 else "unknown"
                return
            result["status"] = "connected"
            args = {"codex": ["app-server"], "agy": ["models"],
                    "kiro-cli": ["chat", "--list-models", "--format", "json"]}
            if name == "claude":
                result["aliases"] = True
                output = ""
            else:
                code, output = self.run(name, args[name], rpc=name == "codex")
                if code:
                    return
            result["models"] = models(name, output, result.setdefault("labels", {}))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        finally:
            next_login = False
            with self.lock:
                self.cache[name] = time.monotonic(), result
                if not self.closed.is_set() and name in self.pending_login:
                    self.pending_login.discard(name)
                    self.cache[name] = time.monotonic(), dict(result, status="signing-in")
                    next_login = True
                else:
                    self.active.discard(name)
            if next_login:
                threading.Thread(target=self.discover, args=(name, True), daemon=True).start()

    def read(self, refresh="", login=""):
        with self.lock:
            for name in agents.NAMES:
                stamp, old = self.cache.get(name, (-float("inf"), {}))
                if self.closed.is_set():
                    continue
                if name in self.active:
                    if login == name:
                        self.pending_login.add(name)
                        self.cache[name] = stamp, dict(old, status="signing-in")
                    continue
                if name not in (refresh, login) and time.monotonic() - stamp < 300:
                    continue
                self.active.add(name)
                self.cache[name] = stamp, dict(old, status="signing-in" if login == name else "checking")
                threading.Thread(target=self.discover, args=(name, login == name), daemon=True).start()
            return {name: result for name, (_, result) in self.cache.items()}
