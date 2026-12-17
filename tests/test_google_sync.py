import base64
import hashlib
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from test_home import Pumped
from flow.google_drive import GoogleDrive, SignInError


class BrowserGrant(unittest.TestCase):
    def test_only_drive_appdata_and_one_time_verifier(self):
        authorization = {}

        def browser(url):
            authorization.update(parse_qs(urlsplit(url).query))
            redirect = authorization["redirect_uri"][0]
            state = authorization["state"][0]
            for attempt in ("wrong", state):
                with urlopen(f"{redirect}?code=code&state={attempt}", timeout=3):
                    pass
            return True

        def request(req):
            if req.full_url.endswith("/token"):
                params = parse_qs(req.data.decode())
                verifier = params["code_verifier"][0]
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                self.assertEqual(authorization["code_challenge"], [challenge.decode().rstrip("=")])
                self.assertEqual(authorization["scope"], ["https://www.googleapis.com/auth/drive.appdata"])
                self.assertEqual(params["redirect_uri"], authorization["redirect_uri"])
                return {"refresh_token": "refresh", "access_token": "access"}
            self.assertEqual(req.get_header("Authorization"), "Bearer access")
            return {"user": {"permissionId": "A", "emailAddress": "label"}}

        google = GoogleDrive("id", "secret", browser=browser, request=request)
        self.assertEqual(google.connect(threading.Event()), ("A", "label", "refresh"))

    def test_cancel_denial_and_changed_identity(self):
        def decline(url):
            params = parse_qs(urlsplit(url).query)
            with urlopen(params["redirect_uri"][0] + "?error=access_denied&state=" + params["state"][0]):
                pass
            return True

        google = GoogleDrive("id", "secret", browser=decline,
                             request=lambda req: {"access_token": "access", "user": {"permissionId": "B"}})
        with self.assertRaises(SignInError):
            google.connect(threading.Event())
        cancel = threading.Event()
        cancel.set()
        google.browser = lambda url: True
        with self.assertRaises(SignInError):
            google.connect(cancel)
        with self.assertRaises(SignInError):
            google.open("A", "refresh")

    def test_drive_reads_every_appdata_page_and_retries_same_id(self):
        from urllib.error import HTTPError

        def request(req):
            path = urlsplit(req.full_url).path
            query = parse_qs(urlsplit(req.full_url).query)
            if path.endswith("/token"):
                return {"access_token": "access"}
            if path.endswith("/about"):
                return {"user": {"permissionId": "A"}}
            if path.endswith("/generateIds"):
                self.assertEqual(query["space"], ["appDataFolder"])
                return {"ids": ["item"]}
            if path.startswith("/upload/"):
                self.assertIn(b'"appDataFolder"', req.data)
                self.assertIn(b'"item"', req.data)
                raise HTTPError(req.full_url, 409, "", {}, None)
            if path.endswith("/files"):
                self.assertEqual(query["spaces"], ["appDataFolder"])
                if "pageToken" not in query:
                    return {"files": [], "nextPageToken": "next"}
                return {"files": [{"id": "item"}]}
            return {"version": 1}

        drive = GoogleDrive("id", "secret", request=request).open("A", "refresh")
        drive.create(drive.reserve(), {"version": 1})
        self.assertEqual(drive.list(), {"item": {"version": 1}})


class Account:
    client_id = "test"
    identity = "A"
    offline = expired = False
    block = None

    def __init__(self):
        self.files = {}
        self.serial = 0

    def connect(self, cancel):
        return self.identity, self.identity + "@example.org", "private-" + self.identity

    def open(self, identity, refresh):
        if self.block:
            self.block.wait(2)
        if self.offline:
            raise OSError("private-error")
        if self.expired or refresh != "private-" + identity:
            raise SignInError("Access expired. Reconnect.")
        return self

    def list(self):
        return self.files.copy()

    def reserve(self):
        self.serial += 1
        return str(self.serial)

    def create(self, key, document):
        self.files[key] = document

    def remove(self, key):
        self.files.pop(key, None)


class Vault(dict):
    def save(self, key, token):
        self[key] = token

    def delete(self, key):
        self.pop(key, None)


