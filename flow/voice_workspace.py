"""Native Ask session state and the optional Grill Me fallback."""
from dataclasses import dataclass
from pathlib import Path
import re


@dataclass
class Conversation:
    workspace: str | None = None
    native_id: str = ""
    provider: str = ""
    excerpts: bool = True
    progress: str = ""
    implementing: bool = False
    plan_ready: bool = False
    acp_session: tuple | None = None
    trusted: bool = False
    keep_history: bool = True


_SKILL_DIRS = (".agents/skills", ".claude/skills", ".codex/skills", ".agent/skills",
               ".kiro/skills", ".gemini/skills", ".gemini/antigravity/skills")


def interview_request(request):
    """A skill name in a question about availability is not an invocation."""
    match = re.search(
        r"(?i)(?:^|[.!?,]\s*|\b(?:please|let.s|start|begin|use|can you|could you)\s+)"
        r"/?grill(ing|[ -]me|[ -]with[ -]docs?)\b(?!\s+(?:available|installed|skill|work|mean))",
        request)
    if match:
        return "grill-with-docs" if "with" in match[1].lower() else "grill-me"
    if re.search(r"(?i)(?:^|[.!?]\s+)(?:i (?:have|have got)|i.ve got) an idea\b.{0,75}?"
                 r"\b(?:discuss|talk through|explore|stress.test)\b|"
                 r"\b(?:let.s|can we|i (?:want|would like) to) (?:discuss|explore|talk through) "
                 r"(?:my|an|this) idea\b", request):
        return "grill-me"
    return ""


_MAX_SKILL_DEPTH = 16


def ask_input(question, cwd):
    if interview_request(question) != "grill-me":
        return question
    if cwd:
        here = Path(cwd).resolve()
        ancestors = (here, *here.parents[:_MAX_SKILL_DEPTH])
        root = next((p for p in ancestors if (p / ".git").exists()), here)
        for directory in ancestors:
            if any((directory / folder / name / "SKILL.md").is_file()
                   for folder in _SKILL_DIRS for name in ("grill-me", "grilling")):
                return question
            if directory == root:
                break
    return (question + "\n\nGrill Me: Stress-test this idea with me. Explore the decision "
            "tree, check assumptions against available evidence and recommend answers. "
            "Track what we settle and what remains open.")
