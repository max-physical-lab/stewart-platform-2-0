"""Re-zeroing cranks: tell the machine what a leg is, in whatever state it is in, in a moment.

A crank's angle is a whole number of 22.5° turns (the motor's turn, through the 1:16 belt) plus a fraction. The encoder
gives the fraction; the whole turn is a guess the boot takes from the calibration (`turns`), right only for a leg that
stands where it stood when the calibration was made. A leg moved a turn or more while the G474 was off reads wrong by whole
turns, and so does one calibrated by eye. The operator (or a fixture: "the cranks are vertical") knows what the leg truly is.

    plan(calib, q, truth, legs)      the calibration that makes `legs` read `truth`: the whole turns k (the G474's ORIGIN) and
                                     the fraction that is left, the host's `zero` (|zero| < half a turn)
    rezero(session, truth, legs)     check the machine is still, journal the operation (CalStore.begin), apply ORIGIN, check the leg
                                     now reads what it was told, commit (`keep_fraction`: `truth` only picks the whole turn)
    (at open, a dead host's pending operation is settled by host/calrun/reconcile.py from what the G474 holds)

Nothing moves and nothing is written to a drive: the G474 relabels its frame (host/link/wire.py ORIGIN); a drive keeps holding
where it is. Allowed while `off` or `stopped`; a machine that is `on` is stopped first (braked and holding, the same hold),
and is left stopped: Enable resumes where it stands, in the new frame. A camera-still write (`still_read` given, the zero check and the
calibrate) is the exception: it refuses while `on` and never stops a held machine — its truth was measured at the still's pose, so the
write verifies the drives still read that pose's reads and plans from them in one round, never from a newer one: a read-back miss refuses
(and rolls back) instead of planning a fresher still.

The journal (host/cal/calstore.py begin/commit/abort) is written before the G474 moves, so a failure leaves the machine as it was:
a failed operation is rolled back (ORIGIN to the frame the legs read before), and the journal says so. When that cannot be
done (no answer, a refused rollback), `pending` stays, `state` says "unknown", and `hold_enable` refuses Enable until reconcile.
"""

from __future__ import annotations

import logging
import contextlib
import math
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from host import jsonlog
import numpy as np

from host.link import calmodel
from host.link.calmodel import (
    TURN,
    Calib,
    CalibrationError,
)  # (one crank turn, the motor's through the 1:16 belt: host/link/calmodel.py has the one definition)
from host.calrun import zerocheck
from host.rules import zeros
from host.cal.calstore import CalStore, origin_of
from host.cal.camnoise import (
    STILL,
)  # a leg that moved more than this while it was watched is not at rest: no zero is taken from it
from host.safety.continuity import whole_turn  # the one whole-turn rule (host/safety/turnres.py decides with it too)
from host.base.linkvocab import N, LinkError

TOLERANCE = math.radians(
    1.0
)  # after ORIGIN a leg reads its truth within this, or something is wrong (a wrong turn is 22.5°)
ACTOR = "host:rezero"
FRESH_WAIT = 0.5  # link s for the first reading after an ORIGIN: a STATUS comes every tick (~1.25 ms), and a silence past LINK_TIMEOUT (50 ms) reads as a fault
STILL_WAIT_S = 3.0  # link s a leg may take to settle after an ORIGIN before still() refuses it (#1669) or read_after gives up (#1687)
SETTLED = (
    "off",
    "stopped",
)  # the states an ORIGIN is taken in (firmware/g474/core/fw_config.c fw_origin: off or stopped only)
# Write-time match for a camera-still write (#1690 defence in depth): the drives' calibrated reads may differ from the still's paired
# reads by at most this. The encoder count is 22.5°/16384 ≈ 0.0014° (servo42d: 16384 counts a motor rev, a crank turn is one motor rev),
# so counts are negligible beside noise: the bound is the at-rest creep (worst 0.026°/s held, host/calrun/consistency.py) over the
# still-to-write seconds plus the STILL window (0.05°), rounded up. Undetected motion inside it miswrites a fraction by < 0.25°; more refuses.
# The still-to-write latency that bound assumes is enforced, not assumed: a still older than STILL_WRITE_MAX_S — (0.25 − 0.05)° of creep
# room at 0.026°/s ≈ 7.7 s — refuses the write (`_ready`: the age is measured from the still's own time, `still_at`; no time, no write).
WRITE_MATCH_DEG = 0.25
WRITE_MATCH = math.radians(WRITE_MATCH_DEG)  # the same, in rad (rezero compares angles in rad)
STILL_WRITE_MAX_S = (WRITE_MATCH_DEG - 0.05) / 0.026  # s: the still-to-write latency budget above (≈7.7 s)


