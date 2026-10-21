"""One return on the simulated machine: the host (host/returner.py) alone sees the ball.

As catching/trial.py: a fresh plant whose ball is `truth` (the host plans with the nominal one and the
fitted law, returning/law.json), the hidden level error, the camera (latency, noise), the host at 800 Hz
in Return mode, all on the plant's clock, built as the live session builds it (catching/stroke.py
live_machine: drawn drive and G474 clocks, the F5 speed field at the host cap, USB). The machine rises
to the wait pose, WARMUP s later the pitcher (host/pitch.py: the live Pitcher's own solver) throws.

Metrics (mm, s; from the release on):
- struck: the plate touched the ball (contacts: how many separate contacts), planned: a strike was in force;
- landing: where it came down through the target's height after its last contact with the plate
  (truth, interpolated between plant steps), err (horizontal, from the target), sigma_L (the plan's own
  prediction), err_xy;
- plans, failed, jumps, binding (the planner's limit for a failed plan), plan_ms_max, tick_us_p99;
- follow_err_deg (largest drive following error, motor), over23_ms, tripped, load_max (1 = ceiling);
- kappa: the host's restitution scale after the throw (returning/restitution.py: mean, sd, contacts used).
`throws` > 1: the same throw again on the same machine and ball once the host is waiting again (the host
keeps what it learned: κ); the metrics are the last throw's, the earlier ones' in `before`.

    run({"aim": [0, 0], "height": 600, "azimuth": 0, "distance": 1500, "apex": 900}, target, "golf")
"""

from __future__ import annotations

import gc
from dataclasses import replace

import numpy as np

from balance.ball import BALLS, Ball
from balance.plant import Plant
from balance.sensor import CameraSpec
from catching.tickwarm import warm_flight
from catching.offtick import metrics as offtick_metrics, offtick, timed
from catching.stroke import Log, sensed
from host.flight import FlightSpec
from host.pitch import release
from host.returner import SPEC, Return, ReturnSpec
from host.runner import Runner
from returning.early import perturb

WARMUP = 0.2  # s at the wait pose before the throw
DURATION = 3.0  # s after it at most
MM = 1e-3


def setup(ball: str = "golf", truth: Ball | None = None, camera: CameraSpec | None = None,
          spec: ReturnSpec = SPEC, flight: FlightSpec = FlightSpec(), seed: int = 0, level=(0.0, 0.0),
          target=None, ext=None, j0: float | None = None, zero=None, servo: dict | None = None,
          planner: str = "tick") -> tuple[Plant, Runner, Return]:
    """planner: "tick" (plans in the frame's call) or catching/offtick.py's MODES ("model": the live host's timing).
    j0: × the plant's rotor inertia, servo: {kp, kv, td} × the fitted gains and delay (balance/whatif.py; the
    sensitivity sweep's); zero: crank rad of homing residual (host/machine.py SimMachine.level `extra`)."""
    nominal = BALLS[ball]  # (camera None: CameraSpec(), built here: its default reads rig.json, not at import)
    p, sim, host, sensor, link = sensed(truth or nominal, camera or CameraSpec(), seed, level, ext, zero)
    if j0 is not None:
        from balance.whatif import set_j0  # noqa: PLC0415

        set_j0(p, p.j0 * j0)
    if servo:
        from balance.whatif import set_servo  # noqa: PLC0415

        set_servo(p, **servo)
    ret = (Return if planner == "tick" else offtick(Return))(nominal, sensor.cam, target, spec, flight)
    if planner != "tick":
        ret.offtick(planner)  # pyright: ignore[reportAttributeAccessIssue]
        timed(host, ret)
    if ext is not None:  # external cameras feed the flight filter (balance/exttrack.py ExtOpt; host/extfeed.py)
        ret.use_ext(ext.only)
    host.mode = ret  # pyright: ignore[reportAttributeAccessIssue] — Host.mode is typed as its first mode (Hold)
    warm_flight(ret, host, nominal.radius * 1e3)  # (the filter's kernels loaded off the tick, as Catch's trial)
    return p, Runner(host, sim, sensor, link=link()), ret


def run(case: dict, target, ball: str = "golf", truth: Ball | None = None, camera: CameraSpec | None = None,
        spec: ReturnSpec = SPEC, seed: int = 0, level=(0.0, 0.0), duration: float = DURATION,
        poses: bool = False, throws: int = 1, launch: str | None = None, told: bool = False,
        ext=None, j0: float | None = None, zero=None, servo: dict | None = None, planner: str = "tick") -> tuple[dict, dict]:
    """`poses`: the plate's true pose every 1 ms in the log too ("poses", returning/audit.py walks them).
    `launch`: the ball leaves as drawn from that launch prior around the command (returning/early.py PRIORS;
    None or "exact": as commanded); `told`: the host is told the command's release (Return.expect)."""
    target = np.asarray(target, float)
    p, runner, ret = setup(ball, truth, camera, spec, FlightSpec(), seed, level, target, ext, j0, zero, servo, planner)
    try:
        return _run(p, runner, ret, case, target, duration, poses, throws, launch, told, seed)
    finally:
        gc.unfreeze()  # (warm_flight froze the setup: a pool worker's plants would never be collected)


