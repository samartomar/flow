"""Flow owns workspace operations. An agent reply is never a command."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading

LEVELS = ("Explore", "Develop", "Execute")


def allowed(level, action):
    if level not in LEVELS:
        return False
    if action == "document":
        return level == "Execute"
    if action in ("test", "build", "propose", "patch"):
        return level != "Explore"
    return action in ("status", "diff", "branches", "skills")


def capabilities(level):
    text = (f"{level} mode. Flow can inspect Git status, branches, diffs, GitHub branch state "
            "and open pull requests. With project access on, agents can inspect the selected checkout "
            "using supported read tools. Flow requires approval for file changes.")
    if allowed(level, "propose"):
        text += " I can propose changes. Tests and builds require your approval in the workspace menu."
    else:
        text += " Choose Develop for proposed edits, tests or builds."
    if allowed(level, "patch"):
        text += " You can review and apply a single-file patch."
    if allowed(level, "document"):
        text += " You can also confirm a Markdown save."
    return text


def _tool(name):
    from .refine import trusted
    binary = trusted(shutil.which(name))
    if not binary or Path(binary).suffix.lower() in (".cmd", ".bat"):
        raise OSError(name + " unavailable")
    return binary


def _read(argv, cwd, seconds=4, limit=16384):
    from .refine import _kill_tree
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1")
    with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          start_new_session=os.name != "nt",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        timer = threading.Timer(seconds, _kill_tree, args=(proc,))
        timer.start()
        try:
            raw = proc.stdout.read(limit + 1)
            if len(raw) > limit:
                _kill_tree(proc)
                raise OSError("output too large")
            if proc.wait():
                raise OSError("read failed")
            text = raw.decode("utf-8", "replace")
            return text if "\0" in text else text.strip()
        finally:
            timer.cancel()


def git(root, *args, limit=16384):
    return _read([_tool("git"), "--no-pager", "-c", "core.fsmonitor=false", "-c",
                  "core.hooksPath=" + os.devnull, *args], root, limit=limit)


def github(root, branch, head):
    from urllib.parse import quote
    origin = git(root, "config", "--local", "--get", "remote.origin.url")
    match = re.fullmatch(r"(?:git@github\.com:|https://github\.com/|ssh://git@github\.com/)"
                         r"([a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+?)(?:\.git)?/?", origin)
    if not match or ".." in match[1] or match[1].endswith("/."):
        return "GitHub was not checked. Select a repository with a GitHub origin."
    repo = match[1]
    with tempfile.TemporaryDirectory() as scratch:
        def get(path, query):
            return _read([_tool("gh"), "api", "--hostname", "github.com", "--method", "GET",
                          "--jq", query, "repos/" + repo + path], scratch, seconds=6)
        try:
            refs = json.loads(get("/git/matching-refs/heads/" + quote(branch, safe="/"),
                                  "[.[] | [.ref, .object.sha]]"))
            if not isinstance(refs, list):
                raise ValueError
            remote = dict(refs).get("refs/heads/" + branch)
            if remote is None:
                state = "has no matching remote branch"
            elif not re.fullmatch("[a-f0-9]{40,64}", remote):
                raise ValueError
            else:
                state = "matches local HEAD" if remote == head else "differs from local HEAD"
        except (OSError, ValueError, TypeError):
            state = "could not be verified"
        try:
            prs = json.loads(get("/pulls?state=open&per_page=100", "[.[].number]"))
            if not isinstance(prs, list) or not all(type(n) is int for n in prs):
                raise ValueError
            summary = "Open pull requests: " + (", ".join(f"#{n}" for n in prs[:10]) or "none")
            if len(prs) > 10:
                summary += " (first ten)"
        except (OSError, ValueError):
            summary = "Open pull requests could not be verified"
        return f"GitHub {repo}, branch {branch} {state}. {summary}."


def status(root, request):
    if not root:
        return "Select a workspace to inspect Git."
    try:
        report = git(root, "status", "--porcelain=v1", "--branch", "--no-renames",
                     "--ignore-submodules=none").splitlines()
        if not report or not report[0].startswith("## "):
            raise ValueError
    except (OSError, ValueError):
        return "I couldn't verify Git status in this workspace."
    changes = report[1:]
    result = f"Local branch {report[0][3:]} (tracking data from the last fetch). "
    result += (f"{len(changes)} changed or untracked entries." if changes else "Working tree clean.")
    if re.search(r"\b(remote|github|pull requests?|prs?|origin)\b", request, re.I):
        try:
            remote = github(root, git(root, "symbolic-ref", "--short", "HEAD"),
                            git(root, "rev-parse", "HEAD"))
        except OSError:
            remote = "GitHub could not be verified."
        result += "\n" + remote
    if changes:
        result += "\n" + "\n".join(changes[:20])[:1200]
    try:
        if re.search(r"\bbranches\b", request, re.I):
            result += "\nLocal branches:\n" + git(root, "branch", "--list", "--format=%(refname:short)")[:800]
        if re.search(r"\b(diff|differences)\b", request, re.I):
            diff = git(root, "diff", "--no-ext-diff", "--no-textconv", "--stat", "HEAD")
            result += "\nTracked diff:\n" + (diff[:1400] or "No tracked changes.")
    except OSError:
        result += "\nThe additional Git details were unavailable."
    return result


def local_answer(root, request, level):
    if re.search(r"\b(permissions?|restrictions?|blocked|capabilities|allowed to do)\b", request, re.I) and re.search(
            r"\b(you|your|flow|workflow|session|ask)\b", request, re.I):
        return capabilities(level)
    if re.search(r"\b(git|github|working tree|branches|pull requests?|git status|local and remote)\b", request, re.I) and re.search(
            r"\b(status|states?|clean|branches|pull requests?|diff|differences|in sync|up to date)\b", request, re.I):
        return status(root, request)
    return ""


def check_command(root, action):
    """Only explicit, reviewed Python project commands. Never parse agent text."""
    if not root or action not in ("test", "build"):
        raise ValueError("Choose a workspace and a valid check.")
    root = Path(root).resolve()
    if action == "build":
        try:
            return [_tool("uv"), "build", "--wheel", "--offline"]
        except OSError:
            pass
    python = root / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    if not python.is_file():
        python = Path(sys.executable)
        if getattr(sys, "frozen", False):
            raise ValueError("Set up a Python virtual environment in this workspace.")
    args = (["-m", "unittest", "discover", "-s", "tests"] if action == "test" else
            ["-m", "pip", "wheel", "--no-deps", "--no-index", "--no-build-isolation", "."])
    return [str(python), *args]


def run_check(root, command):
    from .refine import _kill_tree
    with tempfile.TemporaryDirectory() as scratch:
        if "--wheel" in command:
            command = [*command, "--out-dir", scratch]
        elif "wheel" in command:
            command = [*command, "--wheel-dir", scratch]
        env = dict(os.environ, TMPDIR=scratch, TEMP=scratch, TMP=scratch, PYTHONDONTWRITEBYTECODE="1")
        with subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                              start_new_session=os.name != "nt",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            try:
                return "passed" if proc.wait(timeout=180) == 0 else "failed"
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                return "timed out"