def plan(calib: Calib, q, truth, legs) -> tuple[dict[int, int], Calib]:
    """(`turns`: leg -> whole turn for ORIGIN, the calibration that holds it) such that each of `legs`, read as `q`, would read `truth`
    (crank rad, the angle it truly stands at). q is the G474's reading; the nearest whole turn is taken, and the fraction left is the zero.
    The window (`turns`) is the one of the pose this is made at, and it decides a cold boot only when a CONFIG names no reference: the host
    always names one (home, or the keeper's last pose: #517: `RtMachine._ref`, written into the CONFIG by sp2-daemon), so a re-zero made off home boots right at home."""
    q, truth = np.asarray(q, float), np.asarray(truth, float)
    turns, zero, k_of = list(calib.turns), list(calib.zero), {}
    for i in legs:
        if not (math.isfinite(q[i]) and math.isfinite(truth[i])):
            raise ValueError(f"leg {i}: no angle to zero from ({q[i]!r} read, {truth[i]!r} wanted)")
        shift, _ = whole_turn(
            float(q[i]), float(truth[i]), TURN
        )  # whole turns the frame is off, the nearest (host/safety/continuity.py: the one rule)
        frame = q[i] + shift * TURN  # what the G474 will read
        k_of[i] = math.floor(frame / TURN)  # its whole turn, ORIGIN's number (the G474 keeps the fraction it reads)
        turns[i], zero[i] = k_of[i], float(truth[i] - frame)
    new = replace(calib, turns=tuple(turns), zero=tuple(zero))
    calmodel.validate(new.to_json())
    return k_of, new


def still(session, seconds: float = 0.3) -> np.ndarray:
    """The crank angles once every leg holds still across one `seconds` window: consecutive samples are compared, and a leg still
    settling (its sag after an ORIGIN) is waited for — judged on the samples, bounded by STILL_WAIT_S of session time, never on
    wall-clock (#1669). ValueError, naming the legs still moving or unknown (a NaN leg is never still), after the bound."""
    a = session.machine.status().q.copy()
    end = session.clock.now() + STILL_WAIT_S
    while True:
        session.clock.sleep(seconds)
        b = session.machine.status().q.copy()
        moved = np.abs(b - a)
        if np.all(moved < STILL):  # (NaN: a leg with no angle: never still)
            return b
        a = b
        if session.clock.now() >= end:
            raise ValueError(
                f"legs {np.flatnonzero(~(moved < STILL)).tolist()} are moving or unknown: a zero is taken at rest"
            )


def _applied_stamp(session, m) -> float:
    """The board stamp of a STATUS generated after the ORIGIN just applied, to date read_after from: the first STATUS whose cfg is the
    post-ORIGIN config's CRC (fw_origin relabels and recomputes cfg_crc in one step, so no earlier STATUS carries it). The newest
    STATUS received when the reply came can predate the apply (a backlogged telemetry frame stamped after it exists: #1976), so
    receipt order cannot date the read. A machine with no cfg to read keeps the received stamp: its statuses are synchronous and
    cannot arrive backlogged. Bounded by FRESH_WAIT link s, like read_after; ValueError when the board never reports the new cfg:
    the relabel is not confirmed, so nothing is judged from its reads."""
    if getattr(m, "msg", None) is None or (expect := getattr(m, "expect", None)) is None:
        return m.status().now
    clock = session.clock
    end = clock.now() + FRESH_WAIT
    while True:
        cur = m.msg
        if cur is not None and cur.cfg == expect:
            return m.status().now
        if clock.now() >= end:
            got = "none" if cur is None else f"{cur.cfg:#x}"
            raise ValueError(
                f"rezero: the G474 reports cfg {got} not the ORIGIN's {expect:#x} within {FRESH_WAIT:g} s: "
                "the relabel is not confirmed, nothing is judged from its reads"
            )
        clock.sleep(0.01)


