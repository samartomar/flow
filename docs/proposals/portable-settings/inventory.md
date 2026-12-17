# Offline settings inventory

Open **Settings → Account & data**. Review the categories under **Export settings**.
Terms and corrections start unchecked. Save the readable JSON in Downloads.
On the other device choose **Import settings**, select the file and check the
changes to apply. Cancel leaves both files untouched. An unchecked change or
an omitted key keeps the local value. Additional terms and corrections share
the dictionary limit of 64 entries.

## Portable defaults on Windows and macOS

Version 1 allows only the following fields. All future fields stay local
until reviewed. A selected built-in style travels by key alone, so the
receiving installation keeps its own instructions.

| Category | Key | Fresh value |
| --- | --- | --- |
| Preferences | theme | light |
| Preferences | cleanup_level | light |
| Preferences | languages | All 25 Parakeet languages in Settings order |
| Preferences | refine_kind | prompt |
| Preferences | answer_style | default |
| Terms | terms | Empty list |
| Corrections | pairs | Empty list of wrong and right strings |

## Local profile defaults on both platforms

These are the stored profile defaults before launch flags, device detection
and platform keyboard mappings. Windows Win maps to Command on Mac for the
default Chord. Each OS keeps its own Shortcut bindings. The file uses the
user's dictionary for corrections, independent of the learned profile pairs.

| Default | Local fields |
| --- | --- |
| Unset | floor_db, speech_db, confidence, calibrated_at, calibrated_device, voice, workspace, mic_at, ask_live_voice, partial_model, final_model, mic_device, cli_timeout, history |
| Off | read_answers, check_update, welcomed, converse_seen, split_hint_seen, panel_flows, mic, acp, live_voice, ask_live_enabled, mac_speech_migration, speech_cleanup_decided, sounds, pause_media |
| On | hands_free_excerpts, ask_live_auto_reflect, pill_shown, warm, keep_audio_session |
| Empty text | name, display_name, cli_model, engine, speech_build |
| Empty collections | workspaces, pairs, misroutes, dismissed, hotkeys, apps, kinds, styles, style_edits, style_used, transforms, style_shortcuts, answer_styles, answer_style_edits, answer_style_used, perspectives, perspective_edits, perspective_used, agents, landing, cli_models, mic_order, ignored_apps |
| Zero | words_dictated, dictated_ms |
| boom / go boom | send_word / send_enter_word |
| ctrl+win / ctrl+alt+win / hold | chord / ask_chord / gesture |
| notes / none | refine_fallback / perspective |
| regular / bottom / compact | panel / place / design |
| low / click | cli_effort / screen |
| auto / auto | decode_device / parakeet_model |
| 30 | history_days |

Profile location, schema, read faults, text size, login items, microphone
permissions, models, account data, Notes, recordings, History, sessions,
snippets, generated vocabulary and dictionary comments also stay local.
