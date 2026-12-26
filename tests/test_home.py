"""Flow Home: the window for everything that isn't talking (decisions.md 2026-09-22).

What is pinned here, in the order a request meets it:

- the **server** answers only its own host, its own origin and its own token, serves a
  fixed list of files and nothing else, and closes a connection it refused;
- the **bridge** runs a call on the session's thread and hands back its answer, its
  exception, or `Busy` when the pill is not pumping;
- the **API** reads and changes what the pages show, through the demo's `FakeSession` —
  the same pretend session `python -m flow.home.demo` serves;
- the **session, transcriber, microphone and profile** hooks it needed: `post`, a live
  model swap that cannot hand a decode a dropped model, a microphone switch by name, and
  six settings that were flags;
- the **downloads** report bytes and stop when cancelled;
- the **window** is Edge in app mode with a profile of its own, or the browser.

Nothing here opens a window, touches the network, loads a model or reaches the real
`~/.flow`: every profile is in a temporary folder.
"""

import json
import queue
import sys
import tempfile
import threading
import types
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import audio, kinds, mac_app, stats  # noqa: E402
from flow.home import Home, PAGES  # noqa: E402
from flow.home import api as api_mod  # noqa: E402
from flow.home import models as models_mod  # noqa: E402
from flow.home import window as window_mod  # noqa: E402
from flow.home.bridge import Bridge, Busy  # noqa: E402
from flow.home.demo import FakeSession  # noqa: E402
from flow.home.server import FILES, HomeServer  # noqa: E402
from flow.profile import Profile  # noqa: E402
from flow.session import Session  # noqa: E402

STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class Pumped:
    """A FakeSession whose posted calls run on a thread of their own, as a pill's frames
    would run them — so the bridge really crosses a thread."""

    def __init__(self, test: unittest.TestCase) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="flow-home-test-"))
        self.profile = Profile(self.folder / "profile.json")
        self.session = FakeSession(self.profile)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()
        test.addCleanup(self._stop.set)
        self.home = Home(self.session, profile=self.profile, hotkeys=None, lite=False,
                         lexicon_path=self.folder / "lexicon.txt",
                         trace_path=self.folder / "diag.jsonl")
        self.home.design = "compact"
        test.addCleanup(self.home.close)

    def _pump(self) -> None:
        while not self._stop.is_set():
            self.session.run_posted()
            time.sleep(0.005)

    def call(self, method: str, path: str, body: dict | None = None):
        return self.home.api.handle(method, path, body or {})


# ------------------------------------------------------------------------------ server


