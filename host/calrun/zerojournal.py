"""A re-zero in the calibration journal (host/cal/calstore.py begin/commit/abort): what the entry says, the file's apply, whether a commit landed,
the hold when the outcome is not known, and the undo. host/calrun/rezero.py runs the operation; host/calrun/reconcile.py settles a dead
host's entry."""

from __future__ import annotations

import contextlib
import math
from dataclasses import replace

from host.cal.calstore import CalStore
from host.calrun import zerocheck
from host.link.calmodel import Calib, CalibrationError
from host.rules import zeros

ACTOR = "host:rezero"


def payload(
    legs: list[int], k_of: dict[int, int], want, new: Calib, floor0: dict[int, int], camera: bool = False
) -> dict:
    """What the journal says the operation is: enough for reconcile to tell, after a crash, whether the G474 took it, and where to put the
    G474 back (`floor0`: each leg's whole turn before the operation; the G474 may hold it, not the file's turn). `camera`: the truth is a
    near-home camera still's (#1690), so a reconcile that commits the operation writes the zeros trusted, as the operation itself would have."""
    return {
        "legs": list(legs),
        "k_of": {str(i): k for i, k in k_of.items()},
        "want": [float(x) for x in want],
        "new": {"turns": list(new.turns), "zero": [float(z) for z in new.zero]},
        "floor0": {str(i): floor0[i] for i in legs},
        "camera": bool(camera),
    }


def landed(store: CalStore, op_id: str) -> tuple[str, dict | None]:
    """After a commit that raised: ("landed", the file) when the commit did land (its pending is gone, and no abort of it was written),
    ("not_landed", None) when the file shows it did not, ("unknown", None) when the file cannot be read (the new value may be in it).
    The file is written before its history index: an index failure after the write has moved the operation to the file."""
    try:
        doc = store.read()
    except (
        CalibrationError
    ):  # (the file is the only witness: without it the outcome is not known; CalStore.read raises nothing else)
        return "unknown", None
    if "pending" not in doc and doc.get("last_abort", {}).get("id") != op_id:
        return "landed", doc
    return "not_landed", None


def set_legs(legs, new: Calib, raw, camera: bool = False):
    """The store's apply: the named legs' whole turn and zero from `new`; the other legs of the file are not touched. `camera`: the truth is a
    near-home camera still's (#1690), so the zeros are trusted (vision, rev) in this same write, whatever they were before. Otherwise a write that leaves the zeros as they were
    and relabels no running leg keeps their verdict (zerocheck.same_zeros); changed zeros, or a relabelled leg (the journal's `k_of` is not its
    `floor0`: ORIGIN gave it another whole turn than the board held, #715's rule, #728), are doubted until a still checks them (`zeros`: the rev this
    write will be, `legs`: whose safety that check has to prove (zerocheck.owed), and `raw`: the crank read every leg showed right after ORIGIN, the
    pose the re-zero's own still is at, host/calrun/zerocheck.py)."""

    def apply(doc: dict) -> None:
        turns, zero = list(doc["turns"]), list(doc["zero"])
        op = (
            doc.get("pending") or {}
        )  # (the journal entry the commit is about to drop: the reconcile of an interrupted re-zero reads it too)
        for i in legs:
            turns[i], zero[i] = int(new.turns[i]), float(new.zero[i])
        kept = op.get("k_of") == op.get("floor0") and zerocheck.same_zeros(doc["zero"], zero)
        doc["turns"], doc["zero"] = turns, zero
        if camera:
            doc["zeros"] = zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=int(doc.get("rev", 0)) + 1).to_doc()
            return
        if kept:
            return
        doc["zeros"] = zeros.Zeros(
            zeros.DOUBTED,
            reason=f"re-zeroed legs {sorted(legs)}: a camera still must verify them",
            legs=tuple(zerocheck.owed(doc.get("zeros"), legs)),
            rev=int(doc.get("rev", 0)) + 1,
            pose_deg=None if raw is None else tuple(round(math.degrees(float(x)), 4) for x in raw),
        ).to_doc()

    return apply


def hold_unknown(machine, store: CalStore, op_id: str, why: str, actor: str, origin: dict | None = None) -> None:
    """The machine may hold a state the file does not name: Enable is refused until the next open reconciles it."""
    machine.hold_enable = f"cal_pending: rezero {op_id} outcome unknown ({why})"

    def mark(doc: dict) -> None:
        if "pending" in doc:
            doc["pending"]["state"] = "unknown"

    with contextlib.suppress(
        Exception
    ):  # (the file is busy or gone: the pending it holds stays as it is, and the hold stands)
        store.update(actor, f"{op_id} outcome unknown: {why}", mark, origin=origin)


def undo(
    session,
    store: CalStore,
    op_id: str | None,
    base: Calib,
    floor0: dict[int, int],
    moved: bool,
    why: str,
    origin: dict,
) -> None:
    """Put the machine back as it was and close the journal. Nothing moved: only the journal closes. Otherwise ORIGIN to `floor0` (the whole
    turn each leg read before: nothing moves, the fraction is kept, so the legs read as they did) and the file's zero is the one it had."""
    if op_id is None:  # (the journal was never written: nothing to undo)
        return
    rolling = {**origin, "verb": "rollback"}  # (who asked is the operation's; this write is its undo)
    closed = _closed_by_abort(
        store, op_id
    )  # (a Stop's voiding already restored the file and closed the journal: the abort is done)
    if not moved:
        if not closed:
            store.abort(op_id, ACTOR, why, rolled_back=False, origin=rolling)
        return
    m = session.machine
    m.origin(floor0, origin=rolling)
    session.calib = replace(session.calib, zero=base.zero)  # (the turns the G474 holds stay: its CRC is then ours)
    if not closed:
        store.abort(op_id, ACTOR, why, rolled_back=True, origin=rolling)


def _closed_by_abort(store: CalStore, op_id: str) -> bool:
    """True when the journal entry `op_id` is already closed by an abort (no `pending`, `last_abort` names it): an abort, not a commit,
    so the file is as the rollback left it. Another abort would raise Conflict and hold Enable for an outcome that is known (#208)."""
    doc = store.read()
    return "pending" not in doc and doc.get("last_abort", {}).get("id") == op_id
