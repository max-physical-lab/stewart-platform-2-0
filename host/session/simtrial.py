"""A balance trial on the simulated machine: the host balancing, logged.

The host (host/session/host.py, Balance mode: camera -> filter -> policy) drives the
simulated machine (host/emu/cmachine.py: the G474's firmware over the plant) on the plant's
clock (host/session/runner.py); the camera (plant/sensor.py) watches the plant.
The policy sees only the host's estimate, never the plant. `level` (deg,
roll and pitch) mis-levels pose 0: an encoder zero error the host cannot see.
`base`: the pose it balances about; the machine boots at pose 0, so it moves
there first as the live machine does (host/rules/plan.py plan_move at half speed,
the camera and filter running), done at `t_base`.

fit_lag: the platform's tilt lag on the emulated machine (host/session/siminproc.py: drawn
from a fixed seed as a session draws its own, booted, the F5 speed at the
firmware's, the host's 800 Hz ticks over USB, host/emu/cmachine.py wired; the
phase of the pose against a streamed sine about the pose origin, as a
first-order lag; the balancer tilts about the pivot, with a translation the
legs add): the host's expected pose for the filter's input (host/session/modes.py
Balance.lag). The Trial below runs the lumped machine (every frame on its
own step) on the same τ.
"""

from __future__ import annotations

import json
import threading

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from host.machine.timing import check_rate
from host.safety import admission
from host.safety.accel import A_PLAN
from host.rules.dynamics import Dynamics, model_for
from host.session.host import Follow
from host.session.siminproc import assemble
from host.session.modes import Balance, Policy
from host.rules.plan import budget, plan_move
from host.base.rate import HOST_HZ

from plant import joints
from space.scene import stamp
from hw.ball import Ball
from hw.camera import Camera
from control.estimator import HISTORY, KFSpec
from kin.crank import DEG
from plant.plant import Plant
from hw.camera import CameraSpec, ball_stream
from plant.sensor import Sensor


@dataclass
class Trial:
    plant: Plant
    policy: Policy
    camera: CameraSpec = field(default_factory=ball_stream)
    kf: KFSpec = field(default_factory=KFSpec)
    lag: float = 0.0  # s, setpoint -> pose the estimator assumes
    seed: int = 0
    events: list = field(default_factory=list)  # [(t, fn(plant))]: disturbances
    rate: float = HOST_HZ  # Hz, host ticks
    level: tuple = (0.0, 0.0)  # deg, hidden mis-level of pose 0
    base: tuple = (0.0,) * 6  # mm, deg: the pose it balances about
    host_ball: Ball | None = None  # the ball the host plans with (None: the plant's; evals/perturb.py)
    host_cam: Camera | None = None  # the camera the host reads frames with (None: the sensor's)
    zero: np.ndarray | None = (
        None  # crank rad: the encoders' zero error hidden from the host (host/session/siminproc.py assemble)
    )
    cam_off: np.ndarray | None = None  # the sensor's hidden offset from the rig's (host/session/siminproc.py assemble)
    host_cal: np.ndarray | None = (
        None  # the host's calibration (None: the machine's own, host/session/siminproc.py assemble)
    )
    host_ik: Any = (
        None  # the legs the host drives (Host.use_ik; None: the nominal), set before the law is bound to them
    )

    def __post_init__(self):
        check_rate(self.rate)  # the Host's budget rests on the delivery measured at one rate
        if not 1 / self.rate <= self.camera.latency < HISTORY:
            raise ValueError(
                f"camera latency {self.camera.latency} s: the filter needs one host tick ({1 / self.rate} s) <= latency < {HISTORY} s"
            )
        p = self.plant
        self.sensor = Sensor(p, self.camera, self.seed)
        read_cam = self.host_cam or self.sensor.cam  # the host's camera model: the nominal one, never the hidden offset
        # The lumped machine: the G474's own firmware over the plant, no USB model (the host's tick reaches it at once). Its
        # draws come from rng 0 as the machine always had (CMachine's default seed), the F5 timer among them.
        sim = assemble(
            np.random.default_rng(0),
            plant=p,
            level=self.level,
            usb=False,
            rate=self.rate,
            sensor=self.sensor,
            events=self.events,
            zero=self.zero,
            cam_off=self.cam_off,
            host_cal=self.host_cal,
        )
        self.machine, self.host = sim.machine, sim.host
        sim.machine.boot()  # before any time is read below: the boot takes seconds of plant time (the motor supply's dwell)
        if self.host_ik is not None:
            self.host.use_ik(self.host_ik)
        base, approach = np.asarray(self.base, float), None
        if base.any():
            dyn = _planner(p.rig)
            plan = plan_move(dyn, budget(dyn, self.rate), np.zeros(6), base, 0.5)
            admission.move(
                p.rig, plan, self.rate, "the base move"
            )  # judged as a served move is (host/safety/admission.py)
            approach = plan, p.t
        self.t_base = p.t + (approach[0].T if approach else 0.0)
        hb: Ball = self.host_ball or p.ball  # pyright: ignore[reportAssignmentType] — a Trial has a ball
        if hasattr(
            self.policy, "bound"
        ):  # a Balancer: held to the crank on this host's IK about where it balances (control/feasible.py)
            self.policy.bound(self.host.ik, base, A_PLAN, _planner(p.rig).balance_speed_max)
        self.mode = Balance(self.policy, hb.k, hb.radius_mm, read_cam, self.kf, self.lag, base=base, approach=approach)
        self.host.mode = self.mode
        self.runner = sim.runner
        self.cranks: list = []  # (t, sent crank rad) per host tick: what a real run's AccelGuard reads (host/served/rtrun.py)
        self.runner.on_tick.append(self._crank)

    def _crank(self, _p) -> None:
        """Before each tick (Runner.on_tick): the last tick's sent angles (host/session/switch.py SourceSwitch), once."""
        s = self.host.switch
        if s.last is not None and s.t is not None and (not self.cranks or self.cranks[-1][0] != s.t):
            self.cranks.append((s.t, s.last.copy()))

    def run(self, duration: float, log_every: float = 0.005, until: Callable[[], bool] = lambda: False) -> dict:
        """Run `duration` s on, or to the step after which `until()` holds; log truth (the ball also in the world: mm,
        quaternion), estimate, setpoint and pose, and the machine's joint vector (6×6
        rad: plant/joints.py)."""
        p = self.plant
        rows = []
        seen = len(self.mode.frames)
        ticked = len(self.cranks)
        adr = joints.addresses(p.m, p.rig)
        every = round(log_every / p.m.opt.timestep)
        t_end = p.t + duration
        while p.t < t_end - 1e-12 and not until():
            self.runner.step()
            if p.s % every == 0:
                b, e = p.ball_state(), self.mode.est.state()
                nan2 = np.full(2, np.nan)
                j = p.m.joint("ball").qposadr[0]
                rows.append(
                    (
                        p.t,
                        b["pos"][:2],
                        b["vel"][:2],
                        e.get("pos", nan2),
                        e.get("vel", nan2),
                        e.get("bias", nan2),
                        self.host.setpoint.copy(),
                        p.pose(),
                        b["pos"][2],
                        b["world"],
                        p.d.qpos[j + 3 : j + 7].copy(),
                        p.d.qpos[adr],
                    )
                )
        cols = ("t", "pos", "vel", "est_pos", "est_vel", "bias", "cmd", "pose", "gap", "ball", "quat", "joints")
        log: dict[str, Any] = {c: np.array([r[i] for r in rows]) for i, c in enumerate(cols)}
        log["frames"] = self.mode.frames[seen:]  # those of this run
        self._crank(p)  # (the run's last tick: on_tick records a tick only before the next one)
        ck = self.cranks[max(0, ticked - 2) :]  # this run's ticks, with those before it the guard's first reading needs
        log["crank_t"], log["crank_q"] = np.array([c[0] for c in ck]), np.array([c[1] for c in ck]).reshape(-1, 6)
        return log


