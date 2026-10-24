"""One wall rally on the simulated machine: the host (host/rallier.py) alone sees the ball (returning/trial.py's build).

A fresh plant whose ball is `truth` and whose wall is `wall` (the host plans with the nominal ball, the fitted law and
the setup's wall), the hidden level error, the camera (latency, noise), the host at 800 Hz in Rally mode, all on the
plant's clock. The machine rises to home; WARMUP s later the serve: the ball let go `serve` mm above the plate's
center (offset `serve_xy` mm), still. Then it runs until the rally ends or MAX_HITS / `duration`.

Events (truth, sampled every SAMPLE s): a plate contact (the ball–plate normal force starts), a wall bounce (the ball's velocity along the
wall's normal turns). A hit = a wall bounce with a plate contact since the last one; dribbles (the host's recovery,
straight up) keep the ball in play without counting. Ends: the ball below the plate's top by DROP mm (it fell), at
rest on the plate (REST s of contact), a drive tripped, no wall within NO_WALL s of a strike.
Failure (`end`): cap (MAX_HITS: censored), time (the time cap first: censored too), drive limit (tripped), wall miss (a strike that did not reach
the wall), off plate (a ball planned for that came down and was missed), unplannable (plans tried, none), camera lost
(no plan tried: never estimated well enough), dead (at rest on the plate).
Per hit: the wall's point (lateral, height off the nominal aim, mm), the next contact's offset from the plate's
center (mm), the host's σ_L, the strike's kind.
"""

from __future__ import annotations

import gc

import numpy as np

from balance import joints
from balance.ball import BALLS, Ball
from balance.sensor import CameraSpec
from balance.wall import Wall
from catching.offtick import metrics as offtick_metrics, offtick, timed
from catching.stroke import Log, sensed
from catching.tickwarm import warm_flight
from host.flight import FlightSpec
from host.rallier import RSPEC, Rally, RallySpec
from host.runner import Runner

from .orbit import Setup

WARMUP, SERVE = 0.2, 600.0  # s at home before the serve; mm above the plate's top
MAX_HITS = 100  # a rally's cap (hits); its time cap: 30 s + PER_HIT s a hit (a period is ~0.77 s)
PER_HIT = 1.2
DROP, REST, NO_WALL = 150.0, 0.3, 1.5  # mm, s, s
SAMPLE = 1e-3  # s between the truth's samples (a contact lasts ~5–8 ms, a wall bounce turns v_n at once)
MM = 1e-3


def setup(setup_: Setup, ball: str = "tennis", truth: Ball | None = None, wall: Wall | None = None,
          camera: CameraSpec | None = None, spec: RallySpec = RSPEC, seed: int = 0, level=(0.0, 0.0),
          planner: str = "tick"):
    """planner: "tick" (plans in the frame's call) or catching/offtick.py's MODES ("proc": the worker, bit for bit the
    tick's; "model": the live host's timing, a plan back after plan_delay dropped)."""
    nominal = BALLS[ball]
    p, sim, host, sensor, link = sensed(truth or nominal, camera or CameraSpec(), seed, level)
    rally = (Rally if planner == "tick" else offtick(Rally))(nominal, sensor.cam, setup_, spec, FlightSpec())
    if planner != "tick":
        rally.offtick(planner)  # pyright: ignore[reportAttributeAccessIssue]
        timed(host, rally)
    p.set_wall(wall or setup_.wall, sensor.cam.center)
    host.mode = rally  # pyright: ignore[reportAttributeAccessIssue]
    warm_flight(rally, host, nominal.radius * 1e3)
    return p, Runner(host, sim, sensor, link=link()), rally


def run(setup_: Setup, ball: str = "tennis", truth: Ball | None = None, wall: Wall | None = None,
        camera: CameraSpec | None = None, spec: RallySpec = RSPEC, seed: int = 0, level=(0.0, 0.0),
        serve_xy=(0.0, 0.0), max_hits: int = MAX_HITS, duration: float | None = None, record: bool = False,
        planner: str = "tick"):
    p, runner, rally = setup(setup_, ball, truth, wall, camera, spec, seed, level, planner)
    try:
        dur = 30.0 + PER_HIT * max_hits if duration is None else duration
        return _run(p, runner, rally, setup_, wall or setup_.wall, serve_xy, max_hits, dur, record)
    finally:
        gc.unfreeze()


