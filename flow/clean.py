"""Rejecting text the model invented rather than heard.

Whisper hallucinates on silence and noise — an artefact of its training data. For a tool
that pastes into the user's document, an invented word is a defect, not a quirk.

Measured on this machine with `base.en` (scripts/hallucination_probe.py):

    input                     no_speech_prob   emitted
    digital silence 3s        0.691            'You'
    quiet noise 3s            -                nothing
    room-ish noise 3s         -                nothing
    louder hiss 2s            0.899            'You'
    genuine 0.4s fragment     0.099            'I need...'
    real speech               0.00017          correct transcription

So `no_speech_prob` separates invention from speech with a wide margin, and the filter is
built around that rather than around a blocklist of phrases.

The bias throughout is deliberate: **dropping a real word is worse than admitting a rare
invented one**, because the user can delete a stray word but cannot recover one that was
never shown. Every rule here needs two independent signals before it discards anything.
"""

from __future__ import annotations

import math
import re

from .lexicon import Lexicon, substitute, substitute_with_spans

#: Above this, the model itself believes there was no speech. Chosen to sit clear of a
#: genuine short fragment (0.099 measured) and below an outright hallucination (0.691).
NO_SPEECH_MAX = 0.6

#: A second, independent signal: poor average token confidence.
LOW_CONFIDENCE = -0.8

#: How far below a speaker's *own* clean-speech confidence counts as unconfident (P8).
#:
#: `avg_logprob` is not comparable between speakers, which makes a single absolute bar
#: mean different things to different people. Measured on 200 accent clips: Spanish
#: -0.62 median against -0.27…-0.32 for indian, japanese, russian and the US control.
#: So -0.8 sits 0.5 below a typical speaker's baseline and only 0.18 below a
#: Spanish-accented one — the same rule, applied far more aggressively to one accent.
#: -0.5 is that typical distance, taken from the US control's -0.29 against the shipped
#: -0.8, so a calibrated typical speaker keeps exactly the behaviour they had.
CONFIDENCE_MARGIN = -0.5


#: The invention bar for an engine that has no `no_speech_prob` at all: the **mean
#: log-probability of the tokens it emitted** (`flow/parakeet.py` reads it from onnx-asr's
#: `logprobs`). Not `LOW_CONFIDENCE`, which is Whisper's per-segment `avg_logprob` on
#: Whisper's own scale, so it is a second constant rather than a reuse.
#:
#: **Provisional: thin on inventions, and measured twice.** Parakeet TDT 0.6B v3 on
#: onnx-asr, 2026-10-05 (`scripts/parakeet_bench.py`), 300 EdAcc clips and 8 silence/noise
#: clips, CPU:
#:
#:                  real speech mean log-prob        silence/noise inventions
#:                  p1      p5     p50   below bar     (mean log-prob)
#:   fp32          -0.51   -0.28  -0.09    1 of 300      none of 8
#:   int8          -0.57   -0.40  -0.11    0 of 299      "Okay." -0.60, "Ha ha" -0.90
#:   sherpa int8   -0.59   -0.40  -0.11                   "It is." -1.10  (the first spike)
#:
#: The two builds sit on the same scale, so one bar serves both. -0.8 catches "Ha ha" and
#: "It is."; "Okay." is not below it and is caught by the filler list instead. The cost is
#: the one fp32 clip under the bar — a one-word "So", which the filler list would have taken
#: anyway. What is NOT known: fp32 produced no invention at all, so on that build the bar has
#: nothing to be checked against, and three inventions in total cannot say where the rest
#: sit. Re-measure before trusting it more, and prefer relaxing it to tightening it: a
#: dropped real word cannot be recovered.
TOKEN_LOGPROB_MIN = -0.8

#: The same bar for the Parakeet **GPU** build, whose helper reports a **mean word
#: confidence** (NeMo's `max_prob`, aggregated per word with `min`) instead of token
#: log-probabilities. parakeet.cpp v0.5.0, q8_0, CUDA and Vulkan, 2026-10-05, and v0.6.1 on CUDA,
#: 2026-11-08, which gave the same distribution to two decimals
#: (`scripts/parakeet_bench.py gpu`), 300 EdAcc clips: p1 0.52-0.53, p5 0.68, p50 0.89, and
#: the only clips under 0.5 are two one-or-three-word fragments ("Okay." 0.39, "So" 0.43)
#: that the filler list drops anyway; the lowest non-filler clip is 0.51. **Zero inventions on
#: the 8 silence/noise clips, on either backend** - so, unlike the bars above, this one has no
#: invention to be checked against at all. 0.45 is `exp(TOKEN_LOGPROB_MIN)` (0.449), which is
#: the same geometric-mean confidence the log-prob bar encodes, carried over by translation
#: rather than calibrated: it sits clear under every real non-filler clip, and what it catches
#: is the weak kind of invention the sibling builds produced ("Ha ha", "It is."). Provisional;
#: re-measure when this engine invents something, and relax before tightening.
WORD_CONF_MIN = 0.45


#: Borderline confidence cutoffs used on Parakeet (where no `no_speech_prob` exists)
#: so high-confidence ordinary speech ("Okay.", "Thank you.") is never dropped by
#: `_FILLER_ONLY`. Matches `dev_vocab.DEFAULT_TOKEN_LOGPROB_MAX` / `DEFAULT_WORD_CONF_MAX`.
FILLER_TOKEN_LOGPROB_MAX = -0.48
FILLER_WORD_CONF_MAX = 0.62


def _finite_float(value: float | None) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        val = float(value)
        if math.isfinite(val):
            return val
    return None


def confidence_floor(baseline: float | None) -> float:
    """The unconfident bar for this speaker.

    Deliberately `min`, so calibration can only ever *relax* the filter. A speaker
    whose clean speech reads -0.19 would otherwise get a bar of -0.69 and start losing
    words they never used to lose — P2 says a drop is a deletion of something the user
    said, and a feature meant to remove an accent penalty must not add a new one to
    whoever calibrates. Measuring yourself can buy you leniency; it cannot cost you.
    """
    if baseline is None:
        return LOW_CONFIDENCE
    return min(LOW_CONFIDENCE, baseline + CONFIDENCE_MARGIN)


