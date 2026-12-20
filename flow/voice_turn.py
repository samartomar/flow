"""Local controls for explicit spoken turns. No model is asked whether to send."""
import re

from .edits import SEND_ENTER_WORD, SEND_WORD, _trigger


def trigger_words(session):
    words = getattr(session, "send_words", None)
    if isinstance(words, tuple) and len(words) == 2 and all(isinstance(w, str) for w in words):
        return words
    return SEND_WORD, SEND_ENTER_WORD


def split_turn(text, words):
    """Use Dictate's grammar. Restrict phonetic variants to isolated Ask commands."""
    if _trigger(text, words) == "enter":
        return "", "send"
    if words[1] == "go " + words[0]:
        token = re.sub(r"[\s,.!?-]+", "", text.casefold())
        command = "go" + words[0]
        if words[0] == "tango" and token in ("gotimeboo", "gotimeboogotimeboo", "goodangle"):
            return "", "retry"
        if token in (command, command * 2) or (
                words[0] == "tango" and token in ("gotengo", "gotanggo", "gochango")):
            return "", "send"
    return text.strip(), ""


def blocks_send(text):
    """Check the draft too, since a pause can split a veto from the command."""
    return bool(re.search(
        r"\b(?:(?:do not|don['’]?t|never|not to|dont)\s+(?:\w+\s+){0,2}(?:send|submit)\b"
        r"|(?:not now|cancel|never mind|wait|the phrase|the command|hold on|i said|say|called|quote|type|write|literal)\s*[.!?,]*\s*$)",
        text, re.I))


_STOP = re.compile(
    r"(?:^|(?<=[.!?])\s+)(?:(?:please|let['’]?s)\s+)?(?:stop listening|stop live|end live|"
    r"(?:end|stop|turn off) (?:the )?hands[- ]free(?: mode)?|stop here|that['’]?s all for now)"
    r"(?: now)?[.!?]*\s*$", re.I)


def spoken_turn(text, words):
    """Only a complete final sentence can share a segment with the request."""
    body = text.strip()
    trimmed = body
    while (stop := _STOP.search(trimmed)):
        before = trimmed[:stop.start()].rstrip()
        if blocks_send(before):
            return body, ""
        trimmed = before
    if trimmed != body:
        return trimmed, "stop"
    end = re.search(r"(?<=[.!?])\s+([^.!?]+[.!?]*)$", body)
    if end and words[1] == "go " + words[0]:
        prefix = body[:end.start()]
        phrase = re.sub(r"\s+", " ", end[1].rstrip(".!?").lower())
        if phrase == words[1]:
            if blocks_send(prefix):
                return body, ""
            return prefix, "send"
        if split_turn(end[1], words)[1] == "retry":
            if blocks_send(prefix):
                return body, ""
            return prefix, "retry"
    # Without an ASR sentence boundary the command could be prose.
    phrase = words[1].strip()
    parsed = split_turn(body, words)
    if parsed[1]:
        return parsed
    if phrase and not blocks_send(body):
        candidate = re.search(r"(?i)[ ,]+(" + re.escape(phrase) + r")[.!?]*$", body)
        if (candidate and not blocks_send(body[:candidate.start()])
                and not re.search(r"(?i)\b(?:mention|about|phrase|command|word|means?|saying|repeat)\b",
                                  body[:candidate.start()])):
            return body[:candidate.start()].strip(), "retry"
    return parsed


def playback_control(text):
    """Only an explicit interruption can leave playback monitoring."""
    words = text.strip().rstrip("!?.")
    if _STOP.fullmatch(words):
        return "stop_session", ""
    if re.fullmatch(r"(?i)(?:please )?(?:stop(?: speaking| talking| voice)?|wait|hold on)", words):
        return "interrupt", ""
    correction = re.fullmatch(r"(?is)(?:wait|hold on|stop speaking|stop talking)[ ,.!]+"
                              r"((?:actually|i meant|i mean|sorry|no)\b.*)", words)
    if correction:
        return "interrupt", correction[1]
    return None


def terminology(text):
    """Only normalize unambiguous spoken technical names in the outgoing copy."""
    text = re.sub(r"\bgrill with docs?\b[.?]?(?=\s+skill\b)", "grill-with-docs", text, flags=re.I)
    text = re.sub(r"\bagents\s+dot\s+(?:m\s*d|markdown)\b", "AGENTS.md", text, flags=re.I)
    text = re.sub(r"\b((?:have|use|using|enable|built|added) (?:a |the |our )?dictionary) future\b(?!\s+tense)",
                  r"\1 feature", text, flags=re.I)
    text = re.sub(r"\bworking work ?tree\b", "working tree", text, flags=re.I)
    return re.sub(r"\bsession load cannon\b", "session load canon", text, flags=re.I)


def spoken_digest(text):
    """Choose complete statements in source order, preserving a closing question."""
    if text.lstrip().startswith(("--- a/", "diff --git ")):
        return "There's a proposed code change in Ask. Review it before applying."
    clean = re.sub(r"(```|~~~)[\s\S]*?(?:\1|$)", "\n", text)
    clean = re.sub(r"!?\[([^\]]+)\]\([^)]+\)", r"\1", clean)
    clean = re.sub(r"https?://\S+", "the link", clean)
    clean = re.sub(r"(?m)^\s*(?:#+|[-*]|\d+\.)\s+", "", clean).replace("**", "").replace("`", "")
    clean = clean.strip()
    if clean and len(clean) <= 380:
        return clean
    # A short structured recap is better read as a unit. Keep its examples
    # together, even when a sentence splitter would break at "e.g.".
    lines = [line.strip() for line in clean.splitlines() if line.strip()]
    decisions = [line for line in lines if re.match(r"^[\w /-]{2,32}:\s+", line)]
    if len(decisions) >= 2:
        closing = re.search(r"[^.!?\n]+\?$", clean)
        if closing and not decisions[-1].endswith("?"):
            decisions.append(closing[0].strip())
        recap = " ".join(decisions)
        if len(recap) <= 720:
            return recap.replace(" → ", " becomes ")
    parts = list(dict.fromkeys(p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", clean)
                               if p.strip() and not p.endswith(":")))
    priority = re.compile(r"\b(decision|example|conclusion|risk|but|however|cannot|requires?|only|recommend|next|first|test|unverified)\b", re.I)
    chosen = []
    if parts:
        last = len(parts) - 1
        order = ([last] if parts[last].endswith("?") else []) + [0]
        order.extend(i for i, part in enumerate(parts) if priority.search(part))
        for i in dict.fromkeys(order + [last]):
            if sum(len(parts[j]) + 1 for j in chosen) + len(parts[i]) <= 400:
                chosen.append(i)
            if len(chosen) == 3:
                break
    return " ".join(parts[i] for i in sorted(chosen)) or "The full answer is in Ask."
