"""Which viewpoint Ask takes (GLOSSARY.md).

A perspective is a named viewpoint Ask answers from, with instructions the user can read and
change (decisions.md 2026-11-24, "You choose, Flow does not guess"). One is selected and
stays selected until changed, in Flow Home or the pill's menu, exactly as a style is for
Refine. **No perspective** is the default and adds no viewpoint.

A perspective is instructions only. It works on the question and the conversation; it reads
nothing else - no calendar, mail or task list. Reading those was left for the owner to
raise later, and a perspective that needs them says so in its own words rather than pretending.

Pure and platform-neutral, like `kinds`: imported by the session and the profile on every
platform, and it knows nothing about where the question came from.
"""

from __future__ import annotations

from .ask_choices import AskChoice as Perspective, TEXT_MAX

FIELD = "perspective"
TITLE = "perspective"
NONE = "none"
ARCHITECTURE = "architecture"
BUSINESS = "business"

#: The built-ins. Each says *how to look* and leaves the answer to the question: a perspective
#: that tells the model what to conclude would be an opinion with a name on it.
BUILT_IN: dict[str, Perspective] = {
    NONE: Perspective(NONE, "No perspective", ""),
    ARCHITECTURE: Perspective(ARCHITECTURE, "Architecture", (
        "Answer as a pragmatic software architect. Look at structure before detail: the "
        "components involved, the boundaries between them, and what depends on what. "
        "Name the trade-offs plainly - what each option costs in complexity, coupling, "
        "operations and future change - and say which you would choose and why. Point "
        "out risks and the decisions that are hard to reverse. Where the question is "
        "about this workspace's code, ground the answer in it."
    )),
    BUSINESS: Perspective(BUSINESS, "Business", (
        "Answer from a business point of view. Lead with the outcome that matters: "
        "value to users or customers, cost, time, and risk. Say what it would take, "
        "what it unlocks, and what it puts at stake, in plain words a non-engineer can "
        "act on. Where there is a choice, recommend one and say why; where the facts "
        "needed are missing, name them rather than guessing."
    )),
}

#: The order Flow Home and the menu offer them in: none first, because it is the default.
ORDER: tuple[str, ...] = (NONE, ARCHITECTURE, BUSINESS)

# Short explanations for the same choices in Home and the conversation picker.
SUMMARIES = {
    NONE: "Answer without an added viewpoint.",
    ARCHITECTURE: "Explore components, dependencies and trade-offs.",
    BUSINESS: "Weigh customer value, cost, timing and risk.",
}


#: What `framing` adds to a question asked through a perspective. Named as a viewpoint, not as
#: a rule, for `refine._APP_PROMPT`'s reason: the question asked is what the user wants
#: answered, and a standing preference must not beat it.
_CLAUSE = ("\n\nAnswer through the {name} perspective - a viewpoint to take, not a change to "
           "the question:\n{instructions}")


def clause(name: str, instructions: str) -> str:
    """What a question asked through a perspective carries, or "" for no perspective."""
    text = instructions.strip() if isinstance(instructions, str) else ""
    if not text:
        return ""
    label = name.strip() if isinstance(name, str) and name.strip() else "selected"
    return (_CLAUSE.replace("{name}", label)
            .replace("{instructions}", text[:TEXT_MAX]))
