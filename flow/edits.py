"""Routing a spoken utterance in the DRAFT state, and applying the cheap edits locally.

This module is where R11 is actually enforced. Measurement (PROGRESS.md, stage 2a) put
both agent CLIs at ~7 s per call, which is a floor rather than a warm-up cost. A spoken
"change Tuesday to Wednesday" that takes 7 s is slower than fixing it by hand, so the
CLI cannot sit on the correction path.

So utterances are routed three ways, and only the third pays for a CLI:

  APPEND    - not a correction at all; more dictation (R7)
  LOCAL     - a literal correction expressible as a string operation (R6), applied
              in microseconds with no dependency and no subprocess
  SEMANTIC  - a genuine rewrite request ("make it more formal"), where a visible
              wait is acceptable because the user asked for a rewrite, not a fix

Ambiguity between APPEND and a correction is resolved by shape, not by asking a model.
That is cheap and it is wrong sometimes; it is only tolerable because every edit is
undoable, so a mis-route costs one undo rather than lost text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from .phonetic import find_span, find_spans

Kind = Literal["append", "local", "semantic", "undo", "rescue",
              "recall", "followup", "take", "send_trigger", "note", "wrap", "handoff"]

# Spoken numbers, for "delete the last two words".
_NUMS = {
    "a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}

#: What people actually say before a correction, and it is more than hesitation.
#: Politeness is the half that was missing: a non-native speaker asking a tool to do
#: something reaches for "can you", "could you please" far more readily than a native
#: speaker barking "delete that" — so the polite forms were being routed as dictation
#: and appended into the draft verbatim. Repeatable (`*`), because "no, sorry, can you"
#: is one utterance, not three.
#:
#: The terminator is `[.,!?]?`, not `[,]?`, because that is what the recordings return.
#: People pause after the hedge, and Whisper punctuates a pause as a sentence end: the
#: first recorded session produced "Wait. Undo that." — which routed to dictation and
#: would have typed the words "wait undo that" into the user's draft. The hedge is the
#: same hedge whichever mark the model chose to put after it.
_LEAD = (
    r"(?:(?:no|oh|hey|aye|well|hmm|actually|wait|sorry|hang on|hold on|erm|um|uh|"
    r"okay|ok|right|so|i mean|i meant)[.,!?]?\s+|(?:can|could|would|will) you,?\s+|"
    r"please,?\s+|let's,?\s+|lets,?\s+|just,?\s+)*"
)

#: Kept as the old name so the patterns read the same; it is now the full lead-in.
_HEDGE = _LEAD

#: "That was a command" — the user telling Flow it misheard the *kind* of the last
#: utterance, not its words. Undo plus re-speaking costs two utterances and the user's
#: patience; this costs one short phrase and re-reads what they already said.
#:
#: `comment` is not a synonym, it is what the final model returned when a recorded
#: speaker said "command" — the same observed-mis-hearing rule the verb aliases follow.
#: Admitting it is only safe because the frame now has to be the *whole* utterance:
#: with the old trailing `\W`, "that was a comment on the pull request" would have
#: re-run someone's dictation as an edit. That looseness was already there for
#: "command" ("that was a command on the PR" rescued), so tightening pays for itself.
#: The subject is optional, and that is not a nicety. The chip in the UI is labelled
#: **"Was a command"** — so the product itself teaches the phrase, and the first person
#: to say it out loud had it typed into their draft, because the grammar demanded
#: "*that* was a command". A label the grammar rejects is the worst kind of defect:
#: the user did exactly what they were told.
_RESCUE_NOUN = r"(?:command|comment|instruction|edit)"
_RESCUE = re.compile(
    "^" + _LEAD + r"(?:(?:that|this|it)\s+)?(?:"
    rf"was (?:a|an) {_RESCUE_NOUN}|"
    rf"was meant (?:as|to be) (?:a|an) {_RESCUE_NOUN})[.!?]*$"
    rf"|^{_LEAD}i meant (?:that|this|it)?\s*as (?:a|an) {_RESCUE_NOUN}[.!?]*$",
    re.I,
)

_UNDO = re.compile(
    "^" + _LEAD + r"(?:scratch that|undo(?: that)?|never mind|nevermind|"
    r"forget that|strike that)\b",
    re.I,
)
#: The same verbs as the *whole* utterance. `_UNDO` is a prefix, and inside a draft
#: that is the cheap side of the trade — "never mind the weather" costs one undo of
#: words still on screen. Taken back out of another window it costs text the person
#: can no longer see Flow holding, so a paste is only taken back on the phrase alone
#: (decisions.md 2026-09-23, "Correcting a Type paste").
_UNDO_WHOLE = re.compile(
    "^" + _LEAD + r"(?:scratch that|undo(?: that)?|never mind|nevermind|"
    r"forget that|strike that)[.!?]*$",
    re.I,
)


def whole_undo(utterance: str) -> bool:
    """Whether `utterance` is an undo verb and nothing else ("Scratch that.").

    A mis-hearing counts through the alias table — "scratch hat", "under that" — and
    never through an edit-distance guess: `plan()`'s own rule for undo, which has no
    target to check a guess against.
    """
    u = utterance.strip()
    if _UNDO_WHOLE.match(u):
        return True
    s = _strip(u)
    m = _LEAD_ONLY.match(s)
    lead, body = (s[: m.end()], s[m.end():]) if m else ("", s)
    meant = _ALIASES.get(body.lower())
    return meant is not None and bool(_UNDO_WHOLE.match(lead + meant))
_REPLACE = re.compile(
    "^" + _LEAD + r"(?:change|replace|swap)\s+(.+?)\s+(?:to|with|for|into)\s+(.+)$",
    re.I,
)
_DELETE_LAST = re.compile(
    "^" + _LEAD + r"(?:delete|remove|drop|cut)\s+(?:the\s+)?last\s+"
    r"(?:(\w+)\s+)?(word|words|sentence|sentences|line|lines)$",
    re.I,
)
_DELETE = re.compile(
    "^" + _LEAD + r"(?:delete|remove|drop|take out|cut)\s+(.+)$", re.I
)
#: "capitalize" and "uppercase" are separated deliberately: each word means what it
#: means. "capitalize john" -> "John", "all caps nasa" -> "NASA". Collapsing both onto
#: upper-case turned "capitalize john" into "JOHN", which is the more jarring mistake.
_CAPS = re.compile("^" + _LEAD + r"capitali[sz]e\s+(.+)$", re.I)
_UPPER = re.compile("^" + _LEAD + r"(?:uppercase|all\s+caps|caps)\s+(.+)$", re.I)
#: `lower\s?case`, because the word has two spellings and the speaker chooses neither
#: — Whisper does. Live run 2 said the sheet's "lowercase release notes" and got back
#: "Lower case release notes", which routed to dictation and typed the command into the
#: draft; runs 1 and 3 said the same thing and got one token. This is the same shape
#: `_UPPER` has carried from the start, where "uppercase", "all caps" and "caps" are all
#: spellings of one operation.
_LOWER = re.compile(
    "^" + _LEAD + r"(?:lower\s?case\s+(.+)|make\s+(.+?)\s+lower\s?case)$", re.I
)
_BREAK = re.compile("^" + _LEAD + r"new\s+(paragraph|line)$", re.I)
_INSERT = re.compile(
    "^" + _LEAD + r"(?:insert|add)\s+(.+?)\s+(before|after)\s+(.+)$", re.I
)
#: "Change *every* Tuesday to Wednesday" — the same edit as _REPLACE but across the
#: whole draft. It used to accept exactly one phrasing, `replace all X with Y`, which
#: is the one nobody says: every natural form ("change every X to Y", "change all the
#: Xs to Y", "change every mention of X to Y") fell through to the generic replace,
#: took "all Tuesday" as its target, failed to find it and escalated to a 7 s CLI call
#: — defect 4's exact signature, on the one operation where the CLI is least needed.
#:
#: `make all the Xs Y` is deliberately absent. With no connective, "make all the tests
#: pass" is the same shape, and turning that into a replacement is worse than leaving
#: a real correction to the CLI.
_REPLACE_ALL = re.compile(
    "^" + _LEAD + r"(?:replace|change|swap|switch)\s+(?:all|every|each|both)\s+"
    r"(?:of\s+)?(?:the\s+)?"
    r"(?:mentions?|instances?|occurrences?|references?)?\s*(?:of\s+)?"
    r"(.+?)\s+(?:with|by|to|for)\s+(.+)$",
    re.I,
)
_DELETE_RANGE = re.compile(
    "^" + _LEAD + r"(?:delete|remove|cut)\s+from\s+(.+?)\s+to\s+(.+)$", re.I
)

#: Pronouns that are not usable edit targets — "make it lowercase" is a request about
#: the whole draft, not about the word "it", so it belongs to the CLI.
_PRONOUNS = {"it", "this", "that", "everything", "all of it", "the whole thing"}

#: P6. Two thread verbs, and the only ones that mean anything when the draft is empty
#: — which is exactly the state Send leaves behind, and therefore the state a user is
#: in when they realise the prompt was not finished.
_RECALL = re.compile(
    "^" + _LEAD + r"(?:bring back|restore|get back|recall|bring up)"
    r"(?: my| the| that)?(?: last| previous| final)?"
    r"(?: prompt| message| draft| text| one)(?:\W|$)",
    re.I,
)

#: R5/P7. One word presses Send; a second presses Send and then submits with Enter.
#:
#: Chosen by the owner 2026-08-01, and **the order is the safety argument**: whole-
#: utterance matching means a decode that loses a word from "go boom" yields "go"
#: (no trigger at all) or "boom" (paste without submit). Degradation falls away from
#: execution, never toward it — which is the property that makes a two-word execute
#: trigger acceptable at all.
#:
#: Known risk, recorded rather than hoped away: "boom" is a short plosive and may decode
#: as "bhoom" or as nothing for the anchor accents. The lexicon's arrow lines repair a
#: consistent bend (`bhoom -> boom`), and if it will not decode at the desk the fallback
#: is renaming the default *in code* on a NEEDS_YOU report — not asking the owner to
#: hand-edit `profile.json`, which they have said they will not do.
SEND_WORD = "boom"
SEND_ENTER_WORD = "go boom"

#: The words the right-click menu will offer, and the whole list of them: there is no
#: free-text entry anywhere, because a word typed into a dialog cannot be measured before
#: it is live. Each of these has passed the gate `tests/test_triggers.py` applies to every
#: entry in this tuple — 0 hits as a whole utterance across 580 real EdAcc references,
#: `command_bench`'s adversarial count unmoved at 5/20, its recall unmoved at 100%, and
#: **no meaning of its own in the grammar with the triggers taken away**. That last leg is
#: not redundant: "undo" passes the first three (its corpus hits are 0, and the recall
#: cases are whole commands like "delete Tuesday", never a bare verb) and making it a
#: trigger would silently take undo off the user.
#:
#: Which of these actually *decodes* from a given accent is a different question and this
#: list does not answer it — the corpus gate prices false fires, not recognition. The
#: shapes are chosen with that in mind: two open syllables and no consonant clusters
#: wherever possible, which is why "thunder" and "otter" are not here despite passing.
#: `profile.json` remains the path for a word that is nobody's business but the speaker's.
#:
#: "goose" was here and was removed at the owner's review (2026-08-02) on taste rather
#: than measurement — it passed the gate exactly as these did, and its numbers stand in
#: the record. Recorded because the distinction matters for anyone adding to this tuple:
#: passing the gate is what makes a word *admissible*, not what puts it in the menu.
SEND_WORD_PRESETS: tuple[str, ...] = (
    "boom", "tango", "mango", "falcon", "rocket", "banana",
)


def enter_word(word: str) -> str:
    """The Send-then-Enter variant of a trigger word, in the order that degrades safely.

    Derived rather than asked for, and always in this order: a decode that loses a word
    from "go tango" yields "go" (no trigger at all) or "tango" (paste without
    submit). Reversing it would make a lost word *upgrade* a paste into a submit, which
    is the one direction a spoken execute trigger may not fail in.
    """
    return f"go {word.strip()}".strip()


def _trigger(utterance: str, words: tuple[str, str]) -> str | None:
    """"" for a plain Send, "enter" for Send-then-Enter, None for anything else.

    Whole utterance only, and that is the whole safety story: "boom goes the dynamite"
    is dictation, so a false fire needs the speaker to have said nothing else. Matched
    after the lead-in the rest of this module already strips, and after the punctuation
    Whisper adds — "Boom." is the same word.

    The longer word is tested first: "go boom" ends in the plain word, and testing in
    the other order would make the suffix unreachable.
    """
    stripped = _strip(_LEAD_ONLY.sub("", utterance)).lower()
    plain, enter = (w.strip().lower() for w in words)
    if enter and stripped == enter:
        return "enter"
    if plain and stripped == plain:
        return ""
    return None


#: P9. "That answer is the prompt I wanted" — the reply becomes the draft.
#:
#: An exact small set, and **whole-utterance only**, which is the entire safety argument:
#: "use that answer in the summary" is prose and must stay dictation, so the phrase is a
#: command only when it is the whole thing said. A false fire therefore needs the speaker
#: to have said nothing else, which is a much rarer accident than a phrase appearing
#: mid-sentence. Priced on `command_bench.py` before admitting, the way "follow and" was.
#:
#: The chip on the bubble does the same thing and is the floor: it cannot be mis-decoded,
#: and the workshop loop has to work for somebody this decoder keeps mis-hearing.
#: Lifted out of the pattern so the generated help sheet can read the grammar instead of
#: restating it: a verb added here reaches `commands.txt` on the next open, and a sheet
#: listing a verb the router does not have is the product lying to the person who went
#: looking for it (`flow/help.py`).
TAKE_VERBS = ("use", "take", "keep", "grab")

_TAKE_REPLY = re.compile(
    "^" + _LEAD + r"(?:" + "|".join(TAKE_VERBS) + r")"
    r"(?: that| the| this)?(?: last)?"
    r"(?: answer| reply| response)"
    r"[.!?]*$",
    re.I,
)

#: P9. "That is worth keeping" — the two shapes a note verb comes in, and the reason
#: there are two rather than one.
#:
#: **Bare** is a whole-utterance command and keeps *the last exchange*: the question and
#: the answer it produced. That is the shape the feature is actually for — somebody asks
#: something, likes the answer, and says two words. Whole-utterance-only is the same
#: safety argument the send trigger makes: a false fire needs the speaker to have said
#: nothing else.
#:
#: **With a payload** keeps words the speaker supplies, and it is accepted **only when
#: the draft is empty** (`_plan_exact` enforces it, not this pattern). With a draft held,
#: every word being said is going into that draft — "note that the API is deprecated" is
#: a sentence somebody is dictating into a prompt, and swallowing it into a note buffer
#: would take the words out of the thing they were being written into. An empty draft is
#: exactly the state an answer arrives into, since asking clears the question, so the
#: shape is unambiguous precisely where it is useful.
#:
#: Priced before admitting, the way every trigger in this file is, on the 580 real EdAcc
#: utterances (`scripts/command_bench.py`): **both shapes fire 0 times**. A third was
#: written and rejected by the same run — `remember (that) X` hit a real utterance
#: ("REMEMBER THAT BRINGS UP REMEMBER THE WHOLE LIKE GOOGLE GLASSES THING…"), which is
#: ordinary speech that would have been swallowed. It is not here, and the measurement is
#: why rather than taste.
#: The noun, and the one thing the decoder does to it.
#:
#: **"keep note" comes back as "Keep node"**, measured through the real microphone path
#: on 2026-08-05 and reproducible: `scripts/selfdrive.py --only notes` failed on it the
#: first time it ran, while the same words handed straight to the decoder came back
#: "Keep note." exactly. Different audio slice, different answer — the padding and the
#: gate are what separate the two paths, which is the whole reason that harness exists.
#: A /t/ heard as /d/ between vowels is the commonest consonant confusion there is, and
#: nothing about the four anchor accents makes it *less* likely.
#:
#: **The corpus cannot price this one and says so.** Both patterns still fire 0 times
#: across the 580 real EdAcc utterances with "node" admitted — but those utterances
#: contain the word "node" **zero** times, so that 0 is an absence of evidence rather
#: than evidence. EdAcc is conversation; "node" is a developer's word, and this product
#: is pointed at developers. So the safety here is structural rather than measured, and
#: it is two rules:
#:
#: - the bare form is a **whole utterance**, so "keep node" has to be everything said;
#: - the payload form admits "node" **only in front of `that`/`this`** — "node that the
#:   release goes out" is not a sentence, while "node the server is down" is one somebody
#:   might dictate, and only the correctly-spelled "note" opens that shape.
#:
#: **At three mis-heard spellings this stops**, the rule `_MISHEARD_PROMPT` set for the
#: same situation: a third spelling is a measurement that the family is open, and the
#: honest fix is then decode-time command bias rather than a longer list here.
_NOTE_NOUN = r"(?:note|node)"

_KEEP_NOTE_BARE = re.compile(
    "^" + _LEAD + r"(?:(?:keep|make|take) (?:a )?" + _NOTE_NOUN + r"|"
    + _NOTE_NOUN + r" (?:that|this|it)(?: down)?|write (?:that|this|it) down|"
    r"save (?:that|this|it)|jot (?:that|this|it) down)"
    r"(?: of (?:that|this|it))?[.!?]*$",
    re.I,
)

#: The payload form takes the **correct spelling only**, everywhere a payload can follow
#: it, and that asymmetry with the bare form above is deliberate. "keep node three
#: drained" is a sentence a developer dictates, and admitting the mis-hearing here turned
#: it into a note with "three drained" in it — caught by writing the case down rather than
#: by a corpus, since EdAcc has no "node" to catch it with. The bare form can afford the
#: mis-hearing because it is a whole utterance and "keep node" alone says nothing else;
#: this one cannot, because everything after the verb is the payload.
#:
#: `node` survives in exactly one place: in front of `that`/`this`, where the frame
#: carries the meaning and English does not offer a competing reading.
#:
#: **A bare `note X` is not here, and it was.** It swallowed *"note taking is not the same
#: as listening"* — found by `ADVERSARIAL_EMPTY` in `command_bench.py` the first run after
#: that set was written. The lesson is this module's oldest one, stated in `plan()` about
#: "delete": a weak verb is safe only when something else confirms it. `note` alone
#: confirms nothing — every sentence opening with the word is a candidate — while `note
#: that`, `keep a note` and `make a note` are frames a sentence does not fall into by
#: accident. So the payload needs a frame, and the cost is that "note the build is red"
#: is dictation while "note **that** the build is red" is a note. The Help sheet teaches
#: the frame, which is the shape people say anyway.
_KEEP_NOTE_PAYLOAD = re.compile(
    "^" + _LEAD + r"(?:(?:keep|make|take) (?:a )?note|"
    + _NOTE_NOUN + r"(?=\s+(?:that|this)\b)|"
    r"jot down|write down)"
    r"(?: (?:that|this|of that|of the fact that))?[,:]?\s+(.+)$",
    re.I,
)

#: P9. "We are done — give me what I kept." Whole-utterance only, 0 hits on the same 580.
#:
#: "wrap up" is common enough in speech that the whole-utterance rule is doing real work
#: here: "let's wrap up the sprint and move on" is a sentence, and it is not this. The
#: `notes` phrasings are included because "wrap up" is not what everybody reaches for —
#: half the point of the feature is named by its output, not by its ending.
#:
#: **`wrap[- ]?up`, and the hyphen is measured.** Said on its own, "wrap up" comes back
#: from the decoder as **"Wrap-up"** — 4 times in 6 through the real microphone path,
#: 2026-08-05 — because a two-word phrase with nothing around it is exactly where Whisper
#: reaches for the compound noun. A space-only pattern therefore missed it two runs in
#: three, and the flake surfaced as a `selfdrive` check that passed three runs and failed
#: the fourth. `_FOLLOWUP` carries `follow[- ]?up` for the same reason and `_ARTIFACT`
#: carries `write[- ]?up`; this is that idiom, not a new one.
_WRAP_UP = re.compile(
    "^" + _LEAD + r"(?:wrap[- ]?(?:up|it up|this up|things up)|"
    r"(?:write|type)[- ]?up (?:the|my|our) notes|"
    r"(?:give|show|send) me (?:the|my|our) notes|"
    r"(?:the |my )?notes,? please|"
    r"(?:save|export) (?:the|my|our) notes)[.!?]*$",
    re.I,
)

#: "Go do it" - the task just talked through goes to an agent in the background
#: (decisions.md 2026-12-04, "Companions"; `flow/jobs.py`). Whole-utterance only, for
#: the send trigger's reason: every one of these phrases also opens ordinary sentences
#: ("go do it yourself", "hand it off to the night shift"), and only the bare phrase is
#: safe. Priced on the 580 EdAcc utterances (`scripts/command_bench.py`): 0 hits.
_HANDOFF = re.compile(
    "^" + _LEAD + r"(?:go (?:ahead |on )?(?:and )?(?:do|fix|build|make) (?:it|that|this)|"
    r"hand (?:it|this|that) (?:off|over))"
    r"(?:,? (?:for me|now|please))*[.!?]*$",
    re.I,
)

#: The trailing group is the rest of the utterance, so "follow up, and add the logs"
#: is one turn rather than two: the user should not have to pause after the verb.
#:
#: `follow(?=,?\s+and\b)` is an elision, not a new verb. Live run 1 said "follow up and
#: mention the rollback plan" and the decoder dropped the unstressed "up" between two
#: stressed words — "roleback" scored 0.938 against the draft and was never the problem.
#: It lives in the pattern rather than in the alternation list for the reason `_LOWER`
#: carries `lower\s?case` there: it is a way the same phrase comes out, not another
#: phrase. The lookahead is the whole safety argument — bare "follow" must stay
#: dictation, because "follow the steps in the README" is a sentence somebody dictated.
#: Priced before admitting, on `command_bench.py`'s 580 real utterances: 0 misroutes,
#: unchanged from before the change.
_FOLLOWUP = re.compile(
    "^" + _LEAD + r"(?:follow[- ]?up|follow(?=,?\s+and\b)|following up|also|and also|"
    r"one more thing|add to that|on top of that)(?:[,:]| -)?(?:\s+(.*))?$",
    re.I,
)

#: P5. "Make it a proper prompt" is a *specific* rewrite, not a generic one, and it is
#: the request this product exists to serve well — so it gets its own verb rather than
#: being handed to the CLI as free text to interpret. Checked before `_SEMANTIC`,
#: which would otherwise swallow it on "make it".
_POLISH = re.compile(
    "^" + _LEAD + r"(?:"
    r"make (?:it|this|that) (?:a |an )?(?:proper|good|better|real|decent|clean|"
    r"clear|nice)? ?prompt|"
    r"make (?:it|this|that) into (?:a |an )?prompt|"
    r"turn (?:it|this|that) into (?:a |an )?(?:proper|good|better|real)? ?prompt|"
    r"(?:polish|tidy|clean up|structure|shape) (?:it|this|that|the prompt|"
    r"this prompt|my prompt)(?: up)?(?: as a prompt)?|"
    r"prompt(?:ify|ise|ize) (?:it|this|that)|"
    r"make (?:it|this|that) prompt[- ]?ready"
    r")(?:\W|$)",
    re.I,
)

#: The same frame with the noun left open, and a list of what the noun came back as.
#:
#: Live run 1, item 9: "make it a proper prompt" decoded as **"Make it a proper brown"**
#: and routed to a generic CLI rewrite instead of the prompt-shaping pass — the frame
#: survived the accent and the one word carrying the meaning did not. The `--takes 3`
#: run said the same sentence three times and produced **"brown", "prompt", "font"** —
#: so the frame holding while the noun moves is the measured behaviour, not one bad day.
#:
#: A list of what was heard, not a similarity bar, and the numbers are why: "brown"
#: scores **0.36** against "prompt" (`phonetic.similarity`) and "font" **0.40**, both
#: under half of `MATCH_THRESHOLD`, and neither shares a phonetic key with it — while
#: "proper" itself scores 0.67, "problem" 0.62 and "drop" 0.60. Any bar low enough to
#: admit the mis-hearings admits words that mean something else in the very same frame,
#: so there is no threshold to find. `_ALIASES` made this argument first.
#:
#: Bounded three ways, which is what makes one observation enough to act on: it is
#: consulted only after the exact reading fails, only inside a frame this specific, and
#: it changes *which instruction* a semantic plan carries — never whether one is sent.
#: "Make it a proper sentence" is a different request and stays a generic rewrite, and
#: so does "make the font bigger", which never enters the frame at all. And a polish
#: ignores the instruction text entirely (`refine.refine(polish=True)` swaps in its own
#: prompt), so the mis-heard word cannot reach the CLI even when this fires.
#:
#: **At five entries this stops.** Five nouns heard for one word is a measurement that
#: the family is open, and the honest fix is then decode-time command bias (Phase 3),
#: whose acceptance fixtures already wait in `tests/test_live_replay.py` — the fifth
#: edit writes a NEEDS_YOU entry instead, and `tests/test_edits.py` fails until it does.
_POLISH_FRAME = re.compile(
    "^" + _LEAD + r"(?:make|turn)\s+(?:it|this|that)\s+(?:into\s+)?(?:a\s+|an\s+)?"
    r"(?:proper|good|better|real|decent|clean|clear|nice)\s+(\w+)[.!?]*$",
    re.I,
)
_MISHEARD_PROMPT = {"brown", "font"}

#: P9. The converse requests that ask for a piece of *work* rather than an answer.
#: `ASK_SENTENCES` exists to keep a spoken reply carryable, and it is exactly wrong for
#: "give me a complete reusable prompt" — the request this product exists to serve
#: cannot fit its own ceiling. The profile is decided here, from the request, never
#: guessed from the answer's length after the fact.
#:
#: A search, not an anchored match like `_POLISH`: the canonical phrasing is "based on
#: our conversation, give me…", and its preamble is not a lead-in the grammar knows.
#: The accepted false-positive cost is an essay where three sentences were wanted;
#: the false negative truncates someone's work, which is worse.
_ARTIFACT = re.compile(
    r"\b(?:"
    r"(?:give|send|show|get) me (?:a|an|the|my) (?:\w+[- ]){0,3}?"
    r"(?:prompt|list|plan|checklist|template|summary|spec|write[- ]?up|document|"
    r"breakdown)|"
    r"(?:write|draft|generate|compose) (?:me )?(?:a|an|the)\b|"
    r"list (?:all|every|the)\b|"
    r"as a (?:table|checklist|list|markdown|json|yaml)\b"
    r")",
    re.I,
)


def is_artifact_request(utterance: str) -> bool:
    """Whether a converse-mode question is asking for a deliverable (P9 profiles)."""
    return bool(_ARTIFACT.search(utterance))

# Verbs that ask for judgement rather than a substitution — these are the only
# utterances allowed to reach a CLI.
_SEMANTIC = re.compile(
    r"^(?:make (?:it|this|that)\b|rewrite\b|reword\b|rephrase\b|shorten\b|"
    r"tighten\b|expand\b|summari[sz]e\b|turn (?:it|this|that) into\b|"
    r"fix (?:the )?(?:grammar|typos|spelling)\b|format (?:it|this)\b|"
    r"bullet(?: point)?\b|proofread\b|clean (?:it|this) up\b)",
    re.I,
)


@dataclass
class Plan:
    kind: Kind
    #: For LOCAL: the concrete operation. For SEMANTIC: the instruction to hand a CLI.
    target: str = ""
    payload: str = ""
    op: str = ""
    count: int = 1
    #: True when the target was named referentially ("the bit about X") rather than
    #: quoted. It changes what "delete" means: the user named a *region* by pointing at
    #: something inside it, so deleting only the thing they pointed at leaves the
    #: sentence around it dangling — "I attached the summary from." was the measured
    #: output before this existed.
    referential: bool = False
    #: True when this became SEMANTIC only because the target could not be found —
    #: "change X to Y" where no X is in the draft. That is a *suspected mis-hearing*,
    #: not a request for judgement, and it is worth one cheap re-decode before paying
    #: ~7 s for a CLI that will be asked to edit text not containing the word.
    escalated: bool = False

    def describe(self) -> str:
        if self.kind == "local":
            return f"{self.op}({self.target!r}" + (
                f" -> {self.payload!r})" if self.payload else ")"
            )
        return self.kind


def _strip(s: str) -> str:
    """Whisper punctuates and capitalises; instructions arrive as 'Change X to Y.'"""
    return s.strip().strip(" .!?,").strip()


#: The verbs a command can start with. Snapping only ever produces one of these.
_COMMAND_VERBS = (
    "change", "replace", "swap", "delete", "remove", "drop", "cut", "insert",
    "add", "capitalize", "capitalise", "uppercase", "lowercase", "scratch",
    "undo", "forget", "strike",
)

#: Mis-hearings too far from the intended word for edit distance to reach — the audit's
#: own examples. "the lead" is three edits from "delete" and would never snap, but it
#: is exactly what an accented "delete" comes back as.
#:
#: Every one of these is a *word people also say normally* ("stop", "at", "ad"), which
#: is why an alias never decides anything by itself: `plan()` only accepts a snapped
#: reading when it produces a local edit whose target is really in the draft. A wrong
#: guess costs nothing because it is discarded, not applied.
_ALIASES = {
    "the lead": "delete",
    "de lead": "delete",
    "delete the": "delete",
    "believe": "delete",
    "leplace": "replace",
    "re place": "replace",
    "displace": "replace",
    "stop": "swap",
    "swab": "swap",
    "shop": "swap",
    "chains": "change",
    "chain": "change",
    "cheng": "change",
    "in start": "insert",
    "in sert": "insert",
    "at": "add",
    "ad": "add",
    "scratched": "scratch",
    "scratch hat": "scratch that",
    "under that": "undo that",
    "and do that": "undo that",
    "cap it all eyes": "capitalize",
    "capital eyes": "capitalize",
    "low case": "lowercase",
    "up a case": "uppercase",
}
_SORTED_ALIASES = tuple(sorted(_ALIASES, key=len, reverse=True))

#: Suffixes a model adds to a verb it half-heard: "deletes", "deleting", "deleted".
_VERB_SUFFIXES = ("ing", "ed", "es", "s")


def _within_one_edit(a: str, b: str) -> bool:
    """True if `a` and `b` differ by at most one insert, delete or substitution.

    Bounded on purpose rather than a general Levenshtein: the question is only ever
    "is this the same word slightly mis-heard", and anything further away is a
    different word that the alias table should be deciding about explicitly.
    """
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diffs = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        if len(diffs) <= 1:
            return True
        # One transposition of adjacent letters — "deleet" for "delete". Two
        # substitutions by the strict definition, but a single slip of the ear, and
        # common enough in ASR output to be worth its own case.
        if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
            i, j = diffs
            return a[i] == b[j] and a[j] == b[i]
        return False
    # One insertion: walk both, allowing a single skip in the longer string.
    short, long = (a, b) if la < lb else (b, a)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = True
            j += 1
    return True


def _snap_verb(word: str) -> str | None:
    """The command verb this word was probably meant to be, or None.

    Short words are matched exactly: at three characters or fewer, one edit reaches
    too many unrelated words ("cut" would swallow "but", "cat", "cup").
    """
    low = word.lower()
    if low in _COMMAND_VERBS:
        return low
    if len(low) <= 3:
        return None
    # Stem first, then match: "deleting" strips to "delet", which is not a verb but is
    # one edit from one. Both halves of the mis-hearing have to be undone at once.
    stems = [low] + [
        low[: -len(s)] for s in _VERB_SUFFIXES if low.endswith(s) and len(low) > len(s)
    ]
    for stem in stems:
        if stem in _COMMAND_VERBS:
            return stem
    for stem in stems:
        if len(stem) <= 3:
            continue
        hit = next((v for v in _COMMAND_VERBS if _within_one_edit(stem, v)), None)
        if hit:
            return hit
    return None


#: Snapping only applies to utterances this short, counted after any lead-in.
#:
#: Measured: without this, suffix-stripping turned two sentence-opening gerunds into
#: commands — "Deleting a branch does not delete the history" became a delete, and
#: "Changing Tuesday to Wednesday broke the booking" became a replace. Both are
#: ordinary dictation, and both are long. Spoken commands are short: every entry in
#: the inventory is five words or fewer, so a guess about a long utterance is a guess
#: about a sentence, and it is not worth making.
SNAP_MAX_WORDS = 6

_LEAD_ONLY = re.compile("^" + _LEAD, re.I)


def snap(utterance: str) -> str:
    """Rewrite a mis-heard leading verb into the verb it was meant to be.

    Only the front of the utterance is touched — the target words are the user's own
    text and must not be "corrected" into something else. Aliases are tried longest
    first so "scratch hat" beats "scratch".
    """
    u = _strip(utterance)
    # The lead-in is split off first, not just skipped for counting: "could you please
    # deleting Tuesday" hides the verb behind three words of politeness, and snapping
    # the *first* token would only ever look at "could".
    m = _LEAD_ONLY.match(u)
    lead, body = (u[: m.end()], u[m.end():]) if m else ("", u)
    if len(body.split()) > SNAP_MAX_WORDS:
        return u

    low = body.lower()
    for phrase in _SORTED_ALIASES:
        if low == phrase or low.startswith(phrase + " "):
            return (lead + _ALIASES[phrase] + body[len(phrase):]).strip()
    head, _, rest = body.partition(" ")
    snapped = _snap_verb(head)
    if snapped and snapped != head.lower():
        return f"{lead}{snapped} {rest}".strip()
    return u


#: People name a target by pointing at it, not by quoting it: "delete the bit about the
#: standup", not "delete the summary from the standup". The referential head is not part
#: of the text being named, so it has to come off before the draft is searched.
#:
#: Found in the first real recording from a volunteer, on the one command of eleven that
#: misrouted. The phonetic matcher already resolves "stand up" to "standup" at 0.97 -
#: nothing was wrong with the matching, the target simply had four extra words on the
#: front. No synthetic prompt set would have produced that phrasing.
_REFERENTIAL = re.compile(
    r"^(?:the|that|this|any|those)?\s*"
    r"(?:bit|bits|part|parts|piece|section|sentence|line|paragraph|phrase|thing|"
    r"stuff|reference|mention|word|words)\s+"
    r"(?:about|regarding|concerning|mentioning|referring to|on|with|that says|"
    r"where (?:you|it) (?:say|says|mention|mentions))\s+(.+)$",
    re.I,
)


def plan(
    utterance: str,
    draft: str = "",
    triggers: tuple[str, str] = (SEND_WORD, SEND_ENTER_WORD),
    *,
    mode: str | None = None,
) -> Plan:
    """Decide what a spoken utterance means while a draft is held.

    `draft` is needed, not optional decoration. "Delete key handling is broken" is
    ordinary dictation, while "delete key handling" is an instruction — and nothing in
    the utterance distinguishes them. What distinguishes them is whether the target
    text actually exists in the draft. Requiring that is what makes a weak verb like
    "delete" safe to act on.

    Two passes. The utterance is read as spoken first; only if that produces no local
    edit is it re-read with a snapped verb (`snap()`), and that reading is accepted
    **only when it yields a local edit whose target is really in the draft**. So a
    guess can promote a mis-heard command to the thing the user meant, and can never
    demote ordinary dictation into an edit — "stop" only becomes "swap" when the words
    after it are genuinely in the draft, which is the same evidence the exact grammar
    already demands.
    """
    # First of all, and with no draft condition: the trigger presses a button, and a
    # button that only works when the router likes the draft is one that sometimes does
    # nothing. Every refusal lives in `send()`, where the chip's already are, rather
    # than being re-implemented one layer up. Ahead of the snapping passes too — a
    # trigger is an exact word by construction, and letting a verb snap *toward* one
    # would be edit distance deciding to execute something.
    if (submit := _trigger(utterance, triggers)) is not None:
        return Plan("send_trigger", op=submit)

    span_cache: dict[str, tuple[int, int] | None] = {}
    exact = _plan_exact(utterance, draft, mode=mode, _span_cache=span_cache)
    if exact.kind == "local":
        return exact
    snapped = snap(utterance)
    if snapped.lower() != _strip(utterance).lower():
        fuzzy = _plan_exact(snapped, draft, mode=mode, _span_cache=span_cache)
        if fuzzy.kind == "local":
            return fuzzy
        # Undo has no target to verify, so it is promoted only from the alias table,
        # never from an edit-distance guess: a spurious undo throws away real work.
        if fuzzy.kind == "undo" and exact.kind != "undo" and _is_alias(utterance):
            return fuzzy
    return exact


#: Operations that take existing words away. They are not blocked — they are *named*.
#:
#: Two stricter guardrails were built for these and both were measured and rejected:
#:
#: **A confidence bar on `avg_logprob`.** The obvious design, and an accent tax. On
#: 200 clips of real accented speech a −0.7 bar puts **38% of ordinary Spanish speech**
#: behind a confirmation against 0–5% for every other group (Spanish median −0.62 vs
#: −0.27…−0.32) — while still passing "Release the bit about the stand up" at −0.65 and
#: "Change the mirror to S-A-M-I-R" at −0.51, which is *better* than the clean
#: reading's −0.60. It penalises the accent and not the error.
#:
#: **Refusing snapped verbs for `delete_last`**, which is the one destructive op with
#: no target to verify — the same argument `plan()` already makes for undo. It works:
#: it stops "believe the last sentence" deleting a sentence. It also costs 100% → 92.9%
#: recall on three corruption classes, taking "deleting the last sentence" and "delet
#: the last sentence" with it, to prevent something that fires **0 times in 580 real
#: utterances**. Measurable cost, unmeasurable benefit.
#:
#: So the guarantee is the one P2 already makes about dropped speech, extended to
#: deleted speech: it may happen, it may not happen *unexplained*. Every destructive
#: edit reports the words it removed, and the undo stack still holds them.
DESTRUCTIVE = frozenset({"delete", "delete_last", "delete_range", "replace",
                         "replace_all"})


def removed_text(before: str, after: str, limit: int = 60) -> str:
    """The words an edit took away, for the note that announces it.

    Diffed rather than reconstructed from the Plan: `delete_last` counts trailing
    sentences and never names them, and a phonetic `replace` matches a span the user
    did not spell the way the draft does. In both cases the plan knows what was *asked
    for*, and only the two texts know what actually went.
    """
    # Words, not characters. A character diff of "Tuesday"→"Wednesday" reports that
    # "Tu … Tu" went missing, which tells the user nothing; the unit they think in is
    # the word they said.
    old, new = before.split(), after.split()
    gone = []
    for tag, i1, i2, _, _ in SequenceMatcher(
        None, old, new, autojunk=False
    ).get_opcodes():
        if tag in ("delete", "replace"):
            gone.append(" ".join(old[i1:i2]))
    joined = " … ".join(x for x in gone if x)
    return joined if len(joined) <= limit else joined[: limit - 1] + "…"


def added_text(before: str, after: str, limit: int = 60) -> str:
    """The words an edit put in, the mirror of `removed_text`.

    Needed because a case operation has no payload to learn from: "capitalize sameer"
    carries only a target, and the corrected spelling exists nowhere except in the
    resulting draft. Taken from the diff for the same reason `removed_text` is — the
    plan knows what was asked for, and only the two texts know what actually landed.
    """
    old, new = before.split(), after.split()
    got = []
    for tag, _, _, j1, j2 in SequenceMatcher(
        None, old, new, autojunk=False
    ).get_opcodes():
        if tag in ("insert", "replace"):
            got.append(" ".join(new[j1:j2]))
    joined = " … ".join(x for x in got if x)
    return joined if len(joined) <= limit else joined[: limit - 1] + "…"


def _collapse(joined: str) -> str:
    """`"Tuesday … Tuesday"` is one word changed twice, not two facts."""
    parts = joined.split(" … ")
    return parts[0] if len(set(parts)) == 1 else joined


def describe_change(p: Plan, before: str, after: str) -> str:
    """What to tell the user an edit just did, in words rather than in syntax.

    This used to hand `Plan.describe()` to the screen, so the note above a draft read
    `local: replace('thursday' -> 'Tuesday')` — a trace line, printed at somebody who
    wanted to know what happened to their sentence. The design pass called it out
    directly (decisions.md 2026-08-09): *the user needs the fact and the way back, not
    the operation name*. `Plan.describe()` still exists and is still the trace form; it
    is simply no longer what a person is shown.

    Read off the diff rather than off the plan, for the reason `removed_text` gives at
    length and which applies to every op rather than only the destructive ones: the plan
    knows what was *asked for*, and only the two texts know what landed. `delete_last`
    counts trailing sentences without ever naming one; a phonetic `replace` matches a
    span the draft spells differently from the way the user said it; a case operation
    carries no payload at all, so the corrected spelling exists nowhere but the result.
    A diff answers all three the same way and needs no branch per op.

    The plan is consulted for two things the texts cannot show: whether the change was
    made everywhere rather than once, and a line break, which moves no words at all.
    """
    gone = _collapse(removed_text(before, after))
    got = _collapse(added_text(before, after))
    every = " every" if p.op == "replace_all" else ""
    if gone and got:
        return f"changed{every} “{gone}” to “{got}”"
    if gone:
        return f"removed{every} “{gone}”"
    if got:
        return f"added “{got}”"
    if p.op == "break":
        return "split the line"
    # Nothing a word diff can see — a punctuation-only tidy, say. The trace form is a
    # poor thing to show somebody, and it beats showing them nothing at all.
    return p.describe()


def _is_alias(utterance: str) -> bool:
    low = _strip(utterance).lower()
    return any(low == p or low.startswith(p + " ") for p in _SORTED_ALIASES)


def _polish_misheard(utterance: str) -> bool:
    """Whether this is the polish frame with a known mis-hearing where "prompt" goes."""
    m = _POLISH_FRAME.match(utterance)
    return bool(m) and m[1].lower() in _MISHEARD_PROMPT


def _plan_exact(
    utterance: str,
    draft: str = "",
    *,
    mode: str | None = None,
    _span_cache: dict[str, tuple[int, int] | None] | None = None,
) -> Plan:
    u = _strip(utterance)
    if not u:
        return Plan("append")

    referential: set[bool] = set()
    span_cache = _span_cache if _span_cache is not None else {}
    resolved_cache: dict[str, tuple[str, bool]] = {}

    def cached_span(target: str) -> tuple[int, int] | None:
        if target not in span_cache:
            span_cache[target] = find_span(draft, target)
        return span_cache[target]

    def resolve(target: str) -> str:
        """The target as it should be searched for.

        Strips a referential head ("the bit about X" -> "X") only when doing so is what
        makes it findable, so a wrong guess costs nothing: the original is returned and
        the caller escalates exactly as before.
        """
        target = (target or "").strip()
        if target in resolved_cache:
            res, is_ref = resolved_cache[target]
            if is_ref:
                referential.add(True)
            return res
        if not target or cached_span(target) is not None:
            resolved_cache[target] = (target, False)
            return target
        m = _REFERENTIAL.match(target)
        if m and cached_span(m[1].strip()) is not None:
            res = m[1].strip()
            resolved_cache[target] = (res, True)
            referential.add(True)
            return res
        resolved_cache[target] = (target, False)
        return target

    def in_draft(target: str) -> bool:
        # Phonetic, not literal: the draft was transcribed from the same voice moments
        # earlier, so the word the user is naming may be spelled differently there.
        if not target:
            return False
        res = resolve(target)
        return bool(res) and cached_span(res) is not None

    # Before undo: "no, that was a command" starts like a hedge and must not be read
    # as one.
    if _RESCUE.match(u):
        return Plan("rescue")

    if _RECALL.match(u):
        return Plan("recall")

    if mode != "dictate":
        # Before `_FOLLOWUP`, which has no overlap today but is the neighbouring thread verb
        # and the one somebody would extend next.
        if _TAKE_REPLY.match(u):
            return Plan("take")

        if m := _FOLLOWUP.match(u):
            return Plan("followup", payload=_strip(m[1] or ""))

        # After `_TAKE_REPLY`, and the order is the whole reason both can exist: "keep that
        # answer" moves it into the draft and "keep note" files it, and they share a verb.
        # Testing the more specific one first is what keeps the shared verb from being
        # ambiguous — the same argument `_trigger` makes about "go boom" ending in "boom".
        if _KEEP_NOTE_BARE.match(u):
            return Plan("note")

        # The payload form, empty draft only — see `_KEEP_NOTE_PAYLOAD`. Falling through to
        # dictation is the correct outcome with a draft held, not a missed command.
        if not draft.strip() and (m := _KEEP_NOTE_PAYLOAD.match(u)):
            return Plan("note", payload=_strip(m[1]))

        if _WRAP_UP.match(u):
            return Plan("wrap")

        if _HANDOFF.match(u):
            return Plan("handoff")

    if _UNDO.match(u):
        return Plan("undo")

    if m := _BREAK.match(u):
        return Plan("local", op="break", payload="\n\n" if m[1].lower() == "paragraph" else "\n")

    if m := _DELETE_LAST.match(u):
        word, unit = m[1], m[2].lower()
        low_word = (word or "one").lower()
        if low_word == "zero":
            return Plan("append")
        n = _NUMS.get(low_word, 1)
        if word and word.isdigit():
            n = int(word)
        if n <= 0:
            return Plan("append")
        return Plan("local", op="delete_last", target=unit.rstrip("s"), count=n)

    # Must precede the generic _REPLACE: "replace all Bob with Alice" also matches
    # that pattern, but with target "all Bob", which is never in the draft — so it
    # would silently escalate to the CLI instead of doing a free local replacement.
    if m := _REPLACE_ALL.match(u):
        target, payload = _strip(m[1]), _strip(m[2])
        if in_draft(target):
            return Plan("local", op="replace_all", target=resolve(target), payload=payload)
        return Plan("semantic", payload=u, target=target, escalated=True)

    # "change X to Y" is a strong instruction shape — the connective makes it hard to
    # produce by accident. So if the target is missing we still treat it as an
    # instruction and let the CLI interpret it, rather than appending it as dictation.
    if m := _REPLACE.match(u):
        target, payload = _strip(m[1]), _strip(m[2])
        if in_draft(target):
            return Plan("local", op="replace", target=resolve(target), payload=payload)
        return Plan("semantic", payload=u, target=target, escalated=True)

    if m := _DELETE_RANGE.match(u):
        start, end = _strip(m[1]), _strip(m[2])
        if in_draft(start) and in_draft(end):
            return Plan("local", op="delete_range", target=resolve(start), payload=resolve(end))
        return Plan("semantic", payload=u, target=start, escalated=True)

    if m := _INSERT.match(u):
        text, where, anchor = _strip(m[1]), m[2].lower(), _strip(m[3])
        if in_draft(anchor):
            return Plan("local", op=f"insert_{where}", target=resolve(anchor), payload=text)
        return Plan("semantic", payload=u, target=anchor, escalated=True)

    # Case operations. Weak shapes that collide with normal speech, so like `delete`
    # they only count as instructions when the target is really in the draft.
    for pattern, op in ((_CAPS, "capitalize"), (_UPPER, "upper"), (_LOWER, "lower")):
        if m := pattern.match(u):
            target = _strip(next(g for g in m.groups() if g))
            if target.lower() in _PRONOUNS:
                return Plan("semantic", payload=u)
            if in_draft(target):
                return Plan("local", op=op, target=resolve(target))
            return Plan("append")

    # Ordered after the structural forms: "delete the last two words" must not be
    # swallowed by the generic delete rule.
    if m := _DELETE.match(u):
        target = _strip(m[1])
        if in_draft(target):
                return Plan("local", op="delete", target=resolve(target),
                        referential=bool(referential))
        return Plan("append")

    if _POLISH.match(u) or _polish_misheard(u):
        # `payload` is the draft-shaping request itself; refine.py substitutes its own
        # instruction, so nothing here has to describe *how* to write a prompt.
        return Plan("semantic", payload=u, op="polish")

    if _SEMANTIC.match(u):
        return Plan("semantic", payload=u)

    return Plan("append")


def apply_local(text: str, p: Plan) -> tuple[str, bool]:
    """Apply a LOCAL plan. Returns (new_text, applied).

    `applied=False` means the target was not found in the draft — the caller should
    escalate to the CLI rather than silently doing nothing, because the user did ask
    for something and a no-op would look like the app ignored them.
    """
    if p.op == "break":
        return text + p.payload, True

    if p.op == "delete_last":
        if p.count <= 0:
            return text, False
        if p.target == "word":
            spans = list(re.finditer(r"\S+", text))
            if len(spans) < p.count:
                return text, False
            if p.count == len(spans):
                return "", True
            return text[: spans[-p.count].start()].rstrip(), True
        # sentence / line
        if p.target == "line":
            line_spans = [m for m in re.finditer(r"[^\n]+", text) if m.group().strip()]
            if len(line_spans) < p.count:
                return text, False
            if p.count == len(line_spans):
                return "", True
            return text[: line_spans[-p.count - 1].end()].strip(), True
        sent_spans: list[tuple[int, int]] = []
        pos = 0
        for m in re.finditer(r"(?<=[.!?])\s+", text):
            if text[pos:m.start()].strip():
                sent_spans.append((pos, m.start()))
            pos = m.end()
        if text[pos:].strip():
            sent_spans.append((pos, len(text)))
        if len(sent_spans) < p.count:
            return text, False
        if p.count == len(sent_spans):
            return "", True
        return text[: sent_spans[-p.count - 1][1]].strip(), True

    if p.op == "replace_all":
        # Spans, not `re.sub`: the target may be spelled differently in different
        # places (a name the model was unsure about twice), and the payload must be
        # inserted literally — as a substitution template, a dictated backslash reads
        # as a group reference and either raises or splices in captured text.
        # Right to left, so each replacement cannot shift the spans still to come.
        spans = find_spans(text, p.target)
        out = text
        for begin, end in reversed(spans):
            out = out[:begin] + p.payload + out[end:]
        return _tidy(out), out != text

    if p.op == "delete_range":
        starts = find_spans(text, p.target)
        for start, first_end in reversed(starts):
            # Search for the end marker only *after* the start, so "delete from X to Y"
            # cannot silently produce a reversed, text-eating range.
            tail = find_span(text[first_end:], p.payload)
            if tail is not None:
                return _tidy(text[:start] + text[first_end + tail[1]:]), True
        return text, False

    if p.op == "delete" and p.referential:
        # "the bit about X" names the sentence X sits in. Deleting only X leaves the
        # rest of that sentence stranded, which is worse than doing nothing. Widening
        # can take more than the user meant when the sentence has two clauses — that is
        # the deliberate trade, and it is undoable.
        span = find_span(text, p.target)
        if span is None:
            return text, False
        ENDS = (".", "!", "?", chr(10))
        start = max((text.rfind(c, 0, span[0]) for c in ENDS), default=-1)
        end = min(
            (i for i in (text.find(c, span[1]) for c in ENDS) if i >= 0),
            default=-1,
        )
        start = 0 if start < 0 else start + 1
        end = len(text) if end < 0 else end + 1
        return _tidy(text[:start] + text[end:]), True

    if p.op in (
        "replace", "delete", "capitalize", "upper", "lower",
        "insert_before", "insert_after",
    ):
        # Hits the LAST occurrence: a spoken correction almost always refers to what
        # was just said, not to the first time it appeared. Phonetic, so the span may
        # be spelled differently from what the user said — `found` is the draft's own
        # text, which is what case operations must transform.
        span = find_span(text, p.target)
        if span is None:
            return text, False
        idx, end = span
        found = text[idx:end]
        if p.op == "replace":
            new = p.payload
        elif p.op == "delete":
            new = ""
        elif p.op == "capitalize":
            new = re.sub(
                r"(?<!')\b\w+(?:'\w+)*",
                lambda m: m.group(0)[0].upper() + m.group(0)[1:].lower(),
                found,
            )
        elif p.op == "upper":
            new = found.upper()
        elif p.op == "lower":
            new = found.lower()
        elif p.op == "insert_before":
            new = f"{p.payload} {found}"
        else:
            new = f"{found} {p.payload}"
        return _tidy(text[:idx] + new + text[end:]), True

    return text, False


def _tidy(s: str) -> str:
    """Clean up what an edit leaves behind.

    Deleting a phrase that sat between two commas strands both of them next to each
    other ("Keep this,, keep the end"), so adjacent marks are collapsed too.
    """
    s = re.sub(r"[^\S\n]{2,}", " ", s)
    s = re.sub(r"[^\S\n]+([,.!?;:])", r"\1", s)
    s = re.sub(r"([,;:])(?:[^\S\n]*[,;:])+", r"\1", s)  # ",," -> ","
    s = re.sub(r",[^\S\n]*\.", ".", s)  # ",." -> "."
    return s.strip()


# -- spoken punctuation -------------------------------------------------------

#: "You say the key; the text carries the shape" (Refine.dc.html). The inline
#: phrases, longest first — "press tab" must win over "tab", and the
#: structural keys over the marks. The indent is four spaces because that is
#: what the artboard's mono block shows, and because a literal \t would render
#: at whatever stop the *receiving* app chose: Flow pastes into apps it knows
#: nothing about, and the artboard's promise is the shape, not the character.
#:
#: **Unconditional, by design** — the convention the send trigger set, one
#: level down: a key phrase is the shape wherever it appears, including inside
#: prose. "press enter to continue" comes out "\n to continue", and that is
#: the intent of the feature rather than a mis-route — the words are never
#: lost (undo holds them, as it does for every append). The grammar's other
#: convention — verify against the draft before acting — does not apply here
#: because nothing is acted *on*: the text is only ever the user's own words,
#: rearranged. Priced against that trade, the table stays small: keys a
#: speaker reaches for *as* keys, not every mark English has a name for.
_SHAPE_TABLE: tuple[tuple[str, str], ...] = (
    ("press enter", "\n"),
    ("press tab", "    "),
    ("question mark", "?"),
    ("exclamation mark", "!"),
    ("exclamation point", "!"),
    ("full stop", "."),
    ("newline", "\n"),
    ("tab", "    "),
    ("dash", "- "),
    ("hyphen", "-"),
    ("comma", ","),
    ("period", "."),
    ("colon", ":"),
    ("semicolon", ";"),
)

_SHAPE_WORDS: tuple[tuple[list[str], str], ...] = tuple(
    (phrase.split(), piece) for phrase, piece in _SHAPE_TABLE
)

#: The spoken connective a key phrase may arrive with — "then tab" is the key
#: and its "then", which is the artboard's own example. Consumed only when a
#: key follows it, so "back then" in prose keeps its word.
_SHAPE_LEADS = ("then", "and then")

#: The pieces that attach to the word before them instead of standing alone.
_ATTACH = frozenset({",", ".", "?", "!", ":", ";"})


def _key_at(
    tokens: list[str], i: int, *, clean: list[str] | None = None
) -> tuple[int, str] | None:
    """(words consumed, piece) if a key phrase starts at tokens[i], else None."""
    src = clean if clean is not None else [t.lower().strip(".,!?\"'") for t in tokens]
    for words, piece in _SHAPE_WORDS:
        if src[i:i + len(words)] == words:
            return len(words), piece
    return None


def shape(text: str) -> str:
    """Resolve inline spoken punctuation in dictated text.

    Runs where dictation becomes draft — `Draft.append`, the one funnel every
    append path in `_route` goes through — which is what puts it in front of
    both surfaces and never behind the CLI (the brief's one hard rule: Type
    gets it with no CLI on the machine). Finals only, matching the rest of
    the grammar: partials are a preview of the raw decode and have always been.
    """
    if "\n" in text:
        return "\n".join(shape(line) for line in text.split("\n"))
    tokens = text.split()
    clean = [t.lower().strip(".,!?\"'") for t in tokens]
    out: list[tuple[str, str]] = []  # ("word", token) or ("shape", piece)
    i = 0
    while i < len(tokens):
        hit = _key_at(tokens, i, clean=clean)
        if hit is not None:
            n, piece = hit
            out.append(("shape", piece))
            i += n
            continue
        lowered = tokens[i].lower().strip(".,!?")
        # A lead-in with a key behind it is consumed, never emitted; without
        # one it is an ordinary word. "and" only counts as the front of
        # "and then" — "back then" in prose keeps its word.
        lead = 0
        if lowered == "then" and _key_at(tokens, i + 1, clean=clean) is not None:
            lead = 1
        elif (lowered == "and" and i + 2 < len(tokens)
                and tokens[i + 1].lower().strip(".,!?") == "then"
                and _key_at(tokens, i + 2, clean=clean) is not None):
            lead = 2
        if lead:
            i += lead
            continue
        out.append(("word", tokens[i]))
        i += 1

    result = ""
    for kind, piece in out:
        if kind == "word":
            if result and not result.endswith((" ", "\n", "-")):
                result += " "
            result += piece
        elif piece == "\n":
            result = result.rstrip(" ") + "\n"
        elif piece in _ATTACH:
            result = result.rstrip(" ") + piece
        elif piece == "- ":
            # A bullet at line start, a spaced dash mid-sentence — the space
            # before it is earned by a word being there, never by a newline.
            if result and not result.endswith((" ", "\n")):
                result += " "
            result += "- "
        else:
            # The indent and the hyphen carry their own spacing.
            result = result.rstrip(" ") + piece if piece == "-" \
                else result + piece
    return result


def command_bias(draft: str, limit: int = 48) -> str:
    """The vocabulary a suspected command should be re-decoded against.

    Every trigger verb, plus the words already in the draft — because the target of a
    correction is, by definition, something already on screen. Biasing toward exactly
    those two sets is what makes a second pass worth running: it is not a better model,
    it is the same model told what the answer is likely to be drawn from.

    Bounded, longest words first: the draft can be arbitrarily long, and the lexicon
    measurement in PROGRESS.md is emphatic that a large irrelevant prompt costs
    accuracy. Long words carry more information and are likelier to be the ones a
    decoder gets wrong.
    """
    seen: set[str] = set()
    words: list[str] = []
    for token in re.findall(r"[A-Za-z][A-Za-z'-]+", draft):
        key = token.lower()
        if key not in seen and len(token) > 3:
            seen.add(key)
            words.append(token)
    words.sort(key=len, reverse=True)
    room = max(0, limit - len(_COMMAND_VERBS))
    return " ".join((*_COMMAND_VERBS, *words[:room]))
