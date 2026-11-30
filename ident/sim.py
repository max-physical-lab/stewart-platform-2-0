"""The simulated machine with a hidden truth, driven the way the real one is (the only module of ident/ that
touches the sim stack: the estimators take logs).

`World` is the truth the host is not told: the encoders' zero error per leg (`zero`, crank rad: host/emu/cmachine.py
CMachine.set_zero) and the ball. `balance_at` runs the host's Balance mode about a base pose and returns the log
(balance/loop.py Trial.run: truth beside the host's own records); `hold_at` streams a smooth move to a setpoint and
reads the pose the plate stands at: the end-to-end check that a calibration took (residual = stands − setpoint).
Both take the calibration the host would be given (`cal`: Host.cal, the zero error it trims by).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from balance.control import Balancer, ControlSpec, pivot
from balance.loop import Trial
from balance.plant import Plant
from balance.scenarios import WARMUP, lag
from balance.sensor import CameraSpec
from balance.whatif import set_j0
from host.applied import TAU_NOMINAL
from host.host import Follow
from core.profile import smoothstep

from .calibrate import HOME

SETTLE = 1.0  # s a hold is given to reach its pose before it is read


@dataclass
class World:
    ball: str = "golf"
    zero: np.ndarray = field(default_factory=lambda: np.zeros(6))  # rad per crank: the hidden encoder zero error
    seed: int = 0
    camera: CameraSpec = field(default_factory=CameraSpec)
    servo: dict | None = None  # the drives' hidden fit: kp, kv, td ... (balance/plant.py `servo`)
    j0: float | None = None  # the rotor inertia, kg·m² (balance/whatif.py set_j0); None: the bench's
    cam: np.ndarray | None = None  # the marker camera's hidden offset from the rig's (ident/extrinsics.py `moved`: mm, deg, f scale)


def plant_of(w: World) -> Plant:
    p = Plant(w.ball, servo=w.servo)
    if w.j0 is not None:
        set_j0(p, w.j0)
    return p


def _trial(p: Plant, w: World, policy, base, cal, tau: float = 0.0, host_cam=None) -> Trial:
    t = Trial(p, policy, camera=w.camera, lag=tau, seed=w.seed, base=tuple(base), host_cam=host_cam)
    t.machine.set_zero(w.zero)
    if w.cam is not None:  # the camera that sees is off the rig's (the host's `host_cam` is the nominal, or the fitted one)
        from .extrinsics import moved
        t.sensor.cam = moved(t.sensor.cam, w.cam)
    if cal is not None:
        t.host.cal = np.asarray(cal, float)
        t.host.trim = t.host.cal.copy()
    return t


def balance_at(w: World, base, seconds: float, cal=None, xy=(0.0, 0.0), host_cam=None) -> dict:
    """Balance the ball about `base` (mm, deg; the plate moved there first) for `seconds` from the ball's release
    at xy: the log of balance/loop.py Trial.run (t from the release; truth `pose`, the host's `cmd`, `pos`, `est_pos`)."""
    ctl = ControlSpec()
    p = plant_of(w)
    cap = p.tilt_cap
    ctl = replace(ctl, tilt_max=ctl.tilt_max if cap is None else min(ctl.tilt_max, cap))
    assert p.ball is not None  # a plant built with a ball
    t = _trial(p, w, Balancer(p.ball.k, pivot(p), ctl), base, cal, lag(w.ball), host_cam)
    t.run(t.t_base - p.t + WARMUP)
    p.place_ball(xy)
    t0 = p.t
    log = t.run(seconds)
    log["t"], log["t0"] = log["t"] - t0, t0
    return log


def hold_at(w: World, sp, cal=None, move: float = 1.0, read: float = 0.3) -> np.ndarray:
    """The pose (mm, deg) the plate stands at when the host holds setpoint sp, after a min-jerk move of `move` s."""
    sp = np.asarray(sp, float)
    t = _trial(plant_of(w), w, lambda _, e: np.zeros(6), np.zeros(6), cal)  # (the ball stays parked)
    t.host.mode = Follow(lambda u: sp * smoothstep(u / move))  # pyright: ignore[reportAttributeAccessIssue]  # Host.mode takes any mode
    log = t.run(move + SETTLE + read)
    return log["pose"][log["t"] >= log["t"][-1] - read].mean(0)


def stream(w: World, pose_of_t, seconds: float, cal=None, taps=()):
    """The host streaming `pose_of_t` (s from the start -> mm, deg; host/host.py Follow) for `seconds`: the Run
    (ident/log.py) it leaves."""
    return _stream(w, pose_of_t, seconds, None, cal, taps)[0]


def stream_marked(w: World, pose_of_t, seconds: float, marks, cal=None):
    """As `stream`, a marker camera (`marks`: plate-frame mm, ident/marker.py) watching too: (run, markers k × 3 mm,
    camera model)."""
    run, local, cam = _stream(w, pose_of_t, seconds, marks, cal)
    assert local is not None and cam is not None
    return run, local, cam


def _stream(w: World, pose_of_t, seconds: float, marks, cal=None, taps=()):
    from host.emu.cmachine import CMachine
    from host.host import Host
    from host.rate import RATE
    from host.runner import Runner

    from .log import Recorder
    from .marker import MarkerSensor

    p = plant_of(w)
    machine = CMachine(plant=p)  # the G474's own firmware, booted at pose 0 (its magnets' error none: the host's cal is `cal`'s)
    machine.set_zero(w.zero)
    host = Host(p.rig, RATE)
    if cal is not None:
        host.cal = np.asarray(cal, float)
        host.trim = host.cal.copy()
    host.mode = Follow(pose_of_t)  # pyright: ignore[reportAttributeAccessIssue]  # Host.mode takes any mode
    rec = Recorder().attach(host, machine)
    sensor = None if marks is None else MarkerSensor(p, marks, w.camera, w.seed)
    if sensor is not None and w.cam is not None:
        from .extrinsics import moved
        sensor.cam = moved(sensor.cam, w.cam)
    t0 = p.t
    events = [(t0 + t, fn) for t, fn in taps]
    Runner(host, machine, sensor, events).advance(t0 + seconds)
    run = rec.run(latency=w.camera.latency)
    return (run, None, None) if sensor is None else (run, sensor.local, sensor.cam)


def shake(w: World, seconds: float = 5.0, marks=None, cal=None):
    """The plate moved by ident/latency.py's multisine with the marker camera watching."""
    from . import latency
    from .marker import MARKS
    return stream_marked(w, latency.excite, seconds, MARKS if marks is None else marks, cal)


def hold_markers(w: World, setpoints, hold: float = 1.5, move: float = 1.0, marks=None, cal=None):
    """The plate taken through `setpoints` (each reached by a min-jerk move of `move` s and held `hold` s) with the
    marker camera watching: [(setpoint, mean pixels (k, 2) over the hold's last stretch)], the markers and the camera."""
    from .marker import MARKS
    sp = [np.asarray(x, float) for x in setpoints]
    seg = move + hold

    def pose_of_t(t):
        k = min(int(t // seg), len(sp) - 1)
        prev = sp[k - 1] if k else np.zeros(6)
        return prev + (sp[k] - prev) * smoothstep((t - k * seg) / move)

    from .marker import mean_seen
    run, local, cam = stream_marked(w, pose_of_t, seg * len(sp) + 0.2, MARKS if marks is None else marks, cal)
    t0, out = run.tick_t[0], []
    for k, x in enumerate(sp):
        a, b = t0 + k * seg + move + 0.5 * hold, t0 + (k + 1) * seg - 0.1 + w.camera.latency
        px = [f for t, f in zip(run.frame_t, run.frame_px, strict=True) if a + w.camera.latency <= t < b and f is not None]
        out.append((x, mean_seen(px)))  # (N, 2): each corner's mean over the frames that saw it
    return out, local, cam


TAP_AT = 2.8  # s into the stream: a LEAD s move home, then the hold the baseline is read from


def tap(w: World, cal=None, impulse: float = 0.2, width: float = 0.002, seconds: float = 3.6, at=(0.0, 0.0)):
    """A hammer tap straight down on the plate (`impulse` N·s over `width` s, world frame) at `at` (x, y mm from the centre)
    while the host holds home: the Run of the drives' ring-down (ident/tap.py). The first LEAD s is the move home."""
    from .suite import LEAD

    fz = -impulse / width
    ax, ay = at[0] * 1e-3, at[1] * 1e-3  # m: the wrench is about the platform's centre, τ = r × F

    def hit(p):
        p.wrench[:] = (0, 0, fz, ay * fz, -ax * fz, 0)

    def off(p):
        p.wrench[:] = 0

    return stream(w, lambda t: HOME * smoothstep(t / LEAD), seconds, cal, [(TAP_AT, hit), (TAP_AT + width, off)])


def tap_trace(w: World, cal=None, impulse: float = 0.2, width: float = 0.002, at=(0.0, 0.0), lead: float = 0.8, pre: float = 0.5,
              post: float = 0.4, dt: float = 5e-4):
    """The model of a tap: the same hammer as `tap`, the plant's own crank angles every `dt` s instead of the encoders' reads
    (ident/tapfit.py compares a real tap's reads with it at the reads' times). -> (t s from the tap, crank deviation (n, 6)
    rad from the mean before it). A shorter run than `tap`: `lead` s to home, `pre` s still, the tap, `post` s of ring."""
    rows: list = []
    hit_at = lead + pre
    fz = -impulse / width
    ax, ay = at[0] * 1e-3, at[1] * 1e-3

    def hit(p):
        p.wrench[:] = (0, 0, fz, ay * fz, -ax * fz, 0)

    def off(p):
        p.wrench[:] = 0

    def sample(p):
        rows.append((p.t, p.cranks()[0].copy()))

    taps = [(hit_at, hit), (hit_at + width, off)] + [(hit_at - 0.15 + k * dt, sample) for k in range(int((0.15 + post) / dt))]
    stream(w, lambda t: HOME * smoothstep(t / lead), hit_at + post + 0.01, cal, taps)
    t = np.array([r[0] for r in rows])
    q = np.array([r[1] for r in rows])
    t0 = t[0] + 0.15  # the plant's clock at the tap
    before = t < t0 - 0.01
    return t - t0, q - q[before].mean(0)


def world_of(ap, ball: str = "golf", seed: int = 1) -> World:
    """The refit simulated machine of an Applied (host/applied.py): the drive, the late camera at its place; no zero error (the host
    trims it away: validate.refit_world). Was Applied.world."""
    lat = ap.tau or TAU_NOMINAL
    cam = CameraSpec(latency=lat) if ap.noise_px is None else CameraSpec(latency=lat, noise_px=ap.noise_px, noise_d_px=ap.noise_px * 5 / 3)
    return World(ball=ball, servo=ap.servo, j0=ap.j0, camera=cam, cam=ap.cam_delta, seed=seed)


def plant_of_applied(ap, ball: str | None = "golf") -> Plant:
    """A Plant with the fitted drive (was Applied.plant)."""
    return plant_of(world_of(ap, ball or "golf"))
