"""One account per running core. Only local capture and apply cross the Home bridge."""
import hashlib
import json
import secrets
import threading
import time
from tempfile import NamedTemporaryFile

from . import portable
from .google_drive import SignInError


def _write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = path.parent / file.name
        file.write(json.dumps(data).encode())
    temp.replace(path)


def _read(path):
    try:
        return portable.loads(path.read_text(encoding="utf8"))
    except FileNotFoundError:
        return {}


class Sync:
    def __init__(self, home, google, vault, clock=time.time):
        self.home, self.google, self.vault, self.clock = home, google, vault, clock
        self.folder = home.profile.path.parent / "sync"
        self.active = self.folder / "active.json"
        self.lock = threading.RLock()
        self.busy = False
        self.disconnecting = False
        self.cancel = threading.Event()
        self.stop = threading.Event()
        self.error = ""
        self.review = None
        self.account = _read(self.active)
        if self.account.get("client") != google.client_id:
            self.account = {}
        self.state = _read(self.path) if self.account else {}
        if self.state.get("daily") and (
                self.state["daily"] is not True or not self.state.get("categories")
                or not isinstance(self.state.get("attempt"), (float, int))
                or not isinstance(self.state.get("base"), dict)):
            raise ValueError("Invalid sync schedule")

        self.tick()
        threading.Thread(target=self._schedule, daemon=True).start()

    def _schedule(self):
        while not self.stop.wait(60):
            self.tick()

    def tick(self):
        with self.lock:
            if (self.stop.is_set() or self.busy or self.review or not self.state.get("daily")
                    or self.clock() < self.state["attempt"] + 86400):
                return
            try:
                self._save(attempt=self.clock())
            except OSError:
                self.error = "Cannot save the schedule. Check disk access."
                return
            self.command({"action": "sync"})

    def _save(self, **changes):
        state = self.state | changes
        _write(self.path, state)
        self.state = state

    @property
    def key(self):
        source = [self.google.client_id, self.account["id"], str(self.folder)]
        return hashlib.sha256(json.dumps(source).encode()).hexdigest()

    @property
    def path(self):
        return self.folder / (self.key + ".json")

    def close(self):
        self.cancel.set()
        self.stop.set()

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError

    def _status(self):
        preview = {"preview": self.review} if self.review else {}
        return dict(**preview, available=True, busy=self.busy, account=self.account.get("label"),
                    error=self.error, daily=self.state.get("daily", False),
                    last=self.state.get("last"), categories=self.state.get("categories", []))

    def command(self, body):
        action = body.get("action")
        with self.lock:
            if action == "disconnect":
                self.cancel.set()
                self.review = None
                self.error = ""
                if self.account:
                    self.disconnecting = True
                    self.state = {}
                    try:
                        _write(self.active, {})
                        self.vault.delete(self.key)
                        self.account = self.state = {}
                        self.disconnecting = False
                    except Exception:
                        self.error = "Cannot clear credentials. Unlock your account and disconnect again."
            elif self.disconnecting:
                return self._status()
            elif action == "daily" and not self.busy and self.state.get("categories"):
                try:
                    self._save(daily=body.get("enabled") is True)
                except OSError:
                    self.error = "Cannot save the schedule. Check disk access."
            elif action == "cancel":
                self.cancel.set()
                self.review = None
            elif (not self.busy and not self.stop.is_set() and
                  (action == "connect" and not self.account or
                   action in ("sync", "approve") and self.account)):
                self.busy = True
                self.error = ""
                self.cancel = threading.Event()
                threading.Thread(target=self._run, args=(body,), daemon=True).start()
            result = self._status()
            base = self.state.get("base")
        if result["categories"] and not result["busy"]:
            try:
                local = self.home.api._call(lambda: self.capture(result["categories"]))
                result["pending"] = local != base
            except Exception:
                result["pending"] = True
        return result

    def _run(self, body):
        error = ""
        try:
            if body["action"] == "connect":
                identity, label, refresh = self.google.connect(self.cancel)
                with self.lock:
                    self.check()
                    self.account = dict(client=self.google.client_id, id=identity, label=label)
                    try:
                        self.state = _read(self.path)
                        self.state.update(categories=[], daily=False)
                        _write(self.path, self.state)
                        self.vault.save(self.key, refresh)
                        try:
                            _write(self.active, self.account)
                        except OSError:
                            self.vault.delete(self.key)
                            raise
                    except Exception:
                        self.account = self.state = {}
                        raise SignInError("Cannot save sign-in. Check credential storage and disk access.") from None
            else:
                with self.lock:
                    self.check()
                    identity, key = self.account["id"], self.key
                refresh = self.vault.get(key)
                if not refresh:
                    raise SignInError("Access expired. Disconnect and reconnect to Google.")
                drive = self.google.open(identity, refresh)
                self.check()
                self._sync(drive, body)
        except SignInError as exc:
            error = str(exc)
        except ValueError:
            error = "Check the settings format and dictionary size before retrying."
        except Exception:
            error = "Could not sync. Check your connection and storage, then try Sync Now."
        finally:
            with self.lock:
                if not self.cancel.is_set():
                    self.error = error
                self.busy = False

    def capture(self, categories):
        return portable.export(self.home.profile, self.home.lexicon_path, categories)

    def compare(self, document):
        review = portable.preview(self.home.profile, self.home.lexicon_path, document)
        if review["skipped"]:
            raise ValueError("Unsupported settings")
        return review["changes"]

    def commit(self, expected, categories, document):
        with self.lock:
            self.check()
            if self.capture(categories) != expected:
                raise SignInError("Local changes pending. Review again with Sync Now.")
            changes = self.compare(document)
            if changes:
                portable.apply(self.home.profile, self.home.lexicon_path, document,
                               [row["key"] for row in changes])
            now = self.clock()
            self._save(categories=categories, base=document, last=now, attempt=now)
            self.review = None

    def _sync(self, drive, body):
        with self.lock:
            self.check()
            review, self.review = self.review, None
            state = self.state
        approving = body["action"] == "approve"
        if approving and (not review or body.get("preview") != review["id"]):
            raise SignInError("Preview expired. Review again with Sync Now.")
        categories = review["categories"] if approving else body.get("categories", state["categories"])
        if not isinstance(categories, list) or not categories:
            raise SignInError("Choose categories first.")
        files = drive.list()
        if len(files) > 1:
            raise SignInError("Multiple Drive copies. Sync paused for review.")
        full = next(iter(files.values()), {"version": 1})

        def inspect():
            self.check()
            self.compare(full)
            remote = _select(full, categories)
            return self.capture(categories), remote, self.compare(remote)

        local, remote, changes = self.home.api._call(inspect)
        if approving:
            if review["local"] != local or review["remote"] != remote or review["files"] != list(files):
                raise SignInError("Settings changed. Review again with Sync Now.")
            chosen = body.get("choices", [])
            if not isinstance(chosen, list) or set(chosen) - {row["key"] for row in changes}:
                raise ValueError("Invalid choices")
            result = _combine(local, remote, chosen)
        elif categories != state["categories"]:
            with self.lock:
                self.check()
                self.review = dict(id=secrets.token_hex(16), files=list(files), categories=categories,
                                   local=local, remote=remote, changes=changes)
            return
        elif local == state["base"] and files:
            result = remote
        elif remote == state["base"] or local == remote:
            result = local
        else:
            raise SignInError("Both copies changed. Sync paused for review.")

        if result != remote:
            updated = full | result
            self.home.api._call(lambda: self.compare(updated))
            key = drive.reserve()
            if drive.list() != files:
                raise SignInError("Drive changed. Review again with Sync Now.")
            self.check()
            drive.create(key, updated)
            if drive.list() != files | {key: updated}:
                raise SignInError("Concurrent publication. Both copies kept for review.")
            for old in files:
                self.check()
                drive.remove(old)
        elif drive.list() != files:
            raise SignInError("Drive changed. Review again with Sync Now.")
        # The bridge can run an already timed-out request after a new sign-in.
        generation = self.cancel

        def apply():
            with self.lock:
                if self.busy and generation is self.cancel:
                    self.commit(local, categories, result)
        self.home.api._call(apply)