def read_after(session, sent_after: float, wait: float = FRESH_WAIT) -> np.ndarray:
    """The crank angles of the first settled STATUS the G474 sent after its clock read `sent_after` (a stamp generated after the
    ORIGIN applied, _applied_stamp: one merely received after the reply can predate it, #1976): fresh samples are taken until two in
    a row agree within STILL, as `still` waits for its samples, so a plant still sagging after the relabel is not judged mid-flight
    (#1687). A fault, or a state an
    ORIGIN is not taken in, is never returned. ValueError when no fresh sample arrives within `wait` link s, or none settles within
    STILL_WAIT_S of the first fresh one: nothing is judged from a stale or a still-moving read."""
    m, clock = session.machine, session.clock
    end, settled_by, prev = clock.now() + wait, None, None
    while True:
        st = m.status()
        if st.state in SETTLED and st.now > sent_after:
            q = st.q.copy()
            if prev is not None and np.all(np.abs(q - prev) < STILL):
                return q
            if prev is None:
                settled_by = clock.now() + STILL_WAIT_S  # (the settling bound runs from the first fresh sample)
            prev = q
        now = clock.now()
        if settled_by is None and now >= end:
            raise ValueError(
                f"rezero: no fresh reading {wait:g} s after ORIGIN (the last status: {st.state}"
                + (f", {st.fault}" if st.fault else "")
                + ")"
            )
        if settled_by is not None and now >= settled_by:
            raise ValueError(
                f"rezero: no settled fresh reading {STILL_WAIT_S:g} s after ORIGIN (the last status: {st.state}"
                + (f", {st.fault}" if st.fault else "")
                + ")"
            )
        clock.sleep(0.01)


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


def _landed(store: CalStore, op_id: str) -> tuple[str, dict | None]:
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


def _hold(machine, store: CalStore, op_id: str, why: str, actor: str, origin: dict | None = None) -> None:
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


@dataclass(frozen=True)
class _Prior:
    """The in-memory state a publish replaces, as it was before (the revert's undo; every piece the publish sets is listed here)."""

    calib: Calib
    zeros_unverified: str | None
    host_cal: np.ndarray | None


@dataclass
class _Operation:
    """One rezero call across its rounds: the journal entry it opened, whether the G474 may hold the new frame, and (set when a
    commit's outcome is not known) why the operation is held rather than undone. `zeros_before`: the file's zeros marker before the commit;
    `prior`: the in-memory state the publish replaced (None when no publish ran). Both are what a revert puts back."""

    op_id: str | None = None
    committed: bool = False  # the file took the operation (its journal closed): no undo
    moved: bool = False
    unknown: str | None = None
    voided: bool = False  # (an external turns-proof end ran during staging, against the caller's pre-write epoch: its proof is void)
    published_epoch: int | None = (
        None  # (the turns epoch after the write's own ends: the epoch a proof is taken against)
    )
    publish_hook: Callable[[], None] | None = (
        None  # the caller's part of the publish, under R (calwrites: the crank engine's zero)
    )
    zeros_before: dict | None = None
    prior: _Prior | None = None


def _legs(legs: Iterable[int]) -> list[int]:
    """The legs to re-zero, sorted and unique; ValueError outside 0..N-1."""
    out = sorted(set(int(i) for i in legs))
    if not out or any(not 0 <= i < N for i in out):
        raise ValueError(f"rezero: legs within 0-{N - 1}, got {out!r}")
    return out