def _run(p, runner, rally: Rally, setup_: Setup, wall: Wall, serve_xy, max_hits, duration, record):
    cam = rally.cam
    runner.advance(p.t + rally.spec.rise + WARMUP)
    top = cam.center[2] + rally.z_b + cam.plate_top  # the plate's top at home, world mm
    aim_z = top + setup_.height * 1e3
    nw, lw = wall.out(), np.array([-wall.out()[1], wall.out()[0], 0.0])
    p.release_ball(cam.center + [serve_xy[0], serve_xy[1], cam.plate_top + rally.z_b + p.ball.radius / MM + SERVE],
                   np.zeros(3))
    p.take_load()
    log = Log(p)
    adr = joints.addresses(p.m, p.rig) if record else None
    t0, events, hits = p.t, [], []
    since_contact, contact_t, planned_until = False, None, -np.inf
    vn_prev, f_prev, end, traj = None, 0.0, None, []
    while True:
        runner.advance(p.t + SAMPLE)  # (the machine's own steps batched in the kernel between samples)
        log.take()
        b = p.ball_state()
        w, v = b["world"], b["world_vel"]
        if record and len(log.rows) % 5 == 1:  # (host/record.py's samples: 5 ms)
            j = p.m.joint("ball").qposadr[0]
            traj.append((p.t - t0, p.pose(), runner.host.setpoint.copy(), p.d.qpos[adr].copy(), w.copy(),
                         p.d.qpos[j + 3:j + 7].copy(), b["pos"][:2].copy()))
        st = rally.pending[2] if rally.pending else rally.strike
        if st is not None and st.t_c > p.t:
            planned_until = st.t_c
        f = log.rows[-1][4]
        if f > 0 and f_prev == 0:  # a plate contact
            kind = getattr(st, "kind", "rally") if st is not None and abs(st.t_c - p.t) < 0.05 else "none"
            events.append(("contact", p.t, w.copy(), kind))
            since_contact, contact_t = True, p.t
            if hits and hits[-1].get("next") is None:
                hits[-1]["next"] = (w[:2] - cam.center[:2]).tolist()
        f_prev = f
        vn = float(nw @ v)
        if vn_prev is not None and vn_prev < 0 < vn and float(nw @ (w - cam.center)) * MM < -wall.distance + 0.2:
            events.append(("wall", p.t, w.copy(), rally.stats["failed"]))
            if since_contact:
                last = rally.past[-1] if rally.past else rally.strike
                hits.append({"t": p.t - t0, "lat": float(lw @ (w - cam.center)), "dz": float(w[2] - aim_z),
                             "sigma_L": None if last is None else last.sigma_L,
                             "kind": getattr(last, "kind", "rally"), "next": None})
            since_contact = False
        vn_prev = vn
        n = len(hits)
        if n >= max_hits:
            end = "cap"
        elif p.t - t0 > duration:
            end = "time"
        elif log.tripped:
            end = "drive limit"
        elif w[2] < top - DROP:
            end = _why(events, rally, planned_until)
        elif since_contact and contact_t is not None and p.t - contact_t > NO_WALL and events[-1][0] == "contact":
            end = "dead" if f > 0 else "wall miss"
        elif f > 0 and contact_t is not None and p.t - contact_t > REST:
            end = "dead"
        if end:
            break
    out = {"hits": len(hits), "end": end, "t": p.t - t0, "per_hit": hits, "fallback_plans": rally.stats["fallback"],
           "dribbles": rally.stats["dribbles"],
           "plans": rally.stats["plans"], "failed": rally.stats["failed"], "binding": dict(rally.stats["binding"]),
           "ew_hat": rally.ew[0], "ew_obs": list(rally.stats["ew"]), "kappa": rally.kappa.mean,
           "follow_err_deg": float(np.degrees(log.err)), "load_max": float(max(log.load)) if log.load else None,
           "contacts": sum(e[0] == "contact" for e in events), "walls": sum(e[0] == "wall" for e in events),
           "plan_ms": _ms(rally.stats["plan_s"]), **offtick_metrics(rally, t0)}
    if not record:
        return out, None
    cols = ("t", "pose", "setpoint", "joints", "ball", "quat", "truth")
    return out, {c: np.array([r[i] for r in traj]) for i, c in enumerate(cols)}


def _ms(xs) -> dict:
    """p50, p99, max of the plans' times (ms), calls over 1 ms."""
    a = 1e3 * np.asarray(xs, float)
    a = a[a > 1.0]  # (off the tick, a call the plan gates turn away at once is ~10 µs: not a plan)
    return {"p50": float(np.median(a)), "p99": float(np.percentile(a, 99)), "max": float(a.max()), "n": int(a.size)} if a.size else {}


def _why(events, rally: Rally, planned_until: float) -> str:
    """The ball fell: what the last events say (module head)."""
    if not events:
        return "camera lost"
    kind, t = events[-1][0], events[-1][1]
    if kind == "contact":
        return "wall miss"
    if planned_until > t:
        return "off plate"
    return "unplannable" if rally.stats["failed"] > events[-1][3] else "camera lost"
