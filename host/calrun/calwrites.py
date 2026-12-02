"""The calibration writes (`calrun.trim`, `calrun.current`, `calrun.zero.apply`, `calrun.restore`): every one goes
through host/cal/calstore.py (CalStore.update: under its lock, guarded by the rev the page read), and the drives must be where the verb says.
Split from the former calverbs module (33c92382): the reads are host/calrun/calreads.py, the other calrun actions host/calrun/calhandlers.py, the dispatch the verb
registry (host/served/realcmd.py REAL_HANDLERS). The write functions take an Engine (host/cranklevel/rigengine.py) and act on it; `crank_write` is the
crank-level rig's door (its lock, its own checks; the skip source is host/calrun/skipapply.py's); on the platform rig zero.apply alone goes through,
to the same rezero (`platform_zero`: the exit from a continuity hold, host/safety/lastpose.py).

A file that is not there is never created by a verb on an emulator (its default path is the real machine's file): `_no_file`.
The bounds of a verb's numbers (|deg| <= 2, the working current's range) are the verb table's (host/contract/verbs.py `check`), not repeated here."""

from __future__ import annotations


import numpy as np

from host.cal import calhist
from host.calrun import rezero
from host.link import wire
from host.cal import calib as _calib
from host.link import calmodel
from host.calrun.calreads import store
from host.cal.calstore import LOCK_WAIT_S, Conflict, origin_of
from core.profile import min_jerk
from host.base.refused import Refused
from host.base.rigdata import TRIM_PEAK
from host.rules.rigmap import to_crank
from host.cranklevel.rigengine import Engine

MINJERK_PEAK = min_jerk(0.5)[1]  # 1.875: the min-jerk profile's peak speed (du/dτ at τ = ½): a ramp of `dq` lasts `MINJERK_PEAK·|dq|/peak`
ZERO_SOURCES = ("manual", "skip", "landing")  # calrun.zero.apply's sources: manual; skip (host/calrun/skipapply.py); landing (the reads confirmed)


def save_zero(base: calmodel.Calib, zero: tuple, reason: str, geom: dict | None = None, origin: dict | None = None) -> calmodel.Calib:
    """The trimmed zero (crank rad, all six legs), as calib.trim_put saves it."""
    doc = _calib.store_write(base, "host:trim", reason, _calib.trim_put(zero, calhist.now()), ("zero",), lock_timeout=LOCK_WAIT_S, geom=geom, origin=origin)
    return _calib.adopt(base, doc, zero)


def _conflict(e: Conflict) -> Refused:
    if e.kind == "locked":
        return Refused("calibration busy: retry")
    if e.kind == "held":
        return Refused(str(e))
    return Refused(
        f"calibration changed on disk by {e.by or 'another writer'}: this page holds the file as it was, so a change made from it "
        "would overwrite that writer's. Reload the page, then repeat the change"
    )


def _no_file() -> Refused:
    return Refused("no calibration file behind this session (the emulator): trim and current need the real machine")


