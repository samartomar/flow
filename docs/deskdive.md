# DeskDive on Mac

DeskDive lets you ask about your display or give a local vision model commands from the floating **Desktop** pill. DeskDive is installed separately. Set it up in **Flow Home → Settings → Agents & Models**.

## Install and connect

1. Turn on **DeskDive** in **Agents & Models**. The setup opens in the same settings page.
2. On Apple silicon, choose **Install DeskDive 0.4.0** if offered. If Flow found an existing copy, choose **Connect DeskDive**. To select an executable elsewhere, use **Locate…**, then **Connect DeskDive**.
3. Connect a local vision model to show the **Desktop** pill. Choose a route below, select a model, then click **Test and use model**. Flow tests with a synthetic blue square.

**Check for updates** looks up the latest GitHub release. Flow supports the verified Apple silicon builds of DeskDive 0.3.0 and 0.4.0. In-app installation verifies the archive, executable and MCP handshake before writing to `~/.local/bin/deskdive`. Update a package-managed or custom installation through its original source, then use **Check connection** to verify the executable. [DeskDive releases](https://github.com/lymvista/deskdive/releases)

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

Hover over Flow’s pill to reveal its controls. When DeskDive and the selected model are ready, the third pill has an eye icon and the tooltip **Open DeskDive**. Click it to open the native HUD. Flow launches `deskdive run` directly with the selected local model. Start with a question about the visible app, such as “What number is shown in Calculator?” When **Voice input** is off and no external transcription server is configured, the launch notice says **Mic off** and points you to the HUD’s top bar for text input.

Turn on **Voice input** in the DeskDive card to use Flow Parakeet. Wait for **Listening** in the HUD, then speak with no Flow dictation shortcut. To use a local Whisper-compatible transcription server instead, open **Configure**, enter its port under **Whisper server**, and click **Set voice port**. A port of `0` turns that route off. Turn on **Talkback** to hear DeskDive replies in Flow’s selected voice.

DeskDive handles actions, confirmations and takeover in its HUD. Use **Resume** there after a pause. Click **Stop** in the HUD to end the session and stop DeskDive’s Talkback. Check the target app before repeating any action that might already have completed.

## Share a display in Ask

Ask uses a separate `deskdive mcp` session. Open **Display** in Ask, choose a display if prompted, and review the task. Select an open app to bring it forward or choose **Switch apps myself** and switch during the countdown. The capture covers the entire selected display, including visible notifications.

- With **Ask preview** on, click **Preview image**, then **Send once** or **Discard**. This shares one image for a read-only question. The preference applies to Ask’s display eye.
- With **Ask preview** off, **Start control** submits the task immediately and allows repeated screenshots and desktop actions. Use **Stop** in Flow’s control bar to end the turn. If you pause or take over, check the target app before choosing **Resume Flow**.

Choose **Display** again for a follow-up. If the display layout changes, select the display again. **Pause** suspends new actions. **Stop** ends the turn and cannot undo input already sent.

The Ask picker shows the destination. The provider can retain submitted content. Local questions and answers follow Flow’s history setting. **Ask uses local AI** sends the request to the selected local model. Turning that option off uses Codex for display sharing in a Codex conversation. To hide the Ask eye, open **Flow Home → Models** and set **DeskDive display** to **Never** in **Ask and Refine**.

## Permissions and troubleshooting

- In macOS **System Settings → Privacy & Security**, allow **Screen & System Audio Recording** for display capture, **Accessibility** for pointer and keyboard actions, and **Microphone** for voice. If macOS requests **Input Monitoring** for keyboard or pointer monitoring, check it there too. Follow the app name shown by macOS, then quit and reopen the host after changing permissions. [Apple’s privacy settings guide](https://support.apple.com/en-us/guide/mac-help/mchl211c911f/mac), [DeskDive’s macOS notes](https://github.com/lymvista/DeskDive/blob/v0.4.0/docs/macos.md)
- If **Desktop** is missing, check the **DeskDive** switch, confirm the server is running, and check that it still lists the tested model. Flow checks again every 30 seconds. Use **Check connection** after replacing the DeskDive executable. If a vision test fails, pick another model and retry. If port `8000` is occupied, connect to the existing server or free the port before starting Splash.
- If speech stops, check whether the HUD is paused. Use **Resume**, or stop and reopen **Desktop** if Flow reports that the mic stopped. If the microphone picks up Talkback, use headphones or turn Talkback off.

In a live trial, DeskDive read a number from Calculator and inserted spoken words into TextEdit after the user switched apps manually. Automatic app switching and exact digit transfer were unreliable. With the native HUD, starting a spoken request with “type” or “dictate” submits the rest of the transcript literally, including number words or extra phrasing. Check the result in the destination app. [Cross-app test notes](testing/deskdive-cross-app.md)
