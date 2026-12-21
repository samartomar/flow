"""The state machine: capture -> partials -> held draft -> voice corrections -> send.

UI-agnostic on purpose. `Session.tick()` is a pump the caller drives — a `while` loop
in the headless harness today, `tkinter.after()` once the pill exists — and
`Session.events()` drains what happened. No UI framework is imported here.

Decode runs on a worker thread. That is the fix for the defect stage 3 exposed: with a
synchronous decode, wall time became `audio + sum(decode)` and partial latency drifted
further behind speech the longer someone talked.
"""

from __future__ import annotations

import queue
import re
import os
import sys
import threading
import time
import traceback
import unicodedata
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import Enum
from pathlib import Path
from typing import NamedTuple

import numpy as np

from . import MAX_UTTERANCE_SEC, SAMPLE_RATE
from . import agents, acp, answer_styles, jobs, kinds, perspectives, live, screen, sessions, takeback
from .asr import Transcriber
from .clean import draft_speech, route_speech
from .audio import BLOCK, Mic, SpeechGate, rms_db
from .diag import Diag, NullDiag
from .edits import (
    SEND_ENTER_WORD,
    SEND_WORD,
    Plan,
    added_text,
    apply_local,
    command_bias,
    describe_change,
    is_artifact_request,
    plan,
    removed_text,
    shape,
    whole_undo,
)

#: P4/P8: the local operations that teach Flow a spelling. Every one of these replaces
#: some words with others, so the diff names both halves of a confusion pair. The rest
#: (delete, insert, break, undo) either take words away or add words that were never a
#: correction of anything, and have nothing to teach.
#: `lower` is deliberately absent. The other four mark a token as a name, an acronym or
#: a different word. Lower-casing usually marks ordinary prose.
LEARNABLE = ("replace", "replace_all", "capitalize", "upper")
from .help import exits_note
from .history import (
    ANSWERED,
    ASKED,
    DICTATED,
    MAX_TEXT,
    REFINED,
    SET_ASIDE,
    NullHistory,
    make_entry,
    new_id,
)
from .notes import Notes, render as render_notes, write as write_notes
from .phonetic import MATCH_THRESHOLD, similarity
from .profile import SCREEN_DEFAULT, SCREEN_MODES, path_key
from .refine import TIMEOUT_SEC as REFINE_TIMEOUT_SEC
from .refine import MAX_CHARS as REFINE_MAX_CHARS
from .refine import ASK_TIMEOUT_SEC, EFFORT_DEFAULT, Health
from .refine import app_note, ask, available, can_see, named, refine, tail_sent
from .thread import ASK_CONTEXT_CHARS, Thread

# -- P4/P8: what a repair typed by hand teaches -------------------------------
#
# The spoken half of this has worked since P8: "change sameer to Samir" is applied
# locally and the diff either side of it is kept as a labelled confusion pair. The typed
# half taught nothing at all, and that is the gap that matters most — because the people
# who type their fixes are precisely the people the spoken path fails. Flow's recorded
# worst defect is the register gap: a correction phrased as a description rather than as
# a command does not route, the first Indian-L1 volunteer went 0/10 on it, and those
# users stop saying corrections and start typing them into the Edit box. Every repair
# they made was thrown away, so the profile learned fastest for the speakers who needed
# it least.
#
# What follows is the evidence bar, and it is deliberately higher than the spoken one.
# A spoken correction is *labelled*: the user named the operation, the target and the
# replacement out loud. A typed edit is a text diff, and a diff cannot tell a repair from
# a rewrite, a name from a sentence-initial capital, or a mishearing from a change of
# mind. So everything below is a way of asking "is this the decoder's mistake, or the
# author's second thought", and refusing when the answer is not clearly the first.

#: How much of the draft may change before an edit stops being a correction.
#:
#: A quarter, because a fix and a rewrite are not close together and nothing needs to
#: split hairs between them: repairing a misheard name touches one word in a sentence,
#: while rewriting a paragraph touches most of it. Past this the whole edit yields
#: nothing — not "the plausible-looking pairs out of it", nothing — because a rewrite
#: that happens to contain a phonetically close pair is the exact case where the pair is
#: an artefact of how `difflib` chose to align two different texts rather than evidence
#: about the decoder.
#:
#: Insertions and deletions count against this budget even though neither can ever
#: produce a pair on its own. An edit that fixes one word and composes two new sentences
#: is composition, and composition is not supervision; the fix is not lost, only
#: unlearned *this time*, and `PROMOTE_AFTER` means one sighting was never going to
#: teach anything by itself anyway.
REWRITE_SHARE = 0.25

#: Below this a token is not vocabulary. "a", "an", "to", "of", "I" — the words a typed
#: repair shuffles most, and short enough that
#: they sit within any phonetic bar worth having of each other.
MIN_LEARNABLE_CHARS = 3

#: Sentence punctuation, stripped from both ends of every candidate before anything is
#: compared. `learn_pair` does this too and says why: the same name arrives as "priya,"
#: in one sentence and "priya" in the next, and two keys at one sighting each never
#: reach `PROMOTE_AFTER`. Done here as well so the *rejections* below agree with it —
#: "plan," -> "plan" has to be recognised as the punctuation-only change it is.
_PAIR_EDGE = ".,!?;:\"'"

#: What marks a token as an address rather than a word: a path, a URL, an email, a file
#: name. Tested after the sentence punctuation above is stripped, so an ordinary word
#: ending a sentence is not mistaken for a domain. Skip addresses in suggestions.
_ADDRESS_MARKS = frozenset("/\\@:.")


def _learnable_token(token: str) -> str | None:
    """One side of a candidate pair, cleaned — or None if it is not vocabulary.

    Applied to every token of a span independently rather than to the joined phrase, so
    a two-word span cannot smuggle a number or a path in beside a real word.
    """
    token = token.strip().strip(_PAIR_EDGE)
    if len(token) < MIN_LEARNABLE_CHARS:
        return None
    # Numbers are dictation, never vocabulary. "2024" -> "2025" is the author correcting
    # a fact, and no amount of repetition makes a digit string worth suggesting.
    if any(ch.isdigit() for ch in token):
        return None
    if any(ch in _ADDRESS_MARKS for ch in token):
        return None
    return token


def typed_pairs(before: str, after: str) -> list[tuple[str, str]]:
    """The confusion pairs a hand edit is evidence *for* — never the ones it implies.

    Word-level `difflib` either side of the Edit box, keeping only the changes shaped
    like a mishearing being repaired. A replacement qualifies when it swaps one token
    for one token, or a two-token span for a two-token span — an equal count on both
    sides, because that is the shape of a word misheard as a word. An unequal span
    ("some ear" -> "Sameer") is left alone on purpose: the alignment is a guess, and a
    guess about which half of "some ear" was the mistake is not evidence.

    Then the pair has to sound alike, at `phonetic.MATCH_THRESHOLD` — the same 0.82 the
    router uses to decide a span is the word the user just named. Sharing the number is
    the argument: that threshold was swept against ten real mis-transcription pairs and
    354 real utterances, and the question here is the same question in the other
    direction. "roleback" -> "rollback" scores 0.938 and is a mishearing; "cat" ->
    "meeting" scores 0.200 and is somebody changing their mind about what to write.

    **Case-only changes are refused here and accepted by `learn_pair`, and the asymmetry
    is the point.** Spoken, a case fix is an explicit act: "capitalize sameer" names the
    word, which is why `learn_pair` keeps it and calls it the most common vocabulary
    correction there is. Typed, the same two strings are ambiguous in a way speech never
    is — "priya" -> "Priya" marks a name, but "the" -> "The" is a capital forced by a
    full stop the user just added, and nothing in the diff tells them apart.
    Reserve case-only learning for explicit spoken commands.

    Returns pairs in draft order, and returns them *unlearned*: the caller decides what
    to do with them, which is what keeps `dismissed` honoured in one place.
    """
    old, new = before.split(), after.split()
    if not old or not new:
        # Nothing to correct, or nothing left of it. An empty draft typed into is
        # composition and an emptied one is a discard; neither is a repair.
        return []

    ops = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    # Measured against the draft as it was, since that is the thing being repaired, and
    # by the wider side of each change so that neither growing nor shrinking a span can
    # hide under the budget.
    touched = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")
    # The floor is two words, and it is two rather than one because two is the largest
    # correction this function will ever emit — the equal two-token span below. A
    # percentage alone would make that shape unreachable in any draft under eight words,
    # so the rule would allow something the budget silently forbade. Below the floor the
    # share means nothing anyway: a share is a claim about a sentence, and a three-word
    # draft is not one.
    if touched > max(2, REWRITE_SHARE * len(old)):
        return []

    out: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in ops:
        # Insertions and deletions are skipped outright: neither names a pair. Words
        # added were never a correction of anything, and words taken away were not
        # corrected *to* anything.
        if tag != "replace":
            continue
        gone, got = old[i1:i2], new[j1:j2]
        if len(gone) != len(got) or not 1 <= len(gone) <= 2:
            continue
        cleaned = [_learnable_token(t) for t in (*gone, *got)]
        if any(t is None for t in cleaned):
            continue
        wrong = " ".join(cleaned[:len(gone)])
        right = " ".join(cleaned[len(gone):])
        # One test for three refusals: identical tokens, a punctuation-only change that
        # the edge strip has already collapsed to identical, and a case-only change.
        if wrong.lower() == right.lower():
            continue
        if similarity(wrong, right) < MATCH_THRESHOLD:
            continue
        out.append((wrong, right))
    return out


#: What every converse ask carries after the question. It used to say the opposite of
#: this — "help the developer refine the prompt above … do not carry out the task it
#: describes" — and that is the sentence Flow's first three outside users met
#: (decisions.md 2026-08-03). Asked "how are you", codex answered *"The prompt is clear
#: as casual conversation, but it does not request any coding work"*. The instruction
#: was obeyed exactly, which is the proof it was the wrong instruction: nobody was
#: workshopping a prompt, they were asking to learn about a project. The
#: improve-this-prompt brief survives where a prompt actually exists, which is Refine.
#:
#: **Placed after the question, and that is not a style choice.** `refine.ask()` keeps
#: the *tail* of an over-long input, so anything in front of the text is the first thing
#: discarded — and it would be discarded for exactly the long questions this is most
#: likely to be handling. Trailing framing survives the cut that heading framing does
#: not, which a test asserts on a question 3 000 characters past `MAX_CHARS`.
GROUNDING = (
    "\n\n---\n"
    "Answer the question above for the developer who asked it.{workspace}"
)

#: The workspace clause, empty when there is none, so an ungrounded ask does not claim
#: a project it has not got. It grants rather than instructs: a question about the
#: weather must not send the CLI reading source files, and a question about the project
#: must.
GROUNDING_WHERE = (
    "\nWORKSPACE: {path} - the developer is working there; consult it when the question "
    "concerns it."
)


def ask_framing(cwd: str | None) -> str:
    """The trailing clause `_start_ask` appends, and what the budget is measured against.

    A function rather than a `.format` inside `_start_ask` because two callers need the
    same string to agree — the one that sends it and the one that sizes the question to
    fit beside it.
    """
    return GROUNDING.format(
        workspace=GROUNDING_WHERE.format(path=cwd) if cwd else ""
    )

#: The moment of egress names the ground (decisions.md "Workspace grounding"): the
#: leaf, not the path, because the note is glanced at as the question leaves — and
#: bounded, because it is the one word in that note the user's filesystem wrote.
#: `help.MAX_HEAD`'s figure, `help.fit`'s idiom.
WORKSPACE_LEAF_MAX = 24

#: How long a released question waits for the picture its eye asked for. A capture is
#: tens of milliseconds; a window that takes longer than this is hung, and the question
#: is not held hostage to it - it goes without the picture, and the pill says so.
SCREEN_WAIT_SEC = 3.0

#: What the pill says when the screen setting changes (`Session.set_screen_mode`).
SCREEN_MODE_NOTE = {
    "click": "your window goes with a question when you click the eye",
    "always": "every question takes a picture of your window - the outline shows which",
    "never": "pictures of your window are off",
}

#: How close an utterance has to sound to a configured trigger before Flow says so.
#:
#: Go Tango vs GOOD THING scores 0.833. At 0.84 no hint fires on
#: the 4,866 EdAcc sequences in test_triggers. This only affects hints.
NEAR_MISS_SIMILARITY = 0.84

#: How many recent items are kept for the Recent menu. Bounded by count the way `Thread`
#: is, and for R8's reason: a long session must cost what a short one costs.
#:
#: **In memory and nowhere else** (decisions.md 2026-08-03, part 3). Flow's standing
#: position is that the words are never stored, and that holds here by construction
#: rather than by care — nothing in this file writes, `diag.NEVER` refuses every field
#: that could carry them, and a test asserts no new file appears under the settings
#: folder across a full session. The cost is that quitting loses it. If that ever bites
#: somebody the next shape is an opt-in on-disk history, never a default one.
RECENT_MAX = 20

#: What a Recent entry is, in one word: dictated, asked, or answered. Roles rather than a
#: bare list, because "what I said" and "what came back" are the two things somebody is
#: looking for and a flat list makes them look the same.
RECENT_SAID = "said"
RECENT_ASKED = "asked"
RECENT_ANSWERED = "answer"

#: Minimum audio growth before asking for a fresh partial. Paired with the
#: worker-idle check below, this is what bounds partial latency.
PARTIAL_MIN_GROWTH_SEC = 0.7
HANDSFREE_PARTIAL_SEC = 0.384  # six 64 ms blocks
# Accept a shorter natural gap once speech has accumulated. Continuous
# sound still uses the decoder limit, never an arbitrary mid-word cut.
HANDSFREE_LONG_SEC = 6.0
HANDSFREE_LONG_GAP = 3  # 192 ms

#: How long `Session._available` trusts one PATH walk for the agent CLIs.
CLI_LOOKUP_SEC = 30.0

#: How long the input stream a push-to-talk release stops *reading* stays open.
#:
#: The release used to close the stream and the next press reopen it: `Pa_Terminate`
#: and `Pa_Initialize`, a fresh `InputStream`, and then 111-266 ms before the first
#: block arrived — measured on this machine — all of it on the UI thread and all of it
#: in front of the first word. The quiet head of that word is what opened the gate,
#: and it was already gone.
#:
#: So the stream lingers. Nothing reads it: `_mic_started` is False, `tick()` is not
#: driven, the queue fills to its 256 blocks and throws the oldest away unread, and the
#: next press drains it and starts from now. That is the same posture the idle unload
#: has always taken with the toggle gesture — an open, unread microphone is a device
#: handle and not a recording — and it ends on its own after a minute of no holds,
#: from `pump_results`, which runs whether or not the pill is armed.
MIC_LINGER_SEC = 60.0

#: A spoken send trigger heard by the *partial* decoder fires once the gate has heard
#: this many quiet blocks in a row (64 ms each) — about 200 ms of silence after the
#: word — instead of after the 800 ms hangover and a second, final decode of the same
#: audio. Measured on this machine that path cost 1.6-2.5 s between "boom" and the
#: paste; this one costs the partial, which the decoder was going to run anyway.
TRIGGER_QUIET_BLOCKS = 3

#: Only a short utterance can be a trigger heard early. "boom" with its pre-roll and
#: its silence is under two seconds; a partial of a longer one that happens to read
#: as the trigger is a sentence still being spoken, and the final will say what it was.
TRIGGER_MAX_SEC = 3.0

#: R8: drop the models after a long quiet spell. The mic stays open — it is cheap, and
#: keeping it means speech still wakes the session with no keypress. This is a
#: deliberate narrowing of what docs/analysis.md §4 proposed (which released the mic
#: too): releasing it would make the app unable to hear its own wake-up.
#:
#: **"the 141 MB model" is what this comment used to say, and it was one tier out of
#: date.** Two are resident — `base.en` for partials at 141 MB and `small.en` for finals
#: at 464 MB — so what the idle path gives back is ~605 MB, not 141. The number is worth
#: correcting rather than rounding past: it is the entire case for unloading at all, and
#: it is four times better than the sentence defending it claimed.
#:
#: **Thirty minutes, not five.** Five was measuring the wrong thing — it asked how long
#: the session had been quiet, and answered as if quiet meant gone. It does not: the gaps
#: inside an ordinary working session run well past five minutes, so the common case was
#: not "reclaim memory from somebody who left", it was "pay a reload in the middle of
#: somebody's first sentence back". Half an hour rides out the gaps in a day and still
#: hands the memory back overnight, which is the case the unload was written for.
IDLE_UNLOAD_SEC = 1800.0

#: How long a warm request holds the models against the idle unload.
#:
#: Exists because the two clocks disagreed about what "idle" means. `_last_activity` is
#: only moved by Flow's own milestones, so a person who has just *reached for the chord*
#: is still idle by that measure — and the health pump, which runs every tick, could
#: unload the models between the press and the release that starts capture. That is the
#: one moment the warm exists to cover, and it is exactly the moment it would have lost.
#:
#: A grace window rather than a touch of `_last_activity`, because they answer different
#: questions and conflating them costs the unload its meaning: a chord press-down also
#: arrives from Windows' own `ctrl+win+arrow`, and letting that reset the idle clock
#: would mean anybody who switches virtual desktops through the day never unloads at
#: all. Sixty seconds covers press-hold-release-speak and then stops mattering.
WARM_GRACE_SEC = 60.0

#: How long the Models page keeps saying how a speech-engine switch ended. A success is a
#: confirmation and not a fact worth keeping on screen; a failure stays long enough to be
#: read and acted on, because the toast that carried it has gone by.
ENGINE_DONE_SEC = 6.0
ENGINE_FAILED_SEC = 30.0

#: How long to wait between attempts to reopen a microphone that went away.
#:
#: Measured on this machine, not chosen. Terminating and re-initialising PortAudio so it
#: sees the hardware as it is now costs **12.2 ms** (11.5-13.8 over six rounds), opening
#: the stream behind it **20.6 ms** (20.1-23.0), and the first block arrives **111-266 ms**
#: after the open begins. So an attempt that is going to work is over in about a tenth of
#: a second, and a second of waiting is roughly four times the worst of that end to end —
#: long enough that the next attempt is a fresh chance at a device still settling rather
#: than the same failure re-timed, and short enough that the whole ordeal fits inside the
#: `AUTO_ASK_SEC` pause a converse user already sits through.
#:
#: Sleeping is not how the wait is spent: the retry is a deadline the pump checks, so the
#: UI keeps drawing at 30 ms and everything else in `tick()` keeps running.
MIC_RETRY_SEC = 1.0

#: How long a desktop capture attempt waits for the Windows audio driver.
MIC_OPEN_SEC = 2.0

#: How many reopen attempts, counting the immediate one. Three, and the count is an
#: argument about what each attempt is for rather than a round number:
#:
#: 1. **Now**, in the frame the loss is noticed. The commonest real failure is not a
#:    device dying but the *default moving* — a headset plugged in, Windows switching to
#:    it, the old stream orphaned. The replacement is already there, so this attempt
#:    costs a tenth of a second and usually ends the incident before the user has
#:    finished looking down at the pill.
#: 2. **and 3. A second and two seconds later**, for the device that is coming back but
#:    is not back yet: a USB endpoint re-enumerating, a Bluetooth headset re-pairing
#:    after a dropout.
#:
#: Past that, waiting stops being honesty. A device that has not returned in two seconds
#: is not settling, and the truthful end state is the one a failed *startup* already
#: produces: the pill goes off, the reason is on screen, and clicking it tries again
#: against whatever is plugged in by then. That is a better offer than a pill sitting
#: there retrying forever while its owner wonders whether it is listening — which is
#: exactly what the five-second health check used to do, every five seconds, for as long
#: as the session lasted.
MIC_RETRIES = 3

#: How long `close()` waits for a thread it owns before abandoning it. Every wait on the
#: quit path is bounded, because the two threads being waited on are the ones with no
#: ceiling of their own: a decode is however long the audio is, and a first-run preload
#: is a 141 MB download. Both are daemons, so abandoning one costs nothing at the door;
#: blocking the quit behind either costs the user a window that will not go away.
JOIN_SEC = 2.0

#: How long a Refine/Continue chip stays armed. The chip means "the next thing I say",
#: and after this long the next thing someone says is a different thought.
FORCE_NEXT_TTL_SEC = 30.0

#: P9. How long a settled draft waits in converse mode before it is asked on its own.
#:
#: Converse mode is meant to be a conversation, and product.md states P9's acceptance as
#: "speak, the reply appears, speak again" — no button in that sentence. But R5 says a
#: draft is never auto-sent, and R5 is what makes accented ASR survivable: the correction
#: loop only exists because there is a held draft to correct. The reconciliation is that
#: R5 protects the *irreversible* act. Pasting into a focused window is irreversible and
#: stays manual forever; asking a question is not, and its answer is additive.
#:
#: Four seconds is a measured floor rather than taste. On the one recording where every
#: item was located, the pauses a speaker leaves between separate spoken items run
#: 1.4–3.3 s (median 2.5 s) — and every one of those gaps also contains a spoken item
#: number, so the pure silence is shorter still. Anything under ~3.3 s therefore fires
#: while someone is still mid-thought. This clears the longest pause measured, the
#: countdown sits on the button the entire time so it is never a surprise, and speaking
#: holds it — which is what "still correctable until it fires" has to mean.
AUTO_ASK_SEC = 4.0

#: P9 profiles: past either bound, an artifact answer is rendered whole and *spoken* as
#: a one-line pointer instead of read out. The reason is invariant 6, not politeness:
#: Flow is deaf for as long as it talks, and a 60-line prompt read at the measured
#: 1.5 words/s is minutes of deafness with no way back in but clear, disarm or mute.
#: Three lines / 300 chars is about what a listener can hold of structured content
#: anyway; a conversational answer is never summarised, whatever its length.
ARTIFACT_SAY_MAX_LINES = 3
ARTIFACT_SAY_MAX_CHARS = 300

#: What `level_db` reports while the microphone is not evidence.
#:
#: Below any real room — a quiet room with a good USB mic measures −96.7 dB — so every
#: meter maps it to silence without needing to know why. A number rather than `None`
#: because a second type for a common state is a second thing every caller can forget.
DEAF_DB = -120.0


class State(str, Enum):
    IDLE = "idle"  # not capturing
    LISTENING = "listening"  # speech in progress
    DRAFT = "draft"  # text held, awaiting refine / continue / send
    REFINING = "refining"  # a CLI rewrite is in flight
    ASKING = "asking"  # P9: a converse-mode question is with the CLI


#: P9, and the compact design's three modes (design/compact/README.md). Where a
#: finished draft goes when the user sends it.
#:
#: DICTATE pastes into whatever has focus — the original product. CONVERSE hands it to
#: the agent CLI and renders the reply in Flow, so the same voice loop becomes a
#: conversation instead of a keyboard. REFINE is the middle of the three: the draft
#: goes to the CLI too, but to be *shaped for where it is going* — the workspace is
#: the CLI's system role — and the shaped text comes back to be pasted, not to be
#: read. Everything before Send is deliberately identical in all three: the same
#: gate, the same decode, and the same correction grammar shaping the outgoing
#: words. That is the point — the thing being corrected is a prompt either way.
DICTATE = "dictate"
REFINE = "refine"
CONVERSE = "converse"


class Event(NamedTuple):
    kind: str  # partial | draft | state | note | error | reply | mode | drop
    #:                | conversation - the thread and the reply were cleared (item 64)
    #:                | disarm - capture has stopped and cannot restart itself, so the
    #:                  surface that owns "armed" has to stop claiming it
    #:                | kept - a note was filed, or the notes were wrapped to a file.
    #:                  Distinct from `note` because the compact surface's strip wants a
    #:                  word for this ("kept", the file's name) and the pill's bubble
    #:                  wants the whole sentence; one event, two renderings, rather than
    #:                  two sentences parsed apart by a surface.
    text: str


def plain(text: str) -> str:
    """Whatever this is, in characters a legacy console can print.

    Every reason that reaches a device note is either one of `audio.Mic.trouble`'s own
    phrases — ASCII by construction — or text written by PortAudio, by a driver, or by
    the machine's own device names. The second kind is not hypothetical on a computer
    that is not in English: `Mikrofon (Realtek(R) Audio)` is fine, a name with a typographic
    apostrophe in it is not. Notes are ASCII for the reason `__main__.say` gives, since
    a note is also a thing that gets printed and a cp437 console cannot encode what it
    cannot encode.

    Substitutes rather than strips, so a mangled character reads as one lost character
    instead of two words having silently run together.
    """
    return text.encode("ascii", "replace").decode("ascii")


class Activity(NamedTuple):
    """What Flow is doing right now, when the user is waiting on it.

    One value, read every frame, rather than an event: a wait has no edges to emit — it
    is a condition that holds for a while — and a UI that had to reconstruct "still
    working" from a start event and an end event would show a stale indicator the first
    time one of those events was missed.

    `waiting` marks the indeterminate ones. Those get the animated dots, because the
    honest thing to show for a wait of unknown length is motion, not a progress bar that
    has to invent a denominator.
    """

    label: str
    waiting: bool


@dataclass(frozen=True)
class Utterance:
    """One captured stretch of speech, and the identity its result carries back.

    Frozen and passed by value because the defect it exists to close is a *mutable slot*:
    `_last_audio` held whatever the most recent `_finalise` wrote, so a result arriving
    after the next utterance had been captured was paired with that one's sound. Those
    two are the same object exactly when decoding is instant, and decoding is the slowest
    thing in this app.

    `generation` is the capture epoch. A pause is a boundary — everything spoken before it
    belongs to a session the user deliberately stopped — so a result minted under an older
    generation is refused on arrival rather than folded into the new draft.
    """

    id: int
    audio: np.ndarray
    generation: int
    playback_epoch: object | None = None


@dataclass(frozen=True)
class Append:
    """The last dictation, plus enough identity to know it is still the last one.

    `revision` is the draft's revision immediately *after* this append landed, and it is
    the whole of DRAFT-02: "Was a command" used to ask only whether an append was
    remembered and whether the draft was non-empty, neither of which is *is this still
    the draft that append went into*. The chip stayed offered across further dictation,
    edits and sends, and pressing it withdrew an utterance from a draft it had never been
    part of.

    Nearly free, because every mutation of `Draft` already bumps the revision — a CLI
    rewrite takes ~7 s and something had to be able to tell whether the text it was
    computed from still existed.
    """

    text: str
    record: "Utterance | None"
    revision: int


@dataclass(frozen=True)
class Rescue:
    """A re-decode in flight, and what it was a re-decode *of*.

    Both rescue paths are ~1 s of decoding during which the draft can move — the user
    keeps talking, edits, or the auto-ask countdown fires — and both used to apply their
    result against whatever `self.draft.text` held at delivery. `payload` is what to fall
    back to: the withdrawn utterance for the user-pressed path, the instruction for the
    escalated one.
    """

    payload: str
    record: "Utterance | None"
    revision: int


class DecodeWorker:
    """One thread. Partials are latest-wins; finals are never dropped.

    Replacing the pending partial instead of queueing it is the whole point: if speech
    outruns the decoder, intermediate states are skipped rather than accumulating a
    backlog. Finals go through a FIFO because losing one would lose the user's words.
    """

    def __init__(self, asr: Transcriber, *, separate_partial_errors=False) -> None:
        self._asr = asr
        self._separate_partial_errors = separate_partial_errors
        self._cv = threading.Condition()
        self._partial: np.ndarray | list[np.ndarray] | None = None
        self._partial_utterance: Utterance | None = None
        #: (audio, utterance). The record rides with the work rather than being looked up
        #: when the result lands, which is the whole of CAP-01: a lookup at delivery time
        #: reads a slot that a later utterance may already have overwritten.
        self._desktop: deque[tuple[np.ndarray, Future[str]]] = deque()
        self._finals: deque[tuple[np.ndarray, Utterance | None]] = deque()
        #: (audio, hotwords, utterance) re-decodes of an utterance the router suspects was
        #: a mis-heard command. Queued like finals, because losing one means paying the
        #: CLI call this exists to avoid.
        self._rescues: deque[tuple[np.ndarray, str, Utterance | None]] = deque()
        #: (kind, text, seconds, confidence, utterance, decode). The duration and
        #: optional raw/fixed/word-score record ride with their own result.
        self._out: deque[tuple] = deque()
        #: Recent decode durations as (kind, seconds). Bounded, so this is safe to keep
        #: on in a long session; the soak test reads it to check latency does not drift.
        self.timings: deque[tuple[str, float]] = deque(maxlen=300)
        self._busy = False
        self._alive = True
        #: Set by `submit_final` while a partial is being decoded: that partial describes
        #: audio the final now covers, so it is finished for nobody. A transcriber that
        #: says it is `cancellable` is asked this between segments and stops; every
        #: other one runs to the end and the result is discarded on arrival instead of
        #: being shown after the final it was superseded by.
        self._partial_stale = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="decode")
        self._thread.start()

    @property
    def busy(self) -> bool:
        with self._cv:
            return (
                self._busy
                or self._partial is not None
                or bool(self._finals)
                or bool(self._desktop)
                or bool(self._rescues)
            )

    def swap(self, asr: Transcriber) -> bool:
        """Decode on `asr` from now on. False, and nothing changes, if work is queued or running.

        Under the same lock the submitters and the decode loop take, so "nothing is in
        flight" and "the transcriber changes" are one step: a decode can never start on the
        old transcriber after this returns, nor be handed one that has been unloaded.
        """
        with self._cv:
            if self._busy or self._partial is not None or self._finals or self._rescues or self._desktop:
                return False
            self._asr = asr
            return True

    def desktop_text(self, audio: np.ndarray) -> str:
        """Serialize CPU DeskDive speech with dictation, returning only to the caller."""
        result = Future()
        with self._cv:
            if not self._alive:
                raise RuntimeError("Decoder stopped")
            self._desktop.append((audio, result))
            self._cv.notify()
        return result.result(timeout=30)

    def submit_partial(
        self,
        audio: np.ndarray | list[np.ndarray],
        utterance: "Utterance | None" = None,
    ) -> None:
        with self._cv:
            self._partial = audio  # replaces any pending partial
            self._partial_utterance = utterance
            self._cv.notify()

    def cancel_partial(self) -> None:
        """Drop any queued partial and mark an in-flight partial stale."""
        with self._cv:
            self._partial = None
            self._partial_utterance = None
            self._partial_stale = True

    def submit_final(self, audio: np.ndarray, utterance: "Utterance | None" = None) -> None:
        """`utterance` is optional so the probes that submit bare audio still work.

        `selfdrive.py` and several tests call this with audio alone — deliberately, since
        it is the seam `Session._finalise` itself uses and that is what makes those checks
        exercise the real decoder, router and apply. They have no identity to mint, and a
        result carrying `None` simply routes without one, exactly as before.
        """
        with self._cv:
            self._finals.append((audio, utterance))
            self._partial = None  # a final supersedes a pending partial of the same audio
            self._partial_utterance = None
            self._partial_stale = True  # ...and the one being decoded right now
            self._cv.notify()

    def submit_rescue(self, audio: np.ndarray, hotwords: str,
                      utterance: "Utterance | None" = None) -> None:
        """Re-decode this audio with optional command hints. Result kind: "rescue"."""
        with self._cv:
            self._rescues.append((audio, hotwords, utterance))
            self._cv.notify()

    @property
    def results_waiting(self) -> bool:
        with self._cv:
            return bool(self._out)

    def results(self) -> list[tuple]:
        with self._cv:
            out = list(self._out)
            self._out.clear()
        return out

    def take_timings(self) -> list[tuple[str, float]]:
        """Return and clear recorded decode durations.

        Draining rather than letting a caller index into `timings`: it is a bounded
        deque, so once it saturates its length stops growing and an index-based
        "everything since last time" silently returns nothing forever. The soak test
        did exactly that and reported latency for the first third of a run as if it
        covered the whole thing.
        """
        with self._cv:
            out = list(self.timings)
            self.timings.clear()
        return out

    def close(self, timeout: float = JOIN_SEC) -> None:
        """Signal, then wait a bounded moment for the thread to actually leave.

        Signalling alone is a statement of intent: the thread may be inside a decode,
        which holds a model and a tier lock, and it went on running after `close()`
        returned. Joining makes "closed" mean the thread is gone — and the bound makes
        it safe to say so on the quit path, where a decode in flight can be seconds.
        Past the bound it is abandoned deliberately, which a daemon thread survives.
        """
        with self._cv:
            self._alive = False
            while self._desktop:
                self._desktop.popleft()[1].cancel()
            self._cv.notify()
        if self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def _run(self) -> None:
        while True:
            with self._cv:
                while (
                    self._alive
                    and self._partial is None
                    and not self._finals
                    and not self._desktop
                    and not self._rescues
                ):
                    self._cv.wait()
                if not self._alive:
                    return
                hotwords = ""
                utterance: Utterance | None = None
                if self._finals:
                    (audio, utterance), kind = self._finals.popleft(), "final"
                elif self._desktop:
                    audio, result = self._desktop.popleft()
                    kind = "desktop"
                elif self._rescues:
                    (audio, hotwords, utterance), kind = self._rescues.popleft(), "rescue"
                else:
                    audio, utterance, kind = self._partial, self._partial_utterance, "partial"
                    self._partial = None
                    self._partial_utterance = None
                    self._partial_stale = False
                self._busy = True
            if kind == "desktop":
                try:
                    result.set_result(self._asr.desktop_text(audio))
                except Exception as exc:
                    result.set_exception(exc)
                finally:
                    with self._cv:
                        self._busy = False
                continue
            started = time.perf_counter()
            try:
                if isinstance(audio, list):
                    audio = np.concatenate(audio)
                # `hotwords` is passed only when there is a bias to apply, so a
                # Transcriber that predates this (every fake in the tests) still works.
                # `cancelled` the same way: only to a transcriber that says it takes it.
                extra = {"hotwords": hotwords} if hotwords else {}
                if kind == "partial" and getattr(self._asr, "cancellable", False):
                    extra["cancelled"] = lambda: self._partial_stale
                text = self._asr.text(audio, final=(kind != "partial"), **extra)
            except Exception as exc:  # a decode failure must not kill the thread
                text = f"{type(exc).__name__}: {exc}"
                kind = "partial_error" if self._separate_partial_errors and kind == "partial" else "error"
            elapsed = time.perf_counter() - started
            # Drained here, beside the text it belongs to, and unconditionally —
            # including when a partial is discarded as stale, so confidence/metadata
            # cannot leak into the following decode.
            take = getattr(self._asr, "take_confidence", None)
            confidence = take() if callable(take) else None
            take_decode = getattr(self._asr, "take_decode", None)
            decode = take_decode() if callable(take_decode) else None
            if kind == "partial":
                with self._cv:
                    stale = self._partial_stale
                if stale:
                    # Superseded while it ran. Not a result: showing it would put a
                    # dim line on screen *after* the final it was a preview of.
                    with self._cv:
                        self._busy = False
                    continue
            with self._cv:
                self._busy = False
                self.timings.append((kind, elapsed))
                self._out.append((kind, text, elapsed, confidence, utterance, decode))


#: What a Type paste may start with and still sit straight against the paste before it:
#: punctuation that belongs to the word in front, as `edits.shape` attaches it, and the
#: closing brackets. `Draft.append` and `Session.join_paste` add no space before these.
_JOINS_LEFT = tuple(",.;:!?)]}%…")


