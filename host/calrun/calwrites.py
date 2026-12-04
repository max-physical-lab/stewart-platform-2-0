"""The calibration writes (`calrun.trim`, `calrun.current`, `calrun.zero.apply`, `calrun.restore`): every one goes
through host/cal/calstore.py (CalStore.update: under its lock, guarded by the rev the page read), and the drives must be where the verb says.
Split from the former calverbs module (33c92382): the reads are host/calrun/calreads.py, the other calrun actions host/calrun/calhandlers.py, the dispatch the verb
registry (host/served/realcmd.py REAL_HANDLERS). The write functions take an Engine (host/cranklevel/rigengine.py) and act on it; `crank_write` is the
crank-level rig's door (its lock, its own checks; the skip source is host/calrun/skipapply.py's); on the platform rig zero.apply alone goes through,
to the same rezero (`platform_zero`: the exit from a continuity hold, host/safety/lastpose.py).

A file that is not there is never created by a verb on an emulator (its default path is the real machine's file): `_no_file`.
The bounds of a verb's numbers (|deg| <= 2, the working current's range) are the verb table's (host/contract/verbs.py `check`), not repeated here."""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import partial
from types import SimpleNamespace

import numpy as np

from host.cal import calhist
from host.calrun import rezero
from host.link import wire
from host.cal import calib as calibio
from host.link import calmodel
from host.calrun.calreads import store
from host.cal.calstore import LOCK_WAIT_S, Conflict, origin_of
from core.profile import min_jerk
from host.base.refused import Refused
from host.base.rigdata import TRIM_PEAK
from host.rules.rigmap import to_crank
from host.cranklevel.rigengine import Engine

MINJERK_PEAK = min_jerk(0.5)[1]  # 1.875: the min-jerk profile's peak speed (du/dτ at τ = ½): a ramp of `dq` lasts `MINJERK_PEAK·|dq|/peak`
# calrun.zero.apply's sources: manual; skip (host/calrun/skipapply.py); landing (the reads confirmed); imu (host/calrun/imuturn.py: the whole turns by the plate IMU)
ZERO_SOURCES = ("manual", "skip", "landing", "imu")


def save_zero(base: calmodel.Calib, zero: tuple, reason: str, geom: dict | None = None, origin: dict | None = None) -> calmodel.Calib:
    """The trimmed zero (crank rad, all six legs), as calib.trim_put saves it."""
    doc = calibio.store_write(base, "host:trim", reason, calibio.trim_put(zero, calhist.now()), ("zero",), lock_timeout=LOCK_WAIT_S, geom=geom, origin=origin)
    return calibio.adopt(base, doc, zero)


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


def _precheck(stops, epoch: int | None, *, trim: bool = False) -> None:
    """The Stop check before a durable write (StopAdmission.precheck): a command a Stop has voided writes nothing (#262, #264). None: no admission."""
    if stops is None:
        return
    try:
        stops.precheck(epoch, trim=trim)
    except ValueError as e:
        raise Refused(str(e)) from e


_STAGE_TRIES = 3  # a zero that moved under the stage (a fold's settle, a Stop's) is staged again, this many times at most


class _Restage(Exception):
    """The engine's zero moved between the stage and the publish: the trim is staged again."""


def trim(eng: Engine, leg: int, deg: float, origin: dict | None = None, stops=None, epoch: int | None = None) -> str:
    """Leg `leg`'s theta moves by deg now: its raw command shifts by dq and its zero by -dq, so the theta it is called stays and the leg
    really moves (a min-jerk ramp). The zero is saved at once, whatever its size; memory moves only once the store has taken it.
    Staged (#230): the checks and the new zero are made under eng.lock (O(1)); the store write runs outside it (it may wait for the file's
    lock); the memory update is published under eng.lock after the Stop check (`stops.commit`, trim=True). A Stop that came during the write,
    or a zero that moved under the stage, rolls the file's zero back (a new rev the session adopts) and refuses or restages (bounded).
    Lock order: engine, then admission."""
    s = eng.s
    org = origin or origin_of("trim", verb="calrun.trim")
    for _ in range(_STAGE_TRIES):
        with eng.lock:
            st = _stage_trim(eng, leg, deg)
        _precheck(stops, epoch, trim=True)  # (#264: a Stop admitted since the command voids it before the file is written)
        try:
            new = save_zero(st.base, tuple(float(x) for x in np.radians(st.z)), st.reason, s.geom, org)
        except Conflict as e:
            raise _conflict(e) from e
        try:
            if stops is None:
                with eng.lock:
                    _publish_trim(eng, st, new)
            else:
                stops.commit(epoch, eng.lock, partial(_publish_trim, eng, st, new), trim=True)
        except _Restage:
            _roll_back_zero(eng, new, st.prev_zero, org)
            continue
        except ValueError as e:  # a Stop since the command (or a trim a Stop froze): nothing stays written
            _roll_back_zero(eng, new, st.prev_zero, org)
            raise Refused(str(e)) from e
        return f"id{leg + 1} {deg:+g}°"
    raise Refused("calibration busy: the zero moved while the trim was made: retry")


