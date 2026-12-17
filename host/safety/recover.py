"""`recover`: the way out of a fault that needs no one at the machine, when nothing is wrong that software cannot fix.

The commonest fault is a drive supply that was cut and came back (the supply restarted, every drive answered nothing for 3 x 150 ms,
the G474 faulted; it never retries by itself). Release is safe at any pose (the plate may sink), so a drive that still holds torque is
released like any other. The ladder, one rung per RETRY s on the loop, ends at state `off`, no drive `on`, every leg's angle known
(STATUS.qok all set; a drive that was silent takes its legs' angles away itself, and the reboot takes the whole turn nearest the last one):
  1. state not `off`, or a drive still `on`: one release (a refusal is noted, the ladder goes on)
  2. a leg without a valid angle (qok bit clear): `power reboot <leg>` (the G474 refuses it for a leg whose angle it knows)
Not recovered, said in the note after TIMEOUT s: a drive that stays `on` (the G474 takes no release from `off`: `power motor off` cuts its
supply, #761), or legs that stay silent after reboot (the supply or the CAN wiring is absent, which no command fixes)."""

from __future__ import annotations

from typing import Protocol

from numpy.typing import NDArray
import numpy as np

from host.link import wire
from host.base.linkvocab import Status
from host.machine.machine import MachineView

from host.base.refused import Refused

RETRY, TIMEOUT = 2.0, 25.0  # s


class _Clock(Protocol):
    def now(self) -> float: ...


class RecoverEngine(Protocol):
    """The parts of the crank-level engine (host/cranklevel/rigengine.py Engine) the ladder reads and writes: its machine, clock,
    the recovery's (since, last rung), its task and note, and its log."""

    m: MachineView
    clock: _Clock
    recovering: tuple[float, float] | None
    task: str
    note: str

    def th_now(self) -> NDArray[np.float64]: ...

    def log(self, *a: object) -> None: ...


def qok(eng: RecoverEngine) -> int:
    return int(eng.m.qok)


def held(st: Status) -> list[int]:
    """The legs whose drive still holds torque."""
    return [i for i, d in enumerate(st.drives) if d == "on"]


def _failed(st: Status, bits: int) -> str:
    """The note of a ladder that ran out of time: what is still wrong, and the way out where there is one."""
    if on := held(st):
        return f"recover failed: {st.state}, legs {on} still hold torque and no release was taken: `power motor off` cuts their supply"
    if silent := [i for i in range(wire.N) if not bits >> i & 1]:
        return f"recover failed: {st.state} qok {bits:#04x} {st.fault}; legs {silent} still without an angle: the drive supply or CAN wiring is absent (no command fixes that)"
    return f"recover failed: {st.state} {st.fault}"


def begin(eng: RecoverEngine) -> None:
    st = eng.m.status()
    if st.state not in ("fault", "off"):
        raise Refused(f"state {st.state} (recover is for fault or off)")
    if st.state == "off" and qok(eng) == wire.QOK_ALL and not held(st):
        raise Refused("nothing to recover: off, every leg's angle valid")
    eng.recovering, eng.task = (eng.clock.now(), -1e9), "recovering"
    eng.log("recover: from", st.state, f"qok {qok(eng):#04x}", st.fault)


def step(eng: RecoverEngine, st: Status) -> None:
    """One tick of the ladder while the machine is not on."""
    assert eng.recovering is not None
    t0, last = eng.recovering
    now, bits = eng.clock.now(), qok(eng)
    if st.state == "off" and bits == wire.QOK_ALL and not held(st):
        eng.recovering, eng.task = None, "idle"
        eng.note = "recovered: off, every leg's angle valid, theta " + " ".join("%.1f" % x for x in eng.th_now())
        return
    if now - t0 > TIMEOUT:
        eng.recovering, eng.task, eng.note = None, "idle", _failed(st, bits)
        return
    if now - last < RETRY:
        return
    eng.recovering = (t0, now)
    if st.state != "off" or held(
        st
    ):  # (first: a driven leg is rebooted only once it is let go; the release is taken over legs of unknown height too)
        try:
            eng.m.power("release")
        except Exception as e:  # noqa: BLE001 logged; the next rung sends it again
            eng.log("recover: release:", e)
    for i in range(wire.N):
        if not bits >> i & 1:
            try:
                eng.m.power("reboot", i)
            except Exception as e:  # noqa: BLE001 logged per leg; the other legs are still rebooted
                eng.log(f"recover: reboot leg {i}:", e)
