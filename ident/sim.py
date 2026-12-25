"""The simulated machine with a hidden truth, driven the way the real one is (the only module of ident/ that
touches the sim stack: the estimators take logs).

`World` is the truth the host is not told: the encoders' zero error per leg (`zero`, crank rad: host/emu/cmachine.py
CMachine.set_zero) and the camera. `stream` runs the host through a motion and returns its Run (host/tapes/runlog.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


from plant.apart import Apart
from plant.plant import Plant
from hw.ball import BENCH
from hw.camera import CameraSpec
from host.session.host import Follow
from core.profile import smoothstep


@dataclass
class World:
    ball: str = BENCH
    zero: np.ndarray = field(default_factory=lambda: np.zeros(6))  # rad per crank: the hidden encoder zero error
    seed: int = 0
    camera: CameraSpec = field(default_factory=CameraSpec)
    cam: np.ndarray | None = (
        None  # the marker camera's hidden offset from the rig's (host/cal/extrinsics.py `moved`: mm, deg, f scale)
    )


def stream(w: World, pose_of_t, seconds: float):
    """The host streaming `pose_of_t` (s from the start -> mm, deg; host/session/host.py Follow) for `seconds`: the Run
    (host/tapes/runlog.py) it leaves."""
    return run_stream(w, pose_of_t, seconds, None)[0]


def stream_marked(w: World, pose_of_t, seconds: float, marks):
    """As `stream`, a marker camera (`marks`: plate-frame mm, host/sense/marker.py) watching too: (run, markers k × 3 mm,
    camera model)."""
    run, local, cam = run_stream(w, pose_of_t, seconds, marks)
    assert local is not None and cam is not None
    return run, local, cam


def run_stream(w: World, pose_of_t, seconds: float, marks):
    from host.emu.markersensor import MarkerSensor  # lazy: defers coal/cv2/mujoco/numba/scipy
    from host.session.siminproc import assemble  # lazy: defers numba
    from host.tapes.runlog import Recorder  # lazy: defers cv2/numba

    p = Plant(w.ball)
    sensor = None if marks is None else MarkerSensor(p, marks, w.camera, w.seed)
    sim = assemble(  # booted before the runner is made: the stream's clock starts after the boot's plant seconds (#556)
        np.random.default_rng(0),
        plant=p,
        usb=False,
        sensor=sensor,
        zero=w.zero,
        cam_off=w.cam,
        eager=True,
    )
    sim.runner.on_tick.append(Apart(p).tick)  # two parts of the machine that meet end the run (plant/apart.py)
    t0 = p.t  # the stream's clock: its first tick is t0 (Follow's origin)
    machine, host = sim.machine, sim.host
    host.mode = Follow(pose_of_t)
    rec = Recorder().attach(host, machine)
    sim.runner.advance(t0 + seconds)
    run = rec.run(latency=w.camera.latency)
    return (run, None, None) if sensor is None else (run, sensor.local, sensor.cam)


def shake(w: World, seconds: float = 5.0):
    """The plate moved by ident/latency.py's multisine with the marker camera watching."""
    from . import latency  # lazy: defers numba
    from host.sense.marker import MARKS  # lazy: defers cv2/numba

    return stream_marked(w, latency.excite, seconds, MARKS)


def hold_markers(w: World, setpoints, hold: float = 1.5, move: float = 1.0):
    """The plate taken through `setpoints` (each reached by a min-jerk move of `move` s and held `hold` s) with the
    marker camera watching: [(setpoint, mean pixels (k, 2) over the hold's last stretch)], the markers and the camera."""
    from host.sense.marker import MARKS  # lazy: defers cv2/numba

    sp = [np.asarray(x, float) for x in setpoints]
    seg = move + hold

    def pose_of_t(t):
        k = min(int(t // seg), len(sp) - 1)
        prev = sp[k - 1] if k else np.zeros(6)
        return prev + (sp[k] - prev) * smoothstep((t - k * seg) / move)

    from host.sense.marker import mean_seen  # lazy: defers cv2/numba

    run, local, cam = stream_marked(w, pose_of_t, seg * len(sp) + 0.2, MARKS)
    t0, out = run.tick_t[0], []
    for k, x in enumerate(sp):
        a, b = t0 + k * seg + move + 0.5 * hold, t0 + (k + 1) * seg - 0.1 + w.camera.latency
        px = [
            f for t, f in zip(run.frame_t, run.frame_px, strict=True) if a + w.camera.latency <= t < b and f is not None
        ]
        out.append((x, mean_seen(px)))  # (N, 2): each corner's mean over the frames that saw it
    return out, local, cam