def _planner(rig: dict) -> Dynamics:
    """The host's move planner for this rig (host/rules/dynamics.py model_for: compiled once a process)."""
    return model_for(rig)


LAG_SEED = 0  # the machine fit_lag draws (as Live(seed=LAG_SEED) would its own)
WARMUP = 0.3  # s at home before the ball


def fit_lag(
    ball,
    f: float = 4.0,
    amp: float = 3.0,
    settle: float = 0.5,
    cycles: int = 4,
    seed: int = LAG_SEED,
    rate: float = HOST_HZ,
    servo: dict | None = None,
    j0: float | None = None,
) -> dict:
    """Roll sine at f Hz streamed by the host (rate Hz ticks) to a fresh live
    machine with `ball` (drawn from `seed` in host/session/siminproc.py's order: magnets,
    clocks, USB); the pose's phase -> τ = tan(−φ)/(2πf). `servo`, `j0`: a refit
    machine's drive (Plant(servo=…), plant/whatif.py set_j0; ident/sim.py World)."""
    fit = None if servo is None and j0 is None else {"servo": servo, "j0": j0}
    sim = assemble(np.random.default_rng(seed), ball, fit, rate=rate)
    p, host = sim.plant, sim.host
    host.mode = mode = Follow(lambda t: [0, 0, 0, amp * np.sin(2 * np.pi * f * t), 0, 0])
    run = sim.runner
    run.step()  # the host's first tick: the sine's t = 0 (Follow.t0; the boot took plant time before it)
    t0 = mode.t0
    assert t0 is not None
    t_end = settle + cycles / f
    ts, ys = [], []
    while p.t - t0 < t_end:
        run.step()
        if p.t - t0 > settle and p.s % 5 == 0:
            ts.append(p.t - t0)
            ys.append(p.pose()[3])
    t, y = np.array(ts), np.array(ys)
    z = 2 * np.mean(y * np.exp(-2j * np.pi * f * t)) / (-1j * amp)  # pose / command
    phase = float(np.angle(z))
    return {"f": f, "gain": float(abs(z)), "phase_deg": phase / DEG, "tau": float(np.tan(-phase) / (2 * np.pi * f))}


_LAG: dict[
    tuple, float
] = {}  # (ball, the build products' stamp, the drive) -> tau: a rebuilt stewart XML or a refit drive is fitted anew
_LAG_LOCK = threading.Lock()  # the live session's thread and the /api/ runs' fit concurrently


def lag(ball: str, servo: dict | None = None, j0: float | None = None) -> float:
    built = stamp()  # before the plant reads stewart XML
    key = (ball, built, json.dumps(servo, sort_keys=True), j0)
    with _LAG_LOCK:  # one fit per (ball, build, drive), whoever asks
        tau = _LAG.get(key)
        if tau is None:
            tau = _LAG[key] = fit_lag(ball, servo=servo, j0=j0)["tau"]
            for k in [k for k in _LAG if k[1] != built]:
                del _LAG[k]  # an older build's: never asked again
    return tau