#: Only ever applied to a *whole* utterance. "Thank you" inside real dictation must
#: survive; "Thank you." as the entire output of a silent stretch is Whisper's training
#: data leaking through. Since 2026-07-31 this list carries more weight: it is the
#: second signal that replaced "the utterance is short", which was deleting real
#: spoken corrections.
_FILLER_ONLY = {
    "you", "thank you", "thanks", "thank you.", "thanks for watching",
    "thanks for watching!", "thank you for watching", "thank you for watching.",
    "thank you for watching!", "thanks for listening", "please subscribe",
    "subscribe", "bye", "bye.", "okay", "ok", "hmm", "mm", "uh", "um", "so", "yeah",
}

#: Non-speech markers Whisper emits verbatim.
_MARKERS = re.compile(
    r"\[(?:blank_audio|music|silence|noise|inaudible|applause)\]"
    r"|\((?:silence|music|inaudible|laughs?)\)"
    r"|[♪♫♩]",
    re.I,
)


def strip_markers(text: str) -> str:
    return _MARKERS.sub(" ", text)


def collapse_repeats(text: str, limit: int = 3) -> str:
    """Collapse a token repeated back to back more than `limit` times.

    Guards against the `bring // // // //` output observed in stage 3 partials, and
    against the loops the capped temperature ladder no longer breaks: a 0.55 s clip
    came back as 29 segments of "Okay.".

    `limit` is 3 rather than 1 because real speech does repeat a word — "very very
    very good" survives untouched. It does not repeat one twenty-nine times.

    This used to apply only to tokens of at most two characters, on the theory that
    longer words are always real. The measurement above is what disproved that: the
    two-character rule and `collapse_phrase_repeats`'s two-word minimum left a gap
    exactly wide enough for a single long token to loop through.
    """
    out: list[str] = []
    run_token: str | None = None
    run_len = 0
    for tok in text.split():
        key = tok.lower()
        if key == run_token:
            run_len += 1
        else:
            run_token, run_len = key, 1
        if run_len > limit:
            continue
        out.append(tok)
    return " ".join(out)


