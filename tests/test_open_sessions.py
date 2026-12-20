"""codex and opencode sessions, found and asked as copies (decisions.md 2026-12-04).

Ask talks to the session already open for the project; claude's were the only ones Flow
could see. These cover the other two: how each is found, and that each is asked through
a copy that leaves the person's own session as it was. No real agent, daemon or service
runs here.
"""

import threading
import unittest
from unittest import mock

import flow.acp as acp
import flow.codex_daemon as cd
import flow.refine as refine
import flow.sessions as sessions

NOW = 1_796_424_000.0


class TestFindingCodexSessions(unittest.TestCase):
    THREADS = [
        {"id": "t-idle", "cwd": "C:/p", "status": {"type": "idle"}, "name": "Fix the chord",
         "createdAt": 10},
        {"id": "t-busy", "cwd": "C:/p", "status": {"type": "active", "activeFlags": []},
         "preview": "Release notes for 0.9", "createdAt": 20},
        {"id": "t-broken", "cwd": "C:/p", "status": {"type": "systemError"}},
    ]

    def test_idle_and_working_sessions_are_open_and_broken_ones_are_not(self):
        found = {o.session_id: o for o in sessions.codex_sessions(lambda: self.THREADS)}
        self.assertEqual(set(found), {"t-idle", "t-busy"})
        self.assertFalse(found["t-idle"].busy)
        self.assertTrue(found["t-busy"].busy)
        self.assertEqual(found["t-busy"].name, "Release notes for 0.9", "the preview stands in")

    def test_no_daemon_is_no_sessions(self):
        def gone():
            raise cd.DaemonError("the codex daemon is not running")
        self.assertEqual(sessions.codex_sessions(gone), [])

    def test_a_copy_still_loaded_is_not_somebodys_session(self):
        d = mock.Mock()
        d.call.side_effect = lambda method, params, timeout=5: (
            {"data": ["t-idle", "fork-left-loaded"]} if method == "thread/loaded/list"
            else {"data": [self.THREADS[0]]})
        self.assertEqual([t["id"] for t in cd.open_threads(d)], ["t-idle"])


class TestFindingOpencodeSessions(unittest.TestCase):
    LISTED = {"data": [
        {"id": "ses_recent", "title": "Greeting", "outcome": "succeeded", "location": {"directory": "C:/p"},
         "time": {"created": (NOW - 600) * 1000, "updated": (NOW - 60) * 1000}},
        {"id": "ses_old", "title": "Last week", "outcome": "succeeded", "location": {"directory": "C:/p"},
         "time": {"created": (NOW - 9e5) * 1000, "updated": (NOW - 8e5) * 1000}},
        {"id": "ses_running_old", "title": "Long job", "outcome": "succeeded", "location": {"directory": "C:/p"},
         "time": {"created": (NOW - 9e5) * 1000, "updated": (NOW - 8e5) * 1000}},
    ]}

    def api(self, method, path, *rest):
        if path == "/api/session":
            return self.LISTED
        if path == "/api/session/active":
            return {"data": {"ses_running_old": {"type": "running"}}}
        return None

    def test_a_session_used_this_hour_or_working_now_is_open(self):
        found = {o.session_id: o for o in sessions.opencode_sessions(self.api, now=NOW)}
        self.assertEqual(set(found), {"ses_recent", "ses_running_old"})
        self.assertTrue(found["ses_running_old"].busy)
        self.assertFalse(found["ses_recent"].busy)

    def test_no_service_is_no_sessions(self):
        self.assertEqual(sessions.opencode_sessions(lambda *a: None, now=NOW), [])


