"""`calrun.current`: the one writer of the drives' working current (calibration `current_ma`, mA, six legs), on both rigs.

The G474 takes it in a CONFIG, and a CONFIG only while it is off (firmware rule: the wiring is never re-mapped under power), so only then; the
Enable after boots the drives with it (0x83, RAM only: a drive's flash is never written). Staged (#230): the checks under the lock of the
machine's writer; the store write outside it; the adoption and the CONFIG published under that lock after the Stop check (`stops.commit`). A
Stop that came during the write rolls the file's current back and refuses the command."""

from __future__ import annotations

from host.cal import calib as calibio
from host.cal.calstore import LOCK_WAIT_S, Conflict, origin_of
from host.calrun.calwrites import _conflict, _no_file, _precheck, _undo
from host.link import calmodel, wire
from host.base.refused import Refused


def apply(live, msg: dict, origin: dict | None = None, epoch: int | None = None) -> str:
    """The verb's handler on a rig: the crank-level rig's engine, or the platform's session. `msg.ma`: one value for all six legs, or six."""
    ma = msg["ma"] if isinstance(msg["ma"], list) else [msg["ma"]] * 6
    ma = [float(x) for x in ma]
    if live.crank is not None:
        eng = live.crank
        out, vals = write(eng.s, eng.m, eng.lock, ma, origin, live.stops, epoch)
        eng.task = f"current {vals}"
        eng.log("current", vals)
        return out
    s = live.session
    return write(s, s.machine, s.runner.lock, ma, origin, live.stops, epoch)[0]


def write(s, m, lock, ma: list[float], origin: dict | None = None, stops=None, epoch: int | None = None) -> tuple[str, list[int]]:
    """Session `s`, its machine `m`, the writer's `lock`: -> (what to answer, the six values written)."""
    with lock:
        state = m.status().state
        if state != "off":
            raise Refused(f"the machine is {state}: the G474 takes a current only while off (release first)")
        if s.calib.rev is None:
            raise _no_file()
        vals = [int(round(x)) for x in ma]
        if len(vals) != 6 or not all(wire.CURRENT_MIN <= x <= wire.CURRENT_MAX for x in vals):
            raise Refused(f"current: six values {wire.CURRENT_MIN}-{wire.CURRENT_MAX} mA")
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
