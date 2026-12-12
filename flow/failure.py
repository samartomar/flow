"""Named failures and their one decided place on the failure ladder (R3)."""

from __future__ import annotations

CODES = (
    "permission_off", "mic_silent", "mic_gone", "secure_input",
    "key_helper_exited", "core_crashed", "cli_missing", "model_missing",
    "not_pasted", "download_stalled",
)

_CAUSES = {
    "permission_off": (
        "A macOS permission is off. Your next hold cannot finish.",
        "Open privacy settings", "open_permissions",
    ),
    "mic_silent": (
        "The microphone is open, but Flow cannot hear you.",
        "Check microphone", "check_microphone",
    ),
    "mic_gone": (
        "The microphone is unavailable. Choose another one to continue.",
        "Choose microphone", "choose_microphone",
    ),
    "secure_input": (
        "Secure Keyboard Entry is on. Your words were not pasted.",
        "How to turn it off", "secure_input_help",
    ),
    "key_helper_exited": (
        "Your shortcut stopped working. Restart dictation to use it again.",
        "Restart dictation", "restart_dictation",
    ),
    "core_crashed": (
        "Dictation has stopped. Restart it before your next hold.",
        "Restart dictation", "restart_dictation",
    ),
    "cli_missing": (
        "No agent is installed. Dictate still works; Refine and Ask are off.",
        "Choose an agent", "open_agent_settings",
    ),
    "model_missing": (
        "The speech model is missing. Download it before your next hold.",
        "Download speech model", "download_model",
    ),
    "not_pasted": (
        "Your words did not land. They are still ready to paste.",
        "Paste again", "paste_last",
    ),
    "download_stalled": (
        "The speech model download has stalled. Flow will keep trying.",
        "Keep going", "continue_download",
    ),
}

REPORT_CRASH = {"label": "Report the crash…", "action": "report_crash"}


def ladder(code: str, pill_visible: bool, *, holding: bool = False,
           agent_used: bool = False) -> dict:
    """Map a named cause to its sentence, ladder level and one fixing action.

    ``holding`` and ``agent_used`` supply the two contexts R3 names. They are
    facts about the session, never choices made by a drawing surface.
    """
    if code not in _CAUSES:
        raise ValueError(f"unknown failure code: {code}")
    sentence, label, action = _CAUSES[code]
    if code in {"mic_silent", "download_stalled"}:
        level = 1
    elif code == "mic_gone":
        level = 2 if holding else 3
    elif code in {"not_pasted", "secure_input", "cli_missing"}:
        level = 2
    else:
        level = 3
    if level == 3 and not pill_visible:
        level = 4
    return {
        "code": code,
        "sentence": sentence,
        "level": level,
        "fix": {"label": label, "action": action},
    }
