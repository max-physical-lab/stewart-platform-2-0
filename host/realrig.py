"""The served machine's construction (host/reallive.py): the gate a real machine's session has (always open: a driven machine cannot park)
and `build`, the session made from a machine spec (the calibration gate, the link, the rig's facts). Slow: hwc.serve runs it in an executor."""

from __future__ import annotations

from hwc.serve.gate import Gate

from . import machsel, owner, paths, verbs
from .realsession import Session, rig_of
from .shadow.attach import attach as shadow_attach


class RealGate(Gate):
    """Open whoever watches: a machine that is driven cannot park. `watch` only records (the frame thread sends while watched)."""

    @property
    def open(self) -> bool:
        return True


def attach(live, rig_kind: str, runs_dir: str) -> None:
    """The served rig's own parts. The crank-level rig: its Engine (host/rigengine.py), which takes over the session's one tick (the runner
    ticks it at 800 Hz; the platform's Host is not ticked) and is a companion (braked when the session closes). The platform rig: its wall
    (host/realwall.py: the simulation's stream walks and slider ranges). Both: the vision calibration (host/visioncal.py)."""
    live.rig_kind = rig_kind
    from .visioncal import VisionCal  # noqa: PLC0415 (the vision calibration: both rigs, off until cal.vision.live or a measure)

    live.vision = VisionCal(live, rig_of())
    live.companions.append(live.vision)
    if rig_kind != verbs.CRANK:
        from .realwall import RealWall  # noqa: PLC0415

        live.wall = RealWall(live)
        live.companions.append(live.wall)
        return
    from host.rigengine import Engine  # noqa: PLC0415 (the platform's processes do not need the crank rig)  # noqa: PLC0415 (the platform's processes do not need the crank rig)

    live.crank = Engine(live.session, runs_dir, machine=str(live.spec))
    live.companions.append(live.crank)
    from .skipmonitor import SkipMonitor  # noqa: PLC0415 (06 P3.7: the landings' skip check; off until calrun.skip.watch arms it)

    live.skip = SkipMonitor(live, rig_of())
    live.companions.append(live.skip)


def absent(spec: machsel.MachineSpec, scale: float, log_path, emit, lease, why: str):
    """The hub's live session with no device behind it (host/absent.py): served, frames say `no_device`, and host/relink.py looks for the
    device until it is there; then RealLive.adopt takes its session over. The ratio is the drive's, as with a device."""
    from balance.params import drive  # noqa: PLC0415
    from balance.servo import load  # noqa: PLC0415

    from .reallive import RealLive  # noqa: PLC0415
    from .relink import Relink  # noqa: PLC0415

    rig = rig_of()
    live = RealLive(Session.absent(why), spec, rig, emit, lease, drive(rig, load()[1]["j0"])["ratio"])
    live.companions.append(Relink(live, spec, scale, log_path))
    return live


def build(spec: machsel.MachineSpec, scale: float, log_path, emit, lease):
    """The session, not started: the calibration gate and the link (MachineRefused / LinkError say why not), the twin's facts the
    frames and Balance need, the drive's ratio; Session.open returns once the G474 is ready (its reads valid, its clock fitted: not
    ready within its ready_timeout: refused). Slow (seconds): hwc.serve runs it in an executor."""
    from balance.params import drive  # noqa: PLC0415
    from . import hostframe  # noqa: PLC0415 (the platform's IK kernels: loaded here, and only by the platform rig's process)
    from balance.servo import load  # noqa: PLC0415

    from .reallive import RealLive  # noqa: PLC0415 (reallive imports this module: the class is looked up when built)

    try:
        spec = machsel.resolve(spec)  # (the port of a real:sn:<serial> now: the frames and the pill name it)
    except machsel.NoDevice as e:  # not plugged in: the hub is still served, absent until the device comes (13 §A7, host/relink.py)
        return absent(spec, scale, log_path, emit, lease, str(e))
    s = Session.open(spec, scale if spec.kind == "emu" else 1.0, log_path=log_path)
    try:
        if spec.device is not None:  # the G474's port: who holds it, for the next opener's words (host/owner.py; the lock is the port's)
            owner.claim(spec.device, f"host.server {spec}")
        rig = rig_of()
        live = RealLive(s, spec, rig, emit, lease, drive(rig, load()[1]["j0"])["ratio"])
        attach(live, machsel.rig_kind(), str(paths.runs_dir()))
        if spec.serial is not None:  # a device by serial: a pulled cable is taken down to absent, and looked for again (host/relink.py)
            from .relink import Unplug  # noqa: PLC0415
            live.companions.append(Unplug(live, scale if spec.kind == "emu" else 1.0, log_path))
        shadow_attach(live, spec.kind, machsel.rig_kind())  # a companion when SP2_SHADOW=1 (the platform rig only, until P2.8)
        hostframe.drawn(s.ready()[0]).target([0, 0, 0, 0, 0, 0])  # its IK kernels loaded now, not by the first frame
    except BaseException:
        s.close()
        owner.release()
        raise
    return live
