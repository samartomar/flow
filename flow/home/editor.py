"""Flow Home's expanded editor uses the same session, draft and note store as the pill."""
from dataclasses import asdict

from .. import agents, kinds


def snapshot(w):
    mode = w.library_mode
    tab = w.current
    note = w.current_note if mode == "notes" and not w.capture_mode else None
    preview = tab.refinement if note else None
    field = w.view.capture_input() if w.capture_mode or mode == "ask" else ""
    workspace, folders = w.ask_workspaces() if mode == "ask" else ("", [])
    live = w.ask_live if mode == "ask" else None
    hands_free = bool(live and live.enabled and live.hands_free)
    voice = getattr(w.session, "_voice_conversation", None) if hands_free else None
    if voice and voice.key[:2] != (w.session.conversation, workspace or None):
        voice = None
    checks = {}
    if mode == "ask" and workspace and w.access_level in ("Develop", "Execute"):
        from ..ask_access import check_command
        try:
            checks = {name: check_command(workspace, name) for name in ("test", "build")}
        except ValueError:
            pass
    return {
        "access": w.access_level if mode == "ask" else "",
        "checks": checks, "checking": bool(getattr(w, "_checking", False)),
        "checkStatus": tab.check_status if tab else "",
        "handsFreeAvailable": bool(live and (not live.enabled or hands_free)),
        "handsFree": hands_free,
        "micLevel": max(0, min(8, round((live.level_db + 84) / 8))) if hands_free else 0,
        "sendPhrase": live.enter_phrase if hands_free else "",
        "recovery": live.recovery if hands_free else "",
        "voiceSkills": list(voice.skills) if voice else [],
        "voiceSession": bool(voice and (voice.agy_id or voice.kiro_id or voice.acp_session)),
        "voiceStatus": live.status if live and (hands_free or not live.enabled) else "",
        "speaking": bool(hands_free and live.speaking),
        "agent": getattr(agents.conversation_cli(w.session), "name", "") if mode == "ask" else "",
        "workspace": workspace, "workspaces": folders,
        "mode": mode, "id": tab.id if tab else "", "title": tab.title if tab else "",
        "rows": w.library_items(), "text": note.text if note else field,
        "capture": w.capture_mode, "finishing": w.capture_finishing,
        "busy": bool(getattr(w.session, "agent_busy", False)),
        "canAsk": w.can_ask, "stream": w.streaming if mode == "ask" else "",
        "failed": bool(mode == "ask" and w.current_exchanges and w.current_exchanges[-1].get("failed")),
        "messages": [{"kind": e["kind"], "text": e["text"]} for e in w.current_exchanges
                     if e.get("kind") in ("asked", "answered") and e.get("text")] if mode == "ask" else [],
        "versions": [asdict(row) for row in w.version_rows()] if note else [],
        "styles": [{"key": key, "label": kinds.get(key).label} for key in kinds.keys()] if note else [],
        "preview": preview.result if preview else None,
        "notice": tab.refine_notice if note else w.notice,
        "answer_styles": [row._asdict() for row in w.answer_style_rows()] if mode == "ask" else [],
        "perspectives": [row._asdict() for row in w.perspective_rows()] if mode == "ask" else [],
    }


