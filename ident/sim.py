"""The simulated machine with a hidden truth, driven the way the real one is (the only module of ident/ that
touches the sim stack: the estimators take logs).

`World` is the truth the host is not told: the encoders' zero error per leg (`zero`, crank rad: host/emu/cmachine.py
CMachine.set_zero), the drives and the camera. `stream` runs the host through a motion and returns its Run (host/tapes/runlog.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np


from plant.apart import Apart
from plant.plant import Plant
from hw.ball import BENCH
from hw.camera import CameraSpec
from host.session.siminproc import make_plant
from host.emu.record import KEEP
from host.session.host import Follow
from core.profile import smoothstep

from host.rules import excite


@dataclass
class World:
    ball: str = BENCH
    zero: np.ndarray = field(default_factory=lambda: np.zeros(6))  # rad per crank: the hidden encoder zero error
    seed: int = 0
    camera: CameraSpec = field(default_factory=CameraSpec)
    servo: dict | None = None  # the drives' hidden fit: kp, kv, td ... (plant/plant.py `servo`)
    j0: float | None = None  # the rotor inertia, kg·m² (plant/whatif.py set_j0); None: the bench's
    cam: np.ndarray | None = (
        None  # the marker camera's hidden offset from the rig's (host/cal/extrinsics.py `moved`: mm, deg, f scale)
    )
    contacts: bool = False  # the machine's parts may meet; else that ends the run (plant/apart.py)


def plant_of(w: World) -> Plant:
    """The plant of the hidden truth: the host's plant factory (host/session/siminproc.py make_plant), the fit as the host's fit is built."""
    fit = None if w.servo is None and w.j0 is None else {"servo": w.servo, "j0": w.j0}
    return make_plant(w.ball, fit)


def stream(w: World, pose_of_t, seconds: float):
    """The host streaming `pose_of_t` (s from the start -> mm, deg; host/session/host.py Follow) for `seconds`: the Run
    (host/tapes/runlog.py) it leaves."""
    return run_stream(w, pose_of_t, seconds, None)[0]


def stream_marked(w: World, pose_of_t, seconds: float, marks):
    """As `stream`, a marker camera (`marks`: plate-frame mm, host/sense/marker.py) watching too: (run, markers k × 3 mm,
    camera model)."""
    run, local, cam, _ = run_stream(w, pose_of_t, seconds, marks)
    assert local is not None and cam is not None
    return run, local, cam


def run_stream(w: World, pose_of_t, seconds: float, marks, keep: int | None = KEEP):
    """`keep`: the machine's records' bound (host/emu/record.py); None keeps every entry (a reader of the whole run)."""
    from host.emu.markersensor import MarkerSensor  # lazy: defers coal/cv2/mujoco/numba/scipy
    from host.session.siminproc import assemble  # lazy: defers numba
    from host.tapes.runlog import Recorder  # lazy: defers cv2/numba

    p = plant_of(w)
    looks = [] if w.contacts else [Apart(p).tick]
    sensor = None if marks is None else MarkerSensor(p, marks, w.camera, w.seed)
    sim = assemble(  # booted before the runner is made: the stream's clock starts after the boot's plant seconds (#556)
        np.random.default_rng(0),
        plant=p,
        usb=False,
        sensor=sensor,
        zero=w.zero,
        cam_off=w.cam,
        keep=keep,
        eager=True,
    )
    sim.runner.on_tick.extend(looks)
    t0 = p.t  # the stream's clock: its first tick is t0 (Follow's origin)
    machine, host = sim.machine, sim.host
    host.mode = Follow(pose_of_t)
    rec = Recorder().attach(host, machine)
    sim.runner.advance(t0 + seconds)
    run = rec.run(latency=w.camera.latency)
    return (run, None, None, machine) if sensor is None else (run, sensor.local, sensor.cam, machine)


@lru_cache
def chain_delay(seed: int = 1, seconds: float = 3.0) -> float:
    """s from a host tick to its target acting at a drive, the legs' mean: what the G474 and the buses add before the drive's own
    delay (the plant's servo td) — the wait for the leg's F5 slot and the F5 held until the next one. ident/servo.py's td is the
    whole (host tick → the shaft starts), so the drive's own td is the fit's less this. Measured on the simulated machine (its C
    firmware): each leg's F5 targets, held between F5s, least-squares matched to the host's sent crank targets delayed. Its machine
    keeps the whole run (keep None): a bounded record drops the run's start and the match pairs those ticks with the last F5."""

    run, _, _, machine = run_stream(World(seed=seed), excite.excite, seconds, None, keep=None)
    out = []
    for leg in range(run.sent.shape[1]):
        f5 = np.array([(e[0], e[3]) for e in machine.log if e[2] == "f5" and e[1] == leg])
        g = np.arange(run.tick_t[0] + 0.5, min(run.tick_t[-1], f5[-1, 0]) - 0.02, 1e-4)  # (past the stream's fade-in)
        held, sent = f5[np.searchsorted(f5[:, 0], g, side="right") - 1, 1], (run.tick_t, run.sent[:, leg])
        coarse = min(np.arange(0.0, 10e-3, 1e-4), key=lambda d: _misfit(d, g, held, sent))
        out.append(min(np.arange(coarse - 1e-4, coarse + 1e-4, 5e-6), key=lambda d: _misfit(d, g, held, sent)))
    return float(np.mean(out))


def _misfit(d: float, g, held, sent) -> float:
    """The held F5 targets at times g against the sent crank targets delayed d (motor rad = gain · crank rad + offset, solved out)."""
    a = np.c_[np.interp(g - d, *sent), np.ones_like(g)]
    return float(np.linalg.norm(a @ np.linalg.lstsq(a, held, rcond=None)[0] - held))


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


def candidate(kp: float, kv: float, td: float):
    """The run of the identification stream on the machine with this drive (td the fit's: host tick → the shaft starts; J0 the bench's): what
    ident/servo.py `indirect` compares a measured run with."""
    from .servo import j0  # lazy: defers scipy

    w = World(servo={"kp": kp, "kv": kv, "td": td - chain_delay()}, j0=j0(), seed=1)
    return stream(w, excite.excite, excite.T_MULTI + 0.5)