def _ready(session, still_read, still_at=None) -> None:
    """Before a re-zero: a direct re-zero settles a held machine; a camera-still write refuses one (it never stops it) and refuses a still
    whose age (`still_at`, wall s, the still row's own time) is unmeasured or past the latency budget the write-match bound assumes
    (STILL_WRITE_MAX_S): reads unmeasured for that long may have crept past the bound unseen — no silent pass (#1690 round 3)."""
    if still_read is None:
        settle_for_zero(session)
        return
    try:
        at = float(still_at)  # type: ignore[arg-type] (a still row's time: malformed is unmeasured, refused below)
    except (TypeError, ValueError):
        at = math.nan
    if not math.isfinite(at):
        raise ValueError("rezero: a camera-still write needs the still's time (still_at): measure again")
    if (age := time.time() - at) < 0:
        raise ValueError(f"rezero: the still's time is {-age:.1f} s in the future: measure again")
    if age > STILL_WRITE_MAX_S:
        raise ValueError(
            f"rezero: the camera still is {age:.1f} s old (more than the {STILL_WRITE_MAX_S:.1f} s its reads may creep "
            f"within {WRITE_MATCH_DEG}° unseen at 0.026°/s): measure again"
        )
    if (state := session.machine.status().state) not in SETTLED:
        raise ValueError(
            f"rezero: not while {state} (off or stopped): a camera-still zero refuses a held machine, it never stops one"
        )


def _planned(q0, base, still_read, legs) -> np.ndarray:
    """The read the write plans from: a camera-still write verifies the drives still read `still_read` (within WRITE_MATCH, no whole-turn
    crossing) and plans from it; without one, the fresh still `q0` itself."""
    if still_read is None:
        return q0
    still_read = np.asarray(still_read, float)
    if still_read.shape != (N,) or not np.isfinite(still_read).all():
        raise ValueError("rezero: the still's reads are not six finite angles")
    moved = np.abs((q0 + base.zero_error) - still_read)
    if not np.all(moved[legs] < WRITE_MATCH):
        bad = [i for i in legs if not moved[i] < WRITE_MATCH]
        raise ValueError(
            f"rezero: leg(s) {bad} moved {np.degrees(moved[bad]).round(3).tolist()}° since the camera still "
            f"(more than {WRITE_MATCH_DEG}°): a fraction measured at the still's pose is not written at another pose"
        )
    planned = still_read - base.zero_error  # (plan from the still's reads: no newer read is planned from)
    crossed = [i for i in legs if math.floor(q0[i] / TURN) != math.floor(planned[i] / TURN)]
    if crossed:
        raise ValueError(
            f"rezero: leg(s) {crossed} moved across a whole-turn boundary since the camera still: "
            "the still's turn is not written at another pose"
        )
    return planned


