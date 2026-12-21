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
                return {
                    "refresh_token": "refresh",
                    "access_token": "access",
                    "scope": "https://www.googleapis.com/auth/drive.appdata",
                }
            self.assertEqual(req.get_header("Authorization"), "Bearer access")
            return {"user": {"permissionId": "A", "emailAddress": "label", "displayName": "Ada Lovelace"}}

        google = GoogleDrive("id", "secret", browser=browser, request=request)
        self.assertEqual(google.connect(threading.Event()), ("A", "label", "Ada Lovelace", "refresh"))

    def test_photo_uses_only_google_image_hosts_without_bearer_credentials(self):
        from unittest.mock import patch
        from email.message import Message

        def request(req):
            if req.full_url.endswith("/token"):
                return {"access_token": "test"}
            self.assertIn("photoLink", req.full_url)
            return {"user": {"permissionId": "A", "photoLink": link}}

        google = GoogleDrive("id", "secret", request=request)
        with patch("flow.google_drive.build_opener") as opener:
            for link in ("", "https://other.example/avatar", "http://lh3.googleusercontent.com/a"):
                self.assertFalse(google.photo("A", "test"))
            opener.assert_not_called()
            link = "https://lh3.googleusercontent.com/a"
            fetch = opener.return_value.open
            response = fetch.return_value.__enter__.return_value
            response.headers = Message()
            response.headers["Content-Type"] = "image/png"
            response.read.return_value = b"\x89PNG\r\n\x1a\n"
            self.assertTrue(google.photo("A", "test").startswith("data:image/png;base64,"))
            self.assertEqual(fetch.call_args.args[0], link)
            response.read.return_value = b"x" * 300000
            self.assertFalse(google.photo("A", "test"))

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
        return self.identity, self.identity + "@example.org", "Ada Lovelace", "private-" + self.identity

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

    def test_optional_google_photo_stays_local_and_clears_on_disconnect(self):
        import base64
        from unittest.mock import patch
        device = self.start()
        photo = "data:image/png;base64," + base64.b64encode(b"avatar").decode()
        self.google.photo = lambda identity, refresh: photo
        self.call(device, "connect")
        self.assertEqual(self.call(device, "photo")["photo"], photo)
        with patch.object(self.google, "photo", side_effect=AssertionError):
            self.assertEqual(self.call(device, "profile")["photo"], photo)
        self.assertNotIn("photo", self.call(device))
        self.approve(device, ["preferences"])
        self.assertNotIn(photo, str(self.google.files))
        self.call(device, "disconnect")
        self.assertFalse(self.call(device, "profile").get("photo"))
        self.assertFalse(self.call(device, "photo").get("photo"))

    def test_google_name_is_an_optional_local_greeting(self):
        a = self.start()
        a.profile.display_name = "Existing"
        state = self.call(a, "connect")
        self.assertEqual(state["google_name"], "Ada Lovelace")
        self.assertEqual(a.profile.display_name, "Existing")
        code, _ = a.call("POST", "/api/settings/name", {"display_name": state["google_name"]})
        self.assertEqual(code, 200)
        self.approve(a, ["preferences"])
        self.assertNotIn("Ada Lovelace", str(self.google.files))
        self.assertFalse(self.call(a, "disconnect").get("google_name"))
        self.assertEqual(a.profile.display_name, "Ada Lovelace")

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
    if (path === "settings/transfer") return {preferences:{}, terms:["<word>"], pairs:[], keys:{terms:["term:canonical"]}};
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
            return "A", "user", "", "private"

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
        orig_delete = a.vault.delete

        def denied(key):
            raise OSError("private")

        a.vault.delete = denied
        state = self.call(a, "disconnect")
        self.assertIn("disconnect", state["error"])
        # Credentials and active account stay intact so the user can retry disconnect.
        self.assertTrue(a.vault)
        restarted = self.start(a)
        self.assertTrue(self.call(restarted)["account"])
        restarted.vault.delete = orig_delete
        cleared = self.call(restarted, "disconnect")
        self.assertFalse(cleared["account"])
        self.assertFalse(cleared["daily"])
        self.assertFalse(restarted.vault)
        self.assertFalse(self.call(self.start(restarted))["account"])


    def test_disjoint_edits_and_equal_edits_merge_despite_clock_skew(self):
        a, b = self.start(), self.start()
        for device in (a, b):
            self.call(device, "connect")
            self.approve(device, ["preferences", "terms"])
        a.profile.theme = "dark"
        b.profile.cleanup_level = "none"
        a.profile.languages = b.profile.languages = ["fr"]
        a.home.lexicon_path.write_text("Alpha\n")
        b.home.lexicon_path.write_text("Beta\n")
        self.call(a, "sync")
        self.now -= 86400
        self.assertFalse(self.call(b, "sync")["error"])
        self.call(a, "sync")
        for device in (a, b):
            self.assertEqual(device.profile.theme, "dark")
            self.assertEqual(device.profile.cleanup_level, "none")
            self.assertEqual(set(device.home.lexicon_path.read_text().split()), {"Alpha", "Beta"})
    def linked(self):
        a, b = self.start(), self.start()
        for device in (a, b):
            device.home.lexicon_path.write_text("semir -> Samir\n")
            self.call(device, "connect")
            self.approve(device, ["preferences", "pairs"])
        return a, b

    def test_local_opt_out_shared_delete_and_conflict(self):
        a, b = self.linked()
        a.profile.theme = "dark"
        self.call(a, "sync")
        self.call(b, "sync")
        self.call(b, "reset", keys=["theme"], scope="local")
        self.call(self.start(b), "sync")
        self.assertEqual(b.profile.theme, "light")
        self.call(b, "resume", keys=["theme"])
        self.call(b, "sync")
        self.assertEqual(b.profile.theme, "dark")
        self.call(a, "reset", keys=["theme", "pair:semir"], scope="everywhere")
        self.call(a, "sync")
        b.home.lexicon_path.write_text("semir -> Samar\n")
        preview = self.call(b, "sync")["preview"]
        self.assertIsNone(preview["changes"][0]["incoming"])
        self.assertIn("Samar", b.home.lexicon_path.read_text())
        self.call(b, "approve", preview=preview["id"], choices=["pair:semir"])
        self.assertEqual(b.profile.theme, "light")
        self.assertFalse(b.home.lexicon_path.read_text().strip())
        self.call(a, "sync")
        self.assertFalse(a.home.lexicon_path.read_text().strip())

    def test_race_then_lost_response_and_corruption(self):
        from copy import deepcopy
        a, b = self.linked()
        a.profile.theme = "dark"
        b.profile.theme = "system"
        create = self.google.create

        def race(key, document):
            self.google.create = create
            self.call(b, "sync")
            create(key, document)

        self.google.create = race
        preview = self.call(a, "sync")["preview"]
        self.assertEqual(len(self.google.files), 2)
        self.assertEqual(preview["changes"][0]["incoming"], "system")
        self.call(a, "approve", preview=preview["id"], choices=["theme"])
        self.assertEqual(a.profile.theme, "system")
        self.assertEqual(len(self.google.files), 1)

        def lost(key, document):
            create(key, document)
            raise OSError()

        self.google.create = lost
        a.home.lexicon_path.write_text("semir -> Samar\n")
        self.assertTrue(self.call(a, "sync")["error"])
        self.assertFalse(self.call(self.start(a), "sync")["error"])
        self.assertEqual(len(self.google.files), 1)
        files = deepcopy(self.google.files)
        for bad in ({"version": 2}, {}, {"version": 1, "settings": {}}):
            self.google.files["bad"] = bad
            self.assertTrue(self.call(b, "sync")["error"])
            self.assertIn("Samir", b.home.lexicon_path.read_text())
            self.google.files.pop("bad")
            self.assertEqual(files, self.google.files)

    def test_crash_between_file_replacements_recovers_on_profile_load(self):
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from flow.profile import Profile
        from flow.lexicon import Lexicon
        with tempfile.TemporaryDirectory() as folder:
            child = subprocess.run([sys.executable, "-c", """
import os, sys
from pathlib import Path
from test_home import Pumped
from unittest import TestCase
device = Pumped(TestCase())
device.profile.path = Path(sys.argv[1]) / 'profile.json'
device.profile.save()
device.home.lexicon_path = Path(sys.argv[1]) / 'lexicon.txt'
device.home.lexicon_path.write_text("semir -> Samir")
replace = Path.replace
def interrupt(path, dest):
    if dest == device.home.lexicon_path:
        os._exit(23)
    return replace(path, dest)
Path.replace = interrupt
data = dict(file='{"version":1,"preferences":{"theme":"dark"},"pairs":[["semir","Samar"]]}')
url = "/api/settings/transfer"
_, preview = device.call("POST", url, dict(action="preview", **data))
device.call("POST", url, dict(action="apply", choices=["theme", "pair:semir"],
            reviewed=preview["changes"], **data))
""", folder], env={**__import__("os").environ, "PYTHONPATH": "tests"})
            self.assertEqual(child.returncode, 23)
            profile = Profile(Path(folder) / "profile.json")
            self.assertEqual(profile.theme, "light")
            self.assertEqual(Lexicon(Path(folder) / "lexicon.txt").apply("semir"), "Samir")

    def test_previous_copy_is_account_bound_previewed_and_removable(self):
        from unittest.mock import patch
        from flow.profile import Profile
        from flow.lexicon import Lexicon
        for source, target in (("darwin", "win32"), ("win32", "darwin")):
            self.google = Account()
            a, b = self.linked()
            with patch("sys.platform", source):
                a.profile.theme = "dark"
                a.home.lexicon_path.write_text("semir -> Samar\n")
                self.call(a, "sync")
            with patch("sys.platform", target):
                self.call(b, "sync")
                self.assertEqual(Profile(b.profile.path).theme, "dark")
                self.assertEqual(Lexicon(b.home.lexicon_path).apply("semir"), "Samar")
                review = self.call(self.start(b), "recover")["preview"]
                self.assertEqual(review["remote"]["preferences"]["theme"], "light")
                self.assertEqual(b.profile.theme, "dark")
                self.call(b, "disconnect")
                self.google.identity = "B"
                self.assertFalse(self.call(b, "connect")["snapshot"])
                self.call(b, "disconnect")
                self.google.identity = "A"
                self.assertTrue(self.call(b, "connect")["snapshot"])
                self.google.offline = True
                review = self.call(b, "recover")["preview"]
                self.call(b, "restore", preview=review["id"])
                self.assertEqual(Profile(b.profile.path).theme, "light")
                self.assertEqual(Lexicon(b.home.lexicon_path).apply("semir"), "Samir")
                self.call(b, "forget")
                self.assertFalse(self.call(self.start(b))["snapshot"])

    def test_dictionary_ui_delete_travels_to_stale_client(self):
        a, b = self.linked()
        code, result = a.call("POST", "/api/voice/correction/remove", {"wrong": "semir"})
        self.assertEqual(code, 200, result)
        self.call(a, "sync")
        self.call(self.start(b), "sync")
        self.assertNotIn("Samir", b.home.lexicon_path.read_text())

    def test_import_can_be_undone_while_offline(self):
        device = Pumped(self)
        url = "/api/settings/transfer"
        file = '{"version":1,"preferences":{"theme":"dark"},"terms":["Flow"]}'
        _, preview = device.call("POST", url, dict(action="preview", file=file))
        device.call("POST", url, dict(action="apply", file=file, reviewed=preview["changes"],
                                      choices=["theme", "term:flow"]))
        code, review = device.call("POST", url, dict(action="recover"))
        self.assertEqual(code, 200, review)
        self.assertEqual(device.profile.theme, "dark")
        code, result = device.call("POST", url, dict(action="restore", reviewed=review))
        self.assertEqual(code, 200, result)
        self.assertEqual(device.profile.theme, "light")
        self.assertNotIn("Flow", device.home.lexicon_path.read_text())

    def test_reset_and_recovery_controls(self):
        from test_home_settings_mac_data import run_script
        result = run_script(r"""
(async () => {
  context.run = fn => fn();
  let state = {available:true, account:"user", categories:["terms"], snapshot:true};
  context.api = async (path, body) => {
    if (path === "settings/transfer") return {preferences:{}, terms:["<word>"], pairs:[], keys:{terms:["term:canonical"]}};
    if (body.action === "recover") state.preview = {id:"id", local:{terms:["<word>"]},
      recovery:true, remote:{terms:[]}, changes:[{key:"theme",local:"dark",incoming:"light"}]};
    return state;
  };
  const actions = sections.data.actions;
  await actions["data-sync"]({}, context);
  assert.match(modalCalls.at(-1).body, /Reset everywhere/);
  await actions["data-sync-local"]({}, context);
  assert.match(modalCalls.at(-1).body, /&lt;word&gt;/);
  assert.match(modalCalls.at(-1).body, /term:canonical/);
  await actions["data-sync-recover"]({}, context);
  assert.match(modalCalls.at(-1).body, /dark → light/);
  assert.match(modalCalls.at(-1).confirmLabel, /Restore/);
})().catch(error => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_removal_during_listing_survives_sync(self):
        a, b = self.linked()
        listing = self.google.list

        def remove():
            self.google.list = listing
            a.call("POST", "/api/voice/correction/remove", {"wrong": "semir"})
            return listing()

        self.google.list = remove
        self.call(a, "sync")
        self.assertNotIn("Samir", a.home.lexicon_path.read_text())
        self.call(self.start(a), "sync")
        self.call(b, "sync")
        self.assertNotIn("Samir", b.home.lexicon_path.read_text())

    def test_interrupted_local_reset_stays_local(self):
        from pathlib import Path
        from unittest.mock import patch
        a, b = self.linked()
        a.profile.theme = "dark"
        self.call(a, "sync")
        replace = Path.replace

        def interrupt(path, target):
            if target.parent.name == "sync" and a.profile.theme == "light":
                raise OSError()
            return replace(path, target)

        with patch.object(Path, "replace", interrupt):
            self.call(a, "reset", keys=["theme"], scope="local")
        self.call(self.start(a), "sync")
        self.call(b, "sync")
        self.assertEqual(a.profile.theme, "light")
        self.assertEqual(b.profile.theme, "dark")

    def test_preference_recovery_keeps_pending_pair_removal(self):
        a, b = self.linked()
        self.approve(a, ["preferences"])
        b.profile.theme = "dark"
        self.call(b, "sync")
        self.call(a, "sync")
        self.approve(a, ["preferences", "pairs"])
        a.call("POST", "/api/voice/correction/remove", {"wrong":"semir"})
        preview = self.call(a, "recover")["preview"]
        self.call(a, "restore", preview=preview["id"])
        self.call(a, "sync")
        self.call(b, "sync")
        self.assertNotIn("Samir", b.home.lexicon_path.read_text())

    def test_import_and_drive_share_one_previous_copy(self):
        a, b = self.linked()
        a.profile.theme = "dark"
        self.call(a, "sync")
        self.call(b, "sync")
        url = "/api/settings/transfer"
        file = '{"version":1,"terms":["Flow"]}'
        _, preview = b.call("POST", url, dict(action="preview", file=file))
        b.call("POST", url, dict(action="apply", file=file, reviewed=preview["changes"],
                                 choices=["term:flow"]))
        review = self.call(self.start(b), "recover")["preview"]
        self.assertEqual(review["changes"], [dict(key="term:flow", local="Flow", incoming=None)])
        self.call(b, "forget")
        self.assertFalse(b.call("POST", url, dict(action="recover"))[1]["available"])

    def test_disabled_dictionary_and_unsupported_choice_preserve_drive_values(self):
        from flow import portable
        from unittest.mock import patch
        a, b = self.linked()
        a.profile.theme = "dark"
        self.call(a, "sync")
        b.home.lexicon_path = None
        b.profile.cleanup_level = "none"
        with patch.dict(portable.OPTIONS, theme=["light"]):
            state = self.call(b, "sync", categories=["preferences"])
            self.assertIn("preview", state)
            self.assertIn("theme", str(state["preview"]["skipped"]))
            result = self.call(b, "approve", preview=state["preview"]["id"])
            self.assertFalse(result["error"])
            self.assertEqual(b.profile.theme, "light")
        self.call(a, "sync")
        self.assertEqual(a.profile.theme, "dark")
        self.assertEqual(a.profile.cleanup_level, "none")
        self.assertIn("Samir", a.home.lexicon_path.read_text())

    def test_drive_rejects_incomplete_or_excessive_scans(self):
        from flow.google_drive import Drive
        for pages, count, size in ((100, 0, 0), (1, 100, 0), (1, 8, 980000)):
            calls = 0

            def request(req):
                nonlocal calls
                if urlsplit(req.full_url).path.endswith("/files"):
                    calls += 1
                    return dict(files=[dict(id=str(i)) for i in range(count)],
                                nextPageToken=str(calls) if calls < pages else "")
                return {"payload": "x" * size}

            with self.assertRaises(OSError):
                Drive(request, "access").list()
        with self.assertRaises(OSError):
            Drive(lambda req: {"incompleteSearch":True, "files":[]}, "access").list()

    def test_failed_recovery_copy_write_cannot_publish_local_reset(self):
        from pathlib import Path
        from unittest.mock import patch
        a, b = self.linked()
        a.profile.theme = "dark"
        self.call(a, "sync")
        replace = Path.replace

        def interrupt(path, target):
            if target.name.endswith(".import.json"):
                raise OSError()
            return replace(path, target)

        with patch.object(Path, "replace", interrupt):
            self.assertTrue(self.call(a, "reset", keys=["theme"], scope="local")["error"])
        self.call(self.start(a), "sync")
        self.call(b, "sync")
        self.assertEqual(b.profile.theme, "dark")

    def test_delayed_writer_cannot_silently_restore_a_compacted_entry(self):
        from unittest.mock import patch
        from flow import reconcile

        a, b = self.start(), self.start()
        a.home.lexicon_path.write_text("alpha\nbeta\n")
        for device in (a, b):
            self.call(device, "connect")
            self.approve(device, ["terms"])
        self.call(a, "reset", keys=["term:alpha", "term:beta"], scope="everywhere")
        b.home.lexicon_path.write_text("alpha\nbeta\nextra\n")
        create = self.google.create

        def delayed_create(key, document):
            self.google.create = create
            self.assertEqual(self.call(a, "sync")["error"], "")
            create(key, document)

        with patch.object(reconcile, "MAX_TOMBSTONES", 1):
            self.google.create = delayed_create
            result = self.call(b, "sync")
            self.assertEqual(result["error"], "")
            self.assertEqual(len(self.google.files), 2)
            review = result["preview"]
            self.assertEqual(review["changes"], [
                dict(key="term:alpha", choice="term:alpha", local=None, incoming="alpha")
            ])
            self.assertEqual(self.call(b, "approve", preview=review["id"], choices=[])["error"], "")
            self.assertEqual(b.home.lexicon_path.read_text().split(), ["extra"])
            self.assertEqual(self.call(a, "sync")["error"], "")
            self.assertEqual(a.home.lexicon_path.read_text().split(), ["extra"])

    def test_legacy_compacted_copy_and_stale_copy_require_review(self):
        from flow import portable, reconcile

        old = reconcile.publication({"term:a": "a"}, {"term:a": {"d": 1}})
        compacted = reconcile.publication({}, {}, {"d": 2})
        for files in ({"1": old, "2": compacted}, {"1": compacted, "2": old}):
            remote, clocks = reconcile.read(files, portable.validate)
            self.assertEqual(remote["term:a"], [None, "a"])
            # A deliberate re-add must still be selectable.
            kept, _, _ = reconcile.merge({}, {}, remote, clocks, ["terms"], ["term:a"])
            self.assertEqual(kept["settings"]["terms"], ["a"])

    def test_interrupted_compaction_does_not_restore_deleted_terms(self):
        from unittest.mock import patch
        from flow import reconcile

        a, b = self.start(), self.start()
        a.home.lexicon_path.write_text("alpha\nbeta\nkeep\n")
        for device in (a, b):
            self.call(device, "connect")
            self.approve(device, ["terms"])
        self.call(a, "reset", keys=["term:alpha", "term:beta"], scope="everywhere")
        with patch.object(reconcile, "MAX_TOMBSTONES", 1):
            with patch.object(self.google, "remove", side_effect=OSError("offline")):
                self.assertTrue(self.call(a, "sync")["error"])
            self.assertEqual(len(self.google.files), 2)
            self.assertEqual(self.call(b, "sync")["error"], "")
            self.assertEqual(b.home.lexicon_path.read_text().split(), ["keep"])
            self.assertEqual(len(self.google.files), 1)
            self.assertEqual(len(next(iter(self.google.files.values()))["deleted"]), 1)
            self.assertEqual(self.call(a, "sync")["error"], "")
            self.assertEqual(a.home.lexicon_path.read_text().split(), ["keep"])

    def test_three_device_end_to_end_sync_after_tombstone_compaction(self):
        from unittest.mock import patch
        from flow import reconcile

        a, b, c = self.start(), self.start(), self.start()
        terms = [f"word{i}" for i in range(5)]
        a.home.lexicon_path.write_text("\n".join(terms) + "\n")
        self.call(a, "connect")
        self.approve(a, ["terms"])
        for dev in (b, c):
            self.call(dev, "connect")
            self.approve(dev, ["terms"])
            self.assertEqual(set(dev.home.lexicon_path.read_text().split()), set(terms))

        with patch.object(reconcile, "MAX_TOMBSTONES", 2):
            # 1. A deletes 4 > MAX_TOMBSTONES entries; B syncs and adds a new entry,
            # replacing A's Drive publication; C then syncs against B cleanly.
            self.call(a, "reset", keys=[f"term:word{i}" for i in range(4)], scope="everywhere")
            res_a = self.call(a, "sync")
            self.assertEqual(res_a["error"], "")

            b.home.lexicon_path.write_text(b.home.lexicon_path.read_text() + "Extra\n")
            res_b = self.call(b, "sync")
            self.assertEqual(res_b["error"], "")
            self.assertEqual(set(b.home.lexicon_path.read_text().split()), {"word4", "Extra"})
            pub_b = next(iter(self.google.files.values()))
            self.assertEqual(len(pub_b["deleted"]), 2)
            self.assertTrue(pub_b.get("floor"))

            res_c = self.call(c, "sync")
            self.assertEqual(res_c["error"], "")
            self.assertEqual(set(c.home.lexicon_path.read_text().split()), {"word4", "Extra"})

            # 2. B locally modifies a compacted entry and keeps its edit -> C syncs cleanly.
            a.home.lexicon_path.write_text(a.home.lexicon_path.read_text() + "alpha\nbeta\ngamma\n")
            self.call(a, "sync")
            self.call(b, "sync")
            self.call(c, "sync")
            self.call(a, "reset", keys=["term:alpha", "term:beta", "term:gamma"], scope="everywhere")
            self.call(a, "sync")
            b_lines = [line for line in b.home.lexicon_path.read_text().splitlines() if line]
            b.home.lexicon_path.write_text(
                "\n".join("Alpha" if line == "alpha" else line for line in b_lines) + "\n"
            )
            preview_b = self.call(b, "sync")["preview"]
            self.assertEqual([row["key"] for row in preview_b["changes"]], ["term:alpha"])
            res_b2 = self.call(b, "approve", preview=preview_b["id"], choices=[])
            self.assertEqual(res_b2["error"], "")
            self.assertIn("Alpha", b.home.lexicon_path.read_text())
            res_c2 = self.call(c, "sync")
            self.assertEqual(res_c2["error"], "")
            self.assertIn("Alpha", c.home.lexicon_path.read_text())
            self.assertNotIn("beta", c.home.lexicon_path.read_text())
            self.assertNotIn("gamma", c.home.lexicon_path.read_text())

            # 3. Fresh Device D re-adds a compacted entry ("delta") -> offline C syncs cleanly.
            a.home.lexicon_path.write_text(a.home.lexicon_path.read_text() + "delta\nomega\nsigma\n")
            self.call(a, "sync")
            self.call(c, "sync")
            self.call(a, "reset", keys=["term:delta", "term:omega", "term:sigma"], scope="everywhere")
            self.call(a, "sync")
            d = self.start()
            d.home.lexicon_path.write_text("delta\n")
            self.call(d, "connect")
            self.approve(d, ["terms"])
            res_c3 = self.call(c, "sync")
            self.assertEqual(res_c3["error"], "")
            self.assertIn("delta", c.home.lexicon_path.read_text())

            # 4. True missing revision (not covered by gc_floor) still raises SignInError.
            with patch.dict(c.home.sync.state["clocks"], {"term:ghost": {"unknown_dev": 999}}):
                res_err = self.call(c, "sync")
            self.assertIn("Disconnect and reconnect", res_err["error"])


class SecurityAndResilienceRegressions(unittest.TestCase):
    def test_oauth_requires_explicit_scope_and_single_callback_params(self):
        from urllib.error import HTTPError

        def bad_params_browser(url):
            params = parse_qs(urlsplit(url).query)
            redirect = params["redirect_uri"][0]
            state = params["state"][0]
            for query in (
                f"?code=one&code=two&state={state}",
                f"?code=one&state={state}&state={state}",
                f"?state={state}",
            ):
                with urlopen(redirect + query, timeout=3) as resp:
                    self.assertEqual(resp.read(), b"Invalid request.")
            with urlopen(f"{redirect}?code=ok&state={state}", timeout=3) as resp:
                self.assertEqual(resp.read(), b"Return to Flow.")
            return True

        def missing_scope_request(req):
            if req.full_url.endswith("/token"):
                return {"refresh_token": "refresh", "access_token": "access"}
            raise AssertionError("should not fetch user without scope")

        google = GoogleDrive("id", "secret", browser=bad_params_browser, request=missing_scope_request)
        with self.assertRaises(SignInError):
            google.connect(threading.Event())

    def test_photo_rejects_userinfo_port_and_malformed_urls(self):
        from unittest.mock import patch

        def request(req):
            if req.full_url.endswith("/token"):
                return {"access_token": "test"}
            return {"user": {"permissionId": "A", "photoLink": link}}

        google = GoogleDrive("id", "secret", request=request)
        with patch("flow.google_drive.build_opener") as opener:
            for link in (
                "https://user:pass@lh3.googleusercontent.com/a",
                "https://lh3.googleusercontent.com:8443/a",
                "https://evil.example#@lh3.googleusercontent.com/a",
                "https://.googleusercontent.com/a",
                "https://lh3.googleusercontent.com:badport/a",
            ):
                self.assertEqual(google.photo("A", "test"), "", link)
            opener.assert_not_called()

    def test_reconcile_handles_excluded_multi_head_and_bounds_tombstones(self):
        from unittest.mock import patch
        from flow import portable, reconcile

        state = {
            "device": "dev1",
            "excluded": ["theme"],
            "clocks": {},
            "resets": [],
        }
        remote = {"theme": ["dark", "system"]}
        clocks = {"theme": {"dev2": 1, "dev3": 1}}
        pub, conflicts, _ = reconcile.merge(
            state, {"theme": "light"}, remote, clocks, ["preferences"], []
        )
        self.assertEqual(pub["settings"]["preferences"]["theme"], "dark")
        self.assertEqual(conflicts, [])

        # Missing category still requires including it to resolve multi-head conflict.
        with self.assertRaises(SignInError):
            reconcile.merge(
                {"device": "dev1", "excluded": [], "clocks": {}, "resets": []},
                {}, {"term:foo": ["Foo", "FOO"]}, {"term:foo": {"dev2": 1, "dev3": 1}},
                ["preferences"], [],
            )

        # Missing revision message offers clear recovery guidance.
        with self.assertRaises(SignInError) as ctx:
            reconcile.merge(
                {"device": "dev1", "clocks": {"theme": {"dev2": 2}}, "resets": []},
                {"theme": "light"}, {}, {}, ["preferences"], [],
            )
        self.assertIn("Disconnect and reconnect", str(ctx.exception))

        # Bounded tombstone retention evicts oldest tombstones above MAX_TOMBSTONES.
        with patch.object(reconcile, "MAX_TOMBSTONES", 2):
            pub, _, _ = reconcile.merge(
                {"device": "dev1", "clocks": {}, "resets": []},
                {},
                {"term:a": [None], "term:b": [None], "term:c": [None]},
                {"term:a": {"d": 1}, "term:b": {"d": 5}, "term:c": {"d": 3}},
                ["terms"],
                [],
            )
        self.assertEqual(pub["deleted"], ["term:b", "term:c"])

    def test_sync_init_rejects_bad_attempt_and_survives_corrupt_state_file(self):
        from flow.sync import Sync

        device = Pumped(self)
        google = Account()
        vault = Vault()
        folder = device.folder / "sync"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "active.json").write_text(
            '{"client":"test","id":"A","label":"A@example.org","name":"Ada"}'
        )
        tmp_sync = Sync(device.home, google, vault)
        state_path = tmp_sync.path
        tmp_sync.close()

        # Corrupt <key>.json degrades to {} with error instead of raising.
        state_path.write_text("{corrupt")
        s1 = Sync(device.home, google, vault)
        self.addCleanup(s1.close)
        self.assertEqual(s1.state, {})
        self.assertTrue(s1.error)

        # Boolean or non-finite attempt is rejected cleanly.
        for bad_attempt in (True, False):
            state_path.write_text(
                __import__("json").dumps({
                    "daily": True, "categories": ["preferences"],
                    "attempt": bad_attempt, "base": {},
                })
            )
            s2 = Sync(device.home, google, vault)
            self.addCleanup(s2.close)
            self.assertEqual(s2.state, {})
            self.assertIn("schedule", s2.error.lower())

    def test_sync_tick_and_close_do_not_deadlock(self):
        from flow.sync import Sync

        device = Pumped(self)
        google = Account()
        vault = Vault()
        sync = Sync(device.home, google, vault, clock=lambda: 200000.0)
        sync.account = {"client": "test", "id": "A", "label": "A@example.org", "name": "Ada"}
        sync.state = {"daily": True, "categories": ["preferences"], "attempt": 0.0, "base": {}}
        vault[sync.key] = "private-A"

        entered = threading.Event()
        release = threading.Event()

        # Run tick in a background thread while home.api._call blocks briefly,
        # and call close() concurrently to verify no AB-BA lock inversion.
        orig_call = device.home.api._call
        def slow_call(fn):
            entered.set()
            release.wait(2.0)
            return orig_call(fn)

        device.home.api._call = slow_call
        t = threading.Thread(target=sync.tick, daemon=True)
        t.start()
        self.assertTrue(entered.wait(1.0))
        close_done = threading.Event()
        def do_close():
            sync.close()
            close_done.set()
        ct = threading.Thread(target=do_close, daemon=True)
        ct.start()
        self.assertTrue(close_done.wait(1.0))
        release.set()
        t.join(timeout=1.0)
        ct.join(timeout=1.0)

    def test_credentials_mac_and_win_hardening(self):
        import ctypes
        from unittest.mock import MagicMock, patch
        from flow import credentials

        # macOS path: UnicodeDecodeError -> OSError with numeric status, argtypes/restype cached,
        # null pointer guards before SecKeychainItemFreeContent / CFRelease.
        sec = MagicMock()
        core = MagicMock()
        sec.SecKeychainFindGenericPassword.return_value = -25293
        credentials._mac_libs.cache_clear()
        with patch.object(credentials.sys, "platform", "darwin"), \
                patch.object(credentials.c, "CDLL", side_effect=[sec, core]):
            with self.assertRaises(OSError) as ctx:
                credentials.Vault().get("acct")
            self.assertIn("-25293", str(ctx.exception))
            self.assertIsNotNone(sec.SecKeychainFindGenericPassword.argtypes)
            self.assertEqual(sec.SecKeychainFindGenericPassword.restype, ctypes.c_int32)
            sec.SecKeychainItemFreeContent.assert_not_called()
            core.CFRelease.assert_not_called()

        # UnicodeDecodeError on read becomes OSError (not ValueError).
        bad_buf = ctypes.create_string_buffer(b"\xff\xfe")
        def fill_bad(*args):
            args[-3]._obj.value = 2
            args[-2]._obj.value = ctypes.addressof(bad_buf)
            args[-1]._obj.value = 0x1234
            return 0
        sec.SecKeychainFindGenericPassword.side_effect = fill_bad
        with patch.object(credentials.sys, "platform", "darwin"):
            with self.assertRaises(OSError):
                credentials.Vault().get("acct")
            sec.SecKeychainItemFreeContent.assert_called_once()
            core.CFRelease.assert_called_once()
        credentials._mac_libs.cache_clear()

        # Windows path: CredWriteW zeroes blob in finally and includes WinError code.
        api = MagicMock()
        api.CredWriteW.return_value = 0
        credentials._win_api.cache_clear()
        with patch.object(credentials.sys, "platform", "win32"), \
                patch.object(credentials.c, "WinDLL", create=True, return_value=api), \
                patch.object(credentials.c, "get_last_error", create=True, return_value=5), \
                patch.object(credentials.c, "memset", wraps=ctypes.memset) as memset_spy:
            with self.assertRaises(OSError) as ctx:
                credentials.Vault().save("acct", "secret-token")
            self.assertIn("5", str(ctx.exception))
            memset_spy.assert_called_once()
        credentials._win_api.cache_clear()

    def test_tombstone_gc_allows_peer_sync_after_exceeding_max_tombstones(self):
        from unittest.mock import patch
        from flow import portable, reconcile

        with patch.object(reconcile, "MAX_TOMBSTONES", 2):
            # Device 1 deletes 3 terms; oldest tombstone (term:a) is compacted into floor.
            pub1, _, _ = reconcile.merge(
                {"device": "d1", "clocks": {}, "resets": []},
                {},
                {"term:a": [None], "term:b": [None], "term:c": [None]},
                {"term:a": {"d1": 1}, "term:b": {"d1": 5}, "term:c": {"d1": 3}},
                ["terms"],
                [],
            )
            self.assertEqual(pub1["deleted"], ["term:b", "term:c"])
            self.assertEqual(pub1["floor"], {"d1": 1})

            # Peer Device 2 still holds term:a in previous clocks and base/local lexicon.
            remote, clocks = reconcile.read({"f1": pub1}, portable.validate)
            pub2, conflicts, _ = reconcile.merge(
                {
                    "device": "d2",
                    "base": {"terms": ["a"]},
                    "clocks": {"term:a": {"d1": 1}, "term:b": {"d1": 5}, "term:c": {"d1": 3}},
                    "resets": [],
                },
                {"term:a": "a"},
                remote,
                clocks,
                ["terms"],
                [],
            )
            self.assertEqual(conflicts, [])
            self.assertNotIn("a", pub2["settings"]["terms"])
            # Next sync on a peer that no longer has term:a locally does not resurrect it or fail.
            remote2, clocks2 = reconcile.read({"f2": pub1}, portable.validate)
            pub3, conflicts3, _ = reconcile.merge(
                {
                    "device": "d3",
                    "clocks": {"term:a": {"d1": 1}},
                    "resets": [],
                },
                {},
                remote2,
                clocks2,
                ["terms"],
                [],
            )
            self.assertEqual(conflicts3, [])
            self.assertNotIn("term:a", pub3["deleted"])

            # True missing revision (no floor covering previous clock) still raises SignInError.
            with self.assertRaises(SignInError):
                reconcile.merge(
                    {"device": "d2", "clocks": {"term:z": {"d1": 9}}, "resets": []},
                    {},
                    remote,
                    clocks,
                    ["terms"],
                    [],
                )

    def test_connect_survives_corrupt_or_non_dict_account_state_file(self):
        import hashlib
        import json
        from flow.sync import Sync

        device = Pumped(self)
        google = Account()
        vault = Vault()
        sync = Sync(device.home, google, vault)
        key = hashlib.sha256(
            json.dumps(["test", "A", str(device.folder / "sync")]).encode()
        ).hexdigest()
        state_path = device.folder / "sync" / f"{key}.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        for bad in ("{not valid json", "[]"):
            state_path.write_text(bad, encoding="utf-8")
            sync._run({"action": "connect"})
            self.assertEqual(sync.error, "")
            self.assertEqual(sync.account["id"], "A")
            self.assertEqual(sync.state, {"categories": [], "daily": False})

    def test_sec23_disconnect_unlinks_state_file_and_revokes_token_keeping_live_files(self):
        from flow.google_drive import GoogleDrive
        from flow.sync import Sync

        a = Pumped(self)
        google = Account()
        vault = Vault()
        a.sync = a.home.sync = Sync(a.home, google, vault)
        self.addCleanup(a.sync.close)
        a.profile.save()
        a.home.lexicon_path.write_text("semir -> Samir\n", encoding="utf-8")
        a.sync._run({"action": "connect"})
        a.sync._run({"action": "approve", "choices": [], "categories": ["preferences"]})
        state_path = a.sync.path
        self.assertTrue(state_path.exists())
        revoked = []
        google.revoke = lambda tok: revoked.append(tok)
        a.sync.command({"action": "disconnect"})
        self.assertFalse(state_path.exists())
        self.assertEqual(len(revoked), 1)
        self.assertTrue(a.profile.path.exists())
        self.assertTrue(a.home.lexicon_path.exists())

        seen_reqs = []
        gd = GoogleDrive("cid", "csec", request=lambda r: seen_reqs.append(r))
        gd.revoke("refresh-tok")
        self.assertEqual(len(seen_reqs), 1)
        self.assertIn("oauth2.googleapis.com/revoke", seen_reqs[0].full_url)

    def test_sec29_authorize_listener_uses_security_headers(self):
        import urllib.request
        from flow.google_drive import _authorize

        cancel = threading.Event()
        opened = []

        def fake_browser(url):
            from urllib.parse import parse_qs, urlsplit
            q = parse_qs(urlsplit(url).query)
            redirect = q["redirect_uri"][0]
            state = q["state"][0]
            with urllib.request.urlopen(f"{redirect}?state={state}&code=auth-code-1", timeout=2) as resp:
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.headers.get("Content-Security-Policy"), "default-src 'none'; frame-ancestors 'none'")
                opened.append(resp.read())
            return True

        out = _authorize("cid", fake_browser, cancel)
        self.assertEqual(out["code"], "auth-code-1")
        self.assertEqual(opened, [b"Return to Flow."])

    def test_sec33_keychain_non_read_does_not_request_or_free_password_data(self):
        from flow import credentials
        from unittest.mock import Mock, patch

        sec = Mock()
        core = Mock()
        sec.SecKeychainFindGenericPassword.return_value = 0
        sec.SecKeychainItemDelete.return_value = 0
        with patch.object(credentials, "_mac_libs", return_value=(sec, core)):
            credentials._keychain(b"acct", "delete", None)
        args = sec.SecKeychainFindGenericPassword.call_args.args
        self.assertIsNone(args[5])
        self.assertIsNone(args[6])
        sec.SecKeychainItemFreeContent.assert_not_called()
