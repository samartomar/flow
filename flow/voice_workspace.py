"""Provider-independent, bounded workspace context and explicit document creation."""
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import os
import re


@dataclass
class Conversation:
    """Only one active conversation owns these handles. Never persist them."""
    key: tuple = ()
    agy_id: str = ""
    kiro_id: str = ""
    acp_session: tuple | None = None
    interview: str = ""
    opening: str = ""
    skills: tuple = ()
    access: str = "Explore"
    excerpts: bool = True
    unverified_link: bool = False
    progress: str = ""
    spoken: bool = True
    brief: bool = False


_URL = re.compile(r"(?i)\b(?:https?://|www\.|github\.com/)[^\s<>]+")


def external_review(request, conversation):
    """Don't ask a model to simulate browsing. Links in pasted material are references."""
    if not _URL.search(request):
        return ""
    conversation.unverified_link = True
    rest = _URL.sub("", request).strip()
    if len(rest) > 600 or (rest and not re.search(
            r"(?i)\b(review|check|inspect|look|read|open|evaluate|assess|compare|summari[zs]e|"
            r"feasib\w*|project|repo|link|integrat\w*|analy[zs]e)\b", rest)):
        return ""
    return ("I can't open that link in hands-free Ask. Paste the README or select a local "
            "checkout so I can review the actual project.")


def redact_links(text):
    return _URL.sub("[unverified link]", text)


def _excerpt(root, relative, limit):
    path = root / relative
    try:
        if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
            return ""
        with path.open("rb") as f:
            data = f.read(limit)
        return "" if b"\0" in data else data.decode("utf-8", "replace").strip()
    except (ValueError, OSError, RuntimeError):
        return ""


def short_reply(request):
    return bool(re.fullmatch(
        r"(?i)(?:yes|yeah|yep|no|sure|okay|ok|right|correct|(?:i )?agree[d]?|that.s right|that.s the idea)"
        r"(?:[, ]+that works)?[.! ]*", request.strip()))


def _source_evidence(root, request):
    """Read a bounded set of relevant files from disk, including unchanged sources."""
    from .ask_access import git
    terms = set(re.findall(r"[a-z]{4,}", request.lower()))
    terms -= set("about this that what have from your with should which project grill more code file files".split())
    if terms & {"preferences", "settings", "defaults", "default", "profile"}:
        terms.update(("settings", "profile", "default", "schema"))
    if terms & {"scroll", "scrolling", "autoscroll"}:
        terms.update(("editor", "scroll", "window"))
    changed = set()
    if terms & {"changes", "changed", "review", "diff"}:
        try:
            status = git(root, "status", "--porcelain=v1", "--no-renames", "--ignore-submodules=all", "-z")
            changed = {entry[3:] for entry in status.split("\0") if entry}
        except OSError:
            pass
    try:
        paths = set(git(root, "ls-files", "-z", "--", "*.py", "*.js", "*.ts", "*.tsx", "*.go",
                        "*.swift", "*.java", "*.rs", "*.kt", "*.css", limit=131072).split("\0"))
    except OSError:
        paths = set()
    candidates = []
    for name in changed | paths:
        if not re.fullmatch(r"[\w/-]+\.(?:py|js|ts|tsx|md|go|swift|java|rs|kt|css)", name):
            continue
        if re.search(r"secret|credential|password|private.key|vendor/|node_modules/", name, re.I):
            continue
        stem = Path(name).stem.lower()
        score = sum(4 if term == stem else 1 for term in terms if term in stem)
        if score or name in changed:
            candidates.append((-score, name not in changed, name))
    parts = []
    for _, _, name in sorted(candidates)[:4]:
        lines = _excerpt(root, name, 96000).splitlines()
        hits = []
        for number, line in enumerate(lines, 1):
            if re.search(r"secret|credential|password|api.?key|token|private.key", line, re.I):
                continue
            if any(term in line.lower() for term in terms):
                score = sum(term in line.lower() for term in terms)
                if "schema" in terms and re.search(r"\bSCHEMA\b", line):
                    score += 4
                hits.append((-score, number, f"{name}:{number} {line.strip()[:155]}"))
        if hits:
            parts.append("\n".join(hit for _, _, hit in sorted(hits)[:6])[:640])
        elif name in changed:
            parts.append("Changed path only: " + name)
    return "\n".join(parts)[:2600]