def collapse_phrase_repeats(text: str, limit: int = 2, max_phrase: int = 12) -> str:
    """Collapse a *phrase* repeated back to back more than `limit` times.

    Whisper's defence against a repetition loop is its temperature ladder: when a
    decode comes back too repetitive it retries hotter, and the hot samples break the
    loop. Flow caps that ladder at three steps because the full six cost 7.6 s on 5 s
    of room noise (see flow/asr.py), which means Flow has to break the loops itself.

    Measured on the 300-clip accent slice: capping the ladder without this turned one
    Spanish clip into "I'm so sorry." thirty times — 87 edits against a four-word
    reference. Deterministic and free, where a hotter re-decode is neither.

    Only phrases of two or more words are considered; single-token runs are
    `collapse_repeats`'s job, and its limit is deliberately looser because real speech
    repeats single words ("no no no") far more readily than it repeats phrases.

    `max_phrase` is 12 words because the loops are not short: a 2.6 s Indian clip came
    back as "I read on the bit of course" — seven words — repeated twenty-two times,
    and a six-word window missed it entirely. Nobody dictates the same seven-word
    phrase three times in a row on purpose.
    """
    words = text.split()
    if len(words) < 2 * 2:  # too short to contain a repeated multi-word phrase
        return text
    out: list[str] = []
    i = 0
    while i < len(words):
        # Shortest phrase first, because that is the *fundamental* period. Scanning
        # longest-first matches a multiple of it — thirty copies of "I'm so sorry."
        # look like fifteen copies of a six-word phrase, and keeping two of those
        # leaves four copies behind.
        for k in range(2, min(max_phrase, (len(words) - i) // 2) + 1):
            phrase = words[i:i + k]
            j = i + k
            reps = 1
            while words[j:j + k] == phrase:
                reps += 1
                j += k
            if reps > limit:
                out.extend(phrase * limit)
                i = j
                break
        else:
            out.append(words[i])
            i += 1
    return " ".join(out)


#: Whisper's sign-off hallucination, which arrives **in front of real speech** rather
#: than in place of it. Observed 2026-09-30 on this machine: "So when this works" came
#: back as *"Thank you for watching. So when this works"* — the words, prefixed.
#:
#: **This is a different defect from the whole-utterance list above, and the two are not
#: substitutes.** `_FILLER_ONLY` is only ever consulted on the entire output, so a
#: hallucination with real dictation behind it sails past it by construction. And the
#: string that turned up was *"thank you for watching"*, which the list did not hold
#: anyway — it holds *"thanks for watching"* and *"thank you."* separately, and the
#: model emits all four spellings.
#:
#: **Only a leading fragment, and only these.** Every one of these is a YouTube sign-off
#: and not a thing a developer says into a dictation app and then keeps talking through, so
#: the risk of cutting real speech is far below the cost of pasting this in front of it
#: every time the room goes quiet. Bare `"thank you"`, `"so"` and `"okay"` are *not*
#: here: those are ordinary words inside real sentences, and removing them would be the
#: defect this list exists to avoid.
_SIGNOFF_PREFIX = re.compile(
    # "thank you for" and "thanks for" are two different strings and the model emits
    # both. `thanks?` alone matches only the second, which is why the reported phrase
    # sailed through on the first attempt at this.
    r"^(?:thanks?\s+(?:you\s+)?for\s+(?:watching|listening|subscribing)"
    r"|please\s+subscribe"
    # `bye` is a real English word a person says, so it is only a sign-off at the very
    # end of the output — never as a prefix in front of real speech. "Bye then, I will
    # call back" is somebody's sentence and was being cut to "then, I will call back".
    # The trailing punctuation is its own here because the shared `[\s,.!]*` below would
    # otherwise run past the anchor and eat the rest of the sentence with it.
    r"|bye[\s,.!]*\Z"
    r"|subtitles?\s+by\s+\S+"
    r"|(?:https?://)?(?:www\.)?(?:amara\.org|opensubtitles\.(?:org|com|net)|subscene\.com|addic7ed\.com)(?:/\S*)?)"
    # The punctuation and spaces that followed the phrase, so "…watching. So when this
    # works" becomes "So when this works" rather than ". So when this works". The
    # sign-offs only — `bye` below carries its own anchor and must not be eaten.
    r"[\s,.!]*",
    re.I,
)


def strip_signoff_prefix(text: str) -> str:
    """One leading sign-off hallucination, if that is what this is.

    **A loop, not a single pass.** Whisper stacks them — "Thanks for watching. Thank you
    for watching." was measured on the same recording — and one substitution would leave
    the second behind, which is the half the bug report did not mention. Bounded at
    three, because past that it is not a sign-off any more and something in the room is
    being dictated.
    """
    out = text
    for _ in range(3):
        stripped = _SIGNOFF_PREFIX.sub("", out, count=1)
        if stripped == out:
            break
        out = stripped
    return out


def normalise(text: str) -> str:
    """Whitespace and marker tidy-up, plus the three degenerate-repetition guards.

    Removes words only where they are a decode artefact — a token or a phrase looping
    beyond what speech does, or a sign-off hallucination in front of it — never ordinary
    content.
    """
    text = strip_markers(text)
    text = collapse_repeats(text)
    text = collapse_phrase_repeats(text)
    text = strip_signoff_prefix(text)
    return re.sub(r"\s{2,}", " ", text).strip()


# Match complete hesitation sounds, never parts of words, units like mm,
# acronyms, quoted examples or compounds such as "uh-oh".
_HESITATION = re.compile(
    r"(?<!\S)(?:[Uu]h+m*|[Uu]m+s?|[Ee]rm+|[Hh]mm+|[Mm]mm+|"
    r"[Mm] [Mm]m|^[Mm]m|[Mm]m(?=,)|(?<=[.!?] )[Mm]m|mM)(?=$|[\s,.!?])"
)
# Bare "um" is also a normal German preposition and Portuguese article.
_ENGLISH_CONTEXT = re.compile(
    r"\b(?:I|we|they|you|the|this|that|is|it|and|please|can|could|would|should|just|to|my)\b", re.I
)
_RESTART = re.compile(
    r"\b((?:I|we|you|they|he|she|it|the|a|to|and|but|if there|if we)(?: [a-z']+){0,2})"
    r"(?:,? \1)+\b", re.I,
)


def clean_speech(text: str) -> str:
    """Tidy decoded speech before applying personal spelling corrections."""
    text = normalise(text)
    english = _ENGLISH_CONTEXT.search(text)
    sounds = list(_HESITATION.finditer(text))
    if sounds and not _HESITATION.sub("", text).strip(" ,.!?"):
        return ""
    for i in reversed(range(len(sounds))):
        match = sounds[i]
        before, after = text[:match.start()], text[match.end():]
        if match[0].lower() == "mm":
            if re.search(r"(?:\d|\b(?:unit|units|in|per|from|of|as|concentration))$", before.rstrip(), re.I):
                continue
            if match[0] == "mM" and before and not english and not after.startswith(","):
                continue
        if re.search(r"\b(?:word|type|spell|write|literal|say|called|named)$", before.strip(), re.I):
            continue
        if match[0].lower() == "um" and not english and not after.startswith((",", "...")):
            continue
        before = before.rstrip()
        if after.startswith(","):
            # In "We, um, uh, need" leave the middle comma for the
            # preceding hesitation so it can consume the opening comma.
            if not i or before[sounds[i-1].end():] != ",":
                before = before.removesuffix(",")
            after = after[1:]
        after = after.lstrip()
        if not before or before.endswith((".", "!", "?")):
            after = after.lstrip(".!? ")
            if after and match[0][0].isupper():
                after = after[0].upper() + after[1:]
        gap = " " if before and after and after[0] not in ".!?,;" else ""
        text = before + gap + after
    # A stutter may hide a repeated lead-in ("I I think I think").
    for _ in range(2):
        text = _RESTART.sub(r"\1", text)
    return text


CLEANUP_LEVELS = ("none", "light", "medium")
DEFAULT_CLEANUP = "light"
_CLEANUP_SAMPLE = "Um, we need to leave early in order to catch the train."

# Local phrase substitutions only. Keep qualifiers, uncertainty, negatives,
# names, dates and quantities. Skip literal examples, code and quoted speech.
_CONCISE = {
    "in order to": "to",
    "due to the fact that": "because",
    "at this point in time": "now",
    "at the present time": "currently",
    "in the event that": "if",
    "for the purpose of": "for",
    "each and every": "each",
}
_SHORTEN = re.compile(r"(?<!\S)(?:" + "|".join(map(re.escape, _CONCISE)) + r")(?=\s+\w)", re.I)


def concise_speech(text: str) -> str:
    """Shorten a few redundant English expressions in already cleaned speech."""
    if any(c in text for c in '"`“”«»‘<>') or re.search(r"(?<!\w)'|\b(?:literal|spell|quote|type|phrase)\b", text, re.I):
        return text

    def replace(match):
        phrase = match[0]
        if phrase != phrase.lower() and phrase != phrase.capitalize():
            return phrase
        short = _CONCISE[phrase.lower()]
        return short.capitalize() if phrase[0].isupper() else short

    return _SHORTEN.sub(replace, text)


def continued_speech(previous, words):
    """Apply the shared restart grammar only across an unchanged ASR boundary."""
    tail = previous[-120:]
    combined = tail + " " + words
    for match in _RESTART.finditer(combined):
        if match.end(1) == len(tail) and len(match[1].split()) >= 2:
            return combined[match.end():].lstrip()
    return words


_DIGITS = {word: str(n) for n, word in enumerate(
    "zero one two three four five six seven eight nine".split())}
_SCALE = r"(?:hundred|thousand|million|billion|trillion)"
_TENS = r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
_MULTIPLIERS = {"double": 2, "triple": 3, "quadruple": 4}
_MULT_DIGITS = {**_DIGITS, "oh": "0", "o": "0"}
_MULT_DIGIT_ATOM = r"(?:zero|oh|o(?![a-z'’])|one|two|three|four|five|six|seven|eight|nine|[0-9])"
_MULT_PAIR = rf"(?:double|triple|quadruple)\s+{_MULT_DIGIT_ATOM}"
_SINGLE_CODE_DIGIT = rf"{_MULT_DIGIT_ATOM}(?!\s+(?:{_SCALE}|dot|period|point|o['’]clock)\b)"
_MULTIPLIED = re.compile(
    rf"\b(?P<mult>double|triple|quadruple)\s+(?P<dig>{_MULT_DIGIT_ATOM})\b",
    re.I,
)
_MULTIPLIED_TOKEN = re.compile(
    rf"(?P<mult>double|triple|quadruple)\s+(?P<dig>{_MULT_DIGIT_ATOM})|(?P<single>{_MULT_DIGIT_ATOM})",
    re.I,
)
_MULTIPLIED_RUN = re.compile(
    rf"\b(?:{_MULT_PAIR}|{_SINGLE_CODE_DIGIT})(?:\s+(?:{_MULT_PAIR}|{_SINGLE_CODE_DIGIT}))*\b",
    re.I,
)
_PREV_COMPOUND_RE = re.compile(rf"(?:{_TENS}|{_SCALE})[-\s]+$", re.I)
_ONE_DIG_OR_WORD = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|[0-9])"
_INLINE_OH_STEP = re.compile(
    rf"\b(?P<a>{_ONE_DIG_OR_WORD})\s+oh(?=\s+(?:{_ONE_DIG_OR_WORD}|oh)\b)",
    re.I,
)
_INLINE_OH_SPAN_RE = re.compile(
    rf"\b{_ONE_DIG_OR_WORD}(?:\s+oh)+\s+{_ONE_DIG_OR_WORD}\b",
    re.I,
)
_LIST_DOT_EXTS = frozenset({
    "com", "org", "net", "io", "ai", "gov", "edu", "co", "dev", "app",
    "py", "js", "ts", "md", "json", "txt", "html", "css", "swift", "sh",
    "xml", "yml", "yaml",
})
_NOT_LIST_DOT = rf"(?!\s+(?:dot|period)\s+(?!{_MULT_DIGIT_ATOM}\b)\S)"
_DIGIT = rf"\b(?:{'|'.join(_DIGITS)}|(?<!\d\.)[0-9]+(?!\.\d))\b{_NOT_LIST_DOT}"
_SINGLE_WORD_OR_DIGIT = rf"\b(?:{'|'.join(_DIGITS)}|(?<!\d\.)[0-9](?!\d|\.\d))\b{_NOT_LIST_DOT}"
_NEXT_DIGIT = rf"(?:\s+(?:dot|point)\s+{_DIGIT}|\s+{_SINGLE_WORD_OR_DIGIT})"
_RUN = rf"{_DIGIT}(?:{_NEXT_DIGIT})*"
_SCALED = rf"{_RUN}[-\s]+{_SCALE}\b"
_LIST_ITEM = rf",\s+(?!one\s+of\b|{_SCALED}){_DIGIT}"
_NUMBERS = re.compile(
    # A compound ends at a comma, even if a new list starts immediately after.
    rf"(?P<compound>\b(?:{_TENS}|{_SCALE})[-\s]+{_RUN}|(?:\bnumber\s+)?{_SCALED})|"
    rf"(?P<label>\bnumber\s+)?(?P<body>{_DIGIT}(?P<more>(?:{_NEXT_DIGIT}|{_LIST_ITEM})*))", re.I)

_UNIT_VALS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9,
}
_TEEN_VALS: dict[str, int] = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS_VALS: dict[str, int] = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_BIG_SCALES: dict[str, int] = {
    "thousand": 1_000,
    "million": 1_000_000,
    "billion": 1_000_000_000,
    "trillion": 1_000_000_000_000,
}
_COMP_WORD = "|".join([*_UNIT_VALS, *_TEEN_VALS, *_TENS_VALS, "hundred", *_BIG_SCALES])
_COMP_CAND_RE = re.compile(
    rf"\b(?:{_COMP_WORD})(?:(?:\s+and)?[\s-]+(?:{_COMP_WORD}))*\b",
    re.I,
)
_COMP_TOK_RE = re.compile(rf"[a-z]+", re.I)
_DECIMAL_TAIL_RE = re.compile(
    rf"\s+(?:point|dot)\s+((?:{_ONE_DIG_OR_WORD})(?:\s+(?:{_ONE_DIG_OR_WORD}))*)\b",
    re.I,
)
_TIME_AFTER_RE = re.compile(r"\s+(?:a\.?m\.?|p\.?m\.?|o['’]clock)\b", re.I)
_HYPHEN_WORD_AFTER_RE = re.compile(r"-[a-z]", re.I)

