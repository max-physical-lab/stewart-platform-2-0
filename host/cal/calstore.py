"""CalStore: the one writer of the calibration file (stdlib only; host.cal.calib is imported inside functions, never at module level).

Every write is read -> change the keys the actor owns -> write back, under an flock, as a new `rev` with a gzip snapshot (host/cal/calhist.py), so a
section somebody else wrote (bring-up's `can`, `homing`, ...) is never lost, a stale writer is told who changed what (`Conflict`), and any rev
can be read back or restored. Reading (`read`, `history`, ...) creates nothing: the lock file and the history directory appear on the first write."""

from __future__ import annotations

import json
import math
import os
import socket
import sys
import uuid
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any

from . import calhist
from .calhist import Entry, canonical
from core import durable, owner
from core.paths import calibration_path
from ..link.calmodel import CalibrationError
from ..link.calmodel import validate

# How long a caller waits for the calhist lock (lock_timeout) when a writer holds it. CalStore.update, fullsync on, 100 updates per run,
# 2026-12-01 on oscar: at load ~110 (4 runs) median 14 ms, p99 39–66 ms, max 48–143 ms; at load 1.5 (1 run) median 10 ms, p99 16 ms,
# max 17 ms. The old 0.05 s is under the loaded p99; 0.25 s is ~4× the worst loaded p99 and ~1.7× the worst loaded max. A waiter waits
# only while the lock is held (a free lock is taken at once). Who waits for how long: caltrim's worker and the crank rig's trim and current
# under the runner lock (the check and the save are one step: correctness over tick latency) use LOCK_WAIT_S, so the 1 kHz tick may wait
# that long for a contended calhist lock; calwrites.zero_apply's store write under the tick's lock uses 0.05 s (a contended lock is refused,
# not waited on; its measured stall is in calwrites.zero_apply); the CLI uses the default.
LOCK_WAIT_S = 0.25
HOST_KEYS = ("legmap", "sign", "turns", "zero", "current_ma")
STORE_KEYS = ("rev", "write", "host_writes", "geom")  # (the store's own: an actor's change to `geom` is counted, see update)
_CREATED = {*HOST_KEYS, "meta", "version"}  # (what a first version of the file may set)
# actor prefix -> the top-level keys that actor may change (longest prefix wins; None = all but _DENY)
ACTOR_KEYS: dict[str, frozenset[str] | None] = {
    "host:save": frozenset({*HOST_KEYS, "meta", "version"}),  # a whole host calibration as a test seed (tests/calfixtures.py seed_cal)
    "host:rezero": frozenset({"turns", "zero", "pending", "last_abort", "trim_pending", "zeros"}),
    "host:reconcile": frozenset({"turns", "zero", "pending", "last_abort", "trim_pending", "zeros"}),  # (trim_pending: commit folds it, as rezero does)
    "host:zerocheck": frozenset({"zeros"}),  # the still that verifies a re-zero (host/calrun/zerocheck.py): its own key, no other
    "host:trim": frozenset({"zero", "trim_pending"}),
    "host:current": frozenset({"current_ma"}),
    "bringup:": None,
    "calrun:validate": frozenset({"validate"}),  # the sim-vs-real gate (ident/validate.py): its own section, no host key
    "cal:restamp": frozenset({"geom"}),
    "cal:trim-discard": frozenset({"trim_pending"}),
    "cal:restore": None,
    "adopt": None,
    # the vision fit's writers, each for its own sections only
    "boardcal:lens": frozenset({"lens", "steps"}),
    "boardcal:selfcal": frozenset({"board", "steps"}),
    "skipwatch:baseline": frozenset({"board", "steps"}),
    "import:skip-baseline": frozenset({"lens", "board", "steps"}),
    "vision:tau": frozenset({"camera"}),  # the camera's time offset τ (host/camera/visioncal.py measure_tau): its own section
    "ident:geom": frozenset({"sense", "mech", "geomfit"}),  # the geometric identification (host/cal/geomfit.py, geomstore.py): its own sections
}
_DENY = {"bringup:": frozenset({"pending", "trim_pending"})}  # bring-up writes its own sections, host keys and meta only
_PARTIAL_OK = ("bringup:", "cal:restore", "adopt", "boardcal:", "skipwatch:", "import:", "vision:", "ident:geom")  # (a bring-up file lacks some of legmap/sign/turns/zero until its steps ran; the vision fits run before them too)