_SKILL_DIRS = (".agents/skills", ".claude/skills", ".codex/skills", ".agent/skills",
               ".kiro/skills", ".gemini/skills", ".gemini/antigravity/skills")


def inventory(cwd, request, conversation):
    """Name local skill definitions without sending their contents to a provider."""
    if not (re.search(r"(?i)\b(skills?|frameworks?|extensions?)\b", request)
            and re.search(r"(?i)\b(which|what|list|show|available|installed|loaded)\b", request)
            and re.search(r"(?i)\b(available|installed|loaded|have|list|show|discover)\b", request)):
        return ""
    if not conversation.excerpts:
        return "Workspace excerpts are off. Enable them to check local skill folders."
    if not cwd or not Path(cwd).is_dir():
        return "Choose a workspace to check its skills."
    from itertools import islice
    root = Path(cwd).resolve()
    found = set()
    groups = []
    limited = False
    for label, base in (("Workspace", root), ("User", Path.home().resolve())):
        for folder in _SKILL_DIRS:
            directory = base / folder
            try:
                if not directory.resolve().is_relative_to(base):
                    continue
                with os.scandir(directory) as entries:
                    items = list(islice(entries, 257))
                limited |= len(items) > 256
                names = sorted(entry.name for entry in items[:256]
                               if entry.name not in found and re.fullmatch(r"[\w.-]{1,80}", entry.name)
                               and entry.is_dir(follow_symlinks=False)
                               and _excerpt(base, f"{folder}/{entry.name}/SKILL.md", 128))
            except (OSError, RuntimeError):
                continue
            if names:
                groups.append(f"{label} {folder} — " + ", ".join(names))
                found.update(names)
    conversation.skills = tuple(sorted(found))
    notes = _excerpt(root, "AGENTS.md", 8192)
    frameworks = [name for name in ("Matt Pocock", "aih-extensions")
                  if name.casefold() in notes.casefold()]
    summary = f"I found {len(found)} local skill definitions."
    if frameworks:
        summary += " AGENTS.md mentions " + " and ".join(frameworks) + "."
    summary += " These files don't confirm what the CLI has loaded."
    if limited:
        summary += " I checked up to 256 entries per folder."
    return "\n".join([summary, *groups])


def _skills(root):
    for base in (root, Path.home().resolve()):
        for folder in _SKILL_DIRS:
            for name in ("grill-me", "grill-with-docs", "grilling", "domain-modeling"):
                text = _excerpt(base, f"{folder}/{name}/SKILL.md", 2000)
                if text:
                    yield name, text