def _stage_trim(eng: Engine, leg: int, deg: float):
    """The trim's checks and its new zero, under eng.lock (O(1))."""
    s = eng.s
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
    return SimpleNamespace(
        base=s.calib,
        z=z,
        dq=dq,
        leg=leg,
        deg=deg,
        c_deg=eng.c_deg.copy(),
        theta0=theta0,
        prev_zero=tuple(float(z) for z in s.calib.zero),
        zero_seen=eng.zero_deg.copy(),
        reason=f"trim id{leg + 1} {deg:+g}",
    )


def _publish_trim(eng: Engine, st, new: calmodel.Calib) -> None:
    """The trim's memory update (under eng.lock, after the Stop check): the file's new calibration is the engine's, and the ramp starts. Raises
    _Restage when the engine's zero moved since the stage (the file write made from the old one is then rolled back and made again)."""
    if not np.array_equal(eng.zero_deg, st.zero_seen):
        raise _Restage()
    s, leg, dq, c_deg = eng.s, st.leg, st.dq, st.c_deg
    s.calib = eng.m.calib = new
    s.host.cal = new.zero_error if np.abs(new.zero_error).max() > 0 else None
    eng.zero_deg = st.z
    target = (eng.ramp_deg["c0_deg"] + eng.ramp_deg["dq_deg"]) if eng.ramp_deg else c_deg.copy()
    target[leg] += dq
    eng.ramp_deg = {
        "c0_deg": c_deg.copy(),
        "dq_deg": target - c_deg,
        "T": max(0.3, MINJERK_PEAK * float(np.abs(target - c_deg).max()) / TRIM_PEAK),
        "t0": None,
        "legs": [j for j in range(6) if abs(target[j] - c_deg[j]) > 1e-9],
        "th_deg": None,
        "trim": True,
        "theta_deg": st.theta0,
    }
    eng.task = f"trim id{leg + 1} {st.deg:+g}"
    eng.log("trim leg", leg, st.deg, "raw", round(dq, 3), "zero now", round(float(st.z[leg]), 3))


def _roll_back_zero(eng: Engine, written: calmodel.Calib, prev_zero_rad, origin: dict) -> None:
    """The file's zero goes back to `prev_zero_rad` (crank rad: the floats the file held before the trim, so the rollback writes the same bytes;
    #212, not a round trip through degrees) after a trim was voided: a store write of its own (the rev moved twice), and the session adopts the
    rolled-back calibration, so the next write does not conflict with the one it made."""
    s = eng.s
    rolled = _undo(eng, "trim", lambda: save_zero(written, tuple(float(x) for x in prev_zero_rad), "trim rolled back: a Stop or a re-stage came during its write", s.geom, origin))
    with eng.lock:
        s.calib = eng.m.calib = rolled


UNDO_TRIES, UNDO_WAIT = 40, 0.25  # an undo waits for the store's lock as a write does (~10 s in all)


def _undo[T](eng: Engine, what: str, write: Callable[[], T]) -> T:
    """The undo of a write a Stop voided (#209): a store write of its own, retried while the store's lock is busy. When it cannot be written,
    the file keeps the voided value: the machine is held (Enable refused until the calibration is reloaded) and the answer says so. It never
    answers 'retry': the voided value is on disk, and a retry of the command would stack on it."""
    for k in range(UNDO_TRIES):
        try:
            return write()
        except Conflict as e:
            if e.kind == "locked" and k < UNDO_TRIES - 1:
                time.sleep(UNDO_WAIT)
                continue
            eng.m.hold_enable = f"cal_pending: a Stop-voided {what} is in the file (its undo was refused: {e})"
            raise Refused(f"a Stop came during the {what}'s write and its undo could not be written: the file keeps the voided value, Enable is held: reload the calibration") from e
    raise AssertionError("unreachable")