def trim(eng: Engine, leg: int, deg: float, origin: dict | None = None, stops=None, epoch: int | None = None) -> str:
    """Leg `leg`'s theta moves by deg now: its raw command shifts by dq and its zero by -dq, so the theta it is called stays and the leg
    really moves (a min-jerk ramp). The zero is saved at once, whatever its size; memory moves only once the store has taken it.
    Under eng.lock: the checks, then the store write (`stops.commit`: the Stop check, the write, the Stop check again), then the memory update.
    A Stop that came during the write rolls the file's zero back and refuses the trim, so nothing moves. The Stop's run takes eng.lock too,
    so it never interleaves with the memory update. Lock order: engine, then admission (the admission lock is never held over the disk)."""
    s = eng.s
    with eng.lock:
        if eng.m.status().state != "on" or eng.c_deg is None:
            raise Refused(f"the machine is {eng.m.status().state}: Enable first (the leg moves when you press)")
        if s.calib.rev is None:
            raise _no_file()
        if eng.run_live():
            raise Refused("a run is under way")
        if eng.ramp_deg and not eng.ramp_deg.get("trim"):
            raise Refused("a move is under way")
        if not (0 <= leg < 6 and np.isfinite(deg) and deg != 0):
            raise Refused("trim: a leg (0-5) and a step in degrees (not 0)")
        dq = to_crank("crank", np.full(6, float(deg)))[leg] - to_crank("crank", np.zeros(6))[leg]  # the raw change of +deg in theta: even -deg, odd +deg
        z = eng.zero_deg.copy()
        z[leg] -= dq
        held = eng.ramp_deg.get("theta_deg") if eng.ramp_deg and eng.ramp_deg.get("trim") else None
        theta0 = held if held is not None else eng.zero_deg + eng.c_deg  # the reading a trim ramp holds (settle_trim; a composed trim keeps it)
        prev_zero = eng.zero_deg.copy()
        reason, org = f"trim id{leg + 1} {deg:+g}", origin or origin_of("trim", verb="calrun.trim")

        def write() -> calmodel.Calib:
            try:
                return save_zero(s.calib, tuple(float(x) for x in np.radians(z)), reason, s.geom, org)
            except Conflict as e:
                raise _conflict(e) from e

        def rollback(new: calmodel.Calib) -> None:
            # the file is back where it was (a new rev: the session adopts it); the memory never moved, its rev must follow the file's
            s.calib = eng.m.calib = _roll_back(eng, new, prev_zero, origin)

        try:
            new = write() if stops is None else stops.commit(epoch, write, rollback, trim=True)
        except ValueError as e:  # (a Stop since the command, before or during the write: refused, nothing moved)
            raise Refused(str(e)) from e
        s.calib = eng.m.calib = new
        s.host.cal = new.zero_error if np.abs(new.zero_error).max() > 0 else None
        eng.zero_deg = z
        target = (eng.ramp_deg["c0_deg"] + eng.ramp_deg["dq_deg"]) if eng.ramp_deg else eng.c_deg.copy()
        target[leg] += dq
        eng.ramp_deg = {
            "c0_deg": eng.c_deg.copy(),
            "dq_deg": target - eng.c_deg,
            "T": max(0.3, MINJERK_PEAK * float(np.abs(target - eng.c_deg).max()) / TRIM_PEAK),
            "t0": None,
            "legs": [j for j in range(6) if abs(target[j] - eng.c_deg[j]) > 1e-9],
            "th_deg": None,
            "trim": True,
            "theta_deg": theta0,
        }
        eng.task = f"trim id{leg + 1} {deg:+g}"
        eng.log("trim leg", leg, deg, "raw", round(dq, 3), "zero now", round(float(z[leg]), 3))
    return f"id{leg + 1} {deg:+g}°"


def _roll_back(eng: Engine, written, prev_zero, origin) -> calmodel.Calib:
    """The file's zero is written back to `prev_zero` after a Stop voided a trim during its write: the rollback is a store write of its own (the
    rev moved twice), so the session adopts the rolled-back calibration. Returns it."""
    s = eng.s
    try:
        return save_zero(written, tuple(float(x) for x in np.radians(prev_zero)), "trim rolled back: a Stop came during its write", s.geom, origin or origin_of("trim", verb="calrun.trim"))
    except Conflict as e:
        raise _conflict(e) from e


def current(eng: Engine, ma: list[float], origin: dict | None = None, stops=None, epoch: int | None = None) -> str:
    """The drives' working current (calibration `current_ma`, mA, six legs). The G474 takes it in a CONFIG, and a CONFIG only while it is off
    (firmware rule: the wiring is never re-mapped under power), so only then; the Enable after boots the drives with it (RAM only).
    The check, the store write and the CONFIG are one step under eng.lock: a refusal comes before the file changes. The commit (the store write,
    the adoption, the CONFIG) runs under the admission helper with the command's `epoch`: a Stop since refuses it, nothing written."""
    s, m = eng.s, eng.m
    with eng.lock:
        st = m.status()
        if st.state != "off":
            raise Refused(f"the machine is {st.state}: the G474 takes a current only while off (release first)")
        if s.calib.rev is None:
            raise _no_file()
        vals = [int(round(x)) for x in ma]
        if len(vals) != 6 or not all(wire.CURRENT_MIN <= x <= wire.CURRENT_MAX for x in vals):
            raise Refused(f"current: six values {wire.CURRENT_MIN}-{wire.CURRENT_MAX} mA")

        def write() -> tuple:
            prev = s.calib
            try:
                doc = _calib.store_write(
                    prev,
                    "host:current",
                    f"current {vals}",
                    lambda d: d.update(current_ma=list(vals)),
                    ("current_ma",),
                    lock_timeout=LOCK_WAIT_S,
                    origin=origin or origin_of("current", verb="calrun.current"),
                )
            except Conflict as e:
                raise _conflict(e) from e
            new = _calib.adopt(prev, doc, prev.zero)
            s.calib = new
            return prev, new

        def rollback(done: tuple) -> None:
            prev, new = done  # a Stop came during the write: the file is back at the rev it had (a new rev), memory with it
            back = store().restore(prev.rev, "host:current", "rolled back: a Stop came during the write", expect_rev=new.rev, origin=origin or origin_of("current", verb="calrun.current"))
            s.calib = _calib.adopt(new, back, prev.zero)

        _, new = write() if stops is None else stops.commit(epoch, write, rollback)
        m.calib = new
        m.set_calib(new)  # (the supervision sends the CONFIG to the off G474 at once: RealMachine.set_calib; under eng.lock, after the commit)
        eng.task = f"current {vals}"
        eng.log("current", vals)
    return f"current {vals} mA: sent to the off G474; Enable boots the drives with it"


