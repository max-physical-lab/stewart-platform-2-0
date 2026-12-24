"""The simulated machine with a hidden truth, driven the way the real one is (the only module of ident/ that
touches the sim stack: the estimators take logs).

`World` is the truth the host is not told: the encoders' zero error per leg (`zero`, crank rad: host/emu/cmachine.py
CMachine.set_zero) and the ball. `balance_at` runs the host's Balance mode about a base pose and returns the log
(host/session/simtrial.py Trial.run: truth beside the host's own records); `hold_at` streams a smooth move to a setpoint and
reads the pose the plate stands at: the end-to-end check that a calibration took (residual = stands − setpoint).
Both take the calibration the host would be given (`cal`: Host.cal, the zero error it trims by).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache

import numpy as np

from control.balancer import Balancer, ControlSpec

from plant.apart import Apart
from plant.ballbody import pivot
from host.session.simtrial import Trial, WARMUP, lag
from plant.plant import Plant
from hw.ball import BENCH
from hw.camera import CameraSpec
from host.session.siminproc import make_plant
from host.emu.record import KEEP
from host.session.host import Follow
from core.profile import smoothstep

from host.cal.calibrate import HOME
from host.rules import excite

SETTLE = 1.0  # s a hold is given to reach its pose before it is read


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
    contacts: bool = False  # the machine's parts may meet (a blow: `tap`); else that ends the run (plant/apart.py)


def plant_of(w: World) -> Plant:
    """The plant of the hidden truth: the host's plant factory (host/session/siminproc.py make_plant), the fit as the host's fit is built."""
    fit = None if w.servo is None and w.j0 is None else {"servo": w.servo, "j0": w.j0}
    return make_plant(w.ball, fit)


def _trial(p: Plant, w: World, policy, base, cal, tau: float = 0.0, host_cam=None) -> Trial:
    looks = [] if w.contacts else [Apart(p).tick]
    trial = Trial(
        p,
        policy,
        camera=w.camera,
        lag=tau,
        seed=w.seed,
        base=tuple(base),
        host_cam=host_cam,
        zero=w.zero,
        cam_off=w.cam,
        host_cal=cal,
    )
    trial.runner.on_tick.extend(looks)
    return trial


def balance_at(w: World, base, seconds: float, cal=None, xy=(0.0, 0.0), host_cam=None) -> dict:
    """Balance the ball about `base` (mm, deg; the plate moved there first) for `seconds` from the ball's release
    at xy: the log of host/session/simtrial.py Trial.run (t from the release; truth `pose`, the host's `cmd`, `pos`, `est_pos`)."""
    p = plant_of(w)
    cone = p.tilt_cap
    assert p.ball is not None and cone is not None  # a plant built with a catalog ball: its cone is certified
    t = _trial(p, w, Balancer(p.ball.k, pivot(p), cone, ControlSpec()), base, cal, lag(w.ball), host_cam)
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
    t.host.mode = Follow(lambda u: sp * smoothstep(u / move))
    log = t.run(move + SETTLE + read)
    return log["pose"][log["t"] >= log["t"][-1] - read].mean(0)


def stream(w: World, pose_of_t, seconds: float, cal=None, taps=()):
    """The host streaming `pose_of_t` (s from the start -> mm, deg; host/session/host.py Follow) for `seconds`: the Run
    (host/tapes/runlog.py) it leaves."""
    return run_stream(w, pose_of_t, seconds, None, cal, taps)[0]


def stream_marked(w: World, pose_of_t, seconds: float, marks, cal=None):
    """As `stream`, a marker camera (`marks`: plate-frame mm, host/sense/marker.py) watching too: (run, markers k × 3 mm,
    camera model)."""
    run, local, cam, _ = run_stream(w, pose_of_t, seconds, marks, cal)
    assert local is not None and cam is not None
    return run, local, cam


def run_stream(w: World, pose_of_t, seconds: float, marks, cal=None, taps=(), keep: int | None = KEEP):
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
        host_cal=cal,
        keep=keep,
        eager=True,
    )
    sim.runner.on_tick.extend(looks)
    t0 = p.t  # the stream's clock: its first tick is t0 (Follow's origin), taps are s from it
    for t, fn in taps:
        sim.runner.at(t0 + t, fn)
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


