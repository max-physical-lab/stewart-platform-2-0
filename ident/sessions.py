"""A mode's session on a machine with a hidden truth, run by a host that is (or is not) given a calibration.

`hidden_for(world, ap)` is the `hidden` hook of catching/trial.py and rally/trial.py `setup`: called on the built machine at rest, it
puts the truth in (the encoders' zero error, the drive's kp/kv/td and J0, the camera that sees: where it is and how late) and gives
the host what the calibration says (`Applied`: its trim, the camera it reads frames with, the ball it plans with). With `ap` None the
host is the nominal one (zero trim, the rig's camera, the nominal ball, a 20 ms latency assumed): the same machine, uncalibrated.
`balance_run` is the same for Balance (ident/sim.py balance_at).
"""

from __future__ import annotations

from dataclasses import replace

from host.applied import TAU_NOMINAL, Applied
from .sim import World, balance_at


def hidden_for(world: World, ap: Applied | None):
    from balance.camera import Sightline
    from balance.whatif import set_j0, set_servo

    from .extrinsics import moved

    def hidden(p, sim, host, sensor, ball):
        host_cam = sensor.cam  # the rig's: the host's belief unless the calibration moves it
        sim.set_zero(world.zero)
        if world.j0 is not None:
            set_j0(p, world.j0)
        if world.servo:
            s = p.servo_p
            set_servo(p, world.servo.get("kp", s["kp"]) / s["kp"], world.servo.get("kv", s["kv"]) / s["kv"],
                      world.servo.get("td", s["td"]) / s["td"])
        if world.cam is not None:  # the camera that sees is off the rig's
            sensor.cam = moved(sensor.cam, world.cam)
            sensor.sight = Sightline(p.m, sensor.cam, p.visual)
        known = TAU_NOMINAL if ap is None or ap.tau is None else ap.tau
        sensor.spec = replace(sensor.spec, stamp=world.camera.latency - known)  # the host stamps a frame by what it knows of the latency
        if ap is not None:
            ap.trim(host)
            host_cam, ball = ap.camera(host_cam), ap.ball(ball)
        return host_cam, ball

    return hidden


def balance_run(world: World, ap: Applied | None, xy=(60.0, -40.0), seconds: float = 3.0, base=None) -> dict:
    """Balance about `base` (home) with the ball let go at xy: the log of ident/sim.py balance_at, the host calibrated by `ap` or not
    (its trim, its camera, the latency it stamps frames with)."""
    from .calibrate import HOME
    from .extrinsics import moved
    known = TAU_NOMINAL if ap is None or ap.tau is None else ap.tau
    w = replace(world, camera=replace(world.camera, stamp=world.camera.latency - known))
    base = HOME if base is None else base
    if ap is None:
        return balance_at(w, base, seconds, None, xy)
    cam = None if ap.cam_delta is None else moved(_rig_camera(), ap.cam_delta)
    return balance_at(w, base, seconds, ap.zero, xy, host_cam=cam)


def _rig_camera():
    import json

    from balance.camera import Camera
    from balance.plant import ASSETS
    return Camera(json.loads((ASSETS / "rig.json").read_text()))

