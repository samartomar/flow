"""One-time rewrites. No selection here ever changes a writing or Ask default."""

from dataclasses import dataclass
import secrets
import sys
import time

from . import kinds
from .refine import STYLE_MAX, style_text

PREFIX = "tx:"
PALETTE = "tx:palette"
VIEW_CHANGES = "tx:changes"
RULES = {
    "clean": ("Remove hesitations", "Remove filler words, hesitations and false starts."),
    "short": ("Make more concise", "Remove wordiness and repetition. Keep all facts and requests."),
    "lines": ("Separate requests", "Put each distinct request on its own line."),
    "headings": ("Use section headings", "Group related material under short descriptive headings."),
}
PRESETS = {
    "polish": ("Polish", "Smooth out awkward phrasing while keeping your voice.",
               "Improve clarity, grammar and flow. Preserve the author's tone.", ["clean"]),
    "prompt": ("Write a prompt", "Turn rough ideas into clear instructions for AI.",
               style_text(kinds.PROMPT), ["lines", "headings"]),
    "concise": ("Make concise", "Cut wordiness while keeping the details.",
                "Rewrite as the shortest natural version that retains every requirement.", ["clean", "short"]),
    "list": ("Make a list", "Break a paragraph into clear action items.",
             "Use a bulleted list with one item per point. Preserve order and dependencies.", ["lines"]),
    "professional": ("Professional", "Use a direct, professional tone.",
                     "Use courteous, professional language. Avoid jargon and empty greetings.", ["clean"]),
    "simplify": ("Simplify", "Use plain words and shorter sentences.",
                 "Use plain language and short sentences. Explain complex phrases without losing precision.", []),
}


# Both Notes editors match these ordered rules locally. Patterns are fixed
# and compatible with Python re and WebKit RegExp. Never include user regexes.
NOTE_ACTIONS = {
    "checklist": dict(name="Checklist", rules=[], instructions=(
        "Turn actionable items into a Markdown checklist using - [ ] for open tasks. "
        "Keep completed tasks checked, preserve dates and owners, and do not invent tasks.")),
    "friendly": dict(name="Friendlier", rules=[], instructions=(
        "Use a warm, conversational tone. Preserve all requests and details. "
        "Do not add promises, greetings or sign-offs that were not present.")),
    "summary": dict(name="Summarize", rules=[], instructions=(
        "Summarize the main points briefly. Preserve decisions, names, deadlines and open questions.")),
    "organize": dict(name="Organize", rules=[], instructions=(
        "Group related material under short Markdown headings. Keep all details, links and task states.")),
}
NOTE_PRIORITIES = (
    (r"^(?:dear|hello|hi|hey|subject|good morning|good afternoon)\b", ("professional", "friendly", "concise")),
    (r"^(?:act as|you are |write (?:a |an )?|generate |create |prompt:|your task|instructions:)",
     ("prompt", "polish", "simplify")),
    (r"^[ \t]*(?:[-+*] \[[ xX]\]|[☑☐]) ", ("organize", "concise", "polish")),
    (r"^[ \t]*(?:[-*+•]|\d+[.)]) ", ("checklist", "organize", "concise")),
    (r"\b(?:next steps|to[ -]?do|action items|need to|remember to|first[^.\n]{1,90}then)\b",
     ("checklist", "list", "concise")),
    (r"^(?:meeting notes|minutes|agenda|transcript)\b|^[\s\S]{280}", ("summary", "organize", "concise")),
    (r"\b(?:please|could you|can you|would you)\b", ("friendly", "professional", "concise")),
    ("", ("polish", "concise", "list")),
)


def builtins():
    return {PREFIX + key: dict(name=name, description=desc, instructions=prompt, rules=list(rules))
            for key, (name, desc, prompt, rules) in PRESETS.items()}


def valid(row):
    return (isinstance(row, dict)
            and all(isinstance(row.get(k), str) and row[k].strip() and len(row[k]) <= limit
                    for k, limit in (("name", 40), ("instructions", STYLE_MAX)))
            and isinstance(row.get("rules"), list)
            and all(isinstance(k, str) and k in RULES for k in row["rules"]))


def saved(value):
    if not isinstance(value, dict):
        return {}
    return {key: {k: entry[k] for k in ("name", "instructions", "rules")}
            for key, entry in value.items() if isinstance(key, str)
            and (key in builtins() or key.startswith("tx:custom-")) and valid(entry)}


def catalog(profile):
    rows = builtins()
    for key, entry in saved(getattr(profile, "transforms", {})).items():
        rows[key] = {**rows.get(key, {}), **entry}
    return rows


def instructions(row):
    return "\n".join([row["instructions"].strip(),
                      *(clause for k, (_, clause) in RULES.items() if k in row["rules"])])


@dataclass(frozen=True)
class TransformRequest:
    token: str
    key: str
    selection: object | None
    created: float

    def expired(self):
        return time.monotonic() - self.created > 120


def request(home, key):
    """Capture the target before Home comes forward. Opening never submits any text."""
    selection = None
    if sys.platform == "darwin":
        from .windows_mac import selected_text
        selection = selected_text()
    home.transform_request = TransformRequest(secrets.token_hex(12), key, selection, time.monotonic())
    return home.open("transforms")