def zero_apply(
    eng: Engine,
    legs: list[int],
    truth_deg: list[float] | None,
    expect_rev: int | None,
    keep_fraction: bool = False,
    source: str = "manual",
    origin: dict | None = None,
    stops=None,
    epoch: int | None = None,
) -> str:
    """calrun.zero.apply{source:"manual"}: make `legs` read `truth_deg` (theta, deg; the page's operator measured them). Refused unless the
    machine is off or stopped and the file's rev is `expect_rev`. The only route to host/calrun/rezero.py's rezero.
    source "landing": the operator confirms the machine stands where it reads (no leg a whole turn off): the reads are the truth and stay
    as they read (nothing moves; the whole turns go into the G474's counter, as every rezero does), and the reference is seeded (the first
    one, or one lost; host/safety/lastpose.py seed)."""
    # KNOWN TICK STALL (not fixed here): zero_apply holds eng.lock (the tick's lock) through rezero, and the store write is
    # inside it. Measured on oscar, 2026-12-01 (calstore's CalStore.update, fullsync): median 10-14 ms, p99 16 ms quiet and 39-66 ms at
    # load ~110, max 143 ms under load. So the 1 kHz tick waits for the write each time a zero is applied; rezero's own compute is not timed.
    # The 0.05 s here is the wait for calstore's lock only (a contended lock is refused, not waited on).
    out = zero_from_truth(
        eng.s,
        legs,
        None if truth_deg is None else to_crank("crank", truth_deg),
        expect_rev,
        keep_fraction,
        source,
        0.05,
        origin or origin_of(source, verb="calrun.zero.apply"),
        stops=stops,
        epoch=epoch,
    )
    eng.zero_deg = np.degrees(eng.s.calib.zero_error)
    if eng.ramp_deg and eng.ramp_deg.get("trim"):  # a trim ramp under way (a Stop or a fault left it): the zero just written is the truth, the
        eng.ramp_deg = None  # ramp's remainder must not resume on it later. Defensive: the tick's do_stop drops a ramp too, but a tick may not run
    eng.log(f"zero.apply source={source}: legs {legs}")
    return f"zeroed {legs}: turns {out['turns']}"


def fold_zero_apply(eng: Engine, legs: list[int], theta_deg: list[float]) -> str:
    """The crank rig's whole-turn fold (host/cranklevel/rigfold.py, through the engine's persist_zero): the zero of `legs` made from the rig's
    own theta, through zero_apply, so the fold is the same re-zero as a page's."""
    return zero_apply(eng, legs, theta_deg, eng.s.calib.rev, source="fold")