_LIST_WORDS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
}
_LIST_TOKEN_RE = re.compile(
    r"^(?P<num>" + "|".join(_LIST_WORDS) + r"|[1-9]|1[0-9]|20)(?P<punct>[.,:;]?)$",
    re.I,
)
_SINGLE_DIGIT_TOKENS = frozenset(set(_DIGITS) | {"oh", "o"} | {str(i) for i in range(10)})
_LIST_BLOCK_PREV = frozenset({
    "the", "a", "an", "of", "to", "for", "in", "at", "by", "from", "with", "and",
    "or", "than", "about", "around", "over", "under", "between", "every", "each",
    "my", "your", "his", "her", "its", "our", "their", "this", "that", "these",
    "those", "plus", "minus", "times", "version", "step", "part", "page", "line",
    "chapter", "level", "tier", "option", "phase", "number",
})
_LIST_BLOCK_NEXT = frozenset({
    "of", "or", "to", "hundred", "thousand", "million", "billion", "trillion",
    "day", "days", "week", "weeks", "month", "months", "year", "years",
    "hour", "hours", "minute", "minutes", "second", "seconds", "percent",
    "dollar", "dollars", "times", "more", "less", "dash", "point", "dot",
    "plus", "minus", "am", "pm", "o'clock", "o’clock",
})
_EXPLICIT_DOT_MARKER_RE = re.compile(
    r"(?:^|(?<=[\s,;:\n]))(?:number\s+)?(?P<num>"
    + "|".join(_LIST_WORDS)
    + r"|[1-9]|1[0-9]|20)\s+(?:dot|period)\s+(?=\S)",
    re.I,
)
_LABELED_LIST_RE = re.compile(
    r"(?:^|(?<=[\s,;:.!?\n]))(?P<label>question|item|option|step)\s+"
    r"(?P<num>" + "|".join(_LIST_WORDS) + r"|[1-9]|1[0-9]|20)(?P<punct>[.,:;]?)\b",
    re.I,
)
_LAST_ITEM_LINE_RE = re.compile(r"^\s*(\d+)\.\s*(.*)$")
_LAST_LABELED_LINE_RE = re.compile(r"^\s*(Question|Item|Option|Step)\s+(\d+)(?:\.\s*.*)?$")