def current(eng: Engine, ma: list[float], origin: dict | None = None, stops=None, epoch: int | None = None) -> str:
    """The drives' working current (calibration `current_ma`, mA, six legs). The G474 takes it in a CONFIG, and a CONFIG only while it is off
    (firmware rule: the wiring is never re-mapped under power), so only then; the Enable after boots the drives with it (RAM only).
    Staged (#230): the checks under eng.lock; the store write outside it; the adoption and the CONFIG published under eng.lock after the Stop
    check (`stops.commit`). A Stop that came during the write rolls the file's current back and refuses the command."""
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
        base = s.calib
    _precheck(stops, epoch)  # (#262: a current a Stop admitted since the command voids writes nothing; the file is not touched)
    try:
        doc = calibio.store_write(
            base, "host:current", f"current {vals}", lambda d: d.update(current_ma=list(vals)), ("current_ma",), lock_timeout=LOCK_WAIT_S, origin=origin or origin_of("current", verb="calrun.current")
        )
    except Conflict as e:
        raise _conflict(e) from e
    new = calibio.adopt(base, doc, base.zero)

    def publish() -> None:  # under eng.lock: the memory, the CONFIG to the off G474 (the supervision sends it at once: RealMachine.set_calib)
        s.calib = m.calib = new
        m.set_calib(new)

    try:
        if stops is None:
            with eng.lock:
                publish()
        else:
            stops.commit(epoch, eng.lock, publish)
    except ValueError as e:  # a Stop since the command: the file's current goes back, nothing is sent
        _roll_back_current(eng, new, base, origin)
        raise Refused(str(e)) from e
    eng.task = f"current {vals}"
    eng.log("current", vals)
    return f"current {vals} mA: sent to the off G474; Enable boots the drives with it"


def _roll_back_current(eng: Engine, written: calmodel.Calib, base: calmodel.Calib, origin: dict | None) -> None:
    """The file's current goes back to the one it had (a store write of its own), and the session adopts it."""
    doc = _undo(
        eng,
        "current",
        lambda: calibio.store_write(
            written,
            "host:current",
            "current rolled back: a Stop came during its write",
            lambda d: d.update(current_ma=list(base.current_ma)),
            ("current_ma",),
            lock_timeout=LOCK_WAIT_S,
            origin=origin or origin_of("current", verb="calrun.current"),
        ),
    )
    with eng.lock:
        eng.s.calib = eng.m.calib = calibio.adopt(written, doc, written.zero)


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
    one, or one lost; host/safety/lastpose.py seed).
    Staged (#230): the re-zero runs outside the engine's lock (the tick's); its publish takes the lock, and so does the engine's zero (the
    reference the tick reads) and the trim ramp's drop, in that same section (`_crank_zero_published`)."""
    _precheck(stops, epoch)  # (before the re-zero's journal, outside R: a zero a Stop voided writes nothing; precheck takes S itself)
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
        publish_hook=lambda: _crank_zero_published(eng),
    )
    with eng.lock:  # (the publish already set it, under the same section; this is the same value, kept for a re-zero that has no hook)
        _crank_zero_published(eng)
    eng.log(f"zero.apply source={source}: legs {legs}")
    return f"zeroed {legs}: turns {out['turns']}"


def _crank_zero_published(eng: Engine) -> None:
    """The crank engine's part of a re-zero, under the lock with its publish: the reference the tick reads, and a trim ramp under way dropped (the
    zero just written is the truth; the ramp's remainder must not resume on it: the tick's do_stop drops a ramp too, but a tick may not run)."""
    eng.zero_deg = np.degrees(eng.s.calib.zero_error)
    if eng.ramp_deg and eng.ramp_deg.get("trim"):
        eng.ramp_deg = None


def fold_zero_apply(eng: Engine, legs: list[int], theta_deg: list[float]) -> str:
    """The crank rig's whole-turn fold (host/cranklevel/rigfold.py, through the engine's persist_zero): the zero of `legs` made from the rig's
    own theta, through zero_apply, so the fold is the same re-zero as a page's."""
    return zero_apply(eng, legs, theta_deg, eng.s.calib.rev, source="fold")