class TestTheServerAnswersOnlyItsOwnWindow(unittest.TestCase):
    """Three checks in front of every API call, and a file list instead of a folder."""

    def setUp(self):
        self.calls = []

        def handle(method, path, body):
            self.calls.append((method, path, body))
            return 200, {"ok": True}

        self.server = HomeServer(handle)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, body=None, token=None, headers=None, ctype="application/json"):
        data = None if body is None else (body if isinstance(body, bytes)
                                          else json.dumps(body).encode())
        req = urllib.request.Request(self.server.origin + path, data=data,
                                     method="POST" if data is not None else "GET")
        req.add_header("X-Flow-Token", self.server.token if token is None else token)
        if data is not None and ctype:
            req.add_header("Content-Type", ctype)
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                return res.status, res.headers, res.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers, err.read()

    def test_it_listens_on_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_the_right_token_reaches_the_api(self):
        status, _h, body = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertEqual(self.calls, [("GET", "/api/state", {})])

    def test_a_wrong_or_missing_token_is_refused_before_the_api(self):
        for token in ("", "nope", self.server.token + "x"):
            with self.subTest(token=token):
                status, _h, body = self.request("/api/state", token=token)
                self.assertEqual(status, 401)
                self.assertIn("open Flow Home again", json.loads(body)["error"])
        self.assertEqual(self.calls, [])

    def test_another_host_is_refused_which_is_what_stops_dns_rebinding(self):
        status, _h, _b = self.request("/api/state", headers={"Host": "evil.example:80"})
        self.assertEqual(status, 421)
        self.assertEqual(self.calls, [])

    def test_another_origin_is_refused(self):
        status, _h, _b = self.request("/api/state",
                                      headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.calls, [])

    def test_a_post_must_be_a_json_object(self):
        for body, ctype in ((b"word=boom", "application/x-www-form-urlencoded"),
                            (b"[1, 2]", "application/json"),
                            (b"{nope", "application/json")):
            with self.subTest(ctype=ctype, body=body):
                status, headers, _b = self.request("/api/settings/send", body, ctype=ctype)
                self.assertEqual(status, 400)
                # A refusal may not have read the body it refused; the connection goes.
                self.assertEqual(headers.get("Connection"), "close")
        self.assertEqual(self.calls, [])

    def test_a_json_post_reaches_the_api_with_its_body(self):
        status, _h, _b = self.request("/api/settings/send", {"word": "tango"})
        self.assertEqual(status, 200)
        self.assertEqual(self.calls, [("POST", "/api/settings/send", {"word": "tango"})])

    def test_large_draft_round_trip_is_limited_to_writing_routes(self):
        draft = "Project requirements and acceptance criteria. " * 900
        for path, payload in (
            ("/api/flow-window/editor", {"action": "edit", "value": draft, "base": draft}),
            ("/api/transforms/preview", {"text": "東京で会いましょう " * 2700}),
            ("/api/transforms/replace", {"text": "東京で会いましょう " * 2700}),
        ):
            status, _, _ = self.request(path, payload)
            self.assertEqual(status, 200, path)
            self.assertEqual(self.calls[-1][2], payload)
        self.assertEqual(self.request("/api/settings/send", {"value": draft * 2})[0], 400)

    def test_the_page_and_its_files_are_served_with_the_policy(self):
        for path in ("/", "/tokens.css", "/app.css", "/theme.js", "/app.js",
                     "/fonts/IBMPlexSans-Regular.ttf"):
            with self.subTest(path=path):
                status, headers, body = self.request(path)
                self.assertEqual(status, 200)
                self.assertTrue(body)
                self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

    def test_nothing_outside_the_list_is_served(self):
        for path in ("/../flow/__main__.py", "/static/app.js", "/flow/profile.py",
                     "/%2e%2e/pyproject.toml", "/fonts/../app.js"):
            with self.subTest(path=path):
                status, _h, _b = self.request(path)
                self.assertEqual(status, 404)

    def test_connected_means_a_window_polled_recently(self):
        self.assertFalse(self.server.connected())
        self.request("/api/state")
        self.assertTrue(self.server.connected())

    def test_every_listed_file_exists(self):
        for path, (file, _ctype) in FILES.items():
            with self.subTest(path=path):
                self.assertTrue(file.is_file(), file)

    def test_head_on_api_returns_405_without_consuming_one_shot_state(self):
        req = urllib.request.Request(self.server.origin + "/api/state", method="HEAD")
        req.add_header("X-Flow-Token", self.server.token)
        with mock.patch("traceback.print_exc"), \
                self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(caught.exception.code, 405)
        self.assertEqual(self.calls, [])

    def test_transfer_encoding_is_rejected_with_connection_close(self):
        import socket

        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5) as sock:
            sock.sendall(
                f"POST /api/settings/send HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.server.port}\r\n"
                f"X-Flow-Token: {self.server.token}\r\n"
                f"Content-Type: application/json\r\n"
                f"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n".encode()
            )
            raw = sock.recv(4096).decode("utf-8", "replace")
        self.assertIn("501", raw.splitlines()[0])
        self.assertIn("Connection: close", raw)
        self.assertEqual(self.calls, [])

    def test_oversized_content_length_is_rejected_before_reading_body(self):
        import socket

        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5) as sock:
            sock.sendall(
                f"POST /api/settings/send HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.server.port}\r\n"
                f"X-Flow-Token: {self.server.token}\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: 5000000\r\n\r\n".encode()
            )
            raw = sock.recv(4096).decode("utf-8", "replace")
        self.assertIn("400", raw.splitlines()[0])
        self.assertIn("Connection: close", raw)
        self.assertEqual(self.calls, [])

    def test_cross_site_sec_fetch_site_is_rejected(self):
        status, _h, _b = self.request("/api/state", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        self.assertEqual(self.calls, [])

    def test_handler_sets_socket_timeout_and_catches_api_exceptions(self):
        from flow.home.server import _Handler

        self.assertEqual(_Handler.timeout, 10)
        boom_server = HomeServer(lambda _m, _p, _b: (_ for _ in ()).throw(RuntimeError("boom")))
        boom_server.start()
        self.addCleanup(boom_server.stop)
        req = urllib.request.Request(boom_server.origin + "/api/state", method="GET")
        req.add_header("X-Flow-Token", boom_server.token)
        with mock.patch("traceback.print_exc"), \
                self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(caught.exception.code, 500)
        self.assertIn("internal server error", caught.exception.read().decode())

    def test_bootstrap_auth_code_exchanges_once_for_bearer_token(self):
        code = self.server.issue_auth_code()
        status, _h, body = self.request("/api/auth", {"code": code}, token="")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"token": self.server.token})
        replay_status, _h, _b = self.request("/api/auth", {"code": code}, token="")
        self.assertEqual(replay_status, 401)
        cross_status, _h, _b = self.request(
            "/api/auth", {"code": self.server.issue_auth_code()}, token="",
            headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(cross_status, 403)


class TestThePageWritesNoInlineStyleOrScript(unittest.TestCase):
    """The policy allows the page's own files and nothing inline. A `style="…"` in the
    markup would be dropped silently by the browser, which is the kind of failure that
    only shows up as a picture that looks slightly wrong."""

    def test_no_inline_style_attributes(self):
        for name in ("index.html", "app.js"):
            with self.subTest(name=name):
                self.assertNotIn('style="', (STATIC / name).read_text(encoding="utf-8"))

    def test_no_inline_script(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertEqual(html.count("<script"), 5)
        self.assertIn('<script src="/note_format.js" defer></script>', html)
        self.assertIn('<script src="/editor.js" defer></script>', html)
        self.assertIn('<script src="/theme.js"></script>', html)
        self.assertIn('<script src="/runtime.js" defer></script>', html)
        self.assertIn('<script src="/app.js" defer></script>', html)

    def test_the_saved_theme_is_applied_before_styles_and_the_first_draw(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertLess(html.index('<script src="/theme.js"></script>'),
                        html.index('<link rel="stylesheet" href="/tokens.css">'))
        bootstrap = (STATIC / "theme.js").read_text(encoding="utf-8")
        self.assertIn("document.documentElement.dataset.theme", bootstrap)
        self.assertIn('localStorage.getItem("flow-theme")', bootstrap)
        self.assertIn('"light"', bootstrap)

    def test_shared_toolbar_toggles_appearance_without_a_menu(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="appearance"', html)
        self.assertIn('getElementById("appearance")', js)
        self.assertIn('darkMode() ? "light" : "dark"', js)
        self.assertNotIn('data-act="theme-menu"', js)

    def test_system_theme_changes_recolour_the_svg_icons_without_a_restart(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('matchMedia("(prefers-color-scheme: dark)")', js)
        self.assertIn('addEventListener("change"', js)
        self.assertIn('window.flowTheme.current() === "system"', js)

    def test_home_has_no_hand_copied_palette_or_icon_stroke(self):
        import re

        for name in ("app.css", "app.js"):
            with self.subTest(name=name):
                text = (STATIC / name).read_text(encoding="utf-8")
                self.assertNotRegex(text, re.compile(r"#[0-9A-Fa-f]{6}(?![0-9A-Fa-f])"))
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("sw = STROKE", js)
        self.assertNotIn("sw = 1.6", js)

    def test_the_token_is_sent_as_a_header_and_never_as_a_query(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('"X-Flow-Token": TOKEN', js)
        self.assertNotIn("?token=", js)
        self.assertNotIn('start.get("token")', js)
        self.assertIn('"/api/auth"', js)
        self.assertIn("redeemAuthCode", js)

    def test_app_js_exchanges_bootstrap_code_via_api_auth_and_rejects_hash_token(self):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function runCase(initialHash) {
  const storage = new Map();
  const fetchCalls = [];
  let replacedHash = initialHash;
  const mkEl = () => ({
    innerHTML: "", textContent: "", hidden: false, style: {},
    classList: { toggle() {}, add() {}, remove() {} },
    addEventListener() {}, remove() {},
    querySelectorAll: () => [],
    querySelector: () => mkEl(),
    dataset: {}, disabled: false, setAttribute() {},
    parentElement: { addEventListener() {}, open: false },
    appendChild() {},
  });
  const context = {
    URLSearchParams, Promise, Error, JSON, console,
    setTimeout: () => 0, clearTimeout: () => {},
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    navigator: { platform: "MacIntel", userAgent: "Mac" },
    location: { get hash() { return replacedHash; }, set hash(v) { replacedHash = v; } },
    history: { replaceState(_s, _t, url) { replacedHash = url; } },
    sessionStorage: {
      getItem(k) { return storage.has(k) ? storage.get(k) : null; },
      setItem(k, v) { storage.set(k, String(v)); },
    },
    localStorage: { getItem: () => null, setItem() {} },
    document: {
      getElementById: () => mkEl(),
      querySelector: () => mkEl(),
      querySelectorAll: () => [],
      createElement: () => mkEl(),
      addEventListener() {},
      body: { classList: { toggle() {}, add() {}, remove() {} }, appendChild() {} },
      documentElement: { dataset: {} },
    },
    window: {
      addEventListener() {},
      flowTheme: { current: () => "light", apply() {}, set() {} },
      FlowPages: { load: () => undefined, ensure: async () => false, render: () => "", mount() {} },
      FlowEditor: { unmount() {} },
    },
    fetch: async (url, opts) => {
      fetchCalls.push({ url, opts });
      if (url === "/api/auth") {
        const body = JSON.parse(opts.body);
        if (body.code === "good-code") {
          return { ok: true, status: 200, json: async () => ({ token: "secret-bearer" }) };
        }
        return { ok: false, status: 401, json: async () => ({ error: "stale" }) };
      }
      const token = opts?.headers?.["X-Flow-Token"];
      if (token !== "secret-bearer") {
        return { ok: false, status: 401, json: async () => ({ error: "unauthorized" }) };
      }
      return { ok: true, status: 200, json: async () => ({ health: "ready", failures: [] }) };
    },
  };
  context.window.window = context.window;
  context.globalThis = context;
  vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), context);
  return new Promise((resolve) => setTimeout(() => resolve({ storage, fetchCalls, replacedHash }), 30));
}

(async () => {
  const c1 = await runCase("#code=good-code&page=models");
  assert.equal(c1.replacedHash, "#/models");
  assert.equal(c1.storage.get("flow-token"), "secret-bearer");
  assert.equal(c1.fetchCalls[0].url, "/api/auth");
  assert.deepEqual(JSON.parse(c1.fetchCalls[0].opts.body), { code: "good-code" });
  assert.ok(c1.fetchCalls.slice(1).length >= 1);
  assert.ok(c1.fetchCalls.slice(1).every(c => c.opts.headers["X-Flow-Token"] === "secret-bearer"));

  const c2 = await runCase("#token=leaked&page=models");
  assert.equal(c2.storage.get("flow-token"), undefined);
  assert.equal(c2.fetchCalls.some(c => c.opts?.headers?.["X-Flow-Token"] === "leaked"), false);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        done = subprocess.run([node, "-e", script, str(STATIC / "app.js")],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stderr)


class TestAnAnswerIsDrawnOnlyOnThePageThatAsked(unittest.TestCase):
    """A voice change on Models, then a click on Settings before it answered, drew
    Settings from Models' payload: "Cannot read properties of undefined (reading
    'chosen')". Every action goes through `run`, so the rule is pinned there: the page
    is taken when the action starts, and its answer redraws only that page."""

    def test_run_remembers_the_page_and_checks_it_before_drawing(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        body = js[js.index("async function run(fn, done"):]
        body = body[:body.index("\n  }\n")]
        self.assertIn("const page = current();", body)
        self.assertIn("current() === page", body)
        self.assertIn("LOAD[page]", body)
        self.assertNotIn("LOAD[current()]", body)

    def test_an_acknowledgment_is_never_drawn_as_a_page(self):
        # "Open folder" (Settings, Models, Voice) and Preview answer `{"ok": True}`, and
        # drawn as the page that is a page with no microphone and no models — the
        # "reading 'chosen'" error on the owner's Settings page. Every route that answers
        # like that must be called with `run(..., false)`, which does not redraw.
        import ast
        import re

        api_src = (Path(__file__).resolve().parent.parent / "flow" / "home" / "api.py"
                   ).read_text(encoding="utf-8")
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        routes = dict(re.findall(r'\("POST", "/api/([^"]+)"\): self\.(\w+)', api_src))
        service_src = (Path(__file__).resolve().parent.parent / "flow" / "home" /
                       "page_services.py").read_text(encoding="utf-8")
        acks = set()
        for tree in (ast.parse(api_src), ast.parse(service_src)):
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name in routes.values():
                    for ret in ast.walk(node):
                        if (isinstance(ret, ast.Return) and isinstance(ret.value, ast.Dict)
                                and [getattr(k, "value", None) for k in ret.value.keys]
                                == ["ok"]):
                            acks.add(node.name)
        called = {route for route, name in routes.items() if name in acks}
        self.assertEqual(called, {"open", "replies/preview", "failure/fix", "flow-window/open"})
        for route in called:
            with self.subTest(route=route):
                calls = re.findall(r'run\(\(\) => api\("%s"[^\n]*' % re.escape(route), js)
                self.assertTrue(calls, f"{route} is not called through run()")
                for call in calls:
                    self.assertTrue(call.rstrip(",").endswith("null, false)"), call)

    def test_every_other_redraw_is_already_guarded(self):
        # The page fetch and the poll both check the page after their await; `run` was
        # the one path that did not.
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("if (current() !== name) return;", js)
        self.assertRegex(js, r'if \(current\(\) === name && !document\.querySelector\("[^"]+"\)\) \{'
                             r'\s*data = fresh;\s*draw\(name, false\);\s*\}')


# ------------------------------------------------------------------------------ bridge


class TestTheBridge(unittest.TestCase):
    def test_the_call_runs_on_the_posting_thread_and_its_answer_comes_back(self):
        q = queue.SimpleQueue()
        where = []

        def pump():
            fn = q.get(timeout=2)
            where.append(threading.current_thread().name)
            fn()

        t = threading.Thread(target=pump, name="the-pill")
        t.start()
        self.assertEqual(Bridge(q.put).call(lambda: 42), 42)
        t.join()
        self.assertEqual(where, ["the-pill"])

    def test_its_exception_comes_back_too(self):
        def post(fn):
            fn()

        with self.assertRaises(ValueError):
            Bridge(post).call(lambda: (_ for _ in ()).throw(ValueError("no")))

    def test_a_pill_that_is_not_pumping_is_busy_not_a_hang(self):
        with self.assertRaises(Busy):
            Bridge(lambda fn: None).call(lambda: 1, timeout=0.05)

    def test_reentrant_call_from_session_thread_fails_fast(self):
        q = queue.SimpleQueue()
        bridge = Bridge(q.put)
        errors = []

        def pump():
            while True:
                fn = q.get(timeout=2)
                if fn is None:
                    return
                fn()

        t = threading.Thread(target=pump, daemon=True)
        t.start()
        try:
            def nested():
                try:
                    bridge.call(lambda: 1)
                except RuntimeError as exc:
                    errors.append(str(exc))

            bridge.call(nested)
        finally:
            q.put(None)
            t.join(timeout=2)
        self.assertEqual(len(errors), 1)
        self.assertIn("re-entrantly", errors[0])

    def test_close_aborts_waiting_callers_immediately(self):
        bridge = Bridge(lambda _fn: None)
        started = time.monotonic()
        threading.Timer(0.05, bridge.close).start()
        with self.assertRaises(Busy):
            bridge.call(lambda: 1, timeout=5.0)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_cancelled_event_skips_late_execution_after_timeout(self):
        q = queue.SimpleQueue()
        bridge = Bridge(q.put)
        ran = []
        cancelled = threading.Event()
        with self.assertRaises(Busy):
            bridge.call(lambda: ran.append("ran"), timeout=0.02, cancelled=cancelled)
        self.assertTrue(cancelled.is_set())
        q.get_nowait()()
        self.assertEqual(ran, [])

    def test_close_before_queued_run_executes_raises_busy_instead_of_returning_none(self):
        q = queue.SimpleQueue()
        bridge = Bridge(q.put)
        done = threading.Event()
        errors = []

        def worker():
            try:
                bridge.call(lambda: 42, timeout=5.0)
            except BaseException as exc:
                errors.append(exc)
            finally:
                done.set()

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        fn = q.get(timeout=2.0)
        bridge.close()
        fn()  # Drained after close(): sets done[0]=True without populating box["value"].
        self.assertTrue(done.wait(2.0))
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], Busy)
        self.assertIn("closing", str(errors[0]))


# ------------------------------------------------------------------------------ API


class TestTheLiveStrip(unittest.TestCase):
    def test_state_reads_the_session_through_the_bridge(self):
        h = Pumped(self)
        status, state = h.call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["mode"], "dictate")
        self.assertEqual(state["mic"]["name"], "Yeti Nano")
        self.assertEqual(state["cli"], "claude")
        self.assertIsNone(state["navigate"])

    def test_state_is_the_full_snapshot_shared_by_home_pill_and_flow_app(self):
        h = Pumped(self)
        h.home.surface = SimpleNamespace(
            pill_wanted=True, _hidden=False, pinned=7,
            pinned_name="Terminal", paste_target=7,
        )
        h.session.failures = [{"code": "permission_off"}]
        status, state = h.call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertLessEqual(
            {"health", "mode", "mic", "model", "agent", "pill", "draft", "failures"},
            set(state),
        )
        self.assertEqual(state["health"], "needs_you")
        self.assertEqual(state["mic"], {"name": "Yeti Nano", "level": 0.24})
        self.assertEqual(state["model"]["state"], "ready")
        self.assertEqual(state["agent"], {"name": "claude", "state": "ready"})
        self.assertEqual(state["pill"],
                         {"shown": True, "pinned": True, "target": "Terminal"})
        self.assertEqual(state["draft"], "")
        self.assertEqual(state["failures"], [{
            "code": "permission_off",
            "sentence": "A macOS permission is off. Your next hold cannot finish.",
            "level": 3,
            "fix": {"label": "Open privacy settings", "action": "open_permissions"},
        }])

    def test_a_missing_agent_is_degraded_not_a_standing_health_failure(self):
        h = Pumped(self)
        h.session.provider = ""
        h.session.failures = [{"code": "cli_missing", "agent_used": True}]
        state = h.call("GET", "/api/state")[1]
        self.assertEqual(state["health"], "listening")
        self.assertEqual(state["agent"]["state"], "missing")
        self.assertEqual(state["failures"][0]["level"], 2)

    def test_a_stopped_core_is_named_stopped_in_the_snapshot(self):
        h = Pumped(self)
        h.session.failures = [{"code": "core_crashed"}]
        state = h.call("GET", "/api/state")[1]
        self.assertEqual(state["health"], "stopped")

    def test_a_banner_fix_invokes_the_surfaces_own_action(self):
        h = Pumped(self)
        h.home.surface = mock.Mock()
        status, answer = h.call("POST", "/api/failure/fix",
                                {"action": "choose_microphone"})
        self.assertEqual((status, answer), (200, {"ok": True}))
        h.home.surface._open_home.assert_called_once_with("settings")

    def test_restart_dictation_uses_the_surface_when_no_mac_link_is_present(self):
        h = Pumped(self)
        h.home.surface = mock.Mock()
        with mock.patch.object(mac_app, "current", None):
            status, answer = h.call("POST", "/api/failure/fix",
                                    {"action": "restart_dictation"})
        self.assertEqual((status, answer), (200, {"ok": True}))
        h.home.surface._restart_dictation.assert_called_once_with()

    def test_a_page_to_move_to_is_handed_over_once(self):
        h = Pumped(self)
        h.home._navigate = "models"
        self.assertEqual(h.call("GET", "/api/state")[1]["navigate"], "models")
        self.assertIsNone(h.call("GET", "/api/state")[1]["navigate"])

    def test_an_unknown_route_is_404(self):
        h = Pumped(self)
        self.assertEqual(h.call("GET", "/api/nope")[0], 404)


class TestTheRedesignedRail(unittest.TestCase):
    def test_the_order_is_decided_and_each_destination_uses_its_page_payload(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        nav = js[js.index("const NAV = ["):js.index("function renderNav")]
        labels = ['label: "Home"', 'label: "History"', 'label: "Notes"',
                  'label: "Dictionary"', 'label: "Writing styles"', 'label: "Ask"',
                  'label: "Settings"']
        self.assertEqual([nav.index(label) for label in labels], sorted(nav.index(label) for label in labels))
        for page in ("home", "history", "notes", "dictate", "refine", "ask", "settings"):
            self.assertIn(page, PAGES)
        self.assertIn('notes: "ask"', js)
        self.assertIn('dictate: "dictate"', js)
        self.assertIn('refine: "refine"', js)


class TestTodayAndHistorySurface(unittest.TestCase):
    def test_history_skeleton_waits_300ms_and_long_rows_clamp_to_three_lines(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        css = (STATIC / "app.css").read_text(encoding="utf-8")
        self.assertIn("setTimeout", js)
        self.assertIn("300", js[js.index("async function show"):js.index("// How to find the focused control")])
        self.assertIn("historySkeleton", js)
        self.assertIn("-webkit-line-clamp: 3", css)
        self.assertIn("No results for", js)

    def test_always_write_it_as_has_an_in_page_confirmation(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("Always write it as…", js)
        self.assertIn("correctionConfirm", js)
        self.assertIn("correction-yes", js)
        self.assertIn("confirmed: true", js)


class TestHomeFailureBanners(unittest.TestCase):
    def test_every_level_three_failure_has_a_banner_with_its_one_primary_fix(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("function failureBanners", js)
        self.assertIn('f.level >= 3', js)
        self.assertIn('data-act="failure-fix"', js)
        self.assertIn('data-action="${esc(f.fix?.action)}"', js)
        self.assertIn('class="btn sm primary"', js)
        self.assertIn('class="failure-banners"', js)

    def test_a_crash_also_offers_the_decided_report_action(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('f.code === "core_crashed"', js)
        self.assertIn('data-action="report_crash"', js)
        self.assertIn("Report the crash…", js)

    def test_health_is_in_words_and_busy_polling_stays_at_250_ms(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        for word in ("Ready", "Listening", "Working", "Needs you", "Stopped"):
            self.assertIn(f'"{word}"', js)
        self.assertIn('live?.health === "listening" || live?.health === "working"', js)
        self.assertNotIn("EventSource", js)
        self.assertNotIn("WebSocket", js)


class TestTheHomePage(unittest.TestCase):
    def test_read_aloud_follows_the_session_and_speaker(self):
        h = Pumped(self)
        h.session.speaker = mock.Mock()
        for muted, expected in [(True, "off"), (False, "on")]:
            h.session.muted = muted
            self.assertEqual(h.call("GET", "/api/home")[1]["read_aloud"], expected)
        h.session.speaker = None
        self.assertEqual(h.call("GET", "/api/home")[1]["read_aloud"], "unavailable")

    def test_it_lists_setup_steps_and_this_sessions_words(self):
        h = Pumped(self)
        status, page = h.call("GET", "/api/home")
        self.assertEqual(status, 200)
        self.assertEqual([s["id"] for s in page["setup"]],
                         ["mic", "permissions", "agent", "model", "workspace", "history"])
        self.assertEqual({r["side"] for r in page["recent"]}, {"dictate", "ask"})

    def test_the_counts_come_from_this_sessions_files_and_not_the_home_folder(self):
        # The demo and the suite run over a profile in a temporary folder; reading the
        # stats from the defaults instead put the real ~/.flow's lifetime total on a
        # page about a pretend session.
        h = Pumped(self)
        with mock.patch.object(stats, "read", wraps=stats.read) as read:
            h.call("GET", "/api/home")
        _args, kwargs = read.call_args
        self.assertEqual(Path(kwargs["profile"]), h.profile.path)
        self.assertEqual(Path(kwargs["trace"]), h.folder / "diag.jsonl")

    def test_all_saved_minutes_uses_lifetime_counts_only_when_counted(self):
        h = Pumped(self)
        reading = stats.Reading(
            today=stats.Today(words=1174, ms=660_000, since=time.time()),
            life=stats.Lifetime(words=9908, ms=5_400_000, counted=True),
        )
        with mock.patch.object(stats, "read", return_value=reading):
            code, page = h.call("GET", "/api/home")
        self.assertEqual(code, 200)
        self.assertEqual(page["stats"]["saved_minutes"], 18)
        self.assertEqual(page["stats"]["all_saved_minutes"], 158)

        uncounted = stats.Reading(
            today=stats.Today(words=100, ms=60_000, since=time.time()),
            life=stats.Lifetime(words=9908, ms=5_400_000, counted=False),
        )
        with mock.patch.object(stats, "read", return_value=uncounted):
            code, page = h.call("GET", "/api/home")
        self.assertEqual(code, 200)
        self.assertIsNone(page["stats"]["all_words"])
        self.assertIsNone(page["stats"]["all_saved_minutes"])

    def test_today_uses_kept_rows_and_counts_egress_without_previewing_content(self):
        h = Pumped(self)
        h.profile.history = "keep"
        now = time.time()
        h.session.history.add("refined", "secret refined words", at=now, cli="claude",
                              heard="private heard words", style="Prompt")
        h.session.history.add("asked", "private question", at=now + 1, cli="claude")
        h.session.history.add("dictated", "local only", at=now + 2, how="pasted")
        h.session.history.flush()
        code, page = h.call("GET", "/api/home")
        self.assertEqual(code, 200)
        self.assertEqual([row["text"] for row in page["recent"][:3]],
                         ["local only", "private question", "secret refined words"])
        self.assertEqual(page["recent"][0]["outcome"], "dictated")
        self.assertEqual(page["receipt"]["texts"], 2)
        self.assertEqual(page["receipt"]["audio"], 0)
        self.assertNotIn("private", str(page["receipt"]))
        code, detail = h.call("POST", "/api/home/receipt")
        self.assertEqual(code, 200)
        self.assertEqual([item["text"] for item in detail["items"]],
                         ["private question", "private heard words"])
        self.assertEqual({item["agent"] for item in detail["items"]}, {"Claude Code"})

    def test_live_voice_audio_is_separate_from_text_egress_and_agents_are_named(self):
        h = Pumped(self)
        h.profile.history = "keep"
        h.session.history.add("asked", "a live question", via="live", cli="codex")
        h.session.history.add("refined", "a result", heard="a spoken prompt", cli="claude")
        h.session.history.flush()
        page = h.call("GET", "/api/home")[1]
        self.assertEqual((page["receipt"]["audio"], page["receipt"]["texts"]), (1, 1))
        self.assertIn("OpenAI", page["receipt"]["sentence"])
        self.assertEqual(page["receipt"]["agents"], [{"name": "Claude Code", "texts": 1}])
        detail = h.call("POST", "/api/home/receipt")[1]
        self.assertEqual({item["kind"] for item in detail["items"]}, {"audio", "refine"})

    def test_today_reads_accuracy_and_its_previous_measurement(self):
        h = Pumped(self)
        h.profile.history = "keep"
        (h.folder / "accuracy.json").write_text(json.dumps([
            {"at": time.time() - 86400, "errors_per_hundred": 9.0},
            {"at": time.time(), "errors_per_hundred": 6.1},
        ]), encoding="utf-8")
        page = h.call("GET", "/api/home")[1]
        self.assertEqual(page["accuracy"]["percent"], 94)
        self.assertEqual(page["accuracy"]["previous_percent"], 91)
        self.assertEqual(page["accuracy"]["trend"], "up")
        self.assertEqual(page["accuracy"]["errors_per_hundred"], 6.1)

    def test_day_one_includes_setup_and_model_download_without_marking_dictation_broken(self):
        h = Pumped(self)
        h.session._recent = []
        h.session.asr.loaded = False
        h.session.asr.loading = True
        h.session.provider = ""
        page = h.call("GET", "/api/home")[1]
        self.assertTrue(page["day_one"])
        self.assertEqual(page["model"]["state"], "loading")
        self.assertFalse(page["agent_available"])
        self.assertEqual(page["health"], "listening")
        self.assertLessEqual(len(page["tips"]), 1)
        self.assertTrue(page["setup"])

    def test_memory_rows_open_what_flow_heard_and_recover_without_history_consent(self):
        h = Pumped(self)
        page = h.call("GET", "/api/home")[1]
        row = page["recent"][0]
        self.assertEqual(row["id"], "memory-0")
        code, detail = h.call("POST", "/api/history/heard", {"id": row["id"]})
        self.assertEqual(code, 200)
        self.assertEqual(detail["heard"], row["text"])
        h.home.surface = mock.Mock()
        code, _answer = h.call("POST", "/api/history/recover", {"id": row["id"]})
        self.assertEqual(code, 200)
        h.home.surface._paste_last.assert_called_once_with(text=row["text"])
        code, _answer = h.call("POST", "/api/history/fix", {
            "id": row["id"], "wrong": "PILL_HOLD_SEC", "right": "HOLD_TIME"})
        self.assertEqual(code, 200)
        changed = h.call("GET", "/api/home")[1]["recent"][0]
        self.assertIn("HOLD_TIME", changed["text"])
        self.assertEqual(h.call("POST", "/api/history/delete", {"id": row["id"]})[0], 200)
        self.assertNotIn("HOLD_TIME", h.call("GET", "/api/home")[1]["recent"][0]["text"])
        self.assertEqual(h.session.history.entries(), [])

    def test_today_names_the_stopped_snapshot_without_hiding_recent_words(self):
        h = Pumped(self)
        h.session.failures = [{"code": "core_crashed"}]
        page = h.call("GET", "/api/home")[1]
        self.assertEqual(page["running"], False)
        self.assertEqual(page["health"], "stopped")
        self.assertTrue(page["recent"])

    def test_a_workspace_marks_its_step_done(self):
        h = Pumped(self)
        h.session.workspace = str(h.folder)
        step = {s["id"]: s for s in h.call("GET", "/api/home")[1]["setup"]}["workspace"]
        self.assertTrue(step["done"])
        self.assertEqual(step["detail"], str(h.folder))


class TestTheModelsPage(unittest.TestCase):
    def test_an_unknown_model_is_refused(self):
        h = Pumped(self)
        status, _ = h.call("POST", "/api/models/download", {"name": "unknown"})
        self.assertEqual(status, 400)

    def test_the_agent_settings_apply(self):
        h = Pumped(self)
        with mock.patch.object(api_mod, "available", return_value=[]):
            h.call("POST", "/api/agent", {"effort": "high", "model": "gpt-5",
                                               "timeout": 45})
        self.assertEqual(h.session.cli_effort, "high")
        self.assertEqual(h.session.cli_model, "gpt-5")
        self.assertEqual(h.session.cli_timeout, 45)

    def test_a_cli_that_is_not_installed_cannot_be_pinned(self):
        h = Pumped(self)
        with mock.patch.object(api_mod, "available", return_value=[]):
            status, body = h.call("POST", "/api/agent", {"cli": "codex"})
        self.assertEqual(status, 400)
        self.assertIn("not installed", body["error"])

    def test_the_reply_voice_and_mute(self):
        h = Pumped(self)
        h.call("POST", "/api/replies", {"voice": "Microsoft Zira Desktop", "muted": True})
        self.assertEqual(h.session.speaker.voice, "Microsoft Zira Desktop")
        self.assertTrue(h.session.muted)
        status, body = h.call("POST", "/api/replies", {"voice": "Nobody"})
        self.assertEqual(status, 400)


class TestTheSettingsPage(unittest.TestCase):
    def test_the_page_reads(self):
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices",
                               return_value=[{"index": 1, "name": "Yeti Nano", "default": True}]):
            status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(page["mic"]["devices"][0]["name"], "Yeti Nano")
        self.assertEqual(page["send"]["word"], "boom")
        self.assertFalse(page["shortcuts"]["available"])

    def test_the_page_offers_one_pill_and_nothing_of_the_classic_one(self):
        # "Compact only" (decisions.md 2026-11-23, "One surface"). The page carried a
        # Design row and the Classic panel's width and place; with one pill there is
        # nothing to switch and nothing of the other to size.
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices", return_value=[]):
            _status, page = h.call("GET", "/api/settings")
        self.assertNotIn("design", page)
        self.assertNotIn("classic", page)
        self.assertIn("flows", page, "the panel-flow switch is the compact pill's own")
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        for gone in ("settings/design", "settings/classic", "d.design", "d.classic",
                     "Classic panel"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, js)

    def test_the_home_theme_changes_now_and_survives_in_the_profile(self):
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices", return_value=[]):
            _status, page = h.call("GET", "/api/settings")
            self.assertEqual(page["theme"], "light")
            for choice in ("dark", "system", "light"):
                with self.subTest(choice=choice):
                    status, page = h.call("POST", "/api/settings/theme", {"theme": choice})
                    self.assertEqual(status, 200)
                    self.assertEqual(page["theme"], choice)
                    self.assertEqual(h.profile.theme, choice)
                    self.assertEqual(Profile(h.profile.path).theme, choice)
            status, body = h.call("POST", "/api/settings/theme", {"theme": "blue"})
        self.assertEqual(status, 400)
        self.assertIn("light, dark or system", body["error"])
        self.assertEqual(h.profile.theme, "light")

    def test_the_microphone_is_chosen_by_name(self):
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices", return_value=[]):
            h.call("POST", "/api/settings/mic", {"name": "Headset"})
        self.assertEqual(h.session.mic.device_name, "Headset")
        self.assertEqual(h.profile.mic_device, "Headset")

    def test_only_a_tested_send_word_can_be_chosen(self):
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, _ = h.call("POST", "/api/settings/send", {"word": "tango"})
            self.assertEqual(status, 200)
            self.assertEqual((h.profile.send_word, h.profile.send_enter_word),
                             ("tango", "go tango"))
            status, body = h.call("POST", "/api/settings/send", {"word": "hello"})
        self.assertEqual(status, 400)
        self.assertIn("listed words", body["error"])

    def test_a_workspace_must_be_a_folder(self):
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, _ = h.call("POST", "/api/settings/workspace/add", {"path": str(h.folder)})
            self.assertEqual(status, 200)
            self.assertEqual(h.session.workspace, str(h.folder))
            status, body = h.call("POST", "/api/settings/workspace/add",
                                  {"path": str(h.folder / "not-there")})
        self.assertEqual(status, 400)
        self.assertIn("not a folder", body["error"])

    def test_a_refused_switch_is_an_error_and_not_a_change(self):
        # An answer still in flight refuses the switch (`Session.set_workspace`), and
        # the page must not say "Workspace changed" about a project the next question
        # will not be grounded in.
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices", return_value=[]), \
                mock.patch.object(h.session, "set_workspace", return_value=False):
            for route in ("/api/settings/workspace", "/api/settings/workspace/add"):
                with self.subTest(route=route):
                    status, body = h.call("POST", route, {"path": str(h.folder)})
                    self.assertEqual(status, 400)
                    self.assertIn("did not change", body["error"])

    def test_the_folder_it_is_already_in_is_not_a_refusal(self):
        h = Pumped(self)
        h.session.workspace = str(h.folder)
        with mock.patch.object(audio, "input_devices", return_value=[]), \
                mock.patch.object(h.session, "set_workspace", return_value=False):
            status, _body = h.call("POST", "/api/settings/workspace", {"path": str(h.folder)})
        self.assertEqual(status, 200)

    def test_a_forgotten_workspace_leaves_the_list(self):
        h = Pumped(self)
        h.profile.workspaces = [str(h.folder), "C:\\elsewhere"]
        with mock.patch.object(audio, "input_devices", return_value=[]):
            h.call("POST", "/api/settings/workspace/forget", {"path": str(h.folder)})
        self.assertEqual(h.profile.workspaces, ["C:\\elsewhere"])
        self.assertEqual(Profile(h.profile.path).workspaces, ["C:\\elsewhere"])

    def test_the_warm_start_and_the_per_app_instruction_are_saved(self):
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices", return_value=[]):
            h.call("POST", "/api/settings/warm", {"on": False})
            h.call("POST", "/api/settings/apps", {"exe": "Slack.exe",
                                                   "instruction": "keep it to one line"})
        saved = Profile(h.profile.path)
        self.assertFalse(saved.warm)
        self.assertEqual(saved.apps, {"slack.exe": "keep it to one line"})

    def test_a_program_is_named_by_its_file(self):
        h = Pumped(self)
        status, _ = h.call("POST", "/api/settings/apps", {"exe": "C:\\x\\slack.exe",
                                                           "instruction": "x"})
        self.assertEqual(status, 400)

    @unittest.skipUnless(sys.platform == "win32", "the shortcut parser is Windows-only")
    def test_a_shortcut_is_checked_before_it_is_saved(self):
        h = Pumped(self)
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, body = h.call("POST", "/api/settings/hotkey",
                                  {"action": "toggle", "shortcut": "space"})
            self.assertEqual(status, 400)
            self.assertIn("space", body["error"])
            status, _ = h.call("POST", "/api/settings/hotkey",
                               {"action": "toggle", "shortcut": "ctrl+alt+j"})
        self.assertEqual(status, 200)
        self.assertEqual(Profile(h.profile.path).hotkeys, {"toggle": "ctrl+alt+j"})

    def test_there_is_no_route_that_switches_the_pill(self):
        # The route went with the row. A page from an older tab that still posts to it
        # is answered as any unknown address is, and the pill on screen is not touched.
        h = Pumped(self)
        surface = mock.Mock()
        h.home.surface = surface
        for route, body in (("/api/settings/design", {"name": "current"}),
                            ("/api/settings/classic", {"place": "corner"})):
            with self.subTest(route=route):
                status, _body = h.call("POST", route, body)
                self.assertEqual(status, 404)
        surface.after.assert_not_called()
        surface.switch_design.assert_not_called()

    def test_only_flows_own_folders_can_be_opened(self):
        h = Pumped(self)
        with mock.patch.object(api_mod, "reveal") as reveal:
            status, _ = h.call("POST", "/api/open", {"what": "settings"})
            self.assertEqual(status, 200)
            reveal.assert_called_once_with(h.profile.path.parent)
            status, _ = h.call("POST", "/api/open", {"what": "C:\\Windows"})
        self.assertEqual(status, 400)

    def test_no_profile_means_nothing_can_be_saved_and_it_says_so(self):
        h = Pumped(self)
        h.home.profile = None
        status, body = h.call("POST", "/api/settings/warm", {"on": False})
        self.assertEqual(status, 400)
        self.assertIn("--no-profile", body["error"])


# ------------------------------------------------------------------------------ Home


class TestOpeningTheWindow(unittest.TestCase):
    def test_the_first_open_starts_the_server_and_launches_a_window(self):
        h = Pumped(self)
        with mock.patch.object(window_mod, "launch", return_value=window_mod.ISOLATED) as launch:
            self.assertEqual(h.home.open("models"), "")
        url = launch.call_args.args[0]
        server = h.home.server()
        self.assertTrue(url.startswith(server.origin + "/#code="))
        self.assertNotIn(server.token, url)
        self.assertTrue(url.endswith("&page=models"))
        app_url = launch.call_args.kwargs["app_url"]
        self.assertEqual(app_url, url.replace("/#", f"/?{server.window_query}#", 1))
        with urllib.request.urlopen(app_url) as response:
            self.assertIn(f"<title>{server.window_title}</title>".encode(), response.read())
        with urllib.request.urlopen(url) as response:
            self.assertIn(b"<title>Flow</title>", response.read())

        # Extracted bootstrap code exchanges once at POST /api/auth and fails replay with 401.
        from urllib.parse import parse_qs, urlsplit
        code = parse_qs(urlsplit(url).fragment)["code"][0]
        for expected_status in (200, 401):
            req = urllib.request.Request(
                server.origin + "/api/auth",
                data=json.dumps({"code": code}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            if expected_status == 200:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(json.loads(resp.read()), {"token": server.token})
            else:
                with self.assertRaises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(err.exception.code, 401)

    def test_an_open_window_is_brought_forward_even_when_polling_paused(self):
        h = Pumped(self)
        server = h.home.server()
        self.assertFalse(server.connected())
        with mock.patch.object(window_mod, "launch", return_value=window_mod.ISOLATED):
            h.home.open()
        with mock.patch.object(window_mod, "focus", return_value=True) as focus, \
                mock.patch.object(window_mod, "launch") as launch:
            self.assertEqual(h.home.open("settings"), "")
        focus.assert_called_once_with(server.window_title)
        launch.assert_not_called()
        self.assertEqual(h.home.take_navigate(), "settings")

    def test_a_window_that_cannot_open_says_where_home_is(self):
        h = Pumped(self)
        with mock.patch.object(window_mod, "launch", return_value=False):
            why = h.home.open()
        self.assertIn(h.home.server().origin, why)

    def test_an_unknown_page_opens_home(self):
        h = Pumped(self)
        url = h.home.url("nowhere")
        self.assertTrue(url.endswith("&page=home"))
        self.assertIn("#code=", url)
        self.assertNotIn(h.home.server().token, url)

    def test_native_microphone_route_reaches_the_picker_in_new_and_open_windows(self):
        h = Pumped(self)
        with mock.patch.object(window_mod, "launch", return_value=window_mod.ISOLATED) as launch:
            self.assertEqual(h.home.open("settings/microphone"), "")
        self.assertTrue(launch.call_args.args[0].endswith("&page=settings&section=microphone"))
        with mock.patch.object(window_mod, "focus", return_value=True):
            self.assertEqual(h.home.open("settings/microphone"), "")
        self.assertEqual(h.home.take_navigate(), "settings/microphone")

    def test_settings_navigation_carries_the_agent_section_for_new_and_open_windows(self):
        h = Pumped(self)
        with mock.patch.object(window_mod, "launch", return_value=window_mod.ISOLATED) as launch:
            self.assertEqual(h.home.open("settings", section="agent"), "")
        self.assertTrue(launch.call_args.args[0].endswith("&page=settings&section=agent"))
        with mock.patch.object(window_mod, "focus", return_value=True):
            self.assertEqual(h.home.open("settings", section="agent"), "")
        self.assertEqual(h.home.take_navigate(), "settings/agent")


class TestTheWindowIsEdgeInAppMode(unittest.TestCase):
    def test_its_flags(self):
        args = window_mod.edge_args("msedge.exe", "http://127.0.0.1:1/#token=t&page=home")
        self.assertEqual(args[0], "msedge.exe")
        self.assertIn("--app=http://127.0.0.1:1/#token=t&page=home", args)
        self.assertIn(f"--user-data-dir={window_mod.PROFILE_DIR}", args)
        self.assertIn("--no-first-run", args)

    def test_it_keeps_a_profile_apart_from_the_persons_browsing(self):
        self.assertEqual(window_mod.PROFILE_DIR, Path.home() / ".flow" / "home")

    def test_no_chromium_at_all_opens_the_browser_and_says_so(self):
        with mock.patch.object(window_mod, "find_edge", return_value=None), \
                mock.patch.object(window_mod, "_other_candidates", return_value=[]), \
                mock.patch.object(window_mod.subprocess, "Popen") as popen, \
                mock.patch.object(window_mod.webbrowser, "open", return_value=True) as open_:
            self.assertEqual(window_mod.launch("http://127.0.0.1:1/"), window_mod.SHARED)
        open_.assert_called_once_with("http://127.0.0.1:1/")
        popen.assert_not_called()

    def test_no_edge_but_chrome_gets_the_same_isolated_window(self):
        # The token rides in the fragment, and an everyday browser's extensions can read
        # it; Chrome takes the same profile-of-its-own flags Edge does (2026-11-08).
        with tempfile.TemporaryDirectory() as tmp:
            chrome = Path(tmp) / "chrome.exe"
            chrome.write_bytes(b"")
            with mock.patch.object(window_mod, "find_edge", return_value=None), \
                    mock.patch.object(window_mod, "_other_candidates",
                                      return_value=[("chrome", str(chrome))]), \
                    mock.patch.object(window_mod, "PROFILE_DIR", Path(tmp) / "home"), \
                    mock.patch.object(window_mod.subprocess, "Popen") as popen, \
                    mock.patch.object(window_mod.webbrowser, "open") as open_:
                self.assertEqual(window_mod.launch("http://127.0.0.1:1/#code=c"),
                                 window_mod.ISOLATED)
            open_.assert_not_called()
            args = popen.call_args.args[0]
            self.assertEqual(args[0], str(chrome))
            self.assertIn("--disable-extensions", args)
            self.assertIn(f"--user-data-dir={Path(tmp) / 'home-chrome'}", args)
            bootstrap = Path(tmp) / "home-chrome" / "launch.html"
            self.assertIn(f"--app={bootstrap.as_uri()}", args)
            self.assertFalse(any("code=c" in arg for arg in args))
            self.assertTrue(bootstrap.is_file())
            self.assertIn("http://127.0.0.1:1/#code=c", bootstrap.read_text(encoding="utf-8"))
            if sys.platform != "win32":
                self.assertEqual(bootstrap.stat().st_mode & 0o777, 0o600)

    def test_fallback_console_output_never_prints_bearer_token(self):
        import io
        from contextlib import redirect_stdout

        h = Pumped(self)
        buf = io.StringIO()
        with mock.patch.object(window_mod, "launch", return_value=""), \
                redirect_stdout(buf):
            why = h.home.open("models")
        self.assertIn(h.home.server().origin, why)
        self.assertNotIn(h.home.server().token, buf.getvalue())

    def test_slow_window_launch_does_not_block_open(self):
        h = Pumped(self)
        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow_launch(_url, **_kw):
            gate.wait(2.0)
            return window_mod.ISOLATED

        started = time.monotonic()
        with mock.patch.object(window_mod, "launch", side_effect=slow_launch):
            why = h.home.open()
        elapsed = time.monotonic() - started
        self.assertEqual(why, "")
        self.assertLess(elapsed, 1.0)

    def test_the_default_browser_fallback_is_said_on_the_pill(self):
        h = Pumped(self)
        with mock.patch.object(window_mod, "launch", return_value=window_mod.SHARED) as launch:
            self.assertEqual(h.home.open(), window_mod.SHARED_NOTICE)
        url = launch.call_args.args[0]
        self.assertIn("#code=", url)
        self.assertNotIn(h.home.server().token, url)

    def test_timed_out_replies_preview_does_not_speak_when_queue_drains_late(self):
        from flow.home import api as home_api

        h = Pumped(self)
        h._stop.set()
        h._thread.join(timeout=2.0)
        speaker = mock.Mock()
        h.session.speaker = speaker
        with mock.patch.object(home_api, "CALL_TIMEOUT_SEC", 0.02):
            status, body = h.call("POST", "/api/replies/preview", {})
        self.assertEqual(status, 503)
        self.assertIn("did not answer in time", body["error"])
        h.session.run_posted()
        speaker.say.assert_not_called()


class TestTheWindowClosesWithFlow(unittest.TestCase):
    """Owner, 2026-11-24: "Flow close but Open flow window remains open"."""

    @unittest.skipUnless(sys.platform == "win32", "posts a Win32 message")
    def test_only_this_servers_app_windows_are_asked_to_close(self):
        import ctypes

        title = "Flow Home (test-instance)"
        windows = {
            11: title, 22: title, 33: "Flow", 44: "Flow Home (other-instance)",
            55: title + " - Microsoft Edge", 66: title, 77: title,
        }
        user32 = mock.Mock()
        user32.EnumWindows.side_effect = lambda visit, _: [visit(hwnd, 0) for hwnd in windows]
        user32.IsWindowVisible.side_effect = lambda hwnd: hwnd != 66

        def window_class(hwnd, buffer, _size):
            buffer.value = "Other" if hwnd == 77 else "Chrome_WidgetWin_1"

        def window_title(hwnd, buffer, _size):
            buffer.value = windows[hwnd]

        user32.GetClassNameW.side_effect = window_class
        user32.GetWindowTextW.side_effect = window_title
        with mock.patch.object(ctypes.windll, "user32", user32):
            self.assertEqual(window_mod.close_all(title), 2)
        post = user32.PostMessageW
        self.assertEqual([c.args for c in post.call_args_list],
                         [(11, 0x0010, 0, 0), (22, 0x0010, 0, 0)])

    def test_no_window_open_closes_nothing(self):
        with mock.patch.object(window_mod, "_home_windows", return_value=[]):
            self.assertEqual(window_mod.close_all("Flow Home (test-instance)"), 0)

    def test_off_windows_there_is_no_window_to_find(self):
        with mock.patch.object(window_mod.sys, "platform", "darwin"):
            self.assertEqual(window_mod._home_windows("Flow Home (test-instance)"), [])

    def test_home_closes_its_own_window_before_stopping_its_server(self):
        h = Pumped(self)
        other = Pumped(self)
        with mock.patch.object(window_mod, "launch", return_value=window_mod.ISOLATED):
            h.home.open()
            other.home.open()
        server = h.home.server()
        expected = server.window_title
        self.assertNotEqual(expected, other.home.server().window_title)

        def close_window(_title):
            with urllib.request.urlopen(server.origin) as response:
                self.assertEqual(response.status, 200)

        with mock.patch.object(window_mod, "close_all", side_effect=close_window) as close:
            h.home.close()
            close.assert_called_once_with(expected)

    def test_shared_tabs_and_server_only_launches_leave_browser_windows_alone(self):
        h = Pumped(self)
        other = Pumped(self)
        h.home.server()
        with mock.patch.object(window_mod, "launch", return_value=window_mod.SHARED):
            other.home.open()
        with mock.patch.object(window_mod, "close_all") as close:
            h.home.close()
            other.home.close()
        close.assert_not_called()


# ------------------------------------------------------------------------------ session


class TestTheSessionRunsWhatWasPosted(unittest.TestCase):
    def bare(self):
        s = Session.__new__(Session)
        s._posted = queue.SimpleQueue()
        return s

    def test_posted_calls_run_in_order_on_the_next_pump(self):
        s = self.bare()
        ran = []
        s.post(lambda: ran.append(1))
        s.post(lambda: ran.append(2))
        s._run_posted()
        self.assertEqual(ran, [1, 2])

    def test_one_failure_costs_that_call_not_the_frame(self):
        s = self.bare()
        ran = []
        s.post(lambda: 1 / 0)
        s.post(lambda: ran.append("after"))
        with mock.patch("traceback.print_exc"):
            s._run_posted()
        self.assertEqual(ran, ["after"])

    def test_pump_results_drains_them_first(self):
        s = self.bare()
        order = []
        s.post(lambda: order.append("posted"))
        for name in ("_pump_saves", "_pump_decodes", "_pump_drops", "_pump_refine",
                     "_pump_ask", "_pump_linger", "_pump_live"):
            setattr(s, name, lambda n=name: order.append(n))
        s.pump_results()
        self.assertEqual(order[0], "posted")


class TestTheMicrophoneSwitch(unittest.TestCase):
    def session(self):
        s = Session.__new__(Session)
        s._mic_on_loan = ""
        s.mic = mock.Mock(device_name="Yeti Nano")
        s.mic.use.return_value = ""
        s.profile = mock.Mock(calibrated=False)
        s._events = __import__("collections").deque()
        s._noted_device = None
        s.speaker = None
        return s

    def test_it_switches_by_name_and_remembers(self):
        s = self.session()
        with mock.patch.object(Session, "talking", new_callable=mock.PropertyMock,
                               return_value=False):
            self.assertTrue(s.set_microphone("Headset"))
        s.mic.use.assert_called_once_with("Headset")
        self.assertEqual(s.profile.mic_device, "Headset")

    def test_not_while_a_reply_is_playing(self):
        # Switching refreshes PortAudio, which closes the stream the reply plays through.
        s = self.session()
        with mock.patch.object(Session, "talking", new_callable=mock.PropertyMock,
                               return_value=True):
            self.assertFalse(s.set_microphone("Headset"))
        s.mic.use.assert_not_called()

    def test_a_device_that_is_not_there_keeps_the_old_one(self):
        s = self.session()
        s.mic.use.return_value = "Headset is not connected"
        with mock.patch.object(Session, "talking", new_callable=mock.PropertyMock,
                               return_value=False):
            self.assertFalse(s.set_microphone("Headset"))
        self.assertNotEqual(s.profile.mic_device, "Headset")


class TestTheDeviceListShowsEachMicrophoneOnce(unittest.TestCase):
    DEVICES = [
        {"name": "Microsoft Sound Mapper - Input", "max_input_channels": 2, "hostapi": 0},
        {"name": "Yeti Nano (Blue)", "max_input_channels": 2, "hostapi": 0},
        {"name": "Speakers (Realtek)", "max_input_channels": 0, "hostapi": 0},
        {"name": "Yeti Nano (Blue Microphones)", "max_input_channels": 2, "hostapi": 1},
    ]

    def patched(self):
        sd = mock.Mock()
        sd.default.device = [1, 2]
        sd.query_devices.side_effect = lambda i=None: (
            self.DEVICES if i is None else self.DEVICES[i])
        return mock.patch.object(audio, "sd", sd)

    def test_one_host_api_real_inputs_only(self):
        # The Sound Mapper is MME's name for "the default", which the page already
        # offers as its first choice — a second row meaning the same thing is noise.
        with self.patched():
            names = [d["name"] for d in audio.input_devices()]
        self.assertEqual(names, ["Yeti Nano (Blue)"])

    def test_a_name_is_found_exactly_or_by_its_truncation(self):
        with self.patched():
            self.assertEqual(audio.find_input("Yeti Nano (Blue)"), 1)
            self.assertEqual(audio.find_input("Yeti Nano (Blue) Microphone Array"), 1)
            self.assertIsNone(audio.find_input("Headset"))
            self.assertIsNone(audio.find_input(""))


class TestAChosenMicrophoneIsFoundByNameAgain(unittest.TestCase):
    """A choice made by name stays a pin — Flow never records through another
    microphone on its own — but a pin by *index* goes stale when devices come and go,
    so a named one is looked up again before every reopen."""

    def quiet(self):
        return (mock.patch.object(audio.Mic, "refresh"),
                mock.patch.object(audio.Mic, "start"),
                mock.patch.object(audio.Mic, "stop"))

    def test_use_remembers_the_name_and_the_default_forgets_it(self):
        mic = audio.Mic()
        a, b, c = self.quiet()
        with a, b, c, mock.patch.object(audio, "find_input", return_value=3):
            self.assertEqual(mic.use("Headset"), "")
            self.assertEqual((mic.pinned, mic.want), (3, "Headset"))
            self.assertEqual(mic.use(None), "")
        self.assertEqual((mic.pinned, mic.want), (None, None))

    def test_a_name_that_is_not_connected_changes_nothing(self):
        mic = audio.Mic(device=1)
        a, b, c = self.quiet()
        with a, b, c, mock.patch.object(audio, "find_input", return_value=None):
            self.assertIn("not connected", mic.use("Headset"))
        self.assertEqual((mic.pinned, mic.want), (1, None))

    def opening(self):
        """`start` for real, with PortAudio's stream faked: what the open was asked for."""
        return (mock.patch.object(audio.Mic, "refresh"),
                mock.patch.object(audio.Mic, "stop"),
                mock.patch.object(audio, "sd"))

    def test_a_reopen_finds_it_at_its_new_index(self):
        mic = audio.Mic(device=1)
        mic.want = "Yeti Nano (Blue)"
        a, b, c = self.opening()
        with a, b, c as sd, mock.patch.object(audio, "find_input", return_value=4):
            mic.restart()
        self.assertEqual(mic.pinned, 4)
        self.assertEqual(sd.InputStream.call_args.kwargs["device"], 4)

    def test_a_reopen_while_it_is_gone_opens_nothing(self):
        # After a device comes and goes its old index can belong to a different
        # microphone, and opening it would be recording through something nobody
        # chose. Refused instead, so the session's retry asks again until it is back.
        mic = audio.Mic(device=1)
        mic.want = "Yeti Nano (Blue)"
        a, b, c = self.opening()
        with a, b, c as sd, mock.patch.object(audio, "find_input", return_value=None):
            with self.assertRaises(audio.NotConnected) as raised:
                mic.restart()
        sd.InputStream.assert_not_called()
        self.assertIn("Yeti Nano (Blue) is not connected", str(raised.exception))
        self.assertEqual(mic.pinned, 1)

    def test_an_arm_opens_it_by_name_too(self):
        # Arming opens without a restart, and a headset plugged in since the choice
        # renumbers the list just the same.
        mic = audio.Mic(device=1)
        mic.want = "Yeti Nano (Blue)"
        with mock.patch.object(audio, "sd") as sd, \
                mock.patch.object(audio, "find_input", return_value=5):
            mic.start()
        self.assertEqual(sd.InputStream.call_args.kwargs["device"], 5)

    def test_a_default_mic_is_not_looked_up(self):
        mic = audio.Mic(device=None)
        with mock.patch.object(audio, "sd") as sd, \
                mock.patch.object(audio, "find_input") as find:
            mic.start()
        find.assert_not_called()
        self.assertIsNone(sd.InputStream.call_args.kwargs["device"])


class TestProfileKeepsWhatFlagsUsedTo(unittest.TestCase):
    def test_the_new_fields_round_trip(self):
        folder = Path(tempfile.mkdtemp())
        p = Profile(folder / "profile.json")
        p.mic_device = "Yeti Nano"
        p.cli_timeout, p.warm = 45.0, False
        self.assertTrue(p.save())
        q = Profile(folder / "profile.json")
        self.assertEqual((q.mic_device, q.cli_timeout, q.warm), ("Yeti Nano", 45.0, False))
        self.assertEqual(q.faults, [])

    def test_an_older_profile_launches_as_it_always_did(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "profile.json").write_text(json.dumps({"schema": 1}), encoding="utf-8")
        q = Profile(folder / "profile.json")
        self.assertEqual((q.mic_device, q.cli_timeout, q.warm), (None, None, True))

    def test_nonsense_degrades_and_is_named(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "profile.json").write_text(json.dumps(
            {"schema": 1, "cli_timeout": -5}), encoding="utf-8")
        q = Profile(folder / "profile.json")
        self.assertIsNone(q.cli_timeout)
        self.assertIn("cli_timeout", q.faults)


# ------------------------------------------------------------------------------ downloads


class TestDownloadsReportBytesAndStop(unittest.TestCase):
    def test_a_second_start_joins_the_running_download(self):
        d = models_mod.Downloader()
        gate = threading.Event()
        with mock.patch("flow.parakeet.fetch",
                        side_effect=lambda *a, **k: gate.wait(2)):
            first = d.start(models_mod.PARAKEET_V2_INT8)
            second = d.start(models_mod.PARAKEET_V2_INT8, then_use="build")
            self.assertIs(first, second)
            self.assertEqual(second.then_use, "build")
            gate.set()

    def test_sizes_read_the_way_a_download_is_read(self):
        self.assertEqual(models_mod.human(2970 * 1024 * 1024), "2.9 GB")
        self.assertEqual(models_mod.human(464 * 1024 * 1024), "464 MB")

    def test_resume_state_inherited_only_from_paused_download(self):
        d = models_mod.Downloader()
        d._jobs[models_mod.PARAKEET_V2_INT8.name] = models_mod.Download(
            models_mod.PARAKEET_V2_INT8.name, state="failed", done=123,
            resume_state={"stale": True})
        with mock.patch("flow.parakeet.fetch"):
            fresh = d.start(models_mod.PARAKEET_V2_INT8)
        self.assertIsNone(fresh.resume_state)
        self.assertEqual(fresh.done, 0)

    def test_model_engine_cancel_cancels_pending_download_activation(self):
        h = Pumped(self)
        job = models_mod.Download(models_mod.PARAKEET_INT8.name, state="running", then_use="engine")
        h.home.models.downloads._jobs[models_mod.PARAKEET_INT8.name] = job
        status, _ = h.call("POST", "/api/models/engine/cancel", {})
        self.assertEqual(status, 200)
        self.assertEqual(job.then_use, "")


class TestEdgeCatalogueIsAskedOnlyWhenSomeoneLooks(unittest.TestCase):
    """The voice list asks for Edge's catalogue once, and only with an empty cache."""

    def setUp(self) -> None:
        from flow.home.api import Api
        self.Api = Api
        Api._edge_asked = False
        self.addCleanup(setattr, Api, "_edge_asked", False)

    def test_an_empty_cache_is_filled_once(self):
        class Now:  # runs the background fetch in place, so the test can see it
            def __init__(self, target, **_):
                self.target = target

            def start(self):
                self.target()

        with mock.patch("flow.home.api.threading.Thread", Now), \
                mock.patch("flow.edge.available", return_value=True), \
                mock.patch("flow.edge.voices", return_value=[]), \
                mock.patch("flow.speak.voices_changed") as changed:
            self.Api._edge_catalogue_once(mock.Mock())
            self.Api._edge_catalogue_once(mock.Mock())
        changed.assert_called_once_with("edge")

    def test_a_cached_catalogue_is_not_asked_again(self):
        with mock.patch("flow.edge.available", return_value=True), \
                mock.patch("flow.edge.voices", return_value=["cached"]), \
                mock.patch("flow.speak.voices_changed") as changed:
            self.Api._edge_catalogue_once(mock.Mock())
        changed.assert_not_called()

class TestWhatRefineWritesIsASetting(unittest.TestCase):
    """Flow Home's "What Refine writes" card: a default, a name, and a kind per
    program - the three things a window's name cannot tell Flow (flow/kinds.py)."""

    def page(self, h):
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        return page

    def post(self, h, path, body):
        with mock.patch.object(audio, "input_devices", return_value=[]):
            return h.call("POST", path, body)

    def app_styles(self, profile):
        return profile.dictate_apps if sys.platform == "darwin" else profile.kinds

    def test_fresh_profile_uses_platform_default_and_no_signature(self):
        # decisions.md 2026-11-24: the user chooses and Flow does not guess.
        page = self.page(Pumped(self))
        default = "clean" if sys.platform == "darwin" else "prompt"
        self.assertEqual(page["writing"]["default"], default)
        self.assertEqual(page["writing"]["selected"], default)
        self.assertEqual(page["writing"]["name"], "")
        self.assertEqual([k["key"] for k in page["writing"]["kinds"]],
                         (["clean", "verbatim"] if sys.platform == "darwin" else []) +
                         ["prompt", "email", "message", "bullets", "tidy"])

    def test_the_default_is_saved(self):
        h = Pumped(self)
        status, page = self.post(h, "/api/settings/writing", {"default": "prompt"})
        self.assertEqual(status, 200)
        self.assertEqual(page["writing"]["default"], "prompt")
        self.assertEqual(Profile(h.profile.path).refine_kind, "prompt")

    def test_a_default_that_is_not_a_kind_is_refused(self):
        h = Pumped(self)
        status, _ = self.post(h, "/api/settings/writing", {"default": "memo"})
        self.assertEqual(status, 400)
        self.assertEqual(h.profile.refine_kind, "prompt")

    def test_the_name_is_saved_with_its_spaces_tidied(self):
        h = Pumped(self)
        self.post(h, "/api/settings/writing", {"name": "  Samar   Tomar "})
        self.assertEqual(Profile(h.profile.path).name, "Samar Tomar")

    def test_the_name_can_be_cleared(self):
        h = Pumped(self)
        self.post(h, "/api/settings/writing", {"name": "Samar"})
        self.post(h, "/api/settings/writing", {"name": ""})
        self.assertEqual(Profile(h.profile.path).name, "")

    def test_a_paragraph_is_not_a_name(self):
        h = Pumped(self)
        status, _ = self.post(h, "/api/settings/writing", {"name": "x" * 200})
        self.assertEqual(status, 400)

    def test_changing_one_leaves_the_other(self):
        h = Pumped(self)
        self.post(h, "/api/settings/writing", {"name": "Samar"})
        self.post(h, "/api/settings/writing", {"default": "tidy"})
        saved = Profile(h.profile.path)
        self.assertEqual((saved.name, saved.dictate_default if sys.platform == "darwin" else saved.refine_kind), ("Samar", "tidy"))

    def test_a_program_can_be_given_a_kind(self):
        h = Pumped(self)
        status, page = self.post(h, "/api/settings/apps",
                                 {"exe": "Notepad.exe", "kind": "email"})
        self.assertEqual(status, 200)
        self.assertEqual(self.app_styles(Profile(h.profile.path)), {"notepad.exe": "email"})
        self.assertEqual(page["apps"], [{"exe": "notepad.exe", "instruction": "",
                                         "kind": "email", "is_browser": False}])

    def test_match_site_is_accepted_only_for_browsers_and_mac_syncs_kinds(self):
        h = Pumped(self)
        bad, _ = self.post(h, "/api/settings/apps", {"exe": "notepad.exe", "kind": "site"})
        self.assertEqual(bad, 400)
        ok, page = self.post(h, "/api/settings/apps", {"exe": "chrome.exe", "kind": "site"})
        self.assertEqual(ok, 200)
        self.assertEqual(page["apps"][0]["kind"], "site")
        self.assertTrue(page["apps"][0]["is_browser"])
        if sys.platform == "darwin":
            self.post(h, "/api/settings/writing", {"default": "email"})
            saved = Profile(h.profile.path)
            self.assertEqual(saved.dictate_default, "email")
            self.assertEqual(saved.refine_kind, "email")
            self.post(h, "/api/settings/apps", {"exe": "mail", "kind": "message"})
            saved = Profile(h.profile.path)
            self.assertEqual(saved.dictate_apps["mail"], "message")
            self.assertEqual(saved.kinds["mail"], "message")

    def test_a_kind_that_is_not_one_is_refused(self):
        h = Pumped(self)
        status, _ = self.post(h, "/api/settings/apps",
                              {"exe": "notepad.exe", "kind": "memo"})
        self.assertEqual(status, 400)
        self.assertEqual(self.app_styles(h.profile), {})

    def test_changing_the_kind_does_not_wipe_the_instruction(self):
        # The page's kind picker posts a kind and nothing else.
        h = Pumped(self)
        self.post(h, "/api/settings/apps",
                  {"exe": "slack.exe", "instruction": "keep it to one line"})
        self.post(h, "/api/settings/apps", {"exe": "slack.exe", "kind": "message"})
        saved = Profile(h.profile.path)
        self.assertEqual(saved.apps, {"slack.exe": "keep it to one line"})
        self.assertEqual(self.app_styles(saved), {"slack.exe": "message"})

    def test_letting_flow_decide_again_removes_only_the_kind(self):
        h = Pumped(self)
        self.post(h, "/api/settings/apps",
                  {"exe": "slack.exe", "instruction": "one line", "kind": "message"})
        self.post(h, "/api/settings/apps", {"exe": "slack.exe", "kind": "auto"})
        saved = Profile(h.profile.path)
        self.assertEqual(self.app_styles(saved), {})
        self.assertEqual(saved.apps, {"slack.exe": "one line"})

    def test_removing_a_program_removes_both(self):
        h = Pumped(self)
        self.post(h, "/api/settings/apps",
                  {"exe": "slack.exe", "instruction": "one line", "kind": "message"})
        _status, page = self.post(h, "/api/settings/apps",
                                  {"exe": "slack.exe", "instruction": "", "kind": ""})
        saved = Profile(h.profile.path)
        self.assertEqual((saved.apps, self.app_styles(saved)), ({}, {}))
        self.assertEqual(page["apps"], [])

    def test_a_program_with_either_setting_gets_one_row(self):
        h = Pumped(self)
        self.post(h, "/api/settings/apps", {"exe": "code.exe", "instruction": "terse"})
        self.post(h, "/api/settings/apps", {"exe": "notepad.exe", "kind": "email"})
        rows = self.page(h)["apps"]
        self.assertEqual([r["exe"] for r in rows], ["code.exe", "notepad.exe"])
        self.assertEqual([r["kind"] for r in rows], ["auto", "email"])

    def test_a_hand_edited_kind_that_is_not_one_reads_as_flow_decides(self):
        h = Pumped(self)
        self.app_styles(h.profile)["notepad.exe"] = "memo"
        self.assertEqual(self.page(h)["apps"][0]["kind"], "auto")


class TestStylesAreSeenEditedAndYourOwn(unittest.TestCase):
    """decisions.md 2026-11-24: the Styles page shows each style's real instructions and
    where it is used; a built-in can be edited and put back; your own can be added,
    selected, renamed and deleted."""

    def setUp(self):
        self.addCleanup(kinds.register, [])

    page = TestWhatRefineWritesIsASetting.page
    post = TestWhatRefineWritesIsASetting.post

    def styles(self, page):
        return {st["key"]: st for st in page["writing"]["styles"]}

    def test_the_built_ins_show_the_brief_refine_sends(self):
        from flow import refine
        st = self.styles(self.page(Pumped(self)))
        self.assertEqual(list(st), ["prompt", "email", "message", "bullets", "tidy"])
        self.assertEqual(st["tidy"]["instructions"], refine.style_text("tidy"))
        self.assertFalse(st["email"]["edited"])

    def test_a_built_in_is_edited_and_put_back(self):
        h = Pumped(self)
        _s, page = self.post(h, "/api/settings/style",
                             {"key": "email", "instructions": "Two lines at most."})
        self.assertEqual(self.styles(page)["email"]["instructions"], "Two lines at most.")
        self.assertTrue(self.styles(page)["email"]["edited"])
        self.assertEqual(Profile(h.profile.path).style_edits, {"email": "Two lines at most."})
        _s, page = self.post(h, "/api/settings/style", {"key": "email", "reset": True})
        self.assertFalse(self.styles(page)["email"]["edited"])
        self.assertEqual(Profile(h.profile.path).style_edits, {})

    def test_your_own_style_is_added_selected_and_used_by_a_program(self):
        h = Pumped(self)
        status, page = self.post(h, "/api/settings/style/new",
                                 {"name": "Standup update", "instructions": "Three bullets."})
        self.assertEqual(status, 200)
        key = "my:standup-update"
        self.assertEqual(self.styles(page)[key]["label"], "Standup update")
        self.assertTrue(kinds.valid(key), "a new style is a style at once")
        self.post(h, "/api/settings/writing", {"default": key})
        _s, page = self.post(h, "/api/settings/apps", {"exe": "slack.exe", "kind": key})
        self.assertEqual(page["writing"]["selected"], key)
        self.assertEqual(self.styles(page)[key]["programs"], ["slack.exe"])

    def test_deleting_your_own_style_lets_go_of_it_everywhere(self):
        h = Pumped(self)
        self.post(h, "/api/settings/style/new", {"name": "Standup", "instructions": "x"})
        self.post(h, "/api/settings/writing", {"default": "my:standup"})
        self.post(h, "/api/settings/apps", {"exe": "slack.exe", "kind": "my:standup"})
        _s, page = self.post(h, "/api/settings/style", {"key": "my:standup", "delete": True})
        saved = Profile(h.profile.path)
        self.assertEqual((saved.styles, saved.kinds, saved.refine_kind), ([], {}, "prompt"))
        self.assertNotIn("my:standup", self.styles(page))
        self.assertFalse(kinds.valid("my:standup"))

    def test_what_cannot_be_done_is_refused(self):
        h = Pumped(self)
        for path, body in (
                ("/api/settings/style", {"key": "email", "delete": True}),
                ("/api/settings/style", {"key": "email", "name": "Mail"}),
                ("/api/settings/style", {"key": "memo", "instructions": "x"}),
                ("/api/settings/style", {"key": "email", "instructions": "  "}),
                ("/api/settings/style/new", {"name": "Email", "instructions": "x"}),
                ("/api/settings/style/new", {"name": "", "instructions": "x"}),
                ("/api/settings/style/new", {"name": "Notes", "instructions": ""})):
            with self.subTest(path=path, body=body):
                status, _ = self.post(h, path, body)
                self.assertEqual(status, 400)


class TestPerspectivesAreSeenEditedAndYourOwn(unittest.TestCase):
    """decisions.md 2026-11-24: the Perspectives page, the Styles page's twin for Ask."""

    page = TestWhatRefineWritesIsASetting.page
    post = TestWhatRefineWritesIsASetting.post

    def perspectives(self, page):
        return {l["key"]: l for l in page["perspectives"]["perspectives"]}

    def test_no_perspective_is_selected_and_the_built_ins_are_shown(self):
        page = self.page(Pumped(self))
        self.assertEqual(page["perspectives"]["selected"], "none")
        self.assertEqual(list(self.perspectives(page)), ["none", "architecture", "business"])
        self.assertTrue(self.perspectives(page)["none"]["plain"])

    def test_a_perspective_is_selected_edited_and_put_back(self):
        h = Pumped(self)
        _s, page = self.post(h, "/api/settings/perspective", {"key": "business", "select": True})
        self.assertEqual(page["perspectives"]["selected"], "business")
        _s, page = self.post(h, "/api/settings/perspective",
                             {"key": "business", "instructions": "Money first."})
        self.assertTrue(self.perspectives(page)["business"]["edited"])
        _s, page = self.post(h, "/api/settings/perspective", {"key": "business", "reset": True})
        self.assertFalse(self.perspectives(page)["business"]["edited"])
        saved = Profile(h.profile.path)
        self.assertEqual((saved.perspective, saved.perspective_edits), ("business", {}))

    def test_answer_style_crud_keeps_perspective_and_writing_style(self):
        h = Pumped(self)
        writing = h.profile.refine_kind
        route = "/api/settings/answer-style"
        self.post(h, "/api/settings/perspective", {"key": "business", "select": True})
        self.post(h, route + "/new", {"name": "Brief", "instructions": "One line."})
        self.post(h, route, {"key": "my:brief", "select": True, "instructions": "Two lines."})
        p = Profile(h.profile.path)
        self.assertEqual(p.answer_style_instructions(p.answer_style), "Two lines.")
        self.post(h, route, {"key": "my:brief", "delete": True})
        self.post(h, route, {"key": "detailed", "instructions": "Give examples."})
        self.post(h, route, {"key": "detailed", "reset": True})
        p = Profile(h.profile.path)
        self.assertEqual((p.answer_style, p.answer_styles, p.answer_style_edits), ("default", [], {}))
        self.assertEqual((p.perspective, p.refine_kind), ("business", writing))

    def test_your_own_perspective_is_added_and_deleted(self):
        h = Pumped(self)
        _s, page = self.post(h, "/api/settings/perspective/new",
                             {"name": "Reviewer", "instructions": "What could break."})
        self.assertIn("my:reviewer", self.perspectives(page))
        self.post(h, "/api/settings/perspective", {"key": "my:reviewer", "select": True})
        _s, page = self.post(h, "/api/settings/perspective", {"key": "my:reviewer", "delete": True})
        self.assertNotIn("my:reviewer", self.perspectives(page))
        self.assertEqual(page["perspectives"]["selected"], "none")

    def test_what_cannot_be_done_is_refused(self):
        h = Pumped(self)
        for path, body in (
                ("/api/settings/perspective", {"key": "none", "instructions": "x"}),
                ("/api/settings/perspective", {"key": "business", "delete": True}),
                ("/api/settings/perspective", {"key": "memo", "select": True}),
                ("/api/settings/perspective/new", {"name": "Business", "instructions": "x"}),
                ("/api/settings/perspective/new", {"name": "X", "instructions": " "})):
            with self.subTest(path=path, body=body):
                status, _ = self.post(h, path, body)
                self.assertEqual(status, 400)


class TestTheModelsPageSaysWhichCliIsDown(unittest.TestCase):
    def models(self, h):
        status, page = h.call("GET", "/api/models")
        self.assertEqual(status, 200)
        return page

    def test_a_cli_being_passed_over_is_named_with_its_reason(self):
        from flow import refine as refine_mod

        h = Pumped(self)
        h.session.cli_health = refine_mod.Health()
        h.session.cli_health.failed("codex", "codex exited 1: no such model")
        self.assertEqual(self.models(h)["agent"]["down"],
                         [{"name": "codex", "why": "codex exited 1: no such model"}])

    def test_a_session_with_no_record_has_nobody_down(self):
        self.assertEqual(self.models(Pumped(self))["agent"]["down"], [])

class TestTheRewriteShortcutIsNamedWhereTheOthersAre(unittest.TestCase):
    """`rewrite` (alt+shift+X): a thing asked for by voice cannot be found by looking,
    so the page that teaches the product shows the key and Settings lets it be moved."""

    def keyed(self):
        h = Pumped(self)
        h.home.hotkeys = types.SimpleNamespace(
            chosen={"paste_last": "alt+shift+Z", "rewrite": "alt+shift+X"},
            failed=[], chord=None, ask_chord=None)
        return h

    def test_the_home_page_is_given_the_keys_that_registered(self):
        api = self.keyed().home.api
        self.assertEqual(api._shortcut_names()["rewrite"], "alt+shift+X")

    def test_with_no_hotkeys_it_is_blank_not_missing(self):
        self.assertEqual(Pumped(self).home.api._shortcut_names()["rewrite"], "")

    def test_settings_lists_it_between_paste_last_and_quit(self):
        h = self.keyed()
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        listed = page["shortcuts"]["hotkeys"]
        rows = {row["action"]: row for row in listed}
        if sys.platform == "darwin":
            self.assertNotIn("mode", rows)
            self.assertNotIn("rewrite", rows)
            self.assertIn("tx:palette", page["transform_names"])
            return
        self.assertEqual(rows["rewrite"]["label"], "Rewrite what I just said")
        self.assertEqual(rows["rewrite"]["shortcut"], "alt+shift+X")
        order = [row["action"] for row in listed]
        self.assertEqual(order[order.index("paste_last") + 1], "rewrite")

    def test_it_can_be_moved_like_any_other(self):
        h = self.keyed()
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, _page = h.call("POST", "/api/settings/hotkey",
                                   {"action": "rewrite", "shortcut": "alt+shift+r"})
        if sys.platform == "darwin":
            self.assertEqual(status, 400)
            self.assertNotIn("rewrite", Profile(h.profile.path).hotkeys)
            return
        self.assertEqual(status, 200)
        self.assertEqual(Profile(h.profile.path).hotkeys.get("rewrite"), "alt+shift+r")


class TestTheEarlierPanelFlowIsASwitch(unittest.TestCase):
    """`Profile.panel_flows`: off is the product (a rewrite lands, an answer shows on a
    card); on is the flow before 2026-11-22, kept as a way back."""

    def page(self, h):
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        return page

    def post(self, h, body):
        with mock.patch.object(audio, "input_devices", return_value=[]):
            return h.call("POST", "/api/settings/flows", body)

    def test_a_fresh_profile_has_it_off(self):
        self.assertFalse(self.page(Pumped(self))["flows"]["panel"])

    def test_turning_it_on_is_saved(self):
        h = Pumped(self)
        status, page = self.post(h, {"panel": True})
        self.assertEqual(status, 200)
        self.assertTrue(page["flows"]["panel"])
        self.assertTrue(Profile(h.profile.path).panel_flows)

    def test_the_pill_on_screen_is_told_now_not_at_the_next_start(self):
        h = Pumped(self)

        class Surface:
            panel_flows = False

        h.home.surface = Surface()
        self.post(h, {"panel": True})
        self.assertTrue(h.home.surface.panel_flows)
        self.assertTrue(h.session.refine_says_more)
        self.post(h, {"panel": False})
        self.assertFalse(h.home.surface.panel_flows)
        self.assertFalse(h.session.refine_says_more)

    def test_a_surface_with_no_such_flow_is_left_alone(self):
        # The shipped surface: it has no `panel_flows`, and gains none.
        h = Pumped(self)

        class Shipped:
            pass

        h.home.surface = Shipped()
        self.post(h, {"panel": True})
        self.assertFalse(hasattr(h.home.surface, "panel_flows"))
        self.assertTrue(Profile(h.profile.path).panel_flows)

    def test_anything_but_a_boolean_is_refused(self):
        h = Pumped(self)
        for bad in ("yes", 1, None):
            status, _ = self.post(h, {"panel": bad})
            self.assertEqual(status, 400, bad)
        self.assertFalse(h.profile.panel_flows)


class TestHardenedHomeEdgeCases(unittest.TestCase):
    def test_open_folder_lexicon_refuses_nul_path(self):
        from flow.lexicon import NUL_PATH

        h = Pumped(self)
        h.home.lexicon_path = NUL_PATH
        with mock.patch.object(api_mod, "reveal") as reveal:
            status, _ = h.call("POST", "/api/open", {"what": "lexicon"})
        self.assertEqual(status, 400)
        reveal.assert_not_called()

    def test_failed_profile_save_rolls_back_in_memory_mutation(self):
        h = Pumped(self)
        before_theme = h.profile.theme
        with mock.patch.object(h.profile, "save", return_value=False), \
                mock.patch.object(audio, "input_devices", return_value=[]):
            status, _ = h.call("POST", "/api/settings/theme", {"theme": "dark"})
        self.assertEqual(status, 400)
        self.assertEqual(h.profile.theme, before_theme)

    def test_home_close_terminates_active_pick_folder_subprocess(self):
        h = Pumped(self)
        proc = mock.Mock()
        proc.communicate.return_value = ("", "")
        proc.returncode = 0
        with api_mod._PICKER_LOCK:
            api_mod._ACTIVE_PICKERS.add(proc)
        try:
            h.home.close()
        finally:
            with api_mod._PICKER_LOCK:
                api_mod._ACTIVE_PICKERS.discard(proc)
        proc.terminate.assert_called_once_with()

    def test_sec13_agent_model_validation(self):
        h = Pumped(self)
        with mock.patch.object(api_mod, "available", return_value=[]):
            status, _ = h.call("POST", "/api/agent", {"model": " gpt-5 "})
            self.assertEqual(status, 200)
            self.assertEqual(h.session.cli_model, "gpt-5")
            status, _ = h.call("POST", "/api/agent", {"model": ""})
            self.assertEqual(status, 200)
            self.assertEqual(h.session.cli_model, "")
            for bad in ("--evil", "gpt-5\nfoo", ";rm", 123):
                status, err = h.call("POST", "/api/agent", {"model": bad})
                self.assertEqual(status, 400)
                self.assertIn("invalid model name", err["error"])

    def test_sec22_redaction_and_auth_launch_html_cleanup(self):
        from flow.home import firstrun, report, window
        import urllib.request

        h = Pumped(self)
        with mock.patch("flow.home.report.Path.home", return_value=Path("/Users/alice")), \
                mock.patch.dict("os.environ", {"USER": "alice"}, clear=False):
            h.session.mic = mock.Mock(device_name="Alice's AirPods")
            fr = firstrun.FirstRun(h.folder / "firstrun.json")
            fr.refresh(h.session)
            self.assertNotIn("Alice", fr._data["mic"])
            h.session.failure_history = [{"at": 1700000000, "code": "alice at /Users/alice"}]
            rep = report.build(h.home, None)
            self.assertNotIn("alice", rep.lower())

        profile_dir = h.folder / "edge-profile"
        profile_dir.mkdir(parents=True)
        launch = window._write_bootstrap("http://127.0.0.1:1/#code=x", profile_dir)
        self.assertTrue(launch.exists())
        srv = h.home.server()
        code = srv.issue_auth_code()
        srv.on_auth = window.cleanup_bootstraps
        req = urllib.request.Request(
            f"{srv.origin}/api/auth",
            data=json.dumps({"code": code}).encode("utf-8"),
            headers={"Host": f"127.0.0.1:{srv.port}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2) as resp:
            self.assertEqual(resp.status, 200)
        self.assertFalse(launch.exists())

    def test_sec27_error_sanitization(self):
        h = Pumped(self)
        with mock.patch.dict(h.home.api.routes, {("GET", "/api/state"): mock.Mock(side_effect=RuntimeError("/secret/internal/path"))}):
            status, body = h.call("GET", "/api/state")
        self.assertEqual(status, 500)
        self.assertEqual(body, {"error": "internal server error"})

        h.home.flow_window = mock.Mock(view=mock.Mock())
        with mock.patch("flow.home.page_services.editor_action", side_effect=OSError("/secret/note.md")):
            status, body = h.call("POST", "/api/flow-window/editor", {"action": "read"})
        self.assertEqual(status, 400)
        self.assertNotIn("/secret", body["error"])

        with mock.patch.object(h.profile, "save", return_value=False):
            status, body = h.call("POST", "/api/history/days", {"days": 30})
        self.assertEqual(status, 400)
        self.assertNotIn(str(h.profile.path), body["error"])

    def test_sec29_headers_sec_fetch_site_methods_content_length_and_auth_throttle(self):
        import http.client

        h = Pumped(self)
        srv = h.home.server()
        port = srv.port
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.getheader("Cross-Origin-Opener-Policy"), "same-origin")
            self.assertIn("camera=()", r.getheader("Permissions-Policy") or "")
        finally:
            conn.close()

        # Sec-Fetch-Site: same-site is rejected on /api/.
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/api/state", headers={
                "Host": f"127.0.0.1:{port}", "X-Flow-Token": srv.token,
                "Sec-Fetch-Site": "same-site",
            })
            self.assertEqual(conn.getresponse().status, 403)
        finally:
            conn.close()

        # Unsupported methods return 405 JSON with security headers.
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request(method, "/api/state", headers={
                    "Host": f"127.0.0.1:{port}", "X-Flow-Token": srv.token,
                })
                r = conn.getresponse()
                r.read()
                self.assertEqual(r.status, 405)
                self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
            finally:
                conn.close()

        # Duplicate Content-Length and non-zero Content-Length on GET are rejected.
        import socket
        for raw in (
            f"POST /api/auth HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{{}}".encode(),
            f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 5\r\n\r\nhello".encode(),
        ):
            with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
                sock.sendall(raw)
                head = sock.recv(1024).decode("utf-8", "replace")
                self.assertIn(" 400 ", head)

        # Auth failure throttling returns 429 after 20 failed attempts.
        for i in range(21):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request("POST", "/api/auth", json.dumps({"code": "wrong"}), {
                    "Host": f"127.0.0.1:{port}", "Content-Type": "application/json",
                })
                resp = conn.getresponse()
                resp.read()
                if i < 20:
                    self.assertEqual(resp.status, 401)
                else:
                    self.assertEqual(resp.status, 429)
            finally:
                conn.close()