def _parse_list_num(tok: str) -> tuple[int, str] | None:
    m = _LIST_TOKEN_RE.match(tok.strip())
    if not m:
        return None
    raw = m.group("num").lower()
    val = _LIST_WORDS.get(raw)
    if val is None:
        val = int(raw)
    return val, m.group("punct")


def _cap_first(text: str) -> str:
    s = text.strip()
    if not s:
        return ""
    for i, ch in enumerate(s):
        if ch.isalpha():
            return s[:i] + ch.upper() + s[i + 1:] if ch.islower() else s
        if ch.isdigit():
            return s
    return s


def _clean_item_body(tokens: list[str]) -> str:
    body = " ".join(tokens).strip()
    # Strip trailing separator comma/colon/semicolon before the next list item.
    body = re.sub(r"[,:;]+$", "", body).strip()
    return _cap_first(body)


def _format_explicit_dot_list(text: str) -> str | None:
    matches = []
    for m in _EXPLICIT_DOT_MARKER_RE.finditer(text):
        after = text[m.end():].split(None, 1)
        if not after:
            continue
        first_after = after[0].lower().strip(".,:;!?\"'")
        # Leave decimals like "one dot two" / "1 dot 5" and extensions like "one dot com" untouched.
        if first_after in _SINGLE_DIGIT_TOKENS or first_after in _LIST_DOT_EXTS:
            continue
        num_raw = m.group("num").lower()
        num_val = _LIST_WORDS.get(num_raw) or int(num_raw)
        matches.append((m.start(), m.end(), num_val))
    if not matches:
        return None
    prefix = text[:matches[0][0]].strip(" ,;:")
    lines: list[str] = []
    if prefix:
        lines.append(prefix)
    for idx, (_s, end, num_val) in enumerate(matches):
        next_start = matches[idx + 1][0] if idx + 1 < len(matches) else len(text)
        body = _cap_first(text[end:next_start].strip(" ,;:"))
        lines.append(f"{num_val}. {body}" if body else f"{num_val}.")
    return "\n".join(lines)


def _split_sequential_from(tokens: list[str], start_num: int, *, allow_prefix_number: bool = False) -> list[tuple[int, list[str]]] | None:
    if not tokens:
        return None
    idx = 0
    if allow_prefix_number and tokens[0].lower().strip(".,:;") == "number" and len(tokens) >= 2:
        idx = 1
    first = _parse_list_num(tokens[idx])
    if first is None or first[0] != start_num:
        return None
    if idx + 1 < len(tokens):
        nxt = tokens[idx + 1].lower().strip(".,:;!?\"'")
        if nxt in _LIST_BLOCK_NEXT:
            return None
    # Do not treat explicit "number one" + single item as a list without a 2nd item.
    markers: list[tuple[int, int, int]] = [(idx, idx + 1, start_num)]
    want = start_num + 1
    scan = idx + 1
    while scan < len(tokens) and want <= 20:
        tok = tokens[scan]
        parsed = _parse_list_num(tok)
        if parsed is not None and parsed[0] == want:
            prev_word = tokens[scan - 1].lower().strip(".,:;!?\"'")
            next_word = tokens[scan + 1].lower().strip(".,:;!?\"'") if scan + 1 < len(tokens) else ""
            if (
                prev_word not in _LIST_BLOCK_PREV
                and next_word not in _LIST_BLOCK_NEXT
                and scan > markers[-1][1]
            ):
                markers.append((scan, scan + 1, want))
                want += 1
        scan += 1
    if len(markers) == 1:
        return None
    items: list[tuple[int, list[str]]] = []
    for i, (_ms, me, num_val) in enumerate(markers):
        body_end = markers[i + 1][0] if i + 1 < len(markers) else len(tokens)
        body_tokens = tokens[me:body_end]
        items.append((num_val, body_tokens))
    # Reject bare digit runs ("one, two, three") and 2-item fragments missing body text.
    if any(not body for _n, body in items[:-1]):
        return None
    if len(items) == 2 and not items[-1][1]:
        return None
    return items


def _format_labeled_list(text: str) -> str | None:
    hits: list[tuple[int, int, str, int]] = []
    for m in _LABELED_LIST_RE.finditer(text):
        num_raw = m.group("num").lower()
        num_val = _LIST_WORDS.get(num_raw) or int(num_raw)
        hits.append((m.start(), m.end(), m.group("label").lower(), num_val))
    if len(hits) < 2:
        return None
    for i, (_s, _e, label, num_val) in enumerate(hits):
        if num_val != 1:
            continue
        seq = [hits[i]]
        want = 2
        for j in range(i + 1, len(hits)):
            if hits[j][2] == label and hits[j][3] == want:
                seq.append(hits[j])
                want += 1
        if len(seq) >= 2:
            prefix = text[:seq[0][0]].rstrip(" ,;:")
            lines: list[str] = [prefix] if prefix else []
            for k, (_ms, me, lbl, n) in enumerate(seq):
                next_start = seq[k + 1][0] if k + 1 < len(seq) else len(text)
                body = _cap_first(text[me:next_start].strip(" ,;:"))
                lines.append(f"{lbl.capitalize()} {n}. {body}" if body else f"{lbl.capitalize()} {n}")
            return "\n".join(lines)
    return None


def _format_sequential_items(items: list[tuple[int, list[str]]]) -> list[str]:
    lines: list[str] = []
    for num_val, body_tokens in items:
        body = _clean_item_body(body_tokens)
        lines.append(f"{num_val}. {body}" if body else f"{num_val}.")
    return lines


def format_numbered_list(text: str) -> str:
    """Format spoken numbered answers into clean `1. ...\\n2. ...` lines when unambiguous."""
    stripped = str(text or "").strip()
    if not stripped or "\n" in stripped:
        return stripped
    # Path A: explicit "<num> dot <non-digit>" markers anywhere in the utterance.
    explicit = _format_explicit_dot_list(stripped)
    if explicit is not None:
        return explicit
    # Path B: sequential labeled lists ("question 1 ... question 2 ...").
    labeled = _format_labeled_list(stripped)
    if labeled is not None:
        return labeled
    # Path C: bare sequential (1 -> 2 -> 3 ...) at start OR after sentence/lead-in punctuation.
    tokens = stripped.split()
    items = _split_sequential_from(tokens, 1, allow_prefix_number=False)
    if items:
        return "\n".join(_format_sequential_items(items))
    for pos in range(1, len(tokens) - 1):
        if tokens[pos - 1] and tokens[pos - 1][-1] in ".!?:,":
            parsed = _parse_list_num(tokens[pos])
            if parsed is not None and parsed[0] == 1:
                sub = _split_sequential_from(tokens[pos:], 1, allow_prefix_number=False)
                if sub:
                    prefix = " ".join(tokens[:pos])
                    return prefix + "\n" + "\n".join(_format_sequential_items(sub))
    return stripped


