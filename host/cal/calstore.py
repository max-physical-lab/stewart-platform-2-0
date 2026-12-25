"""CalStore: the one writer of the calibration file (stdlib only; host.cal.calib is imported inside functions, never at module level).

Every write is read -> change the keys the actor owns -> write back, under an flock, as a new `rev` with a gzip snapshot (host/cal/calhist.py), so a
section somebody else wrote (the vision fits' `board`, `lens`, ...) is never lost, a stale writer is told who changed what (`Conflict`), and any rev
can be read back or restored. Reading (`read`, `history`, ...) creates nothing: the lock file and the history directory appear on the first write."""

from __future__ import annotations

import json
import os
import socket
import uuid
from collections.abc import Callable, Iterable
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from pathlib import Path
from typing import Any

from . import calhist
from .calhist import Entry, canonical
from core import durable, owner
from core.paths import calibration_path
from ..link.calmodel import CalibrationError
from ..link.calmodel import validate
from host.cal import heldmarker
from host.cal.calrules import (
    HOST_KEYS,
    PARTIAL_OK,
    changed_keys,
    check_allowed,
    rule,
)  # who may write which keys (host/cal/calrules.py)

# How long a caller waits for the calhist lock (lock_timeout) when a writer holds it. CalStore.update, fullsync on, 100 updates per run,
# 2026-12-01 on oscar: at load ~110 (4 runs) median 14 ms, p99 39–66 ms, max 48–143 ms; at load 1.5 (1 run) median 10 ms, p99 16 ms,
# max 17 ms. The old 0.05 s is under the loaded p99; 0.25 s is ~4× the worst loaded p99 and ~1.7× the worst loaded max. A waiter waits
# only while the lock is held (a free lock is taken at once). Who waits for how long: caltrim's worker and the current writer
# under the runner lock (the check and the save are one step: correctness over tick latency) use LOCK_WAIT_S, so the 1 kHz tick may wait
# that long for a contended calhist lock; calwrites.zero_apply's store write under the tick's lock uses 0.05 s (a contended lock is refused,
# not waited on; its measured stall is in calwrites.zero_apply); the CLI uses the default.
LOCK_WAIT_S = 0.25


class Conflict(RuntimeError):
    """kind: "rev" (another writer changed what this one guards), "locked" (the lock stayed taken), "foreign" (the file was rewritten by a
    program that does not know the store), "journal" (a pending operation is in the way, or is not the one named), "held" (a hub holds the
    serial port and this process is not the hub nor its job: the calibration the hub has in memory would go stale), "busy" (a publish kept racing the running zero)."""

    def __init__(
        self,
        msg: str,
        kind: str,
        have_rev: int | None = None,
        want_rev: int | None = None,
        keys: Iterable[str] = (),
        by: str | None = None,
    ):
        super().__init__(msg)
        self.kind = kind
        self.have_rev = have_rev
        self.want_rev = want_rev
        self.keys = tuple(keys)
        self.by = by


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


def origin_of(source: str, verb: str | None = None, who: str | None = None, client: str | None = None, **extra) -> dict:
    """Who wrote a calibration version, recorded on it (`write.origin`, the history index row, a journal entry): `source` is what the
    write is for (manual, landing, vision, trim, skip, fold, restore, reconcile, rollback, or an actor); `verb` the
    page's verb when a page asked; `who` the lease holder's name and `client` its page (None when nothing asked, as a job's own write)."""
    return {"source": source, "verb": verb, "who": who, "client": client, **extra}


