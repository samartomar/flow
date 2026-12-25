"""Spoken replies (P9, optional half) through the speech engine Windows already has.

R16 caps this project at three declared dependencies, so a TTS *package* is not an option
for the engine that has to be there. `System.Speech.Synthesis` is part of .NET on every
Windows install and is reachable through PowerShell, which is how `scripts/` already
synthesises the SAPI control voice for the benchmarks. Nothing is installed, and on this
path nothing leaves the machine.

That is the floor and not the ceiling. `installed_voices` records why it cannot be raised
from inside Windows — every reachable voice is the 2013 generation, and the natural voices
Windows 11 installs are unreachable by any public API — so two more engines are offered
alongside this one, each an optional extra so a default install still declares three
dependencies:

- `flow/piper.py`, local neural speech from a downloaded model. Nothing leaves the
  machine, and it is the one that works on macOS and offline.
- `flow/edge.py`, the Microsoft natural voices. The only way to hear them, and the one
  part of Flow that sends anything out — the text of each spoken reply, keyless, and only
  once someone has installed the extra *and* chosen one of its voices. See its first
  paragraph, and `docs/architecture.md` §"What leaves the machine".

Everything below is the Windows path, apart from `MacSay`. `Speaker` routes between the
engines on the name of the chosen voice, and nothing else in Flow knows there is more
than one.

**On a Mac the native engine is `say`, not PowerShell** (docs/mac-plan.md, Phase 4). There
is no PowerShell and no `System.Speech` there, and `/usr/bin/say` ships with every macOS,
speaks the voices the user picked in System Settings > Accessibility > Spoken Content,
needs no permission and no network, and costs no dependency. It is one process per reply
rather than a long-lived host, and the two reasons that rule out per-reply PowerShell do
not hold for it: killing `say` stops the sound (it plays the audio itself, and measured
here it exits 2 ms after SIGTERM), and its start-up is not PowerShell's — see `MacSay` for
the time to first audio. `NATIVE` names which of the two this machine has; Piper and the
natural voices stay the opt-in extras they are on Windows.

**One long-lived host process, not one per reply.** The obvious implementation shells
out per utterance, and it is wrong twice: PowerShell costs ~700 ms of startup before
the first phoneme, and a subprocess that has already been launched cannot be told to
stop talking. Keeping one process alive and writing commands to its stdin makes the
reply interruptible, and it is what lets `speaking` be answered at all.

**`speaking` is the important part of this module, not `say`.** The microphone is gated
on it (`Session._pump_audio`), because without echo cancellation Flow cannot tell its own
voice from the user's — it hears the reply, opens the gate, and transcribes itself into
the next question. A VAD does not help: the speakers really are producing speech. So the
host is asked what the engine is doing, and the answer decides whether the microphone
counts as evidence.

**Built unless refused (`--no-speak`), not only when asked for.** This was off by
default at first, on the argument that a voice starting unbidden in a shared office is a
worse first impression than no voice at all. That is true of dictate mode and wrong
about converse mode, where the user has explicitly asked for a conversation — and it
made the feature unreachable by the route people actually take, since someone who finds
converse mode with ctrl+alt+M mid-session cannot go back and add a launch flag.
Entering converse mode is the opt-in; `Session.muted` is the runtime toggle.
"""

from __future__ import annotations

import base64
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import NamedTuple

# The only thing this module borrows from the CLI adapter, and it is borrowed rather than
# copied for the reason `resolve` gives: a second resolver is how the two halves of a
# lookup come to disagree. Nothing in `refine` imports back, so this stays a leaf edge.
from .refine import trusted

#: Rate is -10..10, 0 being the engine default. Slightly quick: these are short answers
#: to a developer who is waiting, not an audiobook.
DEFAULT_RATE = 1

#: How long to wait for the engine to list what is installed. Generous: this is one
#: PowerShell start-up, it happens once per session, and returning an empty list would
#: read as "you have no voices" rather than "the query was slow".
LIST_TIMEOUT_SEC = 15.0

#: How often to ask the host whether it is still talking. The host is idle between
#: utterances — `SpeakAsync` returns immediately — so this is a pipe round trip and not
#: work. It only has to be fine enough that the microphone reopens promptly once the
#: answer ends.
POLL_SEC = 0.1
HOST_MAX_FAILURES = 3
HOST_RETRY_COOLDOWN_SEC = 30.0

#: A ceiling on how long `speaking` may report True, derived from the text.
#:
#: This gates the microphone, so a latched True would leave Flow permanently deaf — a
#: far worse failure than a little leaked echo. The ceiling is therefore enforced by the
#: *reader* in `speaking`, not by the watcher thread: even if the host wedges and the
#: watcher blocks forever on its read, suppression still expires on schedule.
#:
#: Measured on this machine at rate 1: a 15-word sentence took 4.9 s, so about 3 words a
#: second. Half that rate plus 5 s of slack is generous without being unbounded.
WORDS_PER_SEC = 1.5
CEILING_SLACK_SEC = 5.0

#: Bootstrap run once in the host. `SpeakAsync` rather than `Speak` so the host stays
#: responsive to the next command — that is what makes an interruption possible.
_BOOTSTRAP = (
    "Add-Type -AssemblyName System.Speech;"
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
    "$s.Rate = {rate};"
)

#: Text arrives base64-encoded. An answer can contain quotes, dollar signs, backticks
#: and newlines — every one of which is PowerShell syntax — and no amount of escaping
#: is as safe as not putting the text in the command line at all.
#:
#: `| Out-Null` is load-bearing now that stdout is a pipe we read: `SpeakAsync` returns a
#: Prompt object, and PowerShell formats a bare return value onto stdout. Unread that was
#: invisible; against the state protocol below it would be noise interleaved with the
#: answers, and the microphone gating depends on reading those cleanly.
_SAY = (
    "$s.SpeakAsyncCancelAll() | Out-Null;"
    "$s.SpeakAsync([Text.Encoding]::UTF8.GetString("
    "[Convert]::FromBase64String('{b64}'))) | Out-Null;"
)

_STOP = "$s.SpeakAsyncCancelAll() | Out-Null;"

#: Base64 for the same reason the text is: a voice name is data, and `SelectVoice` on a
#: name that is not installed throws. Wrapped in try/catch so a stale name in a profile
#: — a voice uninstalled since it was chosen — leaves the engine on its default instead
#: of killing the host and taking every spoken reply with it.
_SELECT = (
    "try{{$s.SelectVoice([Text.Encoding]::UTF8.GetString("
    "[Convert]::FromBase64String('{b64}')))}}catch{{}};"
)

