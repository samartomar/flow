"""Provider preferences and conversation continuity. No account data is stored in a profile."""
import re

from . import refine

NAMES = ("codex", "claude", "agy", "kiro-cli")


def valid_model(value):
    return isinstance(value, str) and (not value or bool(
        re.fullmatch(r"[\w][\w. :/()@+\[\]-]{0,119}", value)))


def clean(data, default=None):
    if not isinstance(data, dict):
        return {}
    result = {}
    if data.get("selected") in (*NAMES, "auto"):
        result["selected"] = data["selected"]
    if isinstance(data.get("models"), dict):
        result["models"] = {k: v for k, v in data["models"].items()
                            if k in NAMES and valid_model(v)}
    if isinstance(data.get("efforts"), dict):
        result["efforts"] = {k: v for k, v in data["efforts"].items()
                             if k in NAMES and v in (*refine.EFFORTS, "default")}
    return result


def preferences(s):
    data = clean(getattr(getattr(s, "profile", None), "agents", {}))
    data["selected"] = getattr(getattr(s, "cli", None), "name", "auto")
    return data


def conversation_cli(s):
    """A reply records the actual provider, even after an automatic retry."""
    entries = getattr(s, "exchanges", ()) or ()
    for kind in ("answered", "asked"):
        for entry in reversed(entries):
            if entry.get("kind") == kind and entry.get("cli") in NAMES:
                return refine.named(entry["cli"])
    return getattr(s, "cli", None)


def config(s, *, chat=False):
    data = preferences(s)
    cli = conversation_cli(s) if chat else getattr(s, "cli", None)
    name = getattr(cli, "name", "auto")
    if name == "auto" and (data.get("models") or data.get("efforts")):
        return dict(cli=None, model="", effort="low", preferences=data)
    if name == "kiro-cli" and name in data.get("models", {}) and not data["models"][name]:
        return dict(cli=cli, model="", effort=data.get("efforts", {}).get(name, "default"))
    if name == data["selected"] and name != "agy":
        return dict(cli=cli, model=getattr(s, "cli_model", ""), effort=getattr(s, "cli_effort", "low"))
    return dict(cli=cli, model=data.get("models", {}).get(name, ""),
                effort=data.get("efforts", {}).get(name, "low"))


def update(s, body):
    """Validate a complete edit before changing anything. Called on the session thread."""
    data = preferences(s)
    selected = body.get("cli", data["selected"])
    name = body.get("provider", selected)
    if selected not in (*NAMES, "auto") or name not in (*NAMES, "auto"):
        raise ValueError("Unknown agent.")
    if "task" in body:
        raise ValueError("Choose a default agent in Settings.")
    if not valid_model(body.get("model", "")) or body.get("effort", "default") not in (*refine.EFFORTS, "default"):
        raise ValueError("Check the model name and reasoning level.")
    for key in ("model", "effort"):
        if key in body:
            if name == "auto":
                raise ValueError("Choose an agent first.")
            data.setdefault(key + "s", {})[name] = body[key].strip()
    for agent in (body.get("cli", "auto"), name):
        if agent != "auto" and not refine.resolve(refine.named(agent)):
            raise ValueError("That agent is not installed.")
    data["selected"] = selected
    if data["selected"] != getattr(getattr(s, "cli", None), "name", "auto") and (
            getattr(s, "agent_busy", False) or getattr(s, "asking", False)):
        raise ValueError("Wait for the answer before changing agents.")
    profile = getattr(s, "profile", None)
    if profile is None:
        raise ValueError("Agent preferences require a profile.")
    previous = getattr(profile, "agents", {})
    profile.agents = data
    if profile.save() is False:
        profile.agents = previous
        raise ValueError("Could not save agent preferences.")
    if "cli" in body:
        s.set_cli(refine.named(selected))
    if selected != "auto" and ("cli" in body or name == selected):
        s.cli_model = data.get("models", {}).get(selected, "")
        s.cli_effort = data.get("efforts", {}).get(selected, "low")
    elif selected == "auto":
        s.cli_model, s.cli_effort = "", "low"
    return data
