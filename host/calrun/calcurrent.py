"""`calrun.current`: the one writer of the drives' working current (calibration `current_ma`, mA, six legs), on both rigs.

The G474 takes it in a CONFIG, and a CONFIG only while it is off (firmware rule: the wiring is never re-mapped under power), so only then; the
Enable after boots the drives with it (0x83, RAM only: a drive's flash is never written). Staged (#230): the checks under the lock of the
machine's writer; the store write outside it; the adoption and the CONFIG published under that lock after the Stop check (`stops.commit`). A
Stop that came during the write rolls the file's current back and refuses the command.

A trial (`trial: true`, the platform rig; host/analysis/currentsweep.py) is published and never written: the file keeps the operator's
current, so a restarted hub has it back, and so does the trial's end (`end: true`, or its page no longer leading: host/served/realhold.py,
which first releases the drives once no motion runs) once the G474 is off. The drives' own 0x83 is read back and written by the G474 at each boot; a refused write faults the board."""

from __future__ import annotations

from dataclasses import dataclass, replace

from host.cal import calib as calibio
from host.cal.calstore import LOCK_WAIT_S, Conflict, origin_of
from host.calrun.calwrites import _conflict, _no_file, _precheck, _undo
from host.link import calmodel, wire
from host.base.refused import Refused


@dataclass(frozen=True)
class Trial:
    page: int | None  # who set it: it ends when this page no longer leads
    session: object  # the session it was published on (a swapped one reads the file anew)
    back: tuple  # the current it replaced, mA per leg


def apply(live, msg: dict, origin: dict | None = None, epoch: int | None = None, page: int | None = None) -> str:
    """The verb's handler on a rig: the crank-level rig's engine, or the platform's session. `msg.ma`: one value for all six legs, or six."""
    if msg.get("end"):
        if not end_trial(live):
            raise Refused("the machine is not off: release first")
        return "current: no trial under way"
    ma = msg["ma"] if isinstance(msg["ma"], list) else [msg["ma"]] * 6
    ma = [float(x) for x in ma]
    if msg.get("trial"):
        if live.crank is not None:
            raise Refused("current: a trial is the platform rig's")
        return _trial(live, ma, epoch, page)
    if live.crank is not None:
        eng = live.crank
        out, vals = write(eng.s, eng.m, eng.lock, ma, origin, live.stops, epoch)
        eng.task = f"current {vals}"
        eng.log("current", vals)
    else:
        s = live.session
        out = write(s, s.machine, s.runner.lock, ma, origin, live.stops, epoch)[0]
    live.current_trial = None  # (the file has a new current: nothing to bring back)
    return out


def _checked(s, m, ma: list[float]) -> list[int]:
    """The six values to publish, under the writer's lock: the machine off, a calibration file, each value in the drives' range."""
    state = m.status().state
    if state != "off":
        raise Refused(f"the machine is {state}: the G474 takes a current only while off (release first)")
    vals = [int(round(x)) for x in ma]
    if len(vals) != 6 or not all(wire.CURRENT_MIN <= x <= wire.CURRENT_MAX for x in vals):
        raise Refused(f"current: six values {wire.CURRENT_MIN}-{wire.CURRENT_MAX} mA")
    return vals


def _publish(s, m, ma) -> None:
    """The session's calibration with this current, to its memory and the off G474 (under the writer's lock)."""
    new = replace(s.calib, current_ma=tuple(ma))
    s.calib = m.calib = new
    m.set_calib(new)


def _trial(live, ma: list[float], epoch: int | None, page: int | None) -> str:
    s = live.session
    with s.runner.lock:
        vals = _checked(s, s.machine, ma)

    def publish() -> None:
        t = live.current_trial
        back = t.back if t is not None and t.session is s else s.calib.current_ma
        _publish(s, s.machine, vals)
        live.current_trial = Trial(page, s, tuple(back))

    try:
        if live.stops is None:
            with s.runner.lock:
                publish()
        else:
            live.stops.commit(epoch, s.runner.lock, publish)
    except ValueError as e:  # a Stop since the command: nothing was published
        raise Refused(str(e)) from e
    s.log.add("current_trial", ma=vals)
    return f"current {vals} mA on trial (not written): Enable boots the drives with it"


def end_trial(live) -> bool:
    """The current a trial replaced, published again once the G474 is off. -> whether no trial is left."""
    t = live.current_trial
    if t is None:
        return True
    s = live.session
    if s is t.session:  # (a swapped session opened from the file)
        with s.runner.lock:
            if s.machine.status().state != "off":
                return False
            _publish(s, s.machine, t.back)
        s.log.add("current_trial_end", ma=list(t.back))
    live.current_trial = None
    return True


def expire(live, resting: bool) -> None:
    """A trial whose page no longer leads ends (host/served/realhold.py watch, each pass). Under power, the drives are released first, once no
    motion runs (`resting`: the host holds): a release at any pose is safe, and nobody is left to make one."""
    t = live.current_trial
    if t is None or live.lease.holder == t.page or end_trial(live):
        return
    s = live.session
    if resting and s.machine.status().state in ("on", "stopped"):
        s.log.add("current_trial_release", why="the trial's page no longer leads")
        s.drive_power("release")


def write(s, m, lock, ma: list[float], origin: dict | None = None, stops=None, epoch: int | None = None) -> tuple[str, list[int]]:
    """Session `s`, its machine `m`, the writer's `lock`: -> (what to answer, the six values written)."""
    with lock:
        vals = _checked(s, m, ma)
        if s.calib.rev is None:
            raise _no_file()
        base = s.calib
    _precheck(stops, epoch)  # (#262: a current a Stop admitted since the command voids writes nothing; the file is not touched)
    try:
        doc = calibio.store_write(
            base,
            "host:current",
            f"current {vals}",
            lambda d: d.update(current_ma=list(vals)),
            ("current_ma",),
            lock_timeout=LOCK_WAIT_S,
            origin=origin or origin_of("current", verb="calrun.current"),
        )
    except Conflict as e:
        raise _conflict(e) from e
    new = calibio.adopt(base, doc, base.zero)

    def publish() -> None:  # under the lock: the memory, the CONFIG to the off G474 (the supervision sends it at once: RealMachine.set_calib)
        s.calib = m.calib = new
        m.set_calib(new)

    try:
        if stops is None:
            with lock:
                publish()
        else:
            stops.commit(epoch, lock, publish)
    except ValueError as e:  # a Stop since the command: the file's current goes back, nothing is sent
        _roll_back_current(s, m, lock, new, base, origin)
        raise Refused(str(e)) from e
    return f"current {vals} mA: sent to the off G474; Enable boots the drives with it", vals


def _roll_back_current(s, m, lock, written: calmodel.Calib, base: calmodel.Calib, origin: dict | None) -> None:
    """The file's current goes back to the one it had (a store write of its own), and the session adopts it."""
    doc = _undo(
        m,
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
    with lock:
        s.calib = m.calib = calibio.adopt(written, doc, written.zero)