#: Marks a line of `_LIST` output. Same discipline as STATE_PREFIX: PowerShell can print
#: things nobody asked for, and a prefix is what stops one of them being read as a voice.
VOICE_PREFIX = "FLOWVOICE="

#: Ask the engine what it has. Runs in its own short-lived process rather than in the
#: speech host: it is wanted before the host exists (to validate `--voice` and to fill
#: the menu), it is asked once, and a query that hangs must not be able to wedge the
#: process that owns spoken replies.
#:
#: `$v.Enabled` is checked because a disabled voice is enumerated and cannot be selected.
_LIST = (
    "[Console]::OutputEncoding=[Text.UTF8Encoding]::new();"
    "Add-Type -AssemblyName System.Speech;"
    "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
    "foreach($v in $s.GetInstalledVoices()){if($v.Enabled){$i=$v.VoiceInfo;"
    "[Console]::Out.WriteLine('" + VOICE_PREFIX + "'+$i.Name+'|'+$i.Gender+'|'+$i.Culture)"
    "}};$s.Dispose();"
)


#: Which PowerShell hosts the speech, in order of preference.
#:
#: This is not a style choice, it is the difference between three voices and nine.
#: `System.Speech` is a .NET API and the two editions ship different implementations of
#: it: Windows PowerShell 5.1 (.NET Framework) enumerates only the legacy SAPI5 token
#: store, PowerShell 7 (.NET) also reads the OneCore store. Measured on this machine —
#: powershell: David, Hazel and Zira Desktop. pwsh: those three plus David, Hazel, Susan,
#: George, Mark and Zira.
#:
#: What neither store holds is a natural voice, and this comment claimed the opposite
#: until it was tested. `installed_voices` records the mechanism in full; the short form
#: is that the MSIX package ships a valid SAPI token pointing at a registry hive that does
#: not exist, and an engine CLSID that is registered nowhere, so there is nothing for
#: `System.Speech` to enumerate under either host and nothing for WinRT to instantiate
#: either. Measured against a machine carrying AvaHD, Guy and Sonia.
#:
#: So preferring `pwsh` buys more voices, not better ones: three classic `TTS_MS_*_11.0`
#: tokens and six `MSTTS_V110_*`, all of them the 2013 generation. A better voice comes
#: from `flow/piper.py` or from nowhere.
#:
#: `pwsh` is not on every machine, hence the fallback — and 5.1 is, which is why the
#: fallback is guaranteed to work rather than merely likely.
HOSTS = ("pwsh", "powershell")

#: The engine that is always there: `say` on a Mac, SAPI everywhere else. Everything that
#: used to mean "the Windows voices" means "the native voices" now, and this is what says
#: which. A module constant rather than a check at each use so a test can stand a Mac's
#: engine up on Windows and the reverse, and both halves are exercised on either CI leg.
NATIVE = "say" if sys.platform == "darwin" else "sapi"

#: The engines whose voices come with the OS rather than from an extra.
NATIVE_ENGINES = ("sapi", "say")

#: macOS's speech engine, by its fixed location rather than by name, for the reason
#: `_stock_host` gives: `/usr/bin` is on the sealed system volume, so this path names
#: Apple's binary on every Mac and a workspace cannot put anything in its place.
SAY = "/usr/bin/say"

#: `say`'s own default rate, in words per minute. The man page does not state it, so it
#: was measured: a 15-word sentence rendered with no `-r` and with `-r 175` came out the
#: same length to the sample (3.936 s), and 150/200/220 did not. `say_wpm` scales from it.
SAY_WPM = 175

#: Apple's novelty voices: sound effects and characters rather than voices to be read to
#: in. Listed by name because `say -v '?'` prints nothing else that tells them apart (their
#: identifiers are `com.apple.speech.synthesis.voice.*`, but only the AppKit API returns
#: those). Kept in the list - somebody may want Zarvox - and sorted below every real voice
#: so a partial or gendered request never lands on one (`_legacy`).
SAY_NOVELTY = frozenset({
    "albert", "bad news", "bahh", "bells", "boing", "bubbles", "cellos", "good news",
    "jester", "organ", "superstar", "trinoids", "whisper", "wobble", "zarvox",
})

#: One line of `say -v '?'`: the name, which may hold spaces and parentheses
#: (`Eddy (English (UK))`), then the locale, then `#` and a sample sentence. Measured on
#: macOS 27.2: 184 voices, every line this shape.
_SAY_LINE = re.compile(r"^(?P<name>\S.*?)\s+(?P<locale>[a-z]{2,3}_[A-Za-z0-9]+)\s+#")

#: Resolved once, and used by *both* the enumeration and the speech host. They must be
#: the same executable: a menu built from voices `pwsh` can see, driving a host running
#: under 5.1, offers names that `SelectVoice` will refuse — and it refuses quietly, so
#: the reply would arrive in the default voice with nothing on screen to explain it.
_HOST: str | None = None