def inspect_project(cwd, request, conversation=None):
    """Called on the Ask worker. Never include workspace material in transformations."""
    if not cwd:
        return ""
    root = Path(cwd).resolve()
    if not root.is_dir():
        return ""
    grill = re.search(r"\bgrill(?:ing)?(?:[ -]with[ -]docs?|[ -]me)?\b", request, re.I)
    if conversation is not None and re.search(r"\b(?:end|stop|finish) (?:the )?(?:interview|grilling)\b", request, re.I):
        conversation.interview = ""
        return ""
    mentioned = grill
    if grill and not re.search(
            r"(?i)(?:^|[.!?,]\s*|\b(?:please|let.s|start|begin|use|can you|could you)\s+)"
            r"grill(?:ing|[ -]me|[ -]with[ -]docs?)\b(?!\s+(?:available|installed|skill|work|mean))", request):
        grill = None
    if grill and conversation is not None:
        conversation.interview = "grill-with-docs" if "with" in grill[0].lower() else "grill-me"
    interview = getattr(conversation, "interview", "")
    if not (mentioned or interview or re.search(
            r"\b(project|workspace|repo|repository|codebase|code|review|changes|implementation|settings|defaults|skills?|frameworks?|extensions?|agents\.md)\b",
            request, re.I)):
        return ""
    parts = []
    # For short confirmations the conversation and interview instructions
    # suffice. Still include the project on substantive or explicit requests.
    confirmation = interview and short_reply(request)
    if not confirmation:
        source = _source_evidence(root, request)
        if source:
            parts.append("Current workspace source excerpts\n" + source)
        instructions = _excerpt(root, "AGENTS.md", 1800)
        if instructions:
            parts.append("AGENTS.md\n" + instructions)
            for ref in dict.fromkeys(re.findall(r"\bdocs/[\w/-]+\.md\b", instructions)):
                if len(parts) >= 3:
                    break
                excerpt = _excerpt(root, ref, 700)
                if excerpt:
                    parts.append(ref + "\n" + excerpt)
        intro = _excerpt(root, "README.md", 900)
        if intro:
            parts.append("README.md\n" + intro)
    if mentioned or interview or re.search(r"\bskills?\b", request, re.I):
        skills = {}
        for name, text in _skills(root):
            skills.setdefault(name, text)
        if conversation is not None:
            conversation.skills = tuple(skills)
        parts.append("Discovered interview skills: " + (", ".join(skills) or "none"))
        if grill or interview:
            selected = interview or "grill-me"
            delegated = "grilling" in skills.get(selected, "").lower()
            chosen = (selected,) if selected in skills and not delegated else (selected, "grilling")
            if selected == "grill-with-docs":
                chosen += ("domain-modeling",)
            for name in chosen:
                if name in skills:
                    parts.append(name + " skill\n" + skills[name])
    return "\n\n".join(parts)[:11000]


def save_answer(cwd, text):
    """A confirmed, visible answer only. Never use a model-supplied path."""
    if not cwd or not text.strip():
        raise ValueError("Choose a workspace and an answer first.")
    for number in range(1, 1000):
        name = f"Ask-{date.today().isoformat()}-{number}.md"
        try:
            with (Path(cwd) / name).open("x", encoding="utf-8") as f:
                f.write(text.rstrip() + "\n")
            return name
        except FileExistsError:
            continue
    raise ValueError("Choose a workspace with room for another Ask document.")


def _replacement(root, text):
    """One unambiguous exact hunk in one existing, ordinary source file."""
    match = re.fullmatch(
        r"--- a/([a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*\.(?:py|js|ts|tsx|md|go|swift|java|rs|kt|css))\n"
        r"\+\+\+ b/\1\n@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@[^\n]*\n"
        r"((?:[-+ ][^\n]*\n)+)", text.strip("\n") + "\n")
    if not match:
        raise ValueError("Ask for a single unified diff for one existing source file.")
    name, body = match.groups()
    path = root / name
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 1_000_000:
        raise ValueError("Choose an ordinary source file inside the selected workspace.")
    with path.open("rb") as stream:
        raw = stream.read(1_000_001)
    if len(raw) > 1_000_000 or b"\0" in raw or path.stat().st_nlink != 1:
        raise ValueError("Choose a small text file without links.")
    newline = "\r\n" if b"\r\n" in raw else "\n"
    original = raw.decode("utf-8")
    lines = body.split("\n")[:-1]
    before, after = (''.join(line[1:] + newline for line in lines if line[0] != skip)
                     for skip in ("+", "-"))
    start = original.find(before)
    if (not before.strip() or not after.strip() or before == after or start < 0
            or (start and original[start - 1] != "\n") or original.find(before, start + 1) >= 0):
        raise ValueError("The proposed change does not match exactly once. Request a fresh diff.")
    return path, raw, original.replace(before, after, 1).encode("utf-8")


def apply_answer(cwd, text):
    """Called after the user reviewed the exact hunk. No shell, staging or commit."""
    import tempfile
    import stat
    if not cwd:
        raise ValueError("Choose a workspace first.")
    path, prior, updated = _replacement(Path(cwd).resolve(), text)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        pending = Path(f.name)
        try:
            f.write(updated)
            f.close()
            pending.chmod(stat.S_IMODE(path.stat().st_mode) & 0o777)
            if path.resolve() != path or path.read_bytes() != prior:
                raise ValueError("The file changed. Review a fresh diff.")
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
    return path.name