@dataclass
class Draft:
    """The held text plus an undo stack.

    Undo is what makes the router's heuristic acceptable: a mis-routed utterance costs
    one undo, not lost words.
    """

    text: str = ""
    #: Bumped on every change. A CLI rewrite costs ~7 s with the microphone open, so
    #: by the time one comes back the text it was computed from may no longer exist;
    #: this is how the caller can tell without keeping a copy of it.
    revision: int = 0
    _history: list[tuple[str, bool]] = field(default_factory=list)
    from_speech: bool = False
    _on_clear: object = field(default=None, init=False, repr=False, compare=False)
    MAX_HISTORY = 30
    #: R8: 30 snapshots of a very long draft is the one place undo can quietly become
    #: megabytes, so the history is bounded by total characters as well as by count.
    MAX_HISTORY_CHARS = 200_000

    def _remember(self) -> None:
        # Every mutation but `undo` snapshots first, so this is also the one place
        # that knows the text is about to change. `undo` bumps the revision itself.
        if not self.text:
            self.held_since = time.monotonic()
        self._history.append((self.text, self.from_speech))
        self.from_speech = False
        self.revision += 1
        while len(self._history) > self.MAX_HISTORY or (
            len(self._history) > 1
            and sum(len(text) for text, _ in self._history) > self.MAX_HISTORY_CHARS
        ):
            self._history.pop(0)

    def append(self, more: str) -> None:
        more = shape(more.strip())
        if not more:
            return
        self._remember()
        if (not self.text or self.text.endswith(("\n", " "))
                or more.startswith(("\n", " "))
                or more.startswith(_JOINS_LEFT)):
            # The shaped text can *start* with the shape — a newline or an
            # indent — and a join space in front of it would be the one thing
            # "press enter" was said to avoid.
            self.text = f"{self.text}{more}"
        else:
            self.text = f"{self.text} {more}"

    def append_speech(self, utterance: str) -> None:
        spoken = not self.text or self.from_speech
        self.append(utterance)
        self.from_speech = spoken and bool(self.text)

    def set(self, value: str) -> None:
        self._remember()
        self.text = value

    def undo(self) -> bool:
        if not self._history:
            return False
        self.text, self.from_speech = self._history.pop()
        self.revision += 1
        return True

    def clear(self) -> str:
        out = self.text
        self._remember()
        self.text = ""
        if callable(self._on_clear):
            self._on_clear()
        return out


# -- correcting a Type paste ------------------------------------------------------
#
# Type pastes on the release and clears the draft, so a correction said in the next hold
# used to find nothing to act on and was pasted as words — "scratch that" typed into
# somebody's message. Now the words a Type paste put in a window stay changeable while
# Flow can know they are still exactly where it put them: the same window in front,
# nothing typed and nothing clicked since, for a minute (decisions.md 2026-09-23,
# "Correcting a Type paste"). A change is made the only way Flow can make one in another
# program — its own characters taken back with Backspace, the corrected ones pasted in
# their place, in one burst — and the surfaces are the ones that watch the keyboard and
# the mouse. This is the routing half: which words, and what they become.

#: How long a Type paste stays changeable. Nothing typed or clicked is the real guard;
#: this is the backstop for what no guard sees — a program changing its own text.
CORRECT_WINDOW_SEC = 60.0

#: The most one changeable paste may be. Claude Code turns a paste of more than 800
#: characters or more than two lines into a "[Pasted text]" placeholder, and a count of
#: Backspaces cannot see into a placeholder — so a paste past either is never changed,
#: and neither is one a change would push past them. `inject.TAKE_BACK_MAX` is the same
#: number on the side that sends the keys.
CORRECT_MAX_CHARS = 800
CORRECT_MAX_BREAKS = 1

#: How many pastes into one window "scratch that" can walk back through, newest first.
CORRECT_STACK = 4

#: What the paste before may end with and take the next one straight after it: an
#: opening bracket, a hyphen ("well-" then "known"), a slash ("src/" then "flow").
_JOINS_RIGHT = tuple("([{-/")


@dataclass
class Pasted:
    """One Type paste, as its words now stand in the window."""

    text: str
    #: What `text` was before each change made to it, oldest first — its undo stack.
    before: list[str] = field(default_factory=list)
    #: The History entry it was kept as, or "" when nothing is kept.
    entry: str = ""
    #: The words as said, once the agent CLI has rewritten this paste (`_restyle_paste`).
    #: A second "make it a message" is written from these and not from the first
    #: rewrite, so asking twice does not compound two models' choices.
    heard: str = ""
    #: The style a Refine landing was written in, so the piece it starts keeps that
    #: style as it grows (decisions.md 2026-11-24). "" for dictation.
    kind: str = ""


@dataclass
class PasteRun:
    """The changeable Type pastes in one window, oldest first; the last is at the caret."""

    window: int
    at: float
    pastes: list[Pasted] = field(default_factory=list)

    @property
    def top(self) -> Pasted:
        return self.pastes[-1]


@dataclass
class PasteFix:
    """A change the session has decided on and a surface has yet to make.

    `remove` is the tail of the newest paste to take back, and `insert` what goes in its
    place; `after` is that paste's whole text once it is made — "" when the paste is
    taken back whole, which is `kind` "back". `kind` "undo" takes back the last change,
    "change" makes a new one. `pair` is the confusion pair it teaches, if any.
    """

    run: PasteRun
    kind: str
    remove: str
    insert: str
    after: str
    note: str
    pair: tuple[str, str] | None = None
    #: Set when `after` is the agent CLI's rewrite of the paste: the words as said,
    #: which the paste keeps (`Pasted.heard`).
    heard: str = ""


def _quoted(text: str, limit: int = 40) -> str:
    """The front of a paste, for a note that has to say which one."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


#: How much of a Refine landing a later hold may replace as one piece (decisions.md
#: 2026-11-24). Larger than `CORRECT_MAX_CHARS`: those limits keep "scratch that" safe
#: on *typed-looking* dictation, and a piece is a whole email or prompt that was pasted,
#: so no editor reformatted it on the way in. Terminals keep the strict limits - Enter
#: and line handling there are the shell's, and a miscount sends a line.
PIECE_MAX_CHARS = 6000
PIECE_MAX_BREAKS = 80


#: What ends a piece out loud, as the whole of a Refine hold (decisions.md 2026-11-24).
_DONE = re.compile(r"^\s*(?:(?:okay|ok|right|and)[, ]+)?(?:done|that'?s done|i'?m done|"
                   r"finished|that'?s it|new one|new piece)[.!]?\s*$", re.I)


def piece_unfit(text: str, app: str = "") -> str:
    """Why a Refine landing cannot be replaced as a piece, or "" when it can. In a
    terminal it is `paste_unfit`'s answer."""
    if kinds.is_terminal(app):
        return paste_unfit(text)
    if not text.strip():
        return "it was only a line break"
    if len(text) > PIECE_MAX_CHARS:
        return "it was too long to change"
    if text.count("\n") > PIECE_MAX_BREAKS:
        return "it had too many lines to change"
    if text.endswith(("\n", "\r")) or "\r" in text:
        return "it ended in a line break"
    if takeback.backspaces(text) is None:
        return "it has characters that cannot be taken back"
    return ""


def paste_unfit(text: str) -> str:
    """Why a paste of `text` cannot be changed by voice afterwards, or "" when it can —
    see `CORRECT_MAX_CHARS`. A trailing line break is out too: a terminal strips it
    before the paste, so the words in the window would not be the words Flow counted."""
    if not text.strip():
        return "it was only a line break"
    if len(text) > CORRECT_MAX_CHARS:
        return "it was too long to change"
    if text.count("\n") > CORRECT_MAX_BREAKS:
        return "it had more than one line break"
    if text.endswith(("\n", "\r")) or "\r" in text:
        return "it ended in a line break"
    if takeback.backspaces(text) is None:
        return "it has characters that cannot be taken back"
    return ""


def paste_fits(text: str) -> bool:
    return not paste_unfit(text)



def _landing_reason(problem: str) -> str:
    """A refused or warned handover's note as a trace category, never its text.

    The notes are `inject`'s and the surfaces' own sentences; matched on the phrases
    they are built from so a new note reads as "other" rather than leaking."""
    low = (problem or "").lower()
    for needle, category in (("no focused editable", "not_editable"),
                             ("secure keyboard entry", "secure_input"),
                             ("window is not in front", "window_changed"),
                             ("target window changed", "window_changed"),
                             ("you moved", "moved"), ("flow had the focus", "flow_focus"),
                             ("would not switch", "no_switch"), ("closed", "closed"),
                             ("stale", "stale"), ("clipboard", "clipboard"),
                             ("terminal", "terminal")):
        if needle in low:
            return category
    return "other"

#: How often a busy session is looked at again while a question waits for it.
BUSY_POLL_SEC = 2.0
#: What Flow still does itself while the live voice is on: its commands about the
#: answer on screen. Everything else said is the voice's to answer.
LIVE_COMMANDS = frozenset({"recall", "take", "note", "wrap", "handoff"})
#: How much of an answer the live voice is given to say: enough to summarise it.
LIVE_RESULT_CHARS = 4000
#: How long the live voice stays connected after you leave Ask. Connecting takes
#: 6.4-6.9 s, most of it on codex's side, so moving between dictating and asking would
#: otherwise pay it every time; idle, it hears only silence.
LIVE_LINGER_SEC = 120.0

#: Talking freely with the live voice (a tap of the Ask keys) ends itself after this
#: long with nothing said either way - hands-free's own two minutes, for the same reason:
#: an open microphone nobody is using should not stay open.
FREE_TALK_IDLE_SEC = 120.0

#: While the Ask keys are held, a pause reaches the live voice cut to this long. The
#: voice ends a turn on a pause it hears, so a breath in the middle of a held question
#: sent the first half to the agent on its own (the owner, 2026-12-05: "it answered the
#: latest part of my message but missed the first part"). Holding is how you say you
#: have not finished; a pause the gate hears as quiet tells the voice nothing more.
HOLD_PAUSE_SEC = 0.3


class _AnyOf:
    """Set when any of its events is: what `refine` and `acp` poll as one cancel."""

    def __init__(self, *events: threading.Event) -> None:
        self.events = events

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)