class Conflict(RuntimeError):
    """kind: "rev" (another writer changed what this one guards), "locked" (the lock stayed taken), "foreign" (the file was rewritten by a
    program that does not know the store), "journal" (a pending operation is in the way, or is not the one named), "held" (a hub holds the
    serial port and this process is not the hub nor its job: the calibration the hub has in memory would go stale), "busy" (a publish kept racing the running zero)."""

    def __init__(self, msg: str, kind: str, have_rev: int | None = None, want_rev: int | None = None, keys: Iterable[str] = (), by: str | None = None):
        super().__init__(msg)
        self.kind, self.have_rev, self.want_rev, self.keys, self.by = kind, have_rev, want_rev, tuple(keys), by


class ForeignWrite(Conflict):
    """The live file has no `rev` but its history has rev > 0: an older program rewrote it. `calcli adopt` takes it in."""


def sha(path: str | Path | None = None) -> str | None:
    """sha256 of the calibration file's bytes (default: the one the host loads); None when it is not there or unreadable."""
    try:
        return calhist.digest(Path(path or calibration_path()).read_bytes())
    except OSError:
        return None


def _error(msg: str) -> Exception:
    return CalibrationError(msg)


def _hub_job_pid() -> int | None:
    """The hub that started this process (caljobs.Job.start sets SP2_CAL_HUB to the hub's pid); None when unset or not a pid."""
    try:
        return int(os.environ["SP2_CAL_HUB"])
    except (KeyError, ValueError):
        return None


def _rule(actor: str) -> tuple[str, frozenset[str] | None]:
    hits = [p for p in ACTOR_KEYS if actor.startswith(p)]
    if not hits:
        raise ValueError(f"unknown calibration actor {actor!r}: add it to host/cal/calstore.py ACTOR_KEYS")
    p = max(hits, key=len)
    return p, ACTOR_KEYS[p]


def _changed_keys(before: dict, doc: dict) -> list[str]:
    """The top-level keys a write changes, the store's own excluded (STORE_KEYS[:3])."""
    return sorted({k for k in doc.keys() | before.keys() if doc.get(k) != before.get(k)} - set(STORE_KEYS[:3]))


def _check_allowed(actor: str, prefix: str, allowed: frozenset[str] | None, keys: list[str], before: dict) -> None:
    """An actor may change only its own keys (its rule in _rule); a first version of a file may set the host keys."""
    changed = set(keys) - (set() if before else _CREATED)
    bad = changed - allowed if allowed is not None else changed & _DENY.get(prefix, frozenset())
    if bad:
        raise ValueError(f"{actor} may not change {sorted(bad)}")


def origin_of(source: str, verb: str | None = None, who: str | None = None, client: str | None = None, **extra) -> dict:
    """Who wrote a calibration version, recorded on it (`write.origin`, the history index row, a journal entry): `source` is what the
    write is for (manual, landing, vision, trim, skip, fold, restore, reconcile, rollback, or an actor for the bring-up's writers); `verb` the
    page's verb when a page asked; `who` the lease holder's name and `client` its page (None when nothing asked, as a job's own write)."""
    return {"source": source, "verb": verb, "who": who, "client": client, **extra}