def rezero(
    session,
    truth,
    legs: Iterable[int] = range(N),
    path=None,
    keep_fraction: bool = False,
    lock_timeout: float = 10.0,
    origin: dict | None = None,
    stops=None,
    epoch: int | None = None,
    publish_hook: Callable[[], None] | None = None,
    camera: bool = False,
    still_read=None,
    still_at=None,
    turns_epoch_before: int | None = None,
) -> dict:
    """Make each of `legs` read `truth[i]` (crank rad, true angle). `camera`: the truth is a near-home camera still's (#1690), so the commit writes
    the zeros trusted (set_legs); away from home callers pass camera=False with keep_fraction (whole turns only, the zeros stay doubted).
    `still_read`: the calibrated crank reads paired with the camera still the truth came from (rad, all legs). Given, the write refuses while the
    machine is `on` (never settling it) and when the drives no longer read `still_read` within WRITE_MATCH — a fraction measured at one pose is
    never written at another — and plans from `still_read` in that one round, never from a newer read: a read-back miss after ORIGIN refuses
    and rolls back (the caller measures again) rather than planning a fresher still. `still_at` (wall s, the still row's own time) is then
    required: its age is measured against STILL_WRITE_MAX_S, the latency the match bound assumes, and an unmeasured or over-budget age
    refuses (`_ready`). `still_read` ungiven (a fixture, a direct re-zero), the machine is settled first and the rounds plan from fresh stills.
    `turns_epoch_before`: the caller's turns epoch captured before the write (#1690 round 3): an external end during staging changes it before
    the round, and the result then says "voided" (its proof is void) and carries "epoch", the epoch after this write's own ends, for the
    caller to prove against.
    ValueError: refused or not at rest; the machine, then, is as it was
    (the legs are read from the settled STATUS sent after ORIGIN (`read_after`); a leg that reads wrong is asked again — three times, or once for a
    camera-still write; then ORIGIN is undone). Returns {"legs", "turns", "zero", "read", "rev"}:
    what was set, what each leg reads now, and the file's rev. Conflict: another writer changed the calibration since it was loaded, before
    anything moved. `lock_timeout`: the calhist wait (calstore.LOCK_WAIT_S from the command thread; 0.05 from calwrites.zero_apply, which runs under the tick's lock).
    The runner's lock R is held only for O(1) work (#230): the stills, the settle and read waits, the journal, ORIGIN and the store's writes run
    outside it; the publish (`_publish`) runs under R through `stops.commit(epoch, R, ...)`, which checks the Stop count `epoch` (the count the
    command was admitted under) there. A Stop before the journal discards with nothing written; a Stop after the commit reverts it
    (`_revert_published`): the G474 relabel goes back, the file's legs return to `base`, and nothing is published. A failure before the commit
    undoes the ORIGIN as before."""
    legs = _legs(legs)
    origin = (
        origin_of("unknown", verb="rezero") if origin is None else origin
    )  # (every caller names its source; see calstore.origin_of)
    truth = np.asarray(truth, float)
    m = session.machine
    admitted(stops, epoch)
    _ready(session, still_read, still_at)
    base = m.calib
    store = CalStore(
        path if path is not None else session.calib_path, geom=session.geom, lock_timeout=lock_timeout
    )  # (the session's own file: a SIM session never writes the hub's)
    q_plan = _planned(still(session), base, still_read, legs)
    floor0 = {i: math.floor(q_plan[i] / TURN) for i in legs}
    op = _Operation(publish_hook=publish_hook)
    misses: list[np.ndarray] = []
    rounds = (
        1 if still_read is not None else 3
    )  # (a camera-still write plans its one round from the still's reads: never a newer read)
    try:
        for r in range(rounds):
            q = q_plan if r == 0 else still(session)
            result, miss = zero_round(
                session,
                store,
                op,
                legs,
                truth,
                q,
                keep_fraction,
                origin,
                base,
                floor0,
                stops,
                epoch,
                camera,
                turns_epoch_before,
            )
            if result is not None:
                return result
            misses.append(miss)
        raise ValueError(
            f"rezero: legs read {np.degrees(misses[-1]).round(2).tolist()}° off after {'one try' if rounds == 1 else 'three tries'}: not saved"
        )
    except BaseException as e:
        if (
            op.unknown is not None and op.op_id is not None
        ):  # no ORIGIN and no abort: the file's state is not known, so the machine is held until reconcile
            _hold(m, store, op.op_id, op.unknown, ACTOR, origin)
            raise
        if (
            not op.committed
        ):  # (the file took the operation: its journal is closed, nothing to undo or abort: round 18 #208)
            _undo_failed(session, store, op, base, floor0, e, origin)
        raise


def _undo_failed(
    session, store: CalStore, op: _Operation, base: Calib, floor0: dict[int, int], e: BaseException, origin: dict
) -> None:
    """A rezero that failed before its commit: the ORIGIN is undone (`undo`). A failed undo is held when a leg moved, else logged (the
    journal entry stays for the next open)."""
    m = session.machine
    try:
        undo(session, store, op.op_id, base, floor0, op.moved, f"{type(e).__name__}: {e}", origin)
    except Exception as undo_err:  # noqa: BLE001 (the rollback or its journal entry failed: the outcome is unknown until reconcile)
        if (
            op.moved and op.op_id is not None
        ):  # (nothing moved: the journal entry stays and the next open settles it; the G474 is as it was, Enable is fine)
            _hold(m, store, op.op_id, f"rollback failed ({undo_err})", ACTOR, origin)
        else:
            jsonlog.event(
                logging.getLogger(__name__),
                logging.ERROR,
                "rollback_failed",
                f"rezero: rollback failed, not held ({undo_err!r}); the journal entry stays for the next open",
            )