def _select(document, categories):
    return {k: v for k, v in document.items() if k == "version" or k in categories}


def _combine(local, remote, chosen):
    """First approval keeps distinct entries on both sides."""
    result = local.copy()
    if "preferences" in local:
        prefs = local["preferences"].copy()
        for key, value in remote.get("preferences", {}).items():
            if key not in prefs or key in chosen:
                prefs[key] = value
        result["preferences"] = prefs
    for category, prefix in (("terms", "term:"), ("pairs", "pair:")):
        if category in local:
            entries = {}
            for entry in local[category] + remote.get(category, []):
                key = prefix + (entry if category == "terms" else entry[0]).lower()
                if key not in entries or key in chosen:
                    entries[key] = entry
            result[category] = list(entries.values())
    return result


def start(home):
    """Missing or damaged optional configuration cannot block local dictation."""
    from pathlib import Path
    from .credentials import Vault
    from .google_drive import GoogleDrive

    home.sync = None
    try:
        config = home.profile.path.parent / "google-desktop.json"
        if not config.exists():
            config = Path(__file__).with_name("google-desktop.json")
        client = _read(config)["installed"]
        if client["client_id"] and client["client_secret"]:
            google = GoogleDrive(client["client_id"], client["client_secret"])
            home.sync = Sync(home, google, Vault())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