def platform_zero(live, msg: dict, origin: dict | None = None, epoch: int | None = None) -> str:
    """calrun.zero.apply on the platform rig (the same checks and the same rezero as the crank-level rig's zero_apply): its truth is the
    model's crank angles (deg), which is what the platform's reads and Calibrate panel say. The only exit from a continuity hold there.
    `epoch`: the Stop count the command was admitted under; a Stop since voids it (checked under the runner's lock, as the crank rig's eng.lock)."""
    if msg.get("source") not in ("manual", "landing"):
        raise ValueError(f"zero.apply: source {msg.get('source')!r} on the platform rig: manual or landing")
    from host.cranklevel.rigverbs import legs_of  # (the legs' vocabulary: 'all', one, a list, a comma string)  # lazy: defers numba

    legs = legs_of(msg["legs"])
    s = live.session
    with s.runner.lock:  # (the command thread may wait for the tick's lock)
        live.stops.check(epoch)  # (early: a voided command moves nothing; the commit is guarded again in rezero)
        out = zero_from_truth(
            s,
            legs,
            msg.get("truth_deg"),
            expect_rev(msg),
            msg.get("keep_fraction") is True,
            msg["source"],
            10.0,
            origin or origin_of(msg["source"], verb="calrun.zero.apply"),
            stops=live.stops,
            epoch=epoch,
        )
    return f"zeroed {legs}: turns {out['turns']}, rev {out['rev']}"


def expect_rev(msg: dict) -> int | None:
    """The calibration rev the page saw (None: not sent; zero_from_truth refuses that unless the source is a landing)."""
    rev = msg.get("expect_rev")
    return None if rev is None else int(rev)


def zero_from_truth(
    s, legs: list[int], truth_deg, expect_rev: int | None, keep_fraction: bool, source: str, lock_timeout: float, origin: dict | None = None, stops=None, epoch: int | None = None
) -> dict:
    """Both rigs' zero.apply on session `s`: refused unless off or stopped and at the rev the page saw; `truth_deg` crank deg (model)."""
    st = s.machine.status()
    if st.state not in ("off", "stopped"):
        raise Refused(f"the machine is {st.state}: zero it off or stopped")
    if s.calib.rev is None:
        raise _no_file()
    if expect_rev is None and source != "landing":
        raise Refused("zero.apply: expect_rev (the calibration rev the page saw) is needed")
    if expect_rev is not None and expect_rev != s.calib.rev:
        raise Refused(f"calibration rev {s.calib.rev}, the page has {expect_rev}: reload")
    if source == "landing":
        truth, keep_fraction = np.asarray(st.q, float) + s.calib.zero_error, True  # (rezero's own `have`: the reads, as calibrated)
    elif truth_deg is None or len(truth_deg) != 6:
        raise Refused("zero.apply: truth_deg (six crank values, deg) is needed for source manual")
    else:
        truth = np.radians(np.asarray(truth_deg, float))
    try:
        guard = None if stops is None else (lambda write, rollback: stops.commit(epoch, write, rollback))  # (the commit point, optimistic: see rezero)
        return rezero.rezero(s, truth, legs, keep_fraction=keep_fraction, lock_timeout=lock_timeout, origin=origin, guard=guard)
    except Conflict as e:
        raise _conflict(e) from e


def restore(live, msg: dict, origin: dict | None = None) -> dict:
    """calrun.restore: the file as it was at `rev`, as a new rev. Only while the machine is off, and at the rev the page saw."""
    if live.session.machine.status().state != "off":
        raise ValueError("restore: the machine is not off (the calibration is written only with the drives off)")
    s = store()
    if int(msg["expect_rev"]) != s.rev():
        raise ValueError(f"calibration rev {s.rev()}, the page has {msg['expect_rev']}: reload")
    try:
        # (the commit through the admission helper with the command's epoch: a Stop admitted since refuses it; one admitted during it rolls it back)
        before = s.rev()
        doc = live.stops.commit(
            live.admitted_epoch(),
            lambda: s.restore(int(msg["rev"]), "cal:restore", f"restore rev {msg['rev']}", expect_rev=int(msg["expect_rev"]), origin=origin or origin_of("restore", verb="calrun.restore")),
            lambda done: s.restore(before, "cal:restore", "rolled back: a Stop came during the restore", expect_rev=done["rev"], origin=origin or origin_of("restore", verb="calrun.restore")),
        )
    except (Conflict, KeyError) as e:
        raise ValueError(str(e)) from e
    return {"rev": doc.get("rev")}