class TestFlowsOwnSessionsAreNotYours(unittest.TestCase):
    """Found driving the real app: the first "open opencode session" was the spare Flow's
    own ACP connection had opened, and the next was Flow's own side chat."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.file = Path(tempfile.mkdtemp(prefix="flow-own-")) / "own-sessions.txt"
        saved = (set(acp.OWN_SESSIONS), acp.OWN_FILE)
        self.addCleanup(lambda: (acp.OWN_SESSIONS.clear(),
                                 acp.OWN_SESSIONS.update(saved[0]),
                                 setattr(acp, "OWN_FILE", saved[1])))

    def test_a_session_flow_opened_or_one_that_never_answered_is_left_out(self):
        listed = {"data": [
            {"id": "ses_flows", "outcome": "succeeded", "location": {"directory": "C:/p"},
             "time": {"created": NOW * 1000, "updated": NOW * 1000}},
            {"id": "ses_spare", "location": {"directory": "C:/p"},
             "time": {"created": NOW * 1000, "updated": NOW * 1000}},
            {"id": "ses_yours", "outcome": "succeeded", "location": {"directory": "C:/p"},
             "time": {"created": NOW * 1000, "updated": NOW * 1000}}]}
        acp.OWN_SESSIONS.add("ses_flows")
        api = lambda method, path, *r: listed if path == "/api/session" else {"data": {}}
        self.assertEqual([o.session_id for o in sessions.opencode_sessions(api, now=NOW)],
                         ["ses_yours"])

    def test_they_are_remembered_across_a_restart_and_only_ids_are_kept(self):
        acp.OWN_SESSIONS.clear()
        acp.remember_own(self.file)
        acp._own("ses_side_chat")
        acp.OWN_SESSIONS.clear()
        acp.remember_own(self.file)
        self.assertIn("ses_side_chat", acp.OWN_SESSIONS)
        self.assertEqual(self.file.read_text(encoding="utf-8").split(), ["ses_side_chat"])

    def test_the_file_is_bounded(self):
        acp.remember_own(self.file)
        with mock.patch.object(acp, "OWN_KEEP", 3):
            for i in range(5):
                acp._own(f"ses_{i}")
        self.assertEqual(self.file.read_text(encoding="utf-8").split(),
                         ["ses_2", "ses_3", "ses_4"])


class TestAskingACopy(unittest.TestCase):
    def test_opencode_is_forked_the_fork_asked_and_the_fork_deleted(self):
        calls = []

        def api(method, path, *rest):
            calls.append((method, path))
            return {"data": {"id": "ses_fork"}} if method == "POST" else {}

        with mock.patch.object(acp.POOL, "invoke",
                               return_value=("KIWI", "", False)) as invoke:
            out = sessions.ask_copy("opencode", "ses_real", "which word?", timeout=5,
                                    api=api)
        self.assertEqual(out, ("KIWI", ""))
        self.assertEqual(invoke.call_args.kwargs["session_id"], "ses_fork",
                         "never the person's own session")
        self.assertEqual(calls, [("POST", "/api/session/ses_real/fork"),
                                 ("DELETE", "/api/session/ses_fork")])

    def test_the_fork_is_deleted_even_when_asking_it_fails(self):
        calls = []

        def api(method, path, *rest):
            calls.append(method)
            return {"data": {"id": "ses_fork"}} if method == "POST" else {}

        with mock.patch.object(acp.POOL, "invoke",
                               return_value=(None, "opencode timed out after 5s", False)):
            out = sessions.ask_copy("opencode", "ses_real", "q", timeout=5, api=api)
        self.assertIsNone(out[0])
        self.assertEqual(calls, ["POST", "DELETE"])

    def test_opencode_that_will_not_fork_is_not_asked_at_all(self):
        with mock.patch.object(acp.POOL, "invoke") as invoke:
            out = sessions.ask_copy("opencode", "ses_real", "q", timeout=5,
                                    api=lambda *a: None)
        invoke.assert_not_called()
        self.assertEqual(out, (None, "opencode would not copy that session"))

    def test_codex_goes_to_its_daemon(self):
        with mock.patch.object(cd, "ask_copy", return_value=("READY", "")) as ask:
            self.assertEqual(sessions.ask_copy("codex", "t-1", "q", timeout=5), ("READY", ""))
        self.assertEqual(ask.call_args.args[:2], ("t-1", "q"))

    def test_claude_is_loaded_over_acp_which_is_already_a_copy(self):
        with mock.patch.object(acp.POOL, "invoke",
                               return_value=("answer", "", False)) as invoke:
            sessions.ask_copy("claude", "c-1", "q", timeout=5)
        self.assertEqual(invoke.call_args.kwargs["session_id"], "c-1")

    def test_ask_reaches_the_copy_even_for_an_agent_with_no_acp_adapter(self):
        cli = refine.Cli("codex", ("codex",))
        with mock.patch.object(sessions, "ask_copy", return_value=("READY", "")) as ask, \
                mock.patch.object(refine.acp, "ROUTES", {}):
            out = refine._call(cli, "", "", "q", timeout=5, session_id="t-1")
        self.assertEqual(out, ("READY", ""))
        self.assertEqual(ask.call_args.args[:2], ("codex", "t-1"))


class FakeDaemon:
    """The daemon's side of one copy: the fork, the turn, and its notifications."""

    def __init__(self, notes, fork_id="fork-1"):
        self.calls, self.notes, self.fork_id = [], list(notes), fork_id

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def call(self, method, params, timeout=5):
        self.calls.append((method, params))
        if method == "thread/fork":
            return {"thread": {"id": self.fork_id}}
        if method == "turn/start":
            return {"turn": {"id": "turn-1"}}
        return {}

    def next_note(self, wait):
        return self.notes.pop(0) if self.notes else None


def delta(text, thread="fork-1"):
    return {"method": "item/agentMessage/delta", "params": {"threadId": thread, "delta": text}}


DONE = {"method": "turn/completed",
        "params": {"threadId": "fork-1", "turn": {"status": "completed"}}}


