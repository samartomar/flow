<p align="center">
  <img src="flow/assets/flow.svg" width="88" alt="">
</p>

<h1 align="center">Flow</h1>

<p align="center">
  Local dictation with optional writing styles
</p>

<p align="center">
  <a href="https://github.com/samartomar/flow/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/samartomar/flow"></a>
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4">
  <a href="#macos"><img alt="macOS: Apple silicon" src="https://img.shields.io/badge/macOS-Apple%20silicon-e8a33d"></a>
  <a href="https://github.com/samartomar/flow/actions/workflows/ci.yml"><img alt="Tests" src="https://github.com/samartomar/flow/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/github/license/samartomar/flow"></a>
</p>

<p align="center">
  <a href="https://github.com/samartomar/flow/releases/latest/download/Flow-Setup.exe"><strong>Download Flow for Windows</strong></a> ·
  <a href="#install">Setup help</a> ·
  <a href="docs/guide.md">Guide</a> ·
  <a href="https://github.com/samartomar/flow/issues/new">Report a mishearing</a>
</p>

![Flow Home page by page: Home, History, Voice, then a question dictated with the pill into Conversations and answered by the agent, then Models and Settings](docs/flow.gif)

Hold <kbd>Ctrl</kbd>+<kbd>Win</kbd>, say what you want to write, and let go. Flow pastes the
words wherever you were typing: your editor, a terminal, Slack, a browser tab. If it heard
something wrong, hold the keys again and say *"change Tuesday to Thursday"* or *"scratch
that"*, and it fixes the text it just pasted.

To rewrite what you just pasted, hold again and say *"polish that"* or *"make it shorter"*.
Flow uses your agent CLI and your selected writing style. To ask a question, hold
<kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Win</kbd>. The answer appears on a card above the pill.

I made Flow for people whose English has an accent that speech recognition keeps tripping
over, often enough that they give up and type. Spanish, Indian, Russian and Japanese
speakers are who it's designed and benchmarked for. Recognition runs on your own machine,
there's no account or API key, and your audio never leaves your PC.

## Install

### Windows

You need Windows 10 or 11 and a microphone.