def platform_zero(live, msg: dict, origin: dict | None = None, epoch: int | None = None) -> str:
    """calrun.zero.apply on the platform rig (the same checks and the same rezero as the crank-level rig's zero_apply): its truth is the
    model's crank angles (deg), which is what the platform's reads and Calibrate panel say. The only exit from a continuity hold there.
    `epoch`: the Stop count the command was admitted under; a Stop since voids it (checked by the re-zero before its first write, and again
    under the runner's lock at its publish: StopAdmission.commit). The runner's lock is not held across the re-zero (#230)."""
    if msg.get("source") not in ("manual", "landing", "imu"):
        raise ValueError(f"zero.apply: source {msg.get('source')!r} on the platform rig: manual, landing or imu")
    from host.cranklevel.rigverbs import legs_of  # (the legs' vocabulary: 'all', one, a list, a comma string)  # lazy: defers numba

    legs = legs_of(msg["legs"])
    _precheck(live.stops, epoch)  # (before anything is written: a zero a Stop voided writes nothing)
    out = zero_from_truth(
        live.session,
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
    s, legs: list[int], truth_deg, expect_rev: int | None, keep_fraction: bool, source: str, lock_timeout: float, origin: dict | None = None, stops=None, epoch: int | None = None, publish_hook=None
) -> dict:
    """Both rigs' zero.apply on session `s`: refused unless off or stopped and at the rev the page saw; `truth_deg` crank deg (model).
    The checks and the re-zero run outside the runner's lock; the re-zero publishes under it, through the Stop check `epoch` (rezero)."""
    st = s.machine.status()
    if st.state not in ("off", "stopped"):
        raise Refused(f"the machine is {st.state}: zero it off or stopped")
    if s.calib.rev is None:
        raise _no_file()
    if expect_rev is None and source not in ("landing", "imu"):
        raise Refused("zero.apply: expect_rev (the calibration rev the page saw) is needed")
    if expect_rev is not None and expect_rev != s.calib.rev:
        raise Refused(f"calibration rev {s.calib.rev}, the page has {expect_rev}: reload")
    if source == "landing":
        truth, keep_fraction = np.asarray(st.q, float) + s.calib.zero_error, True  # (rezero's own `have`: the reads, as calibrated)
    elif source == "imu":
        from host.calrun import imuturn  # lazy: scipy

        truth, keep_fraction = imuturn.truth(s, legs, lambda: stops is not None and stops.came_since(epoch)), True  # (the reads, the doubted legs' whole turns the IMU's gravity chose: #311)
    elif truth_deg is None or len(truth_deg) != 6:
        raise Refused("zero.apply: truth_deg (six crank values, deg) is needed for source manual")
    else:
        truth = np.radians(np.asarray(truth_deg, float))
    try:
        return rezero.rezero(s, truth, legs, keep_fraction=keep_fraction, lock_timeout=lock_timeout, origin=origin, stops=stops, epoch=epoch, publish_hook=publish_hook)
    except Conflict as e:
        raise _conflict(e) from e


def restore(live, msg: dict, origin: dict | None = None) -> dict:
    """calrun.restore: the file as it was at `rev`, as a new rev. Only while the machine is off, and at the rev the page saw."""
    if live.session.machine.status().state != "off":
        raise ValueError("restore: the machine is not off (the calibration is written only with the drives off)")
    s = store()
    if int(msg["expect_rev"]) != s.rev():
        raise ValueError(f"calibration rev {s.rev()}, the page has {msg['expect_rev']}: reload")

    def write() -> dict:  # (under the runner's lock: the file's new rev is adopted with the write, so the background trim saves at this rev, #210)
        doc = s.restore(int(msg["rev"]), "cal:restore", f"restore rev {msg['rev']}", expect_rev=int(msg["expect_rev"]), origin=origin or origin_of("restore", verb="calrun.restore"))
        sess = live.session
        sess.calib = calibio.adopt(sess.calib, doc, sess.calib.zero)  # (the running zero stays; the rev and the host keys are the file's)
        m = sess.machine
        if m is not None and hasattr(m, "calib"):  # (as caltrim's publish: a machine that holds a calibration takes the file's)
            m.calib = sess.calib
        return doc

    try:  # (the runner's lock, held across the Stop check and the write: a restore is one critical section, as the other platform writers)
        doc = live.stops.commit(live.admitted_epoch(), live.session.runner.lock, write)
    except (Conflict, KeyError) as e:
        raise ValueError(str(e)) from e
    return {"rev": doc.get("rev")}