def editor_action(w, body):
    """Called via Bridge on the UI thread. Stale web requests cannot edit a different item."""
    if not w.in_home:
        return {"closed": True}
    action = body.get("action", "read")
    if action == "read":
        if body.get("mode") == "ask" and "focused" in body:
            w.home_ask_focus(body.get("id"), body["focused"] is True)
            if (w.current and w.current.id == body.get("id") and w.ask_live
                    and w.ask_live.hands_free and body.get("listening") is True):
                w.ask_live.touch_home()
        return snapshot(w)
    item = w.current.id if w.current else ""
    if (body.get("id"), body.get("mode"), body.get("capture")) != (item, w.library_mode, w.capture_mode):
        raise ValueError("The active document changed. Reopen it to continue.")
    value = body.get("value", "")
    if not isinstance(value, str):
        raise ValueError("Expected text")
    if w.library_mode == "ask" and w.ask_live and w.ask_live.hands_free:
        if action in ("stop-hands-free", "new", "workspace", "select"):
            w.stop_live()
            if action == "stop-hands-free":
                return snapshot(w)
        elif action in ("Replay", "Retry", "Keep words", "Confirm Develop", "Confirm Explore", "Confirm Execute", "Cancel"):
            if not w.ask_live.recover_answer(action):
                raise ValueError("The response changed. Check the conversation.")
            return snapshot(w)
        elif action == "stop-voice":
            w.ask_live.interrupt()
            return snapshot(w)
        elif action == "ask":
            if not w.ask_live.send_now():
                raise ValueError("Check the draft and wait for Flow to finish.")
            return snapshot(w)
    if action == "edit":
        text = body.get("base")
        if not isinstance(text, str):
            raise ValueError("Missing draft")
        if w.capture_mode or w.library_mode == "ask":
            current = w.view.capture_input()
            if current != text:
                if w.capture_mode and value.startswith(text):
                    # A prediction may have been corrected during the web editor's debounce.
                    value = current + value[len(text):]
                elif current.startswith(text):
                    value += current[len(text):]
                else:
                    raise ValueError("The draft changed while you were typing.")
            w.view.set_capture_input(value)
        elif w.current_note and w.current_note.text == text:
            if value != text:
                w.type_note(value)
        else:
            raise ValueError("This note has changed. Reopen it before editing.")
    elif action == "compact":
        w.toggle_compact()
        return {"closed": True}
    elif action == "stop" and w.capture_mode:
        w.stop_capture()
    elif w.capture_mode:
        raise ValueError("Finish recording first")
    elif action == "select":
        if not any(row["id"] == value for row in w.library_items()):
            raise ValueError("That item is no longer available")
        w.select_library_item(value)
    elif action == "new":
        w.new_library_item()
    elif action == "copy":
        w.view._copy(w.current_note.text if w.library_mode == "notes" else w.current_answer)
    elif w.library_mode == "ask":
        if action == "access":
            w.choose_access(value)
        elif action == "approve-check":
            review = body.get("base")
            if not isinstance(review, dict) or review.get("confirmed") is not True:
                raise ValueError("Review the command before running it.")
            w.approve_check(w.current, review.get("workspace"), value, review.get("command"))
        elif action == "approve-answer":
            review = body.get("base")
            if not isinstance(review, dict) or review.get("confirmed") is not True:
                raise ValueError("Review the answer before saving.")
            w.approve_answer(w.current, review.get("workspace"), review.get("text"), value)
        elif action == "workspace":
            if body.get("base") != (w.session.workspace or ""):
                raise ValueError("The workspace changed. Choose again.")
            w.switch_ask_workspace(value)
        elif action == "ask":
            question = w.view.capture_input().strip()
            if question:
                why = w.ask(question)
                if why:
                    raise ValueError(why)
                w.view.set_capture_input("")
        elif action == "start-hands-free":
            if w.ask_live and not w.ask_live.enabled:
                w.toggle_hands_free()
        elif action in ("stop-hands-free", "stop-voice"):
            pass  # A spoken stop may already have released the microphone.
        elif action == "mic":
            w.start_conversation_dictation()
        elif action == "answer-style":
            w.choose_answer_style(value)
        elif action == "perspective":
            w.choose_perspective(value)
        elif action == "stop-answer":
            w.stop_streaming()
        elif action == "to-note" and w.current_answer:
            w.to_note(w.current_answer)
        else:
            raise ValueError("Choose an Ask action")
    elif action == "restore":
        w.restore_version(value)
    elif action == "refine" and kinds.valid(value):
        w.preview_refinement(value)
    elif action == "accept":
        w.accept_refinement()
    elif action == "discard":
        w.discard_refinement()
    elif action == "insert":
        why = w.send_note()
        if why:
            raise ValueError(why)
    else:
        raise ValueError("Choose a note action")
    return snapshot(w)