def settle_for_zero(session) -> None:
    """A machine that is on is stopped first (braked and holding, the same hold as a stop); a zero is taken only off or stopped."""
    m = session.machine
    if m.status().state == "on":
        try:
            m.power("stop")
        except (ValueError, LinkError):  # (somebody stopped it a moment ago: the status read here was older)
            pass
        for _ in range(100):
            session.clock.sleep(0.02)
            if m.status().state == "stopped":
                break
    state = m.status().state
    if state not in ("off", "stopped"):
        raise ValueError(f"rezero: not while {state} (off or stopped)")


def admitted(stops, epoch: int | None) -> None:
    """The Stop check before this operation writes or moves anything (ValueError: a Stop was admitted since the command). Brief: the admission
    lock alone (StopAdmission.lock); None: no check (a caller with no command: the tests, the fold)."""
    if stops is not None:
        with stops.lock:
            stops.check(epoch)


def zero_round(
    session,
    store: CalStore,
    op: _Operation,
    legs: list[int],
    truth,
    q,
    keep_fraction: bool,
    origin: dict,
    base: Calib,
    floor0: dict[int, int],
    stops=None,
    epoch: int | None = None,
    camera: bool = False,
    turns_epoch_before: int | None = None,
) -> tuple[dict | None, np.ndarray]:
    """One round: journal the operation, ORIGIN, read the legs back. (the result when they read the truth and the file took it, else None;
    how far each leg read from its truth). `turns_epoch_before` is the caller's pre-write turns epoch: an external end since it (during
    staging, before this round) marks the operation voided — the write still lands, its proof does not."""
    m = session.machine
    if turns_epoch_before is not None and zeros.turns_epoch(m) != turns_epoch_before:
        op.voided = True
    want = truth
    if keep_fraction:
        # the truth picks the whole turn only, and only where it is past its own error (zerocheck.turns_off)
        have = q + m.calib.zero_error
        want = have + zerocheck.turns_off(np.degrees(truth - have)) * TURN
    k_of, new = plan(m.calib, q, want, legs)
    admitted(stops, epoch)  # (a Stop before the journal: nothing is written)
    doc = store.begin(
        "rezero",
        ACTOR,
        payload(legs, k_of, want, new, floor0, camera),
        expect_rev=base.rev,
        op_id=op.op_id,
        seed=None if store.path.exists() else base.to_json(),
        origin=origin,
    )  # (the file's first version: the base, as it was)
    op_id = doc["pending"]["id"]
    op.op_id = op_id
    admitted(stops, epoch)  # (a Stop after the journal, before the relabel: the undo closes the journal; nothing moved)
    try:
        m.origin(k_of, origin=origin)
    except ValueError:  # refused by the G474: this round moved nothing (an earlier one may have)
        raise
    except (
        LinkError
    ) as e:  # no answer: the G474 may hold the new frame; the journal stays open for reconcile, as after a crash here
        op.unknown = f"origin outcome unknown ({type(e).__name__}: {e})"
        raise
    except BaseException:  # no answer: the G474 may hold the new frame
        op.moved = True
        raise
    op.moved = True
    mark = _applied_stamp(
        session, m
    )  # (a STATUS generated after the ORIGIN applied, not merely received after its reply: #1976)
    read = read_after(session, mark if math.isfinite(mark) else -math.inf) + new.zero_error
    miss = np.abs(read - want)[legs]
    if not np.all(miss < TOLERANCE):
        return None, miss
    doc = _commit_zero(
        session, store, op, op_id, legs, new, read - new.zero_error, origin, base, floor0, stops, epoch, camera
    )
    return {
        "legs": legs,
        "turns": {i: new.turns[i] for i in legs},
        "zero": {i: new.zero[i] for i in legs},
        "read": read[legs],
        "rev": doc["rev"],
        "epoch": op.published_epoch,
        "voided": op.voided,
    }, miss


def _seed_keeper(session, calib: Calib, rev: int, what: str, proved=None) -> None:
    """The keeper's reference (a file write), written only after the state it names is settled: its failure is logged loudly and is never the
    operation's outcome — the calibration above stands, and the keeper keeps the pose it holds."""
    try:
        if proved is None:
            session.keeper.seed(calib, rev)
        else:
            session.keeper.seed(calib, rev, proved=proved)
    except Exception as e:  # noqa: BLE001 (the seed is a file write after the commit: said, not the operation's verdict)
        jsonlog.event(
            logging.getLogger(__name__),
            logging.ERROR,
            "keeper_seed_failed",
            f"rezero: {what} ({type(e).__name__}: {e}); the calibration stands, the keeper keeps its old pose",
        )


