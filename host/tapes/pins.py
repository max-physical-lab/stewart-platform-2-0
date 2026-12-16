"""What a record was a run of, kept in the record (#1006): the served rig and the calibration its header names by sha256 (`rig_sha`,
`calibration_sha`), as MCAP attachments named RIG and CALIBRATION below (the files' own bytes). The tape's writer attaches them with the
header (host/tapes/mcaptape.py Stream), found here by their sha: the served rig, the calibration file, its history (host/cal/calhist.py).
They go to the file before its first chunk, so a record cut short keeps them. A reader takes them back from the record (`Record`), so a run
is read again with what it ran on, on any machine, and a record whose input cannot be found is refused, never read with today's.

A record from before the attachments has only the shas: its inputs are looked up here the same way (the calibration history keeps every rev;
the served rig only the current one). Reads files and the `mcap` package only: no hub, no network."""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path

from mcap.exceptions import McapError
from mcap.records import Attachment, Chunk, DataEnd, Footer, Message
from mcap.stream_reader import StreamReader

from core import rig
from host.cal import calhist

RIG = "rig.json"
CALIBRATION = "calibration.json"
SHA_KEY = {RIG: "rig_sha", CALIBRATION: "calibration_sha"}  # an input's name -> the header key that names it
MEDIA = "application/json"


class NotPinned(LookupError):
    """A record's input is in neither the record nor this machine: what it was, and how to give it."""


def _calibration_here(sha: str) -> bytes | None:
    """The calibration whose bytes have sha256 `sha`: the file the host loads, else a rev of its history (each checked against `sha`)."""
    from host.cal.calstore import (
        CalStore,
    )  # lazy: the store's module brings the link's calibration model; a tape reader needs it only here

    store = CalStore()
    try:
        live = store.path.read_bytes()
        if calhist.digest(live) == sha:
            return live
    except OSError:
        pass
    for e in calhist.history(store.history_dir, max(store.rev(), calhist.last_rev(store.history_dir))):
        if e.sha256 == sha and calhist.digest(data := calhist.read_entry(e)) == sha:
            return data
    return None


def _rig_here(sha: str) -> bytes | None:
    """The served rig, when its bytes have sha256 `sha` (the rig JSON is a build product: only the current one is on disk)."""
    try:
        raw = rig.rig_bytes()
    except OSError:
        return None
    return raw if calhist.digest(raw) == sha else None


_HERE = {RIG: _rig_here, CALIBRATION: _calibration_here}


def here(name: str, sha: str) -> bytes | None:
    """The input `name` (RIG or CALIBRATION) whose bytes have sha256 `sha`, from this machine; None when it has no such file."""
    return _HERE[name](sha)


def found(header: dict) -> list[tuple[str, bytes]]:
    """The inputs `header` names that this machine has (name, bytes): what the writer attaches. One not found, or not readable, is left
    out (a recording never fails for it): the record then says by its sha alone what it ran on."""
    out = []
    for name, key in SHA_KEY.items():
        if not isinstance(sha := header.get(key), str):
            continue
        try:
            data = _HERE[name](sha)
        except (OSError, ValueError, KeyError):
            data = None
        if data is not None:
            out.append((name, data))
    return out


def attached(path: str | Path) -> dict[str, bytes]:
    """An MCAP record's attachments, read from its start up to its first chunk (where the writer puts them); {} for any other file."""
    out: dict[str, bytes] = {}
    if Path(path).suffix != ".mcap":
        return out
    with open(path, "rb") as f:
        try:
            for record in StreamReader(f, emit_chunks=True).records:
                if isinstance(record, Attachment):
                    out[record.name] = record.data
                elif isinstance(record, (Chunk, Message, DataEnd, Footer)):
                    break
        except (McapError, struct.error):  # (a file cut before its first chunk: what was read is what there is)
            pass
    return out


@dataclass(frozen=True)
class Record:
    """A tape's pinned inputs: `header` is its header line (host/tapes/tape.py header_of), `path` its file."""

    path: Path
    header: dict
    attached: dict[str, bytes]

    @classmethod
    def of(cls, path: str | Path, header: dict) -> Record:
        return cls(Path(path), header, attached(path))

    def _bytes(self, name: str) -> bytes | None:
        """The input's bytes (None: the header says the run had no such file); NotPinned when the header does not say, or nothing has them."""
        key = SHA_KEY[name]
        if key not in self.header:
            raise NotPinned(
                f"{self.path.name}: its header names no {name} ({key}): a record from before it was kept; give the file to read it with"
            )
        if (sha := self.header[key]) is None:
            return None
        if (data := self.attached.get(name)) is not None and calhist.digest(data) == sha:
            return data
        if (data := _HERE[name](sha)) is not None:
            return data
        raise NotPinned(
            f"{self.path.name}: its {name} (sha256 {sha[:12]}, commit {self.header.get('git')}) is not in the record nor on this machine:"
            f" give the file to read it with"
        )

    def rig(self) -> dict:
        """The rig the run ran on; NotPinned when it is not found (a header without a rig_sha: a tree never built, nothing to read by)."""
        if (data := self._bytes(RIG)) is None:
            raise NotPinned(f"{self.path.name}: its header has no rig (rig_sha null): give the file to read it with")
        doc: dict = json.loads(data)
        return doc

    def calibration(self) -> dict | None:
        """The calibration the run used; None when the run had none (calibration_sha null: no file, the CAD's values: SIM)."""
        data = self._bytes(CALIBRATION)
        if data is None:
            return None
        doc: dict = json.loads(data)
        return doc
