"""Structured CLI response events. Only assistant text can reach the voice."""
import json
import re
import threading

OUTPUT_MAX_CHARS = 1_000_000


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def _as_str(value) -> str:
    return value if isinstance(value, str) else ""


def planner_args(name, conversation):
    sid = conversation.native_id
    plan = not conversation.implementing
    trusted = getattr(conversation, "trusted", False) is True
    keep_history = getattr(conversation, "keep_history", True) is not False
    if name == "agy":
        return ("--input-format", "stream-json", "--output-format", "stream-json",
                *(("--mode", "plan") if plan else ()),
                *(("--conversation", sid) if sid else ()))
    if name == "kiro-cli":
        return ("chat", "--no-interactive", "--output-format", "stream-json",
                "--agent", "kiro_planner" if plan else "kiro_default",
                *(("--trust-tools=",) if (not trusted or plan) else ()),
                *(("--resume-id", sid) if sid else ()))
    if name == "claude":
        return ("-p", "--verbose", "--output-format", "stream-json", "--include-partial-messages",
                *(("--safe-mode",) if not trusted else ()),
                *(("--no-session-persistence",) if (not keep_history and not sid) else ()),
                "--permission-mode", "plan" if plan else "default",
                *(("--resume", sid) if sid else ()))
    raise ValueError(f"{name} has no Ask planner")


class AnswerStream:
    def __init__(self, provider, report, conversation=None):
        self.conversation = conversation
        self.provider = provider
        self.report = report
        self.text = ""
        self.result = None
        self.index = None
        self.sent = 0
        self.session = ""
        self.failed = False
        self.limited = False
        self._lock = threading.Lock()

    def line(self, line):
        if not isinstance(line, str) or not line.strip():
            return
        with self._lock:
            if self.failed:
                return
            try:
                event = json.loads(line)
            except (TypeError, ValueError, RecursionError):
                return
            if not isinstance(event, dict):
                return
            try:
                report_text = self._update(event)
            except (AttributeError, TypeError, ValueError, KeyError, RecursionError):
                self.failed = True
                return
        if report_text is not None and self.report:
            try:
                self.report(report_text)
            except Exception:
                pass  # A presentation failure cannot invalidate a completed answer.

    def _update(self, event):
        kind = event.get("type")
        text = ""
        if event.get("error") in ("rate_limit", "rate_limit_exceeded", "insufficient_quota"):
            self.limited = True
            return None
        step = _as_dict(event.get("step_update"))
        data = _as_dict(event.get("data"))
        update = _as_dict(data.get("update"))
        item = _as_dict(event.get("item"))
        ev = _as_dict(event.get("event"))
        conv = self.conversation
        if conv is not None:
            working = (
                (self.provider == "agy" and step.get("step_type")
                 in ("view_file", "list_dir", "grep_search", "find_by_name")) or
                (self.provider == "kiro-cli" and update.get("sessionUpdate") == "tool_call") or
                (self.provider == "codex" and kind == "item.started"
                 and item.get("type") == "command_execution") or
                (self.provider == "claude" and kind == "stream_event"
                 and _as_dict(ev.get("content_block")).get("type") == "tool_use"))
            if working:
                conv.progress = "Checking project"
            elif (kind in ("item.completed", "result", "runFinished")
                  or (self.provider == "agy" and event.get("event") == "result")):
                conv.progress = ""
        if self.provider == "agy":
            if step.get("step_type") != "agent_response" or step.get("state") not in ("ACTIVE", "DONE"):
                return None
            step_index = step.get("step_index")
            if step_index != self.index:
                self.text, self.sent, self.index = "", 0, step_index
            text = _as_str(step.get("text_delta"))
        elif self.provider == "kiro-cli":
            if kind == "sessionUpdate" and update.get("sessionUpdate") == "agent_message_chunk":
                content = _as_dict(update.get("content"))
                if content.get("type") == "text":
                    text = _as_str(content.get("text"))
            if kind == "runFinished" and data.get("status") == "success":
                final_text = data.get("finalText")
                if isinstance(final_text, str):
                    self.result = final_text[:OUTPUT_MAX_CHARS]
                cid = data.get("sessionId")
                if isinstance(cid, str) and re.fullmatch(r"[0-9a-fA-F-]{36}", cid):
                    self.session = cid
        elif self.provider == "codex":
            if kind == "item.completed" and item.get("type") == "agent_message":
                msg_text = item.get("text")
                if isinstance(msg_text, str):
                    self.result = msg_text[:OUTPUT_MAX_CHARS]
                    text = msg_text
                    self.text, self.sent = "", 0
            if kind in ("turn.failed", "error"):
                self.failed = True
        elif self.provider == "claude":
            if kind == "stream_event" and not event.get("parent_tool_use_id"):
                delta = _as_dict(ev.get("delta"))
                if delta.get("type") == "text_delta":
                    text = _as_str(delta.get("text"))
            if kind == "assistant" and conv is not None:
                for raw_block in _as_list(_as_dict(event.get("message")).get("content")):
                    block = _as_dict(raw_block)
                    if block.get("type") == "tool_use" and block.get("name") == "ExitPlanMode":
                        conv.plan_ready = True
                        plan = _as_dict(block.get("input")).get("plan")
                        if isinstance(plan, str):
                            self.result = plan[:OUTPUT_MAX_CHARS]
            if kind == "result" and not event.get("is_error"):
                sid = event.get("session_id")
                if isinstance(sid, str):
                    self.session = sid
                res = event.get("result")
                if isinstance(res, str) and res:
                    self.result = res[:OUTPUT_MAX_CHARS]
        if text and conv is not None:
            conv.progress = ""
        if text and self.report and len(self.text) < OUTPUT_MAX_CHARS:
            self.text += text[:OUTPUT_MAX_CHARS - len(self.text)]
            if (not self.sent or len(self.text) - self.sent >= 64 or self.text.endswith("\n")
                    or re.search(r"[.!?](?:\s|$)", self.text[self.sent:])):
                self.sent = len(self.text)
                return self.text
        return None