def _run(p, runner, ret, case, target, duration, poses, throws, launch, told, seed) -> tuple[dict, dict]:
    runner.advance(p.t + ret.spec.rise + WARMUP)
    before = []
    for _ in range(throws - 1):
        m, _ = _throw(p, runner, ret, case, target, duration, False, launch, told, seed)
        before.append(m)
        p.park_ball()
        runner.advance(p.t + ret.flight.spec.lost + 0.8)  # forgotten, back at the wait pose
        ret.strike = None
    m, log = _throw(p, runner, ret, case, target, duration, poses, launch, told, seed)
    return ({**m, "before": before} if before else m), log


def _throw(p, runner, ret: Return, case, target, duration, poses, launch=None, told=False, seed=0):
    rel, _ = release(p, case)
    early = ret.expect(rel.p, rel.v, runner.host.t) if told else None
    if launch is not None:
        q, v = perturb(rel.p, rel.v, launch, np.random.default_rng([seed, 11, len(ret.past)]))
        rel = replace(rel, p=q, v=v)
    n0 = len(ret.past)
    for k in ("plans", "failed", "jumps"):
        ret.stats[k] = 0
    ret.stats["binding"] = {}
    t0 = p.t
    p.release_ball(rel.p, rel.v, rel.spin)
    p.take_load()
    ret.stats["tick_s"].clear()
    log = Log(p)
    pos, ts, plate = [], [], []
    while p.t < t0 + duration:
        runner.step()
        log.take()
        if poses and len(ts) % 10 == 0:
            plate.append(p.pose())
        w = p.ball_state()["world"]
        pos.append(w)
        ts.append(p.t)
        if w[2] < p.table / MM + p.ball.radius / MM + 1 or (len(log.rows) > 50 and w[2] < target[2] - 400):
            break
    st = ret.past[-1] if len(ret.past) > n0 else ret.strike
    m = metrics(np.array(ts), np.array(pos), log, ret, target, t0, st)
    return ({**m, "early": early} if early is not None else m), {
        "t": np.array(ts), "pos": np.array(pos), "log": log.array(), "poses": np.array(plate), "strike": st}


def metrics(t, pos, log: Log, ret: Return, target, t0, st) -> dict:
    L = log.array()
    f = L[:, 4]
    on = np.flatnonzero((f[1:] > 0) & (f[:-1] == 0)) + 1
    load = np.array(log.load)
    out = {"struck": bool(on.size), "contacts": int(on.size), "planned": st is not None,
           "plans": ret.stats["plans"], "failed": ret.stats["failed"], "jumps": ret.stats["jumps"],
           "binding": dict(ret.stats["binding"]),
           "plan_ms_max": 1e3 * max(ret.stats["plan_s"], default=0.0),
           "tick_us_p99": 1e6 * float(np.percentile(ret.stats["tick_s"], 99)) if ret.stats["tick_s"] else None,
           "follow_err_deg": float(np.degrees(log.err)), "over23_ms": 1e3 * log.over, "tripped": log.tripped,
           "load_max": float(load.max()) if load.size else None, "landing": None, "err": None,
           "aim_mm": ret.aim_used, "zone_tried": ret.zone_tried, **offtick_metrics(ret, t0),
           "kappa": {"mean": ret.kappa.mean, "sd": ret.kappa.sd, "n": ret.kappa.n, "last": ret.kappa.last},
           "level": None if ret.level is None else {"mean": ret.level.mean.tolist(), "sd": ret.level.sd.tolist(),
                                                     "n": ret.level.n, "rejected": dict(ret.level.rejected)}}
    if st is not None:
        out.update({"sigma_L": st.sigma_L, "theta": st.theta, "phi": st.phi, "u": st.u, "tf": st.tf, "t_c": st.t_c - t0,
                    "use": st.use})
    if not on.size:
        return out
    last = np.flatnonzero(f > 0)[-1]
    z = pos[:, 2]
    k = np.flatnonzero((z[1:] < target[2]) & (z[:-1] >= target[2]) & (np.arange(1, len(z)) > last))
    if k.size:
        i = k[0] + 1
        w = (z[i - 1] - target[2]) / (z[i - 1] - z[i])
        land = pos[i - 1] + w * (pos[i] - pos[i - 1])
        out.update({"landing": land.tolist(), "t_land": float(t[i - 1] + w * (t[i] - t[i - 1]) - t0),
                    "err_xy": (land[:2] - target[:2]).tolist(), "err": float(np.hypot(*(land[:2] - target[:2])))})
    return out
