"""One account per running core. Only local capture and apply cross the Home bridge."""
import hashlib
import json
import secrets
import threading
import time
from tempfile import NamedTemporaryFile

from . import portable, reconcile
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
                    snapshot=bool(self.state.get("snapshot")),
                    excluded=self.state.get("excluded", []),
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
                   action in ("sync", "approve", "reset", "resume", "recover", "restore", "forget") and self.account)):
                self.busy = True
                self.error = ""
                self.cancel = threading.Event()
                threading.Thread(target=self._run, args=(body,), daemon=True).start()
            result = self._status()
            base = self.state.get("base")
            resets = self.state.get("resets", [])
        if result["categories"] and not result["busy"]:
            try:
                local = self.home.api._call(lambda: self.capture(result["categories"]))
                saved = portable.flatten(base)
                result["pending"] = bool(resets) or any(
                    value != saved.get(key) and key not in result["excluded"]
                    for key, value in portable.flatten(local).items())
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
            elif body["action"] in ("reset", "resume", "recover", "restore", "forget"):
                generation = self.cancel
                self.home.api._call(lambda: self._local(body, generation))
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

    def removed(self, key):
        """Only an explicit removal can publish a missing entry as a deletion."""
        with self.lock:
            if (portable.category(key) in self.state.get("categories", [])
                    and key not in self.state.get("excluded", [])):
                self._save(resets=sorted(set(self.state.get("resets", [])) | {key}))

    def _local(self, body, generation):
        with self.lock:
            self.check()
            if generation is not self.cancel or not self.busy:
                return
            review, self.review = self.review, None
            if body["action"] == "forget":
                self._save(snapshot=None)
                return
            if body["action"] in ("recover", "restore"):
                snapshot = self.state["snapshot"]
                saved = snapshot["settings"]
                if snapshot["checksum"] != reconcile.digest(saved):
                    raise ValueError("Invalid backup")
                changes = self.compare(saved)
                categories = [group for group in portable.CATEGORIES if group in saved]
                current = self.capture(categories)
                values = portable.flatten(saved)
                for key, value in portable.flatten(current).items():
                    if key not in values and key not in portable.FIELDS:
                        values[key] = None
                        changes.append(dict(key=key, local=value, incoming=None))
                if body["action"] == "recover":
                    self.review = dict(id=secrets.token_hex(16), recovery=True,
                                       local=current, remote=saved, changes=changes)
                elif (review and review.get("recovery") and review["id"] == body.get("preview")
                      and review["local"] == current and review["remote"] == saved):
                    self._apply(current, values)
                    self._save(resets=[], daily=False)
                else:
                    raise SignInError("Settings changed. Preview recovery again.")
                return
            categories = self.state["categories"]
            current = self.capture(categories)
            values = portable.flatten(current)
            keys = set(body["keys"])
            excluded = set(self.state.get("excluded", []))
            resets = set(self.state.get("resets", [])) - keys
            if body["action"] == "resume":
                if not keys <= excluded:
                    raise ValueError("Invalid selection")
                base = portable.flatten(self.state["base"])
                for key in keys:
                    base[key] = values.get(key)
                self._save(excluded=sorted(excluded - keys), base=portable.document(base, categories),
                           clocks=self.state["clocks"] | {key: {} for key in keys})
                return
            if not keys or not keys <= values.keys() or body["scope"] not in ("local", "everywhere"):
                raise ValueError("Invalid reset")
            if body["scope"] == "local":
                excluded.update(keys)
            else:
                excluded.difference_update(keys)
                resets.update(keys)
            self._apply(current, dict.fromkeys(keys))
            self._save(excluded=sorted(excluded), resets=sorted(resets))

    def _apply(self, current, values):
        settings = {key: portable.DEFAULTS.get(key) if value is None else value
                    for key, value in values.items()}
        document = portable.document(settings)
        changes = self.compare(document)
        remove = [key for key, value in settings.items() if value is None and key in portable.flatten(current)]
        if changes or remove:
            previous = self.state.get("snapshot")
            self._save(snapshot=dict(settings=current, checksum=reconcile.digest(current)))
            try:
                portable.apply(self.home.profile, self.home.lexicon_path, document,
                               [row["key"] for row in changes], remove=remove)
            except (ValueError, OSError):
                self._save(snapshot=previous)
                raise

    def capture(self, categories):
        return portable.export(self.home.profile, self.home.lexicon_path, categories)

    def compare(self, document):
        review = portable.preview(self.home.profile, self.home.lexicon_path, document)
        if review["skipped"]:
            raise ValueError("Unsupported settings")
        return review["changes"]

    def commit(self, expected, categories, document, clocks, device):
        with self.lock:
            self.check()
            if self.capture(categories) != expected:
                raise SignInError("Local changes pending. Review again with Sync Now.")
            values = portable.flatten(document["settings"]) | dict.fromkeys(document["deleted"])
            active = {key: clock for key, clock in clocks.items()
                      if portable.category(key) in categories and key not in self.state.get("excluded", [])
                      and (key not in portable.FIELDS or key in expected.get("preferences", {}))}
            self._apply(expected, {key: values[key] for key in active})
            now = self.clock()
            self._save(categories=categories, base=self.capture(categories), clocks=active,
                       resets=sorted(set(self.state.get("resets", [])) - active.keys()),
                       device=device, pending={}, last=now, attempt=now)
            self.review = None

    def _sync(self, drive, body):
        with self.lock:
            self.check()
            review, self.review = self.review, None
            state = self.state
        approving = body["action"] == "approve"
        if approving and (not review or review.get("recovery") or body.get("preview") != review["id"]):
            raise SignInError("Preview expired. Review again with Sync Now.")
        categories = review["categories"] if approving else body.get("categories", state["categories"])
        if not isinstance(categories, list) or not categories:
            raise SignInError("Choose categories first.")
        choices = body.get("choices", []) if approving else []
        for _ in range(4):
            files = drive.list()

            def inspect():
                self.check()
                local = self.capture(categories)
                remote, clocks = reconcile.read(files, self.compare)
                updated, changes, device = reconcile.merge(
                    state, portable.flatten(local), remote, clocks, categories, choices)
                self.compare(updated["settings"])
                if len(json.dumps(updated).encode()) > 1024 * 1024:
                    raise SignInError("The Drive copy is too large. Export your settings locally.")
                return local, remote, updated, changes, device

            local, remote, updated, changes, device = self.home.api._call(inspect)
            fingerprint = reconcile.digest(files)
            if approving:
                if review["local"] != local or review["files"] != fingerprint:
                    raise SignInError("Settings changed. Review again with Sync Now.")
                if not isinstance(choices, list) or set(choices) - {row["choice"] for row in changes}:
                    raise ValueError("Invalid choices")
            elif categories != state["categories"] or changes:
                with self.lock:
                    self.check()
                    self.review = dict(id=secrets.token_hex(16), files=fingerprint, categories=categories,
                                       local=local, changes=changes, remote=portable.document(
                                           {k: v[0] for k, v in remote.items()}, categories))
                return

            if drive.list() != files:
                continue
            if updated not in files.values():
                pending = state.get("pending", {})
                if pending.get("publication") == updated:
                    key = pending["id"]
                else:
                    key = drive.reserve()
                    with self.lock:
                        self.check()
                        self._save(device=device, pending=dict(id=key, publication=updated))
                        state = self.state
                if self.home.api._call(lambda: self.capture(categories)) != local:
                    raise SignInError("Local changes pending. Review again with Sync Now.")
                self.check()
                drive.create(key, updated)
                if drive.list() != files | {key: updated}:
                    continue
            else:
                key = next(k for k, v in files.items() if v == updated)
            for old in files:
                if old != key:
                    self.check()
                    drive.remove(old)
            break
        else:
            raise SignInError("Drive is changing. Try Sync Now again.")
        generation = self.cancel

        def apply():
            with self.lock:
                if self.busy and generation is self.cancel:
                    self.commit(local, categories, updated, updated["clocks"], device)
        self.home.api._call(apply)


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
