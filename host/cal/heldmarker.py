"""The hub's claim of the serial port beside a calibration file (`PortClaim`: claim, release, refuse_if_held), what the marker there says
(`parse`) and whether a write from this process is allowed past it (`check`). host/cal/calstore.py owns one as `CalStore.port`, turns a `Held`
into its Conflict(`held`) and runs the check under its lock."""

from __future__ import annotations

import json
import math
import os
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

from core import owner
from hwc.ops import durable


class Held(Exception):
    """A write refused by the marker: the message names the path and the holder (`by`, when known)."""

    def __init__(self, msg: str, by: str | None = None):
        super().__init__(msg)
        self.by = by


def hub_job_pid() -> int | None:
    """The hub that started this process (caljobs.Job.start sets SP2_CAL_HUB to the hub's pid); None when unset or not a pid."""
    try:
        return int(os.environ["SP2_CAL_HUB"])
    except (KeyError, ValueError):
        return None


def parse(raw: str) -> dict:
    """The marker's note, validated: an object with a positive integer pid, a token, and a `started` that is a finite number when present.
    ValueError otherwise (`check` names the reason)."""
    note = json.loads(raw)
    if not isinstance(note, dict):
        raise ValueError("not an object")
    pid = note.get("pid")
    if type(pid) is not int or pid <= 0:
        raise ValueError("pid is not a positive integer")
    if not isinstance(note.get("token"), str) or not note["token"]:
        raise ValueError("no token")
    started = note.get("started")
    if started is not None and (
        isinstance(started, bool) or not isinstance(started, (int, float)) or not math.isfinite(started)
    ):
        raise ValueError("started is not a number")
    return note


def check(p: Path) -> None:
    """Run under the store's lock, before anything is read or written. A hub holding the serial port has this calibration in memory (its
    marker `p` beside the file), so a write to it from another live process would leave it stale. Allowed: no marker; a valid marker whose
    process is gone or reused (owner.alive: a crashed hub); the marker's pid is this process (the hub's own writes); the marker's pid is
    SP2_CAL_HUB (a job the hub started). A corrupt or unreadable marker is cleared when the serial note names no live holder (it is then
    stale: the note and the marker are written only under this lock, the note first on claim and last on release, both by tmp+replace),
    and refuses (Held), naming the path and the holder, when it does. An unreadable serial note refuses too (it may name a live holder),
    naming its path. Other files have no marker and are not the hub's."""
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    except (OSError, UnicodeDecodeError) as e:
        raw, why = None, f"cannot be read ({type(e).__name__})"
    else:
        try:
            n = parse(raw)
        except ValueError as e:
            why = f"is corrupt ({e})"
        else:
            pid = n["pid"]
            if pid in (os.getpid(), hub_job_pid()) or not owner.alive(n):
                return
            raise Held(
                f"calibration write refused: the serial port is held by {n.get('label')} pid {pid}: the hub has this calibration "
                "in memory; write through the hub's calrun verbs, or stop the hub first",
                str(n.get("label")),
            )
    try:
        live = (
            owner.SERIAL.read_strict()
        )  # (the serial note: None when there is none, or its process is gone or reused)
    except owner.Unreadable as e:  # a note that cannot be read may name a live holder: refuse, and the marker stays
        raise Held(
            f"calibration write refused: the hub marker {p} {why}, and {e}: remove the marker once the serial port's holder is known"
        ) from None
    if live is not None:
        raise Held(
            f"calibration write refused: the hub marker {p} {why}, and the serial port is held by {live.get('label')} pid "
            f"{live.get('pid')}: remove the marker once that hub is stopped",
            str(live.get("label")),
        )
    p.unlink(missing_ok=True)
    sys.stderr.write(f"calstore: removed the stale hub marker {p} ({why}): {(raw or '')[:200]!r}\n")


class PortClaim:
    """The hub's claim of the serial port beside the calibration file `store_path`: the port's note (core/owner.py) and the marker that makes the
    store refuse other writers. `lock` is the calibration store's lock, called with the actor's name (CalStore._lock)."""

    def __init__(self, store_path: Path, lock: Callable[[str], AbstractContextManager[None]]):
        self.path, self._lock = store_path, lock

    def held_path(self) -> Path:
        """The marker the hub leaves beside this calibration while it holds the serial port (claim). The guard reads it, and nothing
        else decides whether a write is refused: the writer's environment does not matter."""
        return self.path.with_name(f".{self.path.name}.held")

    def _marker(self) -> dict | None:
        """The marker's note, or None when there is no marker (FileNotFoundError only). An unreadable or corrupt marker raises Held
        naming the path (the release path: it cannot match this claim, so it stays; the guard decides: `check`)."""
        p = self.held_path()
        try:
            raw = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as e:
            raise Held(f"calibration write refused: the hub marker {p} cannot be read ({type(e).__name__})") from None
        try:
            return parse(raw)
        except ValueError as e:
            raise Held(f"calibration write refused: the hub marker {p} is corrupt ({e})") from None

    def claim(self, device: str, label: str) -> str:
        """The hub's claim of the serial port, taken under the calibration store's lock: the port's note (core/owner.py, its exclusivity) and the marker
        beside this calibration (the guard), both carrying one token. A write that passed the guard has landed before the claim, so the
        calibration the hub reads after it is the new one; a write after it is refused (`held`). Returns the token: release(token) lets
        the port go. Raises owner.Owned when another live process holds the port, Conflict(`locked`) when the lock stayed taken.

        Invariant: no overlapping claim in one process. The hub makes a claim only while it holds none (RealLive's swap lock, and the assert
        in RealLive.adopt). An overlap would be silent: claim overwrites this process's note and marker, and the older token could then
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

    def release(self, token: str) -> None:
        """The hub lets the claim `token` (from claim) go: its marker beside the calibration goes, and its note, each only while it
        still carries this token. Another claim's marker or note (a newer one from this process, another process's) is never touched.
        Under the calibration store's lock, like the claim, so a release and a claim cannot interleave."""
        with self._lock("host.server release"):
            self._release_locked(token)

    def _release_locked(self, token: str) -> None:
        try:
            n = self._marker()
        except Held:  # (an unreadable marker is not this claim's to remove; it stays, and refuses, as the message says)
            n = None
        if n is not None and n.get("token") == token:
            try:
                self.held_path().unlink()
            except FileNotFoundError:
                pass
        owner.release(token)

    def refuse_if_held(self) -> None:
        """Held when a write past this calibration's marker is refused (`check`). The caller holds the calibration store's lock."""
        check(self.held_path())