[Download **Flow-Setup.exe**](https://github.com/samartomar/flow/releases/latest/download/Flow-Setup.exe).
Double-click it, choose **Install**, and leave **Open Flow** checked when you finish.
After setup, open **Flow** from the Windows Start menu. Flow Home walks you through
your first dictation.
Opening Flow again brings up the running copy's Flow Home.
On supported NVIDIA PCs, Setup offers an optional CUDA download for faster
Parakeet dictation.

For the portable version, or for a release that only has a zip:

1. [Download the Windows zip](https://github.com/samartomar/flow/releases/latest/download/flow-windows-x64.zip).
2. In Downloads, right-click `flow-windows-x64.zip` and choose **Extract All**.
3. Open the extracted **flow** folder and double-click **flow.exe**. Flow Home opens
   on first launch and guides you through your microphone and speech models.

For later launches, double-click the same `flow.exe`. You can start Flow entirely
from File Explorer.

> [!NOTE]
> Windows downloads are unsigned, so the first launch can show a SmartScreen warning. Click
> **More info**, then **Run anyway**.

If you already use [Scoop](https://scoop.sh), install the same build and then search
for **Flow** in the Windows Start menu.

```powershell
scoop bucket add flow https://github.com/samartomar/scoop-flow
scoop install flow/flow    # flow/ matters: Scoop's main bucket has a different "flow"
```

#### Command-line install with uv

If you already use [uv](https://docs.astral.sh/uv/), install the Python version and
start it with `flow`.

```bash
uv tool install git+https://github.com/samartomar/flow
flow
```

After a tool install, run `flow` from any directory. Use `uv run flow` inside a
Flow source checkout. Both include ONNX Runtime for CPU dictation and PyAV for audio decoding.
The Windows zip and Scoop build include Piper for offline
voices and edge-tts for Natural voices. With the Python install, add those engines
with the `voice` and `edge` extras. See [the guide](docs/guide.md#with-uv--nothing-to-clone)
for the install command and CUDA setup.

On first run, Windows Setup and the portable package download one English-only Parakeet v2
build for your hardware. Flow Home shows the download progress.

### macOS

Install it with uv, as above. On Apple silicon, Flow runs Parakeet on the GPU through
Metal. Flow Home shows progress while the first run downloads the model.
Hold **Control+Command** to talk, tap it for hands-free, and add **Option** for Ask; the
words are pasted into the app you were in, and replies are spoken with the Mac's own
voices. Building needs the Xcode Command Line Tools (`xcode-select --install`).

Run Flow as an app: `uv run python scripts/build_mac_app.py --open` builds **Flow.app**
into `~/Applications`. The Mac selects the qualified English v2 build for its hardware.
A normal `uv sync` includes the CPU runtime. Flow downloads the int8 weights when it
selects CPU. Open the app from Spotlight or Finder. The pill appears by
default. Settings remembers whether to show it at launch. The app’s
menu-bar icon shows a microphone while Flow listens and a speaker while it talks, and
holds Open Flow, Paste last, Show the pill, Pin to <app>, the mode and Quit. The first
time, Flow asks for three permissions, each naming Flow:

- **Microphone**, to hear you.
- **Input Monitoring**, for the Control+Command holds.
- **Accessibility**, to paste and to pin. Without it, Send copies the text and you press
  ⌘V.

Rebuilding Flow.app keeps them. Run from a terminal instead (`uv run flow`), macOS names
the terminal rather than Flow.

There's no Mac download yet: Flow.app is built on your Mac from this checkout. Run from
a terminal, there is no menu-bar icon: right-click the pill for Open Flow and Quit Flow.

For optional screen sharing in Ask and desktop control with local AI, see the
[DeskDive setup guide](docs/deskdive.md).

### Linux

Flow Lite on Linux is still in progress: the same recognition, corrections and agent
features, but no paste into other apps and no global hotkeys. You hold the pill to talk,
and Send copies the text. [More about Lite](docs/product.md#flow-lite--the-portable-body).

### The agent CLI (optional)

Agent writing styles and Ask need `codex` or `claude` on your PATH, already signed in. Dictation and
spoken corrections work without either. [The guide](docs/guide.md#install) has the details.

## Using it

1. Hold <kbd>Ctrl</kbd>+<kbd>Win</kbd> (or hold the pill) and talk. The line under the
   pill says it is listening and shows your words as it hears them.
2. Let go, and the text is pasted where your cursor was.
3. Heard you wrong? Hold again and say *"change Tuesday to Thursday"* or *"scratch that"*.
   Flow can fix its last paste until you type or click there. If a hold produces no words,
   click **Check microphone** on the pill’s message. Flow Home shows whether audio arrived
   during that hold. Choose a microphone and click **Test microphone** to watch its level.
4. On Windows, to rewrite the last paste in your selected style, say *"polish that"* or press
   <kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>X</kbd>. To shorten it, say *"make it shorter"*.
5. Pasted into the wrong window? Click the right one and press
   <kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>Z</kbd>.
6. For hands-free dictation, tap <kbd>Ctrl</kbd>+<kbd>Win</kbd> once. Speak and pause
   to paste each phrase. Tap again to stop.

Flow cleans up common hesitation sounds and repeated starts locally. Use a writing style
for a broader rewrite. If you keep History, pauses in a hands-free recording
share an entry. Open **What Flow heard** to check the original wording or
**Unclear speech** to recover speech that Flow set aside.

To continue hands-free dictation in Ask on Mac, unpin the other app and
select a conversation in Flow Home. With the question field focused,
dictation appends to the draft. Press **Send** when ready.

Setup checks permissions, keys and the microphone, then offers writing styles,
practice and History. The English model downloads automatically. You can skip setup.

## Dictate, Notes and Ask on Mac

**Dictate** inserts your words in the current app. Choose **Flow Home → Writing styles**
to set a default or select an app and give it a different style.

- **Clean** is the initial default and uses your local Auto cleanup level.
- **Verbatim** keeps hesitations and repetitions. Dictionary corrections still apply.
- **Prompt**, **Email**, **Chat message**, **Tidy up** and your own styles send
  dictation to the configured agent. In hands-free recording, press Stop to
  rewrite the whole thought. A failed rewrite keeps your original words.

Open the menu between **Chat** and **Notes** and choose **Style for next dictation…**
to override the saved style once. The notebook opens **Notes**. To protect local dictation, older Refine app assignments are kept
separately. Choose them again in Writing styles to enable automatic rewriting.

**Notes** keeps writing you want to revisit. Press **Control+1** to start
dictating into Notes and press it again to stop. Choose **Rewrite** to preview
a version alongside the original. **Use version** saves the rewrite and
**Discard** keeps the original. Use the version menu to restore previous text.
Switch notes in the sidebar in either layout. **Paste into app** returns the
note text to the window captured when you opened it. Use **Copy** to choose
where to paste it yourself.

**Ask** keeps questions and answers in a conversation. **Control+2** starts
or stops dictating a question. Review it and press Send.

**Transforms** work on existing text. Select text and press **Option+Shift+X**
to open the palette. A custom palette shortcut takes precedence. Change it in
**Flow Home → Transforms**.

Choose **Delete** in the library or the trash button in Flow Home. Confirming
removes that note and its saved versions or that Ask conversation and its
messages. Copies you pasted elsewhere remain there.

**On Windows**, choose how Refine writes. Open **Flow Home → Writing styles** or use the pill’s right-click
menu. Choose Prompt, Email, Chat message, or Tidy up. In Flow Home you can edit any
style, add your own, or set one for a particular program. Select Email before dictating
an email. Saying *"make it an email"* types those words.

**Build a piece across holds on Windows.** Dictate the start of an email in Refine, then hold again
and say *"add that it’s due Friday"*. Flow replaces the email in place. Say *"done"* to
start a new piece. Editing the text yourself or changing windows or styles also starts
a new piece.

**Transform text once.** Open **Flow Home → Transforms** to try Polish, Write
a prompt, Make concise, Make a list, Professional or Simplify. Edit a card to
change its rules and preview your own text, or create a custom transform.
Choosing a transform sends the text to your configured agent and applies
the rewrite in place. Select **See changes** to compare, copy, retry or undo.
The writing style and Ask preferences stay unchanged. Press **Esc** to cancel.

In Flow Home press **⌘⇧K** on Mac or **Ctrl+Shift+K** on Windows to find a
transform. In an expanded note or Ask draft, select text first to rewrite only
that part. With no selection the whole draft is used. Ask never sends the draft
as a question. In History, use **More → Transform a copy**.

On Mac, assign a shortcut to a transform and press it in a supported editable
field. Flow uses your selection, then the readable field if nothing is selected.
An empty field can use the last successfully pasted dictation for 60 seconds.
Flow checks the destination again before inserting. If you switch apps or edit
the destination while it works, use **Copy result** to keep the rewrite.
Undo and retry require an unchanged, readable field. For editors that expose
only a selection, use the app’s own Undo. Transforms accept up to 3,000 words
and 48,000 characters within the request size limit.

**Choose how Ask answers.** Workspace and hands-free sessions use the CLI’s own
instructions and skip Flow’s Answer style and Perspective. For other Ask sessions,
select an **Answer style** in **Flow Home → Ask**
for the format and a **Perspective** for the viewpoint. Try **Bullet points**
with **Business** for a list focused on value, cost and risk. Choose **Default**
and **No perspective** to leave both open. Each selection stays in effect until
you change it. Use **Manage** to edit instructions or turn on **Read answers
aloud**, which is off by default.

Point writing tools and Ask at a project folder (Flow Home ▸ Settings ▸ Workspaces, or `--cwd`)
and the answers are about your code.

### Ask Live on Mac (prototype)

Enable **Settings → Speech → Ask Live**. This preference starts off and only
shows the Live switch. It does not open the microphone or download anything.
Choose **Open Ask** from the Ask pill’s arrow and turn on **Live**. The mic
stays active in the open conversation, even in the background.

Speak freely while **Listening**. Flow transcribes on your Mac. Pauses add
to a local draft. Short greetings and status questions get local replies.
Review the draft, then click **Ask Flow** or say **“Ask Flow”** on its own
to send that text to your usual Ask agent. As with typed Ask, sent text may
leave the Mac. You can start another draft while the agent works. Send it
when ready after the previous answer arrives. Typed Ask is independent.

Use **Clear** to discard the draft. Switching tabs, minimizing, closing,
turning off Live or saying “stop live” releases the microphone and discards
unsent text. A request already sent can finish silently. During playback,
the mic pauses to prevent feedback. **Stop voice** resumes listening early.

Live works with installed Mac voices. **Voice → Preview voice** lets you
try a voice without changing regular Ask. Two independent downloads in
Speech settings are available on supported Apple Silicon Macs with uv.
The first installs a shared, isolated Python 3.12 MLX environment.

- **Qwen voices** adds Ryan, Aiden, Serena and Vivian with Mac speech fallback.
- **AmphionLive 1.7B** adds **Reflect**. The local text model suggests one
  question about the latest part of your draft. Its suggestion stays separate
  from what you send. It cannot submit work. Live reads that question aloud
  and can suggest one automatically after a pause. To use only the button,
  uncheck **Voice → Reflect after a pause**. Say “Can you hear me?” for a
  quick voice check that stays out of the draft.

Remove packs in the same settings. Removing the last pack also removes the
shared runtime. The base install includes neither model.

## Flow Home

Everything that isn't talking happens in one window, the one in the GIF above. Right-click
the pill and choose **Open Flow**, or run `flow --home`. Speech models download there with
a progress bar and swap in without a restart, and it's where you set the microphone,
shortcuts, workspaces, agent CLI and the voice that reads answers. Voice tunes Flow to how
you speak, History shows what you've dictated if you chose to keep it, and Conversations
is Ask in a full window.

## Privacy

By default nothing leaves your PC. Audio, recognition, corrections, your word list and your
voice profile all stay local, and no API key is read, stored or passed anywhere in the code.

A few things do go out, and only when you use them:

- [Google Drive sync](docs/proposals/portable-settings/google-drive.md) sends only
  approved preferences and dictionary categories to private Drive app data.
  Sign-in and daily sync are optional. Offline export works without Google.
- A draft you refine or a question you ask goes to that agent CLI's cloud, along with your
  workspace path if you set one. Native workspace Ask sessions are ephemeral when Flow History
  is off (where supported by the CLI), though provider-side retention is governed by your
  agent vendor account. Workspaces start untrusted (safe/read-only planning with hooks and
  tools disabled); explicitly trust a folder in **Settings → Agents & Models** before
  enabling repo hooks, MCP tools, hand-off jobs, or code edits. Flow uses the foreground
  program locally to apply any style you assigned to it. Window titles are never stored or sent.
- Dictation that uses the clipboard is marked to be excluded from OS clipboard history on Windows and macOS.
- If you choose one of Microsoft's natural voices to read answers, the text of each answer
  is sent to Microsoft. Every other voice runs locally.

History is kept only if you say so, in `~/.flow/history.jsonl`. Flow Home is served on
`127.0.0.1` to the window Flow opens and nothing else, with a new token every launch.
[The exact boundary](docs/architecture.md#what-leaves-the-machine) is in the architecture
doc.

## Known limits

- Flow starts with English-only Parakeet TDT v2. Choose **Multilingual** in
  **Settings → Speech** to download Parakeet TDT v3. It detects 25 languages,
  including English, and writes the language you spoke. Spoken commands (*"scratch that"*,
  *"change X to Y"*, *"boom"*) are English.
- Hindi and Hinglish dictation are unsupported. English with an Indian accent is, and it's
  measured on the accent benchmark.
- Corrections have to be phrased as commands. *"delete the bit about the standup"* works;
  *"I feel it should not contain the summary"* gets typed as words.
- With Parakeet, a word added on its own doesn't change what Flow hears. Corrections do:
  "when Flow writes this, write that", and Flow offers one when you fix the same word
  twice.
- The live preview refreshes about once a second and is shown dimmed. The final text
  always replaces it.
- How accurate it is depends on your voice. Flow Home ▸ Voice ▸ **How well Flow hears you**
  measures yours with five sentences.

The rest are in [the guide](docs/guide.md#known-limitations).

## Docs

[The guide](docs/guide.md) is the manual: every flag, spoken command, mode and setting.
[product.md](docs/product.md) says who Flow is for and what it deliberately won't do,
[architecture.md](docs/architecture.md) how it fits together and the measurements behind
its tuned numbers, [roadmap.md](docs/roadmap.md) what's left and the accent benchmark that
tracks it, [development.md](docs/development.md) how to work on it and cut a release, and
[decisions.md](docs/decisions.md) why things are the way they are.

## Contributing

The most useful thing you can send me is a mishearing. If you speak English with an
accent, [open an issue](https://github.com/samartomar/flow/issues/new) with what you said
and what Flow typed. That's the one thing I can't measure on my own.

Pull requests are welcome for anything else. To run it from a clone:

```bash
git clone https://github.com/samartomar/flow && cd flow
uv sync && uv run flow                          # run it
uv run python -m unittest discover -s tests     # ~4,000 tests, about 95 s, no mic needed
```

The GIF at the top is recorded by [`scripts/home_reel.py`](scripts/home_reel.py) from a
scripted session, so it can be re-shot whenever the app changes.

## License

Flow's own code is MIT licensed. The Windows zip includes Piper for offline speech,
edge-tts, and FFmpeg with additional codecs. Their licenses and source locations ship
beside `flow.exe`. [Third-party notices](packaging/THIRD-PARTY-NOTICES.md)

The Parakeet engine Flow recognises speech with runs NVIDIA's
[Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) or
[Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) (CC-BY-4.0,
converted and quantised copies by [istupakov](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx)
and [mudler](https://huggingface.co/mudler/parakeet-cpp-gguf)) through
[onnx-asr](https://github.com/istupakov/onnx-asr) and, on the GPU,
[parakeet.cpp](https://github.com/mudler/parakeet.cpp) (MIT; its `LICENSE` is kept beside the
helper Flow downloads).