def _commit_zero(
    session,
    store: CalStore,
    op: _Operation,
    op_id: str,
    legs: list[int],
    new: Calib,
    raw,
    origin: dict,
    base: Calib,
    floor0: dict[int, int],
    stops=None,
    epoch: int | None = None,
    camera: bool = False,
) -> dict:
    """Commit the operation to the file (a store write, outside R), then publish it in memory under R (`_publish`, through the Stop check).
    A commit that raised is settled by what the file holds (_landed): done when it landed, held when unknown, raised when it did not. A Stop
    that came since the command was admitted voids a committed operation that is not yet published: `_revert_published` puts it back."""
    op.zeros_before = store.read().get(
        "zeros"
    )  # (the marker the file held: a revert puts it back, not a fresh "unverified")
    try:
        doc = store.commit(op_id, ACTOR, set_legs(legs, new, raw, camera), f"rezero legs {legs}", origin=origin)
    except Exception as commit_err:  # (the file may have taken the operation and only its history index failed: then it is done, not undone)
        state, landed = _landed(store, op_id)
        if (
            state == "unknown"
        ):  # the file may hold the new frame: hold, never ORIGIN back or abort (the caller's handler)
            op.unknown = f"commit outcome unknown ({type(commit_err).__name__}: {commit_err})"
        if state != "landed" or landed is None:
            raise
        doc = landed
    op.committed = True  # (the journal is closed: a failure before the publish is reverted below, not undone by the journal; see rezero)

    def publish() -> None:
        op.prior = _snapshot(session)  # (before the first write: a publish that fails part-way is undone in full)
        _publish(session, new, doc, base)
        if op.publish_hook is not None:
            op.publish_hook()

    try:
        if stops is None:
            with session.runner.lock:
                publish()
        else:
            stops.commit(epoch, session.runner.lock, publish)  # the Stop check, then the publish, under R
    except Exception:  # (a Stop since the command refuses the publish: ValueError; any other failure of the publish is reverted the same way)
        _revert_published(
            session, store, base, legs, floor0, origin, op_id, op
        )  # nothing is published, the file and the G474 go back
        raise
    if (
        session.keeper is not None
    ):  # the commit's own reference (and the one exit from a continuity hold: host/safety/lastpose.py): a file write, so after R (#263)
        _seed_keeper(
            session,
            replace(new, rev=doc["rev"]),
            doc["rev"],
            "the keeper seed failed after the publish",
            proved=legs,
        )
    op.published_epoch = zeros.turns_epoch(
        session.machine
    )  # (every own end — ORIGIN, publish, keeper seed — has counted by now: a caller's proof is taken against this epoch)
    return doc


def _snapshot(session) -> _Prior:
    """The in-memory state a publish is about to replace (taken under R, right before the publish writes)."""
    m = session.machine
    return _Prior(session.calib, m.zeros_unverified, session.host.cal)


def _publish(session, new: Calib, doc: dict, base: Calib) -> None:
    """The committed calibration in memory (under R; O(1)): the session's and the machine's calibration take `new` at the file's rev, and the
    host's running zero becomes `new`'s zero plus every trim that landed on top of the file's zero since the stage (`host.cal` less `base`'s
    zero, per leg), so an operator's trim is neither lost nor overwritten by the re-zero (#230). The keeper's reference is written after R is
    released (`_commit_zero`, #263)."""
    m, host = session.machine, session.host
    # a new zero (and a doubt) ends the turns-proven state before it is written: this publish is under R (review #1030)
    zeros.end_turns_proven(m)
    running = new.zero_error if host.cal is None else new.zero_error + (np.asarray(host.cal, float) - base.zero_error)
    session.calib = replace(new, rev=doc["rev"])
    m.zeros_unverified = zerocheck.flags(doc.get("zeros"))  # (the checks are the hub's: see host/calrun/zerocheck.py)
    host.cal = running if np.abs(running).max() > 0 else None


