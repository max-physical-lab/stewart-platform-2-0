"""`recover`: the way out of a fault that needs no one at the machine, when nothing is wrong that software cannot fix.

The commonest fault is a drive supply that was cut and came back (2026-11-28: the supply restarted, every drive answered nothing for 3 x 150 ms,
the G474 faulted; it never retries by itself). Then the drives are off or silent and hold no torque: the platform is at rest, so reading the
legs again, releasing and rebooting cannot move it. The ladder, one rung per RETRY s on the control thread, ends at state `off`, every leg's
angle known (STATUS.qok all set; a drive that was silent takes its legs' angles away itself, and the reboot takes the whole turn nearest the last one):
  1. a leg without a valid angle (qok bit clear): `power reboot <leg>` (the G474 refuses it for a leg whose angle it knows)
  2. every angle known: release (the engine's retry loop; the G474 confirms a second one over unknown legs itself)
Refused up front: a drive that holds torque (state on, a drive `on`): the platform may be held at a height the legs do not know, and a
release lets it fall; the operator supports the plate and releases (`lg off`). Not recovered, said in the answer: legs that stay silent
after reboot (RECOVER_TIMEOUT s): the supply or the CAN wiring is absent, which no command fixes."""

from __future__ import annotations

from typing import TYPE_CHECKING


from host import wire

if TYPE_CHECKING:
    from .engine import Engine

RETRY, TIMEOUT = 2.0, 25.0  # s


def _qok(eng: Engine) -> int:
    return int(getattr(eng.m, "qok", wire.QOK_ALL))


def begin(eng: Engine, cid) -> None:
    st = eng.m.status()
    if st.state not in ("fault", "off"):
        return eng.finish(cid, f"refused: state {st.state} (recover is for fault or off)")
    if any(d != "off" for d in st.drives):
        return eng.finish(cid, f"refused: drives {','.join(st.drives)} hold torque: support the plate, then release (lg off)")
    if st.state == "off" and _qok(eng) == wire.QOK_ALL:
        return eng.finish(cid, "nothing to recover: off, every leg's angle valid")
    eng.recovering, eng.task = (cid, eng.clock.now(), -1e9), "recovering"
    eng.log("recover: from", st.state, f"qok {_qok(eng):#04x}", st.fault)


def step(eng: Engine, st) -> None:
    """One tick of the ladder while the machine is not on."""
    assert eng.recovering is not None
    cid, t0, last = eng.recovering
    now, qok = eng.clock.now(), _qok(eng)
    if st.state == "off" and qok == wire.QOK_ALL and not eng.releasing:
        eng.recovering, eng.task = None, "idle"
        return eng.finish(cid, "recovered: off, every leg's angle valid, theta " + " ".join("%.1f" % x for x in eng.th_now()))
    if now - t0 > TIMEOUT:
        eng.recovering, eng.releasing, eng.task = None, None, "idle"
        silent = [i for i in range(wire.N) if not qok >> i & 1]
        return eng.finish(cid, f"recover failed: {st.state} qok {qok:#04x} {st.fault}; legs {silent} still without an angle: "
                               "the drive supply or CAN wiring is absent (no command fixes that)" if silent else f"recover failed: {st.state} {st.fault}")
    if now - last < RETRY:
        return
    eng.recovering = (cid, t0, now)
    for i in range(wire.N):
        if not qok >> i & 1:
            try:
                eng.m.power("reboot", i)
            except Exception as e:
                eng.log(f"recover: reboot leg {i}:", e)
    if qok == wire.QOK_ALL and not eng.releasing:
        eng.releasing, eng.last_rel = (None, now), 0.0  # (the engine's release loop takes it from here)
