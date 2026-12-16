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
    return {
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
        return snapshot(w)
    item = w.current.id if w.current else ""
    if (body.get("id"), body.get("mode"), body.get("capture")) != (item, w.library_mode, w.capture_mode):
        raise ValueError("The active document changed. Reopen it to continue.")
    value = body.get("value", "")
    if not isinstance(value, str):
        raise ValueError("Expected text")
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
        if action == "workspace":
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
