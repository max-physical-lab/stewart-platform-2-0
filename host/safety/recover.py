"""`recover`: the way out of a fault that needs no one at the machine, when nothing is wrong that software cannot fix.

The commonest fault is a drive supply that was cut and came back (the supply restarted, every drive answered nothing for 3 x 150 ms,
the G474 faulted; it never retries by itself). Then the drives are off or silent and hold no torque: the platform is at rest, so reading the
legs again, releasing and rebooting cannot move it. The ladder, one rung per RETRY s on the loop, ends at state `off`, every leg's angle known
(STATUS.qok all set; a drive that was silent takes its legs' angles away itself, and the reboot takes the whole turn nearest the last one):
  1. a leg without a valid angle (qok bit clear): `power reboot <leg>` (the G474 refuses it for a leg whose angle it knows)
  2. every angle known: one release (the G474 confirms a release over unknown legs itself; a refusal is noted, the ladder goes on)
Refused up front: a drive that holds torque (state on, a drive `on`): the platform may be held at a height the legs do not know, and a
release lets it fall; the operator supports the plate and releases. Not recovered, said in the note: legs that stay silent after reboot
(TIMEOUT s): the supply or the CAN wiring is absent, which no command fixes."""

from __future__ import annotations

from typing import Protocol

from numpy.typing import NDArray
import numpy as np

from host.link import wire
from host.machine import Status

from host.refused import Refused

RETRY, TIMEOUT = 2.0, 25.0  # s


class _Clock(Protocol):
    def now(self) -> float: ...


class _Machine(Protocol):
    """The machine the ladder drives: its status, and power actions (`reboot` takes a leg)."""

    def status(self) -> Status: ...

    def power(self, action: str, leg: int | None = None) -> None: ...


class RecoverEngine(Protocol):
    """The parts of the crank-level engine (host/cranklevel/rigengine.py Engine) the ladder reads and writes: its machine, clock,
    the recovery's (since, last rung), its task and note, and its log."""

    m: _Machine
    clock: _Clock
    recovering: tuple[float, float] | None
    task: str
    note: str

    def th_now(self) -> NDArray[np.float64]: ...

    def log(self, *a: object) -> None: ...


def _qok(eng: RecoverEngine) -> int:
    return int(getattr(eng.m, "qok", wire.QOK_ALL))


def begin(eng: RecoverEngine) -> None:
    st = eng.m.status()
    if st.state not in ("fault", "off"):
        raise Refused(f"state {st.state} (recover is for fault or off)")
    if any(d != "off" for d in st.drives):
        raise Refused(f"drives {','.join(st.drives)} hold torque: support the plate, then release")
    if st.state == "off" and _qok(eng) == wire.QOK_ALL:
        raise Refused("nothing to recover: off, every leg's angle valid")
    eng.recovering, eng.task = (eng.clock.now(), -1e9), "recovering"
    eng.log("recover: from", st.state, f"qok {_qok(eng):#04x}", st.fault)


def step(eng: RecoverEngine, st: Status) -> None:
    """One tick of the ladder while the machine is not on."""
    assert eng.recovering is not None
    t0, last = eng.recovering
    now, qok = eng.clock.now(), _qok(eng)
    if st.state == "off" and qok == wire.QOK_ALL:
        eng.recovering, eng.task = None, "idle"
        eng.note = "recovered: off, every leg's angle valid, theta " + " ".join("%.1f" % x for x in eng.th_now())
        return
    if now - t0 > TIMEOUT:
        eng.recovering, eng.task = None, "idle"
        silent = [i for i in range(wire.N) if not qok >> i & 1]
        eng.note = (f"recover failed: {st.state} qok {qok:#04x} {st.fault}; legs {silent} still without an angle: "
                    "the drive supply or CAN wiring is absent (no command fixes that)" if silent else f"recover failed: {st.state} {st.fault}")
        return
    if now - last < RETRY:
        return
    eng.recovering = (t0, now)
    for i in range(wire.N):
        if not qok >> i & 1:
            try:
                eng.m.power("reboot", i)
            except Exception as e:  # noqa: BLE001 logged per leg; the other legs are still rebooted
                eng.log(f"recover: reboot leg {i}:", e)
    if qok == wire.QOK_ALL and st.state != "off":  # (every angle known, drives still in fault: the release that ends it)
        try:
            eng.m.power("release")
        except Exception as e:  # noqa: BLE001 logged; the release is the last step
            eng.log("recover: release:", e)
