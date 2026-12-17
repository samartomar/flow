# Retired Whisper measurements

These results belong to the builds in the [pre-retirement source](https://github.com/samartomar/flow/tree/262801ab8c5227b3424e38338064f083d2da9d1c).
The scripts, flags and decoder settings below describe those experiments.
See [current qualification](../english-qualification.md) for Parakeet.

## Lexicon cost

In the [EdAcc experiment](../../.bench/accent/lexicon-small.en.json) with `small.en`,
including terms that were spoken recovered 27–34% of otherwise missed rare
words at about 3% relative word error cost. When none occurred, word error
rose 14–38% relative. With 61 terms the rates went from 0.221 to 0.252 and
0.223 to 0.265. Even eight terms took 0.201 to 0.278.

The [old loader](https://github.com/samartomar/flow/blob/262801ab8c5227b3424e38338064f083d2da9d1c/flow/lexicon.py)
limited the combined list to 64 entries to avoid silent truncation inside
a term at 223 prompt tokens. Substitutions after decoding need no prompt.

## Translation task

- `task="translate"` — English output for any spoken language, on Whisper only: Parakeet v3
  writes the language that was spoken (decisions.md 2026-12-10). On the multilingual GPU tier
  this is Whisper's trained X→English task, so Hindi (or Hinglish) dictation lands as English
  text on purpose rather than as an emergent side effect of the pinned `language="en"` token —
  which already translated in practice but could flip to Latin-script transliteration on longer
  monolingual stretches. The English-only CPU tiers ignore the task token inside
  faster-whisper, so nothing changes there.

## Send word experiments

The second experiment reversed the first decision. See the recorded
[short](../../.bench/accent/trigger-bias-short-large-v3-turbo.json) and
[conversational](../../.bench/accent/trigger-bias-large-v3-turbo.json) results.

### The trigger word reaches the decoder, and a near miss says so

*Whisper only.* This section and the next one measured `hotwords`, which Parakeet and
Apple speech accept and ignore (`parakeet.py`, `native.py`). They stay as the record of
what was measured on Whisper. The near-miss notice and the whole-utterance rule apply on
every engine.

Root 5 of the first-contact verdict, and the widest of the five: **the trigger word fails
every voice but the owner's, silently.** Three mechanisms stacked. The `hotwords`
parameter has been wired since the lexicon shipped and nothing ever put the send word in
it, so the one word whose recognition decides whether a spoken command works at all was
the only word Flow never biased toward. The match is exact whole-utterance equality. And
a miss lands in the draft as text with no note, so the user's evidence that the feature
exists is that nothing happened. Recognition had been measured at exactly one
microphone; the 2026-07 accent audit predicted this by name.

> **Withdrawn 2026-08-05, on measurement. The first mechanism was a safety defect and is
> gone; the other two stand.** The paragraph below describes what shipped between b7bc6aa
> and its removal, and is kept because the reasoning was reasonable and the numbers are
> the only thing that refuted it. See "The send word is never biased toward" below.

`Transcriber._standing_bias` merges the configured send words into the **final** decode's
bias — merged rather than either/or, which is the difference from the rescue path, where
a caller-supplied bias replaces everything because a rescue is aimed at one utterance.
The triggers go in **front** of the lexicon, because the list is capped and a trigger
that fell off the end of a full lexicon would be the same silent failure one layer down.
Final only: a partial is never routed and never matched against a trigger. The session
republishes them before every final decode, from the live profile, so a word renamed
through the menu biases the very next utterance rather than the next launch.

**`hotwords` is not free, and this is where that was measured** (2026-08-04). The
selfdrive opening decodes as two sentences with an empty prompt and as one with *any*
word in it — a lexicon term or a trigger word, it makes no difference which — 3/3
deterministic each way. Two sentence-final periods are the price of biasing at all. That
cost is not this feature's: any user who has ever taught Flow a word was already paying
it, and the harness was the only place still running without one. What it did do is make
two selfdrive scenarios fragile, because a sentence-level delete emptied the whole draft;
both use a word-level delete now, and the reason is written where they are.

`Session._note_near_miss` is the other half, and the point where Flow is better than its
reference — Wispr Flow types an unrecognised spoken command as text, quietly, exactly as
Flow did. An utterance of at most two words whose `phonetic.similarity` to a configured
trigger clears `NEAR_MISS_SIMILARITY` draws a note naming the word. **Notify, never
execute**: letting edit distance fire a send is a standing refusal, because a send is
irreversible in dictate mode and the whole grammar rests on a wrong edit costing one undo
while a wrong send costs a paragraph in a stranger's terminal. Routing is untouched and
the exact-match rule stands.

### The send word is never biased toward

2026-08-05, and it reverses the first of the three mechanisms above. `hotwords` is not a
scoring hint. faster-whisper encodes it into the `<|startofprev|>` prompt slot
(`transcribe.py:get_prompt`) — the same context `condition_on_previous_text=False` exists
to keep empty, and the one Whisper parrots out of when the audio is short or unsure. The
bias does not teach the decoder a word. It gives it a word to guess with.

Measured by `scripts/trigger_bias_bench.py`, two arms over the same clips, both through
`WhisperTranscriber.text(final=True)`:

| slice | model | WER none → bias | send word invented | **whole-utterance false SEND** |
|---|---|---|---|---|
| 300 conversational | `small.en` | 0.195 → 0.188 | 0 → 4 | 0 → 0 |
| 300 conversational | `large-v3-turbo` | 0.179 → **0.157** | 0 → 1 | 0 → 0 |
| 280 **short** | `small.en` | 0.534 → 0.624 | 0 → 26 | **0 → 6** |
| 280 **short** | `large-v3-turbo` | 0.458 → 0.501 | 0 → 14 | **0 → 6** |

The six are `UM`, `TOODLES`, `OF AZKABAN`, `I DON'T KNOW`, `TWO MONTHS`, `NO NO NO NO` —
each decoding to exactly `boom`, which is a whole-utterance match, which is a Send. A
filler sound while a draft is held pasted it into a terminal and pressed Enter. That is
not a word-error rate; it is the irreversible action the grammar is built to make rare,
and the whole-utterance rule was doing its job — the bias was manufacturing whole
utterances for it to match. **The stronger model is no safer**: `large-v3-turbo` produces
the same six. Model quality is not the variable; a prompt on a low-information utterance
is.

**The accuracy column does not point one way, and the row that helps is the honest
problem with this entry.** On `small.en` the conversational slice moves −0.007 toward the
bias, inside the sampling noise. On `large-v3-turbo` it moves −0.021, same sign on all
five groups — a real 12% relative gain, not noise. That is worth knowing and it is not a
case for biasing toward the *send word*: it says some `<|startofprev|>` content suits long
conversational audio, and any neutral string would test that without arming a Send. The
two effects also do not trade against each other — the utterances that gain are long ones,
which could never have fired a Send however they decoded, and the utterances that lose are
short ones, which are the only ones that can. A neutral-prompt experiment is the follow-up
this leaves open.

**A gate on utterance length was tried first and was exactly backwards.** `edits._trigger`
matches the whole utterance, so an utterance long enough to hold more than "enter <word>"
can never fire a Send — from which it follows that the bias is only *useful* on short
ones, and only *harmful* on long ones. The second half is false. Short is where the prompt
dominates, so gating to short kept the bias precisely where all six false sends were.
Recorded because the reasoning is tempting and only the numbers catch it.

What stays: the lexicon, which is words the user actually says and whose cost is priced in
the file's own comments, and `_note_near_miss`, which reads phonetic similarity off text
the decoder produced unprompted and only ever speaks. `Session._finalise` no longer
publishes the send words onto the transcriber, and `Transcriber` no longer has a
`trigger_words` attribute at all.

## Earlier performance and packaging

The original [decoder settings and load measurements](https://github.com/samartomar/flow/blob/262801ab8c5227b3424e38338064f083d2da9d1c/docs/architecture.md#5-decoding),
[GPU comparison](https://github.com/samartomar/flow/blob/262801ab8c5227b3424e38338064f083d2da9d1c/docs/architecture.md#the-decode-runs-on-the-gpu-when-there-is-one),
[verification logs](https://github.com/samartomar/flow/blob/262801ab8c5227b3424e38338064f083d2da9d1c/docs/architecture.md#verification)
and [Windows measurements](https://github.com/samartomar/flow/blob/262801ab8c5227b3424e38338064f083d2da9d1c/docs/guide.md#measured)
remain attached to that revision.