class CalStore:
    def __init__(
        self,
        path: str | Path | None = None,
        geom: dict | None = None,
        *,
        lock_timeout: float = 10.0,
        fullsync: bool = True,
    ):
        """lock_timeout: the control thread passes ~0.05 (its tick must not wait); only a CLI waits the default. fullsync=False: tests."""
        self.path = (
            Path(path) if path else calibration_path()
        ).resolve()  # (resolved: a symlinked alias gets the same lock and the same check)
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

    def read(
        self,
    ) -> dict[str, Any]:  # a JSON object: its keys are the consumers' (the store checks only that it is an object)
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

    def _marker(self) -> dict | None:
        """The marker's note, or None when there is no marker (FileNotFoundError only). An unreadable or corrupt marker raises Conflict(`held`)
        naming the path (the release path: it cannot match this claim, so it stays; the guard decides: host/cal/heldmarker.py check)."""
        p = self.held_path()
        try:
            raw = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as e:
            raise Conflict(
                f"calibration write refused: the hub marker {p} cannot be read ({type(e).__name__})", "held"
            ) from None
        try:
            return heldmarker.parse(raw)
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
                self._release_locked(
                    note["token"]
                )  # the claim made just above is let go: no note survives a failed marker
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
        except (
            Conflict
        ):  # (an unreadable marker is not this claim's to remove; it stays, and refuses, as the message says)
            n = None
        if n is not None and n.get("token") == token:
            try:
                self.held_path().unlink()
            except FileNotFoundError:
                pass
        owner.release(token)

    def _refuse_if_held(self) -> None:
        """Run under the lock, before anything is read or written: a write past the hub's marker (held_path) refused, Conflict(`held`); who is
        allowed is host/cal/heldmarker.py check."""
        try:
            heldmarker.check(self.held_path())
        except heldmarker.Held as e:
            raise Conflict(str(e), "held", by=e.by) from None

    def update(
        self,
        actor: str,
        reason: str,
        fn: Callable[[dict], None],
        *,
        expect_rev: int | None = None,
        guard: Iterable[str] = (),
        create: bool = False,
        origin: dict | None = None,
        publication=None,
    ) -> dict:
        """Run fn on a copy of the file under the lock; write it back as rev+1. `expect_rev` (the rev the caller loaded) with `guard` (the host
        keys it writes): Conflict if another writer changed one of those after it; without `guard`, if the rev moved at all; None = unchecked
        (a Calib built in code was never loaded). ValueError: the actor changed a key that is not its own (a programming error).
        `publication`, when supplied, is entered only after acquiring the store lock, before any history or file write."""
        return self._update(
            actor, reason, fn, expect_rev=expect_rev, guard=guard, create=create, origin=origin, publication=publication
        )

    def adopt(self, actor: str, reason: str, fn: Callable[[dict], None], *, expect_digest: str | None) -> dict:
        """Only `calcli adopt` uses this: the file was rewritten by a program that does not know the store (ForeignWrite otherwise), and is
        taken in as the next rev. fn sees the foreign content and must not leave anything the operator did not sign (see calcli).
        `expect_digest` (from read_with_digest, the bytes reviewed): Conflict if the file changed since, so an unseen write is never taken in."""
        return self._update(actor, reason, fn, accept_foreign=True, expect_digest=expect_digest)

    def _update(
        self,
        actor: str,
        reason: str,
        fn: Callable[[dict], None],
        *,
        expect_rev: int | None = None,
        guard: Iterable[str] = (),
        create: bool = False,
        accept_foreign: bool = False,
        expect_digest: str | None = None,
        origin: dict | None = None,
        publication=None,
    ) -> dict:
        prefix, allowed = rule(actor)
        org = origin_of(actor) if origin is None else origin
        with self._lock(actor):
            self._refuse_if_held()
            raw = self._bytes()
            if expect_digest is not None and (calhist.digest(raw) if raw is not None else None) != expect_digest:
                raise Conflict(
                    f"{self.path} changed since it was reviewed: look again with `calcli diff`, then `calcli adopt`",
                    "rev",
                )
            before = self._parse(raw)
            if not before and not create:
                raise _error(f"no calibration at {self.path}")
            have = self._base_rev(before, accept_foreign)
            self._check_guard(before, have, expect_rev, tuple(guard))
            doc = deepcopy(before)
            fn(doc)
            keys = changed_keys(before, doc)
            check_allowed(actor, prefix, allowed, keys, before)
            if all(k in doc for k in ("legmap", "sign", "turns", "zero")):
                validate(doc)
            elif not actor.startswith(PARTIAL_OK):
                raise _error(f"{actor}: a calibration needs legmap, sign, turns and zero")
            new_rev, at = have + 1, calhist.now()
            doc, keys = self._stamp(doc, before, keys, actor, prefix, reason, new_rev, at, org)
            # The fence covers the complete durable publication, including history, but not waiting for this store lock.
            with publication() if publication is not None else nullcontext():
                return self._persist(raw, before, doc, keys, actor, reason, at, org)

    def _base_rev(self, before: dict, accept_foreign: bool) -> int:
        """The rev the next write goes after: the file's own, unless the file was rewritten by a program that does not know the store
        (ForeignWrite, unless adopted: then after everything in the history)."""
        last = calhist.last_rev(self.history_dir)
        if before and "rev" not in before and last > 0 and not accept_foreign:
            raise ForeignWrite(
                f"{self.path} was rewritten by a program that does not know the calibration store (it has no rev; its history "
                f"reaches rev {last}): look with `calcli diff`, then `calcli adopt`",
                "foreign",
                None,
                last,
            )
        have = int(before["rev"]) if "rev" in before else last
        if have < last:
            if not accept_foreign:
                raise ForeignWrite(
                    f"{self.path} is at rev {have} but its history reaches rev {last}: an older copy was put back; look with "
                    f"`calcli diff`, then `calcli adopt`",
                    "foreign",
                    have,
                    last,
                )
            have = last  # (adopted: the next rev goes after everything in the history, never over a snapshot)
        return have

    def _stamp(
        self,
        doc: dict,
        before: dict,
        keys: list[str],
        actor: str,
        prefix: str,
        reason: str,
        new_rev: int,
        at: str,
        org: dict,
    ) -> tuple[dict, list[str]]:
        """The write's own record: who changed which host keys, the geometry the numbers were made for, rev and the write's entry.
        -> the document and the keys it changed (a restamp adds `geom`, a retired section that goes is named)."""
        doc["host_writes"] = deepcopy(before.get("host_writes", {}))
        for k in keys:
            if k in HOST_KEYS:
                doc["host_writes"][k] = {"rev": new_rev, "actor": actor, "at": at}
        own_geom = prefix in (
            "cal:restore",
            "adopt",
        )  # (they write the geometry of the content they take in, as it was)
        if (
            not own_geom
            and "geom" not in keys
            and (prefix == "cal:restamp" or any(k in keys for k in ("legmap", "sign", "turns", "zero")))
        ):
            if self.geom is not None:
                doc["geom"] = deepcopy(
                    self.geom
                )  # (the geometry the new numbers were made for; a restamp says so on its own)
                if doc["geom"] != before.get("geom") and prefix == "cal:restamp":
                    keys = sorted({*keys, "geom"})
            else:  # a writer with no rig (emu, sim, a tool): the stamp would now describe numbers it did not make, so it goes (the gate warns)
                doc.pop("geom", None)
        # the retired bring-up's step list goes with the next write: an old file or an old rev still has it, nothing reads it
        if doc.pop("steps", None) is not None:
            keys = sorted({*keys, "steps"})
        doc["rev"] = new_rev
        doc["write"] = {
            "rev": new_rev,
            "actor": actor,
            "reason": reason,
            "at": at,
            "keys": keys,
            "host": socket.gethostname(),
            "pid": os.getpid(),
            "origin": org,
        }
        return doc, keys

    def _persist(
        self, raw: bytes | None, before: dict, doc: dict, keys: list[str], actor: str, reason: str, at: str, org: dict
    ) -> dict:
        """Write the new rev: its history snapshot and index entry, then the file (durably), so the file never has a rev the history lacks."""
        hdir, new_rev = self.history_dir, doc["rev"]
        if (
            raw is not None and "rev" not in before and not calhist.has_rev(hdir, 0)
        ):  # (a legacy file: keep its own bytes as rev 0)
            snap0 = calhist.write_snapshot(hdir, 0, "adopt", at, raw, fsync=self.fullsync)
            calhist.append_index(
                hdir,
                {
                    "rev": 0,
                    "at": at,
                    "actor": "adopt",
                    "reason": "a legacy file, as it was",
                    "keys": sorted(before),
                    "sha256": calhist.digest(raw),
                    "bytes": len(raw),
                    "file": snap0.name,
                },
                fsync=self.fullsync,
            )
        data = canonical(doc)
        snap = calhist.write_snapshot(hdir, new_rev, actor, at, data, fsync=self.fullsync)
        durable.replace_file(self.path, data, fullsync=self.fullsync)
        calhist.append_index(
            hdir,
            {
                "rev": new_rev,
                "at": at,
                "actor": actor,
                "reason": reason,
                "keys": keys,
                "origin": org,
                "sha256": calhist.digest(data),
                "bytes": len(data),
                "file": snap.name,
            },
            fsync=self.fullsync,
        )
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
        raise Conflict(
            f"calibration changed on disk by {by} (now rev {have}; this writer loaded rev {expect_rev}{'; ' + ', '.join(hit) if hit else ''})",
            "rev",
            have,
            expect_rev,
            hit,
            by,
        )

    # the journal: an operation that outlives one write (ORIGIN: the G474 is relabelled before the file can be)
    def begin(
        self,
        op: str,
        actor: str,
        payload: dict,
        *,
        expect_rev: int | None,
        guard: Iterable[str] = ("turns", "zero"),
        op_id: str | None = None,
        seed: dict | None = None,
        origin: dict | None = None,
    ) -> dict:
        """Write `pending` before anything moves. The same op_id again = the operation's next round (round + 1, new/k_of/want replaced);
        another id while one is pending: Conflict(kind="journal"). `seed`: the file to create when there is none. `origin` (origin_of) is
        the journal entry's and the write's record of who asked."""
        org = origin_of(actor) if origin is None else origin

        def fn(doc: dict) -> None:
            if seed is not None and not doc:
                doc.update(deepcopy(seed))
            cur = doc.get("pending")
            if cur is None:
                doc["pending"] = {
                    **payload,
                    "id": op_id or uuid.uuid4().hex[:8],
                    "op": op,
                    "actor": actor,
                    "at": calhist.now(),
                    "base_rev": expect_rev,
                    "round": 1,
                    "state": "begun",
                    "origin": org,
                }
            elif op_id is not None and cur.get("id") == op_id:
                doc["pending"] = {
                    **cur,
                    **{k: v for k, v in payload.items() if k in ("new", "k_of", "want")},
                    "round": cur.get("round", 1) + 1,
                }
            else:
                raise Conflict(
                    f"calibration has a pending {cur.get('op')} ({cur.get('id')}) from {cur.get('actor')}: reconcile or discard it first",
                    "journal",
                    by=cur.get("actor"),
                )

        return self.update(
            actor, f"begin {op}", fn, expect_rev=expect_rev, guard=guard, create=seed is not None, origin=org
        )

    def _pending(self, doc: dict, op_id: str) -> dict:
        cur = doc.get("pending")
        if not cur or cur.get("id") != op_id:
            raise Conflict(f"no pending operation {op_id!r} (have {cur.get('id') if cur else None!r})", "journal")
        return cur

    def commit(
        self, op_id: str, actor: str, apply: Callable[[dict], None], reason: str, origin: dict | None = None
    ) -> dict:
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
            doc["last_abort"] = {
                "id": op_id,
                "at": calhist.now(),
                "why": why,
                "rolled_back": rolled_back,
                "origin": org,
            }

        return self.update(actor, f"abort: {why}", fn, origin=org)

    def restore(
        self,
        rev: int,
        actor: str,
        reason: str,
        *,
        expect_rev: int | None,
        origin: dict | None = None,
        adjust: Callable[[dict, dict], None] | None = None,
    ) -> dict:
        """The file as it was at `rev` (without the store's own keys), written as a new rev. Refused while an operation is pending.
        `expect_rev` (the rev the caller read): Conflict if the file moved since, so a newer rev is never replaced unseen.
        `adjust(before, doc)`: the caller's edit of the restored `doc` in the same write, given the file as it was just before it (a copy)."""
        old = {
            k: v for k, v in self.snapshot(rev).items() if k not in ("rev", "write", "host_writes", "pending")
        }  # (its geom too)

        def fn(doc: dict) -> None:
            if "pending" in doc:
                raise Conflict(
                    "calibration has a pending operation: reconcile it before a restore",
                    "journal",
                    by=doc["pending"].get("actor"),
                )
            before = deepcopy(doc)
            for k in [k for k in doc if k not in ("rev", "write", "host_writes")]:
                del doc[
                    k
                ]  # (the geometry stamp included: the rev's numbers come back with the geometry they were made for)
            doc.update(deepcopy(old))
            if adjust is not None:
                adjust(before, doc)

        return self.update(actor, reason, fn, expect_rev=expect_rev, origin=origin)