class TestTheCodexCopy(unittest.TestCase):
    def test_the_copy_is_read_only_ephemeral_and_unloaded_afterwards(self):
        d = FakeDaemon([delta("RE"), delta("ADY", thread="someone-else"), delta("ADY"), DONE])
        seen = []
        out = cd.ask_copy("t-real", "which word?", timeout=5, on_chunk=seen.append,
                          daemon_factory=lambda: d)
        self.assertEqual(out, ("READY", ""))
        self.assertEqual(seen, ["RE", "READY"], "another thread's words are not this answer")
        fork = d.calls[0]
        self.assertEqual(fork[0], "thread/fork")
        self.assertEqual({k: fork[1][k] for k in ("threadId", "ephemeral", "sandbox")},
                         {"threadId": "t-real", "ephemeral": True, "sandbox": "read-only"})
        self.assertEqual(d.calls[1][1]["threadId"], "fork-1", "the turn is on the copy")
        self.assertEqual(d.calls[-1], ("thread/unsubscribe", {"threadId": "fork-1"}))

    def test_a_picture_goes_as_codexs_own_local_image(self):
        d = FakeDaemon([delta("A red error"), DONE])
        cd.ask_copy("t-real", "what is this", timeout=5, daemon_factory=lambda: d,
                    image=r"C:\t\flow-screen-x\screen.png")
        turn = dict(d.calls)["turn/start"]
        self.assertEqual(turn["input"], [
            {"type": "text", "text": "what is this"},
            {"type": "localImage", "path": r"C:\t\flow-screen-x\screen.png"}])

    def test_a_cancel_interrupts_the_copys_turn(self):
        stop = threading.Event()
        stop.set()
        d = FakeDaemon([delta("RE")])
        out = cd.ask_copy("t-real", "q", timeout=5, cancel=stop, daemon_factory=lambda: d)
        self.assertEqual(out, (None, "codex was cancelled"))
        self.assertIn(("turn/interrupt", {"threadId": "fork-1", "turnId": "turn-1"}), d.calls)

    def test_no_daemon_says_so(self):
        def gone():
            raise cd.DaemonError("the codex daemon is not running")
        self.assertEqual(cd.ask_copy("t", "q", timeout=5, daemon_factory=gone),
                         (None, "the codex daemon is not running"))


class TestCodexDaemonHardening(unittest.TestCase):
    def test_open_threads_paginates_cursor(self):
        d = mock.Mock()
        calls = []

        def call(method, params, timeout=5):
            calls.append((method, dict(params)))
            if method == "thread/loaded/list":
                return {"data": ["t-1", "t-2"]}
            if params.get("cursor") is None:
                return {"data": [{"id": "t-1"}], "nextCursor": "p2"}
            return {"data": [{"id": "t-2"}]}

        d.call.side_effect = call
        got = cd.open_threads(d)
        self.assertEqual([t["id"] for t in got], ["t-1", "t-2"])
        self.assertEqual(calls[2][1]["cursor"], "p2")

    def test_codex_resolver_rejects_cwd_executable(self):
        import os
        cwd_exe = os.path.join(os.getcwd(), "codex")
        with mock.patch("flow.refine._which", return_value=cwd_exe), \
                mock.patch("pathlib.Path.is_file", return_value=False):
            self.assertIsNone(cd._codex())

    def test_websocket_continuation_and_ping_pong(self):
        import io
        import json
        import queue
        import struct

        def ws_frame(fin: bool, op: int, payload: bytes) -> bytes:
            b0 = (0x80 if fin else 0) | op
            n = len(payload)
            if n < 126:
                return bytes([b0, n]) + payload
            return bytes([b0, 126]) + struct.pack(">H", n) + payload

        msg = json.dumps({"method": "turn/completed", "params": {"ok": True}}).encode()
        stream = (ws_frame(True, 9, b"hi")
                  + ws_frame(False, 1, msg[:10])
                  + ws_frame(True, 0, msg[10:])
                  + ws_frame(True, 8, b""))
        d = cd.Daemon.__new__(cd.Daemon)
        d._lines = False
        d._inbox = queue.Queue()
        d._write_lock = threading.Lock()
        d.proc = mock.Mock()
        d.proc.stdout = io.BytesIO(stream)
        d.proc.stdin = io.BytesIO()
        d._read()
        first = d._inbox.get_nowait()
        self.assertEqual(first, {"method": "turn/completed", "params": {"ok": True}})
        self.assertIsNone(d._inbox.get_nowait())
        sent = d.proc.stdin.getvalue()
        self.assertEqual(sent[0], 0x8A)  # FIN + PONG

    def test_handshake_rejects_oversized_header(self):
        import io
        d = cd.Daemon.__new__(cd.Daemon)
        d._write_lock = threading.Lock()
        d.proc = mock.Mock()
        d.proc.poll.return_value = 0
        d.proc.stdin = io.BytesIO()
        d.proc.stdout = io.BytesIO(b"X" * (cd._MAX_HANDSHAKE_BYTES + 10))
        with self.assertRaises(cd.DaemonError):
            d._handshake()


if __name__ == "__main__":
    unittest.main()
