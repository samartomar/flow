"""One account per running core. Only local capture and apply cross the Home bridge."""
import hashlib
import json
import math
import os
import secrets
import threading
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import portable, reconcile
from .google_drive import SignInError


LOCAL_ACTIONS = {"reset", "resume", "recover", "restore", "forget"}


def _write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temp = Path(file.name)
            if os.name == "posix":
                os.fchmod(file.fileno(), 0o600)
            file.write(json.dumps(data, allow_nan=False).encode())
        temp.replace(path)
    except BaseException:
        if temp is not None:
            temp.unlink(missing_ok=True)
        raise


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
        account = _read(self.active)
        if (not isinstance(account, dict) or account.get("client") != google.client_id
                or not isinstance(account.get("id"), str)):
            account = {}
        self.account = account
        if self.account:
            try:
                state = _read(self.path)
            except (OSError, ValueError):
                state = {}
                self.error = "Could not read saved sync state. Check settings and try Sync Now."
            else:
                if not isinstance(state, dict):
                    state = {}
                    self.error = "Could not read saved sync state. Check settings and try Sync Now."
                elif state.get("daily"):
                    attempt = state.get("attempt")
                    if (state["daily"] is not True or not state.get("categories")
                            or isinstance(attempt, bool)
                            or not isinstance(attempt, (float, int))
                            or not math.isfinite(attempt)
                            or not isinstance(state.get("base"), dict)):
                        state = {}
                        self.error = "Invalid sync schedule. Check settings and try Sync Now."
            self.state = state
        else:
            self.state = {}

        self.tick()
        threading.Thread(target=self._schedule, daemon=True).start()

    def _schedule(self):
        while not self.stop.wait(60):
            self.tick()

    def tick(self):
        with self.lock:
            if (self.stop.is_set() or self.busy or self.disconnecting or self.review
                    or not self.state.get("daily")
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
        with self.lock:
            self.cancel.set()
            self.stop.set()

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError

    def _status(self):
        preview = {"preview": self.review} if self.review else {}
        return dict(**preview, available=True, busy=self.busy, account=self.account.get("label"),
                    google_name=self.account.get("name", ""),
                    error=self.error, daily=self.state.get("daily", False),
                    snapshot=bool(self.account and self.backup.exists()),
                    skipped=self.state.get("skipped", []),
                    excluded=self.state.get("excluded", []),
                    last=self.state.get("last"), categories=self.state.get("categories", []))

    def _load_photo(self):
        with self.lock:
            account = self.account
            if not account or "photo" in account or self.disconnecting or self.stop.is_set():
                return
            key = self.key
        # Optional enrichment runs on the requesting Home worker, never the session thread.
        try:
            refresh = self.vault.get(key)
            if not refresh:
                return
            photo = self.google.photo(account["id"], refresh)
            with self.lock:
                if self.account is account and not self.disconnecting and not self.stop.is_set():
                    updated = account | {"photo": photo}
                    _write(self.active, updated)
                    self.account = updated
        except Exception:
            # The account controls must work even offline or with a locked vault.
            return

    def profile(self, *, load_photo=False):
        """Header identity and sync status, without any dictionary or review data."""
        if load_photo:
            self._load_photo()
        with self.lock:
            return dict(available=True, account=self.account.get("label"), photo=self.account.get("photo"),
                        google_name=self.account.get("name"), busy=self.busy,
                        error=bool(self.error), review=bool(self.review),
                        last=self.state.get("last"), daily=self.state.get("daily", False))

    def command(self, body):
        action = body.get("action")
        pending_revoke = None
        with self.lock:
            if action == "disconnect":
                self.cancel.set()
                self.review = None
                self.error = ""
                if self.account:
                    self.disconnecting = True
                    key = self.key
                    sync_path = self.path
                    revoke_fn = getattr(self.google, "revoke", None)
                    refresh_token = None
                    if callable(revoke_fn):
                        try:
                            refresh_token = self.vault.get(key)
                        except Exception:
                            refresh_token = None
                    try:
                        try:
                            self.vault.delete(key)
                        except (KeyError, FileNotFoundError):
                            pass
                        _write(self.active, {})
                        sync_path.unlink(missing_ok=True)
                        self.account = self.state = {}
                        self.disconnecting = False
                    except Exception:
                        self.error = "Cannot clear credentials. Unlock your account and disconnect again."
                    if not self.disconnecting and refresh_token and callable(revoke_fn):
                        pending_revoke = (revoke_fn, refresh_token)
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
                   action in LOCAL_ACTIONS | {"sync", "approve"} and self.account)):
                self.busy = True
                self.error = ""
                self.cancel = threading.Event()
                threading.Thread(target=self._run, args=(body,), daemon=True).start()
            result = self._status()
            base = self.state.get("base")
            resets = self.state.get("resets", [])
            stopped = self.stop.is_set()
        if pending_revoke is not None:
            revoke_fn, refresh_token = pending_revoke
            try:
                revoke_fn(refresh_token)
            except Exception:
                pass
        if result["categories"] and not result["busy"] and not stopped:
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
                identity, label, name, refresh = self.google.connect(self.cancel)
                with self.lock:
                    self.check()
                    self.account = dict(client=self.google.client_id, id=identity, label=label, name=name)
                    try:
                        try:
                            state = _read(self.path)
                        except (OSError, ValueError):
                            state = {}
                        if not isinstance(state, dict):
                            state = {}
                        self.state = state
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
            elif body["action"] in LOCAL_ACTIONS:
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

    @property
    def backup(self):
        return self.folder / (self.key + ".import.json")

    def recover(self, body):
        def prepare(keys):
            self._save(resets=sorted(set(self.state.get("resets", [])) - set(keys)), daily=False)

        return portable.recover(self.home.profile, self.home.lexicon_path, self.backup, body, prepare)

    def _local(self, body, generation):
        with self.lock:
            self.check()
            if generation is not self.cancel or not self.busy:
                return
            review, self.review = self.review, None
            if body["action"] in ("recover", "restore", "forget"):
                if body["action"] == "forget":
                    self.backup.unlink(missing_ok=True)
                elif body["action"] == "recover":
                    result = self.recover(body)
                    if result["available"]:
                        self.review = dict(id=secrets.token_hex(16), recovery=True, **result)
                elif review and review.get("recovery") and review["id"] == body.get("preview"):
                    reviewed = {k: v for k, v in review.items() if k not in ("id", "recovery")}
                    self.recover(dict(action="restore", reviewed=reviewed))
                else:
                    raise SignInError("Settings changed. Preview recovery again.")
                return
            categories = self.state.get("categories", [])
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
            previous = self.state
            self._save(excluded=sorted(excluded), resets=sorted(resets))
            try:
                self._apply(current, dict.fromkeys(keys))
            except (ValueError, OSError):
                self._save(excluded=previous.get("excluded", []), resets=previous.get("resets", []))
                raise

    def _apply(self, current, values):
        settings = {key: portable.DEFAULTS.get(key) if value is None else value
                    for key, value in values.items()}
        document = portable.document(settings)
        changes = self.compare(document)
        remove = [key for key, value in settings.items() if value is None and key in portable.flatten(current)]
        portable.apply_with_backup(self.home.profile, self.home.lexicon_path, document,
                                   [row["key"] for row in changes], self.backup, remove=remove)

    def capture(self, categories):
        return portable.export(self.home.profile, self.home.lexicon_path, categories)

    def compare(self, document):
        review = portable.preview(self.home.profile, self.home.lexicon_path, document)
        if review["skipped"]:
            raise ValueError("Unsupported settings")
        return review["changes"]

    def commit(self, expected, categories, document, clocks, device, skipped):
        with self.lock:
            self.check()
            values = portable.flatten(document["settings"]) | dict.fromkeys(document["deleted"])
            eligible = lambda key: (
                portable.category(key) in categories
                and key not in self.state.get("excluded", [])
                and (key not in portable.FIELDS or key in expected.get("preferences", {}))
            )
            active = {key: clock for key, clock in clocks.items() if eligible(key)}
            removed_by_gc = {
                key for key in (set(self.state.get("clocks", {})) | set(self.state.get("resets", [])))
                if key not in values and eligible(key)
            }
            self._apply(expected, {key: values[key] for key in active} | dict.fromkeys(removed_by_gc))
            now = self.clock()
            self._save(categories=categories, base=self.capture(categories), clocks=active,
                       resets=sorted(set(self.state.get("resets", [])) - active.keys() - removed_by_gc),
                       device=device, pending={}, skipped=skipped, last=now, attempt=now)
            self.review = None

    def _publish(self, drive, files, updated, device, unchanged):
        """Verify a successor before retiring its inputs. Retry if Drive changed."""
        if drive.list() != files:
            return None
        if updated not in files.values():
            pending = self.state.get("pending", {})
            if pending.get("publication") == updated:
                key = pending["id"]
            else:
                key = drive.reserve()
                with self.lock:
                    self.check()
                    self._save(device=device, pending=dict(id=key, publication=updated))
            self.home.api._call(unchanged)
            self.check()
            drive.create(key, updated)
            if drive.list() != files | {key: updated}:
                return None
        else:
            key = next(k for k, v in files.items() if v == updated)
        for old in files:
            if old != key:
                self.check()
                drive.remove(old)
        return key

    def _sync(self, drive, body):
        with self.lock:
            self.check()
            review, self.review = self.review, None
            state = self.state
        approving = body["action"] == "approve"
        if approving and (not review or review.get("recovery") or body.get("preview") != review["id"]):
            raise SignInError("Preview expired. Review again with Sync Now.")
        categories = review["categories"] if approving else body.get("categories", state.get("categories", []))
        if not isinstance(categories, list) or not categories:
            raise SignInError("Choose categories first.")
        choices = body.get("choices", []) if approving else []
        for _ in range(4):
            files = drive.list()

            remote, clocks = reconcile.read(files, portable.validate)
            unsupported = {}
            if "preferences" in categories:
                for key, alternatives in remote.items():
                    if key in portable.FIELDS:
                        for value in alternatives:
                            if value is not None:
                                unsupported.update(portable.validate(portable.document({key: value})))
            skipped = list(unsupported.values())
            enabled = categories
            if not portable.dictionary_enabled(self.home.lexicon_path) and set(categories) - {"preferences"}:
                enabled = [c for c in categories if c == "preferences"]
                skipped.append("Dictionary disabled on this device.")

            def inspect():
                with self.lock:
                    self.check()
                    return self.state, self.capture(categories)

            state, local = self.home.api._call(inspect)
            if "preferences" in categories:
                for field in portable.FIELDS:
                    if field not in local["preferences"] and field not in unsupported:
                        skipped.append(f"{field} uses a custom or unsupported selection and stays local.")
            working = state | {"excluded": [*state.get("excluded", []), *unsupported]}
            updated, changes, device = reconcile.merge(
                working, portable.flatten(local), remote, clocks, enabled, choices)
            portable.validate(updated["settings"])
            if len(json.dumps(updated).encode()) > 1024 * 1024:
                raise SignInError("The Drive copy is too large. Export your settings locally.")
            resets = state.get("resets", [])

            def unchanged():
                self.check()
                if self.state.get("resets", []) != resets or self.capture(categories) != local:
                    raise SignInError("Local changes pending. Review again with Sync Now.")

            fingerprint = reconcile.digest(files)
            if approving:
                if review["resets"] != resets or review["local"] != local or review["files"] != fingerprint:
                    raise SignInError("Settings changed. Review again with Sync Now.")
                if not isinstance(choices, list) or set(choices) - {row["choice"] for row in changes}:
                    raise ValueError("Invalid choices")
            elif categories != state.get("categories", []) or changes:
                with self.lock:
                    self.check()
                    self.review = dict(id=secrets.token_hex(16), files=fingerprint, resets=resets, categories=categories,
                                       local=local, changes=changes, skipped=skipped, remote=portable.document(
                                           {k: v[0] for k, v in remote.items()}, categories))
                return

            key = self._publish(drive, files, updated, device, unchanged)
            if key is None:
                continue
            compacted = reconcile.compact_retired(updated)
            if compacted is not updated:
                if self._publish(drive, {key: updated}, compacted, device, unchanged) is None:
                    continue
                updated = compacted
            break
        else:
            raise SignInError("Drive is changing. Try Sync Now again.")
        generation = self.cancel

        def apply():
            with self.lock:
                if self.busy and generation is self.cancel:
                    unchanged()
                    active = {k: v for k, v in updated["clocks"].items()
                              if k not in unsupported and portable.category(k) in enabled}
                    self.commit(local, categories, updated, active, device, skipped)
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