def _restore_legs(legs: list[int], base: Calib, zeros_before: dict | None):
    """The store's apply of a revert: the legs back to `base`, and the file's zeros marker back to what it was before the commit (not a
    fresh unverified one: the re-zero made no check that a revert could have lost)."""
    apply = set_legs(legs, base, None)  # (a revert's marker is put back below: no truth pose of its own)

    def restore(doc: dict) -> None:
        apply(doc)
        if zeros_before is None:
            doc.pop("zeros", None)
        else:
            doc["zeros"] = zeros_before

    return restore


def _revert_published(
    session,
    store: CalStore,
    base: Calib,
    legs: list[int],
    floor0: dict[int, int],
    origin: dict,
    op_id: str,
    op: _Operation,
) -> None:
    """A committed re-zero that a Stop voided, or whose publish failed, before it held: the G474's frame goes back to `floor0` (nothing moves),
    the file's legs are written back to `base` with the zeros marker it had (a new rev, which the session adopts so the next write does not
    conflict), and every piece of memory the publish replaced goes back (`_restore_memory`). Memory must match the G474, never the file:
    by the time the file write is tried the G474 already holds `floor0`, and the device memory interprets every crank reading (observation
    is open during the hold), so adopting the file's committed turns would read whole turns off. A failed file write therefore holds Enable
    — the hold records that the file disagrees — and memory goes back to `base`/`prior`; reconcile on the next open resolves file vs G474."""
    m = session.machine
    rolling = {**origin, "verb": "rollback"}
    try:
        m.origin(floor0, origin=rolling)
    except Exception as e:  # noqa: BLE001 the G474 did not go back: the outcome is held until reconcile, and the error is the caller's refusal
        _hold(m, store, op_id, f"revert failed ({type(e).__name__}: {e})", ACTOR, origin)
        return
    doc = None
    try:
        doc = store.update(
            ACTOR,
            f"rezero {op_id} reverted: a Stop came before it was published",
            _restore_legs(legs, base, op.zeros_before),
            origin=rolling,
        )
    except Exception as e:  # noqa: BLE001 the file did not take the revert: held (it records the disagreement), and memory goes back to base/prior below, matching the G474 at floor0 — never the file's committed turns
        _hold(m, store, op_id, f"revert failed ({type(e).__name__}: {e})", ACTOR, origin)
    with session.runner.lock:  # (O(1), in memory: the file's write above ran outside R)
        _restore_memory(session, base, op.prior, doc)
    if (
        op.prior is not None and session.keeper is not None
    ):  # (the keeper's reference went to the published calibration: back to the one it holds now; a file write, so outside R)
        _seed_keeper(session, session.calib, session.calib.rev, "the keeper seed failed after the revert")


def _restore_memory(session, base: Calib, prior: _Prior | None, doc: dict | None) -> None:
    """The in-memory undo (under R, O(1)): the publish's pieces go back to `prior` (none when no publish ran: the machine's zero is then
    `base`'s). `doc` is the revert write's own doc, so it is not None only when that write succeeded — the file then holds `base`'s legs
    again, and the session adopts its rev (so the next write does not conflict) and `zeros_unverified` is what the restored file says. When
    the write failed (`doc` is None) memory stays at `base`/`prior`, matching the G474 the revert's ORIGIN already put back: the file's
    committed turns are never adopted here."""
    m = session.machine
    # the undo writes zeros back: the state ends first, as the publish did (host/rules/zeros.py)
    zeros.end_turns_proven(m)
    if prior is not None:
        session.calib, m.zeros_unverified, session.host.cal = (prior.calib, prior.zeros_unverified, prior.host_cal)
    else:
        session.calib = replace(session.calib, zero=base.zero)
    if (
        doc is not None
    ):  # (a revert that landed: the file holds `base`'s legs at a new rev — adopt the rev, never turns from a failed write)
        session.calib = replace(base, rev=doc["rev"])
        m.zeros_unverified = zerocheck.flags(doc.get("zeros"))
