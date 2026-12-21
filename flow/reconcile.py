"""Each immutable Drive publication carries a vector clock per portable entry."""
import hashlib
import json
import secrets

from . import portable
from .google_drive import SignInError

MAX_TOMBSTONES = 512


class Revisions(dict):
    """Per-key vector clocks plus the compacted tombstone floor from Drive."""

    def __init__(self, mapping=(), floor=None, live=()):
        super().__init__(mapping)
        self.floor = dict(floor or {})
        self.live = set(live)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def publication(values, clocks, floor=None):
    data = dict(version=1, settings=portable.document(dict(sorted(values.items()))), clocks=clocks,
                deleted=sorted(k for k, v in values.items() if v is None))
    if floor:
        data["floor"] = floor
    return data | {"checksum": digest(data)}


def _join(clocks):
    result = {}
    for clock in clocks:
        for device, counter in clock.items():
            result[device] = max(result.get(device, 0), counter)
    return result


def read(files, validate):
    """Discard only dominated revisions. Concurrent children remain alternatives."""
    entries = {}
    floors = []
    live = set()
    for _, file in sorted(files.items()):
        if not isinstance(file, dict) or "checksum" not in file:
            raise ValueError("Invalid publication")
        data = file.copy()
        if data.pop("checksum") != digest(data):
            raise ValueError("Corrupt publication")
        validate(data["settings"])
        values = portable.flatten(data["settings"])
        live.update(values)
        values.update(dict.fromkeys(data["deleted"]))
        clocks = data["clocks"]
        floor = data.get("floor")
        if floor is not None:
            if not isinstance(floor, dict) or not floor or any(
                    not isinstance(dev, str) or not dev or type(n) is not int or n < 1
                    for dev, n in floor.items()):
                raise ValueError("Invalid publication")
            floors.append((floor, clocks))
        if (values.keys() != clocks.keys() or publication(values, clocks, floor) != file
                or type(data["version"]) is not int):
            raise ValueError("Invalid publication")
        for key, value in values.items():
            clock = clocks[key]
            if not isinstance(clock, dict) or not clock or any(
                    not isinstance(dev, str) or not dev or type(n) is not int or n < 1
                    for dev, n in clock.items()):
                raise ValueError("Missing revision")
            entries.setdefault(key, []).append((value, clock))

    alternatives, revisions = {}, {}
    for key, versions in entries.items():
        heads = []
        possible_reset = False
        for value, clock in versions:
            if any(other != clock and _join([clock, other]) == other for _, other in versions):
                continue
            # A delayed writer (or a pre-upgrade interrupted sync) can bring
            # back a live head after its tombstone was compacted. A floor is
            # shared across keys, so it warrants review, never silent deletion.
            if value is not None and any(
                    key not in known and _join([clock, floor]) == floor for floor, known in floors):
                possible_reset = True
            if value not in heads:
                heads.append(value)
        if possible_reset and None not in heads:
            heads.insert(0, None)
        alternatives[key] = heads
        revisions[key] = _join(c for _, c in versions)
    return alternatives, Revisions(revisions, _join(floor for floor, _ in floors), live)


def merge(state, local, remote, clocks, categories, choices):
    base = portable.flatten(state.get("base", {}))
    previous = state.get("clocks", {})
    for key in state.get("resets", []):
        if portable.category(key) in categories and local.get(key) == portable.DEFAULTS.get(key):
            local[key] = None
    device = state.get("device") or secrets.token_hex(16)
    gc_floor = dict(getattr(clocks, "floor", {}) or {})
    values, conflicts = {}, []
    for key in dict.fromkeys([*local, *remote, *previous]):
        options = remote.get(key, [])
        revision = clocks.get(key, {})
        effective = _join([revision, gc_floor]) if gc_floor else revision
        if key in previous and _join([previous[key], effective]) != effective:
            raise SignInError(
                "Drive is missing an older sync revision. Disconnect and reconnect to Google to resync."
            )
        compacted = bool(key in previous and not revision and gc_floor)
        if (portable.category(key) not in categories or key in state.get("excluded", [])
                or key in portable.FIELDS and key not in local):
            if len(options) > 1 and None in options:
                raise SignInError("Resume syncing the conflicting entry and include its category to review the reset.")
            if portable.category(key) not in categories and len(options) > 1:
                raise SignInError("Include the conflicting category to review all Drive copies.")
            if options:
                values[key] = options[0]
            continue
        if compacted:
            options = [None]
        changed = key in local and (key in state.get("resets", []) or
                                    key not in previous or local[key] != base.get(key))
        if changed and previous.get(key) == revision and len(options) <= 1:
            options = []
        value = local.get(key) if changed or not options else options[0]
        others = [option for option in options if option != value]
        for index, alternative in enumerate(others):
            token = key if len(others) == 1 else f"{index}:{key}"
            conflicts.append(dict(key=key, choice=token, local=value, incoming=alternative))
        selected = [row for row in conflicts if row["key"] == key and row["choice"] in choices]
        if len(selected) > 1:
            raise SignInError("Choose only one Drive value per entry.")
        if selected:
            value = selected[0]["incoming"]
        if value is None and not options and key not in local:
            continue
        if compacted and value is None:
            continue
        values[key] = value
        if remote.get(key) != [value]:
            base_rev = _join([previous[key], revision]) if compacted else revision
            clocks[key] = base_rev | {device: base_rev.get(device, 0) + 1}
    # A predecessor may remain visible after create (lost response, crash or
    # concurrent writer). Keep its deletions explicit until it has been retired.
    return _compact(values, clocks, gc_floor, getattr(clocks, "live", ())), conflicts, device


def compact_retired(file):
    """Once only the successor remains, no predecessor needs its tombstones."""
    if len(file["deleted"]) <= MAX_TOMBSTONES:
        return file
    values = portable.flatten(file["settings"]) | dict.fromkeys(file["deleted"])
    return _compact(values, file["clocks"].copy(), file.get("floor", {}), ())


def _compact(values, clocks, gc_floor, live):
    tombstones = [k for k, v in values.items() if v is None]
    if len(tombstones) > MAX_TOMBSTONES:
        evictable = sorted(
            (key for key in tombstones if key not in live),
            key=lambda k: (sum(clocks.get(k, {}).values()), k),
        )
        excess = len(tombstones) - MAX_TOMBSTONES
        for doomed in evictable[:excess]:
            values.pop(doomed, None)
            doomed_clock = clocks.pop(doomed, None)
            if doomed_clock:
                gc_floor = _join([gc_floor, doomed_clock])
    return publication(values, clocks, gc_floor)
