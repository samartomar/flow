# DeskDive on Mac

DeskDive lets you ask about your display or give a local vision model commands from the floating **Desktop** pill. DeskDive is installed separately. Set it up in **Flow Home → Settings → Agents & Models**.

## Install and connect

1. Turn on **DeskDive** in **Agents & Models**. The setup opens in the same settings page.
2. On Apple silicon, choose **Install DeskDive 0.4.1** if offered. If Flow found an existing copy, choose **Connect DeskDive**. To select an executable elsewhere, use **Locate…**, then **Connect DeskDive**.
3. Connect a local vision model to show the **Desktop** pill. Choose a route below, select a model, then click **Test and use model**. Flow tests with a synthetic blue square.

**Other supported versions** lets you choose a stock release for a fresh install or switch a Flow-managed stock copy. Open **Configure** to see installation options on an existing connection. Stop DeskDive before switching. The default is 0.4.1. A switch downloads the selected version again.

**Check for updates** looks up the latest GitHub release. A newer, untested tag can be viewed while the supported versions remain available. Flow supports the verified Apple silicon builds of DeskDive 0.3.0, 0.4.0 and 0.4.1. The [enhanced macOS build](../native/deskdive/README.md) stays on its own update path. Checking for updates shows new upstream versions without replacing native background tasks or Talkback acknowledgements. In-app installation verifies the archive, executable and MCP handshake before writing to `~/.local/bin/deskdive`. Update a package-managed or custom installation through its original source, then use **Check connection** to verify the executable. [DeskDive releases](https://github.com/lymvista/deskdive/releases)

The **DeskDive** switch controls both the **Desktop** pill and Ask’s **Display** eye. Turning it off ends Flow’s DeskDive sessions and saves your setup for next time. Open **Configure** on the DeskDive card to change options after setup.

## Choose a local vision model

### Splash

Click **Find Splash models**. Flow checks port `18870` for the on-demand Splash service first, then port `8000` for the standalone Splash CLI. Use **Find by port** if you run it on a different port.

If no server is found, **Install Splash with Homebrew** appears when Apple silicon Homebrew is available and the Splash CLI is missing. Splash requires Apple silicon and macOS 26.4 or later. Once Splash is installed, choose **Download and start Swift-Qwen4**. The first model download from Hugging Face is large. If Settings reports that Splash is running in the background, choose **Find Splash models** again once it finishes. Quitting Flow stops the server Flow started. Flow starts it on port `8000` and can restart it with Flow once you select that model and keep DeskDive enabled.

### Ollama

Install and open Ollama, then run `ollama pull qwen3-vl:2b` in Terminal. In Flow, click **Find Ollama models** to check port `11434` and select `qwen3-vl:2b`. This is a smaller vision model to try for screen questions. [Ollama for macOS](https://docs.ollama.com/macos), [Qwen3-VL 2B](https://ollama.com/library/qwen3-vl:2b)

### Another local API

Enter the server’s port and choose **Find by port**. Flow connects to `127.0.0.1` without an API key. The server must provide an OpenAI-compatible `/v1/models` endpoint and accept images and JSON schema responses at `/v1/chat/completions`. Use a trusted server and check where it sends requests. A server on your Mac can still forward images elsewhere.

## Start a Desktop session

Hover over Flow’s pill to reveal its controls. When DeskDive and the selected model are ready, the third pill has the orange DeskDive logo and the tooltip **Open DeskDive**. Click it to open the native HUD. Flow launches `deskdive run` directly with the selected local model. Start with a question about the visible app, such as “What number is shown in Calculator?” When **Voice input** is off and no external transcription server is configured, the launch notice says **Mic off** and points you to the HUD’s top bar for text input.

Choose your mic in **System Settings → Sound → Input** before you open Desktop. Speak and check the input level there. DeskDive opens the Mac’s default input itself. Flow’s dictation microphone picker does not select DeskDive’s input. The [locally patched build](proposals/deskdive.md#native-microphone-switching) follows changes to the Mac’s default input while listening. Switch between requests. If the HUD is paused, select **Resume**. With a stock release, stop and reopen Desktop after switching.

Turn on **Voice input** in the DeskDive card to use Flow Parakeet. Wait for **Listening** in the HUD, then speak with no Flow dictation shortcut. To use a local Whisper-compatible transcription server instead, open **Configure**, enter its port under **Whisper server**, and click **Set voice port**. A port of `0` turns that route off. Turn on **Talkback** to hear DeskDive replies in Flow’s selected voice.

The [local pickup update](proposals/deskdive.md#microphone-pickup-and-splash-latency--20-december-2026) adapts to quieter rooms. If a phrase gets no response, check for **Listening** before speaking again. A busy Splash server can delay a reply.

With the [local voice patch](proposals/deskdive.md#native-conversation-and-error-recovery--20-december-2026), a rejected reply or a lost model connection before any action can leave the HUD **Listening**. You can ask again when the model is available. DeskDive does not replay the request automatically.

DeskDive handles actions, confirmations and takeover in its HUD. Use **Resume** there after a pause. Click **Stop** in the HUD to end the session and stop DeskDive’s Talkback. Check the target app before repeating any action that might already have completed.

On the local Phase 14 build, say **“Stop talking”** to interrupt a reply while keeping the HUD open. Wait for the voice to fall silent before giving the next instruction. The microphone can miss the command during loud playback or pick up other voices in the room. Use the HUD’s **Stop** to reliably end the whole session.

## Background tasks from the Desktop pill

On the local Phase 14 Mac build, start **Desktop** with Splash. Leave the source and destination open behind the app you are working in. Each needs one unminimized window. For transfers, leave the caret in a destination with a single accessible text field.

Say **“In the background”** and the task in one continuous sentence, or use the pencil in DeskDive’s HUD and press Return. Saying **“Open the command editor”** opens the same editor.

- “In the background read the reference from Preview and type it in TextEdit.”
- “In the background read the current result from Calculator and type only the digits into TextEdit.”
- “In the background read the order from Preview and add shipping then type the name and total in TextEdit.”

Name the source first, then the action and destination. DeskDive reads the source window and uses Accessibility to edit the destination. For a two-amount order, Splash extracts the fields and DeskDive calculates in integer cents. The scope ends with that request. Repeat the prefix for each background command.

**Pausing between phrases.** DeskDive remembers a recognized “In the background” for up to 12 seconds. If you pause after “Read the reference from Preview and…”, continue with “type it in TextEdit.” DeskDive keeps an unfinished read for up to eight seconds. A separate question or cancellation clears that fragment.

**Voice caveat.** If it asks you to repeat the app names, repeat the whole request, including the prefix. If the recognizer misses the prefix, a request can run as ordinary foreground control. Use the HUD editor when it is important that focus stay put. Check the destination before repeating a request. The standalone command below keeps a single-app scope for its whole session.

## Work in one background window with Splash

The local Phase 12 Mac build adds a standalone DeskDive command. The standard Desktop pill still opens the normal DeskDive HUD. Ask still uses MCP. Check for `--background-app` in `deskdive run --help` before trying this with another build.

Start Splash on port 18870. Open a disposable TextEdit document, leave its caret where you want the text, close any other TextEdit windows and switch back to Terminal. Leave the document open and unminimized. From the Flow checkout, run the following in a subshell to create a temporary Splash profile and remove it on exit.

```sh
(
  set -e
  folder="$(mktemp -d)"
  trap 'rm -f "$folder/local.toml" && rmdir "$folder"' EXIT
  .venv/bin/python -c 'from flow.desktop_native import profile; from flow.desktop_splash import MODEL; print(profile((18870, MODEL)))' > "$folder/local.toml"
  "$HOME/.local/bin/deskdive" run --text-only --background-app TextEdit \
    --config "$folder/local.toml" --prompt "Type exactly Cedar52 at the caret. No newline."
)
```

Use Escape to pause, double Escape to stop or type `quit` to end the session. Choose another app by starting a new run. A session needs a single inactive window and no running DeskDive daemon. Window capture can include everything the target draws, even if another app covers it. Simple text insertion and button presses use macOS Accessibility. A missing control or lost window cannot trigger a global click or keystroke. An app can still open a dialog or change its own focus in response to a button.

## Share a display in Ask

Ask uses a separate `deskdive mcp` session. Open **Display** in Ask, choose a display if prompted, and review the task. Select an open app to bring it forward or choose **Switch apps myself** and switch during the countdown. The capture covers the entire selected display, including visible notifications.

- With **Ask preview** on, click **Preview image**, then **Send once** or **Discard**. This shares one image for a read-only question. The preference applies to Ask’s display eye.
- With **Ask preview** off, **Start control** submits the task immediately and allows repeated screenshots and desktop actions. Use **Stop** in Flow’s control bar to end the turn. If you pause or take over, check the target app before choosing **Resume Flow**.

Choose **Display** again for a follow-up. If the display layout changes, select the display again. **Pause** suspends new actions. **Stop** ends the turn and cannot undo input already sent.

The Ask picker shows the destination. The provider can retain submitted content. Local questions and answers follow Flow’s history setting. **Ask uses local AI** sends the request to the selected local model. Turning that option off uses Codex for display sharing in a Codex conversation. To hide the Ask eye, open **Flow Home → Models** and set **DeskDive display** to **Never** in **Ask and Refine**.

## Permissions and troubleshooting

- In macOS **System Settings → Privacy & Security**, allow **Screen & System Audio Recording** for display capture, **Accessibility** for pointer and keyboard actions, and **Microphone** for voice. If macOS requests **Input Monitoring** for keyboard or pointer monitoring, check it there too. Follow the app name shown by macOS, then quit and reopen the host after changing permissions. [Apple’s privacy settings guide](https://support.apple.com/en-us/guide/mac-help/mchl211c911f/mac), [DeskDive’s macOS notes](https://github.com/lymvista/DeskDive/blob/v0.4.0/docs/macos.md)
- If **Desktop** is missing, check the **DeskDive** switch, confirm the server is running, and check that it still lists the tested model. Flow checks again every 30 seconds. Use **Check connection** after replacing the DeskDive executable. If a vision test fails, pick another model and retry. If port `8000` is occupied, connect to the existing server or free the port before starting Splash.
- If the HUD says **Paused**, click **Resume** before speaking. If it says **Listening** but misses speech, check the Mac’s input level and reopen **Desktop**. If a reply appears but you hear nothing, check **Talkback** and the Mac’s output device and volume. If the microphone picks up Talkback, use headphones or turn Talkback off.

In a live trial, DeskDive read a number from Calculator and inserted spoken words into TextEdit after the user switched apps manually. Automatic app switching and exact digit transfer were unreliable. With the native HUD, starting a spoken request with “type” or “dictate” submits the rest of the transcript literally, including number words or extra phrasing. Check the result in the destination app. [Cross-app test notes](testing/deskdive-cross-app.md)