def continue_numbered_list(previous: str, text: str) -> str | None:
    """If `previous` ends on item `N.` (or `Question N`) and `text` starts with `N+1`, return `\\n<formatted>`."""
    prev_lines = [ln for ln in str(previous or "").splitlines() if ln.strip()]
    if not prev_lines:
        return None
    stripped = str(text or "").strip()
    if not stripped or stripped.startswith("\n"):
        return None
    lbl_m = _LAST_LABELED_LINE_RE.match(prev_lines[-1])
    if lbl_m:
        lbl = lbl_m.group(1).lower()
        prev_num = int(lbl_m.group(2))
        if 1 <= prev_num <= 19:
            want = prev_num + 1
            m = _LABELED_LIST_RE.match(stripped)
            if m and m.group("label").lower() == lbl:
                num_raw = m.group("num").lower()
                num_val = _LIST_WORDS.get(num_raw) or int(num_raw)
                if num_val == want:
                    body = _cap_first(stripped[m.end():].strip(" ,;:"))
                    return f"\n{lbl.capitalize()} {want}. {body}" if body else f"\n{lbl.capitalize()} {want}"
        return None
    last_m = _LAST_ITEM_LINE_RE.match(prev_lines[-1])
    if not last_m:
        return None
    prev_num = int(last_m.group(1))
    if not (1 <= prev_num <= 19):
        return None
    want = prev_num + 1
    # Explicit "<N+1> dot <non-digit>" continuation
    exp = _format_explicit_dot_list(stripped)
    if exp is not None and exp.startswith(f"{want}."):
        return "\n" + exp
    tokens = stripped.split()
    idx = 1 if (len(tokens) >= 2 and tokens[0].lower().strip(".,:;") == "number") else 0
    first = _parse_list_num(tokens[idx]) if idx < len(tokens) else None
    if first is None or first[0] != want:
        return None
    if idx + 1 < len(tokens):
        nxt = tokens[idx + 1].lower().strip(".,:;!?\"'")
        if nxt in _LIST_BLOCK_NEXT:
            return None
    multi = _split_sequential_from(tokens, want, allow_prefix_number=True)
    if multi:
        return "\n" + "\n".join(_format_sequential_items(multi))
    body = _clean_item_body(tokens[idx + 1:])
    return f"\n{want}. {body}" if body else f"\n{want}."


def _eligible(match: re.Match) -> bool:
    if match["compound"] or not (match["label"] or match["more"]):
        return False
    return bool(re.search(r"[a-z]", match["body"], re.I))


def _replace_multiplied(text: str) -> str:
    def render(match: re.Match) -> str:
        run = match.group(0)
        if not _MULTIPLIED.search(run):
            return run
        prefix = ""
        if _PREV_COMPOUND_RE.search(text[:match.start()]):
            m_first = _MULTIPLIED_TOKEN.match(run)
            if m_first and m_first.group("single"):
                split_at = re.match(r"^\S+\s+", run)
                if split_at:
                    prefix = split_at.group(0)
                    run = run[split_at.end():]
                    if not _MULTIPLIED.search(run):
                        return match.group(0)
        parts: list[str] = []
        for tok in _MULTIPLIED_TOKEN.finditer(run):
            if tok.group("mult"):
                dig = _MULT_DIGITS.get(tok.group("dig").lower(), tok.group("dig"))
                parts.append(dig * _MULTIPLIERS[tok.group("mult").lower()])
            else:
                dig = tok.group("single")
                parts.append(_MULT_DIGITS.get(dig.lower(), dig))
        return prefix + "".join(parts)

    return _MULTIPLIED_RUN.sub(render, text)


def _replace_inline_oh(text: str) -> str:
    while True:
        updated = _INLINE_OH_STEP.sub(lambda m: f"{m.group('a')} zero", text)
        if updated == text:
            return text
        text = updated


def _parse_scaled_from(
    toks: list[tuple[str, int, int]],
    start: int,
    text: str = "",
) -> tuple[int, int] | None:
    """Parse a scaled English number starting at `start`; returns `(value, end_tok_idx)`."""
    i = start
    n = len(toks)
    total = 0
    current = 0
    saw_scale = False
    while i < n:
        w = toks[i][0]
        if w == "and":
            if not saw_scale or i + 1 >= n:
                break
            nxt = toks[i + 1][0]
            if nxt == "one" and text and re.match(r"\s+of\b", text[toks[i + 1][2]:], re.I):
                break
            if nxt in _UNIT_VALS or nxt in _TEEN_VALS or nxt in _TENS_VALS:
                i += 1
                continue
            break
        if w in _UNIT_VALS:
            if current % 100 != 0 and current != 0:
                break
            if current == 0 and i > start and not saw_scale:
                break
            # Reject two consecutive units like "one two hundred"
            if i + 1 < n and toks[i + 1][0] in _UNIT_VALS:
                break
            current += _UNIT_VALS[w]
            i += 1
        elif w in _TEEN_VALS:
            if current % 100 != 0 and current != 0:
                break
            if i > start and not saw_scale and current != 0:
                break
            current += _TEEN_VALS[w]
            i += 1
        elif w in _TENS_VALS:
            if current % 100 != 0 and current != 0:
                break
            if i > start and not saw_scale and current != 0:
                break
            current += _TENS_VALS[w]
            i += 1
            if i < n and toks[i][0] in _UNIT_VALS:
                # Only consume trailing unit if it isn't actually starting the next phrase?
                # Wait: inside a compound span, "twenty one hundred" = 21*100; "one thousand twenty one" = 1021.
                current += _UNIT_VALS[toks[i][0]]
                i += 1
        elif w == "hundred":
            if current == 0:
                break
            current *= 100
            saw_scale = True
            i += 1
        elif w in _BIG_SCALES:
            if current == 0:
                break
            total += current * _BIG_SCALES[w]
            current = 0
            saw_scale = True
            i += 1
        else:
            break
    if not saw_scale:
        return None
    return total + current, i


