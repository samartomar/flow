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


def custom_key(name: str) -> str:
    """The key a choice called `name` is stored under: the prefix and a slug."""
    slug = "-".join("".join(c if c.isalnum() else " " for c in name.lower()).split())
    return CUSTOM_PREFIX + (slug[:NAME_MAX] or "custom")


def resolve(catalog, key, own, edits):
    """Resolve an edited built-in or custom choice within one catalog."""
    if key in catalog.BUILT_IN:
        choice = catalog.BUILT_IN[key]
        if key == catalog.NONE or not edits.get(key):
            return choice
        return AskChoice(key, choice.label, edits[key])
    for entry in own:
        if entry["key"] == key:
            return AskChoice(key, entry["name"], entry["instructions"])
    return catalog.BUILT_IN[catalog.NONE]
