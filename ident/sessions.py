"""Balance on a machine with a hidden truth (ident/sim.py balance_at), run by a host that is (or is not) given a calibration
(`Applied`: its trim, the camera it reads frames with, the latency it stamps frames with). With `ap` None the host is the nominal
one (zero trim, the rig's camera, a 20 ms latency assumed): the same machine, uncalibrated."""

from __future__ import annotations

from dataclasses import replace

from host.rules.applied import TAU_NOMINAL, Applied
from .sim import World, balance_at
from core.rig import rig_of


def balance_run(world: World, ap: Applied | None, xy=(60.0, -40.0), seconds: float = 3.0, base=None) -> dict:
    """Balance about `base` (home) with the ball let go at xy: the log of ident/sim.py balance_at, the host calibrated by `ap` or not
    (its trim, its camera, the latency it stamps frames with)."""
    from host.cal.calibrate import HOME  # lazy: defers numba
    from host.sense.geometry import moved  # lazy: defers cv2/numba

    known = TAU_NOMINAL if ap is None or ap.tau is None else ap.tau
    w = replace(world, camera=replace(world.camera, stamp=world.camera.latency - known))
    base = HOME if base is None else base
    if ap is None:
        return balance_at(w, base, seconds, None, xy)
    cam = None if ap.cam_delta is None else moved(_rig_camera(), ap.cam_delta)
    return balance_at(w, base, seconds, ap.zero, xy, host_cam=cam)


def _rig_camera():

    from hw.camera import Camera  # lazy: defers numba

    return Camera(rig_of())
