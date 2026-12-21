"""Flow Home's expanded editor uses the same session, draft and note store as the pill."""
from dataclasses import asdict

from .. import agents, kinds
from .api import MAX_QUESTION_CHARS


def _messages(w, before=None):
    start, entries = w.message_page(before)
    return {"start": start, "messages": [
        {"kind": e["kind"], "text": e["text"], "index": i}
        for i, e in enumerate(entries, start)
        if e.get("kind") in ("asked", "answered") and e.get("text")
    ]}


def snapshot(w):
    mode = w.library_mode
    tab = w.current
    note = w.current_note if mode == "notes" and not w.capture_mode else None
    preview = tab.refinement if note else None
    field = w.view.capture_input() if w.capture_mode or mode == "ask" else ""
    workspace, folders = w.ask_workspaces() if mode == "ask" else ("", [])
    live = w.ask_live if mode == "ask" else None
    hands_free = bool(live and live.enabled and live.hands_free)
    plan = w.plan_answer if mode == "ask" else ""
    eye = vars(w.session).get("desktop_eye")
    return {
        "desktopEye": eye.label if eye and eye.available else "",
        "compactNotes": bool(w.native_notes and w.compact and mode == "notes"),
        "noteAnswer": w.drawer_answer if note and w.ask_drawer else "",
        "plan": plan,
        "canCopySession": bool(mode == "ask" and w.native_session_id and not w.session.asking),
        "planReady": bool(plan and w.current_exchanges and w.current_exchanges[-1].get("plan_ready")),
        "handsFreeAvailable": bool(live and (not live.enabled or hands_free)),
        "handsFree": hands_free,
        "micLevel": max(0, min(8, round((live.level_db + 84) / 8))) if hands_free else 0,
        "sendPhrase": live.enter_phrase if hands_free else "",
        "recovery": live.recovery if hands_free else "",
        "voiceStatus": (live.status if hands_free else
                        w.ask_progress or (live.status if live and not live.enabled else "")
                        if mode == "ask" else ""),
        "speaking": bool(hands_free and live.speaking),
        "agent": getattr(agents.conversation_cli(w.session), "name", "") if mode == "ask" else "",
        "workspace": workspace, "workspaces": folders,
        "mode": mode, "id": tab.id if tab else "", "title": tab.title if tab else "",
        "rows": w.library_items(), "text": note.text if note else field,
        "capture": w.capture_mode, "finishing": w.capture_finishing,
        "busy": bool(getattr(w.session, "agent_busy", False)),
        "canAsk": w.can_ask, "stream": w.streaming if mode == "ask" else "",
        "failed": bool(mode == "ask" and w.current_exchanges and w.current_exchanges[-1].get("failed")),
        **(_messages(w) if mode == "ask" else {"messages": []}),
        "version": note.versions[-1].id if note else None,
        "caret": w.home_note_caret(note) if note else None,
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
        if body.get("mode") == "notes" and "focused" in body:
            w.home_note_focus(body.get("id"), body.get("version"),
                              body.get("selection") if body["focused"] is True else None)
        if body.get("mode") == "ask" and "focused" in body:
            w.home_ask_focus(body.get("id"), body["focused"] is True)
            if (w.current and w.current.id == body.get("id") and w.ask_live
                    and w.ask_live.hands_free and body.get("listening") is True):
                w.ask_live.touch_home()
        return snapshot(w)
    item = w.current.id if w.current else ""
    if (body.get("id"), body.get("mode"), body.get("capture")) != (item, w.library_mode, w.capture_mode):
        raise ValueError("The active document changed. Reopen it to continue.")
    if action == "older" and w.library_mode == "ask":
        return _messages(w, body.get("before"))
    value = body.get("value", "")
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("Expected text")
    if w.library_mode == "ask" and w.ask_live and w.ask_live.hands_free:
        if action in ("stop-hands-free", "new", "workspace", "select"):
            w.stop_live()
            if action == "stop-hands-free":
                return snapshot(w)
        elif action in ("Replay", "Retry", "Keep words"):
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
        if action in ("desktop-eye", "desktop-stop"):
            eye = vars(w.session).get("desktop_eye")
            if eye and action == "desktop-stop":
                eye.stop()
            elif eye and eye.available:
                eye.open()
            return snapshot(w)
        if action == "export-session":
            return {"name": w.export_session()}
        if action == "copy-session":
            w.copy_session_id()
        elif action == "implement":
            w.implement_plan(value)
        elif action == "workspace":
            if body.get("base") != (w.session.workspace or ""):
                raise ValueError("The workspace changed. Choose again.")
            w.switch_ask_workspace(value)
        elif action == "ask":
            question = w.view.capture_input().strip()
            if question:
                if "\x00" in question:
                    raise ValueError("Expected text")
                if len(question) > MAX_QUESTION_CHARS:
                    raise ValueError(f"Keep a question under {MAX_QUESTION_CHARS:,} characters.")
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
    elif action == "ask-note" and w.current_note and value.strip():
        question = value.strip()
        if len(question) > MAX_QUESTION_CHARS:
            raise ValueError(f"Keep a question under {MAX_QUESTION_CHARS:,} characters.")
        if why := w.ask_about_note(question):
            raise ValueError(why)
    elif action == "append-answer" and w.current_note and w.ask_drawer:
        w.add_drawer_answer_to_note()
        w.close_ask_drawer()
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
