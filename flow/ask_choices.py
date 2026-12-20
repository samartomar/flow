"""Shared storage and display rules for the two independent Ask preferences."""

from dataclasses import dataclass

CUSTOM_PREFIX = "my:"
NAME_MAX = 40
TEXT_MAX = 4000


@dataclass(frozen=True)
class AskChoice:
    key: str
    label: str
    instructions: str


def slug_key(name: str, fallback: str = "custom", prefix: str = CUSTOM_PREFIX, limit: int = NAME_MAX) -> str:
    """Build a prefixed slug key from `name`, falling back when empty or non-string."""
    text = name.lower() if isinstance(name, str) else ""
    slug = "-".join("".join(c if c.isalnum() else " " for c in text).split())
    return prefix + (slug[:limit] or fallback)


def custom_key(name: str) -> str:
    """The key a choice called `name` is stored under: the prefix and a slug."""
    return slug_key(name, "custom", CUSTOM_PREFIX, NAME_MAX)


def resolve(catalog, key, own, edits):
    """Resolve an edited built-in or custom choice within one catalog."""
    if isinstance(key, str) and key in catalog.BUILT_IN:
        choice = catalog.BUILT_IN[key]
        edit = edits.get(key) if isinstance(edits, dict) else None
        if key == catalog.NONE or not isinstance(edit, str) or not edit.strip():
            return choice
        return AskChoice(key, choice.label, edit.strip()[:TEXT_MAX])
    if isinstance(key, str) and isinstance(own, (list, tuple)):
        for entry in own:
            if not isinstance(entry, dict) or entry.get("key") != key:
                continue
            name, instructions = entry.get("name"), entry.get("instructions")
            if isinstance(name, str) and name.strip() and isinstance(instructions, str):
                return AskChoice(key, " ".join(name.split())[:NAME_MAX],
                                 instructions.strip()[:TEXT_MAX])
    return catalog.BUILT_IN[catalog.NONE]