def _iter_compound_matches(text: str) -> list[tuple[int, int, str]]:
    """Find compound/large English number phrases and their formatted numeral strings."""
    out: list[tuple[int, int, str]] = []
    for cand in _COMP_CAND_RE.finditer(text):
        toks = [(m.group(0).lower(), cand.start() + m.start(), cand.start() + m.end())
                for m in _COMP_TOK_RE.finditer(cand.group(0))]
        i = 0
        while i < len(toks):
            w = toks[i][0]
            if w == "and":
                i += 1
                continue
            val: int | None = None
            end_i = i
            kind = ""
            # Grammar 1: Scaled number (hundred / thousand / million / ...)
            scaled = _parse_scaled_from(toks, i, text)
            if scaled is not None:
                val, end_i = scaled
                kind = "scaled"
            # Grammar 2: Tens + unit (21..99)
            elif (
                w in _TENS_VALS
                and i + 1 < len(toks)
                and toks[i + 1][0] in _UNIT_VALS
            ):
                val = _TENS_VALS[w] + _UNIT_VALS[toks[i + 1][0]]
                end_i = i + 2
                kind = "tens"
            # Grammar 3: 3-digit shorthand (<1..9> <10..99>)
            elif w in _UNIT_VALS and i + 1 < len(toks):
                nxt = toks[i + 1][0]
                if nxt in _TEEN_VALS:
                    val = _UNIT_VALS[w] * 100 + _TEEN_VALS[nxt]
                    end_i = i + 2
                    kind = "shorthand"
                elif nxt in _TENS_VALS:
                    val = _UNIT_VALS[w] * 100 + _TENS_VALS[nxt]
                    end_i = i + 2
                    if end_i < len(toks) and toks[end_i][0] in _UNIT_VALS:
                        val += _UNIT_VALS[toks[end_i][0]]
                        end_i += 1
                    kind = "shorthand"
            if val is None:
                i += 1
                continue
            # Strip trailing "and" if any crept in
            while end_i > i and toks[end_i - 1][0] == "and":
                end_i -= 1
            char_start = toks[i][1]
            char_end = toks[end_i - 1][2]
            after = text[char_end:]
            if _HYPHEN_WORD_AFTER_RE.match(after):
                i += 1
                continue
            if kind == "shorthand" and _TIME_AFTER_RE.match(after):
                i += 1
                continue
            formatted = f"{val:,}" if val >= 1000 else str(val)
            # Optional decimal tail (e.g. "twenty one point five" -> "21.5").
            dec = _DECIMAL_TAIL_RE.match(after)
            if dec is not None:
                dec_words = dec.group(1).split()
                frac = "".join(_DIGITS.get(dw.lower(), dw) for dw in dec_words)
                formatted = f"{formatted}.{frac}"
                char_end += dec.end()
            out.append((char_start, char_end, formatted))
            i = end_i
    return out


def _replace_compound_numbers(text: str) -> str:
    matches = _iter_compound_matches(text)
    if not matches:
        return text
    parts: list[str] = []
    pos = 0
    for s, e, rep in matches:
        parts.append(text[pos:s])
        parts.append(rep)
        pos = e
    parts.append(text[pos:])
    return "".join(parts)


def format_numbers(text: str) -> str:
    text = _replace_multiplied(text)
    text = _replace_compound_numbers(text)
    text = _replace_inline_oh(text)

    def render(match):
        if not _eligible(match):
            return match[0]
        digits = re.sub(_DIGIT, lambda m: _DIGITS.get(m[0].lower(), m[0]), match[0], flags=re.I)
        # Fold fractional/version digits around dot/point.
        digits = re.sub(
            r"\s+(?:dot|point)\s+(\d+(?:\s+\d+)*)",
            lambda m: "." + "".join(m[1].split()),
            digits,
            flags=re.I,
        )
        # Join space-separated single-digit runs ("0 0 7" -> "007", "7 4 0" -> "740");
        # preserve comma-separated lists ("1, 2, 3") and multi-digit pairs ("22 00", "2027 3").
        return re.sub(
            r"(?<![\d.])\d(?:\s+\d)+(?![\d.])",
            lambda m: "".join(m.group(0).split()),
            digits,
        )

    return _NUMBERS.sub(render, text)


def _number_spans(text: str) -> list[tuple[int, int]]:
    spans = [m.span() for m in _NUMBERS.finditer(text) if _eligible(m)]
    spans.extend(m.span() for m in _MULTIPLIED_RUN.finditer(text) if _MULTIPLIED.search(m.group(0)))
    spans.extend((s, e) for s, e, _ in _iter_compound_matches(text))
    spans.extend(m.span() for m in _INLINE_OH_SPAN_RE.finditer(text))
    spans.extend(m.span() for m in re.finditer(r"\b\d+(?:\.\d+)*\b", text))
    return spans


def apply_vocabulary(
    text: str,
    asr,
    *,
    word_scores=(),
    protected=(),
    format_unmatched=None,
    protect_numbers: bool = False,
) -> str:
    """Apply user `lexicon` corrections first, then `dev_vocab` with user/number spans protected."""
    lexicon = getattr(asr, "lexicon", None) if asr is not None else None
    if isinstance(lexicon, Lexicon):
        text, user_spans = lexicon.apply_with_spans(
            text, protected=protected, format_unmatched=format_unmatched,
        )
    elif lexicon is not None and (protected or format_unmatched is not None):
        pairs = lexicon.pairs()
        text, user_spans = substitute_with_spans(
            text, pairs, protected=protected, format_unmatched=format_unmatched,
        )
    elif lexicon is not None:
        text, user_spans = lexicon.apply(text), ()
    else:
        if format_unmatched is not None:
            text, user_spans = substitute_with_spans(
                text, (), protected=protected, format_unmatched=format_unmatched,
            )
        else:
            user_spans = ()

    if asr is not None and getattr(asr, "dev_vocab", False):
        from .dev_vocab import default_corrector

        corrector = getattr(asr, "_dev_corrector", None) or default_corrector()
        dev_protected = list(user_spans)
        if protect_numbers:
            dev_protected.extend(_number_spans(text))
        text = corrector.apply(
            text,
            word_scores=word_scores,
            protected=dev_protected,
            variant=getattr(asr, "variant", ""),
        )
    return text