def crank_write(live, action: str, msg: dict, who: str | None = None, client: str | None = None, skip=None) -> str:
    """calrun.trim / current / zero.apply on the crank-level rig: on its engine. `manual` is the page's measured truth, `landing` the reads the
    operator confirmed; source `skip` is `skip(live, eng, msg, origin=, epoch=)` (host/calrun/skipapply.apply, passed by the handler). Each
    write takes the engine's lock only for its own O(1) parts (#230); the store writes and the re-zero run outside it."""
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
    epoch = live.admitted_epoch()  # (a Stop admitted after this command voids it: checked before anything is written, and at each publish)
    if action == "trim":
        return trim(eng, int(msg["leg"]), float(msg["deg"]), origin=org, stops=live.stops, epoch=epoch)
    if action == "current":
        return current(eng, [float(x) for x in (msg["ma"] if isinstance(msg["ma"], list) else [msg["ma"]] * 6)], origin=org, stops=live.stops, epoch=epoch)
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


class Settle:
    """A Stop's settle of a trim ramp (#254): staged under the engine's lock by `settle_trim`, written by `save` after the caller released it."""

    def __init__(self, eng: Engine, base: calmodel.Calib, applied: np.ndarray, write: bool) -> None:
        self.eng, self.base, self.applied, self.write = eng, base, applied, write

    def save(self) -> None:
        """Outside eng.lock (#254, #267): the event-log line of the settle, the store write of the applied zero, then the publish under the lock
        (O(1)). The publish is taken only when the calibration is still the one the settle wrote from; otherwise the file's zero is not adopted
        and the Stop says so (settle_error). Never raises: a failed save is recorded in `eng.settle_error` (refused after the Stop,
        Engine.settle_refusal); the memory zero settled in `settle_trim` either way (round 7 P5)."""
        if not self.write:
            return
        eng, s = self.eng, self.eng.s
        eng.log("stop: trim settled, zero", np.round(self.applied, 3).tolist())
        try:
            new = save_zero(self.base, tuple(float(x) for x in np.radians(self.applied)), "stop: trim settled to the applied zero", s.geom, origin_of("stop", verb="calrun.stop"))
        except Exception as e:  # noqa: BLE001 a failed save never keeps the machine moving: any error is recorded, the zero still settles in memory
            msg = f"{type(e).__name__}: {e}"
            with eng.lock:
                eng.settle_error = msg
            eng.log("stop: the trim's zero was not saved; the memory zero settles", msg)
            return
        with eng.lock:  # O(1): the calibration the file took is adopted when nothing published since the stage
            adopted = s.calib is self.base
            if adopted:
                s.calib = eng.m.calib = new
            else:
                eng.settle_error = "the calibration changed while the trim's zero was being saved: the file's zero is not the applied one"
        if not adopted:
            eng.log("stop: the trim's zero was saved over a newer calibration; not adopted", eng.settle_error)


def settle_trim(eng: Engine) -> Settle | None:
    """A Stop on the crank rig (stopScript, power stop; the caller holds the engine's lock, and the Stop's drop follows in the same section):
    the zero becomes the one the machine has applied. A trim writes its zero at once and ramps the command; the reading it holds is
    `theta = zero + command`, so the applied zero is that reading less the command now. O(1), no I/O: the memory zero settles here, and the
    store write is `Settle.save`, which the caller runs after it releases the lock, so a slow file never holds R (#254).
    Returns the settle (truthy: the Stop drove a trim ramp), or None when no trim ramp was under way. Never raises."""
    eng.settle_error = None
    r = eng.ramp_deg
    if not r or not r.get("trim"):
        return None
    applied = np.asarray(r["theta_deg"], float) - eng.c_deg
    if np.allclose(applied, eng.zero_deg, atol=1e-9):
        return Settle(eng, eng.s.calib, applied, write=False)
    eng.zero_deg = applied  # (its log line goes with the store write: Settle.save, outside R)
    return Settle(eng, eng.s.calib, applied, write=True)
