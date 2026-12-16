"""How Ask presents an answer, independently of the chosen perspective."""

from .ask_choices import AskChoice as AnswerStyle, TEXT_MAX

FIELD = "answer_style"
TITLE = "answer style"
NONE = "default"


BUILT_IN = {item.key: item for item in (
    AnswerStyle(NONE, "Default", ""),
    AnswerStyle("concise", "Concise", "Lead with the answer. Keep only essential details."),
    AnswerStyle("detailed", "Detailed", "Explain the reasoning, assumptions and relevant examples."),
    AnswerStyle("step-by-step", "Step-by-step", "Use numbered steps in a logical sequence."),
    AnswerStyle("bullet-points", "Bullet points", "Use short bullets with one point per bullet."),
    AnswerStyle("conversational", "Conversational", "Use friendly, everyday language and natural phrasing."),
)}
ORDER = tuple(BUILT_IN)
SUMMARIES = {k: v.instructions or "Let Ask choose the format." for k, v in BUILT_IN.items()}


def clause(name: str, instructions: str) -> str:
    if not instructions:
        return ""
    return f"\n\nPreferred answer style ({name}), unless the question specifies otherwise:\n{instructions[:TEXT_MAX]}"