class Settings(unittest.TestCase):
    def setUp(self):
        self.google = Account()
        self.now = 123456

    def start(self, device=None):
        from flow.sync import Sync
        if device is None:
            device = Pumped(self)
            device.vault = Vault()
        else:
            device.home.sync.close()
        device.home.sync = Sync(device.home, self.google, device.vault, lambda: self.now)
        return device

    def call(self, device, action="status", wait=True, **data):
        end = time.monotonic() + 3
        while True:
            code, result = device.call("POST", "/api/settings/sync", {"action": action, **data})
            self.assertEqual(code, 200, result)
            if not wait or not result["busy"]:
                return result
            self.assertLess(time.monotonic(), end)
            time.sleep(.01)
            action = "status"

    def approve(self, device, categories, choices=()):
        preview = self.call(device, "sync", categories=categories)
        self.assertIn("preview", preview)
        return self.call(device, "approve", preview=preview["preview"]["id"], choices=list(choices))

    def test_connect_expire_disconnect_and_switch(self):
        a = self.start()
        state = self.call(a, "connect")
        self.assertEqual(state["account"], "A@example.org")
        self.assertFalse(state["daily"])
        self.assertEqual(list(a.vault.values()), ["private-A"])
        a.profile.theme = "dark"
        a.profile.save()
        self.google.expired = True
        state = self.call(a, "sync", categories=["preferences"])
        self.assertIn("Reconnect", state["error"])
        self.google.expired = False
        self.call(a, "disconnect")
        self.assertFalse(a.vault)
        self.assertEqual(a.profile.theme, "dark")
        self.google.identity = "B"
        state = self.call(a, "connect")
        self.assertEqual(state["account"], "B@example.org")
        self.assertFalse(state["categories"])
        for path in a.folder.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"private-", path.read_bytes())

    def test_two_devices_approve_only_selected_categories(self):
        a, b = self.start(), self.start()
        a.profile.theme = "dark"
        a.home.lexicon_path.write_text("Kubernetes\nsemir -> Secret\n")
        b.home.lexicon_path.write_text("Flow\n")
        categories = ["preferences", "terms"]
        self.call(a, "connect")
        first = self.call(a, "sync", categories=categories)
        self.assertFalse(self.google.files)
        self.assertEqual(first["preview"]["local"]["terms"], ["Kubernetes"])
        self.assertEqual(self.approve(a, categories)["last"], self.now)
        self.assertNotIn("Secret", str(self.google.files))
        self.call(b, "connect")
        review = self.call(b, "sync", categories=categories)
        self.assertEqual(b.profile.theme, "light")
        self.assertEqual(review["preview"]["remote"]["preferences"]["theme"], "dark")
        self.assertEqual(self.approve(b, categories, ["theme"])["last"], self.now)
        self.assertEqual(b.profile.theme, "dark")
        self.assertEqual(b.home.lexicon_path.read_text(), "Flow\nKubernetes\n")
        self.call(a, "sync", categories=categories)
        self.assertIn("Flow", a.home.lexicon_path.read_text())

    def test_a_stale_preview_never_overwrites_another_device(self):
        a, b = self.start(), self.start()
        self.call(a, "connect")
        self.call(b, "connect")
        preview = self.call(a, "sync", categories=["preferences"])["preview"]
        b.profile.theme = "dark"
        self.approve(b, ["preferences"])
        files = self.google.files.copy()
        result = self.call(a, "approve", preview=preview["id"], choices=[])
        self.assertTrue(result["error"])
        self.assertEqual(self.google.files, files)
        self.assertEqual(a.profile.theme, "light")

    def test_daily_overdue_restart_offline_and_manual_reschedule(self):
        a = self.start()
        self.call(a, "connect")
        self.approve(a, ["preferences"])
        self.call(a, "daily", enabled=True)
        self.now += 4 * 86400
        self.google.offline = True
        self.start(a)
        self.assertTrue(self.call(a)["error"])
        self.google.offline = False
        self.start(a)
        a.profile.theme = "dark"
        self.assertTrue(self.call(a)["pending"])
        self.now += 86399
        a.home.sync.tick()
        self.assertLess(self.call(a)["last"], self.now)
        self.assertEqual(self.call(a, "sync")["last"], self.now)
        self.now += 2
        a.home.sync.tick()
        self.assertLess(self.call(a)["last"], self.now)
        self.now += 86400
        a.home.sync.tick()
        self.assertEqual(self.call(a)["last"], self.now)

    def test_overlap_and_disconnect_during_refresh(self):
        a = self.start()
        self.call(a, "connect")
        self.approve(a, ["preferences"])
        self.call(a, "daily", enabled=True)
        files = self.google.files.copy()
        self.google.block = threading.Event()
        self.now += 86400
        a.profile.theme = "dark"
        a.home.sync.tick()
        self.assertTrue(self.call(a, "sync", wait=False)["busy"])
        self.call(a, "disconnect", wait=False)
        self.google.block.set()
        self.assertFalse(self.call(a)["account"])
        self.assertEqual(self.google.files, files)
        self.assertFalse(a.vault)

    def test_credential_failure_leaves_no_connected_account(self):
        a = self.start()
        def denied(*args):
            raise OSError("sensitive")
        a.vault.save = denied
        result = self.call(a, "connect")
        self.assertFalse(result["account"])
        self.assertNotIn("sensitive", str(result))
        self.assertFalse(self.call(self.start(a))["account"])

    @unittest.skipUnless(__import__("os").getenv("FLOW_TEST_NATIVE_VAULT") == "yes",
                         "explicit opt-in for a real OS credential prompt")
    def test_native_vault_roundtrip(self):
        from flow.credentials import Vault
        from uuid import uuid4
        key = uuid4().hex
        vault = Vault()
        self.addCleanup(vault.delete, key)
        vault.save(key, "test-only")
        self.assertEqual(Vault().get(key), "test-only")
        vault.save(key, "replacement")
        self.assertEqual(Vault().get(key), "replacement")
        vault.delete(key)
        self.assertIsNone(Vault().get(key))

    def test_invalid_state_does_not_break_offline_use(self):
        from flow.sync import start
        device = Pumped(self)
        (device.folder / "google-desktop.json").write_text(
            '{"installed":{"client_id":"test","client_secret":"example"}}')
        start(device.home)
        self.assertTrue(self.call(device)["available"])
        device.home.sync.close()
        folder = device.folder / "sync"
        folder.mkdir(exist_ok=True)
        (folder / "active.json").write_text("{")
        start(device.home)
        self.assertFalse(self.call(device)["available"])

    def test_settings_disclosure_and_preview(self):
        from test_home_settings_mac_data import run_script
        result = run_script(r"""
(async () => {
  context.run = fn => fn();
  let state = {available:true, categories:[]};
  context.api = async (path, body) => {
    if (path === "settings/transfer") return {preferences:{}, terms:["<word>"], pairs:[]};
    if (body.action === "connect") state.account = "user";
    if (body.action === "sync") state.preview = {id:"id", local:{terms:["<word>"]},
      remote:{terms:[]}, changes:[]};
    return state;
  };
  await sections.data.actions["data-sync"]({}, context);
  assert.match(modalCalls.at(-1).body, /Disconnect/);
  await modalCalls.at(-1).onConfirm();
  assert.match(modalCalls.at(-1).body, /&lt;word&gt;/);
  assert.doesNotMatch(modalCalls.at(-1).body, /value="terms" checked/);
  await modalCalls.at(-1).onConfirm(["terms"]);
  assert.match(modalCalls.at(-1).confirmLabel, /Approve/);
  assert.match(modalCalls.at(-1).body, /&lt;word&gt;/);
})().catch(error => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_cancel_browser_disallows_late_credentials(self):
        a = self.start()
        entered = threading.Event()
        cancelled = threading.Event()

        def browser(cancel):
            entered.set()
            if cancel.wait(1):
                cancelled.set()
            return "A", "user", "private"

        self.google.connect = browser
        self.call(a, "connect", wait=False)
        self.assertTrue(entered.wait(1))
        self.assertFalse(self.call(a, "cancel")["account"])
        self.assertTrue(cancelled.is_set())
        self.assertFalse(a.vault)

    def test_disconnect_survives_denied_vault_deletion(self):
        a = self.start()
        self.call(a, "connect")
        self.approve(a, ["preferences"])
        self.call(a, "daily", enabled=True)
        def denied(key):
            raise OSError("private")
        a.vault.delete = denied
        state = self.call(a, "disconnect")
        self.assertFalse(state["daily"])
        self.assertIn("disconnect", state["error"])
        self.assertFalse(self.call(self.start(a))["account"])