class CalStore:
    def __init__(self, path: str | Path | None = None, geom: dict | None = None, *, lock_timeout: float = 10.0, fullsync: bool = True):
        """lock_timeout: the control thread passes ~0.05 (its tick must not wait); only a CLI waits the default. fullsync=False: tests."""
        self.path = (Path(path) if path else calibration_path()).resolve()  # (resolved: a symlinked alias gets the same lock and the same check)
        self.history_dir = self.path.with_name(self.path.stem + ".history")
        self.lock_path = self.path.with_name(f".{self.path.name}.lock")
        self.geom, self.lock_timeout, self.fullsync = geom, lock_timeout, fullsync

    # reading: creates nothing
    def _bytes(self) -> bytes | None:
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as e:
            raise _error(f"{self.path}: cannot be read ({e})") from e

    def _parse(self, raw: bytes | None) -> dict:
        if raw is None:
            return {}
        try:
            doc = json.loads(raw.decode("utf-8"))
        except ValueError as e:
            raise _error(f"{self.path}: cannot be read ({e})") from e
        if not isinstance(doc, dict):
            raise _error(f"{self.path}: a calibration is a JSON object, not {type(doc).__name__}")
        return doc

    def read(self) -> dict[str, Any]:  # a JSON object: its keys are the consumers' (the store checks only that it is an object)
        return self._parse(self._bytes())

    def read_with_digest(self) -> tuple[dict, str | None]:
        """The file and the sha256 of its bytes (None: no file): what a reviewer saw, for `adopt(expect_digest=...)`."""
        raw = self._bytes()
        return self._parse(raw), (calhist.digest(raw) if raw is not None else None)

    def rev(self) -> int:
        return int(self.read().get("rev", 0))

    def history(self) -> list[Entry]:
        return calhist.history(self.history_dir, self.rev())

    def snapshot(self, rev: int) -> dict:
        return calhist.snapshot(self.history_dir, self.rev(), rev)

    def diff(self, a: int, b: int) -> dict[str, tuple]:
        return calhist.diff(self.snapshot(a), self.snapshot(b))

    # writing
    @contextmanager
    def _lock(self, actor: str):
        try:
            with calhist.flock(self.lock_path, self.lock_timeout, f"{os.getpid()} {actor}"):
                yield
        except calhist.LockBusy as e:
            raise Conflict(f"calibration busy: {self.lock_path.name} is held by {e}", "locked") from None

    def held_path(self) -> Path:
        """The marker the hub leaves beside this calibration while it holds the serial port (claim_serial). The guard reads it, and nothing
        else decides whether a write is refused: the writer's environment does not matter."""
        return self.path.with_name(f".{self.path.name}.held")

    @staticmethod
    def _parse_marker(raw: str) -> dict:
        """The marker's note, validated: an object with a positive integer pid, a token, and a `started` that is a finite number when present.
        ValueError otherwise (the guard names the reason: _refuse_if_held)."""
        note = json.loads(raw)
        if not isinstance(note, dict):
            raise ValueError("not an object")
        pid = note.get("pid")
        if type(pid) is not int or pid <= 0:
            raise ValueError("pid is not a positive integer")
        if not isinstance(note.get("token"), str) or not note["token"]:
            raise ValueError("no token")
        started = note.get("started")
        if started is not None and (isinstance(started, bool) or not isinstance(started, (int, float)) or not math.isfinite(started)):
            raise ValueError("started is not a number")
        return note

    def _marker(self) -> dict | None:
        """The marker's note, or None when there is no marker (FileNotFoundError only). An unreadable or corrupt marker raises Conflict(`held`)
        naming the path (the release path: it cannot match this claim, so it stays; the guard decides in _refuse_if_held)."""
        p = self.held_path()
        try:
            raw = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as e:
            raise Conflict(f"calibration write refused: the hub marker {p} cannot be read ({type(e).__name__})", "held") from None
        try:
            return self._parse_marker(raw)
        except ValueError as e:
            raise Conflict(f"calibration write refused: the hub marker {p} is corrupt ({e})", "held") from None

    def claim_serial(self, device: str, label: str) -> str:
        """The hub's claim of the serial port, taken under this store's lock: the port's note (core/owner.py, its exclusivity) and the marker
        beside this calibration (the guard), both carrying one token. A write that passed the guard has landed before the claim, so the
        calibration the hub reads after it is the new one; a write after it is refused (`held`). Returns the token: release_serial(token) lets
        the port go. Raises owner.Owned when another live process holds the port, Conflict(`locked`) when the lock stayed taken.

        Invariant: no overlapping claim in one process. The hub makes a claim only while it holds none (RealLive's swap lock, and the assert
        in RealLive.adopt). An overlap would be silent: claim_serial overwrites this process's note and marker, and the older token could then
        never match anything to release."""
        note = owner.draft(device, label)  # (the git sha is read before the lock is taken)
        with self._lock("host.server claim"):
            owner.claim(device, label, note)
            try:
                self._write_marker(note)
            except BaseException:
                self._release_locked(note["token"])  # the claim made just above is let go: no note survives a failed marker
                raise
        return note["token"]

    def _write_marker(self, note: dict) -> None:
        durable.replace_file(self.held_path(), json.dumps(note).encode("utf-8"))

    def release_serial(self, token: str) -> None:
        """The hub lets the claim `token` (from claim_serial) go: its marker beside the calibration goes, and its note, each only while it
        still carries this token. Another claim's marker or note (a newer one from this process, another process's) is never touched.
        Under this store's lock, like the claim, so a release and a claim cannot interleave."""
        with self._lock("host.server release"):
            self._release_locked(token)

    def _release_locked(self, token: str) -> None:
        try:
            n = self._marker()
        except Conflict:  # (an unreadable marker is not this claim's to remove; it stays, and refuses, as the message says)
            n = None
        if n is not None and n.get("token") == token:
            try:
                self.held_path().unlink()
            except FileNotFoundError:
                pass
        owner.release(token)

    def _refuse_if_held(self) -> None:
        """Run under the lock, before anything is read or written. A hub holding the serial port has this calibration in memory (its marker
        beside the file, held_path), so a write to it from another live process would leave it stale. Allowed: no marker; a valid marker whose
        process is gone or reused (owner.alive: a crashed hub); the marker's pid is this process (the hub's own writes); the marker's pid is
        SP2_CAL_HUB (a job the hub started). A corrupt or unreadable marker is cleared when the serial note names no live holder (it is then
        stale: the note and the marker are written only under this lock, the note first on claim and last on release, both by tmp+replace),
        and refuses, naming the path and the holder, when it does. An unreadable serial note refuses too (it may name a live holder), naming
        its path. Other files have no marker and are not the hub's."""
        p = self.held_path()
        try:
            raw = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError) as e:
            raw, why = None, f"cannot be read ({type(e).__name__})"
        else:
            try:
                n = self._parse_marker(raw)
            except ValueError as e:
                why = f"is corrupt ({e})"
            else:
                pid = n["pid"]
                if pid in (os.getpid(), _hub_job_pid()) or not owner.alive(n):
                    return
                raise Conflict(f"calibration write refused: the serial port is held by {n.get('label')} pid {pid}: the hub has this calibration "
                               "in memory; write through the hub's calrun verbs, or stop the hub first", "held", by=str(n.get("label")))
        try:
            live = owner.SERIAL.read_strict()  # (the serial note: None when there is none, or its process is gone or reused)
        except owner.Unreadable as e:  # a note that cannot be read may name a live holder: refuse, and the marker stays
            raise Conflict(f"calibration write refused: the hub marker {p} {why}, and {e}: remove the marker once the serial port's holder is "
                           "known", "held") from None
        if live is not None:
            raise Conflict(f"calibration write refused: the hub marker {p} {why}, and the serial port is held by {live.get('label')} pid "
                           f"{live.get('pid')}: remove the marker once that hub is stopped", "held", by=str(live.get("label")))
        p.unlink(missing_ok=True)
        sys.stderr.write(f"calstore: removed the stale hub marker {p} ({why}): {(raw or '')[:200]!r}\n")

    def update(self, actor: str, reason: str, fn: Callable[[dict], None], *, expect_rev: int | None = None,
               guard: Iterable[str] = (), create: bool = False, origin: dict | None = None) -> dict:
        """Run fn on a copy of the file under the lock; write it back as rev+1. `expect_rev` (the rev the caller loaded) with `guard` (the host
        keys it writes): Conflict if another writer changed one of those after it; without `guard`, if the rev moved at all; None = unchecked
        (a Calib built in code was never loaded). ValueError: the actor changed a key that is not its own (a programming error)."""
        return self._update(actor, reason, fn, expect_rev=expect_rev, guard=guard, create=create, origin=origin)

    def adopt(self, actor: str, reason: str, fn: Callable[[dict], None], *, expect_digest: str | None) -> dict:
        """Only `calcli adopt` uses this: the file was rewritten by a program that does not know the store (ForeignWrite otherwise), and is
        taken in as the next rev. fn sees the foreign content and must not leave anything the operator did not sign (see calcli).
        `expect_digest` (from read_with_digest, the bytes reviewed): Conflict if the file changed since, so an unseen write is never taken in."""
        return self._update(actor, reason, fn, accept_foreign=True, expect_digest=expect_digest)

    def _update(self, actor: str, reason: str, fn: Callable[[dict], None], *, expect_rev: int | None = None, guard: Iterable[str] = (),
                create: bool = False, accept_foreign: bool = False, expect_digest: str | None = None, origin: dict | None = None) -> dict:
        prefix, allowed = _rule(actor)
        org = origin_of(actor) if origin is None else origin
        with self._lock(actor):
            self._refuse_if_held()
            raw = self._bytes()
            if expect_digest is not None and (calhist.digest(raw) if raw is not None else None) != expect_digest:
                raise Conflict(f"{self.path} changed since it was reviewed: look again with `calcli diff`, then `calcli adopt`", "rev")
            before = self._parse(raw)
            if not before and not create:
                raise _error(f"no calibration at {self.path}")
            have = self._base_rev(before, accept_foreign)
            self._check_guard(before, have, expect_rev, tuple(guard))
            doc = deepcopy(before)
            fn(doc)
            keys = _changed_keys(before, doc)
            _check_allowed(actor, prefix, allowed, keys, before)
            if all(k in doc for k in ("legmap", "sign", "turns", "zero")):
                validate(doc)
            elif not actor.startswith(_PARTIAL_OK):
                raise _error(f"{actor}: a calibration needs legmap, sign, turns and zero")
            new_rev, at = have + 1, calhist.now()
            doc, keys = self._stamp(doc, before, keys, actor, prefix, reason, new_rev, at, org)
            return self._persist(raw, before, doc, keys, actor, reason, at, org)

    def _base_rev(self, before: dict, accept_foreign: bool) -> int:
        """The rev the next write goes after: the file's own, unless the file was rewritten by a program that does not know the store
        (ForeignWrite, unless adopted: then after everything in the history)."""
        last = calhist.last_rev(self.history_dir)
        if before and "rev" not in before and last > 0 and not accept_foreign:
            raise ForeignWrite(f"{self.path} was rewritten by a program that does not know the calibration store (it has no rev; its history "
                               f"reaches rev {last}): look with `calcli diff`, then `calcli adopt`", "foreign", None, last)
        have = int(before["rev"]) if "rev" in before else last
        if have < last:
            if not accept_foreign:
                raise ForeignWrite(f"{self.path} is at rev {have} but its history reaches rev {last}: an older copy was put back; look with "
                                   f"`calcli diff`, then `calcli adopt`", "foreign", have, last)
            have = last  # (adopted: the next rev goes after everything in the history, never over a snapshot)
        return have

    def _stamp(self, doc: dict, before: dict, keys: list[str], actor: str, prefix: str, reason: str, new_rev: int, at: str,
               org: dict) -> tuple[dict, list[str]]:
        """The write's own record: who changed which host keys, the geometry the numbers were made for, rev and the write's entry.
        -> the document and the keys it changed (a restamp adds `geom`)."""
        doc["host_writes"] = deepcopy(before.get("host_writes", {}))
        for k in keys:
            if k in HOST_KEYS:
                doc["host_writes"][k] = {"rev": new_rev, "actor": actor, "at": at}
        own_geom = prefix in ("cal:restore", "adopt")  # (they write the geometry of the content they take in, as it was)
        if not own_geom and "geom" not in keys and (prefix == "cal:restamp" or any(k in keys for k in ("legmap", "sign", "turns", "zero"))):
            if self.geom is not None:
                doc["geom"] = deepcopy(self.geom)  # (the geometry the new numbers were made for; a restamp says so on its own)
                if doc["geom"] != before.get("geom") and prefix == "cal:restamp":
                    keys = sorted({*keys, "geom"})
            else:  # a writer with no rig (emu, sim, a tool): the stamp would now describe numbers it did not make, so it goes (the gate warns)
                doc.pop("geom", None)
        doc["rev"] = new_rev
        doc["write"] = {"rev": new_rev, "actor": actor, "reason": reason, "at": at, "keys": keys, "host": socket.gethostname(), "pid": os.getpid(),
                        "origin": org}
        return doc, keys

    def _persist(self, raw: bytes | None, before: dict, doc: dict, keys: list[str], actor: str, reason: str, at: str, org: dict) -> dict:
        """Write the new rev: its history snapshot and index entry, then the file (durably), so the file never has a rev the history lacks."""
        hdir, new_rev = self.history_dir, doc["rev"]
        if raw is not None and "rev" not in before and not calhist.has_rev(hdir, 0):  # (a legacy file: keep its own bytes as rev 0)
            snap0 = calhist.write_snapshot(hdir, 0, "adopt", at, raw, fsync=self.fullsync)
            calhist.append_index(hdir, {"rev": 0, "at": at, "actor": "adopt", "reason": "a legacy file, as it was", "keys": sorted(before),
                                        "sha256": calhist.digest(raw), "bytes": len(raw), "file": snap0.name}, fsync=self.fullsync)
        data = canonical(doc)
        snap = calhist.write_snapshot(hdir, new_rev, actor, at, data, fsync=self.fullsync)
        durable.replace_file(self.path, data, fullsync=self.fullsync)
        calhist.append_index(hdir, {"rev": new_rev, "at": at, "actor": actor, "reason": reason, "keys": keys, "origin": org,
                                    "sha256": calhist.digest(data), "bytes": len(data), "file": snap.name}, fsync=self.fullsync)
        return doc

    def _check_guard(self, before: dict, have: int, expect_rev: int | None, guard: tuple[str, ...]) -> None:
        if expect_rev is None:
            return
        hw, hit = before.get("host_writes", {}), []
        if guard:
            hit = [k for k in guard if k in HOST_KEYS and hw.get(k, {}).get("rev", 0) > expect_rev]
            if not hit:
                return
        elif have == expect_rev:
            return
        by = hw[hit[0]]["actor"] if hit else (before.get("write") or {}).get("actor", "unknown")
        raise Conflict(f"calibration changed on disk by {by} (now rev {have}; this writer loaded rev {expect_rev}"
                       f"{'; ' + ', '.join(hit) if hit else ''})", "rev", have, expect_rev, hit, by)

    # the journal: an operation that outlives one write (ORIGIN: the G474 is relabelled before the file can be)
    def begin(self, op: str, actor: str, payload: dict, *, expect_rev: int | None, guard: Iterable[str] = ("turns", "zero"),
              op_id: str | None = None, seed: dict | None = None, origin: dict | None = None) -> dict:
        """Write `pending` before anything moves. The same op_id again = the operation's next round (round + 1, new/k_of/want replaced);
        another id while one is pending: Conflict(kind="journal"). `seed`: the file to create when there is none. `origin` (origin_of) is
        the journal entry's and the write's record of who asked."""
        org = origin_of(actor) if origin is None else origin
        def fn(doc: dict) -> None:
            if seed is not None and not doc:
                doc.update(deepcopy(seed))
            cur = doc.get("pending")
            if cur is None:
                doc["pending"] = {**payload, "id": op_id or uuid.uuid4().hex[:8], "op": op, "actor": actor, "at": calhist.now(),
                                  "base_rev": expect_rev, "round": 1, "state": "begun", "origin": org}
            elif op_id is not None and cur.get("id") == op_id:
                doc["pending"] = {**cur, **{k: v for k, v in payload.items() if k in ("new", "k_of", "want")}, "round": cur.get("round", 1) + 1}
            else:
                raise Conflict(f"calibration has a pending {cur.get('op')} ({cur.get('id')}) from {cur.get('actor')}: reconcile or discard it first",
                               "journal", by=cur.get("actor"))
        return self.update(actor, f"begin {op}", fn, expect_rev=expect_rev, guard=guard, create=seed is not None, origin=org)

    def _pending(self, doc: dict, op_id: str) -> dict:
        cur = doc.get("pending")
        if not cur or cur.get("id") != op_id:
            raise Conflict(f"no pending operation {op_id!r} (have {cur.get('id') if cur else None!r})", "journal")
        return cur

    def commit(self, op_id: str, actor: str, apply: Callable[[dict], None], reason: str, origin: dict | None = None) -> dict:
        """Apply the operation and drop `pending`. The legs it names (`pending.legs`) are folded: their trimmed zero (trim_pending) is
        superseded by the zero just set, so they leave trim_pending (the whole of it when none is left)."""
        def fn(doc: dict) -> None:
            p = self._pending(doc, op_id)
            apply(doc)
            del doc["pending"]
            tp = doc.get("trim_pending")
            if tp and p.get("legs"):
                left = [j for j in tp.get("legs", []) if j not in p["legs"]]
                if left:
                    doc["trim_pending"] = {**tp, "legs": left}
                else:
                    del doc["trim_pending"]
        return self.update(actor, reason, fn, origin=origin)

    def abort(self, op_id: str, actor: str, why: str, rolled_back: bool | str, origin: dict | None = None) -> dict:
        """Drop `pending`, saying why. Not for rolled_back == "unknown" (the machine may hold the new state: reconcile decides)."""
        org = origin_of(actor) if origin is None else origin

        def fn(doc: dict) -> None:
            self._pending(doc, op_id)
            del doc["pending"]
            doc["last_abort"] = {"id": op_id, "at": calhist.now(), "why": why, "rolled_back": rolled_back, "origin": org}
        return self.update(actor, f"abort: {why}", fn, origin=org)

    def restore(self, rev: int, actor: str, reason: str, *, expect_rev: int | None, origin: dict | None = None) -> dict:
        """The file as it was at `rev` (without the store's own keys), written as a new rev. Refused while an operation is pending.
        `expect_rev` (the rev the caller read): Conflict if the file moved since, so a newer rev is never replaced unseen."""
        old = {k: v for k, v in self.snapshot(rev).items() if k not in ("rev", "write", "host_writes", "pending")}  # (its geom too)

        def fn(doc: dict) -> None:
            if "pending" in doc:
                raise Conflict("calibration has a pending operation: reconcile it before a restore", "journal", by=doc["pending"].get("actor"))
            for k in [k for k in doc if k not in ("rev", "write", "host_writes")]:
                del doc[k]  # (the geometry stamp included: the rev's numbers come back with the geometry they were made for)
            doc.update(deepcopy(old))
        return self.update(actor, reason, fn, expect_rev=expect_rev, origin=origin)
