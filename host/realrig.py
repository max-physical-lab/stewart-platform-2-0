"""The served machine's construction (host/reallive.py): the gate a real machine's session has (always open: a driven machine cannot park)
and `build`, the session made from a machine spec (the calibration gate, the link, the rig's facts). Slow: hwc.serve runs it in an executor."""

from __future__ import annotations

from hwc.serve.gate import Gate

from . import hostframe, machsel, owner
from .realsession import Session, rig_of


class RealGate(Gate):
    """Open whoever watches: a machine that is driven cannot park. `watch` only records (the frame thread sends while watched)."""

    @property
    def open(self) -> bool:
        return True


def build(spec: machsel.MachineSpec, scale: float, log_path, emit, lease):
    """The session, not started: the calibration gate and the link (MachineRefused / LinkError say why not), the twin's facts the
    frames and Balance need, the drive's ratio; Session.open returns once the G474 is ready (its reads valid, its clock fitted: not
    ready within its ready_timeout: refused). Slow (seconds): hwc.serve runs it in an executor."""
    from balance.params import drive  # noqa: PLC0415
    from balance.servo import load  # noqa: PLC0415

    from .reallive import RealLive  # noqa: PLC0415 (reallive imports this module: the class is looked up when built)

    s = Session.open(spec, scale if spec.kind == "emu" else 1.0, log_path=log_path)
    try:
        if spec.device is not None:  # the G474's port: who holds it, for the next opener's words (host/owner.py; the lock is the port's)
            owner.claim(spec.device, f"host.server {spec}")
        rig = rig_of()
        live = RealLive(s, spec, rig, emit, lease, drive(rig, load()[1]["j0"])["ratio"])
        hostframe.drawn(s.ready()[0]).target([0, 0, 0, 0, 0, 0])  # its IK kernels loaded now, not by the first frame
    except BaseException:
        s.close()
        owner.release()
        raise
    return live