def route_speech(text, decode, asr):
    """Keep numeric corrections for the draft, preserving other command corrections."""
    if not decode or decode.get("corrected") != text or not decode.get("heard"):
        return text, decode
    spoken = clean_speech(decode["heard"])
    spans = _number_spans(spoken)
    if not spans:
        return text, decode
    routed = (
        apply_vocabulary(
            spoken,
            asr,
            word_scores=decode.get("word_scores", ()),
            protected=spans,
            protect_numbers=True,
        )
        if spoken != text
        else text
    )
    return routed, dict(decode, corrected=routed, numeric_speech=spoken)


def draft_speech(
    text,
    decode,
    profile,
    asr,
    *,
    verbatim=False,
    lists_and_numbers_only=False,
):
    """Apply the selected level to accepted speech only, after routing commands.

    When `lists_and_numbers_only=True` (used by Ask / `CONVERSE`), spoken number
    multipliers/sequences and unambiguous numbered lists are formatted while
    `medium` prose shortening (`concise_speech`) stays off.
    """
    if not decode or decode.get("corrected") != text:
        if not verbatim and lists_and_numbers_only and isinstance(text, str) and text:
            return format_numbered_list(format_numbers(text))
        return text
    level = "none" if verbatim else getattr(profile, "cleanup_level", DEFAULT_CLEANUP)
    if decode.get("numeric_speech") or (level == "none" and decode.get("heard")):
        spoken = normalise(decode["heard"]) if (level == "none" and not lists_and_numbers_only) else decode["numeric_speech"]
        if not spoken:
            spoken = text
        fmt = format_numbers if decode.get("numeric_speech") else None
        text = apply_vocabulary(
            spoken,
            asr,
            word_scores=decode.get("word_scores", ()),
            format_unmatched=fmt,
            protect_numbers=bool(fmt),
        )
    if not verbatim and (lists_and_numbers_only or level != "none"):
        text = format_numbered_list(text)
    if lists_and_numbers_only:
        return text
    return concise_speech(text) if level == "medium" else text


def cleanup_examples(text: str = _CLEANUP_SAMPLE) -> dict[str, str]:
    light = clean_speech(text)
    return {"none": normalise(text), "light": light, "medium": concise_speech(light)}


def invented_reason(
    text: str,
    no_speech_prob: float | None = None,
    avg_logprob: float | None = None,
    baseline: float | None = None,
    mean_token_logprob: float | None = None,
    mean_word_conf: float | None = None,
) -> str | None:
    """Which rule rejects this segment, or None to keep it.

    The decision is identical to `is_invented`; this form names the rule that fired.
    A drop is a deletion of something the user said, so it has to be attributable —
    both for the log line the runtime will emit (P2) and for a benchmark that needs to
    say *which* filter ate the speech rather than that some filter did.

    `mean_token_logprob` is read **only when `no_speech_prob` is None** — an engine that
    has no silence probability (Parakeet) and does have per-token log-probabilities. A
    caller that has `no_speech_prob` is a Whisper caller and gets exactly the rules below
    the early return, unchanged; the argument cannot soften or tighten them.
    """
    stripped = normalise(text).strip().strip(".!?,").lower()
    if not stripped:
        return "empty"

    mean_token_logprob = _finite_float(mean_token_logprob)
    mean_word_conf = _finite_float(mean_word_conf)

    if no_speech_prob is None:
        # No silence probability available: fall back to the narrow whole-utterance filler
        # check (when no confidence signal exists, or when confidence is poor/borderline)
        # and the token/word confidence gates. Filler first so a known hallucination keeps
        # the more specific name.
        has_conf = mean_token_logprob is not None or mean_word_conf is not None
        poor_conf = (
            (mean_token_logprob is not None and mean_token_logprob <= FILLER_TOKEN_LOGPROB_MAX)
            or (mean_word_conf is not None and mean_word_conf <= FILLER_WORD_CONF_MAX)
        )
        if stripped in _FILLER_ONLY and (not has_conf or poor_conf):
            return "filler"
        if mean_token_logprob is not None and mean_token_logprob < TOKEN_LOGPROB_MIN:
            return "unconfident-tokens"
        if mean_word_conf is not None and mean_word_conf < WORD_CONF_MIN:
            return "unconfident-words"
        return None

    if no_speech_prob <= NO_SPEECH_MAX:
        return None

    # The model says "probably not speech". That is one signal, and one is not enough
    # to delete what someone said, so a second must agree:
    #
    #   filler       - the whole utterance is a phrase Whisper is known to emit into
    #                  silence. Evidence about *this text*, independent of length.
    #   unconfident  - the token probabilities are poor too.
    #
    # Shortness is deliberately **not** one of them any more. It used to be, and it is
    # the roadmap's defect 3: a spoken correction *is* short ("delete that line"), so
    # dropping on length preferentially deletes commands from the people whose speech
    # scores worst on `no_speech_prob` — exactly the users Flow is for. Measured on the
    # short-clip slice, the thin rule alone accounted for the drop of a confident,
    # correctly transcribed utterance while the filler list catches the actual
    # hallucinations: the digital-silence 'You' (0.691 / −0.711) is thin *and* filler,
    # so it still dies here.
    if stripped in _FILLER_ONLY:
        return "filler"
    if avg_logprob is not None and avg_logprob < confidence_floor(baseline):
        return "unconfident"
    return None


def is_invented(
    text: str,
    no_speech_prob: float | None = None,
    avg_logprob: float | None = None,
    baseline: float | None = None,
    mean_token_logprob: float | None = None,
    mean_word_conf: float | None = None,
) -> bool:
    """True if this segment looks like the model talking to itself.

    Requires two signals to agree, so an unusual-but-real utterance is not discarded on
    one borderline number. (The token-confidence path for an engine with no
    `no_speech_prob` is the exception, and `TOKEN_LOGPROB_MIN` says why it is allowed.)
    """
    return invented_reason(text, no_speech_prob, avg_logprob, baseline,
                           mean_token_logprob, mean_word_conf) is not None