def crank_write(live, action: str, msg: dict, who: str | None = None, client: str | None = None, skip=None) -> str:
    """calrun.trim / current / zero.apply on the crank-level rig: through the rig's lock, on its engine. `manual` is the page's measured
    truth, `landing` the reads the operator confirmed; source `skip` is `skip(live, eng, msg, origin=)` (host/calrun/skipapply.apply, passed
    by the handler), run under the same lock."""
    from host.cranklevel.rigverbs import legs_of  # the rig's own vocabulary, loaded for the crank-level writes only  # lazy: defers numba

    org = origin_of(str(msg.get("source") or action), verb=f"calrun.{action}", who=who, client=client)  # (the page's ask, for every write it makes)
    if live.crank is None and action == "zero.apply":
        return platform_zero(live, msg, org, epoch=live.admitted_epoch())  # (a Stop admitted after this zero.apply voids it)
    if live.crank is None and action == "trim":
        from host.calrun import caltrim  # the platform rig's trim: an increment taken in any state (user 11-30)  # lazy: keeps host.server startup unchanged

        epoch = live.admitted_epoch()  # (a Stop admitted after this command voids the increment: checked under the runner's lock)
        return caltrim.trim(live, int(msg["leg"]), float(msg["deg"]), origin=org, epoch=epoch)
    if live.crank is None:
        raise ValueError(f"calrun.{action}: this machine is not a crank-level rig")
    eng = live.crank
    if action == "trim":  # takes eng.lock itself: the check, the store write and the memory update are one step (see trim)
        epoch = live.admitted_epoch()
        return trim(eng, int(msg["leg"]), float(msg["deg"]), origin=org, stops=live.stops, epoch=epoch)
    if action == "current":  # likewise (see current)
        return current(eng, [float(x) for x in (msg["ma"] if isinstance(msg["ma"], list) else [msg["ma"]] * 6)], origin=org, stops=live.stops, epoch=live.admitted_epoch())
    # zero.apply and skip hold eng.lock through rezero: rezero reads the session's zero, turns and reference as one state, and writes it.
    # The tick stalls for that write (the known stall: see calwrites.zero_apply)
    epoch = live.admitted_epoch()  # (a Stop admitted after this zero.apply voids it: checked under the lock, before anything is written)
    with eng.lock:
        live.stops.check(epoch)  # (early: a voided command moves nothing; the commit is guarded again in rezero)
        if msg.get("source") == "skip":
            if skip is None:
                raise ValueError("zero.apply source skip: no skip writer on this path")
            return skip(live, eng, msg, origin=org, epoch=epoch)
        if msg.get("source") not in ("manual", "landing"):
            raise ValueError(f"zero.apply: source {msg.get('source')!r}: manual, landing or skip")
        rev = msg.get("expect_rev")
        return zero_apply(
            eng, legs_of(msg["legs"]), msg.get("truth_deg"), None if rev is None else int(rev), msg.get("keep_fraction") is True, source=msg["source"], origin=org, stops=live.stops, epoch=epoch
        )


def settle_trim(eng: Engine) -> bool:
    """A Stop on the crank rig (stopScript, power stop; the caller holds the engine's lock, and the Stop's drop follows in the same section):
    the zero becomes the one the machine has applied. A trim writes its zero at once and ramps the command; the reading it holds is
    `theta = zero + command`, so the applied zero is that reading less the command now. Stored and in memory, before the ramp is dropped.
    Returns whether a trim ramp was under way (the Stop then drove something). Never raises: a failed save is logged and kept in
    `eng.settle_error` (refused after the Stop, Engine.settle_refusal); the memory zero still settles (round 7 P5)."""
    eng.settle_error = None
    r = eng.ramp_deg
    if not r or not r.get("trim"):
        return False
    applied = np.asarray(r["theta_deg"], float) - eng.c_deg
    if np.allclose(applied, eng.zero_deg, atol=1e-9):
        return True
    s = eng.s
    try:
        new = save_zero(s.calib, tuple(float(x) for x in np.radians(applied)), "stop: trim settled to the applied zero", s.geom, origin_of("stop", verb="calrun.stop"))
        s.calib = eng.m.calib = new
    except Exception as e:  # noqa: BLE001 a failed save never keeps the machine moving: any error is recorded, the zero still settles in memory
        eng.settle_error = f"{type(e).__name__}: {e}"
        eng.log("stop: the trim's zero was not saved; the memory zero settles", eng.settle_error)
    eng.zero_deg = applied
    eng.log("stop: trim settled, zero", np.round(applied, 3).tolist())
    return True