def shake(w: World, seconds: float = 5.0, marks=None, cal=None):
    """The plate moved by ident/latency.py's multisine with the marker camera watching."""
    from . import latency  # lazy: defers numba
    from host.sense.marker import MARKS  # lazy: defers cv2/numba

    return stream_marked(w, latency.excite, seconds, MARKS if marks is None else marks, cal)


def hold_markers(w: World, setpoints, hold: float = 1.5, move: float = 1.0, marks=None, cal=None):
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

    run, local, cam = stream_marked(w, pose_of_t, seg * len(sp) + 0.2, MARKS if marks is None else marks, cal)
    t0, out = run.tick_t[0], []
    for k, x in enumerate(sp):
        a, b = t0 + k * seg + move + 0.5 * hold, t0 + (k + 1) * seg - 0.1 + w.camera.latency
        px = [
            f for t, f in zip(run.frame_t, run.frame_px, strict=True) if a + w.camera.latency <= t < b and f is not None
        ]
        out.append((x, mean_seen(px)))  # (N, 2): each corner's mean over the frames that saw it
    return out, local, cam


TAP_AT = 2.8  # s into the stream: a LEAD s move home, then the hold the baseline is read from


def tap(w: World, cal=None, impulse: float = 0.2, width: float = 0.002, seconds: float = 3.6, at=(0.0, 0.0)):
    """A hammer tap straight down on the plate (`impulse` N·s over `width` s, world frame) at `at` (x, y mm from the centre)
    while the host holds home: the Run of the drives' ring-down (ident/tap.py). The first LEAD s is the move home."""
    from .suite import LEAD  # lazy: defers cv2/numba

    fz = -impulse / width
    ax, ay = at[0] * 1e-3, at[1] * 1e-3  # m: the wrench is about the platform's centre, τ = r × F

    def hit(p):
        p.wrench[:] = (0, 0, fz, ay * fz, -ax * fz, 0)

    def off(p):
        p.wrench[:] = 0

    return stream(
        replace(w, contacts=True),
        lambda t: HOME * smoothstep(t / LEAD),
        seconds,
        cal,
        [(TAP_AT, hit), (TAP_AT + width, off)],
    )


def tap_trace(
    w: World,
    cal=None,
    impulse: float = 0.2,
    width: float = 0.002,
    at=(0.0, 0.0),
    lead: float = 0.8,
    pre: float = 0.5,
    post: float = 0.4,
    dt: float = 5e-4,
):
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

    taps = [(hit_at, hit), (hit_at + width, off)] + [
        (hit_at - 0.15 + k * dt, sample) for k in range(int((0.15 + post) / dt))
    ]
    stream(replace(w, contacts=True), lambda t: HOME * smoothstep(t / lead), hit_at + post + 0.01, cal, taps)
    t = np.array([r[0] for r in rows])
    q = np.array([r[1] for r in rows])
    t0 = t[0] + 0.15  # the plant's clock at the tap
    before = t < t0 - 0.01
    return t - t0, q - q[before].mean(0)


def world_of(ap, ball: str = BENCH, seed: int = 1) -> World:
    """The refit simulated machine of an Applied (host/rules/applied.py): the drive, the late camera at its place; no zero error (the host
    trims it away: validate.refit_world). Was Applied.world."""
    lat = ap.latency
    cam = (
        CameraSpec(latency=lat)
        if ap.noise_px is None
        else CameraSpec(latency=lat, noise_px=ap.noise_px, noise_d_px=ap.noise_px * 5 / 3)
    )
    return World(ball=ball, servo=ap.servo, j0=ap.j0, camera=cam, cam=ap.cam_delta, seed=seed)
