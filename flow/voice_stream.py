"""Structured CLI response events. Only assistant text can reach the voice."""
import json
import re


def planner_args(name, conversation):
    sid = conversation.native_id
    plan = not conversation.implementing
    if name == "agy":
        return ("--input-format", "stream-json", "--output-format", "stream-json",
                *(("--mode", "plan") if plan else ()),
                *(("--conversation", sid) if sid else ()))
    if name == "kiro-cli":
        return ("chat", "--no-interactive", "--output-format", "stream-json",
                "--agent", "kiro_planner" if plan else "kiro_default",
                *(("--resume-id", sid) if sid else ()))
    if name == "claude":
        return ("-p", "--verbose", "--output-format", "stream-json", "--include-partial-messages",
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

    def line(self, line):
        if not line.strip() or self.failed:
            return
        try:
            event = json.loads(line)
            self._update(event)
        except (AttributeError, TypeError, ValueError, KeyError, RecursionError):
            self.failed = True

    def _update(self, event):
        kind = event.get("type")
        text = ""
        if event.get("error") in ("rate_limit", "rate_limit_exceeded", "insufficient_quota"):
            self.limited = True
            return
        if self.conversation is not None:
            working = (
                (self.provider == "agy" and event.get("step_update", {}).get("step_type")
                 in ("view_file", "list_dir", "grep_search", "find_by_name")) or
                (self.provider == "kiro-cli" and event.get("data", {}).get("update", {}).get("sessionUpdate")
                 == "tool_call") or
                (self.provider == "codex" and kind == "item.started"
                 and event.get("item", {}).get("type") == "command_execution") or
                (self.provider == "claude" and kind == "stream_event"
                 and event.get("event", {}).get("content_block", {}).get("type") == "tool_use"))
            if working:
                self.conversation.progress = "Checking project"
            elif kind in ("item.completed", "result", "runFinished"):
                self.conversation.progress = ""
        if self.provider == "agy":
            step = event.get("step_update", {})
            if step.get("step_type") != "agent_response" or step.get("state") not in ("ACTIVE", "DONE"):
                return
            if step.get("step_index") != self.index:
                self.text, self.sent, self.index = "", 0, step["step_index"]
            text = step.get("text_delta", "")
        elif self.provider == "kiro-cli":
            data = event.get("data", {})
            update = data.get("update", {})
            if kind == "sessionUpdate" and update.get("sessionUpdate") == "agent_message_chunk":
                content = update["content"]
                if content.get("type") == "text":
                    text = content["text"]
            if kind == "runFinished" and data.get("status") == "success":
                self.result = data.get("finalText")
                cid = data.get("sessionId", "")
                if isinstance(cid, str) and re.fullmatch(r"[0-9a-fA-F-]{36}", cid):
                    self.session = cid
        elif self.provider == "codex":
            item = event.get("item", {})
            if kind == "item.completed" and item.get("type") == "agent_message":
                self.result = item["text"]
                text = self.result
                self.text, self.sent = "", 0
            if kind in ("turn.failed", "error"):
                self.failed = True
        elif self.provider == "claude":
            if kind == "stream_event" and not event.get("parent_tool_use_id"):
                delta = event["event"].get("delta", {})
                if delta.get("type") == "text_delta":
                    text = delta["text"]
            if kind == "assistant" and self.conversation:
                for block in event.get("message", {}).get("content", []):
                    if block.get("type") == "tool_use" and block.get("name") == "ExitPlanMode":
                        self.conversation.plan_ready = True
                        self.result = block.get("input", {}).get("plan")
            if kind == "result" and not event.get("is_error"):
                self.session = event.get("session_id", "")
                self.result = event.get("result") or self.result
        if text and self.conversation is not None:
            self.conversation.progress = ""
        if text and self.report and len(self.text) < 12000:
            self.text += text[:12000 - len(self.text)]
            if (not self.sent or len(self.text) - self.sent >= 64 or self.text.endswith("\n")
                    or re.search(r"[.!?](?:\s|$)", self.text[self.sent:])):
                self.sent = len(self.text)
                try:
                    self.report(self.text)
                except Exception:
                    pass  # A presentation failure cannot invalidate a completed answer.