class Session:
    _background_mic = False
    _mic_open_until = 0.0
    _mic_started = False
    _mic_lingering = False
    _clis_refreshing = False
    _closed = False
    _answer_playback = None

    def __init__(
        self,
        asr: Transcriber | None = None,
        device: int | None = None,
        refine_cwd: str | None = None,
        mic: Mic | None = None,
        speaker: object | None = None,
        profile: object | None = None,
        diag: Diag | None = None,
        cli: object | None = None,
        cli_timeout: float = REFINE_TIMEOUT_SEC,
        lite: bool = False,
        history: object | None = None,
        background_mic: bool = False,
        linger_mic: bool = sys.platform != "darwin",
    ) -> None:
        if asr is None:
            from .parakeet import default_transcriber

            asr = default_transcriber()
        self.asr = asr
        #: Lite (product.md): the draft is copied rather than pasted. Nothing in the
        #: state machine changes — routing, the draft, the thread and every refusal are
        #: the same brain — so this is read in exactly one place, the note that would
        #: otherwise name a focused window Lite cannot see.
        self.lite = lite
        #: Whether Send puts the words in the other window or on the clipboard. Set by
        #: `__main__` from whether it imported an injector, because `lite` stopped being
        #: the same question the day a Mac got a paste path: it is Lite there — no global
        #: hotkeys, no window handles — and it pastes.
        self.pastes = not lite
        self.mic = mic or Mic(device=device)
        self._background_mic = background_mic
        self._linger_mic = linger_mic
        self._mic_open_until = 0.0
        self.gate = SpeechGate()
        self.worker = DecodeWorker(self.asr)
        # Home switches between qualified builds using the same lexicon.
        self.engine_factory = None
        self._engines: dict[str, Transcriber] = {}
        self._switching_engine = False
        #: A switch waiting for idle, as (engine, variant) - see `set_engine`.
        self._pending_engine: tuple[str, str | None] | None = None
        #: What is loading now, as (engine, variant); and how the last switch ended.
        self._switching_to: tuple[str, str] | None = None
        self._engine_result: dict | None = None
        self.draft = Draft()
        self.draft._on_clear = self._invalidate_rescue
        #: P6: what has already been sent. Send appends here instead of erasing, so a
        #: follow-up has something to follow.
        self.thread = Thread()
        #: The last `RECENT_MAX` things that happened to words, newest last: what was
        #: dictated, what was asked, what came back. A separate store from `thread`
        #: rather than a view of it, and the difference is the point — `thread` is what
        #: the *CLI* is told, trimmed to a character budget for that purpose and cleared
        #: by a workspace switch or a new conversation. This is what the *user* did, and
        #: it survives both, because "what did I say ten minutes ago" is a question
        #: about the session rather than about the current conversation.
        self._recent: deque[tuple[str, str]] = deque(maxlen=RECENT_MAX)
        #: P9: what the speaker stopped to keep. A third store rather than a view of the
        #: other two, and for the reason that separates all three: `thread` is what the
        #: CLI is told, `_recent` is what happened, and this is what was *chosen* — the
        #: only one of them entered by a deliberate act, which is what makes it the only
        #: one that may reach a file (`flow/notes.py`).
        self.notes = Notes()
        #: The fourth store, and the only one that reaches a file on its own: what was
        #: handed over, set aside and asked, kept on disk **only** when somebody chose to
        #: keep it (`flow/history.py`, decisions.md 2026-09-23, "History"). Off unless
        #: the caller passes one, for `diag`'s reason — the suite builds sessions in
        #: their hundreds, and none of them may write into a real person's history.
        self.history = history if history is not None else NullHistory()
        #: Which conversation an Ask belongs to. A new one starts wherever the thread
        #: is cleared as a topic switch — `new_conversation` and a workspace switch —
        #: so the Conversations page and the CLI agree about where one ends.
        self.conversation = new_id()
        #: The conversation on screen, as entries (`history.make_entry`), in memory
        #: whether or not history is kept: Flow Home draws it from here, and a person
        #: who chose "off" can still read what they asked a minute ago.
        self.exchanges: list[dict] = []
        #: The last thing a Send handed over, and when — what Paste last pastes. In
        #: memory, like Recent; `history.newest` stands in for it after a restart.
        self._handed: tuple[str, float] | None = None
        self._kept_run = None
        #: The Type pastes a spoken correction can still change, and the correction a
        #: surface has yet to make (decisions.md 2026-09-23, "Correcting a Type paste").
        #: `_paste_ended` is why the last run stopped being changeable, for the note a
        #: "scratch that" gets when there is nothing left to take back.
        self._paste_run: PasteRun | None = None
        self._paste_fix: PasteFix | None = None
        #: A rewrite of the newest Type paste that is out with the agent CLI: the run it
        #: belongs to, the paste itself and its text when asked. All three are checked
        #: when the answer lands, because six seconds is long enough for another paste,
        #: a keystroke or a click, and each of those makes "the text to replace" a
        #: different text. See `_restyle_paste`.
        self._restyle: tuple | None = None
        self._paste_ended = "nothing has been pasted yet"
        #: The last refine result and the words it was made from, so a Send of that
        #: result is kept as refined rather than as dictation somebody else wrote.
        self._refined: dict | None = None
        self._refine_failed = False
        self._last_decode: dict | None = None
        self._rejected_decode: dict | None = None
        self.egress: deque[dict] = deque(maxlen=500)
        #: The words the refine in flight was asked to shape.
        self._refine_before = ""
        #: Whether the rewrite in flight is a whole-text one (a kind) or an instruction.
        self._refine_polish = False
        #: Whether the ask in flight came from Flow Home's composer. A typed question is
        #: answered on the page it was typed on without raising the pill's panel.
        #: The same read-aloud preference applies to every Ask reply.
        self._ask_typed = False
        #: Where the last wrap-up was written, or "" when it stopped at the screen — so
        #: Flow Home can name the file it just made.
        self.wrapped_to = ""
        #: The question the answer on screen came from, so keeping "that exchange" keeps
        #: both halves of it. `_recent` holds the same string, but reading it back out
        #: would mean trusting a search through a mixed-role deque to find the right one;
        #: this is the fact itself, set where the question is known.
        self._last_question = ""
        #: True when the current draft was opened as a follow-up, which is what lets a
        #: CLI rewrite see the thread tail without every ordinary correction paying for
        #: the extra context.
        self.following_up = False
        self.state = State.IDLE
        self._utter: list[np.ndarray] = []
        self._utter_playback = None
        self._block_epoch = None
        self._eligible_blocks = 0
        self._playback_revision = -1
        self._playback_ids: tuple[int, ...] = ()
        self._playback_handoff = None
        self._edit_from_speech = False
        #: The audio of the utterance being decoded, kept until routing is done so a
        #: suspected mis-heard command can be re-decoded without asking the user to
        #: say it again.
        self._last_audio: np.ndarray | None = None
        #: Monotonic, so two utterances are never the same one however alike they sound.
        self._utterance_id = 0
        #: The capture epoch. `pause()` bumps it, and a result minted under an older one
        #: is refused: everything spoken before a deliberate pause belongs to a session
        #: the user stopped.
        self._capture_generation = 0
        #: The bounded decode tail also supplies opt-in playback by exact utterance
        #: ID. Never keep extra references for a draft. Bounded because R8 says a long
        #: session costs what a short one costs, and because a list of every utterance
        #: with its audio is a recording of the room.
        self._sent: deque[Utterance] = deque(maxlen=8)
        #: What the router was about to send to the CLI when it asked for a rescue.
        self._pending_rescue: str | None = None
        #: The last utterance that was appended as dictation, with its audio, so
        #: "that was a command" can re-read it instead of asking the user to repeat.
        self._last_append: Append | None = None
        #: Set while a post-hoc rescue is in flight, so its re-decode is routed back
        #: here rather than to the escalation path.
        self._post_hoc: str | None = None
        self._decoded_sec = 0.0
        self._events: deque[Event] = deque()
        #: Work another thread handed this session to do on its own thread — Flow Home's
        #: requests, which arrive on the HTTP server's threads. Drained at the top of
        #: `pump_results`, which both surfaces call on every frame whether or not the
        #: microphone is armed; see `post`.
        self._posted: queue.SimpleQueue = queue.SimpleQueue()
        #: What has borrowed the microphone, in words for the pill — "tuning Flow to your
        #: voice" — or "" when nothing has. See `lend_mic`.
        self._mic_on_loan = ""
        self._refine_cwd = refine_cwd
        #: A pinned agent CLI, or None to walk the preference order with fallback.
        #: Pinning is a decision and is never second-guessed; None is a preference.
        self._cli = cli
        self._cli_timeout = cli_timeout
        #: (when, what) — the last `refine.available()` answer, see `_available`.
        self._clis_cache: tuple[float, list | None] = (0.0, None)
        self._clis_lookup = None
        self._clis_refreshing = False
        #: (op, draft revision, result) — see `_next_op`.
        self._refine_result: (
            tuple[int, int, tuple[str | None, str], tuple[str, ...]] | None
        ) = None
        self._refine_lock = threading.Lock()
        #: Identity for CLI calls, and the id of whichever one is in flight. `state`
        #: cannot carry this: routing keeps running while a call is out and used to
        #: overwrite REFINING with DRAFT, after which everything that read the state
        #: believed no CLI work was happening.
        self._op = 0
        self._refine_op: int | None = None
        #: Whether the refine in flight delivers its result as a `reply` (refine
        #: as a mode — the draft was already committed by send()) rather than as
        #: a rewrite applied back to the draft (refine as an action on one).
        self._refine_reply = False
        self._writing_complete = None
        self._ask_op: int | None = None
        #: P9 profiles: whether the ask in flight requested a piece of work. Decided
        #: when the question leaves (edits.is_artifact_request) and read when the
        #: answer lands, to choose what the speaker says about it.
        self._ask_artifact = False
        #: Set once, by `close()`. Every CLI call watches it, so quitting does not
        #: wait out a rewrite nobody will read. Deliberately not touched by `pause()`:
        #: disarming is a way of saying "stop capturing", and an answer to a question
        #: already asked does not depend on still listening.
        self._cancel = threading.Event()
        #: P9: dictate (paste into the focused window) or converse (ask the CLI).
        self.mode = DICTATE
        #: Spoken replies. None means the engine was unavailable or refused.
        self.speaker = speaker
        #: Runtime mute, separate from `speaker` being absent — one is a capability,
        #: the other is a preference, and the UI has to be able to change the second.
        self.muted = False
        #: How many microphone blocks were discarded because Flow was talking. Counted
        #: rather than logged: it is the one number that says whether the half-duplex
        #: guard is doing anything, and a per-block note would drown the bubble.
        self.echo_blocks = 0
        #: Auto-ask is gone (decisions.md 2026-11-24): it only ever ran while
        #: hands-free, and hands-free only dictates now. Held False rather than deleted
        #: so the retired Classic surface, which still reads it, keeps its shape until
        #: it goes.
        self.auto_ask = False
        # The user's own styles become styles everywhere `kinds` is asked (2026-11-24).
        kinds.register(getattr(profile, "styles", None) if profile is not None else None)
        #: Answers are read aloud only when the profile says so (decisions.md
        #: 2026-11-24): `read_answers` is off unless somebody turned it on.
        self.muted = not bool(getattr(profile, "read_answers", False))
        #: Which model to ask the agent CLI for, and how hard to make it think. Taken
        #: from the profile so a choice made once survives a restart, and defaulted to
        #: the CLI's own model and the cheapest effort — see `refine.EFFORT_DEFAULT`.
        self.cli_model: str = str(getattr(profile, "cli_model", "") or "")
        self.cli_effort: str = str(getattr(profile, "cli_effort", "")
                                   or EFFORT_DEFAULT)
        #: Reach agent CLIs over ACP, warm (`flow.acp`), for Refine and Ask. From the
        #: profile, off by default (decisions.md 2026-12-04 says why); off without one,
        #: so a session built in a test starts no agent.
        prefs = agents.clean(getattr(profile, "agents", {}))
        if prefs:
            self._cli = cli or named(prefs.get("selected", "auto"))
            agent = getattr(self._cli, "name", "auto")
            self.cli_model = prefs.get("models", {}).get(agent, "")
            self.cli_effort = prefs.get("efforts", {}).get(agent, EFFORT_DEFAULT)
        self.use_acp: bool = getattr(profile, "acp", False) is True
        #: "go do it": tasks handed to agents working in the background (`flow.jobs`).
        #: Always over ACP whatever `use_acp` says - a job is a session that plans,
        #: waits for you, and goes on, which a one-shot CLI call cannot do.
        self.jobs = jobs.Jobs(lambda job: self.post(lambda: self._job_changed(job)))
        #: The agent that gave the answer on screen: who a hand-off goes to.
        self._reply_agent = ""
        #: The live voice (`flow.live`): codex's realtime voice talks in Ask and the
        #: agent does the work. From the profile, off by default - it sends what you
        #: say to OpenAI as audio, which Flow's own voice never does.
        self.live_voice: bool = getattr(profile, "live_voice", False) is True
        self.live: live.Live | None = None
        #: When a voice kept connected after leaving Ask hangs up (`LIVE_LINGER_SEC`).
        self._live_until: float | None = None
        #: The voice is retelling an agent's answer: the card keeps the agent's own
        #: words, until you say something new.
        self._live_retelling = False
        self._live_heard = ""
        #: The push-to-talk keys are down: the voice hears you even while it talks.
        self._holding = False
        #: Talking freely: a tap of the Ask keys left the microphone open for the live
        #: voice, so it hears you whenever it is not talking (`toggle_free_talk`).
        self.free_talk = False
        #: When something was last said, either way, while talking freely.
        self._free_heard_at = 0.0
        #: Samples of pause the live voice has heard in a row during this hold.
        self._hold_pause = 0
        #: The question out was handed over by the live voice, so its answer goes back
        #: to the voice to say rather than to Flow's own.
        self._voice_conversation = None
        self._ask_live = False
        #: What the voice handed over, said back to it with the answer.
        self._ask_live_task = ""
        #: The busy session a question is waiting for (`_open_session`), or None. The
        #: card offers what else to do meanwhile; `choose_busy` is the answer.
        self.waiting_on: sessions.Open | None = None
        self._busy_choice = ""
        self._busy_pick = threading.Event()
        #: The question in flight's own stop (`_start_ask`); a set Event when none is.
        self._ask_stop = threading.Event()
        self._ask_stop.set()
        #: When the draft last stopped changing. None means nothing is pending.
        self._settled_at: float | None = None
        #: P8. What Flow has measured and learned about this person, on this machine.
        #: None disables learning entirely — the tests and the benchmarks pass None so
        #: a harness run never writes to the user's real profile.
        self.profile = profile
        self._trusted_workspaces: set[str] = set()
        #: The executable in front, as `inject.Target.process` spells it, or "".
        #:
        #: Written by the pill rather than read here, and that is the split that keeps
        #: `OpenProcess` off a 30 fps path: `Pill._track_target` already asks who has the
        #: foreground every frame, so it is the one place that knows when the answer
        #: *changed* and a name only has to be resolved then. Lite leaves it empty — it
        #: has no target-window awareness at all (product.md) — which reads here as an
        #: app with nothing configured, and that is the correct behaviour rather than a
        #: gap: a rewrite with no per-app note is what every launch did until now.
        self.target_app = ""
        #: That window's title, for one question only: which site a browser tab is
        #: showing (`flow/kinds.py`). A browser is one process for mail, chat and an AI
        #: tab alike, and the title is where the site puts its own name.
        #:
        #: With a pill attached this stays empty: `kind_here` asks the pill
        #: (`title_probe`), uses the answer and lets it go. It is a field only so a
        #: harness with no pill can say what the window is called. **Read by
        #: `kind_here` and by nothing else, and never kept**: a title is not in the
        #: trace (`diag.NEVER` refuses `title` and `window` by name), not in history,
        #: which records the process alone, and not in anything sent to a CLI - the
        #: brief a kind selects is a constant in `refine.py`, and the title only chose it.
        self.target_title = ""
        #: How `target_title` is brought up to date: a callable the pill supplies
        #: (`Pill._front_title`), asked at the moment a kind is needed. A title moves
        #: when a tab is switched, with no change of window for the per-frame tracker to
        #: see, so a value stored on the edge would name the tab that was open when the
        #: browser was last clicked. None on Lite and in a harness, where `target_title`
        #: is simply whatever it was set to.
        self.title_probe = None
        #: The window a screenshot would picture (`want_screen`): a callable the pill
        #: supplies, `title_probe`'s shape, answering the handle of the last window in
        #: front that was not Flow's own. None on Lite and in a harness, which have no
        #: window to picture.
        self.window_probe = None
        #: The screenshot armed for the next question, or None (decisions.md
        #: 2026-12-04). Taken when the user clicks the eye (or holds Ask, with the
        #: setting on "always"), sent with the next Ask from the pill or the page, and
        #: deleted once that answer is back. Never more than one, never kept.
        self.desktop_eye = None  # attached by the Mac surface, never by headless sessions
        self.screen_shot = None
        #: Bumped by every arm and drop, so a capture that finishes after the user has
        #: changed their mind is thrown away rather than armed.
        self._screen_gen = 0
        self._screen_taking = False
        #: When Ask may carry a picture (`profile.SCREEN_MODES`): the eye, every hold,
        #: or never.
        self.screen_mode: str = str(getattr(profile, "screen", "") or SCREEN_DEFAULT)
        if self.screen_mode not in SCREEN_MODES:
            self.screen_mode = SCREEN_DEFAULT
        #: A question released while its picture was still being taken, as
        #: `_start_ask`'s arguments: sent the moment the picture lands, or without it
        #: after `SCREEN_WAIT_SEC`. None almost always.
        self._ask_held = None
        #: The app the answer on screen was given looking at, or "": what the Ask
        #: panel's eye says once the question has gone ("saw Code").
        self.screen_seen = ""
        #: The kind of writing the Refine in flight is producing, or the last one did
        #: (`flow/kinds.py`). Public and read-only for a surface, `provider`'s bargain:
        #: the panel's tag over a result has to say what the result *is*, and that is
        #: decided here, at the moment the words leave.
        self.dictate_style = "clean"
        self.refine_kind = kinds.PROMPT
        #: Whether the surface in front shows what a second Refine hold adds to, so
        #: that hold may *say more* (`_extending_refine`). True for the compact pill,
        #: whose panel keeps the result up and whose heard block shows everything the
        #: CLI was given. The shipped surface sets it False: it has no such block, and
        #: there a second Refine that quietly carried the first one's words would be a
        #: rewrite of text nobody can see. Each pill sets it when it is built, because a
        #: design switch rebuilds the pill around the same session.
        self.refine_says_more = True
        #: True on a surface where a Refine goes straight into the window it was said
        #: in (the compact pill since 2026-11-22, `CompactPill._land`). What lands is
        #: then Flow's own paste in a window it can watch, exactly as a Type paste is,
        #: so the next hold can change it: "scratch that", "make it shorter", "make it
        #: an email". False everywhere a result waits on a panel or in a draft - there
        #: the same sentences already mean something else, and nothing was pasted that
        #: Flow could count its way back over.
        self.refine_lands = False
        #: Whether a Refine result that arrived as a reply is on the surface, unsent -
        #: the one thing a second hold can say more about.
        #:
        #: **Its own flag, and the review of 2026-11-22 is why.** The first cut inferred
        #: this from `following_up and _refined is not None`, and both of those mean
        #: other things: "follow up" and "bring back my last prompt" arm `following_up`,
        #: and a rewrite applied to a draft sets `_refined` too. Run on the real session,
        #: a recalled prompt after a failed second hold was sent with an earlier
        #: dictation in front of it. Armed in exactly one place (`_pump_refine`, when a
        #: result is delivered as a reply) and cleared by everything that takes the
        #: result away: a new rewrite starting, the text being handed over, the surface
        #: closing its panel (`end_refine`), a change of mode, a new conversation.
        self._refine_open = False
        #: Which agent CLIs did not answer lately (`refine.Health`). One record for the
        #: session, handed to every unpinned call, so a CLI that fails is paid for once
        #: and then tried last - and `_provider` reads the same record, so the CLI the
        #: pill names is the one that will actually be asked.
        self.cli_health = Health()
        #: The CLIs already said to be down, so each is announced once and not on every
        #: call it goes on being skipped for.
        self._told_down: set[str] = set()
        #: A content-free shadow of the event stream (see flow/diag.py). Off unless
        #: the caller passes one, for the same reason `profile=None` disables learning:
        #: the tests build sessions in their hundreds, and a default that wrote to
        #: `~/.flow/diag.jsonl` would fill the real user's trace with runs that were
        #: never theirs. Caught exactly that way — the first run of this file left 1513
        #: records from the unit suite in a real profile directory.
        self.diag = diag if diag is not None else NullDiag()
        self._ask_result: (
            tuple[int, tuple[str | None, str], tuple[str, ...]] | None
        ) = None
        self._ask_lock = threading.Lock()
        #: The last answer, kept so the UI can re-render it and so a follow-up has
        #: something to refer to.
        self.reply = ""
        #: Explicit override for the next utterance's routing, set by the UI chips.
        #: The heuristic in edits.py is the default; this is the escape hatch for when
        #: it guesses wrong, per the "heuristic + explicit override" design in §4.
        self._force_next: str | None = None  # "append" | "edit" | None
        self._force_next_at = 0.0
        #: True while the draft is open in the bubble's keyboard editor. Three things
        #: read it: the microphone is suspended, the auto-ask countdown is held, and
        #: the indicator says which of the two deafnesses this is.
        self.editing = False
        #: The draft revision the editor opened on, so a commit can say whether
        #: anything landed behind it while the user typed.
        self._edit_revision = 0
        #: The text the editor opened on, which is what a hand repair is a repair *of*.
        #: Deliberately not `draft.text` at commit time: if an utterance landed behind
        #: the box while somebody typed, the live draft is not the text they were
        #: correcting, and diffing against it would read their untouched sentences as
        #: deletions and the arrived words as a rewrite. The baseline has to be what was
        #: on screen under their cursor.
        self._edit_opened = ""
        self._edit_panel_only = False
        self._last_activity = time.perf_counter()
        self._mic_started = False
        #: What the microphone is doing wrong, while it is doing something wrong. "" the
        #: rest of the time, which is also what says whether an incident is open — one
        #: fact, so a half-recovered state cannot exist.
        self._mic_trouble = ""
        #: Reopen attempts spent on the incident that is open.
        self._mic_tries = 0
        #: When the next attempt may run (`perf_counter`). Zero means "this frame".
        self._mic_next_try = 0.0
        #: Seconds of speech the loss cut short, waiting to be said once — see
        #: `_cut_clause`, and `_pump_device` for why it rides on the note that *ends* the
        #: incident rather than on the one that opens it.
        self._mic_cut = 0.0
        #: What the stream was called before the loss, so a reopen can say when it landed
        #: on something else. Taken from `Mic.opened_name`, which reopening overwrites.
        self._mic_was = ""
        #: PortAudio's own overflow count, as last seen. Its growth is audio the driver
        #: threw away upstream of the queue — a different loss from `_last_mic_dropped`
        #: below, and one nothing used to read at all.
        self._last_mic_overflows = getattr(self.mic, "overflows", 0)
        #: Blocks the microphone queue threw away, as observed by this session. The
        #: mic's own counter is the source; this one survives a device that brings a
        #: fresh counter with it, and is the number the diagnostics trace wants.
        self.mic_dropped = 0
        self._last_mic_dropped = getattr(self.mic, "dropped", 0)
        #: What registered this launch, assigned by `main()` after `Hotkeys.start()` —
        #: which is after this object exists, hence an attribute rather than an argument.
        #: Read only to say what still works when voice stops working (`_say_exits`).
        self.hotkeys = None
        #: Whether the voice-down note has already been said for the draft currently on
        #: screen. Cleared the moment there is nothing left to rescue, so one incident
        #: produces one note and the next incident produces the next.
        self._said_exits = False
        #: Whether this session has already said that the profile will not save. Once,
        #: like `_noted_device`: the dictation counters try to write on every utterance,
        #: and a disk that refuses one refuses all of them - a bubble every few seconds
        #: would bury the draft the user is trying to read under a fact they were told.
        self._said_no_save = False
        #: The device a mismatch has already been reported for, so a mic that keeps
        #: being reopened does not say the same thing every five seconds.
        self._noted_device: str | None = None
        #: When each CLI call in flight began. One of each kind runs at a time, so each
        #: gets its own slot; read by `waited` and the trace.
        self._refine_started = 0.0
        self._ask_started = 0.0
        #: Guards the three facts `start()` and `close()` disagree about — whether this
        #: session is still open, and which preload it owns. Held only around those
        #: decisions, never across a join, so closing cannot deadlock against an arm.
        self._lifecycle = threading.Lock()
        self._closed = False
        #: The one preload this session owns, or None before the first arm. Single, not
        #: one per arm: see `_warm`.
        self._preload_thread: threading.Thread | None = None
        self._swap_threads: list[threading.Thread] = []
        #: Deadline until which the idle unload stands down, set by `warm`. Zero means
        #: nobody has asked, which is the state every session starts and mostly stays in.
        self._warm_until = 0.0
        #: What the microphone gave the current hold, as numbers: see `hold_audio`.
        self._reset_hold_audio()
        #: Whether the current push-to-talk hold is the thing that opened the mic. False
        #: when the hold began against a session already capturing, which is what stops
        #: a chord from closing a microphone the toggle hotkey opened.
        self._ptt_opened = False
        #: The stream a release left open and unread — see `MIC_LINGER_SEC` — and when
        #: it is closed if no hold comes back for it.
        self._mic_lingering = False
        self._linger_until = 0.0
        #: A send trigger the partial decoder heard, waiting for the speaker to stop —
        #: see `_hear_trigger`. Cleared by anything that ends the utterance.
        self._trigger_pending: str | None = None
        #: `profile.save()` owed, paid on the next `pump_results` rather than inline.
        #: The two places that ask — a dictation landing and a Send — are both on the
        #: frame that pastes, and a 1.2 ms file write (tens under a virus scanner) was
        #: sitting between the decode and the keystroke it was waiting for.
        self._save_pending = False

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Open the mic and warm the model.

        The model load is *not* awaited here. On a first run it includes a ~141 MB
        download, and doing that inline froze the whole UI on the first click with no
        indication of why. The decode worker loads lazily on its own thread anyway, so
        this only pre-warms; `mic.start()` is what actually has to succeed.

        Runs on every arm, not once per session — which is why the warm-up is
        single-flight and why arming a closed session is refused rather than half done.
        `Pill._toggle` already renders a refusal to start capture and stays disarmed, so
        the raise reaches the user as a sentence instead of a green pill over a session
        whose worker is gone.
        """
        with self._lifecycle:
            if self._closed:
                raise RuntimeError("this session is closed")
        if self._mic_on_loan:
            # Raised rather than queued, the way every refusal to start is: the pill
            # turns it into a sentence where the person is looking, and a hold that
            # silently waited for a calibration to finish would read as a dead button.
            raise RuntimeError(f"{self._mic_on_loan} - the pill listens again when it is done")
        ignored = getattr(self.profile, "ignored_apps", ()) if self.profile is not None else ()
        if isinstance(self.target_app, str) and self.target_app.lower() in ignored:
            device = "This Mac" if sys.platform == "darwin" else "This PC"
            raise RuntimeError(f"Flow ignores {self.target_app}. Change it in Settings › {device}")
        if self.profile is not None and getattr(self.profile, "pause_media", False):
            from . import media

            media.pause(self.profile)
        # Let PortAudio see the machine again before the stream is opened, so that an
        # arm — including the re-arm the give-up path offers — really does open against
        # the current default rather than the default as it was at launch. Arming is one
        # of only two moments this is safe: Flow's own input stream is certainly closed,
        # and the guard below covers the other holder of a PortAudio stream, a spoken
        # reply. `getattr` because a fake microphone has no `refresh`, which is exactly
        # what keeps the suite from terminating the real PortAudio 1 800 times.
        if self._mic_open_until:
            # A tap can release and arm hands-free in the same chord event drain.
            # Both gestures can use the same open attempt.
            self._mic_started = True
            return
        if self._mic_lingering and not getattr(self.mic, "trouble", ""):
            # A release left this stream open a moment ago (`MIC_LINGER_SEC`). What it
            # captured in between belongs to nobody: drained, and the overflow counter
            # rebased so the blocks the full queue threw away unread are not announced
            # as audio the user lost.
            self.mic.drain()
            self._last_mic_dropped = getattr(self.mic, "dropped", 0)
            self._last_mic_overflows = getattr(self.mic, "overflows", 0)
            self._mic_lingering = False
        else:
            if self._mic_lingering:
                self._end_linger()
            again = getattr(self.mic, "refresh", None)
            if callable(again) and not self.talking:
                self._resetting_audio(again)
            if self._background_mic:
                self._open_mic_in_background()
            else:
                self.mic.start()
        self._mic_started = True
        # Arming is the fresh start the give-up path promises, so nothing about the last
        # incident survives into this one: a second loss is announced as a second loss,
        # and the retry budget is whole again.
        self._mic_trouble = ""
        self._mic_tries = 0
        self._mic_next_try = 0.0
        self._mic_was = ""
        self._mic_cut = 0.0
        self._last_activity = time.perf_counter()
        if not self._mic_open_until:
            self._check_calibrated_device()
        self._warm()
        self._set_state(State.IDLE)

    def _open_mic_in_background(self) -> None:
        self.mic.start_in_background()
        self._mic_open_until = time.perf_counter() + MIC_OPEN_SEC

    def _poll_mic_open(self) -> None:
        recovering = bool(self._mic_trouble)
        try:
            opened = self.mic.finish_start()
            if opened:
                reason = self._mic_reason() if recovering else ""
            elif time.perf_counter() < self._mic_open_until:
                return
            else:
                reason = "Windows did not finish opening the microphone"
        except Exception as exc:
            opened, reason = False, plain(str(exc))
        self._mic_open_until = 0.0
        if recovering:
            if not opened:
                self.mic.stop()
            self._finish_device_retry(reason)
            return
        if opened:
            self._check_calibrated_device()
            return
        self.mic.stop()
        self._mic_started = False
        self._ptt_opened = False
        self._end_free_talk("")
        self._settle_state()
        self.diag.write("device", ok=False, reason="open")
        self._emit("error", f"could not open the microphone - {reason}")
        self._emit("disarm", "device")

    def warm(self) -> None:
        """Start loading the models now, before anybody asks them to decode anything.

        The chord's press-down calls this, and the release that follows is what actually
        arms. That gap — a person holding two modifiers, about to let go and speak — is
        free time the load used to spend nowhere: `start()` deliberately does not await
        the preload (see the docstring there, and the first-run download it exists to
        keep off the UI thread), so on a cold arm the reload landed *inside* the first
        utterance instead of in front of it. Measured on the run that prompted this:
        first partial 1 230 ms, the four behind it ~570 ms.

        Safe to call at any moment and as often as anybody likes. `_warm` is
        single-flight and finds an already-loaded model instantly, so the cost of a
        spurious call is a thread that starts and exits — which matters, because
        `ctrl+win` is also the prefix Windows uses for `ctrl+win+d` and `ctrl+win+arrow`
        and the hook cannot tell those from a real chord until the third key lands.

        The grace window is the half that is not just a preload: without it the health
        pump, which runs every tick, is free to unload between this call and the arm it
        is preparing for. See `WARM_GRACE_SEC`.
        """
        self._warm_until = time.perf_counter() + WARM_GRACE_SEC
        self._warm()

    def _warm(self) -> None:
        """One preload at a time, however often this session is armed.

        Invisible while the model is already loaded — the thread finds it warm and
        exits. On the run where it matters it is not: during a first-run download every
        arm used to park another thread on the tier lock, and 100 arm/pause cycles
        against a blocked load left **100 live threads**, each holding this session and
        each waking when the load finally landed.

        The gate is "is one running", not "has one ever run", so a load that failed —
        no disk, no network on a first launch — is tried again the next time the user
        arms. That is the door a "warmed once" flag would close.
        """
        with self._lifecycle:
            if self._closed:
                return
            running = self._preload_thread
            if running is not None and running.is_alive():
                return
            self._preload_thread = threading.Thread(
                target=self._preload, daemon=True, name="preload")
            self._preload_thread.start()

    def _check_calibrated_device(self) -> None:
        """Say when this is not the microphone the profile was measured through.

        A calibration is a measurement of a room *via a device*: the floor, the derived
        margin and this speaker's confidence baseline all move with the microphone. The
        room that broke the shipped gate read −96.7 dB on a good USB mic, and the same
        room through a laptop array does not read anything like that — so a swap leaves
        the gate tuned to a device that is no longer there, and nothing said so.

        Advisory, and only that. The stored numbers still beat the shipped defaults for
        the same room, and discarding a calibration because a device name changed would
        punish somebody for plugging in a headset. Silent when either side is unnamed:
        nothing to compare is not evidence of a mismatch.
        """
        if self.profile is None or not getattr(self.profile, "calibrated", False):
            return
        want = getattr(self.profile, "calibrated_device", None)
        have = getattr(self.mic, "device_name", "")
        if not want or not have or want == have or have == self._noted_device:
            return
        self._noted_device = have
        self._emit(
            "note",
            f"this is {have!r}; the calibration was measured on {want!r} — "
            "run flow --calibrate to redo it for this microphone",
        )

    def _preload(self) -> None:
        asr = self.asr
        try:
            asr.load()
        except Exception as exc:
            # Surfaced through the normal event stream so the UI can show it; a raise
            # on this thread would vanish into stderr.
            self._emit("error", f"model failed to load: {exc}")
            home = getattr(self, "home", None)
            key = getattr(asr, "variant", "")
            if key in getattr(home, "build_choices", ()):
                reason = str(exc)

                def offer_repair() -> None:
                    if self.asr is asr and home.requested_build in ("", key):
                        home.requested_build = key
                        self._engine_failed("parakeet", key, reason)

                self.post(offer_repair)
            return
        # One silent decode per tier, so the first real one is a decode and not the
        # kernel selection and cuDNN autotuning the build deferred. `getattr` because
        # the Transcriber protocol is one method wide and the fakes stop there.
        warm = getattr(asr, "warmup", None)
        if callable(warm):
            warm()

    def _stop_released_mic(self) -> None:
        try:
            self.mic.stop()
        except Exception as exc:
            self._emit("note", f"could not stop the microphone cleanly: {exc}")

    def _end_linger(self) -> None:
        """Close the stream a release left open. Safe against a device already gone."""
        self._mic_lingering = False
        self._stop_released_mic()
        # The callback kept filling the queue while disarmed. Discard those blocks
        # after closing the stream, before a later hold can read them.
        self.mic.drain()
        self._last_mic_dropped = getattr(self.mic, "dropped", 0)
        self._last_mic_overflows = getattr(self.mic, "overflows", 0)

    def _pump_linger(self) -> None:
        if (
            self._mic_lingering
            and not self._mic_started
            and time.perf_counter() >= self._linger_until
        ):
            self._end_linger()

    def pause(self, *, finish: bool = False) -> None:
        """Stop capturing without tearing the session down.

        Goes through here rather than calling `mic.stop()` directly so the health check
        can tell "deliberately paused" from "the device disappeared" — otherwise it
        would helpfully reopen a mic the user just switched off.

        A hands-free Stop finishes the sentence like a hold release. A plain
        pause is cancellation and invalidates even a queued final.
        """
        if finish:
            if self.capturing:
                self._pump_audio()
            self._finalise()
        self.mic.stop()
        self._mic_open_until = 0.0
        self._mic_started = False
        self._mic_lingering = False
        self._trigger_pending = None
        self._post_hoc = None
        self._pending_rescue = None
        # An atomic boundary, not just a stopped stream. Everything below survived a
        # pause until 2026-08-03 and arrived in the *next* transcript: `_utter` kept the
        # half-said sentence, the gate stayed open so the next arm resumed mid-utterance
        # with no onset, and the 256-block mic queue still held whatever was captured
        # before the stop. Nothing consumed any of it in between either — `ui.py` skips
        # `tick()` entirely while disarmed — so all three reached the other side intact.
        #
        # The generation covers the fourth road: a decode already in flight when the user
        # paused. That one cannot be discarded here because it is not here yet, so it is
        # refused on arrival instead.
        self._utter = []
        self.gate.reset()
        self.mic.drain()
        self._decoded_sec = 0.0
        if not finish:
            self._capture_generation += 1
            cancel = getattr(self.worker, "cancel_partial", None)
            if callable(cancel):
                cancel()
        # Disarming is one of the ways to say "enough" to a reply in progress. Since the
        # microphone is gated while Flow talks, an answer cannot be interrupted by
        # talking over it any more, so every deliberate stop has to actually stop it.
        self.stop_speaking()
        self._set_state(State.IDLE)

    def stop_speaking(self) -> bool:
        """Cut off a reply that is being read aloud. True if there was one."""
        if self.speaker is None or not self.speaker.speaking:
            return False
        self.speaker.stop()
        self._emit("note", "stopped reading the answer")
        return True

    # -- push to talk ------------------------------------------------------
    #
    # The chord's two halves, as session verbs. `Pill` owns the state machine between
    # them — it is the thread that may touch Tk and the one that already knows what
    # `armed` means — and these are the two things it cannot do from outside: opening
    # capture for the length of a hold, and closing it *without* discarding what was
    # said into it.

    @property
    def busy(self) -> bool:
        """True while a decode this session submitted is still in flight.

        Exists for the push-to-talk paste, which must wait for the *final* rather than
        paste the partial that preceded it. Narrow on purpose: it answers "is the
        decoder still working", not "is Flow doing anything" — a CLI refine has its own
        state, and `send()` already refuses while one is running.
        """
        return self.worker.busy

    @property
    def agent_busy(self) -> bool:
        """Whether an in-flight Ask or Refine would make send() refuse a draft."""
        return self._ask_op is not None or self._refine_op is not None

    def talk_start(self) -> bool:
        """Open the microphone for a hold. True if capture is running when this returns.

        Idempotent against a session that is already capturing, and the return value is
        the reason: somebody who armed with the toggle hotkey and then reaches for the
        chord has a live microphone already, and re-opening it would cut the utterance
        they are in the middle of. `talk_end` reads the same fact from `_ptt_opened` and
        gives back only what this took.

        Raises what `start()` raises — no microphone, a device held exclusively by
        something else. The caller renders that; a swallowed failure here would be a
        hold that records nothing and says so nowhere.
        """
        if self._mic_on_loan:
            return False
        with self._lifecycle:
            if self._closed:
                return False
        self._reset_hold_audio()
        self._holding = True
        self._hold_pause = 0
        if self.mode == CONVERSE and self.live is None:
            # A voice that hung up connects again on the next hold, not only on the
            # next visit to Ask.
            self._start_live()
        if self._live_on():
            # A press talks over the voice: it stops at once, not when the server
            # notices 1.3 s later.
            self.live.hush()
        if self.mode == CONVERSE and self.screen_mode == "always":
            # Every Ask hold pictures the window you were in; the outline round it
            # says so while you are still talking, and the eye leaves it out.
            self.want_screen(True)
        if self._mic_started:
            self._ptt_opened = False
            self.warm()
            return True
        try:
            self.start()
        except Exception:
            self._holding = False
            raise
        self._ptt_opened = True
        return True

    def talk_end(self) -> bool:
        """Close a hold. True if there is now a decode in flight worth waiting for.

        **`mic.stop()` and not `pause()`, and the difference is the whole gesture.**
        `pause()` bumps the capture generation, which is precisely how a deliberate stop
        refuses results decoded from before it — and under push-to-talk the words the
        user just said are in flight *at this moment*. Pausing here would throw away the
        utterance the release exists to send. `_give_up_on_device` reached the same
        conclusion from the other direction and the comment there is the longer version.

        **What was said is always committed, including on the break path**, and there is
        deliberately no minimum-length rule deciding otherwise. `_utter` is what the gate
        let through, so a hold with nothing spoken into it is already empty and
        `_finalise` already returns early — a `ctrl+win+d` costs nothing without a
        threshold, and a threshold would be a number that eventually eats somebody's
        one-word answer. Whether the words get *pasted* is the caller's decision and a
        different question; whether they are kept is not up for debate (P2).
        """
        if self._mic_open_until and self._mic_started:
            self._poll_mic_open()
            if self.capturing:
                self._pump_audio()
        pending = bool(self._utter)
        self._holding = False
        self._finalise()
        if self._ptt_opened:
            # On Mac, queued audio from between holds reached a later draft. Close
            # capture at release. A pending Windows open still has its own teardown.
            self._mic_started = False
            if not self._mic_open_until:
                if self._linger_mic:
                    self._mic_lingering = True
                    self._linger_until = time.perf_counter() + MIC_LINGER_SEC
                else:
                    self._stop_released_mic()
            # The hygiene `pause()` does either side of the generation bump, minus the
            # bump: a gate left open would resume the next hold mid-utterance with no
            # onset, and blocks captured after the release belong to nobody.
            self.gate.reset()
            self._count_discarded_blocks(self.mic.drain(), "release")
            self._ptt_opened = False
            self._settle_state()
            self._emit("disarm", "push-to-talk")
        return pending

    def close(self) -> None:
        """Give back everything `start()` and the constructor took, in that order.

        Idempotent because the quit paths overlap: `__exit__` on the way out of `main()`
        and the pill's own teardown both reach here, and a second round of teardown
        against a torn-down session is how a quit turns into a traceback. Nothing after
        the flag runs twice.

        The order is the argument:

        1. **Admission first.** Everything below is a statement about the past unless
           nothing new can start behind it — an arm one scheduling slot later used to
           re-open the microphone and warm a model for a session with no worker left.
        2. **The microphone**, so the room stops being recorded before anything that
           might take a moment.
        3. **Cancel, then the worker** — cancel first because it is the one that reaches
           outside the process. A refine thread used to run its `subprocess.run` to
           completion after the app was gone, and killing the CLI Flow launched still
           left the `node` it launched behind it: a model call billing tokens for an
           answer with no reader.
        4. **The speaker**, which is a PowerShell subprocess and outlives this one if
           nobody closes it. `speak.close()` existed from the beginning and nothing in
           the app called it.
        5. **The preload last**, because it is the longest wait and the least urgent —
           by the time it is joined the mic is shut and the worker is gone.

        Steps 3 and 5 are bounded joins (`JOIN_SEC`); past the bound the thread is
        abandoned deliberately. Both are daemons.
        """
        with self._lifecycle:
            if self._closed:
                return
            self._closed = True
            preload = self._preload_thread
            swap_threads = [t for t in self._swap_threads if t.is_alive()]
        if (live := vars(self).get("ask_live")) is not None:
            live.stop()
        self._end_live()
        try:
            self.mic.stop()
        except Exception:
            # A device that has been pulled out can throw on the way closed, and the
            # quit path is the worst place in the app to let it: everything below this
            # line is teardown that has to happen anyway, and a raise here leaves the
            # decode thread, the CLI subprocess and the speech host alive behind a
            # window that will not go away. The same reasoning as the bounded joins.
            pass
        self._mic_started = False
        self._mic_lingering = False
        self._mic_open_until = 0.0
        self.free_talk = False
        self._cancel.set()
        self._ask_stop.set()
        self._busy_pick.set()
        self.stop_desktop()
        if self.desktop_eye:
            self.desktop_eye.native.stop()
            if inline := getattr(self.desktop_eye, "inline", None):
                inline.splash.stop()
        # The warm agents end with Flow: nothing it started outlives it. Nor do the
        # hand-off jobs: an agent left editing a project with nobody to ask is worse
        # than one stopped.
        acp.shutdown()
        self.jobs.shutdown()
        # A screenshot nobody asked a question with yet: not left in the temp folder.
        self._screen_gen += 1
        self._ask_held = None
        self._drop_screen()
        self._pump_saves()
        self.worker.close()
        deadline = time.monotonic() + JOIN_SEC
        for thread in (preload, *swap_threads):
            if thread is not None and thread is not threading.current_thread():
                thread.join(max(0.0, deadline - time.monotonic()))
        unload = getattr(self.asr, "unload", None)
        if callable(unload):
            try:
                unload()
            except Exception:
                pass
        # The trace's own thread, if it has one: what was written in the last frames
        # is on disk before the process is gone. Bounded inside, like the joins.
        shut_diag = getattr(self.diag, "close", None)
        if callable(shut_diag):
            shut_diag()
        # `getattr` because the speaker is injected and half the harnesses pass a
        # stand-in — the same reason `profile` is read that way.
        shut = getattr(self.speaker, "close", None)
        if callable(shut):
            shut()

    def __enter__(self) -> "Session":
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # -- output ------------------------------------------------------------

    def events(self) -> list[Event]:
        out = list(self._events)
        self._events.clear()
        return out

    def _emit(self, kind: str, text: str = "") -> None:
        event = Event(kind, text)
        self._events.append(event)
        window = getattr(self, "flow_window", None)
        offer = getattr(window, "offer_event", None)
        if callable(offer):
            # The pill still owns the Session queue. The Flow window gets its own
            # non-Tk queue, so draining either surface cannot steal the other's events.
            offer(event)

    def _set_state(self, state: State) -> None:
        if state != self.state:
            self.diag.write("state", was=self.state.value, state=state.value)
            self.state = state
            self._emit("state", state.value)

    @staticmethod
    def _failure_category(note: str) -> str:
        """One word for a failure sentence, so the trace can be counted.

        A failure reason is built from the CLI's own stderr, so it is reduced to a
        category rather than written down. The categories are the ones `refine._invoke`
        produces.
        """
        low = note.lower()
        for word, category in (("timed out", "timeout"), ("cancelled", "cancelled"),
                               ("exited", "exit"), ("failed to start", "no-start"),
                               ("no agent cli", "no-cli"),
                               ("no time left", "no-time"),
                               ("commentary", "commentary"),
                               ("returned nothing", "empty")):
            if word in low:
                return category
        return "other"

    def _trace_cli(self, kind: str, op: int, ok: bool, note: str,
                   skipped: tuple[str, ...] = ()) -> None:
        """Record how a CLI call ended, without recording what it said.

        `note` is the provider's name on success and a failure reason on the way out.

        `skipped` is what the walk passed over on the way to an answer, and it is
        recorded because its absence is what made this defect unreadable from the trace.
        Every ask failure on the owner's machine — 11 of 11 — read `provider:null,
        reason:"timeout"`, and every success read one provider and nothing else; there
        was no third shape, so a fallback that fired and a first choice that answered
        were the same record. Categories rather than sentences, for the reason above.
        """
        started = self._ask_started if kind == "ask" else self._refine_started
        self.diag.write(
            kind, op=op, ok=ok,
            ms=round((time.perf_counter() - started) * 1000),
            provider=note if ok else None,
            reason=None if ok else self._failure_category(note),
            skipped=[self._failure_category(s) for s in skipped] or None,
        )

    def _prewarm(self) -> None:
        """Start the agent that will answer, over ACP, before it is asked anything.

        The first call in a warm session began answering in about a second where a fresh
        process took six (measured 2026-12-04); switching to Refine or Ask is the moment
        somebody has said they are about to need it. The CLI is the pin, or the first the
        walk would try."""
        if not self.use_acp or not self._keep_history() or (self.mode == CONVERSE and self._refine_cwd):
            return
        if self._refine_cwd and not self.is_workspace_trusted(self._refine_cwd):
            return
        cli = agents.conversation_cli(self) if self.mode == CONVERSE else self._cli
        if cli is None:
            order = self._available()
            if self.cli_health is not None:
                order = self.cli_health.order(order)
            cli = order[0] if order else None
        if cli is not None:
            acp.POOL.prewarm(cli.name, self._refine_cwd if self.mode == CONVERSE else None)

    def _provider(self, *, chat=True) -> str:
        """Which agent CLI will answer, named *before* it is used.

        The notes already said which CLI answered, and the startup diagnostics say which
        one would — but between those two there was nowhere the app admitted, at the
        moment somebody is about to press Ask, that the question is leaving the machine.
        Naming it after the fact is a receipt, not a warning.

        Existing conversations keep their agent. Otherwise the pin comes first.
        The pin is what `_start_refine` and `_start_ask`
        hand to `refine`/`ask` — reading the preference order here named codex while
        claude answered, and printed that one line under a marker that had it right.
        A pin that is no longer on PATH is still named: `_invoke_any` does not
        second-guess an explicit `cli=`, so it is what gets run and what fails.

        `available()` is two PATH lookups and is only reached from note paths — a mode
        switch and the start of a CLI call — each of which is already paying for a user
        action or a process start; a pin skips even that.
        """
        cli = agents.conversation_cli(self) if chat else self._cli
        if cli is None:
            # In the order the walk will take them: a CLI that did not answer lately is
            # tried last (`refine.Health`), and naming it here anyway would be the old
            # defect back - codex on the pill while claude answers.
            found = self.cli_health.order(self._available())
            cli = found[0] if found else None
        return cli.name if cli is not None else ""

    def _say_down(self) -> None:
        """Say, once each, which agent CLI is being passed over and why.

        The walk falls through to a CLI that works, which is right and was also
        invisible: the reason sat in a "refined via claude, after codex exited 1"
        note that the compact pill does not show, so a broken first choice cost eight
        seconds a call for as long as nobody noticed. One sentence, starting with a
        word the pill's strip says out loud, and the reason in the CLI's own words.
        """
        down = self.cli_health.down()
        self._told_down &= set(down)
        if not any(c.name not in down for c in self._available()):
            # Every CLI here is down, so none is being passed over: the walk is the
            # old walk and each is still asked in turn. "skipping claude" on a machine
            # whose only CLI is claude would be a sentence about something that is
            # not happening.
            return
        for name, why in down.items():
            if name in self._told_down:
                continue
            self._told_down.add(name)
            # `why` opens with the CLI's name ("codex exited 1: ..."), which this
            # sentence has already said. Where to read the rest comes *before* the
            # reason, because the strip cuts a long line at its end and the pointer is
            # the part that must survive.
            reason = why[len(name):].lstrip() if why.startswith(name) else why
            self._emit("note", f"skipping {name} - see Flow Home, Models: {reason}")

    @property
    def provider(self) -> str:
        """Which agent CLI will answer, as a fact a surface may read. "" for none.

        `_provider` above is the same answer and is private because it is on the note
        paths' side of the wall; this is the seam for the question a *UI* asks, which
        is a different question with the same answer — "is there a CLI here at all",
        which decides whether the compact pill offers Refine and Ask, and which CLI to
        name in its Workbench setup box. Both were reaching through the underscore for
        it, which is a UI reading the session's implementation and would have gone on
        being true after any rename.

        **Safe to read from a frame**, which is the property it needs and the reason
        the docstring says so: underneath is either a pin (`--cli`) or `_available`'s
        `CLI_LOOKUP_SEC` cache, so the two PATH walks are paid at most once every few
        seconds however often this is asked. Read-only for the same reason `capturing`
        is: the surface pulls facts, and the session is never told one.
        """
        return self._provider(chat=getattr(self, "mode", None) != REFINE)

    def _available(self) -> list:
        """`refine.available()`, remembered for `CLI_LOOKUP_SEC`.

        The lookup is two PATH walks across every `PATHEXT` entry — 10.2 ms measured —
        and `_provider` runs it on the UI thread at the start of every refine and ask
        and on every mode switch. A CLI does not appear on PATH between one frame and
        the next; the menu re-resolves when it opens, which is the moment a newly
        installed one is wanted. Once populated, expired refreshes run in the
        background so UI ticks never stall on PATH walks.
        """
        now = time.perf_counter()
        stamp, found = self._clis_cache
        lookup = available
        if found is None or getattr(self, "_clis_lookup", None) is not lookup:
            found = lookup()
            self._clis_cache = (now, found)
            self._clis_lookup = lookup
            return found
        if now - stamp > CLI_LOOKUP_SEC and not self._clis_refreshing and not self._closed:
            self._clis_refreshing = True

            def refresh() -> None:
                try:
                    res = lookup()
                    if not self._closed:
                        self._clis_cache = (time.perf_counter(), res)
                        self._clis_lookup = lookup
                finally:
                    self._clis_refreshing = False

            threading.Thread(target=refresh, daemon=True, name="cli-lookup").start()
        return found

    def _next_op(self) -> int:
        """Identity for one CLI call.

        Monotonic, so a result can be matched against the intent that asked for it
        instead of against whatever happens to be current when it lands. What it buys
        on its own is small — one call of each kind is in flight at a time — and it is
        what a cancelled call will be recognised by once one can be cancelled.
        """
        self._op += 1
        return self._op

    def _settle_state(self) -> None:
        """Set the state to what is actually true, with in-flight CLI work winning.

        This used to be an unconditional `DRAFT if draft else IDLE` at the end of every
        route, so speaking during a rewrite dropped REFINING to DRAFT — and everything
        that reads `state` believed it: `send()` stopped refusing, and the converse
        countdown re-armed against a draft the CLI was still holding.

        Asking outranks refining for the same reason `activity` lists it first: it is
        the one the user is waiting on an answer from.
        """
        if self._ask_op is not None:
            self._set_state(State.ASKING)
        elif self._refine_op is not None:
            self._set_state(State.REFINING)
        else:
            self._set_state(State.DRAFT if self.draft.text else State.IDLE)

    @property
    def hearing(self) -> bool:
        """Whether the microphone counts as evidence right now.

        False exactly while `_pump_audio` drains the device and throws every block away:
        a reply is playing, or the draft is being edited by hand. The distinction is not
        decoration — "busy, still listening" and "busy, and deaf" are different promises
        to the user, and only the second one means *stop talking*.
        """
        return not (self.talking or self.editing or self._mic_open_until)

    @property
    def opening_mic(self) -> bool:
        return bool(self._mic_open_until and self._mic_started)

    @property
    def capturing(self) -> bool:
        """Whether the microphone is open right now.

        Not the same question as `state is LISTENING`, and the difference is
        the whole reason this exists: `LISTENING` means *speech has been
        detected*, so a mic that is open and hearing a silent room reports
        `IDLE` — correctly. A surface that lit up only on `LISTENING` therefore
        looked identical whether it was holding the mic open or doing nothing
        at all, which made a muted microphone indistinguishable from a dead
        application. This is the honest answer to "is it on".
        """
        return self._mic_started and not self._mic_open_until

    @property
    def talking(self) -> bool:
        """Whether a spoken reply is playing right now.

        Half of `hearing`, named on its own because the two halves have different
        consequences beyond deafness: the hand editor holds nothing, and a reply may be
        holding a PortAudio output stream (`flow/piper.py`, `flow/edge.py`) that the
        device-recovery path must not terminate underneath it.
        """
        return self.speaker is not None and bool(self.speaker.speaking)

    @property
    def level_db(self) -> float:
        """Live input level, for the waveform display (R13).

        Floored while Flow is talking, and that is a defect fix rather than a nicety.
        `Mic._level` is written by the PortAudio callback, which knows nothing about the
        echo guard; during a spoken reply it tracks Flow's own voice coming back through
        the speakers. Measured: with the guard discarding all 30 blocks of a reply, the
        meter still read 83% of full scale — eighteen bars dancing to prove Flow was
        listening at the one moment it was guaranteed not to be.

        Floored again while the device is in trouble, which is the same defect arriving
        by the other road. `Mic._level` is whatever the last block that ever arrived
        measured, so a stream that stops mid-word leaves the meter frozen at that word's
        loudness — bars claiming to hear somebody for the whole two seconds a recovery
        takes. Read off the incident rather than by asking the mic again, so this costs
        nothing on the 30 ms frame: `_pump_device` has already asked, once, this tick.
        """
        if not self.hearing or self._mic_trouble:
            return DEAF_DB
        return self.mic.level_db

    @property
    def activity(self) -> Activity | None:
        """The one honest answer to "what is Flow doing right now".

        `None` when there is nothing to wait for. Listening, a held draft and idle are
        already said by the pill's colour, by the level bars and by the countdown on the
        Ask button, and an indicator that is always on is an indicator nobody reads.

        Ordered by what the user most needs to know. Speaking is first because it is the
        only one of these that means "stop talking" rather than "wait a moment"; the
        model load is checked before the decode because a first decode of a tier is a
        model build with a decode behind it, and those differ by about a second.
        """
        # Before the speaking case, because both are deafnesses and only this one is the
        # user's own doing: told "not listening" with no reason, somebody typing would
        # read it as a fault.
        if self.editing:
            return Activity("editing - not listening", False)
        if self.opening_mic:
            return Activity("opening the microphone", True)
        if not self.hearing:
            return Activity("speaking - not listening", False)
        if self.state is State.ASKING:
            return Activity("asking", True)
        if self.state is State.REFINING:
            return Activity("refining", True)
        if getattr(self.asr, "loading", False):
            return Activity("loading the model", True)
        # Only once the gate has closed. While it is open the user is mid-sentence and
        # the partial decoder is running continuously, so this would be lit permanently
        # and would say nothing; the bars are what carries that moment.
        if self.worker.busy and not self.gate.speaking:
            return Activity("decoding", True)
        return None

    # -- the pump ----------------------------------------------------------

    def tick(self, *, hang_blocks: int | None = None) -> None:
        if self._mic_open_until and self._mic_started:
            self._poll_mic_open()
        if self._mic_open_until:
            self.pump_results()
            return
        self._pump_audio(hang_blocks=hang_blocks)
        self.pump_results()
        # Deliberately in tick() and not in pump_results(): auto-ask needs a live
        # microphone to mean anything. Disarming is a way of saying "stop", and a pill
        # the user just switched off must not fire a question a few seconds later.
        self._pump_auto_ask()
        self._pump_health()

    def pump_results(self) -> None:
        """Everything that is waiting on something other than the microphone.

        Split out of `tick()` because the caller drives the pump only while it is
        capturing, and that quietly made a disarmed pill lose whatever was in flight: a
        question already with the CLI came back onto `_ask_result` and stayed there,
        because the only code that collects it ran behind the microphone check. The
        answer to a question you already asked does not depend on still listening, and
        disarming while waiting is the natural thing to do — especially now that Flow
        goes deaf while it reads a reply aloud.
        """
        if self._mic_open_until and not self._mic_started:
            # No replacement hold or toggle wanted the pending stream this frame.
            self.mic.stop()
            self._mic_open_until = 0.0
            self.diag.write("device", ok=False, reason="released while opening")
        self._run_posted()
        # First, so a save owed by *last* frame's decode lands here — after the paste
        # that frame went on to do — rather than in front of this frame's.
        self._pump_saves()
        self._pump_decodes()
        self._pump_drops()
        self._pump_refine()
        self._pump_ask()
        if self._answer_playback:
            op, sent, requested = self._answer_playback
            started = getattr(self.speaker, "playback_started", None)
            if isinstance(started, (float, int)) and started >= requested:
                self.diag.write("ask_stage", effect="playback_start", op=op,
                                ms=round((started - sent) * 1000))
                self._answer_playback = None
            elif not self.talking:
                self.diag.write("ask_stage", effect="playback_unconfirmed", op=op)
                self._answer_playback = None
        self._pump_linger()
        self._pump_live()
        self._pump_engine()

    def post(self, fn) -> None:
        """Run `fn` on the thread that pumps this session, at its next frame.

        The session is not thread-safe and was never meant to be: it is driven from one
        thread by the pull contract both surfaces follow. Flow Home's requests arrive on
        the HTTP server's threads, so every change they make is posted here and run by
        `pump_results`, which is called on every frame whether or not anything is armed
        — the one call both surfaces are guaranteed to make. `flow/home/bridge.py` waits
        on the answer.
        """
        self._posted.put(fn)

    def _run_posted(self) -> None:
        """Run what other threads posted. One failure costs that call, not the frame."""
        while True:
            try:
                fn = self._posted.get_nowait()
            except queue.Empty:
                return
            try:
                fn()
            except Exception:
                traceback.print_exc()

    def _request_save(self) -> None:
        """Ask for `profile.save()` on the next frame. See `_save_pending`."""
        if self.profile is not None:
            self._save_pending = True

    def _pump_saves(self) -> None:
        if not self._save_pending:
            return
        self._save_pending = False
        if self.profile is None:
            return
        if not self.profile.save() and not self._said_no_save:
            # Said once, and worth saying: a profile that will not write is also losing
            # the corrections and the calibration, which cost far more to re-create than
            # a word count does.
            self._said_no_save = True
            self._emit("note", f"could not save {self.profile.path} - corrections and "
                               "counts are not being kept")

    def _pump_drops(self) -> None:
        """Surface what the filter rejected (P2).

        Emitted as its own event kind rather than folded into `note`, because a drop is
        the one event a UI may want to make *recoverable* rather than merely readable —
        the text is still in the record. `getattr` because the Transcriber protocol is
        deliberately one method wide, and fakes in the tests do not carry a drop log.

        **`announce()`, not `describe()` — this is the fix for the spoken sign-off.**
        The event used to carry `describe()`, which quotes the rejected text and its
        evidence, and the compact surface *speaks* its events. So a
        hallucination on silence came back out of the speaker as a sentence nobody in
        the room had said: "dropped 'Thank you for watching.' (empty, ns=0.85 lp=-1.10,
        final)". A burst of near-empty captures from the flaky tap gesture produced a
        burst of these, so it recurred across a session. The filter was working the
        whole time; it was the *reporting* that reproduced the defect it had caught.

        The evidence form is not lost — it is what `describe()` is for, and the text
        goes to History on the next line below, which is where reading it back is
        actually useful. A person is told the drop happened and why, in words they can
        act on, without being handed the invention.
        """
        take = getattr(self.asr, "take_drops", None)
        if take is None:
            return
        for drop in take():
            # Rejected Live fragments are local, too. Never add them to History.
            if getattr(vars(self).get("ask_live"), "enabled", False):
                continue
            self._emit("drop", drop.announce())
            # A final's rejection is the one that decided what reached the draft; a
            # partial's is replaced by the final a second later either way. Kept so the
            # History page can hand the words back — the recovery P2 promised and a
            # bubble note that scrolls away never delivered.
            if getattr(drop, "final", False) and drop.text.strip():
                # A decoder can reject a segment and accept another from the
                # same recording. Never give the rejection the kept words.
                decode = self._rejected_decode
                if decode and decode.get("heard", "").strip() == drop.text.strip():
                    self._rejected_decode = None
                else:
                    decode = None
                self.history.add(SET_ASIDE, drop.text, reason=drop.reason,
                                 heard=(decode or {}).get("heard", ""),
                                 corrected=(decode or {}).get("corrected", ""),
                                 word_scores=(decode or {}).get("word_scores", []))

    def _say_exits(self) -> None:
        """Name the ways out that still work — once per draft, and never for no draft.

        The four fixes the long-draft incident produced share one principle: a draft must
        never disable its own exits. This is the one that only has to *say* something,
        because the exits were all still there — the send hotkey worked the whole time and
        had been named once, at startup, in a console.

        Nothing is said with an empty draft. There is nothing to rescue, and a warning
        about a draft that does not exist is the noise that teaches people to ignore the
        real one. The latch is what keeps a burst of ticks to a single note; it clears in
        `_pump_health` the moment the draft is empty again.
        """
        if self._said_exits or not self.draft.text:
            return
        self._said_exits = True
        self._emit("note", exits_note(self.hotkeys))

    def _pump_health(self) -> None:
        """Long-session upkeep (R8): overflow, device liveness, idle model unload."""
        now = time.perf_counter()
        if not self.draft.text:
            self._said_exits = False
        self._pump_overflow()
        self._pump_device()

        idle = now - self._last_activity
        if (
            idle >= IDLE_UNLOAD_SEC
            and not self._mic_on_loan
            and now >= self._warm_until
            and not self.draft.text
            and not self.gate.speaking
            and not self.worker.busy
            # The native HUD holds the current Parakeet port until exit.
            and not (self.desktop_eye and self.desktop_eye.native.running())
            and getattr(self.asr, "loaded", False)
        ):
            self.asr.unload()
            self._emit("note", f"idle {idle / 60:.0f} min — model unloaded")

        # The other way voice dies, written as a *state* rather than as a callback on the
        # unload above: that branch refuses to unload while a draft is held, so it cannot
        # produce this itself. What matters to the person holding the draft is that there
        # is nothing left to decode their rescue with, whatever took the models away.
        if not getattr(self.asr, "loaded", True):
            self._say_exits()

    def _pump_overflow(self) -> None:
        """Say when the microphone queue threw audio away.

        `Mic.dropped` counted and nothing read it, which made the microphone the one
        hole in "no words are dropped silently": the queue discards its oldest block
        when full, and the user hears about it never.

        Checked every tick and reported on growth, which cannot become spam even
        though it sounds like it could. The queue holds 256 blocks, so reaching a drop
        at all means the reader stalled for ~16 s — and the first tick afterwards
        drains it, so the next drop is another 16 s of stalling away. Bursts, not a
        trickle, and the burst is one note.

        `getattr` because `Mic` is injectable and every fake in the tests predates the
        counter — the same reason `_pump_drops` asks the transcriber that way.
        """
        raw = getattr(self.mic, "dropped", 0)
        if raw > self._last_mic_dropped:
            lost = raw - self._last_mic_dropped
            self.mic_dropped += lost
            seconds = lost * BLOCK / SAMPLE_RATE
            amount = f"{seconds:.1f} s" if seconds >= 1.0 else f"{seconds * 1000:.0f} ms"
            self.diag.write("overflow", n=lost, ms=round(seconds * 1000),
                            dropped=self.mic_dropped)
            self._emit(
                "note",
                f"microphone overflowed — about {amount} of audio was lost while the "
                "UI was held",
            )
            # Beside the loss rather than instead of it. Invariant 4 owns "how much audio
            # went"; this answers the question the user asks next, which is what is left.
            self._say_exits()
        # Rebased even when it went backwards: a reopened device brings a fresh counter,
        # and counting that as recovered audio would be the opposite of the truth.
        self._last_mic_dropped = raw

        # The other side of the same API, and the half nothing used to read. `dropped` is
        # this process throwing blocks out of a full queue; `overflows` is PortAudio
        # saying the *driver* did, upstream, before Flow was offered them. No amount is
        # said because none is known — the flag reports that a buffer was lost, not how
        # long it was — and inventing one from the block size would be a number with
        # nothing behind it.
        blown = getattr(self.mic, "overflows", 0)
        if blown > self._last_mic_overflows:
            n = blown - self._last_mic_overflows
            self.diag.write("overflow", n=n, reason="device")
            self._emit(
                "note",
                f"the input device dropped {n} buffer{'s' if n != 1 else ''} - "
                "some audio never reached Flow",
            )
            self._say_exits()
        self._last_mic_overflows = blown

    # -- the device going away mid-session ---------------------------------

    def _mic_reason(self) -> str:
        """One ASCII phrase for what the input device is doing wrong, or "".

        `getattr` because `Mic` is injectable and every fake in the suite predates
        `trouble` — the same reason `_pump_overflow` asks for `dropped` that way. A mic
        that only knows `active` still gets an answer, and it is the answer this check
        had to work from before there was a better one.
        """
        ask = getattr(self.mic, "trouble", None)
        if ask is not None:
            return plain(str(ask))
        return "" if getattr(self.mic, "active", True) else "the stream stopped running"

    def _pump_device(self) -> None:
        """Notice a dead capture stream within a frame, and try to get it back.

        **What this replaced.** The check ran on a five-second heartbeat and did one
        thing: reopen. So an unplugged headset left the pill sitting on `LISTENING` —
        green, which R13 spends on "capturing speech" — for up to five seconds with
        nothing arriving. Worse if the device died *mid-utterance*, which is the shape a
        Bluetooth dropout actually has: `_pump_audio` drains an empty queue, the gate
        never sees the quiet that would close it, `_finalise` is never reached, and the
        state stays `LISTENING` **permanently**. The captured audio sat in `_utter`
        undecoded, and if the device did come back the next blocks were concatenated
        straight onto it, so one utterance spanned the gap with the missing seconds
        spliced out. And the reopen was unbounded: a device that was really gone
        produced a note plus an error every five seconds for the rest of the session,
        forever, while the pill claimed to be armed.

        **The shape now.** Detection every frame, because `Pa_IsStreamActive` costs
        0.43 us and a five-second heartbeat was only ever a guess that it was expensive.
        Then one incident with `MIC_RETRIES` attempts spaced `MIC_RETRY_SEC` apart, and
        exactly two ways out: back to listening, or the same honest disarmed state a
        failed startup produces. Every incident says at least one thing, and the shortest
        one says exactly one.

        **The loss is announced only once the immediate attempt has failed**, which is a
        decision about how many true sentences a moment deserves rather than a decision
        to keep quiet. The commonest version of this is not a device dying but the
        default moving, and that ends inside one frame: announcing the loss first would
        put two notes on a surface that shows one at a time, the second overwriting the
        first within 30 ms, and the *first* is the one carrying the fact the user
        actually needs — that the utterance they were part-way through was cut. So the
        cut rides with whichever note ends the incident, and a blip produces one complete
        sentence instead of half of two.

        Silent between the later attempts, deliberately: the loss has been announced by
        then and the whole ordeal is over in about two seconds, so a note per attempt
        would be three lines about one event.
        """
        if not self._mic_started:
            # Deliberately paused, or already given up on. `pause()` is how the user
            # says "stop capturing", and a health check that helpfully reopened it would
            # be arguing with them.
            return
        if not self._mic_trouble:
            reason = self._mic_reason()
            if not reason:
                return
            self._begin_device_loss(reason)
        if self.talking:
            # Held, not spent, and for two reasons that agree. Reopening mid-reply buys
            # nothing — `_pump_audio` discards every block while Flow talks, so the
            # freshly opened device would be feeding the bin. And reopening has to
            # terminate PortAudio to see the machine as it is now, which closes *every*
            # stream in the process — including the `RawOutputStream` the reply is
            # playing through, leaving `flow/piper.py` holding freed memory. So the
            # incident stays open, the pill stays off green, and the attempts run the
            # moment the reply ends. Bounded, because `speaking` is: the reader enforces
            # a ceiling on it precisely so a wedged host cannot leave Flow deaf.
            return
        now = time.perf_counter()
        if now < self._mic_next_try:
            return
        if self._background_mic and self.mic.opening:
            # A canceled open can still be inside the driver. Wait a bounded
            # interval for it to unwind without counting refused calls as reopens.
            if now >= self._mic_next_try + MIC_OPEN_SEC:
                self._give_up_on_device("Windows did not release its previous microphone open")
            return
        self._retry_device()

    def _begin_device_loss(self, reason: str) -> None:
        """Stop looking live, keep the words, and open the incident.

        Order matters here and it is the order of what the user loses if it goes wrong.

        **The utterance in flight is decoded, not discarded.** Those are seconds of
        speech somebody actually said, and invariant 4's one forbidden outcome is losing
        words quietly. A decoder can transcribe a truncated utterance perfectly well — that is
        already the bargain `MAX_UTTERANCE_SEC` strikes at 24 s, where the cut lands on
        an audio block rather than on a word — and the same call is already made one
        pump along, where speech in flight when a spoken reply begins is committed
        rather than dropped. Discarding would mean a note saying "N seconds of what you
        just said is gone", which is a worse sentence to have to write and an
        unrecoverable one to read. The note says the utterance was cut, so a decode that
        ends mid-word is explained rather than mysterious.

        **The gate is reset behind it.** Whatever device answers next is a different
        recording, and letting the old utterance stay open would glue the two together
        with the dead seconds silently removed — which is precisely the splice the old
        code produced.

        **Then the state settles**, which is what takes the pill off green inside one
        30 ms frame. `_settle_state` and not `IDLE`, because a CLI call in flight is
        still in flight and a held draft is still held; losing the microphone is not a
        reason to lie in the other direction.
        """
        self._mic_trouble = reason
        self._mic_tries = 0
        self._mic_next_try = time.perf_counter()  # the first attempt is this frame
        self._mic_was = plain(getattr(self.mic, "opened_name", "") or "")
        self.diag.write("device", ok=False, reason="lost")

        self._mic_cut = self._utter_sec()
        if self._utter:
            self._finalise()
        self.gate.reset()
        self._settle_state()

    def _cut_clause(self) -> str:
        """What was said into the device before it stopped, once, on the note that ends
        the incident. Drained, so two incidents never claim the same seconds."""
        cut, self._mic_cut = self._mic_cut, 0.0
        return f"; the {cut:.1f} s already captured is being decoded" if cut else ""

    def _announce_loss(self) -> None:
        """Said after the immediate attempt fails — see `_pump_device` for why then."""
        pinned = getattr(self.mic, "pinned", None)
        where = (f"retrying device {pinned}" if pinned is not None
                 else "reopening on the current default")
        self._emit("note", plain(
            f"microphone stopped - {self._mic_trouble}; {where}{self._cut_clause()}"))

    def _resetting_audio(self, run) -> None:
        """Run something that resets PortAudio with the live voice's speaker closed
        around it. The reset frees every open stream in the process, and the voice keeps
        one open for as long as it is on: left open, it went dead at the first press."""
        voice = getattr(self, "live", None)
        if voice is not None:
            voice.release_speaker()
        try:
            run()
        finally:
            if voice is not None:
                voice.reopen_speaker()

    def _retry_device(self) -> None:
        """One attempt. Ends the incident, or announces it and schedules the next."""
        self._mic_tries += 1
        try:
            if self._background_mic:
                self.mic.stop()
                self._resetting_audio(self.mic.refresh)
                self._open_mic_in_background()
                return
            self._resetting_audio(self.mic.restart)
            # Opened is not the same as working: a stream can be handed back already
            # finished, and a fake that only flips `active` answers here too.
            failed = self._mic_reason()
        except Exception as exc:
            failed = plain(f"{type(exc).__name__}: {exc}")
        self._finish_device_retry(failed)

    def _finish_device_retry(self, failed: str) -> None:
        if not failed:
            self._device_recovered()
            return
        if self._mic_tries >= MIC_RETRIES:
            self._give_up_on_device(failed)
            return
        if self._mic_tries == 1:
            self._announce_loss()
        self._mic_next_try = time.perf_counter() + MIC_RETRY_SEC

    def _device_recovered(self) -> None:
        """Back to the armed state the user was already in, and say so briefly."""
        was, self._mic_was = self._mic_was, ""
        tries, self._mic_tries = self._mic_tries, 0
        self._mic_trouble = ""
        self.diag.write("device", ok=True, reason="reopened", n=tries)
        now = plain(getattr(self.mic, "opened_name", "") or "")
        # One phrasing for both positions. After a loss note it reads as the follow-up it
        # is; with no loss note in front of it — the blip that recovered inside a frame —
        # it is still the whole story, because "stopped and reopened" says both halves.
        self._emit("note", f"microphone stopped and reopened"
                           f"{f' on {now!r}' if now else ''} - listening again"
                           f"{self._cut_clause()}")
        pinned = getattr(self.mic, "pinned", None)
        if pinned is not None and was and now and was != now:
            # A pin is an index, and indexes are handed out in enumeration order: unplug
            # something below this one and the number now names a different microphone.
            # Flow did not choose that substitution, but it happened, and the only honest
            # thing left is to say whose voice is being recorded now.
            self._emit(
                "note",
                f"--device {pinned} is now {now!r}, not {was!r} - indexes move when "
                "hardware does; relaunch with the index you meant if this is wrong",
            )
        # A device that went away is often replaced by a different one — the USB mic is
        # unplugged and the laptop array takes over — and the reopened stream is
        # calibrated for neither.
        self._check_calibrated_device()

    def _give_up_on_device(self, last: str) -> None:
        """End where a failed startup ends: disarmed, with the reason on screen.

        `mic.stop()` and not `pause()`, and the difference is the utterance this incident
        cut short. `pause()` bumps the capture generation, which is how a deliberate stop
        refuses results decoded from before it — and the decode of those cut-off words is
        in flight *right now*. Pausing here would throw away the one thing this whole
        path was careful to keep.

        The pill is asked to disarm rather than told: `armed` belongs to the UI thread,
        and this is the only way for a session that has stopped capturing to stop a
        surface claiming otherwise. Re-arming goes through `start()` like any other arm,
        so it opens against the device list as it is by then — which for an unpinned mic
        means whatever is default when the user gets round to clicking.
        """
        pinned = getattr(self.mic, "pinned", None)
        tries, self._mic_tries = self._mic_tries, 0
        self._mic_trouble = ""
        self._mic_was = ""
        self.diag.write("device", ok=False, reason="gave-up", n=tries)
        try:
            self.mic.stop()
        except Exception:
            pass  # already gone; there is nothing left to close
        self._mic_started = False
        self._settle_state()
        kept = self._cut_clause()
        if pinned is not None:
            self._emit(
                "error",
                f"--device {pinned} did not come back after {tries} tries ({last}) - "
                f"stopped listening{kept}. Flow does not move to another microphone "
                f"behind a pinned index; click the pill to try {pinned} again, or "
                "relaunch without --device to follow the system default",
            )
        else:
            self._emit(
                "error",
                f"could not reopen the microphone after {tries} tries ({last}) - "
                f"stopped listening{kept}; click the pill to try again",
            )
        # A held draft with nothing left to hear it is the state invariant 4 grew its
        # second half for: every spoken rescue needs a decode, a decode needs audio, and
        # there is none. Name the ways out that still work.
        self._say_exits()
        self._emit("disarm", "microphone")

    def _reset_hold_audio(self) -> None:
        self._heard_blocks = 0
        self._heard_peak: float | None = None
        self._heard_peak_threshold: float | None = None
        self._deaf_blocks = 0
        self._deaf_why: str | None = None

    def _count_discarded_blocks(self, blocks: list, why: str) -> None:
        """Count blocks thrown away unheard, and the reason, for `hold_audio`."""
        if blocks:
            self._deaf_blocks += len(blocks)
            self._deaf_why = why

    def hold_audio(self) -> dict:
        """What the microphone gave the hold now ending, as numbers and nothing else.

        Written on the pill's `hold` trace line. The owner's first holds after a launch
        on 2026-11-24 showed a listening pill and printed nothing, and the trace could
        not say why. The peak is paired with the threshold the gate used for that
        same block, before the noise floor was updated. Both are null if no block
        reached the gate. Discards include the queued blocks dropped at release.
        """
        peak, threshold = self._heard_peak, self._heard_peak_threshold
        return {
            "blocks": self._heard_blocks,
            "peak_db": round(peak, 1) if peak is not None else None,
            "gate_db": round(threshold, 1) if threshold is not None else None,
            "deaf": self._deaf_blocks,
            "deaf_why": self._deaf_why,
        }

    def _utter_sec(self) -> float:
        return len(self._utter) * BLOCK / SAMPLE_RATE

    def _pump_audio(self, *, hang_blocks: int | None = None) -> None:
        blocks = self.mic.drain()

        # A release leaves the stream open for a minute so the next hold starts at
        # once (`MIC_LINGER_SEC`), and "an unread stream is not a recording" was the
        # whole of why that was allowed. It was a promise about the caller: this method
        # read whatever it was handed, and a surface that kept ticking after a release
        # - one stale flag, found 2026-11-23 in a room louder than the gate - turned
        # the linger into an open microphone. So the promise is kept here, where no
        # surface can break it: between holds the blocks are thrown away unheard.
        if self._mic_lingering and not self._mic_started:
            self.gate.reset()
            return

        # Half-duplex guards before live audio: room audio must NEVER be streamed
        # to OpenAI Live during local TTS playback or hand-editing.
        if self.speaker is not None and self.speaker.speaking:
            if self._utter:
                # Speech already in flight when the answer began is genuinely the
                # user's. Commit it rather than dropping it on the floor.
                self._finalise()
            # Reset rather than leave it half-open: the pre-roll must not keep a tail of
            # Flow's own voice to prepend to whatever the user says next.
            self.gate.reset()
            self.echo_blocks += len(blocks)
            self._count_discarded_blocks(blocks, "speaking")
            return

        # The same half-duplex bargain, for the other reason someone can be at the
        # keyboard rather than at the microphone: whatever the room says while the user
        # types would be appended to the very text they are typing. Announced when it
        # starts and when it ends (`begin_edit`), because invariant 4 forbids a silent
        # deafness, not a deliberate one.
        if self.editing:
            self.gate.reset()
            self.echo_blocks += len(blocks)
            self._count_discarded_blocks(blocks, "editing")
            return

        # The live voice hears what Flow hears, half-duplex like the rest: while it
        # talks only a hold reaches it, so it never answers itself. Flow keeps
        # listening too, for its own commands (`LIVE_COMMANDS`: "go do it", "note that").
        if self._live_on():
            # Nothing here hushes the voice on what the gate hears. Tried for talking
            # freely, "you were mid-sentence when it started", and it silenced every
            # answer: in a room the gate hears, the gate is open nearly all the time,
            # so the voice was cut off at its first frames (the owner heard nothing).
            if self._holding:
                self.live.feed(self._held_turn(blocks))
            elif not self.live.talking:
                self.live.feed(blocks)
            if self.live.talking and not self._holding:
                if self._utter:
                    self._finalise()
                self.gate.reset()
                self.echo_blocks += len(blocks)
                self._count_discarded_blocks(blocks, "speaking")
                return

        epoch = getattr(self.history, "playback_epoch", None)
        if epoch is not self._block_epoch:
            self._block_epoch, self._eligible_blocks = epoch, 0
        for block in blocks:
            gap = hang_blocks
            if gap is not None and self._utter_sec() >= HANDSFREE_LONG_SEC:
                gap = min(gap, HANDSFREE_LONG_GAP)
            started, stopped = self.gate.push(block, hang_blocks=gap)
            self._heard_blocks += 1
            level = self.gate.last_level_db
            if self._heard_peak is None or level > self._heard_peak:
                self._heard_peak = level
                self._heard_peak_threshold = self.gate.last_threshold_db
            if self.gate.speaking:
                if not self._utter:
                    self._utter_playback = epoch
                if started:
                    # The gate could only open once it heard something loud, so the
                    # quiet head of that very word is already behind us. Take it back.
                    self._utter.extend(self.gate.take_preroll())
                    # Never replay pre-roll from before opt-in, even if it was
                    # needed by the recognizer for the start of the first word.
                    if len(self._utter) > self._eligible_blocks:
                        self._utter_playback = None
                self._utter.append(block)
                self._last_activity = time.perf_counter()
                # Neither of the two CLI states may be overwritten here. REFINING was
                # always excluded; ASKING was not, so speaking while a question was out
                # turned the pill green, and the answer landing then set IDLE — the
                # violet "still thinking" state vanished the moment the user said
                # anything, which is precisely when they most want to see it.
                if self.state not in (State.REFINING, State.ASKING):
                    self._set_state(State.LISTENING)
                # Bound the size and latency of each decode during continuous speech.
                if self._utter_sec() >= MAX_UTTERANCE_SEC:
                    self._finalise()
            elif stopped:
                self._finalise()
            self._eligible_blocks += 1

        if (
            self._trigger_pending is not None
            and self.gate.speaking
            and self._utter
            and self._utter_sec() > TRIGGER_MAX_SEC
        ):
            self._trigger_pending = None

        # A send trigger the partial decoder heard, once the speaker has stopped. The
        # utterance is spent here — no final, no hangover — because the final would be
        # a slower way of hearing the same word. See `TRIGGER_QUIET_BLOCKS`.
        if (
            self._trigger_pending is not None
            and self.gate.speaking
            and self._utter
            and getattr(self.gate, "quiet_blocks", 0) >= TRIGGER_QUIET_BLOCKS
        ):
            heard, self._trigger_pending = self._trigger_pending, None
            self._utter = []
            self._decoded_sec = 0.0
            self.gate.reset()
            cancel = getattr(self.worker, "cancel_partial", None)
            if callable(cancel):
                cancel()
            self._route(heard)
            return

        # Ask for a partial only when the worker is free. Combined with latest-wins,
        # this is what stops partial latency from drifting behind live speech.
        interval = HANDSFREE_PARTIAL_SEC if hang_blocks is not None else PARTIAL_MIN_GROWTH_SEC
        if (
            self.gate.speaking
            and self._utter
            and not self.worker.busy
            and self._utter_sec() - self._decoded_sec >= interval
        ):
            self._decoded_sec = self._utter_sec()
            if type(self.worker).submit_partial is DecodeWorker.submit_partial:
                self.worker.submit_partial(
                    list(self._utter),
                    Utterance(-1, np.empty(0, dtype=np.float32), self._capture_generation),
                )
            else:
                self.worker.submit_partial(np.concatenate(self._utter))

    def _hear_trigger(self, text: str) -> None:
        """A partial that reads as a whole send trigger, while the gate is still open.

        Remembered, not acted on: the speaker may not have finished — "boom" is also
        the first syllable of a sentence about boom boxes — so `_pump_audio` waits for
        `TRIGGER_QUIET_BLOCKS` of silence before spending the utterance on it. Anything
        that ends the utterance first (the hangover, a release, a pause) clears it, and
        the final decides as it always did.
        """
        if (
            not self.gate.speaking
            or not self._utter
            or not self.draft.text
            or self._utter_sec() > TRIGGER_MAX_SEC
        ):
            self._trigger_pending = None
            return
        if plan(text, self.draft.text, self.send_words).kind == "send_trigger":
            self._trigger_pending = text
        else:
            self._trigger_pending = None

    def _finalise(self) -> None:
        if not self._utter:
            return
        audio = np.concatenate(self._utter)
        self._utterance_id += 1
        record = Utterance(self._utterance_id, audio, self._capture_generation, self._utter_playback)
        self._sent.append(record)
        self._last_audio = audio
        # The send words are deliberately *not* handed to the decoder. Biasing toward
        # them made it produce them: 6 of 280 short clips decoded to exactly "boom" —
        # references "MM HMM", "UM", "YEAH THAT'S COOL" — and a whole-utterance match is
        # a Send. `flow/asr.py` carries the measurement. `_note_near_miss` below is the
        # part that survives, because it reads what the decoder said unprompted.
        self.worker.submit_final(audio, record)
        self._utter = []
        self._decoded_sec = 0.0
        self._trigger_pending = None

    def _pump_decodes(self) -> None:
        for result in self.worker.results():
            kind, text, elapsed, confidence, utterance = result[:5]
            decode = result[5] if len(result) > 5 else None
            self.diag.write("decode", route=kind, ms=round(elapsed * 1000))
            if utterance is not None and utterance.generation != self._capture_generation:
                if kind == "final" and text:
                    self._emit("note", "dropped what was said before the pause")
                continue
            if self.mode == DICTATE and kind in ("partial", "final") and text:
                text, decode = route_speech(text, decode, self.asr)
            if kind == "error":
                self._emit("error", text)
            elif kind == "partial_error":
                continue
            elif kind == "partial":
                # Only non-empty: a partial that clean.py filtered to nothing would
                # otherwise pop an empty bubble open on screen.
                if text:
                    self._emit("partial", self._dictation_text(text, decode))
                    self._hear_trigger(text)
            elif kind == "rescue":
                self._finish_rescue(text, utterance)
            elif text:
                previous = self._last_decode if self.can_rescue else None
                revision = self.draft.revision
                self._last_decode = decode
                self._route(text, confidence, record=utterance)
                # Before one handover several spoken appends may have reached
                # the same held draft. Keep the complete original for History.
                if previous and self.draft.revision == revision:
                    self._last_decode = previous  # e.g. a spoken send trigger
                elif previous and decode and self.can_rescue and self._last_append.record is utterance:
                    self._last_decode = {
                        key: (previous.get(key, "") + " " + decode.get(key, "")).strip()[:MAX_TEXT]
                        for key in ("heard", "corrected")
                    }
                    self._last_decode["word_scores"] = (
                        previous.get("word_scores", []) + decode.get("word_scores", []))[:4000]
            else:
                self._rejected_decode = decode
                # The utterance decoded to nothing — silence, noise, or a hallucination
                # that clean.py rejected. Without this the state machine stays on
                # LISTENING and the pill sits there green with nothing happening.
                self._after_draft_change()

    # -- routing -----------------------------------------------------------

    def _route(self, utterance: str, confidence: float | None = None,
               record: Utterance | None = None) -> None:
        """Decide what a completed utterance means, given whether a draft is held.

        `confidence` is recorded and nothing else. The router has always chosen between
        a local edit and a ~7 s CLI call without knowing how well the decoder heard the
        sentence it was choosing about — and the live sheet turned 2 of 33 spoken
        commands into garbled semantic instructions. A gate on this number was declined
        for want of a real distribution to set it from; this is where that distribution
        comes from. Default None so the callers that are not a decode (a replay, a test,
        a rescue) do not have to invent a reading.

        `record` is the utterance this text was decoded *from*, and it is what makes the
        rescue path honest: `_append_dictation` used to read `_last_audio`, a slot the next
        utterance overwrites, so a slow decode left the rescue pointing at somebody else's
        sound. Also None for the callers that are not a decode — a replay routes text that
        never had audio, and inventing an identity for it would be worse than admitting
        there is none.
        """
        if record is not None and record.generation != self._capture_generation:
            # Spoken before a pause the user chose. The draft on screen belongs to the
            # session they started afterwards, and folding an older utterance into it is
            # the same defect as the un-drained mic queue arriving by a slower road.
            self._emit("note", "dropped what was said before the pause")
            return
        # Consumed here, before any early return, and expired by age. The chip is
        # pressed *for the utterance the user is about to say*; leaving it set when
        # that utterance takes another path meant it silently applied to a later,
        # unrelated one — the user pressed Refine, said something that started a fresh
        # draft, and then a minute later had an ordinary sentence routed to the CLI.
        forced = self._take_force_next()

        # Traced at every exit rather than once at the top, because the kind is not
        # known until the branch is taken. A single call after the early returns is
        # what the first version did, and it left the commonest route of all — the
        # first sentence into an empty draft — recorded nowhere.
        def trace(kind: str) -> None:
            # Rounded: `avg_logprob` arrives with a dozen decimals and the fourth of
            # them cannot separate a decode that was heard from one that was guessed.
            # Only a real number is rounded, and anything else is passed on untouched
            # to be refused by the writer — `round()` on a string raises, and this runs
            # on the UI thread inside the router, where a diagnostics line that can
            # raise takes the commonest path in the app down with it.
            score = (round(confidence, 3) if isinstance(confidence, (int, float))
                     else confidence)
            self.diag.write("route", route=kind, chars=len(utterance), confidence=score)

        # The two thread verbs are the only commands that mean anything with an empty
        # draft — which is precisely the state Send leaves behind.
        thread_plan = plan(utterance, self.draft.text, self.send_words, mode=self.mode)
        if (self.mode == DICTATE and self.notes and thread_plan.kind == "append"
                and plan(utterance, self.draft.text, self.send_words).kind == "wrap"):
            thread_plan = Plan("wrap")
        if self._live_on():
            if thread_plan.kind not in LIVE_COMMANDS:
                # The voice heard it too, and answers it or hands it over: with the live
                # voice on, Flow listens only for its own commands. Words asking to be
                # shown the screen picture the window now, so the task the voice hands
                # over a moment later carries it (`_picture_if_asked`).
                trace("live")
                if not self.asking and self._ask_held is None:
                    self._picture_if_asked(utterance)
                return
            # A command for Flow, not a question for the voice: whatever it starts to
            # say about it is not heard.
            self.live.hush()
        if thread_plan.kind == "send_trigger":
            # Asked for, not done here. In dictate mode the paste belongs to the UI
            # thread, which is the only place that knows which window Send is aimed at —
            # so the trigger presses the same button the chip does, down to the refusals,
            # rather than growing a second Send that would have to be kept in step.
            trace("send_trigger")
            if thread_plan.op == "enter" and self.mode == CONVERSE:
                # Converse pastes nothing, so there is nothing for an Enter to submit.
                # Said rather than silently ignored: a suffix that sometimes does
                # something and sometimes does not, with no signal either way, is how a
                # user learns to distrust the one that does.
                self._emit("note", "converse mode - asking; nothing to submit here")
            self._emit("send", thread_plan.op)
            return
        self._note_near_miss(utterance)
        if thread_plan.kind == "recall":
            trace("recall")
            self._recall()
            return
        if thread_plan.kind == "take":
            # Also meaningful with an empty draft — which is precisely the state an
            # answer arrives into, since asking clears the question.
            trace("take")
            self.take_reply()
            return
        if thread_plan.kind == "followup":
            trace("followup")
            self._start_followup(thread_plan.payload, record, utterance)
            return
        if thread_plan.kind == "note":
            # P9. Meaningful with an empty draft for the same reason `take` is: an answer
            # arrives into one, and keeping the answer is what the verb is mostly for.
            trace("note")
            self.keep_note(thread_plan.payload)
            return
        if thread_plan.kind == "wrap":
            trace("wrap")
            self.wrap_up()
            return
        if thread_plan.kind == "handoff":
            trace("handoff")
            self.hand_off()
            return

        # Also only with an empty draft — which is the state a Type paste leaves — and
        # never over "that is dictation", pressed for the words about to be said.
        if not self.draft.text and forced != "append" and self._route_paste(utterance):
            trace("paste_fix")
            return

        if not self.draft.text:
            trace("append")
            self._append_dictation(utterance, record)
            self._after_draft_change()
            return

        if forced == "append":
            trace("append")
            self._append_dictation(utterance, record)
            self._after_draft_change()
            return

        # The same triggers as the thread pass above. Two `plan()` calls with different
        # arguments is how a renamed trigger word turned "boom" into a `send_trigger`
        # here that nothing handled, and `_escalate` then started a ~7 s CLI call on an
        # empty instruction.
        p = plan(utterance, self.draft.text, self.send_words, mode=self.mode)
        trace(p.kind)
        if forced == "edit" and p.kind == "append":
            # The user explicitly said "this is an instruction", so honour that over
            # the heuristic and let the CLI interpret whatever they asked for.
            p = type(p)("semantic", payload=utterance)

        if p.kind == "rescue":
            self.rescue_last_append()
            return
        if p.kind == "append":
            self._append_dictation(utterance, record)
        elif p.kind == "undo":
            # P8: an undo that lands straight on top of an append is the signature of
            # a command the router read as dictation. Recorded before the undo, since
            # undoing is what clears the evidence.
            if self.profile is not None and self._last_append is not None:
                self.profile.note_misroute(self._last_append.text)
            if not self.draft.undo():
                self._emit("note", "nothing to undo")
        elif p.kind == "local":
            was_speech = self._is_speech_origin()
            before = self.draft.text
            new, applied = apply_local(before, p)
            if applied:
                self.draft.set(new)
                self._keep_speech_origin(was_speech)
                # Repeated corrections are offered for review in the Dictionary.
                #
                # The case operations are in this list, and they are not an afterthought:
                # "capitalize sameer" is how people fix a name, it is item 3 on the
                # recording sheet, and it used to teach nothing at all because the plan
                # carries only a target and no payload.
                if self.profile is not None and p.op in LEARNABLE:
                    # Both sides come from the *texts*, not from the plan. "change
                    # sameer to Samir" is transcribed "change Samir to Samir" — the
                    # spoken target and payload are homophones, which is precisely why
                    # the correction was needed — so learning from the plan discards
                    # exactly the corrections worth learning. What left the draft is the
                    # model's own wrong reading; what arrived is the spelling wanted.
                    gone = removed_text(before, new).split(" … ")[0]
                    got = added_text(before, new).split(" … ")[0]
                    self.profile.learn_pair(gone, got or p.payload)
                self._emit("edit", describe_change(p, before, new))
            else:
                # Asked for something we could not do locally — escalate rather than
                # silently no-op, which would read as the app ignoring the user.
                self._start_refine(utterance)
                return
        elif p.kind == "send_trigger":
            # Unreachable via the pass above, which returns on it — kept because
            # `_escalate` is the `else` here, and a trigger arriving in it would spend
            # ~7 s of CLI on an empty instruction. That is not hypothetical: it is what
            # the second `plan()` call did while it was still using the default words.
            self._emit("send", p.op)
            return
        else:
            self._escalate(p, record)
            return

        self._after_draft_change()

    def undo_edit(self) -> bool:
        """Take back the edit the note above the draft is describing.

        The way back, beside the fact — the design pass asked for both in the same
        breath (decisions.md 2026-08-09): *the user needs the fact and the way back*. A
        note saying `changed “thursday” to “Tuesday”` is only half an answer if the only
        way to disagree with it is to say "undo" and hope the router hears that one
        correctly, which is precisely the situation somebody is in when a correction has
        just gone wrong.

        Not `_route`'s undo branch, deliberately, and the difference is what P8 learns.
        A *spoken* undo landing on an append is evidence the router read a command as
        dictation, so that path records a misroute. This is a button on a note about an
        edit Flow already made — there is no misreading to learn from, and counting one
        would teach the profile to distrust an opening the user never spoke.
        """
        if not self.draft.undo():
            self._emit("note", "nothing to undo")
            return False
        # The note described an edit that no longer stands.
        self._emit("note", "")
        self._after_draft_change()
        return True

    def recall(self) -> None:
        """P6: put the last sent prompt back, by button rather than by voice.

        The bubble's "Bring it back" chip after a Send, and the spoken "bring back my last
        prompt", are the same act and go down the same path deliberately — the second
        implementation is the one that would rot.
        """
        self._recall()

    def delivered(self, text: str, problem: str = "", copied: bool = False,
                  window: int | None = None, submitted: bool = False,
                  pinned: bool = False, local: str = "", handsfree_run=None) -> None:
        """A surface has kept the words in Flow or put `text` where the user was, or on the clipboard.

        The one door dictation takes into History, and it is the surfaces' to open
        because only they know the words left: `send()` hands text back and cannot tell
        a paste from a refusal, and in Refine the words that go are the panel's, sent by
        a button `send()` never sees. So both surfaces call this after every handover —
        paste, Lite's copy, or a paste Windows refused — and never for Paste last, which
        hands over something already kept.

        What it knows that they do not is where the words came from: text that is the
        last refine's result is kept as refined, with the words it was made from.

        `window` is a surface saying it pasted into that window with Type and can watch
        it — nothing typed, nothing clicked — so the words stay changeable by voice for
        a minute (decisions.md 2026-09-23, "Correcting a Type paste"). `submitted` is a
        paste Enter went in behind. Every other handover ends what was changeable.
        """
        handoff, self._playback_handoff = self._playback_handoff, None
        raw = text or ""
        text = raw.strip()
        if not text:
            return
        # `inject` says "not pasted: ..." for every refusal, and a warning ("your
        # clipboard held an image") for a paste that happened anyway; only the first is
        # a paste that did not land. A copy has no warnings: any problem is a failure.
        if local in ("kept", "inserted"):
            how = local
        elif copied:
            how = "not copied" if problem else "copied"
        elif (problem or "").strip().lower() == "cancelled":
            how = "cancelled"
        else:
            how = "not pasted" if "not pasted" in (problem or "") else "pasted"
        # While a destination is unavailable, each pause must preserve the
        # preceding unlanded words even when History is off. Keep individual
        # handovers intact for History, playback and the landing trace.
        kept_run = handsfree_run if how in ("kept", "not pasted") else None
        recovery = text
        if kept_run is not None and kept_run is self._kept_run and self._handed:
            recovery = self._handed[0] + " " + text
        self._handed = (recovery, time.time())
        self._kept_run = kept_run
        app = self.target_app if isinstance(self.target_app, str) else ""
        fields = {"app": "Flow" if local else app,
                  "words": len(text.split()), "how": how, "note": problem or ""}
        decode, self._last_decode = self._last_decode, None
        if decode and how == "pasted" and not submitted:
            self.recent_dictation = (text, time.monotonic())
        if decode:
            fields.update(heard=decode.get("heard", ""), corrected=decode.get("corrected", ""),
                          word_scores=decode.get("word_scores", []))
        # The trace's copy of the outcome (decisions.md 2026-11-24): `how` and a reason
        # *category*, never the note, which can quote a window title.
        self.diag.write("landed", how=how.replace(" ", "_"),
                        ok=how in ("pasted", "copied", "kept", "inserted"),
                        reason=_landing_reason(problem) if problem else None,
                        words=fields["words"], pinned=bool(pinned))
        refined, self._refined = self._refined, None
        # Handed over: whatever was on the panel has been sent.
        self._refine_open = False
        if refined is not None and refined["text"].strip() == text:
            corrected = decode.get("corrected", "") if decode else ""
            corrected = corrected or refined["heard"]
            fields.update(heard=refined["heard"], corrected=corrected,
                          outcome="refined", style=refined.get("style", self.refine_kind))
            entry = self.history.add(REFINED, text, cli=refined["cli"],
                                     secs=refined["secs"], **fields)
            self.egress.append(make_entry(REFINED, text, cli=refined["cli"],
                                          heard=refined["heard"], corrected=corrected))
        else:
            fields["outcome"] = ("cancelled" if how == "cancelled" else
                                 "kept_as_said" if self._refine_failed else "dictated")
            if self._refine_failed:
                fields["style"] = self.refine_kind
            if handoff and handoff[0] == raw and handoff[1] == self.draft.revision:
                fields["playback"] = self._dictation_audio(handoff[2])
            if handsfree_run is not None and how in ("pasted", "inserted", "kept", "not pasted") and fields["outcome"] == "dictated":
                fields["handsfree_run"] = handsfree_run
                if recovery != text:
                    # Save the same pending suffix Paste last offers in memory.
                    # It can span several pauses after the destination closes.
                    fields["last_phrase"] = len(recovery)
            entry = self.history.add(DICTATED, text, **fields)
        self._refine_failed = False
        landed = refined is not None and refined["text"].strip() == text
        self._track_paste(raw, how, window, submitted,
                          entry["id"] if isinstance(entry, dict) else "",
                          heard=refined["heard"] if landed else "",
                          kind=self.refine_kind if landed else "")

    # -- correcting a Type paste --------------------------------------------------

    def _corrects_pastes(self) -> bool:
        """Whether what this mode pastes can be changed by voice afterwards: Type's
        words, and a Refine where it lands in the window (`refine_lands`). Never an
        Ask - nothing of it is pasted."""
        return self.mode == DICTATE or (self.mode == REFINE and self.refine_lands is True)

    def _track_paste(self, text: str, how: str, window, submitted: bool,
                     entry: str, heard: str = "", kind: str = "") -> None:
        """Keep a Type paste changeable, on top of the ones before it in that window —
        or say why nothing is changeable any more. The words kept are the ones sent,
        spaces and all: they are what the Backspaces will have to count.

        `heard` is the dictation a landed Refine was written from. Kept beside it so a
        second request ("make it an email") is written from the words as said and not
        from the first rewrite - two models' choices do not compound."""
        why = ("it was copied, not pasted" if how in ("copied", "not copied")
               else "it did not paste" if how != "pasted"
               else "it went in with Enter" if submitted
               else (piece_unfit(text, self.target_app) if heard else paste_unfit(text))
               or ("that paste can't be changed"
                   if not window or not self._corrects_pastes() else ""))
        if why:
            self._end_paste_run(why)
            return
        now = time.time()
        run = self.paste_run
        if run is not None and run.window == window:
            run.pastes.append(Pasted(text, entry=entry, heard=heard, kind=kind))
            del run.pastes[:-CORRECT_STACK]
            run.at = now
        else:
            self._paste_run = PasteRun(window=window, at=now,
                                       pastes=[Pasted(text, entry=entry, heard=heard,
                                                      kind=kind)])
        self._paste_fix = None

    @property
    def paste_run(self) -> PasteRun | None:
        """The Type pastes a spoken correction can still change, or None. Expires here,
        so every reader agrees about the minute.

        Except a Refine landing, which is a piece (decisions.md 2026-11-24): a piece ends
        on the user's own edit, another window, another style or "done", **never on a
        timer** - the surface's watch on keys, clicks and the window in front is what
        keeps a late replacement safe, and a minute is how long somebody thinks."""
        run = self._paste_run
        if (run is not None and not (run.pastes and run.top.heard)
                and time.time() - run.at > CORRECT_WINDOW_SEC):
            self._end_paste_run("it was over a minute ago")
            return None
        return run

    def end_paste_run(self, why: str) -> None:
        """A surface saw what makes the pastes unchangeable — a key typed, a click,
        another window in front. `why` finishes "nothing to take back - "."""
        if self._paste_run is not None:
            self._end_paste_run(why)

    def join_paste(self, text: str, window) -> str:
        """`text` as the next Type paste into `window` should carry it: with a space in
        front when it continues Flow's own last paste there (decisions.md 2026-09-23,
        "Type pastes in a row get their space").

        Type used to paste two holds as "Hello there.How are you?" — each paste is a
        draft of its own, and a draft never starts with a space. A changeable paste is
        the one place Flow knows what is in front of the caret: its own words, with
        nothing typed or clicked since. Anywhere else it cannot know, and adds nothing.
        No space where the two already meet — a space or a line break on either side —
        nor where they join: punctuation that belongs to the word before it
        (`_JOINS_LEFT`), or a paste that ends in a bracket, a hyphen or a slash
        ("well-" then "known").
        """
        run = self.paste_run
        if (run is None or run.window != window or not self._corrects_pastes()
                or not text or not run.pastes):
            return text
        before = run.top.text
        if (not before or before[-1].isspace() or text[0].isspace()
                or text.startswith(_JOINS_LEFT) or before.endswith(_JOINS_RIGHT)):
            return text
        joined = " " + text
        if self._playback_handoff and self._playback_handoff[0] == text:
            self._playback_handoff = (joined, *self._playback_handoff[1:])
        return joined

    def _end_paste_run(self, why: str) -> None:
        fix, self._paste_fix = self._paste_fix, None
        self._paste_run = None
        self._paste_ended = why
        if fix is None:
            return
        # A change was on its way into the window when the window stopped being
        # Flow's to change. Said, both ways: this was a silent return, so a rewrite
        # somebody had waited twelve seconds for vanished when they clicked back into
        # their work. A rewrite is kept as what Paste last pastes.
        if fix.heard and fix.after.strip():
            self._handed = (fix.after.strip(), time.time())
            self._emit("note", f"rewritten, but {why} - Paste last has it")
        else:
            self._emit("note", f"nothing to change - {why}")

    def _route_paste(self, utterance: str) -> bool:
        """A correction said into an empty draft, about the Type pastes before it.

        True when the utterance was taken as one — made, or refused out loud — and must
        not become dictation; False lets it be the dictation it may well be. The grammar
        is the draft's own (`edits.plan`, with the newest paste as the draft), stricter
        in two places because a change here lands in another program:

        - **Undo only as the whole utterance** (`edits.whole_undo`). In a draft "never
          mind the weather" costs one undo of words still on screen; here it would take
          text out of somebody's message. "Scratch that" undoes the last change made to
          the newest paste, then the paste itself, then the one before it.
        - **Only a change whose words are there.** A "change X to Y" with no X in the
          newest paste is pasted as the words it is, the draft's own rule with an empty
          draft — and "scratch that" takes it back.

        With nothing changeable, the bare verbs — "scratch that", "delete the last
        word", "that was a command" — are refused out loud rather than pasted: nobody
        dictates them as prose, and a paste of them is the defect this exists to end.
        """
        if not self._corrects_pastes():
            return False
        if self.mode == REFINE and _DONE.match(utterance or "") and self.end_piece():
            return True
        run = self.paste_run
        asked = kinds.wanted(utterance)
        if asked is not None:
            # "Make it an email", "polish that", "make it shorter" - said about the
            # words Flow just pasted. Before the draft's own grammar, which reads the
            # same sentences as a rewrite of a *draft* and, finding none, would let
            # them be pasted as the words they are.
            self._restyle_paste(run, asked)
            return True
        p = plan(utterance, run.top.text if run is not None else "", self.send_words)
        if p.kind == "local" and p.op == "break" and self.mode != DICTATE:
            # In Refine a break is not a keystroke to hold for the next words: the next
            # words go to the CLI, which lays the text out itself.
            return False
        if p.kind == "local" and p.op == "break":
            # "New paragraph" is neither a change to a paste nor words: it is the break
            # itself, and it goes in with the words said next — a draft of nothing but
            # a break is never pasted on its own. Said, because until then nothing on
            # screen moves. It used to be pasted as the two words.
            self.draft.set(p.payload)
            self._after_draft_change()
            what = "new paragraph" if p.payload == "\n\n" else "new line"
            self._emit("edit", f"{what} - it goes in with your next words")
            return True
        undo = whole_undo(utterance)
        if run is None:
            if undo or p.kind == "rescue" or (p.kind == "local" and p.op == "delete_last"):
                self._emit("note", f"nothing to take back - {self._paste_ended}")
                return True
            return False
        top = run.top
        if undo:
            if top.before:
                back = top.before[-1]
                self._fix_paste(run, "undo", back,
                                describe_change(Plan("undo"), top.text, back))
            else:
                self._fix_paste(run, "back", "", f"took back “{_quoted(top.text)}”")
            return True
        if p.kind == "rescue":
            # The newest paste was a command read as dictation, and the fix that can
            # be made is to take it back out. Re-reading it against the paste under it
            # would route exactly as it did the first time — same words, same text —
            # so the one thing left to do with it is to say it differently.
            self._fix_paste(run, "back", "", f"took back “{_quoted(top.text)}”")
            return True
        if p.kind != "local":
            return False
        new, applied = apply_local(top.text, p)
        if not applied or new == top.text:
            self._emit("note", "nothing to change in what was just pasted")
            return True
        if not new.strip():
            self._fix_paste(run, "back", "", f"took back “{_quoted(top.text)}”")
            return True
        if not paste_fits(new):
            why = paste_unfit(new).replace("it ", "the result ", 1)
            self._emit("note", f"nothing to change - {why}")
            return True
        pair = None
        if p.op in LEARNABLE:
            # The draft path's own reading: both halves from the texts, not the plan.
            gone = removed_text(top.text, new).split(" … ")[0]
            got = added_text(top.text, new).split(" … ")[0]
            pair = (gone, got or p.payload)
        self._fix_paste(run, "change", new, describe_change(p, top.text, new), pair=pair)
        return True

    def _restyle_paste(self, run: PasteRun | None, asked: str) -> None:
        """Have the agent CLI rewrite the newest Type paste, to replace it where it is.

        **The rewrite is asked for after the words have landed, and that order is the
        design** (decisions.md 2026-11-22, "The pill is an indicator"). Refine used to
        be a mode entered before speaking: the words went to the CLI instead of the
        page, a panel held them, and a second action sent them on. Asked for afterwards,
        none of that exists. The words are on the page the moment they are said, the
        rewrite is one more sentence ("make it an email"), and a CLI that is slow,
        missing or wrong costs nothing - what was said is still there, unchanged.

        `asked` is `kinds.wanted`'s answer: a kind, `AUTO` for "polish that" (the window
        decides, as it does for Refine), or an instruction to pass on ("make it
        shorter").

        Every refusal is said, the rule the bare verbs follow in `_route_paste`: nobody
        dictates "make it an email" as prose, and pasting it would be the defect.
        """
        if run is None:
            self._emit("note", f"nothing to rewrite - {self._paste_ended}")
            return
        if self._refine_op is not None:
            self._emit("note", "still rewriting - one moment")
            return
        if not self._provider(chat=False):
            self._emit("note", "nothing to rewrite with - that needs claude or codex, "
                               "see Flow Home, Models")
            return
        top = run.top
        source = (top.heard or top.text).strip()
        if not source:
            self._emit("note", "nothing to rewrite - the last paste is empty")
            return
        self._restyle = (run, top, top.text, "")
        if kinds.valid(asked) or asked == kinds.AUTO:
            kind = asked if kinds.valid(asked) else self.kind_here()
            self._start_refine("", text=source, polish=True, kind=kind)
        else:
            # A named change: the words as they stand, and the instruction as said.
            self._start_refine(asked, text=top.text.strip())

    def open_piece(self) -> PasteRun | None:
        """The piece a Refine hold would add to, or None (decisions.md 2026-11-24).

        A piece is a Refine landing that is still Flow's to change: nothing typed or
        clicked since, the same window, inside the minute - the paste run's own rules -
        and written in the style that applies here now, so changing style starts a new
        one. Only where a Refine lands in the window; the panel flow says more its own
        way.
        """
        if self.mode != REFINE or self.refine_lands is not True or self.refine_says_more:
            return None
        run = self.paste_run
        if run is None or not run.pastes:
            return None
        top = run.top
        if not top.heard or not top.kind or top.kind != self.kind_here():
            return None
        return run

    def _grow_piece(self, words: str) -> bool:
        """Add `words` to the open piece: rewrite everything said for it so far as one
        text, to replace what landed before. False when there is no piece to add to, and
        the words are a new Refine.

        The CLI is handed the words as said across every hold, never the last rewrite:
        two models' choices do not compound, and a correction said in the second hold
        ("actually make it Wednesday") is applied to the whole rather than appended.
        """
        run = self.open_piece()
        if run is None:
            return False
        if self._refine_op is not None:
            self._emit("note", "still rewriting - one moment")
            return True
        top = run.top
        source = f"{top.heard.strip()} {words.strip()}".strip()
        self._restyle = (run, top, top.text, source)
        self._start_refine("", text=source, polish=True, kind=top.kind)
        return True

    def end_piece(self) -> bool:
        """"Done": the open piece is finished, and the next Refine starts a new one."""
        if self.open_piece() is None:
            return False
        self._end_paste_run("you said it was done")
        self._emit("note", "done - the next Refine starts a new piece")
        return True

    def rewrite_last(self, style: str | None = None) -> None:
        """The rewrite shortcut: "polish that", pressed instead of said.

        The same request by the same road (`_restyle_paste`), with the same refusals
        said out loud - for the room where nobody says a command aloud, and because a
        thing that can only be asked for by voice cannot be found by looking. The
        window decides what it is written as, as it does for a spoken "polish that".

        Not while words are being said. What it would rewrite is the paste before
        them, and a rewrite landing under a sentence in progress is two things
        changing one window at once.
        """
        if self.state == State.LISTENING:
            self._emit("note", "still listening - rewrite once the words are in")
            return
        if style is not None and not kinds.valid(style):
            self._emit("note", "that style is no longer available")
            return
        self._restyle_paste(self.paste_run, kinds.AUTO if style is None else style)

    def _restyled(self, revised: str | None, note: str, skipped: tuple) -> None:
        """The answer to `_restyle_paste`: replace the paste, or say why it stands.

        Three ways the text on the page can have stopped being the text that was sent,
        and each ends the same way - **nothing in the window is touched**, and the
        rewrite is kept as what Paste last pastes, so six seconds of somebody's wait is
        not thrown away. The surface checks the keyboard and the foreground again
        before it sends a key (`CompactPill._pump_retype`); this checks what only the
        session knows.
        """
        (run, top, was, grown), self._restyle = self._restyle, None
        polish = self._refine_polish
        style = kinds.get(self.refine_kind)
        if revised is None:
            if grown:
                # A piece that could not grow: the earlier text stands, and the new
                # words go in as said, after it - the release's own fallback, which the
                # surface makes on this exact line (`CompactPill._land`).
                self._emit("error", f"refine failed ({note}) - draft unchanged")
                return
            # The best failure there is: nothing was ever taken away to put back.
            self._emit("error", f"could not rewrite that ({note}) - your words are "
                                f"unchanged")
            return
        if (not self._corrects_pastes() or run is not self._paste_run
                or run.top is not top or top.text != was):
            self._handed = (revised.strip(), time.time())
            why = ("you switched modes" if not self._corrects_pastes()
                   else self._paste_ended if self._paste_run is None
                   else "the text moved on")
            self._emit("note", f"rewritten, but {why} - Paste last has it")
            return
        if revised.strip() == top.text.strip():
            # It came back as it went. Said, and the window left alone: taking the
            # words out to put the same words in is keys sent into somebody's program
            # for nothing, and a strip that claimed a rewrite would be a lie.
            self._emit("note", "nothing to change - it already reads well")
            return
        done = style.tag if polish else "rewritten as asked"
        if skipped:
            done += f" (via {note})"
        heard = grown or top.heard or was
        before = top.text
        k = self._common_prefix_end(before, revised)
        self._paste_fix = PasteFix(run=run, kind="change", remove=before[k:],
                                   insert=revised[k:], after=revised, note=done,
                                   heard=heard)
        self._emit("retype", done)

    @staticmethod
    def _split_cluster(s: str, k: int) -> bool:
        if k <= 0 or k >= len(s):
            return False
        ch = s[k]
        if s[k - 1] == "\r" and ch == "\n":
            return True
        if s[k - 1] == "\u200d":
            return True
        return bool(unicodedata.combining(ch)) or ch in "\u200d\ufe0e\ufe0f"

    @classmethod
    def _common_prefix_end(cls, before: str, after: str) -> int:
        """Common prefix length that does not split \\r\\n, combining marks, or ZWJ clusters."""
        k = 0
        limit = min(len(before), len(after))
        while k < limit and before[k] == after[k]:
            k += 1
        while k > 0 and (cls._split_cluster(before, k) or cls._split_cluster(after, k)):
            k -= 1
        return k

    def _fix_paste(self, run: PasteRun, kind: str, after: str, note: str, *,
                   pair: tuple[str, str] | None = None) -> None:
        """Hand a surface the change: only the tail after the text the two versions
        share is taken back and retyped, so the fewest keys go in."""
        before = run.top.text
        k = self._common_prefix_end(before, after)
        self._paste_fix = PasteFix(run=run, kind=kind, remove=before[k:],
                                   insert=after[k:], after=after, note=note, pair=pair)
        self._emit("retype", note)

    def take_paste_fix(self) -> PasteFix | None:
        """The change a `retype` event announced, for the surface to make. None when
        the pastes stopped being changeable while it waited."""
        fix, self._paste_fix = self._paste_fix, None
        if fix is not None and fix.run is not self._paste_run:
            return None
        return fix

    def paste_fixed(self, fix: PasteFix, problem: str = "") -> None:
        """The surface made the change, or `problem` says why not.

        A change that did not go in ends the run: Windows reports how many keys it
        took, never which, so the window may hold part of it and nothing Flow counts
        from here would be true. One that did goes into History and Paste last as the
        words now stand — a paste taken back stays in History, marked, and stays what
        Paste last pastes, which is the way back from a "scratch that" said by mistake.
        """
        run = fix.run
        if run is not self._paste_run:
            return
        if fix.heard:
            # A rewrite replacing a landing - a piece grown, "polish that" - is a
            # handover too, and the trace says how it went (decisions.md 2026-11-24).
            self.diag.write("landed", how="not_replaced" if problem else "replaced",
                            ok=not problem,
                            reason=_landing_reason(problem) if problem else None,
                            words=len((fix.after or "").split()))
        if problem:
            self._end_paste_run("the last change did not go in")
            return
        top = run.top
        now = time.time()
        if fix.kind == "back":
            run.pastes.pop()
            self.history.revise(top.entry, how="taken back")
            if not run.pastes:
                self._end_paste_run("it was taken back")
        else:
            if fix.kind == "undo":
                top.before.pop()
            else:
                top.before.append(top.text)
            top.text = fix.after
            if fix.heard:
                top.heard = fix.heard
            self.history.revise(top.entry, text=top.text.strip(),
                                words=len(top.text.split()),
                                how="pasted, then changed" if top.before else "pasted")
            self._handed = (top.text.strip(), now)
            if fix.heard and piece_unfit(top.text, self.target_app):
                # An email has a greeting and paragraphs, and a count of Backspaces
                # cannot be trusted across that many line breaks (`CORRECT_MAX_BREAKS`).
                # It went in; what ends here is the promise that "scratch that" can
                # take it out again, and the reason is kept so the refusal can say it.
                # The way back that does exist is the window's own undo, and this is
                # the moment to say so - not after "scratch that" has been refused.
                self._emit("edit", fix.note if kinds.is_terminal(self.target_app)
                           else f"{fix.note} - {kinds.UNDO_HINT}")
                self._end_paste_run(piece_unfit(top.text, self.target_app))
                return
            if fix.pair is not None and self.profile is not None:
                # P8, as for a spoken correction in a draft — and saved now, because no
                # Send is coming to commit it.
                self.profile.learn_pair(*fix.pair)
                self._request_save()
        if self._paste_run is run:
            run.at = now
        self._emit("edit", fix.note)

    def recovered_handoff(self, text: str) -> None:
        """After Paste last, subsequent pauses should not replay recovered text."""
        if self._handed and self._handed[0] == text:
            self._kept_run = None

    def _invalidate_rescue(self) -> None:
        self._post_hoc = None
        self._pending_rescue = None

    def clear_draft(self) -> str:
        """Clear the draft and invalidate any pending post-hoc rescue or refine state."""
        self._post_hoc = None
        self._pending_rescue = None
        self._refine_failed = False
        self._last_append = None
        self._settled_at = None
        text = self.draft.clear()
        self._after_draft_change()
        return text

    @property
    def last_handed(self) -> str:
        """What Paste last pastes: the newest thing a Send handed over.

        This launch's, from memory; after a restart, the newest kept entry — so Paste
        last survives a quit exactly when somebody chose to keep history, and not
        otherwise.
        """
        if self._handed is not None:
            return self._handed[0]
        newest = getattr(self.history, "newest", None)
        if not isinstance(newest, dict):
            return ""
        length = newest.get("last_phrase", 0)
        return newest["text"][-length:] if length > 0 else newest["text"]

    def _recall(self) -> None:
        """P6: put the last sent prompt back in the draft."""
        last = self.thread.last
        if not last:
            self._emit("note", "nothing sent yet")
            return
        self._post_hoc = None
        self._pending_rescue = None
        if self.draft.text:
            # Never silently discard what is on screen to make room for history.
            self.draft.append(last)
        else:
            self.draft.set(last)
        self.following_up = True
        self._emit("note", "brought back the last prompt")
        self._after_draft_change()

    def _note_near_miss(self, utterance: str) -> None:
        """Say when something almost was the send word, and never act on it.

        Root 5's second half. The trigger fails every voice but the owner's *silently*:
        the match is exact whole-utterance equality, so a miss lands in the draft as
        text and the user's evidence that the feature exists at all is that nothing
        happened. The reference shares this flaw — an unrecognised spoken command types
        itself, quietly — and this note is the one point where Flow is better than it.

        **Notify, never execute.** Letting edit distance fire a send is a standing
        refusal: a send is irreversible in dictate mode (it pastes into somebody else's
        window and presses nothing back), and the whole grammar is built on the
        asymmetry that a wrong *edit* costs one undo while a wrong *send* costs a
        paragraph in a stranger's terminal. So the exact-match rule stands untouched and
        this only speaks.

        Two words at most, because that is the shape a trigger has. A longer utterance
        that happens to score is a sentence, not a mis-heard word.
        """
        if len(utterance.split()) > 2:
            return
        best, word = 0.0, ""
        for configured in self.send_words:
            score = similarity(utterance, configured)
            if score > best:
                best, word = score, configured
        if best < NEAR_MISS_SIMILARITY or not word:
            return
        self.diag.write("route", route="near_miss")
        self._emit("note", f"that sounded like “{word}”, which sends the draft — "
                           f"say it on its own if that is what you meant")

    @property
    def send_words(self) -> tuple[str, str]:
        """The two spoken triggers: (Send, Send-then-Enter).

        From the profile when there is one, and from the shipped defaults otherwise —
        `--no-profile` has to keep working, and so does a first run.
        """
        if self.profile is None:
            return (SEND_WORD, SEND_ENTER_WORD)
        return (getattr(self.profile, "send_word", SEND_WORD),
                getattr(self.profile, "send_enter_word", SEND_ENTER_WORD))

    @property
    def workspace(self) -> str | None:
        """The project a converse question is asked from, as this session resolved it.

        Read by the generated help sheet, which has to name the workshop the CLI is
        actually being run in. Re-deriving it from the profile would be wrong on the one
        run where it matters: `--cwd` wins over the stored value and never reaches the
        file, so a sheet that consulted `profile.workspace` would print a path this
        session is not using.
        """
        return self._refine_cwd

    def _workspace_leaf(self) -> str:
        """The workspace's own name, cut to WORKSPACE_LEAF_MAX. "" when none is set."""
        if not self._refine_cwd:
            return ""
        # A drive root has an empty `.name`; the path itself is the only name it has.
        leaf = Path(self._refine_cwd).name or self._refine_cwd
        if len(leaf) > WORKSPACE_LEAF_MAX:
            leaf = leaf[: WORKSPACE_LEAF_MAX - 1] + "…"
        return leaf

    def set_workspace(self, path: str | None) -> bool:
        """Switch the project questions are asked from, mid-session. True if it moved.

        A workspace switch is a topic switch (decisions.md "Workspace grounding"):
        the thread is cleared and the note says both things in one line, because
        carrying one project's conversation into another project's grounding is the
        contamination the switch exists to end. The refusals are the honest edges,
        each with its own sentence:

        - the **same** workspace, by path identity rather than spelling, is a no-op —
          the one tap that clears a conversation is one that changes the ground;
        - a folder that is **gone** is refused with the reason and switches nothing —
          `resolve_workspace`'s stale-path honesty, at the menu instead of startup;
        - an **ask in flight** refuses the way send() does: `_pump_ask` records the
          answer as a turn and its op id would still match, so the old project's
          reply would land as the first turn of the new project's thread.

        The draft is deliberately untouched (R5): the words are the user's, whatever
        ground they stand on. Persisted like the trigger word — on the tap, because a
        choice made just before closing the app is still a choice — and a save that
        fails is said, since next launch would then ground the old project, which is
        exactly the trap this exists to end.
        """
        path = (path or "").strip() or None
        if path_key(path) == path_key(self._refine_cwd):
            return False
        if path is not None and not Path(path).is_dir():
            self.diag.write("workspace", ok=False, reason="missing")
            self._emit("note", f"workshop: {path} no longer exists - keeping "
                               f"{self._workspace_leaf() or 'no workspace'}")
            return False
        if self._ask_op is not None or self._ask_held is not None:
            self._emit("note",
                       "still waiting on the last answer - switch after it lands")
            return False
        self._refine_cwd = path
        self.thread.clear()
        self._new_exchange()
        self.diag.write("workspace", ok=True)
        self._emit("note",
                   f"workshop: {self._workspace_leaf() or 'not set'} — new conversation")
        if self.profile is not None:
            self.profile.workspace = path
            if path is not None:
                self.profile.note_workspace(path)
            if not self.profile.save():
                self._emit("note", f"could not save {self.profile.path} - "
                                   "the switch lasts this session only")
        return True

    def _keep_history(self) -> bool:
        return bool(self.profile is not None and getattr(self.profile, "history", None) not in (None, "", "off"))

    def is_workspace_trusted(self, path: str | None = None) -> bool:
        """Return True if *path* (or current workspace) is explicitly trusted."""
        target = self._refine_cwd if path is None else path
        if not isinstance(target, str) or not target.strip() or "\x00" in target:
            return False
        raw = target.strip()
        if not os.path.isabs(raw):
            return False
        if self.profile is not None:
            return self.profile.is_workspace_trusted(raw)
        key = path_key(os.path.realpath(raw))
        return bool(key and key in self._trusted_workspaces)

    def set_workspace_trusted(self, path: str, trusted: bool) -> bool:
        """Trust or untrust an absolute workspace path locally."""
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            return False
        raw = path.strip()
        if not os.path.isabs(raw):
            return False
        if self.profile is not None:
            changed = self.profile.set_workspace_trusted(raw, trusted)
            if changed:
                self.profile.save()
            return changed
        key = path_key(os.path.realpath(raw))
        if not key:
            return False
        if trusted:
            if key in self._trusted_workspaces:
                return False
            self._trusted_workspaces.add(key)
            return True
        if key not in self._trusted_workspaces:
            return False
        self._trusted_workspaces.remove(key)
        return True

    @property
    def can_take_reply(self) -> bool:
        """True when there is an answer on screen to move into the draft."""
        return bool(self.reply)

    def take_reply(self) -> bool:
        """P9's promised verb: the answer becomes the thing Send hands over.

        The workshop loop — discuss, refine, send the good version to the terminal —
        dead-ended here. `send()` hands over the *draft*, and the refined prompt is in
        the *reply*, so the only way across was to re-type it.

        **Replace, never append.** An answer is a whole thing, and gluing it onto a
        half-written question makes a third thing nobody asked for. `_recall` appends
        because a recalled prompt is *more of the same request*; this is not that. Undo
        is what makes replacing safe, and the note names what was displaced.
        """
        if self.editing:
            self._emit("note", "finish or cancel the edit first")
            return False
        if not self.reply:
            self._emit("note", "no answer to take yet")
            return False
        # Reaching for the text is "I have what I need" — the same interrupt Clear uses.
        self.stop_speaking()
        self._post_hoc = None
        self._pending_rescue = None
        self._refine_failed = False
        displaced = self.draft.text
        self.draft.set(self.reply)
        # Staying in converse would make the next Send re-ask Flow's own answer back at
        # the CLI, which is the confusion this verb exists to remove. The flip is said
        # out loud because it changes what the button under the user's cursor does.
        was = self.mode
        self.mode = DICTATE
        if was != DICTATE:
            self._emit("mode", DICTATE)
        self._emit(
            "note",
            ("took the answer - Send now pastes it" if not displaced
             else "took the answer, replaced the draft - Send now pastes it "
                  "(one undo brings your text back)"),
        )
        self.diag.write("take", chars=len(self.reply), mode=was)
        # Deliberately *not* `_after_draft_change()`. That is what settles a draft, and a
        # settled converse draft is what the countdown fires on — so the whole guard
        # would be the trap it exists to prevent: converse auto-asking Flow's own answer
        # straight back at the CLI. A taken draft is not an utterance somebody finished.
        self._settle_state()
        self._settled_at = None
        self._emit("draft", self.draft.text)
        return True

    def keep_note(self, text: str = "", question: str = "") -> bool:
        """P9: file something worth keeping. True when a note was actually kept.

        Two callers, two meanings, and the argument is which one:

        - **`text` given** — the speaker dictated the note. Kept as it was said, with no
          question above it, because it stands on its own.
        - **`text` empty** — the bare verb, which keeps *the exchange on screen*: the
          answer and the question that produced it. That pairing is the whole value. An
          answer filed without its question reads a week later as an assertion from
          nowhere, and the question is the thing somebody scanning the file navigates by.

        `question` is Flow Home's third meaning: an earlier answer on the Conversations
        page, kept with the question it answered — the exchange somebody pointed at,
        rather than the one that happens to be on the pill.

        Refuses out loud rather than quietly doing nothing, the way `send()` does: a verb
        that sometimes works and sometimes is silent is one people stop trusting.
        """
        text = (text or "").strip()
        question = (question or "").strip()
        if not text:
            if not self.reply:
                self._emit("note", "nothing to keep yet - ask something first")
                return False
            text, question = self.reply, self._last_question
        dropped = self.notes.add(
            text, question=question, workspace=self._workspace_leaf()
        )
        n = len(self.notes)
        self.diag.write("note", kept=n, chars=len(text), exchange=bool(question))
        self._emit("note", f"kept - {n} note" + ("" if n == 1 else "s")
                   + " so far, say \"wrap up\" for the file")
        #: The compact surface's half of the notes loop (one-surface.md step 4). It says
        #: "kept" on the strip where this surface says the whole sentence above, because a
        #: wordless strip has no room for a sentence and this is the only proof the user
        #: gets that a file was written somewhere. `dropped` is deliberately not repeated
        #: here — it has its own `note` below, and two events for one fact is how a
        #: surface ends up showing it twice.
        self._emit("kept", "")
        if dropped:
            # P2's rule, extended from dropped speech to dropped notes: it may happen,
            # it may not happen unexplained. Said second so the confirmation lands first.
            self._emit("note", f"the oldest {dropped} fell off - the buffer is full")
        return True

    def wrap_up(self, pill: bool = True) -> bool:
        """P9: the kept notes as one document, on screen and — with a workspace — on disk.

        `pill=False` is Flow Home's Wrap up: the document is the page's to show, so it
        arrives as an `answer` rather than a `reply` and the pill's panel stays down.

        **On screen always, and through the reply.** The conversation card already draws
        an answer, already carries Copy and Use this, and `take_reply` already moves one
        into the draft. Routing the document through the same slot means the notes are
        copyable and pasteable the moment they exist, with no new surface and no second
        rendering to keep in step.

        **A file only where the user already pointed Flow.** With no workspace there is
        no folder this app has any business choosing on somebody's behalf, so the notes
        stop at the screen and the note says so — which is Lite's answer to the same
        question (the last inch is the clipboard) rather than a degraded version of it.

        **The buffer is cleared only on success**, and never on a failed write: a full
        disk must cost a retry, not the notes.
        """
        held = self.notes.all
        if not held:
            self._emit("note", 'nothing kept yet - say "keep note" after an answer')
            return False
        leaf = self._workspace_leaf()
        doc = render_notes(held, workspace=leaf)
        where = self._refine_cwd
        if where:
            try:
                path = write_notes(doc, where)
            except OSError as exc:
                self.diag.write("wrap", ok=False, kept=len(held))
                self._emit("error", f"could not write the notes ({exc}) - "
                                    "they are still kept")
                return False
            self._emit("reply" if pill else "answer", doc)
            self.reply = doc
            self.wrapped_to = str(path)
            self._emit("note", f"{len(held)} note"
                       + ("" if len(held) == 1 else "s") + f" written to {path}")
            #: The file's leaf name and nothing else (one-surface.md step 4). The strip is
            #: 400 px and the full path is a sentence; the leaf is the part a person
            #: recognises when they go looking for the file, and the `note` above carries
            #: the whole thing for anybody who needs to read it.
            self._emit("kept", path.name)
        else:
            self._emit("reply" if pill else "answer", doc)
            self.reply = doc
            self.wrapped_to = ""
            self._emit("note", f"{len(held)} note"
                       + ("" if len(held) == 1 else "s")
                       + " on screen - Copy takes them (no workspace set, so no file)")
            #: No workspace means no file, and the strip says the same thing in the same
            #: word rather than inventing a name — "kept" with no leaf is honest here in a
            #: way that a made-up one would not be.
            self._emit("kept", "")
        self.diag.write("wrap", ok=True, kept=len(held), wrote=bool(where))
        self.notes.clear()
        return True

    def _start_followup(self, rest: str, record: Utterance | None = None, raw: str = "") -> None:
        """P6: the next thing said continues the thread rather than starting over."""
        if not self.thread.last:
            # Nothing to follow, so this is just dictation — keep the full utterance
            # intact instead of stripping opening words like "also" or "follow up".
            text = raw or rest
            if text:
                self._append_dictation(text, record)
            self._emit("note", "nothing sent yet - treating that as dictation")
            self._after_draft_change()
            return
        self.following_up = True
        if rest:
            self._append_dictation(rest, record)
        self._emit("note", f"following up on {len(self.thread)} sent")
        self._after_draft_change()

    @property
    def recent(self) -> list[tuple[str, str]]:
        """The Recent menu's contents, newest first. In memory, never on disk."""
        return list(reversed(self._recent))

    def _remember_recent(self, role: str, text: str) -> None:
        """One entry, deduped against the one before it.

        The dedupe is not tidiness: a question is remembered when it is asked and the
        same words are already in the ring as the dictation they were built from, so
        without it every converse turn would fill two slots with one sentence.
        """
        text = text.strip()
        if not text or (self._recent and self._recent[-1] == (role, text)):
            return
        if self._recent and self._recent[-1][1] == text:
            # Same words, new role — the dictation just became a question. Replace
            # rather than append, so the ring holds one entry per thing that happened.
            self._recent[-1] = (role, text)
            return
        self._recent.append((role, text))

    def _dictation_text(self, text: str, decode: dict | None) -> str:
        """Apply the chosen level only to speech accepted for the dictation draft.

        The router always sees the original command grammar. Neither a cleanup
        substitution nor a filler in a spoken command can change what executes.
        """
        return draft_speech(text, decode, self.profile, self.asr,
                            verbatim=self.dictate_style == "verbatim") if self.mode == DICTATE else text

    def _append_dictation(self, utterance: str, record: Utterance | None = None) -> None:
        """Keep the last dictation, with **its own** audio, for a reinterpretation.

        The audio comes from the record this text was decoded from, not from
        `_last_audio`. Those differ exactly when they matter: a decode slow enough for
        the next utterance to have been captured meanwhile is the case rescue exists to
        serve, and reading the slot paired the words with the wrong sound.
        """
        if record is not None:
            output = self._dictation_text(utterance, self._last_decode)
            if output != utterance and self._last_decode:
                self._last_decode["corrected"] = output
            utterance = output
        if not shape(utterance.strip()):
            return
        # Track only uninterrupted spoken appends. Never infer a recording from
        # matching words or from the most recently completed decode.
        revision = self.draft.revision
        empty = not self.draft.text
        self.draft.append_speech(utterance)
        if self.draft.revision == revision:
            return
        if empty:
            self._playback_ids = ()
            self._refine_failed = False
        if (record is not None and record.playback_epoch is not None
                and self.draft.revision == revision + 1
                and (empty or self._playback_revision == revision)
                and len(self._playback_ids) < self._sent.maxlen):
            self._playback_ids += (record.id,)
            self._playback_revision = self.draft.revision
        self._last_append = Append(utterance, record, self.draft.revision)
        self._remember_recent(RECENT_SAID, utterance)
        self._count_dictation(utterance, record)

    def _dictation_audio(self, ids):
        epoch = self.history.playback_epoch
        records = {r.id: r for r in self._sent if r.playback_epoch is epoch}
        if epoch is None or any(key not in records for key in ids):
            return None
        pcm = b"".join((np.clip(records[key].audio, -1, 1) * 32767).astype("<i2").tobytes()
                       for key in ids)
        return epoch, pcm

    def _count_dictation(self, utterance: str, record: Utterance | None) -> None:
        """Count what just reached the draft from speech. The seam `flow --stats` reads.

        Here rather than beside `trace()` in the router, because this is the one road
        every spoken word into the draft takes — and because a route is not the same thing
        as a word:

          * a **partial** never arrives here at all. It is drawn dim and then replaced, so
            counting one would count the same sentence two or three times over;
          * a **local edit** ("change Tuesday to Thursday") is a command. The words it
            spends are instructions and the draft gains none of them;
          * a **CLI rewrite** replaces the draft with a paragraph the CLI wrote. Neither
            the instruction that asked for it nor the answer that came back was spoken,
            and counting the result would credit dictation with somebody else's prose;
          * a **restored** utterance goes back through `_give_back`, which deliberately
            does not come through here: it was counted when it was first said, and putting
            a failed rescue's words back is not saying them again.

        Two writes, both deliberate.

        The trace record is what "today" is derived from, because the trace is the only
        file here with a clock in it. A count and a duration — `flow/diag.py` would refuse
        anything else, and an integer cannot be read back into a sentence.

        The profile counters are saved *here*, on every utterance, rather than at the Send
        that commits the learned pairs. `flow --stats` is a second process reading a file,
        so a total that only reaches disk at a Send reads wrong for every session that
        ended without one — and dictating into another window, then quitting, is not an
        unusual way to use this. Measured 2026-08-15 on this machine: `Profile.save()`
        costs **1.2 ms** against the **0.4 ms** `Diag.write()` already spends on this same
        path, for an event that happens once every few seconds. The write is
        whole-then-moved, so an interrupted one costs the increment rather than the file.

        `--no-profile` is honoured by both halves without a check of its own: it hands the
        session a `NullDiag` and no profile at all, so nothing is traced and nothing is
        counted. That is what the flag already promises, and it costs nothing to keep.
        """
        words = len(utterance.split())
        if not words:
            return
        audio = record.audio if record is not None else None
        # The whole utterance's audio, even where only part of its text was kept — a
        # follow-up appends what is left after the trigger words. Splitting the sound in
        # proportion to the words would be inventing a measurement nobody made; the
        # utterance is the only duration actually known.
        seconds = len(audio) / SAMPLE_RATE if audio is not None else 0.0
        self.diag.write("dictated", words=words, ms=round(seconds * 1000))
        if self.profile is None:
            return
        self.profile.note_dictation(words, seconds)
        # Next frame, not now: this runs on the frame that is about to paste.
        self._request_save()

    @property
    def can_rescue(self) -> bool:
        """True when there is a *just*-appended utterance to reinterpret.

        "Just" is the word that was missing. The draft must still be the one the append
        landed in, or the chip is offering to take back an utterance from text that has
        moved on — and every capture, edit, undo, send and clear moves the revision, so
        one comparison covers all of them.
        """
        return (
            self._last_append is not None
            and self._last_append.revision == self.draft.revision
            and bool(self.draft.text)
        )

    def _is_speech_origin(self) -> bool:
        return self.draft.from_speech and bool(self.draft.text)

    def _keep_speech_origin(self, was_speech: bool) -> None:
        if was_speech and self.draft.text:
            self.draft.from_speech = True

    def rescue_last_append(self) -> bool:
        """"That was a command." Take back the last dictation and re-read it.

        A misroute currently costs the user two utterances — undo, then say it again —
        and the second one is no likelier to be heard correctly than the first. This
        costs one short phrase and re-reads audio already captured.

        The append is withdrawn *first*, so the re-plan sees the draft as it was when
        the command was spoken; the target of a correction is in that text, not in the
        text with the correction appended to it. Nothing is lost if the re-read fails:
        the words go back exactly where they were.
        """
        if not self.can_rescue or self._last_append is None:
            # `can_rescue` and not just "is there one": the chip is drawn from that
            # property, and a spoken "was a command" reaches here without passing it.
            # Two answers to one question is how the button and the grammar come to
            # disagree about what is possible.
            self._emit("note", "nothing to re-read")
            return False
        appended = self._last_append
        utterance, audio = appended.text, (
            appended.record.audio if appended.record is not None else None
        )
        self._last_append = None

        restored = self.draft.undo()
        if not restored:
            self._emit("note", "nothing to re-read")
            return False

        p = plan(utterance, self.draft.text, self.send_words, mode=self.mode)
        if self._apply_rescued_plan(p, "re-read"):
            return True

        if (audio is not None and self._post_hoc is None
                and getattr(self.asr, "supports_hotwords", False)):
            # The words as transcribed are not a command either, so ask the decoder
            # again with the command vocabulary in hand.
            #
            # The revision is taken *after* the undo, because that is the draft this
            # rescue is being computed against — the target of a correction is in the
            # text as it was when the command was spoken.
            self._post_hoc = Rescue(utterance, appended.record, self.draft.revision)
            self._emit("note", "re-listening to that as a command")
            self.worker.submit_rescue(audio, command_bias(self.draft.text),
                                      appended.record)
            return True

        self._give_back(utterance, "could not re-read that as a command", audio)
        return False

    def _give_back(self, utterance: str, note: str,
                   audio: np.ndarray | None = None) -> None:
        """Put a withdrawn utterance back. The user's words are never the price of a
        failed guess.

        The audio goes back with them. Re-reading `_last_audio` here would hand the
        restored utterance whatever was captured most recently, so a second "Was a
        command" on the same words would re-decode a different sentence — the original
        defect, reached through the recovery path for it.
        """
        self.draft.append_speech(utterance)
        self._last_append = Append(
            utterance,
            Utterance(-1, audio, self._capture_generation) if audio is not None else None,
            self.draft.revision,
        )
        self._emit("note", note)
        self._after_draft_change()

    def _escalate(self, p, record: Utterance | None = None) -> None:
        """A semantic plan. Try one cheap re-decode first, if it might be a mis-hearing.

        `escalated` means the shape was a correction but the target was nowhere in the
        draft — which is far likelier to be a mis-heard word than a request for
        judgement. A second decode biased toward the trigger verbs and the draft's own
        words costs about a second; the CLI costs seven and will be asked to edit text
        that does not contain the word.

        The re-decode is of `record`'s audio — the utterance this plan came from — for
        the same reason `_append_dictation` takes one. Asking the decoder to re-listen to
        whatever was captured most recently is the version of this that sounds right and
        re-reads a different sentence.
        """
        if p.op == "polish":
            # A named request for a specific transformation, not an instruction to be
            # interpreted — and never a mis-hearing to re-listen for. It is written in
            # the style that applies here: naming a style out loud no longer picks one
            # (decisions.md 2026-11-24).
            self._start_refine(p.payload, polish=True, kind=self.kind_here())
            return
        audio = record.audio if record is not None else self._last_audio
        if (p.escalated and audio is not None and self._pending_rescue is None
                and getattr(self.asr, "supports_hotwords", False)):
            self._pending_rescue = Rescue(p.payload, record, self.draft.revision)
            self._emit("note", f"re-listening for {p.target!r}")
            self.worker.submit_rescue(audio, command_bias(self.draft.text), record)
            return
        self._start_refine(p.payload)

    def _apply_rescued_plan(self, p: Plan | None, verb: str) -> bool:
        """Apply a rescued local edit, undo, or send trigger, learning confusion pairs."""
        if p is None:
            return False
        if p.kind == "send_trigger":
            self._emit("send", p.op)
            return True
        if p.kind == "undo":
            if self.draft.undo():
                self._emit("edit", f"{verb} — undid")
            else:
                self._emit("note", "nothing to undo")
            self._after_draft_change()
            return True
        if p.kind == "local":
            was_speech = self._is_speech_origin()
            before = self.draft.text
            new, applied = apply_local(before, p)
            if applied:
                self.draft.set(new)
                self._keep_speech_origin(was_speech)
                if self.profile is not None and p.op in LEARNABLE:
                    gone = removed_text(before, new).split(" … ")[0]
                    got = added_text(before, new).split(" … ")[0]
                    self.profile.learn_pair(gone, got or p.payload)
                self._emit("edit", f"{verb} — {describe_change(p, before, new)}")
                self._after_draft_change()
                return True
        return False

    def _answers(self, pending: Rescue, record: Utterance | None) -> bool:
        """Is this result the one `pending` is waiting for, against the draft it saw?

        Two questions, and they fail differently. A **different utterance** means the
        result is somebody else's answer — item 52's ids, spent here. A **moved draft**
        means it is the right answer to a question about text that no longer exists: the
        target of a correction is in the draft the command was spoken against, and
        applying it to whatever is there now is how a stale rescue rewrites text it never
        saw.
        """
        if pending.record is not None and (record is None
                                           or record.id != pending.record.id):
            return False
        if record is not None and record.generation != self._capture_generation:
            return False
        if pending.record is not None and pending.record.generation != self._capture_generation:
            return False
        return pending.revision == self.draft.revision

    def _finish_rescue(self, text: str, record: Utterance | None = None) -> None:
        """The biased re-decode came back. Accept it only if it beats the first read."""
        if self._post_hoc is not None:
            pending, self._post_hoc = self._post_hoc, None
            if not self._answers(pending, record):
                if not self.draft.text:
                    self._emit("note", "the draft was cleared - dropped that re-read")
                    return
                # The words are still withdrawn — `rescue_last_append` ran `undo` before
                # submitting — so they go back. `_give_back`'s bargain is that the user's
                # words are never the price of a failed guess, and a guard is a kind of
                # failed guess: it is Flow declining to act, not the user changing
                # their mind.
                self._give_back(pending.payload, "the draft moved - put that back",
                                pending.record.audio if pending.record else None)
                return
            p = plan(text, self.draft.text, self.send_words, mode=self.mode) if text else None
            if self._apply_rescued_plan(p, "re-read"):
                return
            self._give_back(pending.payload, "could not re-read that as a command",
                            pending.record.audio if pending.record else None)
            return

        pending, self._pending_rescue = self._pending_rescue, None
        if pending is None:
            return  # a rescue nobody is waiting for; ignore rather than act on it
        if not self._answers(pending, record):
            # Nothing was withdrawn on this path, so dropping it costs the user nothing
            # and the draft is already what they want. Starting the CLI fallback instead
            # would send an instruction computed against text that has since changed —
            # a ~7 s call whose answer is wrong before it is asked.
            self._emit("note", "the draft moved - dropped that re-read")
            return
        p = plan(text, self.draft.text, self.send_words, mode=self.mode) if text else None
        if self._apply_rescued_plan(p, "re-heard"):
            return
        # The second read did not find a command either. The CLI was always the
        # fallback; it just costs a second more than it used to.
        self._start_refine(pending.payload)

    @property
    def force_next(self) -> str | None:
        """Explicit routing override for the next utterance ("append" | "edit").

        A property so that *assigning* it stamps the time — the UI, the tests and the
        probes all set it directly, and a TTL that depended on each caller remembering
        to record a timestamp would be a TTL that quietly did not apply.
        """
        return self._force_next

    @force_next.setter
    def force_next(self, mode: str | None) -> None:
        self._force_next = mode
        self._force_next_at = time.perf_counter()

    def _take_force_next(self) -> str | None:
        """Consume the override, or drop it if it has gone stale."""
        forced, self._force_next = self._force_next, None
        if forced and time.perf_counter() - self._force_next_at > FORCE_NEXT_TTL_SEC:
            self._emit("note", f"{forced} expired - treating this as normal speech")
            return None
        return forced

    def _after_draft_change(self) -> None:
        self._settle_state()
        # Every route ends here — dictation, a local edit, an undo, a rescue — so this
        # is the one place that knows the draft has stopped moving. A correction
        # restarts the clock, which is what keeps the draft correctable until it fires.
        self._settled_at = time.perf_counter() if self.draft.text else None
        self._emit("draft", self.draft.text)

    # -- P9: asking without a button press ---------------------------------

    def _auto_ask_armed(self) -> bool:
        """Whether a settled converse-mode draft is counting down to being asked.

        Every clause is a way the draft is not finished with: a CLI call is holding it,
        the gate is open, audio is waiting to be decoded, a decode is running, the
        previous answer is still playing — during which the microphone is gated, so
        silence proves nothing about the user — or somebody is typing into it.

        The editor is the sharpest of them and the reason the clause is not a `state`
        check either. It commits once, on close, so while it is open the session sees a
        settled draft *and* guaranteed silence: exactly the two conditions this reads as
        "finished", against a sentence that is half-typed.

        The two CLI clauses ask the calls themselves rather than reading `state`. That
        is the whole defect this pins: routing overwrote REFINING with DRAFT, the
        countdown re-armed against a draft a rewrite was still out on, and the question
        went unrewritten with no press.
        """
        return (
            self.auto_ask
            and not self._holding  # a pause inside manual capture is not a send
            and self.mode == CONVERSE
            and not self.editing
            and self._refine_op is None
            and self._ask_op is None
            and self._settled_at is not None
            and bool(self.draft.text.strip())
            and not self.gate.speaking
            and not self._utter
            and not self.worker.busy
            and not (self.speaker is not None and self.speaker.speaking)
        )

    @property
    def auto_ask_in(self) -> float | None:
        """Seconds until the draft goes on its own, or None if nothing is counting.

        Read by the UI every frame to put the countdown on the Ask button. A silent
        timer that sends the user's words is the thing this must never be.
        """
        if not self._auto_ask_armed():
            return None
        return max(0.0, AUTO_ASK_SEC - (time.perf_counter() - self._settled_at))

    def hold_auto_ask(self) -> None:
        """Restart the countdown. The user is still working on this draft."""
        if self._settled_at is not None:
            self._settled_at = time.perf_counter()

    # -- repairing the text by hand ----------------------------------------

    def begin_edit(self, *, initial: str | None = None) -> str | None:
        """Take the draft or a completed panel result into a keyboard editor.

        Passing initial means the panel owns this result. Its commit learns
        corrections without inserting the old result into the next dictation.

        None means the editor was refused and a note says why — the same shape `send()`
        uses, so a caller that ignores the return value cannot silently open two.

        This exists because the only repair Flow offered was saying it again, into the
        decoder that got it wrong the first time. For a speaker whose accent is what the
        decoder is struggling with, that is a loop with no exit, and the live sheet
        scored 55/73/55% against P3's >= 95%.
        """
        if self.editing:
            self._emit("note", "already editing - finish or cancel that first")
            return None
        if self._utter:
            # Words captured before the editor opened are the user's, exactly as they
            # are when a reply starts playing. They will land behind the editor and be
            # displaced by the commit, which `commit_edit` says out loud — and the undo
            # stack holds words, so displaced is not lost.
            self._finalise()
        self.editing = True
        self._edit_revision = self.draft.revision
        self._edit_panel_only = initial is not None
        self._edit_from_speech = not self._edit_panel_only and self._is_speech_origin()
        self._edit_opened = initial if initial is not None else self.draft.text
        self.diag.write("edit", ok=True, chars=len(self._edit_opened))
        self._emit("note", "editing - the microphone is off while you type")
        return self._edit_opened

    def commit_edit(self, text: str) -> None:
        """Learn the correction and update the draft only for a draft edit."""
        if not self.editing:
            return
        self.editing = False
        was_speech = self._edit_from_speech or self._is_speech_origin()
        self._edit_from_speech = False
        moved = not self._edit_panel_only and self.draft.revision != self._edit_revision
        learned = 0
        original = self._edit_opened if self._edit_panel_only else self.draft.text
        if text != original:
            # Through `Draft.set()`, which is what makes this an ordinary draft change:
            # the revision moves, so a rewrite in flight across the edit is discarded by
            # the invariant-11 check rather than overwriting what was typed, and the
            # previous text goes on the undo stack for free.
            if not self._edit_panel_only:
                self.draft.set(text)
                self._keep_speech_origin(was_speech)
            # Against what the box opened on, not against the draft: see `_edit_opened`.
            # Only a later acceptance can add an inferred pair to the Dictionary.
            learned = self._learn_typed(self._edit_opened, text)
            self._emit("note", "edited by hand - listening again"
                       + (" (what arrived while you typed is one undo back)"
                          if moved else ""))
            if not self._edit_panel_only:
                self._after_draft_change()
        else:
            self._emit("note", "listening again - nothing was changed")
        # `n` is how many pairs the edit taught, and it is here because the 2026-08-01
        # decision shipped inferred pairs with their own quality recorded as *unmeasured*
        # — `profile.json` read `"pairs": {}` at the time, so nothing said how often the
        # inference is right. A count answers "how often does a hand repair look like a
        # mishearing" without storing a word: an integer cannot be read back into a pair,
        # which is the same argument `words` is on the allow-list under.
        self.diag.write("edit", ok=True, chars=len(text), route="commit", n=learned)

    def _learn_typed(self, before: str, after: str) -> int:
        """A repair typed by hand, fed to the machinery a spoken one feeds.

        The same `learn_pair`, so the same two-sighting rule, the same `MAX_PAIRS` cap,
        the same offer in the same menu, and one story to tell about all of it: Flow
        learns a word when it has watched you fix it twice, whichever way you fixed it.
        Sightings pool across the two routes on purpose — saying "change semir to Samir"
        once and typing the same fix once is the model getting the same word wrong twice
        in front of the same person, which is the pattern `PROMOTE_AFTER` is counting.
        Splitting the counters would make the mixed case, which is the *ordinary* case
        for somebody the spoken path half-works for, the one that never learns anything.

        `dismissed` is honoured here and not inside `learn_pair`, and the line is the
        strength of the evidence. Dismissing answers a guess: "Never offer" is a reply to
        an inferred pair the menu asked about. A typed diff is another guess of exactly
        that kind, so a "no" already given covers it. A spoken "change X to Y" is not a
        guess at all — the user named both halves out loud — and quietly discarding an
        instruction because an inference was once declined would be the app deciding it
        knows better than the sentence it was just given.

        Returns how many pairs it took, for the trace.
        """
        if self.profile is None:
            return 0
        learned = 0
        for wrong, right in typed_pairs(before, after):
            if f"{wrong.lower()} -> {right}" in self.profile.dismissed:
                continue
            self.profile.learn_pair(wrong, right)
            learned += 1
        return learned

    def paste_draft(self, text: str) -> str:
        """Start from something already written: the clipboard becomes the draft.

        Three outside users went looking for this and did not find it (decisions.md
        2026-08-03). Every way into a draft was speech, which is exactly wrong for the
        first thing somebody does with a dictation tool they have just installed — they
        have a paragraph in front of them and want to work on it, not compose one.

        `Draft.set` is the whole implementation and that is the point: the undo snapshot,
        the revision bump and the invariant-11 discard of any rewrite in flight all come
        with it. Refused while the editor is open, for the same reason a spoken result is
        held back there: the draft is two things at once until the box closes.

        Returns "" on success, or the reason it refused. A **returned** reason rather
        than an emitted note, because the caller is the only thing that knows whether
        there is a window on screen to put a note on — and this runs with an empty draft
        and a hidden bubble, which is the state it exists for.
        """
        text = (text or "").strip()
        if not text:
            return "nothing on the clipboard to start from"
        if self.editing:
            return "finish or cancel the edit first"
        self._post_hoc = None
        self._pending_rescue = None
        self._refine_failed = False
        self.draft.set(text)
        self._remember_recent(RECENT_SAID, text)
        self._emit("note", f"started from the clipboard - {len(text)} characters, "
                           "one undo back")
        self._after_draft_change()
        self.diag.write("edit", ok=True, chars=len(text), route="paste")
        return ""

    def cancel_edit(self) -> None:
        """Close the editor and keep the draft exactly as it was."""
        if not self.editing:
            return
        self.editing = False
        self._edit_from_speech = False
        self._emit("note", "editing cancelled - listening again")
        self.diag.write("edit", ok=False, route="cancel")

    @property
    def cli(self):
        """The pinned agent CLI, or None when the preference order is being walked."""
        return self._cli

    def set_cli(self, cli) -> None:
        """Choose which agent CLI to use, mid-session.

        Pinning is what makes a slow or wedged CLI recoverable without a restart: the
        fallback below only runs *after* the first one has failed, which for a timeout
        costs the full wait before the second is even tried. Someone who already knows
        which one is answering should not have to pay that on every call.
        """
        self.stop_desktop()
        self._cli = cli
        self._emit("note", f"agent CLI: {cli.name}" if cli is not None
                   else "agent CLI: automatic, in preference order")

    def set_cli_model(self, model: str) -> None:
        """Which model the agent CLI should use, or "" for whatever it defaults to.

        Applies to whichever CLI answers, including a fallback — `refine.tuned` drops it
        for any CLI not measured to take a `--model`, so a name set for one is simply
        ignored by another rather than breaking it.

        Remembered as well as applied. There is no way to type a model name into the
        settings menu — Flow has no text field anywhere and the settings docstring
        refuses to grow a dialog — so the list of names somebody has used is the menu,
        and it is built from what has been set here.
        """
        model = model.strip()
        self.cli_model = model
        if self.profile is not None:
            self.profile.cli_model = model
            if model and model not in self.profile.cli_models:
                self.profile.cli_models = (*self.profile.cli_models, model)
            self.profile.save()
        self._emit("note", f"model: {model}" if model else "model: the CLI's own default")

    def set_cli_effort(self, effort: str) -> None:
        """How hard the CLI should think, lowest by default.

        These calls are a rewrite rather than a reasoning problem, and the user is
        watching a spinner while they run — see `refine.EFFORT_DEFAULT`. Anyone who
        wants deliberation from their own model can have it, per level, from here.
        """
        self.cli_effort = effort
        if self.profile is not None:
            self.profile.cli_effort = effort
            self.profile.save()
        self._emit("note", f"effort: {effort}")

    @property
    def cli_timeout(self) -> float:
        """How long a CLI call may take, in seconds."""
        return self._cli_timeout

    @property
    def ask_timeout(self) -> float:
        """How long a *question* may take: the larger of the user's number and
        `refine.ASK_TIMEOUT_SEC`. A floor, so raising `--cli-timeout` still raises
        it and lowering it cannot put Ask back under the wall it kept hitting."""
        return max(self._cli_timeout, ASK_TIMEOUT_SEC)

    def set_cli_timeout(self, seconds: float) -> None:
        """How long to wait for the agent CLI, applied to the next call and remembered.

        Judged by `refine.sane_timeout`, the belt every caller that did not come through
        `--cli-timeout` already wears, so a nonsense value cannot make every call time
        out before it starts or never time out at all.
        """
        from .refine import sane_timeout

        self._cli_timeout = sane_timeout(seconds)
        if self.profile is not None:
            self.profile.cli_timeout = self._cli_timeout
            self.profile.save()
        self._emit("note", f"the agent CLI gets {self._cli_timeout:.0f} s per call")

    @property
    def engine(self) -> str:
        """Which speech engine decodes now: "parakeet" or "native"."""
        return getattr(self.asr, "engine", "")

    @property
    def engine_variant(self) -> str:
        """Which build of the engine runs: "fp32" or "int8" for Parakeet, "" otherwise."""
        return getattr(self.asr, "variant", "")

    def _parakeet_variant(self, asked: str | None) -> str:
        """`asked`, or the profile's choice, resolved to a variant ("auto" -> what is here)."""
        from . import parakeet

        return parakeet.resolve_variant(
            asked or getattr(self.profile, "parakeet_model", None))

    @staticmethod
    def _engine_key(name: str, variant: str) -> str:
        return f"{name}:{variant}" if variant else name

    def engine_hard_refusal(self, name: str, variant: str | None = None) -> str:
        """Why the engine can never change to `name` *as things stand*, or "".

        The refusals that waiting would not cure: an engine Flow does not know, a session
        that is closing or has no way to build one, the runtime not installed, a build that
        is not on this PC (Flow Home answers that one by downloading first). Being busy is
        deliberately not here - see `_engine_busy`, and `set_engine`, which queues it.
        """
        from .profile import ENGINES

        if name not in ENGINES:
            return "Flow does not know that speech engine"
        if getattr(self, "_closed", False):
            return "Flow is closing"
        if self.engine_factory is None:
            return "this session cannot switch speech engines"
        if name == "parakeet":
            from . import parakeet

            if variant is not None and variant not in parakeet.VARIANTS:
                return "Flow does not know that Parakeet build"
            key = self._parakeet_variant(variant)
            why = parakeet.missing_runtime(key)
            if why:
                return why
            if not parakeet.model_present(key):
                return "the Parakeet model is not on this PC - download it first"
        return ""

    def engine_refusal(self, name: str, variant: str | None = None) -> str:
        """Why the engine cannot change to `name` *this instant*, or "" when it can.

        The hard refusals, then the busy ones. Flow Home reads `engine_hard_refusal` to
        decide whether to error, because a busy session **queues** the choice (see
        `set_engine`); this is the question "could it happen right now", for a caller that
        needs exactly that.
        """
        return (self.engine_hard_refusal(name, variant)
                or ("already switching - wait for the load to finish"
                    if self._switching_engine else "")
                or self._engine_busy())

    def _engine_busy(self) -> str:
        """Why the transcriber is in use right now, or "" when nothing is.

        Idle means nothing is *in flight*: no reply playing, no speech being gated or held
        for decoding, nothing queued or running in the decoder. An armed microphone in a
        quiet room is idle - requiring it to be closed would make a switch wait for the
        person to disarm, which is not what anyone means by "when I am not talking".
        """
        if self._mic_on_loan:
            return self._mic_on_loan
        if self.talking:
            return "finish the reply first - switching engines would cut it off"
        if self._holding or self.gate.speaking or self._utter:
            return "waiting for you to finish talking"
        if self.worker.busy:
            return "waiting for the words being decoded to land"
        return ""

    def set_engine(self, name: str, variant: str | None = None) -> bool:
        """Switch Parakeet builds between utterances. True when it is
        happening or has been queued; False when refused.

        `variant` ("fp32" or "int8") picks Parakeet's build, and is how the same swap that
        changes engine also changes build - a different variant is a different transcriber
        and goes through exactly the same checks. None means the profile's choice.

        **A hard refusal is a refusal; being busy is a queue.** Anything `engine_hard_refusal`
        names is said in a note and returns False. If the only thing in the way is that the
        transcriber is in use - a reply, speech, a decode, or another switch still loading -
        the choice is remembered and applied by `pump_results` the moment the session is
        idle: a newer choice replaces it, choosing the engine already running cancels it,
        and `cancel_engine_switch` drops it. The earlier version refused instead, and the
        person had to wait and ask again, with nothing on the page to say what they were
        waiting for. `engine_switch()` is what the page shows.

        When nothing is in the way, the new transcriber is built and **loaded on a thread
        of its own** and only then swapped in on this thread. DecodeWorker.swap checks
        nothing is decoding, the new one replaces `self.asr`, and the old one is unloaded
        last, so no decode is ever handed a transcriber that is being torn down. If the
        person started talking while it loaded, the loaded engine is kept (not reloaded) and
        the switch goes back to the queue. The choice is remembered in the profile only once
        it has happened.
        """
        why = self.engine_hard_refusal(name, variant)
        if why:
            self._pending_engine = None
            if name == "parakeet" and variant and variant == getattr(
                    getattr(self, "home", None), "requested_build", ""):
                self.fail_build(variant, why)
                return False
            self._emit("note", f"speech engine: {why}")
            return False
        want = self._parakeet_variant(variant) if name == "parakeet" else ""
        label = f"{name} ({want})" if want else name
        if self._switching_engine:
            self._queue_engine(name, variant, want)
            return True
        same = name == self.engine and want == self.engine_variant
        managed = name == "parakeet" and want in getattr(getattr(self, "home", None), "build_choices", ())
        saved_build = getattr(self.profile, "speech_build", "")
        if same and (not managed or (saved_build == want and self.asr.loaded)):
            # The engine already running: that is also the way to take back a queued choice.
            self._pending_engine = None
            self._engine_result = None
            return True
        if self._engine_busy():
            self._queue_engine(name, variant, want)
            return True
        self._pending_engine = None
        key = self._engine_key(name, want)
        try:
            new = self.asr if same else self._engines.get(key) or self.engine_factory(name, want)
        except Exception as exc:
            self._engine_failed(name, want, f"could not start {label} - {exc}")
            return False
        self._switching_engine = True
        self._switching_to = (name, want)
        self._engine_result = None
        self._emit("note", f"switching to the {label} speech engine - loading it now")

        def fail(text: str) -> None:
            self._switching_engine = False
            self._engine_failed(name, want, text)

        def finish() -> None:
            if managed and getattr(self.home, "requested_build", "") != want:
                self._switching_engine = False
                if self.asr is not new:
                    new.unload()
                return
            if getattr(self, "_closed", False):
                self._switching_engine = False
                new.unload()
                return
            old = self.asr
            if self._engine_busy() or not self.worker.swap(new):
                # They started talking while it loaded. Keep what was loaded, and wait.
                self._engines[key] = new
                self._switching_engine = False
                self._queue_engine(name, variant, want)
                return
            self._switching_engine = False
            # Done is recorded before the engine changes hands, so anything that sees the
            # new engine also sees its status; the unload and the profile save come after.
            self._engine_result = {"state": "done", "engine": name, "variant": want,
                                   "reason": "", "at": time.monotonic()}
            self.asr = new
            old_engine = getattr(old, "engine", "")
            if old_engine == "parakeet":
                self._engines[self._engine_key(old_engine, getattr(old, "variant", ""))] = old
            self._engines[key] = new
            if old is not new:
                old.unload()
            if self.profile is not None:
                if managed:
                    self.profile.speech_build = want
                self.profile.engine = name
                if variant is not None:
                    self.profile.parakeet_model = variant
                self.profile.save()
            # The startup identity named the engine that was running then; every decode
            # after this point belongs to this one, so the trace says so where it changed.
            describe = getattr(new, "identity", None)
            try:
                for component, version in (describe() if callable(describe)
                                           else [("engine", name)]):
                    self.diag.write("identity", component=component, version=version)
            except Exception:
                pass
            self._emit("note", f"speech engine: {label}")

        def run() -> None:
            from .parakeet import GpuStartFailed

            try:
                new.load()
                warm = getattr(new, "warmup", None)
                if callable(warm):
                    warm()
            except Exception as exc:
                # Bound now: `exc` is deleted when this block ends, and the lambda runs later.
                text = f"{label} did not load ({exc})"
                if new is not self.asr:
                    new.unload()
                recover = managed and isinstance(exc, GpuStartFailed)

                def report_failure() -> None:
                    if managed and self.home.requested_build != want:
                        self._switching_engine = False
                        return
                    fail(text)
                    if recover:
                        self.home.recover_on_cpu()

                self.post(report_failure)
                return
            self.post(finish)

        thread = threading.Thread(target=run, daemon=True, name="swap-engine")
        with self._lifecycle:
            if self._closed:
                self._switching_engine = False
                if new is not self.asr:
                    unload = getattr(new, "unload", None)
                    if callable(unload):
                        unload()
                return False
            self._swap_threads = [t for t in self._swap_threads if t.is_alive()]
            self._swap_threads.append(thread)
        thread.start()
        return True

    def _queue_engine(self, name: str, variant: str | None, want: str) -> None:
        """Remember a choice to apply when idle, replacing any earlier one, and say so."""
        self._pending_engine = (name, variant)
        self._engine_result = None
        label = f"{name} ({want})" if want else name
        self._emit("note", f"speech engine: will switch to {label} as soon as you are not talking")

    def fail_build(self, variant: str, reason: str) -> None:
        self._engine_failed("parakeet", variant, reason)

    def _engine_failed(self, name: str, want: str, text: str) -> None:
        self._engine_result = {"state": "failed", "engine": name, "variant": want,
                               "reason": text, "at": time.monotonic()}
        self._emit("note", f"speech engine: {text} - kept {self.engine}")

    def cancel_engine_switch(self) -> bool:
        """Drop a queued switch. True when there was one.

        A switch whose engine is already loading cannot be taken back - the load is on a
        thread that cannot be interrupted - so this is only for the wait.
        """
        if self._pending_engine is None:
            if self._engine_result and self._engine_result["state"] == "failed":
                self._engine_result = None
            return False
        self._pending_engine = None
        self._engine_result = None
        self._emit("note", "speech engine: switch cancelled")
        return True

    def engine_switch(self) -> dict | None:
        """What the Models page shows about a switch, from this session's own state.

        `None` when nothing is happening. Otherwise `{"state", "engine", "variant",
        "reason", "eta_sec"}` where `state` is "waiting" (queued, until idle), "loading",
        "done" (shown for `ENGINE_DONE_SEC`) or "failed" (shown for `ENGINE_FAILED_SEC`,
        with the reason). Derived rather than remembered by the page, so it survives a
        reload and tells the truth to a second window. The download that comes before a
        switch is Flow Home's to report; it has the bytes.
        """
        from . import parakeet

        def shape(state: str, name: str, want: str, reason: str = "") -> dict:
            return {"state": state, "engine": name, "variant": want, "reason": reason,
                    "eta_sec": parakeet.load_seconds(want) if name == "parakeet" else None}

        if self._switching_engine and self._switching_to is not None:
            return shape("loading", *self._switching_to)
        if self._pending_engine is not None:
            name, variant = self._pending_engine
            want = self._parakeet_variant(variant) if name == "parakeet" else ""
            return shape("waiting", name, want)
        result = self._engine_result
        if result is not None:
            ttl = ENGINE_DONE_SEC if result["state"] == "done" else ENGINE_FAILED_SEC
            managed_failure = (result["state"] == "failed" and result["variant"]
                               and result["variant"] == getattr(
                                   getattr(self, "home", None), "requested_build", ""))
            if managed_failure or time.monotonic() - result["at"] <= ttl:
                return shape(result["state"], result["engine"], result["variant"],
                             result["reason"])
            self._engine_result = None
        return None

    def _pump_engine(self) -> None:
        """Apply a queued switch the moment the session is idle.

        Runs every frame from `pump_results`, which both surfaces already call - the same
        place the decoder's results and the posted calls are collected - so "idle" is
        noticed on the frame it happens, with no timer and no polling of its own. Cheap
        when nothing is queued: one attribute test.
        """
        pending = getattr(self, "_pending_engine", None)
        if pending is None or self._switching_engine or self._engine_busy():
            return
        name, variant = pending
        self._pending_engine = None
        why = self.engine_hard_refusal(name, variant)
        if why:
            want = self._parakeet_variant(variant) if name == "parakeet" else ""
            self._engine_failed(name, want, why)
            return
        self.set_engine(name, variant)

    @property
    def mic_on_loan(self) -> str:
        """What is using the microphone instead of the pill, or "" — see `lend_mic`."""
        return self._mic_on_loan

    def lend_mic(self, why: str) -> str:
        """Hand the microphone to a Flow Home task: stop capturing, refuse to arm until it
        comes back. "" when lent, otherwise why not.

        Tuning Flow to a voice and checking how well it hears one both mean a person
        reading aloud into the microphone for a minute, and those words are not
        dictation — an armed pill would paste the calibration passage into whatever window
        was in front. So capture stops (`pause`, which also refuses anything already in
        flight from before it), a stream left lingering by a release is closed, and
        `start` refuses with `why` until `return_mic`. The task opens a stream of its own.

        Refused while a reply is being read aloud, for the reason `set_microphone` gives.
        """
        why = why.strip() or "Flow Home is using the microphone"
        if self._mic_on_loan:
            return f"{self._mic_on_loan} - wait for it to finish"
        if self.talking:
            return "finish the reply first"
        if self._background_mic and self.mic.opening:
            return "Windows is still opening the microphone"
        if self._mic_started:
            self.pause()
            # "lent", so a surface that reads the reason does not draw it as a device
            # that went away: the microphone is fine, it is busy.
            self._emit("disarm", "lent")
        if self._mic_lingering:
            self._end_linger()
        self._mic_on_loan = why
        self._emit("note", f"{why} - the pill listens again when it is done")
        return ""

    def return_mic(self) -> None:
        """The task is done with the microphone; the pill may arm again."""
        if self._mic_on_loan:
            self._mic_on_loan = ""
            self._emit("note", "the microphone is back - hold the pill to talk")

    def set_microphone(self, name: str | None) -> bool:
        """Capture from the input device called `name`, or the system default for None.

        Refused while a reply is being read aloud, and for a reason rather than out of
        caution: switching refreshes PortAudio's device list, which closes every stream
        in the process — including the one the reply is playing through, leaving the
        voice engine holding freed memory (see `audio.refresh_devices`). Refused, not
        queued: the person is looking at the setting now, and a switch that happened
        seconds later on its own would look like the choice being ignored.
        """
        if self._mic_on_loan:
            self._emit("note", self._mic_on_loan)
            return False
        if self.talking:
            self._emit("note", "finish the reply first - switching the microphone would cut it off")
            return False
        if self.opening_mic or self._mic_open_until:
            self._emit("note", "wait for the microphone to finish opening before switching")
            return False
        if getattr(self, "_mic_lingering", False):
            self._end_linger()
        use = getattr(self.mic, "use", None)
        if not callable(use):
            self._emit("note", "this microphone cannot be switched")
            return False
        why = ""

        def _use() -> None:
            nonlocal why
            why = use(name)

        self._resetting_audio(_use)
        if why:
            self._emit("note", f"microphone: {why} - kept {self.mic.device_name or 'the default'}")
            return False
        if self.profile is not None:
            self.profile.mic_device = name
            self.profile.save()
        self._emit("note", f"microphone: {name or 'the system default'}")
        # A different device is a different calibration; say so now rather than at the
        # next arm, which may be a long time from the moment it was chosen.
        self._noted_device = ""
        self._check_calibrated_device()
        return True

    def _pump_auto_ask(self) -> None:
        if not self._auto_ask_armed():
            return
        if time.perf_counter() - self._settled_at < AUTO_ASK_SEC:
            return
        # The countdown's final state carries the ground too: auto-ask is the one
        # path where words leave with no press, so its firing note is the last thing
        # standing between a stale workspace and a question asked from it.
        where = self._workspace_leaf()
        self._emit("note", f"no more speech - asking · {where}" if where
                   else "no more speech - asking")
        self.send()

    # -- semantic refine (off-thread: ~7 s measured) ------------------------

    def _app_note(self) -> str:
        """The per-app block for whatever is in front, or "".

        Matched case-insensitively on the executable name, because `"Code.exe"` and
        `"code.exe"` are the same program and a table that cared would be a table whose
        entries silently stop matching after a vendor changes the capitalisation of a
        shipped binary.

        Every way of having nothing to say lands on "" — no profile, no table, an app
        with no entry, an entry that is blank or is not a string. A rewrite without a
        note is exactly what Flow did before this existed, so the degraded path is the
        old behaviour rather than an error.
        """
        table = getattr(self.profile, "apps", None) if self.profile else None
        if not table or not self.target_app:
            return ""
        wanted = self.target_app.lower()
        for name, note in table.items():
            if isinstance(name, str) and name.strip().lower() == wanted:
                return app_note(self.target_app, note)
        return ""

    def select_style(self, key: str) -> bool:
        """Select the style Refine writes in (decisions.md 2026-11-24): the pill's menu
        and Flow Home set the same field, and it stays selected until changed. Saved now:
        a choice made just before closing the app is still a choice."""
        profile = self.profile
        if profile is None or not kinds.valid(key):
            return False
        profile.refine_kind = key
        profile.save()
        self._emit("note", f"Refine writes {kinds.get(key).noun} now")
        return True

    def _ask_preference(self, catalog) -> tuple[str, str]:
        profile = self.profile
        field = catalog.FIELD
        key = getattr(profile, field, catalog.NONE)
        text_of = getattr(profile, field + "_instructions", None)
        text = text_of(key) if callable(text_of) and isinstance(key, str) else ""
        if not text:
            return "", ""
        label_of = getattr(profile, field + "_label", None)
        used = getattr(profile, field + "_used", None)
        if isinstance(used, dict):
            used[key] = round(time.time(), 1)
            self._request_save()
        return label_of(key) if callable(label_of) else key, text

    def select_answer_style(self, key: str) -> bool:
        profile = self.profile
        keys = getattr(profile, "answer_style_keys", None)
        if not callable(keys) or key not in keys():
            return False
        profile.answer_style = key
        profile.save()
        self._emit("note", f"Answer style · {profile.answer_style_label(key)}")
        return True

    def select_perspective(self, key: str) -> bool:
        """Select the perspective Ask answers through: the pill's menu and Flow Home set the
        same field, and it stays selected until changed."""
        profile = self.profile
        keys = getattr(profile, "perspective_keys", None) if profile is not None else None
        if not callable(keys) or key not in keys():
            return False
        profile.perspective = key
        profile.save()
        self._emit("note", "No perspective selected" if key == perspectives.NONE
                   else f"Ask answers through the {profile.perspective_label(key)} perspective now")
        return True

    def kind_here(self) -> str:
        """The style Refine writes in here: the program's own, or the selected one.

        decisions.md 2026-11-24, "You choose, Flow does not guess": nothing is read from
        the window to pick a style. Public because the pill asks it too, to say which
        style a Refine will use; both ask the same function so the line and the rewrite
        cannot disagree.
        """
        profile = self.profile
        return kinds.resolve(
            self.target_app if isinstance(self.target_app, str) else "",
            "",
            getattr(profile, "kinds", None) if profile is not None else None,
            getattr(profile, "refine_kind", kinds.PROMPT) if profile is not None
            else kinds.PROMPT,
        )

    def take_note_draft(self) -> str:
        """Move local dictation to a note without adding it to the Ask thread."""
        self._post_hoc = None
        self._pending_rescue = None
        self._refine_failed = False
        text = self.draft.clear()
        self._last_decode = None
        self._settled_at = None
        self._last_append = None
        self.gate.reset()
        self._utter = []
        self._request_save()
        self._emit("draft", "")
        self._settle_state()
        return text

    def refine_writing(self, text: str, kind: str = kinds.PROMPT, *, complete=None) -> bool:
        """Refine explicit writing without changing the dictation draft.

        The Flow window owns the reply and turns it into a note version. The
        existing refine worker supplies the same agent, style and cancellation
        rules as a hold.
        """
        if (self._refine_op is not None or self._ask_op is not None
                or not (text or "").strip() or not kinds.valid(kind)):
            return False
        self._writing_complete = complete
        self._start_refine("", text=text, polish=True, kind=kind, reply=True)
        if self._refine_op is None:
            self._writing_complete = None
        return self._refine_op is not None

    def _start_refine(self, instruction: str, *, polish: bool = False,
                      text: str | None = None, reply: bool = False,
                      kind: str | None = None) -> None:
        if self._refine_op is not None:
            # The refusal `send()` already makes, for the same reason. Two rewrites of
            # one draft race to write it, and the loser's words are the user's.
            self._emit("note", "still rewriting — say that again when it lands")
            return
        op = self._refine_op = self._next_op()
        self._refine_reply = reply
        self._refine_polish = polish
        # Whatever result was up is being replaced or abandoned: there is nothing to
        # say more about again until this one lands (`_refine_open`). `send()` asked
        # whether this is a second hold before calling here.
        self._refine_open = False
        self._refine_failed = False
        before = text if text is not None else self.draft.text
        self._refine_before = before
        self.diag.write("refine", op=op, chars=len(before),
                        sent=tail_sent(before),
                        route="polish" if polish else "semantic")
        self._refine_started = time.perf_counter()
        # The version this rewrite is an answer about. The draft stays editable for
        # the whole ~7 s the CLI takes, so the result has to be checked against it.
        # Meaningless for a reply-delivered refine — the draft it would check was
        # cleared by send() — and harmlessly read anyway: the check is skipped there.
        revision = self.draft.revision
        # Which kind of writing this is, decided here for `_app_note`'s reason below:
        # the window is read on the UI thread, at the moment the words leave, and not
        # ~7 s later by a worker looking at whatever was tabbed to since. A caller that
        # names one - a spoken "make it an email", a second hold extending a result -
        # is not second-guessed. An instruction ("make this shorter") has no kind: it
        # is interpreted, not shaped, and `refine` ignores the argument for it.
        if polish:
            self.refine_kind = kind if kinds.valid(kind) else self.kind_here()
        style = kinds.get(self.refine_kind)
        self._settle_state()
        route = agents.config(self)
        who = self._provider(chat=False) or "no CLI on PATH"
        self._emit(
            "note",
            f"{style.doing} via {who}" if polish
            else f"refining via {who}: {instruction!r}",
        )
        sent = tail_sent(before)
        if sent < len(before):
            # R11 caps what the CLI is handed, and from outside the cap looks like the
            # CLI ignoring most of the request: ask for a long draft to be shortened
            # and only its ending comes back shorter. The head is reattached verbatim,
            # so "left as it is" is a promise rather than a hedge.
            self._emit(
                "note",
                f"only the last {sent} characters went to the CLI — "
                "the text before that is left as it is",
            )

        context = self.thread.tail() if self.following_up and self._writing_complete is None else []
        # Resolved here and not on the worker, because `target_app` is written by the UI
        # thread every frame and the worker runs for the ~7 s the CLI takes. Reading it
        # there would let the app the user tabbed to *during* the rewrite decide how the
        # words they already spoke come out.
        app = self._app_note() if self._writing_complete is None else ""
        if app:
            self._emit("note", f"using your {self.target_app} note")
        # Read on this thread too, and for the same reason: a kind and a name are
        # settings, and a setting changed mid-rewrite belongs to the next one.
        wanted = self.refine_kind
        signed = getattr(self.profile, "name", "") if self.profile is not None else ""
        # The style's own instructions when it is the user's or an edited built-in
        # (decisions.md 2026-11-24); None sends the built-in brief as shipped.
        styled = None
        if polish and self.profile is not None:
            lookup = getattr(self.profile, "style_instructions", None)
            styled = lookup(wanted) if callable(lookup) else None
            used = getattr(self.profile, "style_used", None)
            if isinstance(used, dict):
                used[wanted] = round(time.time(), 1)
                self._request_save()

        def work() -> None:
            passed_over: list[str] = []
            try:
                result = refine(
                    before, instruction, cwd=self._refine_cwd, polish=polish,
                    context=context, cancel=self._cancel,
                    timeout=self._cli_timeout, **route,
                    skipped=passed_over, app=app, kind=wanted, name=signed,
                    instructions=styled,
                    health=self.cli_health, use_acp=self.use_acp,
                )
            except Exception as exc:
                result = (None, f"refine error: {exc}")
            with self._refine_lock:
                self._refine_result = (op, revision, result, tuple(passed_over))

        threading.Thread(target=work, daemon=True, name="refine").start()

    def _pump_refine(self) -> None:
        with self._refine_lock:
            pending, self._refine_result = self._refine_result, None
        if pending is None:
            return
        op, revision, (revised, note), skipped = pending
        if op != self._refine_op:
            # A result for a call nobody is waiting on any more — the same rule as a
            # rescue nobody asked for: ignore it rather than act on it.
            return
        self._refine_op = None
        reply, self._refine_reply = self._refine_reply, False
        complete, self._writing_complete = self._writing_complete, None
        self._trace_cli("refine", op, revised is not None, note, skipped)
        self._say_down()
        if reply and complete is not None:
            # Notes and Home own these previews. They are never pill results,
            # or the source for a later paste or follow-up.
            self._settle_state()
            complete(revised, "" if revised is not None else note)
            return
        if self._restyle is not None:
            # A rewrite of words already on the page: not a draft to set and not a
            # result for a panel. It replaces the paste or it changes nothing.
            self._restyled(revised, note, skipped)
            self._settle_state()
            return
        done = (f"refined via {note}" if not skipped
                else f"refined via {note}, after {'; then '.join(skipped)}")
        if revised is not None:
            self._refine_failed = False
            # What the CLI made and what it was made from, so the Send that hands this
            # text over is kept as refined, with both halves (`delivered`). The raw
            # words a failed refine leaves behind are kept as said on delivery.
            self._refined = {
                "text": revised, "heard": self._refine_before, "cli": note,
                "style": self.refine_kind,
                "secs": round(time.perf_counter() - self._refine_started, 1),
            }
        if revised is None:
            self._refine_failed = True
            self._emit("error", f"refine failed ({note}) — draft unchanged")
        elif reply:
            # Refine-as-mode's delivery: the shaped text is the *result*, to be
            # shown and sent on purpose — not a rewrite applied to a draft that
            # send() already committed to the thread. The surfaces consume it the
            # way they consume an answer: the card holds it, the compact panel's
            # result block shows it.
            self._emit("reply", revised)
            self._emit("note", done)
            #: Refine-as-mode, step 5 (one-surface.md). The foot says "hold the mic to
            #: say more", and until now it did not: `send()` cleared the draft on the way
            #: in, so the next hold refined its own words with no memory of the first.
            #: Arming `following_up` here is what makes the *next* refine read the
            #: previous one as thread context — `context` above is drawn from the thread
            #: only when this is set, so without it the CLI is asked to extend a prompt it
            #: has never seen.
            #:
            #: Armed here and not in `send()`, because this is the reply-delivered case
            #: and only that one: a refine run as an *instruction* rewrites a draft that
            #: stays put, and there the draft is already the context.
            self.following_up = True
            # And the one place a result becomes something to say more about.
            self._refine_open = True
        elif revision != self.draft.revision:
            # A rewrite of text that no longer exists. Applying it would delete
            # whatever was said while the CLI was thinking, and would do it invisibly,
            # because what replaced the draft reads like a plausible draft.
            self.diag.write("stale", op=op, route="refine")
            self._emit("note", "discarded a stale rewrite — the draft moved on")
        else:
            self._post_hoc = None
            self._pending_rescue = None
            self.draft.set(revised)
            self._emit("note", done)
        self._after_draft_change()

    # -- actions -----------------------------------------------------------

    def voices(self) -> list:
        """What this machine can speak with. Empty when there is no engine at all.

        Cached in `speak`, and warmed at startup by `__main__` when the engine is
        available — which matters because the UI thread calls this to build the menu,
        and the uncached answer costs a PowerShell start-up (measured: 516 ms cold,
        0.01 ms warm). Left as a plain call rather than made async: it is warm by the
        time any menu opens, and a background thread here would be a second way to
        reach the engine for no benefit.
        """
        if self.speaker is None:
            return []
        from .speak import installed_voices

        return installed_voices()

    def set_voice(self, name: str | None) -> bool:
        """P9: choose the voice that reads the replies, and remember it.

        Saved immediately rather than at the next Send, which is where the profile is
        normally committed. A voice is chosen by listening to it, and someone who picks
        one and closes the app has still made the choice.
        """
        if self.speaker is None:
            return False
        self.speaker.use(name)
        if self.profile is not None:
            self.profile.voice = name
            self.profile.save()
        self._emit("note", f"voice: {name}" if name else "voice: engine default")
        return True

    def toggle_speech(self) -> bool:
        """Mute or unmute spoken replies mid-session. True when it will now speak."""
        self.muted = not self.muted
        if self.muted and self.speaker is not None:
            self.speaker.stop()
        live = getattr(self, "ask_live", None)
        if self.muted and live and live.hands_free:
            live.interrupt()
        if self.profile is not None:
            # Remembered, and saved now rather than at the next Send: a choice about how
            # someone wants to work, made just before closing the app, is still a choice.
            self.profile.read_answers = not self.muted
            self.profile.save()
        self._emit("note", "answers stay on screen" if self.muted
                   else "answers read aloud")
        return not self.muted

    def new_conversation(self) -> None:
        """Start again: the thread, the reply and the card, in one act.

        Root 4's other half. `Clear draft` cleared the draft and left the thread, the
        reply and the mode alive, so "clear prompt did not start fresh" was exactly
        right — a new conversation was three separate actions and one of them did not
        exist anywhere. The UI clears its own card off the back of this call.

        **The draft is deliberately untouched**, which is `toggle_mode`'s argument
        reused: words already spoken belong to the speaker whatever surface they were
        heading for, and somebody who says "new conversation" mid-sentence has not asked
        to lose the sentence. `Clear draft` is still the thing that clears a draft.

        An answer still in flight is cancelled at the operation id rather than waited
        for: it belongs to a conversation that no longer exists, and `_pump_ask` drops a
        result whose op has moved.
        """
        self.thread.clear()
        self._new_exchange()
        self.reply = ""
        self._ask_held = None
        self._ask_op = None
        self._voice_conversation = None
        self._ask_stop.set()
        self._busy_pick.set()
        if self.waiting_on is not None:
            self.waiting_on = None
            self._emit("busy", "")
        self._refine_open = False
        self._emit("conversation", "")
        self._emit("note", "new conversation")

    # -- screen context (decisions.md 2026-12-03, 2026-12-04) ------------------

    @property
    def screen_armed(self) -> bool:
        """True while a screenshot is waiting to go with the next question."""
        return self.screen_shot is not None

    @property
    def screen_taking(self) -> bool:
        """True while the picture the user asked for is still being taken."""
        return self._screen_taking

    def set_screen_mode(self, mode: str) -> None:
        """When Ask may carry a picture: "click", "always" or "never" (`SCREEN_MODES`)."""
        if mode not in SCREEN_MODES:
            raise ValueError(f"screen is one of {', '.join(SCREEN_MODES)}")
        self.screen_mode = mode
        if self.profile is not None:
            self.profile.screen = mode
            self.profile.save()
        if mode == "never":
            self.stop_desktop()
            native = getattr(self.desktop_eye, "native", None)
            stop_native = getattr(native, "stop", None)
            if callable(stop_native):
                stop_native()
            self.want_screen(False)
        self._emit("note", SCREEN_MODE_NOTE[mode])

    def _local_display_pending(self):
        pending = getattr(self.desktop_eye, "pending", None)
        return getattr(pending, "local", False) is True

    def stop_desktop(self):
        if eye := getattr(self, "desktop_eye", None):
            eye.stop()

    def arm_screen(self) -> None:
        """Toggle the picture for the next question: the eye's click."""
        if self.desktop_eye and self.desktop_eye.installed:
            if self.desktop_eye.available:
                self.desktop_eye.open()
            return
        self.want_screen(not (self.screen_shot is not None or self._screen_taking))

    def want_screen(self, on: bool) -> None:
        """Picture the window you were in for the next question (`on`), or drop it.

        **The user decides, every time.** bol lets the agent look whenever it likes;
        Flow does not, for the reason the workspace decision gave (decisions.md
        2026-08-02): a guess about what you meant is worse than a visible act. So the
        eye's click takes the picture *now* - the window as it is when you ask for it,
        not as it is by the time the CLI gets round to looking - the outline round that
        window says so for as long as it waits, and the next Ask carries it. "always"
        (`SCREEN_MODES`) is the same act made by every Ask hold instead of a click, with
        the same outline in front of it.

        The capture runs off this thread. `PrintWindow` waits on the window it is
        picturing, and a hung app would otherwise freeze the pill with it.
        """
        busy = self.screen_shot is not None or self._screen_taking
        if not on:
            if busy:
                self._screen_gen += 1
                self._drop_screen()
                self._screen_taking = False
                self._emit("note", "your window stays here - the question goes without it")
                self._resume_ask()
            return
        if busy:
            return
        if self.screen_mode == "never":
            self._emit("note", "pictures of your window are off - Flow Home, Ask and Refine")
            return
        if self.desktop_eye and self.desktop_eye.installed:
            # Window auto-capture and spoken triggers never consent to an entire display.
            return
        probe = self.window_probe
        if not callable(probe):
            self._emit("note", "no window to picture here - screen context needs "
                               "the Windows pill")
            return
        try:
            hwnd = probe()
        except Exception:
            hwnd = None
        app = self.target_app if isinstance(self.target_app, str) else ""
        self._screen_gen += 1
        gen = self._screen_gen
        self._screen_taking = True

        def work() -> None:
            shot, why = screen.capture(hwnd, app)
            self.post(lambda: self._screen_taken(gen, shot, why))

        threading.Thread(target=work, daemon=True, name="screen").start()

    def _screen_taken(self, gen: int, shot, why: str) -> None:
        """The capture's result, back on the session's thread."""
        if gen != self._screen_gen or self._closed:
            # Dropped, or quit, while the picture was being taken.
            screen.discard(shot)
            return
        self._screen_taking = False
        if shot is None:
            self._emit("note", why)
        else:
            self.screen_shot = shot
            self.diag.write("screen", armed=True)
            if self._ask_held is None:
                self._emit("note", f"your {self._screen_name(shot)} window goes with "
                                   f"the next question")
        self._resume_ask()

    def _picture_if_asked(self, words: str) -> None:
        """Picture the window you were in when your words ask to be shown it.

        "What's on my screen", "look at this", "what do you see": said in Ask, the window
        goes with that question (decisions.md 2026-12-04, "Say it"). The eye was the only
        way in, and the owner could not find it; a spoken request is the user's act just
        as a click is, and it is said back the same way - `screen: Code` as it leaves,
        "saw Code" on the answer. The picture is of the window as the words end, which is
        the window they were about: Flow never takes the focus while you talk."""
        if (self.mode != CONVERSE or self.screen_mode == "never"
                or self.screen_shot is not None or self._screen_taking
                or not screen.asks_to_see(words)):
            return
        self.want_screen(True)

    def _resume_ask(self) -> None:
        """Send the question that was waiting for its picture, with it or without it."""
        held, self._ask_held = self._ask_held, None
        if held is not None:
            self._start_ask(*held)

    def _ask_waited_too_long(self, gen: int) -> None:
        """The picture a question is waiting for never came: send it without one."""
        if self._ask_held is not None and gen == self._screen_gen:
            self._screen_gen += 1
            self._screen_taking = False
            self._emit("note", "that window would not be pictured in time - "
                               "the question went without it")
            self._resume_ask()

    @staticmethod
    def _screen_name(shot) -> str:
        """What the note calls the pictured window: its app, bounded, or "".

        The executable and never the title (`target_title`), with `.exe` taken off
        because nobody says it."""
        app = os.path.splitext(getattr(shot, "app", "") or "")[0]
        return app[:WORKSPACE_LEAF_MAX] or "current"

    def _drop_screen(self) -> None:
        shot, self.screen_shot = self.screen_shot, None
        screen.discard(shot)

    @property
    def asking(self) -> bool:
        """True while a question is out with the agent CLI, from the pill or the page."""
        return self._ask_op is not None

    @property
    def waited(self) -> float:
        """Seconds the agent CLI call in flight has been out, or 0.0 with none.

        For a surface to count on screen. A wait with no number on it reads as a hang
        long before it is one - and a grounded question is a real wait, measured at
        14-20 s here - so the panel says how long it has been rather than leaving a
        blue ring to carry it. A fact pulled by the surface, like `capturing`.
        """
        if self._ask_op is not None:
            return max(0.0, time.perf_counter() - self._ask_started)
        if self._refine_op is not None:
            return max(0.0, time.perf_counter() - self._refine_started)
        return 0.0

    def stop_ask(self) -> bool:
        """Stop the current agent answer and ignore anything it returns afterwards."""
        if self._ask_op is None and self._ask_held is None:
            return False
        self._ask_held = None
        self._ask_op = None
        self._voice_conversation = None
        self._ask_stop.set()
        self._busy_pick.set()
        if self.waiting_on is not None:
            self.waiting_on = None
            self._emit("busy", "")
        self.stop_desktop()
        self._emit("note", "answer stopped")
        self._settle_state()
        return True

    def ask(self, question: str, *, spoken=False, implement=False) -> str:
        """Flow Home's composer: a typed question, into the conversation on screen.

        Returns "" when it is on its way, or the reason it is not — which the page shows,
        the way the pill's own refusals are said rather than swallowed.

        The same path a spoken question takes from `send()` — the thread, the framing,
        the workspace, the context budget — so a conversation can move between the pill
        and the page mid-sentence. Composer answers respect Read answers aloud
        while leaving the pill's mode and panel alone.
        """
        question = (question or "").strip()
        if not question:
            return "type a question first"
        if self._ask_op is not None or self._ask_held is not None:
            return "still waiting on the last answer"
        if not self._provider() and not self._local_display_pending():
            return "no agent CLI found - install claude or codex and sign in to it"
        if implement:
            last = self.exchanges[-1] if self.exchanges else {}
            if (self._screen_taking or not last.get("native_id") or last.get("kind") != ANSWERED
                    or not self.workspace or path_key(last.get("ws")) != path_key(self.workspace)
                    or last.get("cli") != getattr(agents.conversation_cli(self), "name", None)
                    or (getattr(vars(self).get("ask_live"), "hands_free", False) is True
                        and getattr(self.profile, "hands_free_excerpts", True) is False)):
                return "Reopen the plan in its original workspace."
        if implement or not self._local_display_pending():
            self.thread.add(question)
        if implement:
            self._start_ask(question, typed=True, implement=True)
        elif spoken:
            self._start_ask(question, typed=True, spoken=True)
        else:
            self._start_ask(question, typed=True)
        return ""

    def resume(self, conv: str, entries: list[dict]) -> str:
        """Carry on a kept conversation: its turns become the thread the next question
        is asked into, from the pill or from the page. "" when done, else why not.

        The thread is rebuilt from the kept turns in their order, as `send()` and
        `_pump_ask` would have built it, and bounded by `Thread` the same way — so the
        CLI sees exactly what it would have seen had the conversation never stopped, up
        to the budget it always had. The workspace is not switched: the page says which
        one the next answer will be grounded in, and moving the pill's ground because a
        page was opened is a bigger act than anybody asked for.
        """
        if self._ask_op is not None or self._ask_held is not None:
            return "still waiting on the last answer"
        turns = [e for e in entries
                 if e.get("kind") in (ASKED, ANSWERED) and (e.get("text") or "").strip()]
        if not turns:
            return "that conversation has nothing to carry on from"
        # Resuming must never send an earlier project's thread to the active agent.
        if any(path_key(e.get("ws") or None) != path_key(self._refine_cwd)
               for e in turns if e["kind"] == ASKED):
            return "Choose the original workspace to resume this conversation, or start a new chat."
        self.thread.clear()
        for e in turns:
            if e.get("cli") in ("ollama", "local-api"):
                continue
            text = e["text"].strip()
            self.thread.add(text if e["kind"] == ASKED else f"(reply) {text}")
        self.conversation = conv
        self._voice_conversation = None
        self.exchanges.clear()
        self.exchanges.extend(entries)
        answers = [e for e in turns if e["kind"] == ANSWERED]
        questions = [e for e in turns if e["kind"] == ASKED]
        self.reply = answers[-1]["text"] if answers else ""
        self._last_question = questions[-1]["text"] if questions else ""
        self._emit("conversation", "")
        self._emit("note", f"carrying on a conversation of {len(questions)} question"
                   + ("" if len(questions) == 1 else "s"))
        return ""

    def _new_exchange(self) -> None:
        """A fresh conversation id and an empty page for it, wherever the thread is
        cleared as a topic switch. The id is what keeps the history file's turns of
        one conversation together, and the page's "Now" in step with the CLI's."""
        self.stop_desktop()
        self.conversation = new_id()
        self.exchanges.clear()
        self._ask_typed = False

    def toggle_mode(self, to: str | None = None) -> str:
        """P9: one action cycles dictate → refine → converse. Returns the new mode.

        `to` is the chooser's form of the same switch — the mode menu's radios
        and `--converse` at launch. A cycle of three cannot serve "choose
        Converse": one blind flip from DICTATE lands on REFINE now, which is
        precisely the defect a three-way cycle does not announce. A `to` that
        names the current mode is a no-op, the way selecting an already-ticked
        radio anywhere else in this app is.

        Deliberately does not touch the draft. Someone who has dictated three sentences
        and then decides they want to ask about them rather than paste them should not
        have to say it again — the words are the same words either way. That holds for
        all three modes: the thing being corrected is a prompt either way.
        """
        if to is None:
            to = {DICTATE: REFINE, REFINE: CONVERSE,
                  CONVERSE: DICTATE}[self.mode]
        if to == self.mode:
            return self.mode
        self.mode = to
        # A Refine result belongs to the mode that made it. The surface closes its
        # panel on this event; the session lets go of it here, so a Send that arrives
        # by a hotkey or the spoken trigger after a round trip through another mode
        # cannot be read as more of it.
        self._refine_open = False
        self._post_hoc = None
        self._pending_rescue = None
        self._refine_failed = False
        if self._paste_run is not None and not self._corrects_pastes():
            self._end_paste_run("you switched modes")
        # The one clearing the revision cannot do, because this deliberately does
        # not touch the draft. Asking about words is a different intent from having
        # mis-dictated them, and the chip should not survive the change of mind.
        self._last_append = None
        self._emit("mode", self.mode)
        if self.mode in (REFINE, CONVERSE):
            self._prewarm()
        if self.mode == CONVERSE:
            self._live_until = None
            self._start_live()
        else:
            self._end_free_talk("stopped talking freely - you left Ask")
            if self.live is not None:
                self._live_until = time.monotonic() + LIVE_LINGER_SEC
        # Named after the button that is actually on screen. This used to say "Send asks
        # the CLI" while the chip renamed itself to "Ask", so the app announced one verb
        # and displayed another — and the first person to read both concluded the mode
        # had not really changed. In converse mode there is no Send anywhere; saying so
        # is free, and the same class of defect as the chip whose label the grammar
        # rejected.
        if self.mode == CONVERSE:
            who = self._provider()
            # Names the provider and says what that means, in the one sentence somebody
            # reads when they switch. "the CLI" was true and told nobody anything: the
            # point is not which executable runs, it is that the words go off the
            # machine to whatever that executable is signed into.
            # And where it is asked *from*. Naming the workspace on every switch is what
            # pays for the risk the owner accepted when they chose an explicit path over
            # a guessed one: a workspace set months ago goes stale silently, so the
            # mitigation has to be that it is on screen rather than that it is clever.
            where = (f", grounded in {self._refine_cwd}" if self._refine_cwd
                     else ", with no project behind it")
            self._emit("note",
                       f"converse mode - Ask sends the draft to {who}, and the question "
                       f"leaves this machine{where}"
                       if who else
                       "converse mode - no agent CLI on PATH, so Ask has nothing to send")
        elif self.mode == REFINE:
            who = self._provider(chat=False)
            # The same work as converse's sentence: the provider, the fact that the
            # words leave the machine, and the workspace they leave *from* — which in
            # this mode is the point of the exercise, because the workspace is the
            # CLI's system role (design/compact/README.md).
            where = (f", grounded in {self._refine_cwd}" if self._refine_cwd
                     else ", with no project behind it")
            self._emit("note",
                       f"refine mode - Send shapes the draft via {who}, and the words "
                       f"leave this machine{where}"
                       if who else
                       "refine mode - no agent CLI on PATH, so Refine has nothing to send")
        else:
            self._emit("note", "dictate mode - Send pastes into the focused window"
                       if self.pastes
                       else "dictate mode - Send copies the draft, and you paste it")
        return self.mode

    def _extending_refine(self) -> bool:
        """Whether this Send is a second hold about a Refine result still on the panel.

        Three things, all necessary. **A surface that shows what is being extended**
        (`refine_says_more`). **Refine.** And **a result that is still there**
        (`_refine_open`), which is a flag of its own because nothing else in the
        session means exactly that - see where it is declared.

        `can_say_more` is the same answer for a surface to read, so the panel's heard
        block appends on exactly the holds whose words will be sent together
        (`CompactPill._say_more`). One answer, asked twice, is what stops the surface
        showing "extending" while the CLI is asked cold, or the reverse.
        """
        return (self.refine_says_more and self.mode == REFINE and self._refine_open)

    @property
    def refine_doing(self) -> str:
        """What the rewrite in flight is doing, for a surface to say while it waits:
        "writing that as an email" for a kind, and something true for an instruction -
        "make it shorter" is not writing anything *as* anything."""
        if self._refine_polish:
            return kinds.get(self.refine_kind).doing
        return "rewriting that as asked"

    @property
    def can_say_more(self) -> bool:
        """Whether the next Refine hold adds to the result on screen. For a surface."""
        return self._extending_refine()

    @property
    def refine_heard(self) -> str:
        """What the Refine in flight, or the last one, was made from: the words the CLI
        was handed. A second hold's is everything heard so far; a spoken "make it an
        email" leaves it the first hold's words. Read by the panel's heard block, so
        what is on screen under "heard" is what was sent and not only the last hold."""
        return self._refine_before

    def restore_refine(self) -> bool:
        """Replace the newest landed Refine with the words it was made from."""
        run = self.paste_run
        top = run.top if run is not None and run.pastes else None
        if top is None or not top.heard:
            return False
        self._fix_paste(run, "change", top.heard, "my words back")
        return True

    def end_refine(self) -> None:
        """The surface has put the last Refine result away, so the next hold starts
        again.

        **The surface decides this, because only the surface knows.** A result is
        something to say more *about* only while somebody can see it, and the session
        cannot tell a panel that is up from one that was closed with Esc ten minutes
        ago: `following_up` and `_refined` look the same either way. Without this call
        a hold over a closed panel drew a fresh heard block on screen while the CLI was
        handed the old words in front of the new ones - a rewrite of text the user
        could no longer see and had not asked to extend.

        Only `_refine_open` goes. `following_up` is also the shipped surface's "follow
        up" verb, and `_refined` is what marks a later paste as refined in History;
        neither is this method's to end.
        """
        self._refine_open = False

    def _refine_source(self, text: str, extending: bool,
                       restyle: str | None) -> tuple[str, str | None]:
        """What a Refine-mode Send hands the CLI, and as which kind.

        **A first hold** is the words as said, and the kind is whatever the window in
        front calls for (`None` here, resolved by `_start_refine`).

        **A second hold says more**, and what the CLI gets is *everything heard so far*:
        the first hold's words and this one's, as one dictation. That is what the panel
        is showing in its heard block, so the result is a rewrite of exactly what is on
        screen. It replaces a mechanism that never ran. The second hold used to be sent
        alone, with the first as "thread context" - and `send()` cleared the flag that
        attached the context before the call that read it, so the CLI was asked to shape
        "and cap it at three attempts" into a prompt with no idea what "it" was
        (measured 2026-11-22: the second call's text was the second hold's six words
        and its context was `[]`). Joining the two is also the better design, not just
        the working one: every brief already keeps only the correction where a speaker
        corrects themselves, so "actually make it Wednesday" said as a second hold is a
        correction the model applies, rather than a note it is told not to repeat.

        The kind stays what the result on screen is. A second hold is more of the same
        piece of writing; re-reading the window would let a click on another app, in the
        seconds between the two holds, turn the back half of an email into a prompt.

        **A spoken kind** ("make it an email") is not more words at all. The first
        hold's words are written again, as the kind asked for.
        """
        if not extending:
            return text, None
        # What the result on screen was made from. `_refine_before` and not
        # `_refined["heard"]`: with `_refine_open` true it is exactly that, and it does
        # not depend on a record another kind of rewrite also writes.
        heard = self._refine_before.strip()
        if restyle is not None:
            return heard, restyle
        return f"{heard} {text.strip()}".strip(), self.refine_kind

    def send(self, dictate: bool = False, *, writing_style: str = "") -> str:
        """Hand off the draft and reset.

        `dictate` hands the draft back to paste whatever the mode is: hands-free only
        dictates (decisions.md 2026-11-24), so a pause while the pill is on Refine or Ask
        lands the words as said rather than sending them to the CLI.

        In dictate mode the caller injects the returned text (stage 8). In converse
        mode the text goes to the CLI instead and the caller gets "" — there is nothing
        to paste, and returning the text anyway would paste the question into whatever
        window happened to have focus. Refine mode is the same shape as converse from
        here: the draft goes to the CLI to be shaped, the caller gets "", and the
        shaped text arrives later as a `reply` — what a surface pastes, and when, is
        the surface's decision, not this method's.

        Both refusals below say so out loud. Send is a button, and a button that does
        nothing when pressed reads as broken — which is exactly how it was reported.
        """
        if dictate and not self.draft.text.strip():
            return ""
        if not self.draft.text.strip():
            # Named for the button that was pressed and for what is on screen while it
            # says this. In converse the chip reads **Ask**, and the card behind it is
            # showing the question, its answer and the turns before them — so "nothing to
            # send - the draft is empty" was three names for two things, and it read as
            # Flow denying the conversation it was displaying. Reported that way on
            # 2026-08-06: "even though there is context". The draft really was empty; the
            # sentence was talking about the wrong object.
            refusal = ("nothing to ask - say a question first" if self.mode == CONVERSE
                       else "nothing to refine - the draft is empty"
                       if self.mode == REFINE
                       else "nothing to send - the draft is empty")
            self._emit("note", refusal)
            return ""
        # The in-flight calls, not `state`: the state is a display of what is happening
        # and routing can move it, while these two are the fact itself.
        if self._ask_op is not None or self._ask_held is not None:
            self._emit("note", "still waiting on the last answer")
            return ""
        if self._refine_op is not None:
            self._emit("note", "still rewriting - one moment")
            return ""
        self._playback_handoff = None
        self._post_hoc = None
        self._pending_rescue = None
        self._refine_failed = False
        text = self.draft.text
        raw_text = text
        from_speech = self._is_speech_origin()
        styled = (self.mode == DICTATE and kinds.valid(writing_style))
        if not styled and (dictate or self.mode == DICTATE):
            # Expand only on dictation handoff, after command routing. The saved
            # text cannot trigger a second command, Ask request or Refine prompt.
            from . import snippets
            from .lexicon import Lexicon

            lexicon = getattr(self.asr, "lexicon", None)
            if isinstance(lexicon, Lexicon) and from_speech:
                text = snippets.expand(lexicon.path, text)
            if self._playback_revision == self.draft.revision:
                self._playback_handoff = (text, self.draft.revision + 1, self._playback_ids)
        self.draft.clear()
        # Cleared here rather than in `_after_draft_change`, which send() does not call:
        # a stale timestamp would leave the countdown armed against an empty draft.
        self._settled_at = None
        # Read before `following_up` is cleared a few lines down, which is the whole of
        # a defect: Refine's second hold was meant to *say more* about the result on the
        # panel, and by the time `_start_refine` asked whether it was a follow-up the
        # answer had already been reset. See `_refine_source`.
        extending = False if dictate else self._extending_refine()
        # Naming a style out loud is dictation (decisions.md 2026-11-24): there is no
        # spoken restyle, so a second hold is always more of the same piece.
        restyle = None
        if restyle is None and not (self.mode == CONVERSE and self._local_display_pending()):
            # A spoken "make it an email" is a command about the result, not a turn of
            # the thread: recalled later it would be a prompt that reads "make it an
            # email". Keep the unexpanded text so local snippet secrets never enter the thread.
            self.thread.add(raw_text)
        # P8: send is the natural commit point — rare, user-initiated, and the moment
        # a session's corrections have proved themselves by surviving to a handoff.
        # Owed rather than paid: the caller pastes the text this returns, and the write
        # goes after the keystroke rather than in front of it.
        self._request_save()
        self.following_up = False
        self.gate.reset()
        self._utter = []
        self._emit("draft", "")
        if styled:
            self._start_refine("", text=text, polish=True, reply=True, kind=writing_style)
            return ""
        if dictate:
            self._set_state(State.IDLE)
            return text
        if self.mode == CONVERSE and text.strip():
            self._start_ask(text)
            return ""
        if self.mode == REFINE and text.strip() and self._grow_piece(text):
            return ""
        if self.mode == REFINE and text.strip():
            # Refine is a mode here, not an instruction: the polish pass over the
            # whole draft, with the workspace as the CLI's system role — the same
            # `_refine_cwd` the action form already runs from. The result comes back
            # as a `reply`, not a rewrite: the raw words are already in the thread,
            # and the draft the rewrite would have been checked against is gone.
            source, kind = self._refine_source(text, extending, restyle)
            self._start_refine("", text=source, polish=True, reply=True, kind=kind)
            return ""
        self._set_state(State.IDLE)
        return text

    def _start_ask(self, question: str, typed: bool = False, live_task: bool = False,
                   spoken: bool = False, implement: bool = False) -> None:
        """P9: put the draft to the CLI off the hot path (R11) and wait for the reply.

        `typed` is a question from Flow Home's composer rather than from the pill; see
        `ask` for what that changes when the answer lands. `live_task` is one the live
        voice handed over: its answer goes back to the voice to say.
        """
        if not typed and not live_task:
            self._picture_if_asked(question)
        if self._screen_taking:
            # The eye was clicked a moment before the release, and the picture is not
            # back yet. The question waits for it - briefly, never for a hung window.
            self._ask_held = (question, typed, live_task, spoken, implement)
            gen = self._screen_gen
            timer = threading.Timer(
                SCREEN_WAIT_SEC, lambda: self.post(lambda: self._ask_waited_too_long(gen)))
            timer.daemon = True
            timer.start()
            return
        workspace = self._refine_cwd
        ws_trusted = bool(workspace and self.is_workspace_trusted(workspace))
        keep_history = self._keep_history()
        if implement and workspace and not ws_trusted:
            self._emit("error", "Trust this workspace in Settings before letting the agent edit files")
            return
        op = self._ask_op = self._next_op()
        self._ask_typed = typed
        self._ask_live = live_task
        self._ask_live_task = question if live_task else ""
        # Decided from the request, before the answer exists to bias the guess. The
        # flag outlives the call because the *speaker* needs it when the answer lands.
        artifact = self._ask_artifact = is_artifact_request(question)
        hands_free = getattr(vars(self).get("ask_live"), "hands_free", False) is True
        excerpts = not hands_free or getattr(self.profile, "hands_free_excerpts", True) is not False
        desktop = (self.desktop_eye.take() if self.desktop_eye and not live_task
                   and not implement and self.screen_mode != "never" else None)
        native = bool(self._refine_cwd or hands_free) and not live_task and not desktop

        if native or desktop:
            framed = kept = question
            style_text = perspective_text = ""
        else:
            framing = ask_framing(self._refine_cwd)
            # The selected perspective (decisions.md 2026-11-24): a viewpoint the answer is given
            # from, carried after the grounding and counted in the same budget.
            perspective_name, perspective_text = self._ask_preference(perspectives)
            style_name, style_text = self._ask_preference(answer_styles)
            preferences = sorted(filter(None, (
                perspectives.clause(perspective_name, perspective_text),
                answer_styles.clause(style_name, style_text),
            )), key=len)
            # Share the remaining space fairly, reserving at least half for the question.
            space = max(0, REFINE_MAX_CHARS - len(framing) - min(len(question), REFINE_MAX_CHARS // 2))
            for index, preference in enumerate(preferences):
                part = preference[:space // (len(preferences) - index)]
                framing += part
                space -= len(part)
            budget = max(0, REFINE_MAX_CHARS - len(framing))
            kept = question if len(question) <= budget else question[-budget:]
            framed = kept + framing

        self._remember_recent(RECENT_ASKED, question)
        # Recorded from the *user's* words, like the note and the trace above it, and
        # before the answer exists: this is what a kept exchange is headed with, and a
        # heading naming the framed string would name a sentence nobody said.
        self._last_question = question
        # The page's half and the file's half of the same fact, one shape for both.
        # The workspace is kept whole: a conversation reopened next week has to say
        # which project it was about, and the leaf alone cannot tell two "api"s apart.
        # The armed screenshot goes with this question and no other: taken off the
        # session here, so a second question cannot carry it too, and handed to the
        # worker, which deletes it once the CLI is done with it.
        shot, self.screen_shot = self.screen_shot, None
        # A pinned agent no route can show a picture to (kiro-cli) is asked without it,
        # not refused: with the screen on "always" a refusal meant no Ask at all (the
        # owner, 2026-12-05). Dropped here, before the note and the history name it.
        # kiro-cli would not be helped by one anyway: given a picture with Ask's prompt it
        # stopped reading the working folder (decisions.md, "The picture no longer
        # decides").
        route = agents.config(self, chat=True)
        cli = route["cli"]
        if (shot is not None and cli is not None
                and not can_see(cli, self.use_acp)):
            screen.discard(shot)
            shot = None
            self._emit("note", f"{cli.name} takes no picture - asking without it")
        local_display = getattr(desktop, "local", False) is True
        seen = "display" if desktop else self._screen_name(shot) if shot is not None else ""
        self.screen_seen = "" if desktop else seen
        entry = make_entry(ASKED, question, conv=self.conversation,
                           ws=self._refine_cwd,
                           via="live" if live_task else "typed" if typed and not spoken else "voice",
                           cli=getattr(desktop, "engine", "ollama") if local_display else self._provider() or "", outcome="asked",
                           screen=getattr(shot, "app", "") or ("window" if shot else ""))
        self.exchanges.append(entry)
        self.egress.append(entry)
        self.history.keep(entry)
        self.diag.write("ask", op=op, chars=len(question), source=entry["via"],
                        project=bool(excerpts and self._refine_cwd),
                        access="code" if implement else "plan" if native else "chat",
                        sent=len(kept), mode=self.mode, artifact=artifact,
                        screen=shot is not None)
        started = self._ask_started = time.perf_counter()
        self._set_state(State.ASKING)
        # The moment of egress names the ground. The startup line and the mode-switch
        # note both name the workspace and both had scrolled away by the time the
        # misfire that decided this was asked; this note is on screen at exactly the
        # moment the name is worth reading. No workspace → the note is unchanged, not
        # suffixed: the absence of a name is itself legible, and "· (not set)" would
        # be noise on the common case.
        who = "local vision" if local_display else self._provider() or "nobody — no CLI on PATH"
        where = self._workspace_leaf()
        if style_text:
            who += f" · {style_name}"
        if perspective_text:
            who = f"{who} through the {perspective_name} perspective"
        # The moment of egress names the picture too: what leaves the machine is said as
        # it leaves, the workspace decision's rule.
        if seen:
            where = f"{where} · screen: {seen}" if where else f"screen: {seen}"
        self._emit("note", f"asking {who} · {where}…" if where else f"asking {who}…")
        sent = len(kept)
        if sent < len(question):
            # Worse than the Refine case and worded to say so: `ask()` sends the tail
            # and discards the head, so the answer is to a question the user did not
            # ask. Nothing reattaches anything here.
            self._emit(
                "note",
                f"only the last {sent} characters of the question went — "
                "the CLI never saw the start of it",
            )
        # The thread already holds this question (send() added it), so the context is
        # every *earlier* turn — passing the current one would ask the CLI not to
        # answer the thing it was just asked.
        voice_options = {}
        context = []
        if native:
            from .voice_workspace import Conversation
            prior = Conversation(workspace=workspace if excerpts else None,
                                 excerpts=excerpts, implementing=implement,
                                 trusted=ws_trusted, keep_history=keep_history)
            last = next((e for e in reversed(self.exchanges)
                         if e.get("kind") == ANSWERED and not e.get("failed")), {})
            if (keep_history and last.get("native_id") and last.get("cli") == getattr(cli, "name", None)
                    and path_key(last.get("ws")) == path_key(prior.workspace)):
                prior.provider = last["cli"]
                prior.native_id = last["native_id"]
            self._voice_conversation = prior
            voice_options["conversation"] = prior
        else:
            self._voice_conversation = None
            context = self.thread.tail(ASK_CONTEXT_CHARS)[:-1]
            behind = len(self.thread.turns) - 1
            if behind > len(context):
                self._emit("note", f"the CLI saw the last {len(context)} of {behind} "
                                   f"earlier turns - the older ones did not fit")

        # This question's own stop, raised when it is dropped (a new conversation) as
        # well as when Flow quits: over ACP the agent then stops within a frame instead
        # of finishing an answer nobody will see.
        stop = self._ask_stop = threading.Event()
        halt = _AnyOf(self._cancel, stop)

        first = True

        def piece(text: str) -> None:
            nonlocal first
            if first and text.strip():
                first = False
                self.diag.write("ask_stage", op=op, effect="public_text",
                                ms=round((time.perf_counter() - started) * 1000))
            # The agent's reader thread: hop to this one, and show the piece only if
            # the question it belongs to is still the one being asked.
            self.post(lambda: self._partial_reply(op, typed, text))

        def say(text: str) -> None:
            self.post(lambda: self._emit("note", text) if op == self._ask_op else None)

        def work() -> None:
            passed_over: list[str] = []
            image = shot.path if shot is not None else None
            image_app = getattr(shot, "app", "") if shot is not None else ""
            try:
                target = None if voice_options or desktop else self._open_session(op, halt, say)
                result = None
                if desktop:
                    result = desktop.answer(question, route, self.ask_timeout, halt, piece)
                    if getattr(desktop, "failure", ""):
                        self.diag.write("ask_stage", op=op, effect="desktop_failed", reason=desktop.failure)
                    if not result:
                        result = None, "No desktop answer. Check the target before retrying."
                if target is not None:
                    result = ask(framed, cwd=self._refine_cwd, context=[], cancel=halt,
                                 artifact=artifact, cli=named(target.agent),
                                 timeout=self.ask_timeout,
                                 model=route.get("preferences", {}).get("models", {}).get(target.agent, route["model"]),
                                 effort=route.get("preferences", {}).get("efforts", {}).get(target.agent, route["effort"]),
                                 skipped=passed_over,
                                 health=self.cli_health, use_acp=True, on_chunk=piece,
                                 session_id=target.session_id,
                                 image=image, image_app=image_app)
                    if result[0] is None and not halt.is_set():
                        say(f"could not reach your {target.agent} session ({result[1]}) - "
                            f"asking a side chat instead")
                        result = None
                if result is None:
                    acp_enabled = bool(self.use_acp and keep_history and (not workspace or ws_trusted))
                    result = ask(framed, cwd=workspace, context=context, **voice_options,
                                 cancel=halt, artifact=artifact,
                                 timeout=self.ask_timeout, **route,
                                 skipped=passed_over, health=self.cli_health,
                                 use_acp=acp_enabled, on_chunk=piece,
                                 image=image, image_app=image_app)
            except (OSError, ValueError, RuntimeError) as exc:
                result = None, f"Ask could not prepare the workspace ({type(exc).__name__})"
            finally:
                # Whatever happened - answered, refused, timed out, cancelled - the agent
                # is finished with the picture, and nothing else ever reads it.
                screen.discard(shot)
            with self._ask_lock:
                # Written after `ask` returns and read under this lock, which is what
                # makes the list safe to hand across: the worker owns it until here.
                if not halt.is_set():
                    self._ask_result = (op, result, tuple(passed_over))

        threading.Thread(target=work, daemon=True, name="ask").start()

    # -- the live voice (`flow.live`) ------------------------------------------------

    def _live_on(self) -> bool:
        return self.live is not None and self.mode == CONVERSE

    def set_live_voice(self, on: bool) -> bool:
        """The live voice on or off, remembered. True if the setting changed.

        Refused, said, where it cannot run - without the extra or without codex - so the
        switch never claims a voice that will not come."""
        on = bool(on)
        if on == self.live_voice:
            return False
        if on:
            why = live.available()
            if why:
                self._emit("note", why)
                return False
        self.live_voice = on
        if self.profile is not None:
            self.profile.live_voice = on
            self._request_save()
        self.diag.write("live", ok=on)
        if not on:
            self._end_free_talk("")
            self._end_live()
            self._emit("note", "live voice off - Ask answers on screen, as before")
        elif self.mode == CONVERSE:
            self._start_live()
        else:
            self._emit("note", "live voice on - it starts when you switch to Ask")
        return True

    def _start_live(self) -> None:
        """Connect the voice, in the background: about seven seconds, and what is said
        meanwhile is kept for it (`live.BACKLOG_SEC`)."""
        if not self.live_voice or self.live is not None or self._closed:
            return
        why = live.available()
        if why:
            self._emit("note", why)
            return
        voice = live.Live(lambda kind, text: self.post(
            lambda: self._live_event(voice, kind, text)))
        self._live_heard = ""
        self.live = voice
        voice.start()
        # Said every time it connects, not once: this is the moment words start
        # leaving the machine as sound, which Flow's own voice never does.
        self._emit("note", "live voice: connecting to codex's voice - what you say "
                           "in Ask goes to OpenAI as audio")

    def _end_live(self) -> None:
        voice, self.live, self._live_until = self.live, None, None
        if voice is not None:
            voice.stop()

    def _pump_live(self) -> None:
        if (self._live_until is not None and self.mode != CONVERSE
                and time.monotonic() >= self._live_until):
            self._end_live()
        if self.free_talk:
            now = time.monotonic()
            voice = self.live
            if (self.state is State.LISTENING or self._holding or self.asking
                    or (voice is not None and voice.talking)):
                self._free_heard_at = now
            elif now - self._free_heard_at >= FREE_TALK_IDLE_SEC:
                self._end_free_talk("stopped talking freely - two minutes of silence; "
                                    "tap the Ask keys to start again")

    def _held_turn(self, blocks) -> list:
        """The blocks of a hold as the voice should hear them: every word, and no pause
        longer than `HOLD_PAUSE_SEC`, so one hold is one turn. Quiet is the gate's own
        judgement (its floor and margin), asked without moving it."""
        threshold = self.gate.floor_db + self.gate.margin_db
        keep = []
        for block in blocks:
            if rms_db(block) > threshold:
                self._hold_pause = 0
            else:
                self._hold_pause += len(block)
                if self._hold_pause > HOLD_PAUSE_SEC * SAMPLE_RATE:
                    continue
            keep.append(block)
        return keep

    def toggle_free_talk(self) -> bool:
        """A tap of the Ask keys: talk with the live voice without holding anything.
        True if the microphone is open for it when this returns.

        Push-to-talk was the whole of the live voice, and the owner's report was the
        honest reading of that: a conversation you hold a key for every sentence of is
        not a conversation. So a tap opens the microphone in Ask and leaves it open; the
        voice hears you whenever it is not talking. It is still half-duplex - with no
        echo cancellation it would hear itself - so a press is still how you cut in.

        **Only with the live voice, and silently refused without it.** The Ask keys'
        tap was taken away on 2026-11-24 because a hand that brushed them found the
        microphone open with nothing said; without the voice there is nobody to talk
        to, so a tap still does nothing at all.

        Raises what `start()` raises; the pill renders it, as it does for an arm.
        """
        if self.free_talk:
            self._end_free_talk("")
            return False
        if self.mode != CONVERSE or not self.live_voice:
            return False
        if self.live is None:
            self._start_live()
            if self.live is None:
                return False  # refused, and `_start_live` said why
        if not self._mic_started:
            self.start()
        self._ptt_opened = False
        self.free_talk = True
        self._free_heard_at = time.monotonic()
        self.diag.write("live", state="free")
        self._emit("note", "talking freely - the voice hears you whenever it is not "
                           "talking; hold the Ask keys to cut in, tap them to stop")
        return True

    def _end_free_talk(self, why: str) -> None:
        """Talking freely is over: the microphone closes, unless a hold is down - then
        that hold's release closes it, as a hold's always does."""
        if not self.free_talk:
            return
        self.free_talk = False
        self.diag.write("live", state="free_end")
        if self._holding:
            self._ptt_opened = True
        elif self._mic_started:
            self.pause()
        self._emit("disarm", "free talk")
        if why:
            self._emit("note", why)

    def _live_event(self, voice, kind: str, text: str) -> None:
        if voice is not self.live:
            return  # an ended conversation's last words
        if kind == "ready":
            who = self._provider() or "your agent"
            self._emit("note", f"live voice on - hold to talk, or tap the Ask keys to "
                               f"talk freely; {who} does the work, and a press stops "
                               f"the voice")
            self.diag.write("live", state="ready")
        elif kind == "heard":
            self._live_retelling = False
            self._live_heard = text
        elif kind in ("saying", "said"):
            if self._ask_op is None and not self._live_retelling:
                # What the voice says to small talk, as it says it. While a question is
                # out, and while it retells the answer, the card is the agent's.
                window = getattr(self, "flow_window", None)
                if window is not None:
                    if not window.visible or getattr(window.current, "kind", "") != "conversation":
                        window.open("conversation")
                    if kind == "saying":
                        self._emit("window_partial", text)
                    else:
                        # A live exchange stays in this window. It does not
                        # become part of a delegated agent's request or history.
                        if self._live_heard:
                            self.exchanges.append(make_entry(
                                ASKED, self._live_heard, conv=self.conversation, via="live"))
                            self._live_heard = ""
                        self.exchanges.append(make_entry(
                            ANSWERED, text, conv=self.conversation, via="live"))
                        self._emit("answer", text)
                elif kind == "saying":
                    self._emit("reply_partial", text)
        elif kind == "task":
            self._live_heard = ""
            if self._ask_op is not None or self._ask_held is not None:
                self._emit("note", "still waiting on the last answer")
                return
            self.diag.write("live", state="task", chars=len(text))
            self._start_ask(text, live_task=True)
            window = getattr(self, "flow_window", None)
            if window is not None:
                window.open("conversation")
        elif kind == "closed":
            self.live = None
            self._end_free_talk("")
            self.diag.write("live", state="closed", ok=not text)
            if text:
                self._emit("note", f"live voice ended ({text}) - Ask answers on "
                                   f"screen; the next hold connects again")

    # -- hand-off jobs ("go do it") -------------------------------------------------

    def hand_off(self) -> bool:
        """"go do it": the task on screen goes to an agent working in the background.

        The task is the draft when one is held - the words just said are the
        instruction - and otherwise the exchange on screen: the question and the answer
        that worked it out, so the agent starts where the conversation got to. It goes
        to the agent that gave that answer, or the first one Flow can reach over ACP.

        Plan, then ask (`flow.jobs`): the agent plans read-only and changes nothing
        until the plan is approved on the card. Refuses out loud, like every verb.
        """
        if not self._refine_cwd:
            self._emit("note", "nothing handed off - a job needs a project folder; "
                               "pick one first")
            return False
        if not self.is_workspace_trusted(self._refine_cwd):
            self._emit("error", "Trust this workspace in Flow Home → Settings → Workspaces before handing off a job.")
            return False
        draft = self.draft.text.strip()
        if draft:
            task, title = draft, draft
        elif self.reply and self._last_question:
            task = (f"{self._last_question}\n\nWhat we worked out so far:\n{self.reply}")
            title = self._last_question
        else:
            self._emit("note", "nothing to hand off yet - ask something first")
            return False
        agent = self._job_agent()
        if not agent:
            self._emit("note", "nothing handed off - a job needs an agent over ACP: "
                               "claude-agent-acp, codex-acp, kimi, opencode, kiro-cli "
                               "or copilot")
            return False
        if draft:
            self._post_hoc = None
            self._pending_rescue = None
            self.draft.clear()
            self._after_draft_change()
        words = title.split()
        title = " ".join(words[:8]) + ("..." if len(words) > 8 else "")
        job = self.jobs.start(agent, task, title, self._refine_cwd)
        self.diag.write("handoff", n=job.num, provider=agent, chars=len(task))
        self._emit("note", f"handed to {agent}: {title} - it plans first and asks "
                           f"before changing anything")
        self._emit("job", str(job.num))
        return True

    def _job_agent(self) -> str:
        """Who a hand-off goes to: the agent that answered, or the first one reachable."""
        names = [self._reply_agent] if self._reply_agent else []
        if self._cli is not None:
            names.append(self._cli.name)
        names += [c.name for c in self._available()]
        return next((n for n in names if n in acp.ROUTES and self.jobs.can_run(n)), "")

    def answer_job(self, num: int, option_id: str) -> bool:
        """The card's answer to what job `num` asked (`Jobs.answer`)."""
        ok = self.jobs.answer(num, option_id)
        if ok:
            self.diag.write("job_answer", n=num, ok=True)
            self._emit("job", str(num))
        return ok

    def stop_job(self, num: int) -> bool:
        ok = self.jobs.stop(num)
        if ok:
            self._emit("job", str(num))
        return ok

    def _job_changed(self, job: jobs.Job) -> None:
        """A job moved, on this thread now: say so, and tell the surfaces."""
        if job.state == jobs.NEEDS_YOU and job.question is not None:
            self._emit("note", f"{job.agent} needs you: {job.question.title}")
        elif job.state == jobs.DONE:
            self._emit("note", f"{job.agent} finished: {job.title}")
        elif job.state == jobs.FAILED:
            self._emit("note", f"{job.title}: {job.reason}")
        elif job.state == jobs.STOPPED:
            self._emit("note", f"{job.title}: {job.reason or 'stopped'}")
        self.diag.write("job", n=job.num, state=job.state.replace(" ", "_"))
        self._emit("job", str(job.num))

    def _open_session(self, op: int, halt, say):
        """The agent session already open for this project, ready to be asked, or None.

        Runs on the question's own thread: the lookup is a process (0.3 s for claude)
        and a busy session is waited for, neither of which may hold the pill's frame.

        **Busy is waited for, not interrupted.** claude's terminal sessions can only be
        reached as a copy, and a copy asked while the terminal is working could split
        the conversation in two; so the question waits for it to finish, says so, and
        goes to a side chat if it is still working when the wait runs out. Meanwhile
        the card offers the other two answers (`choose_busy`): a side chat now, or a
        copy of the busy session anyway, which knows the task but not what the
        terminal is doing this minute.
        """
        if not self.use_acp or not self._keep_history() or not self._refine_cwd or not self.is_workspace_trusted(self._refine_cwd):
            return None
        cli = agents.config(self, chat=True)["cli"]
        names = [cli.name] if cli is not None else [c.name for c in available()]
        target = sessions.find(self._refine_cwd, names)
        if target is None:
            return None
        where = "terminal" if target.kind == "interactive" else "background"
        label = f' "{target.name[:40]}"' if target.name else ""
        if target.busy:
            say(f"your {target.agent} session is working in the {where} - "
                f"asking it when it is done")
            busy = target
            self._busy_choice = ""
            self._busy_pick.clear()
            self.post(lambda: self._set_waiting_on(op, busy))
            try:
                end = time.monotonic() + self.ask_timeout
                while target is not None and target.busy:
                    if halt.is_set():
                        return None
                    pick = self._busy_choice if self._busy_pick.is_set() else ""
                    if pick == "side":
                        say("asking a side chat instead, as you chose")
                        return None
                    if pick == "copy":
                        say(f"asking a copy of your {target.agent} session{label} while it "
                            f"works - it will not know what the {where} is doing now")
                        return target
                    if time.monotonic() >= end:
                        say(f"your {target.agent} session is still working - "
                            f"asking a side chat instead")
                        return None
                    # Woken at once by a choice on the card; otherwise looked at again.
                    self._busy_pick.wait(BUSY_POLL_SEC)
                    if not self._busy_pick.is_set():
                        target = sessions.find(self._refine_cwd, names)
            finally:
                self.post(lambda: self._set_waiting_on(op, None))
            if target is None:
                return None
        say(f"asking your {target.agent} session{label} from the {where} - a copy of it, "
            f"so the {where} will not show this")
        return target

    def _set_waiting_on(self, op: int, target) -> None:
        if op != self._ask_op:
            return
        self.waiting_on = target
        self._emit("busy", f"{target.agent}\t{target.name}" if target is not None else "")

    def choose_busy(self, choice: str) -> bool:
        """What to do about a question waiting for a busy session: "side" asks a side
        chat now, "copy" asks a copy of the busy session anyway, "wait" keeps waiting
        (what happens if nobody chooses)."""
        if self.waiting_on is None or choice not in ("side", "copy", "wait"):
            return False
        self.diag.write("busy_choice", route=choice)
        if choice != "wait":
            self._busy_choice = choice
            self._busy_pick.set()
        return True

    def _partial_reply(self, op, typed: bool, text: str) -> None:
        """The answer so far, for the surface that asked: shown while it grows."""
        if op != self._ask_op or not text:
            return
        if (controller := vars(self).get("ask_live")) is not None and getattr(controller, "hands_free", False):
            controller.partial(op, text)
        # The shortcut may already have returned to Dictate. Route by the
        # answer surface, independent of the current recording mode.
        if getattr(self, "flow_window", None) is not None:
            self._emit("window_partial", text)
        elif not typed:
            self._emit("reply_partial", text)

    def _pump_ask(self) -> None:
        with self._ask_lock:
            pending, self._ask_result = self._ask_result, None
        if pending is None:
            return
        op, (answer, note), skipped = pending
        if op != self._ask_op:
            return
        self._ask_op = None
        typed, self._ask_typed = self._ask_typed, False
        for_voice, self._ask_live = self._ask_live and self.live is not None, False
        self._trace_cli("ask", op, answer is not None, note, skipped)
        self._say_down()
        secs = round(time.perf_counter() - self._ask_started, 1)
        if answer is None:
            # Non-destructive by construction: the question is still in the thread, so
            # "say that again" and a retry both still work.
            self._emit("error", f"ask failed ({note})")
            if for_voice:
                self.live.result(f"The agent could not answer: {note}. Say so in a sentence.")
            self.reply = ""
            # Kept as an answer that did not come, so the page shows the question
            # answered by the reason rather than hanging there as if still asked.
            entry = make_entry(ANSWERED, "", conv=self.conversation, failed=note,
                               secs=secs)
            self.exchanges.append(entry)
            self.history.keep(entry)
        else:
            self.reply = answer
            self._reply_agent = (note or "").split(" ", 1)[0].strip().lower()
            self._remember_recent(RECENT_ANSWERED, answer)
            # Recorded as a turn so the next question inherits it — this is what makes
            # "and what about the other one?" mean anything.
            if note not in ("ollama", "local-api"):
                self.thread.add(f"(reply) {answer}")
            native = getattr(self, "_voice_conversation", None)
            entry = make_entry(ANSWERED, answer, conv=self.conversation, cli=note, secs=secs,
                               ws=native.workspace if native else None,
                               native_id=native.native_id if (native and getattr(native, "keep_history", True)) else None,
                               implemented=True if native and native.implementing else None,
                               plan_ready=True if native and native.plan_ready else None)
            self.exchanges.append(entry)
            self.history.keep(entry)
            # Spoken questions share the conversation transcript with typed
            # questions. Keep the speech policy separate from where we render.
            in_window = getattr(self, "flow_window", None) is not None
            self._emit("answer" if typed or in_window else "reply", answer)
            if for_voice:
                # The voice says it, in its own words: the prompt has it summarise
                # anything long, which is on the card in full.
                agent = self._reply_agent or "the agent"
                said = answer if len(answer) <= LIVE_RESULT_CHARS else (
                    answer[:LIVE_RESULT_CHARS] + " ... (the rest is on their screen)")
                # With the question it answers: told only the answer, the voice
                # folded "tell me about this project" into "what is on the screen", and
                # the owner heard only the last part answered (2026-12-05).
                self.live.result(f'They asked: "{self._ask_live_task}". Result from '
                                 f'{agent}: {said} Say it so every part of what they '
                                 f'asked is answered, each in its own words.')
                self._live_retelling = True
            elif (self.speaker is not None and not self.muted
                  and not ((owner := vars(self).get("ask_live")) and owner.owns_answer(op))):
                spoken = answer
                if self._ask_artifact:
                    lines = answer.count("\n") + 1
                    if (lines > ARTIFACT_SAY_MAX_LINES
                            or len(answer) > ARTIFACT_SAY_MAX_CHARS):
                        # The work is on screen in full; the voice only points at it.
                        spoken = f"a {lines}-line answer is on screen"
                requested = time.monotonic()
                if self.speaker.say(spoken) is False:
                    self.diag.write("ask_stage", effect="playback_failed", op=op)
                    self._emit("error", "Playback failed · check your audio output and try Read aloud")
                else:
                    self.diag.write("ask_stage", effect="voice_dispatch", op=op)
                    self._answer_playback = (op, requested - secs, requested)
            # One sentence, both facts. A fallback that rescues a call is good news and
            # still has to be legible: without the tail, a 40 s wait answered by the
            # third CLI looked exactly like a fast first-choice answer, and the provider
            # the pill named was not the one that spoke.
            self._emit("note", f"answered via {note}" if not skipped
                       else f"answered via {note}, after {'; then '.join(skipped)}")
        if (live := vars(self).get("ask_live")) is not None:
            live.completed(op, answer, note or "")
        # Not IDLE: the microphone was open for the whole wait, so there may be a draft
        # by now — and a rewrite of it may already be out. Reporting nothing held would
        # also stop the countdown that was running on that draft, silently.
        self._settle_state()

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Pump until no decode or refine is outstanding. For tests and harnesses."""
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            self.tick()
            if (
                not self.worker.busy
                and self._refine_op is None
                and self._ask_op is None
                and not self._utter
            ):
                return True
            time.sleep(0.02)
        return False