def _stock_host() -> str:
    """`HOSTS[-1]` by its fixed location rather than by name.

    Windows PowerShell 5.1 is part of the OS and lives at exactly this path on every
    install, which is what makes it the guaranteed fallback in the first place — so it can
    be *addressed*, and a thing that is addressed cannot be substituted.

    Not checked for existence deliberately. If it were somehow absent, `Popen` raises the
    `OSError` `_ensure` already handles and speech is simply off; a name that falls back to
    a search would instead start whatever answers to it. Failing closed is the point.
    """
    if os.name != "nt":
        return HOSTS[-1]
    return os.path.join(os.environ.get("SystemRoot") or "C:\\Windows",
                        "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def host() -> str:
    """The PowerShell that both speaks and enumerates, as a path rather than a word.

    It used to store the *name* it had looked up, which meant the lookup that decided
    PowerShell was available and the search that actually starts it were two different
    searches under two different rule sets, run seconds apart — and until `main()` closes
    it, both consult the current directory first. Keeping what `which` returned collapses
    them into one answer, and `refine.trusted` is what makes that answer a safe one.

    The fallback is `_stock_host()` and not `HOSTS[-1]`, which is a correction the probe
    made rather than a preference: a planted workspace holds *both* names, so both lookups
    are refused, and a bare name handed to `Popen` is resolved by `CreateProcess` — from
    the current directory first. The one branch that existed to be safe was the only one
    left reaching the planted file.
    """
    global _HOST
    if _HOST is None:
        _HOST = next(
            (found for h in HOSTS if (found := trusted(shutil.which(h)))), _stock_host()
        )
    return _HOST


def native_host() -> str:
    """The executable the native engine runs: `say` on a Mac, the PowerShell elsewhere.

    The question `host()` answers, asked of whichever engine this machine has. On a Mac
    `host()` has nothing true to say - there is no PowerShell to find, and the bare name it
    fell back to was the one shape the planted-workspace probe exists to refuse - so the
    answer there is `SAY`, a fixed path.
    """
    return SAY if NATIVE == "say" else host()


def abort_audio_queue(q: queue.Queue) -> None:
    """Evict at most one buffered item and enqueue EOF `None` for cancelled/expired epochs."""
    while True:
        try:
            q.put_nowait(None)
            return
        except queue.Full:
            try:
                q.get_nowait()
            except queue.Empty:
                pass


def push_audio_chunk(q: queue.Queue, item, active) -> bool:
    """Enqueue `item` without dropping chunks while `active()` remains True."""
    while active():
        try:
            q.put(item, timeout=0.05)
            return True
        except queue.Full:
            continue
    return False


def complete_audio_queue(q: queue.Queue, active) -> None:
    """Wait to enqueue EOF `None` while `active()` holds so buffered chunks are never evicted."""
    if not push_audio_chunk(q, None, active):
        abort_audio_queue(q)


class Voice(NamedTuple):
    """One installed voice, as its engine describes it.

    The last three fields arrived with the Piper backend and every one of them is
    defaulted, which is not tidiness — `Voice(name, gender, culture)` is written in tests,
    in `scripts/`, and by anything that reconstructs a row, and a required field would
    have broken all of them to record something only one engine has.

    `engine` is what `Speaker` routes on, and it is the only field a caller outside this
    module needs: `path` and `sample_rate` are Piper's, and mean nothing for a SAPI voice
    whose model is inside the OS.
    """

    name: str
    gender: str  # Male | Female | Neutral | NotSet
    culture: str  # en-US, en-GB, ...
    engine: str = "sapi"  # sapi | say | piper | edge
    path: str = ""  # Piper: the .onnx. edge, say: the name the engine takes. SAPI: unused.
    sample_rate: int = 0  # Piper: from the sidecar. SAPI: not ours to know.

    def describe(self) -> str:
        # Gender is dropped when the engine did not state it rather than rendered as
        # "notset", which is a field name leaking into a menu. Piper models mostly do not
        # carry one — see `piper._gender` for why that is left unguessed.
        if self.gender.lower() in ("notset", ""):
            return f"{self.name} ({self.culture})"
        return f"{self.name} ({self.gender.lower()}, {self.culture})"


#: Filled once per process by `installed_voices`. Voices do not appear mid-session, and
#: the query costs a PowerShell start-up.
_CACHE: list[Voice] | None = None
_VOICES_LOCK = threading.RLock()


def installed_voices(refresh: bool = False) -> list[Voice]:
    """Every voice this machine can speak with, from both engines. Empty if it has none.

    Windows first, then Piper. The order is what the menu renders, and it puts the voices
    that are always there above the ones that are there only if someone installed them.

    Worth knowing where the Windows half comes from, because for a long time this comment
    claimed something better was reachable and it is not. Measured on the development
    machine: the SAPI5 store holds three `... Desktop` voices, `System.Speech` under
    `pwsh` enumerates nine, so it reads the OneCore store too — three classic
    `TTS_MS_*_11.0` tokens plus six `MSTTS_V110_*`, every one of them the 2013 generation.

    The natural voices added through Narrator's settings are not among them, and the
    reason is more specific than "Windows registers no token". The MSIX package ships a
    complete and valid SAPI token — `TTS_MS_en-US_AvaNeural_11.0`, engine CLSID
    `{a12bdfa1-c3a1-48ea-8e3f-27945e16cf7e}` — but it declares its `categoryBase` as
    `HKLM\\SOFTWARE\\Microsoft\\Speech Server\\v11.0`, a hive that does not exist; a
    registry-wide search for the token name returns nothing, and the engine CLSID is
    registered in no COM store, so even a hand-written token would have nothing to
    instantiate. The definition lives only in the package's own `Registry.dat`, which
    Narrator loads in-process under package identity. `Windows.Media.SpeechSynthesis`
    `AllVoices` returns the same six OneCore voices, so WinRT is not a way round it.
    Measured against a machine carrying AvaHD, Guy and Sonia; none of the three enumerate
    under either host or either API.

    So installing more Windows voices cannot improve the reply, and that is what `piper`
    is for. See `flow/piper.py`.
    """
    global _CACHE
    with _VOICES_LOCK:
        if _CACHE is not None and not refresh:
            return list(_CACHE)
        every = all_voices(refresh=refresh)
        # The 2013 voices are offered only when nothing better is installed. They are not
        # removed outright, and the difference is the whole point: a default install declares
        # three dependencies and has neither extra, so SAPI is the only thing it can speak
        # with — dropping it unconditionally would make converse mode silent for everyone who
        # never opted in. Once a Piper model exists, nobody should be offered a voice from
        # 2013, so they disappear from the menu. A natural voice does not count: see `_offered`.
        #
        # Disappearing from the *menu* is not the same as becoming unreachable: `pick`
        # resolves against `all_voices`, so a profile or a `--voice` that names a Windows
        # voice still gets it, and `Speaker` still speaks it. Hidden, not withdrawn.
        # From the rows `all_voices` already holds, not a second `_sapi_voices()`: that was
        # a second PowerShell start-up — 439 ms measured — on the launch path of every
        # machine without a better engine, to list the same three voices again.
        _CACHE = _offered(every)
        return list(_CACHE)


def _offered(every: list[Voice]) -> list[Voice]:
    """What the menu shows, from every voice: the rule `installed_voices` explains.

    Only a *local* better voice hides the 2013 ones. Natural voices alone used to hide
    them too, and with the frozen download shipping the `edge` extra that left a machine
    with no Piper model offering only voices that send each reply to Microsoft — the
    local engine it had all along was gone from the menu (decisions.md 2026-11-08).
    Adding is not choosing, so the natural voices join the list beside Windows' rather
    than in place of them.
    """
    # Only SAPI's: the rule is about the 2013 generation, and a Mac's voices are not that
    # - they are the ones its owner picked in System Settings, Siri's and the downloadable
    # Premium ones among them - so a Piper model joins them rather than replacing them.
    if any(v.engine == "piper" for v in every):
        return [v for v in every if v.engine != "sapi"]
    return list(every)


_ALL: list[Voice] | None = None


def all_voices(refresh: bool = False) -> list[Voice]:
    """Every voice from every engine, including ones the menu no longer offers.

    `installed_voices` is what to show someone; this is what to resolve a name against.
    They differ only when a better engine is installed, and the split exists so that
    hiding the 2013 voices cannot break a saved profile that names one.
    """
    global _ALL
    with _VOICES_LOCK:
        if _ALL is not None and not refresh:
            return list(_ALL)
        from . import edge, piper

        _ALL = (edge.voices(refresh=refresh) + piper.voices(refresh=refresh)
                + _native_voices())
        return list(_ALL)


def voices_changed(engine: str) -> None:
    """One engine's voices changed under a running Flow — an engine added from Flow Home,
    a Piper voice downloaded or deleted there (`home.voicepacks`, decisions.md 2026-09-23).

    That engine alone is read again, and both lists are rebuilt from it and from what the
    other two already said. `refresh=True` would ask all three: a PowerShell start-up for
    Windows' voices, which did not change, and a request to Microsoft's service for a
    catalogue that did not either. The rule that hides the 2013 voices once a better one
    exists is `installed_voices`' own, applied the same way here.
    """
    global _ALL, _CACHE
    from . import edge, piper

    with _VOICES_LOCK:
        if engine == "piper":
            piper.voices(refresh=True)
        elif engine == "edge":
            edge.voices(refresh=True)
        native = ([v for v in _ALL if v.engine in NATIVE_ENGINES] if _ALL is not None
                  else _native_voices())
        every = edge.voices() + piper.voices() + native
        _ALL = every
        _CACHE = _offered(every)


def _native_voices() -> list[Voice]:
    """The voices the OS itself has: `say`'s on a Mac, SAPI's elsewhere."""
    return _say_voices() if NATIVE == "say" else _sapi_voices()


def say_wpm(rate: int) -> int:
    """`speak`'s -10..10 rate as `say -r` words per minute.

    10% per step from `SAY_WPM`, the same step `edge.rate_percent` takes, so one `rate`
    drives every engine the same way and `DEFAULT_RATE` is "a touch quick" on each.
    Clamped so the extremes stay intelligible.
    """
    return max(90, min(360, round(SAY_WPM * (1 + 0.1 * rate))))


def _say_voices() -> list[Voice]:
    """What macOS offers, from `say -v '?'`. Empty if it cannot be asked.

    English only, for the reason `edge.LOCALE_PREFIX` gives: `say` lists 184 voices across
    every language it speaks (macOS 27.2), and Flow produces English to read. The real
    voices first and the novelty ones last (`SAY_NOVELTY`), each in `say`'s own order.

    No gender: `say` does not print one, and reading it off a name is the guess
    `piper._gender` refuses. The AppKit API does carry one, but measured here it says
    `VoiceGenderNeuter` for 33 of the 43 English voices, so it would not have made
    `--voice female` work either, at the price of an `osascript` start-up (0.5 s).
    """
    try:
        out = subprocess.run(
            [SAY, "-v", "?"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=LIST_TIMEOUT_SEC,
        ).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        out = ""
    found: list[Voice] = []
    seen: set[str] = set()
    for line in (out or "").splitlines():
        m = _SAY_LINE.match(line.strip())
        if not m or not m["locale"].startswith("en_"):
            continue
        name = m["name"].strip()
        # Once per name. `say` can list one twice - seen here for `Samantha (English
        # (US))` - and two rows with one name would make the second unselectable, the
        # problem `piper._read` names its voices by file stem to avoid.
        if name in seen:
            continue
        seen.add(name)
        found.append(Voice(name, "NotSet", m["locale"].replace("_", "-"),
                           engine="say", path=name))
    found.sort(key=lambda v: v.name.lower() in SAY_NOVELTY)
    return found


def _sapi_voices() -> list[Voice]:
    """What Windows offers, via one short-lived PowerShell. Empty off Windows."""
    try:
        out = subprocess.run(
            [host(), "-NoProfile", "-NonInteractive", "-Command", _LIST],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=LIST_TIMEOUT_SEC,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        out = ""
    found: list[Voice] = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith(VOICE_PREFIX):
            continue
        parts = line[len(VOICE_PREFIX):].split("|")
        if len(parts) == 3 and parts[0]:
            found.append(Voice(*parts))
    return found


def default_voice() -> str | None:
    """What to speak with when nobody has asked for anything. None means "let SAPI decide".

    Hiding the 2013 voices from the menu was not enough on its own, and this is the other
    half of it. `Speaker(voice=None)` falls through to `System.Speech`'s own default, which
    is a Windows voice — so a machine with Piper installed, no `--voice` and no saved
    profile still *spoke* in the generation the menu had just stopped offering. The voices
    were hidden and used anyway, which is the worst of both.

    So: when a better engine is installed, the default is the best voice it offers, and
    `_legacy` decides "best" exactly as it does for `--voice female`. When none is, this
    returns None and the behaviour is what it always was — a default install has no extras
    and must not have its engine default taken away.

    **Never a natural voice**, on any machine. With both extras that means Piper; with
    only `edge` — which every frozen download is — it means None, so Windows speaks. This
    used to hand an edge-only machine its best natural voice, on the theory that
    installing the extra said which voices you wanted; the download ships the extra to
    everyone, so it said nothing, and every reply went to Microsoft without anybody
    choosing (decisions.md 2026-08-06, 2026-11-08). Sending a reply off the machine takes
    a choice, and a fallback is by definition not one.

    Deliberately *not* saved to the profile. It is a fallback, not a choice, and writing it
    down would turn "the best available voice" into "this specific voice", which would then
    go stale the day a better one is installed.
    """
    # A Mac's voices are offered beside a Piper model rather than hidden by it
    # (`_offered`), so on a Mac this is None whatever is installed: `say` speaks in the
    # voice chosen in System Settings, which is the Mac's own answer to "nothing asked".
    offered = installed_voices()
    if not offered or any(v.engine in NATIVE_ENGINES for v in offered):
        return None
    local = [v for v in offered if v.engine != "edge"]
    return min(local, key=_legacy).name if local else None


def _legacy(v: Voice) -> int:
    """Sort key that puts the older engine last when nothing else separates two voices.

    Three tiers now, and the first two are registry facts rather than opinions about how
    they sound: the `... Desktop` voices are registered in the SAPI5 token store, and the
    rest of what Windows offers is registered under Speech_OneCore. Measured on the
    development machine, where the SAPI5 store held three Desktop voices and OneCore held
    six more.

    The other two sort above both, and that ordering *is* a judgement — it is the reason
    the engines were added at all. `installed_voices` records what the Windows voices
    are: every one of them is the 2013 `MSTTS_V110` generation, and no newer one can be
    reached. A machine that went to the trouble of installing a Piper model or the
    natural voices did so to be heard in them.

    **Piper before the natural voices, and that one is a safety rule rather than a taste.**
    `flow/edge.py` is the only engine that sends anything off the machine, so installing
    the extra should make those voices *available*, not start using them. Ranked the other
    way, `pip install -e ".[edge]"` would have silently made the next spoken reply — and
    every one after it — a network round trip that nobody asked for.

    Since 2026-11-08 the natural voices sort below the Windows ones as well, so they are
    last of all. A gendered request is not a choice of engine: `--voice female` on a
    machine with Zira and Ava gets Zira, and reaches a natural voice only when nothing
    local matches at all. `default_voice` never returns one, whatever is installed —
    installing the extra was taken to say which voices you wanted, until the frozen
    download began shipping it to everyone. *Nothing at all was asked for* never selects
    the network engine. Naming a voice always gets that voice, from any engine.

    This only decides a request that names no voice, like `--voice female`. Asking for
    one by name always gets that one.
    """
    if v.engine == "piper":
        return 0
    if v.engine == "edge":
        return 4
    if v.engine == "say":
        # Apple's downloadable voices name their tier, and the tiers are Apple's own
        # ranking; the novelty voices are last for the reason `SAY_NOVELTY` gives.
        name = v.name.strip().lower()
        if name in SAY_NOVELTY:
            return 3
        return 1 if "(premium)" in name or "(enhanced)" in name else 2
    return 3 if v.name.strip().lower().endswith("desktop") else 2


def _select(name: str) -> str:
    b64 = base64.b64encode(name.encode("utf-8")).decode("ascii")
    return _SELECT.format(b64=b64)


def pick(want: str | None, voices: list[Voice] | None = None) -> str | None:
    """Resolve what someone asked for to a voice that is actually installed.

    `None` back means "no opinion — let the engine use its default", which is also what
    an unmatched request produces: a name that no longer exists must not silence the
    replies, and the caller says so rather than failing.

    Deliberately forgiving about how it is asked for, because the alternative is typing
    "Microsoft Zira Desktop" exactly. In order: the full name, then `male`/`female`,
    then any voice whose name contains what was typed. English is preferred when a
    gender matches several, since Flow only produces English to read.
    """
    # `all_voices`, not `installed_voices`: naming a voice must keep working after a
    # better engine hides the Windows ones from the menu. A profile written last month,
    # or a `--voice george` typed from habit, resolves to the voice it names. The
    # preference below is unaffected — the hidden voices sort last anyway.
    if voices is None:
        voices = all_voices()
        # A profile or `--voice` naming a natural voice that the cached catalogue does not
        # hold — first run, or the cache was deleted. Naming one is the choice that
        # allows the request, so this is the one launch-path caller that may ask the
        # service; nothing else on the way up does (`edge.voices`).
        if want and want.strip().lower().startswith("natural ") and not any(
                v.name.lower() == want.strip().lower() for v in voices):
            from . import edge

            if edge.available():
                voices_changed("edge")
                voices = all_voices()
    if not want or not voices:
        return None
    wanted = want.strip().lower()
    for v in voices:
        if v.name.lower() == wanted:
            return v.name
    if wanted in ("male", "female"):
        # Never route a generic gender request to the network engine (egress on Linux Lite).
        matching = [v for v in voices if v.engine != "edge" and v.gender.lower() == wanted]
        english = [v for v in matching if v.culture.lower().startswith("en")]
        for pool in (english, matching):
            if pool:
                return min(pool, key=_legacy).name
        return None
    partial = [v for v in voices if wanted in v.name.lower()]
    return min(partial, key=_legacy).name if partial else None

#: `say` reads `[[...]]` in its input as embedded speech commands, not as text: measured
#: here, `[[rate 400]]` inside a sentence cut its length from 1.88 s to 1.03 s, and
#: `[[volm 0]]` turns the rest of a reply silent. A reply is the model's text, and
#: commonly code - `[[ -f x ]]` is ordinary shell - so the pair is broken up and read as
#: the brackets it is.
_SAY_COMMAND = "[["


def say_safe(text: str) -> str:
    """`text` with no `[[` left in it. A single `str.replace` is not enough: it does not
    overlap, so `[[[rate 400]]` became `[ [[rate 400]]` and the command still ran
    (review 2026-12-06, measured by render time). Every `[` followed by `[` gets a space."""
    return re.sub(r"\[(?=\[)", "[ ", text)


class MacSay:
    """Speech through macOS's `say`, with the same five verbs `Speaker` exposes.

    **One process per reply.** The PowerShell host is long-lived because a launched
    PowerShell cannot be told to stop and costs ~700 ms to start; neither holds here. A
    reply is cut off by ending the process, and the start-up was measured (macOS 27.2,
    Apple silicon, default voice): `say` to the speakers took 1.35 s for a word whose audio
    is 0.75 s, so **~0.6 s to first audio**, and rendering the same word to a file took
    0.56 s. A `say` started early and left waiting on stdin saved ~0.15 s of that (1.21 s
    to the speakers) - not worth an idle child held for the length of every session, so
    it is written down rather than built.

    The text goes on stdin, never the argv: a reply can start with `-`, which `say` would
    read as an option, and stdin has no length limit and leaves the text out of the
    process listing, which is the reason `refine.Cli.stdin_ok` gives.

    `speaking` is the process being alive, under the same text-sized ceiling every engine
    here keeps, for the reason `Speaker.speaking` gives. `say` returns when the audio has
    played rather than when it has been rendered, so its exit is the end of the sound.
    """

    def __init__(self, voice: Voice, rate: int = DEFAULT_RATE) -> None:
        self._voice = voice
        try:
            rate = int(rate)
        except (TypeError, ValueError):
            rate = DEFAULT_RATE
        self._rate = max(-10, min(10, rate))
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        #: Bumped by every `say` and `stop`, so the watcher of a reply that was cut off
        #: cannot clear `speaking` for the reply that replaced it.
        self._epoch = 0
        self._speaking = False
        self._deadline = 0.0
        self.started_at = None
        self.playback_ref = None

    @property
    def voice(self) -> Voice:
        return self._voice

    def trouble(self, wait: float = 0.0) -> str:
        return ""

    @property
    def ready(self) -> bool:
        return os.access(SAY, os.X_OK)

    def argv(self) -> list[str]:
        """The command for one reply. `-v` only for a voice `say` listed; an empty `path`
        is the System Settings voice. (A name `say` does not know is not an error to it:
        measured, `-v Nobody` exits 0 and speaks in the default voice.)"""
        cmd = [SAY]
        if self._voice.path:
            cmd += ["-v", self._voice.path]
        return cmd + ["-r", str(say_wpm(self._rate))]

    @property
    def speaking(self) -> bool:
        with self._lock:
            if not self._speaking:
                return False
            if time.monotonic() >= self._deadline:
                self._speaking = False
                return False
            proc = self._proc
        # A `say` that has exited is not speaking, whatever the deadline says - the case
        # `Speaker.speaking` covers for a dead host.
        if proc is not None and proc.poll() is not None:
            with self._lock:
                if self._proc is proc:
                    self._speaking = False
            return False
        return True

    def say(self, text: str) -> bool:
        """Speak `text`, cutting off whatever is already speaking. False if silent."""
        if not text.strip():
            return False
        self.stop()
        ceiling = len(text.split()) / WORDS_PER_SEC + CEILING_SLACK_SEC
        with self._lock:
            self._epoch += 1
            epoch = self._epoch
            # Gated before the process exists, for the reason `Speaker.say` gives: the
            # first syllable must not be heard as the user's.
            self.started_at = None
            self._speaking = True
            self._deadline = time.monotonic() + ceiling
            ref = self.playback_ref
            if ref is not None:
                self._proc = None
                threading.Thread(
                    target=self._run_pcm,
                    args=(text, epoch, ref),
                    daemon=True,
                    name="say-pcm",
                ).start()
                return True
            try:
                proc = subprocess.Popen(
                    self.argv() + ["-i"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    # Finder/launchd omit TERM. Without it say -i exits before speaking.
                    env=dict(os.environ, TERM="xterm"),
                    stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                )
            except (OSError, ValueError):
                self._speaking = False
                return False
            self._proc = proc
        threading.Thread(target=self._run, args=(proc, text, epoch), daemon=True,
                         name="say").start()
        return True

    def _run_pcm(self, text: str, epoch: int, ref) -> None:
        """Render MacSay to 16 kHz PCM so PlaybackReferenceRing gets exact echo samples."""
        import tempfile
        import wave

        tmp_path = None
        stream = None
        interrupted = False
        try:
            import numpy as np
            import sounddevice as sd
            from .audio import output_stream_guard

            fd, tmp_name = tempfile.mkstemp(prefix="flow-say-", suffix=".wav")
            os.close(fd)
            tmp_path = tmp_name
            proc = subprocess.Popen(
                self.argv() + ["--file-format=WAVE", "--data-format=LEI16@16000", "-o", tmp_path],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=dict(os.environ, TERM="xterm"),
                text=True,
                encoding="utf-8",
            )
            with self._lock:
                if epoch != self._epoch:
                    proc.terminate()
                    return
                self._proc = proc
            if proc.stdin is not None:
                proc.stdin.write(say_safe(text))
                proc.stdin.close()
            rc = proc.wait(timeout=15.0)
            with self._lock:
                if epoch != self._epoch:
                    return
                self._proc = None
            if rc != 0 or not os.path.isfile(tmp_path):
                raise RuntimeError("say pcm render failed")
            with wave.open(tmp_path, "rb") as wf:
                rate = wf.getframerate()
                pcm = wf.readframes(wf.getnframes())
            if not pcm:
                return
            with output_stream_guard():
                stream = sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16", latency="low")
                stream.start()
                step_bytes = 1024 * 2
                for off in range(0, len(pcm), step_bytes):
                    with self._lock:
                        if epoch != self._epoch:
                            interrupted = True
                            return
                    chunk = pcm[off : off + step_bytes]
                    try:
                        ref.push(
                            np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0,
                            sample_rate=rate,
                        )
                    except Exception:
                        pass
                    stream.write(chunk)
                    with self._lock:
                        if epoch == self._epoch and self.started_at is None:
                            self.started_at = time.monotonic()
        except Exception:
            # Seamless fallback to standard `say -i` if PCM rendering/output fails.
            with self._lock:
                if epoch != self._epoch:
                    return
            try:
                proc = subprocess.Popen(
                    self.argv() + ["-i"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    env=dict(os.environ, TERM="xterm"),
                    stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                )
            except (OSError, ValueError):
                return
            with self._lock:
                if epoch != self._epoch:
                    proc.terminate()
                    return
                self._proc = proc
            self._run(proc, text, epoch)
            return
        finally:
            if stream is not None:
                try:
                    if interrupted:
                        stream.abort()
                    else:
                        stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            with self._lock:
                if epoch == self._epoch:
                    self._speaking = False
                    self._proc = None

    def _run(self, proc: subprocess.Popen, text: str, epoch: int) -> None:
        """Hand the text over and wait for the reply to end. Off the caller's thread,
        because a write larger than the pipe holds would block it."""
        try:
            if proc.stdin is not None:
                proc.stdin.write(say_safe(text))
                proc.stdin.close()
        except (OSError, ValueError):
            pass  # stopped while writing: the process is already ending
        # say -i emits its first progress marker on the first spoken word.
        # Drain without retaining or logging any of the highlighted text.
        output = getattr(proc, "stdout", None)
        if output is not None:
            try:
                if output.read(1):
                    with self._lock:
                        if epoch == self._epoch:
                            self.started_at = time.monotonic()
                while output.read(4096):
                    pass
            except (OSError, ValueError):
                pass
            finally:
                output.close()
        try:
            proc.wait()
        except Exception:
            pass
        with self._lock:
            if epoch == self._epoch:
                if getattr(proc, "returncode", None) == 0 and self.started_at is None:
                    self.started_at = time.monotonic()
                self._speaking = False
                self._proc = None

    def stop(self) -> bool:
        """Cut off the current reply. SIGTERM ends `say` and its sound at once."""
        with self._lock:
            self._epoch += 1
            self._speaking = False
            proc, self._proc = self._proc, None
        ref = self.playback_ref
        if ref is not None:
            try:
                ref.clear()
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        return True

    def close(self) -> None:
        self.stop()


#: The whole state protocol: one line, one prefix, so a stray line from the host cannot
#: be mistaken for an answer. `$s.State` is `Speaking` or `Ready` — verified directly
#: against the engine before this was built on top of it.
STATE_PREFIX = "FLOWSTATE="
_STATE = f'[Console]::Out.WriteLine("{STATE_PREFIX}{{epoch}}:$($s.State)");'

STARTUP_SEC = 10.0


class Speaker:
    """A speech host, started lazily and safe to construct anywhere.

    Every method is a no-op when the engine is unavailable, so callers never have to
    ask whether speech works: a machine without it degrades converse mode to a silent
    reply, which is what converse mode does by default anyway.
    """

    def __init__(
        self, rate: int = DEFAULT_RATE, enabled: bool = True, voice: str | None = None
    ) -> None:
        self.playback_id = None
        try:
            rate = int(rate)
        except (TypeError, ValueError):
            rate = DEFAULT_RATE
        self._rate = max(-10, min(10, rate))
        self._enabled = enabled
        #: The exact installed name, or None for whatever the engine defaults to. Not
        #: resolved here: `pick()` costs a PowerShell start-up and this constructor runs
        #: on the launch path whether or not anyone ever speaks.
        self._voice = voice
        #: The Piper backend, built only if the chosen voice turns out to be one of its
        #: models. None means "speak through Windows", which is both the default and what
        #: a machine with no Piper installed always gets. Resolved on first use for the
        #: same reason `_voice` is not: finding out costs an enumeration.
        self._synth = None
        self._proc: subprocess.Popen | None = None
        self._failures = 0
        self._retry_after = 0.0
        self._lock = threading.Lock()
        #: Serialises writes to the host's stdin. Two threads reach it now — whoever
        #: calls say()/stop(), and the watcher asking for state — and interleaved
        #: writes would corrupt both commands.
        self._io = threading.Lock()
        self._epoch = 0
        self._speaking = False
        self._deadline = 0.0
        self.started_at = None
        self.playback_ref = None

    @property
    def available(self) -> bool:
        # A chosen Piper voice answers for itself and must not drag a PowerShell up to
        # say so — `piper.voices()` only lists a model when the binary to run it exists,
        # so having resolved one is the availability check.
        backend = self._backend()
        if isinstance(backend, MacSay):
            return backend.ready
        if backend is not None:
            return True
        return self._ensure() is not None

    @property
    def voice(self) -> str | None:
        """The chosen voice, or None while the engine's own default is in use."""
        return self._voice

    def _backend(self):
        """The synth for the chosen voice, or None meaning "speak through the PowerShell
        host". On a Mac it is never None while speech is on: `MacSay` is the native path.

        The routing decision, and it is made by name because a name is all the rest of
        Flow carries: the menu stores `Voice.name`, so does the profile, so does
        `--voice`. Nothing outside this module had to learn that there are two engines.

        Rebuilt when the name changes and torn down when it stops matching, so switching
        from a Piper voice to a Windows one does not leave a child process behind.
        """
        name = self._voice
        live = self._live()
        if live is not None:
            return live
        from . import edge, piper

        match = None
        if name:
            with _VOICES_LOCK:
                cached = _ALL
            if cached is not None:
                match = next((v for v in cached if v.name == name), None)
            elif name.startswith("Piper "):
                match = next((v for v in piper.voices() if v.name == name), None)
            elif name.startswith("Natural "):
                match = next((v for v in edge.voices() if v.name == name), None)
            elif NATIVE == "say":
                match = next((v for v in all_voices() if v.name == name), None)
            else:
                # On SAPI hosts, only Piper/Edge voices need a Synth object; avoid a
                # synchronous PowerShell enumeration just to discard a SAPI match.
                match = next((v for v in (edge.voices() + piper.voices()) if v.name == name), None)
        with self._lock:
            stale, self._synth = self._synth, None
        if stale is not None:
            stale.close()
        if match is None or match.engine in NATIVE_ENGINES:
            if NATIVE != "say" or not self._enabled:
                return None
            # The Mac's native path is a synth like Piper's rather than the host below.
            # A name `say` did not list - a Windows voice in a profile carried over, a
            # voice since removed - speaks in the System Settings voice rather than not
            # at all, which is what `pick` returning None means everywhere else.
            if match is None or match.engine != "say":
                match = Voice(name or "", "NotSet", "", engine="say")
            synth = MacSay(match, self._rate)
            synth.playback_ref = self.playback_ref
            with self._lock:
                self._synth = synth
            return synth
        module = {"piper": piper, "edge": edge}[match.engine]
        synth = module.Synth(match, self._rate)
        if hasattr(synth, "playback_ref"):
            synth.playback_ref = self.playback_ref
        with self._lock:
            self._synth = synth
        return synth

    def enable_playback_ref(self):
        """Attach a shared PlaybackReferenceRing for full-duplex barge-in AEC."""
        if self.playback_ref is None:
            from .aec import PlaybackReferenceRing

            self.playback_ref = PlaybackReferenceRing()
        live = self._live()
        if live is not None and hasattr(live, "playback_ref"):
            live.playback_ref = self.playback_ref
        return self.playback_ref

    def disable_playback_ref(self) -> None:
        """Detach PlaybackReferenceRing so Ask replies use instant streaming TTS."""
        self.playback_ref = None
        synth = self._synth
        if synth is not None and hasattr(synth, "playback_ref"):
            synth.playback_ref = None

    @property
    def playback_started(self):
        return getattr(self._live() or self, "started_at", None)

    def _live(self):
        """The synth already built for the chosen voice, or None. Never builds one.

        `or ""` because the Mac's synth exists for "no voice chosen" too, and holds that
        as an empty name; Piper's and the natural voices' names are never empty.
        """
        synth = self._synth
        if synth is not None and synth.voice.name == (self._voice or ""):
            return synth
        return None

    def use(self, name: str | None) -> bool:
        """Switch voice. Takes effect on the next reply, and on this host if it is up.

        Stops first, because selecting a voice out from under an utterance already being
        spoken is the one thing the engine can be asked here that it may refuse.

        `_backend()` runs on the way out rather than being left to the next `say`, so that
        switching *away* from a Piper voice tears its child down now. Left lazy, a user
        who tried a Piper voice and went back to Windows would keep the process until the
        next reply — and if they never spoke again, until the session ended.
        """
        self.stop()
        self._voice = name
        self._backend()
        if self._synth is not None or name is None:
            with self._lock:
                proc, self._proc = self._proc, None
                self._failures = 0
                self._retry_after = 0.0
            self._close_proc(proc)
            return True
        if self._proc is None:
            return True  # nothing running; the bootstrap will carry it
        return self._write(_select(name))

    @property
    def speaking(self) -> bool:
        """True while a reply is coming out of the speakers.

        The microphone is gated on this (see `Session._pump_audio`), which is why the
        ceiling is enforced here rather than in the watcher: a wedged host must not be
        able to leave Flow deaf. Past the deadline this reports False regardless of what
        the watcher has or has not seen.

        Reads `_synth` directly instead of calling `_backend()`, which would resolve it —
        the microphone polls this property continuously (`Session._pump_audio`), and an
        enumeration on that path would be a PowerShell start-up per poll.
        """
        synth = self._live()
        if synth is not None:
            return synth.speaking
        with self._lock:
            if not self._speaking:
                return False
            if time.monotonic() >= self._deadline:
                self._epoch += 1
                self._speaking = False
                return False
            epoch = self._epoch
            proc = self._proc
        # A dead host is not speaking, whatever the deadline says. Without this, losing
        # the engine mid-reply would hold the microphone shut for the rest of a ceiling
        # sized for the *text*, which for a long answer is half a minute of silence the
        # user cannot explain.
        if proc is not None and proc.poll() is not None:
            with self._lock:
                if self._epoch == epoch:
                    self._speaking = False
            return False
        return True

    def _watch(self, epoch: int) -> None:
        """Poll the host until it stops speaking, so the mic reopens as soon as possible.

        Best-effort by design. Everything that matters for safety is the deadline in
        `speaking`; this only makes the common case — an answer that ends well before
        its ceiling — end promptly instead of at the ceiling.
        """
        tag = f"{STATE_PREFIX}{epoch}:"
        try:
            while True:
                time.sleep(POLL_SEC)
                with self._lock:
                    if self._epoch != epoch or not self._speaking or time.monotonic() >= self._deadline:
                        if self._epoch == epoch:
                            self._speaking = False
                        return
                    proc = self._proc
                if proc is None or proc.stdout is None or not self._write(_STATE.format(epoch=epoch)):
                    break
                line = proc.stdout.readline()
                if not line:
                    break
                if tag not in line:
                    continue
                with self._lock:
                    if self._epoch != epoch:
                        return
                    self._failures = 0
                    if "Speaking" in line and self.started_at is None:
                        self.started_at = time.monotonic()
                    if "Ready" in line:
                        if self.started_at is None:
                            self.started_at = time.monotonic()
                        break
        finally:
            with self._lock:
                if self._epoch == epoch:
                    self._speaking = False

    def _ensure(self) -> subprocess.Popen | None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self._proc
            # The PowerShell host is SAPI's. On a Mac a `pwsh` from Homebrew would be
            # found and started, and `System.Speech` does not exist on its .NET there.
            if (not self._enabled or NATIVE != "sapi"
                    or self._failures >= HOST_MAX_FAILURES
                    or time.monotonic() < self._retry_after):
                return None
            proc = None
            try:
                proc = subprocess.Popen(
                    [host(), "-NoProfile", "-NonInteractive", "-Command", "-"],
                    stdin=subprocess.PIPE,
                    # A pipe, not DEVNULL: the state protocol is read from here, and it
                    # is what tells the microphone when the answer has finished playing.
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                boot = _BOOTSTRAP.format(rate=self._rate)
                if self._voice:
                    boot += _select(self._voice)
                proc.stdin.write(boot + "\n")
                proc.stdin.flush()
            except (OSError, ValueError):
                self._failures += 1
                self._retry_after = time.monotonic() + HOST_RETRY_COOLDOWN_SEC
                self._close_proc(proc)
                return None
            self._proc = proc
            return proc

    def _write(self, command: str) -> bool:
        proc = self._ensure()
        if proc is None or proc.stdin is None:
            return False
        try:
            with self._io:
                proc.stdin.write(command + "\n")
                proc.stdin.flush()
            return True
        except (OSError, ValueError):
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                self._failures += 1
                self._retry_after = time.monotonic() + HOST_RETRY_COOLDOWN_SEC
            self._close_proc(proc)
            return False

    def say(self, text: str) -> bool:
        """Speak `text`, cutting off whatever is already speaking. False if silent."""
        if not text.strip():
            return False
        # The one place the engine is chosen. Everything below it is SAPI's path, and
        # `Synth.say` carries the same contract: cut off whatever is speaking, gate the
        # microphone before the first sample, False if nothing will be heard.
        # A closing desktop session must never interrupt a newer Ask reply.
        self.playback_id = object()
        synth = self._backend()
        if synth is not None:
            return synth.say(text)
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        # Marked as speaking *before* the write, not after: the engine starts producing
        # sound within milliseconds, and the microphone has to already be gated by then
        # or the first syllable of the reply is captured as if the user had said it.
        ceiling = len(text.split()) / WORDS_PER_SEC + CEILING_SLACK_SEC
        with self._lock:
            self._epoch += 1
            epoch = self._epoch
            self.started_at = None
            self._speaking = True
            self._deadline = time.monotonic() + ceiling
        if not self._write(_SAY.format(b64=b64)):
            with self._lock:
                if self._epoch == epoch:
                    self._speaking = False
            return False
        threading.Thread(target=self._watch, args=(epoch,), daemon=True, name="speech").start()
        return True

    def trouble(self, wait: float = 0.0) -> str:
        """Why the reply just asked for makes no sound, or "" when nothing is known to be
        wrong. Waits up to `wait` seconds to find out.

        Only an engine that can know answers: the Microsoft voices, whose service can
        refuse or be out of reach (`edge.Synth.trouble`). Windows and Piper speak on this
        PC and have no such answer to give, so for them this is "" at once. Reads
        `_synth` directly, as `speaking` does, so asking never starts an engine.
        """
        synth = self._live()
        if synth is not None:
            ask = getattr(synth, "trouble", None)
            if ask is not None:
                return ask(wait)
        return ""

    def stop(self) -> bool:
        """Cut off the current reply — the user has taken the answer back.

        A live Piper synth handles this alone and returns. Falling through to `_write`
        would be worse than redundant: it goes through `_ensure`, which *starts* the
        PowerShell host — so stopping a Piper reply would launch the engine that is not
        speaking, on a machine that may never use it.
        """
        synth = self._live()
        if synth is not None:
            return synth.stop()
        if NATIVE != "sapi":
            # No PowerShell host to tell, and `_write` would try to start one.
            with self._lock:
                self._epoch += 1
                self._speaking = False
            return True
        with self._lock:
            self._epoch += 1
            self._speaking = False
        return self._write(_STOP)

    @staticmethod
    def _close_proc(proc: subprocess.Popen | None) -> None:
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            try:
                proc.wait(timeout=0.15)
            except Exception:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
        finally:
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass

    def close(self) -> None:
        # `_speaking` is cleared here and not left to the watcher, because `speaking`
        # reads a dead host through `self._proc` and there is no `self._proc` any more.
        # Without this a close mid-reply reports "still speaking" until the ceiling —
        # and the microphone is gated on that, so the last thing a closing session
        # would do is go deaf for the length of a long answer.
        with self._lock:
            self._epoch += 1
            self._speaking = False
            proc, self._proc = self._proc, None
            synth, self._synth = self._synth, None
        if synth is not None:
            synth.close()
        self._close_proc(proc)
