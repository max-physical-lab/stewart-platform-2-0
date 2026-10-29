"""One wall rally on the simulated machine: the host (host/rallier.py) alone sees the ball (returning/trial.py's build).

A fresh plant whose ball is `truth` and whose wall is `wall` (the host plans with the nominal ball, the fitted law and
the setup's wall), the hidden level error, the camera (latency, noise), the host at 800 Hz in Rally mode, all on the
plant's clock. The machine rises to home; WARMUP s later the serve: the ball let go `serve` mm above the plate's
center (offset `serve_xy` mm), still. Then it runs until the rally ends or MAX_HITS / `duration`.

Events (truth, sampled every SAMPLE s): a plate contact (the ball–plate normal force starts), a wall bounce (the ball's
velocity along the wall's normal turns with the ball within WALL_GAP mm of the face). A hit = a wall bounce with a plate
contact since the last one; dribbles (the host's recovery, straight up) keep the ball in play without counting. Ends: the
ball below the plate's top by DROP mm (it fell), at rest on the plate (REST s of contact), a hit past the drives' limits
(rally/drives.py: Catch's gate `limits` on the hit's window; `gate` False: only counted), no wall within NO_WALL s of a strike.
Failure (`end`): cap (MAX_HITS: censored), time (the time cap first: censored too), drive limit (a hit's window broke the
speed cap, saturated SAT_MS, was past 23° OVER_MS, or a drive tripped: `limit` says which; that hit is not counted), wall
miss (a strike that did not reach the wall), off plate (a ball planned for that came down and was missed), unplannable
(plans tried, none), camera lost (no plan tried: never estimated well enough), dead (at rest on the plate).
Per hit: the wall's point (lateral, height off the nominal aim, mm), the next contact's offset from the plate's
center (mm), the host's σ_L, the strike's kind, its drives (`drive`: rally/drives.py hit).
"""

from __future__ import annotations

import gc

import numpy as np

from balance import joints
from balance.ball import BALLS, Ball
from balance.sensor import CameraSpec
from balance.wall import Wall
from catching import worlderr
from catching.offtick import metrics as offtick_metrics, offtick, timed
from catching.stroke import sensed
from catching.tickwarm import warm_flight
from catching.worlderr import NOMINAL, WorldErr
from host.flight import FlightSpec
from host.rallier import RSPEC, Rally, RallySpec
from host.runner import Runner

from . import drives
from .orbit import Setup

WARMUP, SERVE = 0.2, 600.0  # s at home before the serve; mm above the plate's top
MAX_HITS = 100  # a rally's cap (hits); its time cap: 30 s + PER_HIT s a hit (a period is ~0.77 s)
PER_HIT = 1.2
DROP, REST, NO_WALL = 150.0, 0.3, 1.5  # mm, s, s
WALL_GAP = 5.0  # mm: a wall bounce turns the ball's normal velocity this close to the face (the plant's map fires
# ≤ |v_n|·h before it, < 1 mm; a sample later the ball is |v_n|·SAMPLE ≈ 1.5 mm off it)
EST_LEAD = 0.02  # s: the truth for a strike's incoming estimate, sampled this long before its t_c (in free flight: a
# contact comes ±10 ms off t_c and its first force sample may already be a ms into it)
SAMPLE = 1e-3  # s between the truth's samples (a contact lasts ~5–8 ms, a wall bounce turns v_n at once)
MM = 1e-3


def setup(setup_: Setup, ball: str = "tennis", truth: Ball | None = None, wall: Wall | None = None,
          camera: CameraSpec | None = None, spec: RallySpec = RSPEC, seed: int = 0, level=(0.0, 0.0),
          planner: str = "tick", world: WorldErr = NOMINAL, hidden=None):
    """planner: "tick" (plans in the frame's call) or catching/offtick.py's MODES ("proc": the worker, bit for bit the
    tick's; "model": the live host's timing, a plan back after plan_delay dropped). world: the machine's calibration
    errors (catching/worlderr.py: the camera's mount, the encoders' zeros, pose 0's height, J0). hidden(plant, machine, host, sensor,
    ball) -> (camera, ball): catching/trial.py `setup`'s (ident/sessions.py)."""
    nominal = BALLS[ball]
    p, sim, host, sensor, link = sensed(truth or nominal, camera or CameraSpec(), seed, level)
    cam = sensor.cam  # (the host's: nominal; `world` may move the one that sees)
    worlderr.apply(world, p, sim, sensor, level, seed)
    if hidden is not None:
        cam, nominal = hidden(p, sim, host, sensor, nominal)
    rally = (Rally if planner == "tick" else offtick(Rally))(nominal, cam, setup_, spec, FlightSpec())
    if planner != "tick":
        rally.offtick(planner)  # pyright: ignore[reportAttributeAccessIssue]
        timed(host, rally)
    p.set_wall(wall or setup_.wall, cam.center)
    host.mode = rally  # pyright: ignore[reportAttributeAccessIssue]
    warm_flight(rally, host, nominal.radius * 1e3)
    return p, Runner(host, sim, sensor, link=link()), rally


def run(setup_: Setup, ball: str = "tennis", truth: Ball | None = None, wall: Wall | None = None,
        camera: CameraSpec | None = None, spec: RallySpec = RSPEC, seed: int = 0, level=(0.0, 0.0),
        serve_xy=(0.0, 0.0), max_hits: int = MAX_HITS, duration: float | None = None, record: bool = False,
        planner: str = "tick", gate: bool = True, world: WorldErr = NOMINAL, lift: float = 1.0, hold: float = 0.0, hidden=None):
    """`lift`: × the true ball's Magnus lift (a real ball's C_L saturates at high spin: rally/bench.py --fix cl). `hold`:
    s the serve's ball is held still (a hand, a holder) before it is let go (rally/bench.py --hold)."""
    p, runner, rally = setup(setup_, ball, truth, wall, camera, spec, seed, level, planner, world, hidden)
    set_lift(p, lift)
    try:
        dur = 30.0 + PER_HIT * max_hits if duration is None else duration
        return _run(p, runner, rally, setup_, wall or setup_.wall, serve_xy, max_hits, dur, record, gate, hold)
    finally:
        gc.unfreeze()


def set_lift(p, lift: float) -> None:
    if lift != 1.0:  # (the plant's air constant, in place: the kernel holds the same array, as set_wall's)
        p._drag.km *= lift  # pyright: ignore[reportOptionalMemberAccess]
        p.ball_consts()[0][1] = p._drag.km  # pyright: ignore[reportOptionalMemberAccess]


def _run(p, runner, rally: Rally, setup_: Setup, wall: Wall, serve_xy, max_hits, duration, record, gate=True,
         hold: float = 0.0):
    runner.advance(p.t + rally.spec.rise + WARMUP)
    return rally_once(p, runner, rally, setup_, wall, serve_xy, max_hits, duration, record, gate, hold)


def rally_once(p, runner, rally: Rally, setup_: Setup, wall: Wall, serve_xy, max_hits, duration, record, gate=True,
               hold: float = 0.0):
    """One serve and its rally on the machine at home, to its end (rally/session.py: again, on the same host)."""
    cam = rally.cam
    top = cam.center[2] + rally.z_b + cam.plate_top  # the plate's top at home, world mm
    aim_z = top + setup_.height * 1e3
    nw, lw = wall.out(), np.array([-wall.out()[1], wall.out()[0], 0.0])
    face = wall.distance / MM - p.ball.radius / MM  # mm: nw·(ball − center) + face = the ball's gap to the wall
    at = cam.center + [serve_xy[0], serve_xy[1], cam.plate_top + rally.z_b + p.ball.radius / MM + SERVE]
    p.release_ball(at, np.zeros(3))
    for _ in range(round(hold / p.servo_p["dt"])):  # (held: the host sees a ball at rest first, then the fall)
        runner.step()
        p.release_ball(at, np.zeros(3))
    p.take_load()
    log, sent = drives.DriveLog(p), []
    tick = lambda _: sent.append((runner.host.t, runner.host.q.copy()))  # noqa: E731  (the last tick's, before the next)
    runner.on_tick.append(tick)
    i_win, limit, viol = 0, None, 0  # the open hit window's first row; the failing hit's drives; hits past a limit
    adr = joints.addresses(p.m, p.rig) if record else None
    t0, events, hits = p.t, [], []
    since_contact, contact_t, planned_until = False, None, -np.inf
    vn_prev, f_prev, end, traj = None, 0.0, None, []
    probe, est = {}, None  # the truth EST_LEAD s before each strike's t_c (id -> sample); the strike's estimate
    fine = max(1, round(SAMPLE / p.servo_p["dt"]))  # plant steps per sample
    dt = p.servo_p["dt"]
    while True:
        s1 = p.s + fine
        runner.advance((s1 - 0.5) * dt)  # (the plant's own steps in the kernel's runs; `advance` stops at the first step past it)
        assert p.s == s1, (p.s, s1)
        log.drain()  # (the drives' load per step, rally/drives.py)
        log.take()
        b = log.b or p.ball_state()  # (the row's)
        w, v = b["world"], b["world_vel"]
        if record and len(log.rows) % 5 == 1:  # (host/record.py's samples: 5 ms)
            j = p.m.joint("ball").qposadr[0]
            traj.append((p.t - t0, p.pose(), runner.host.setpoint.copy(), p.d.qpos[adr].copy(), w.copy(),
                         p.d.qpos[j + 3:j + 7].copy(), b["pos"][:2].copy()))
        st = rally.pending[2] if rally.pending else rally.strike
        if st is not None and st.t_c > p.t:
            planned_until = st.t_c
            if st.t_c - p.t <= EST_LEAD and id(st) not in probe:
                probe[id(st)] = (p.t, w.copy(), v.copy())
        f = log.rows[-1][4]
        if f > 0 and f_prev == 0:  # a plate contact
            kind = getattr(st, "kind", "rally") if st is not None and abs(st.t_c - p.t) < 0.05 else "none"
            events.append(("contact", p.t, w.copy(), kind))
            if kind != "none" and id(st) in probe:  # (the strike's own: its hit is the next wall bounce)
                est = _est_err(st, probe.pop(id(st)), nw, lw)
                probe.clear()
            since_contact, contact_t = True, p.t
            if hits and hits[-1].get("next") is None:
                hits[-1]["next"] = (w[:2] - cam.center[:2]).tolist()
        f_prev = f
        vn = float(nw @ v)
        if vn_prev is not None and vn_prev < 0 < vn and float(nw @ (w - cam.center)) + face < WALL_GAP:
            events.append(("wall", p.t, w.copy(), rally.stats["failed"]))
            if since_contact:
                last = rally.past[-1] if rally.past else rally.strike
                dv = drives.hit(log, sent, p, i_win, len(log.rows), contact_t)
                i_win, sent[:-1] = len(log.rows), []
                log.keep(i_win)
                viol += bool(dv["violated"])
                if dv["violated"] and gate:
                    limit = dv
                hits.append({"t": p.t - t0, "lat": float(lw @ (w - cam.center)), "dz": float(w[2] - aim_z),
                             "sigma_L": None if last is None else last.sigma_L,
                             "kind": getattr(last, "kind", "rally"), "next": None, "drive": dv, "est": est,
                             "plan": None if last is None else {"tf": last.tf, "u": last.u, "theta": last.theta,
                                                                "use": last.use}})
                est = None
            since_contact = False
        vn_prev = vn
        n = len(hits)
        if limit is not None or log.tripped:
            end = "drive limit"
        elif n >= max_hits:
            end = "cap"
        elif p.t - t0 > duration:
            end = "time"
        elif w[2] < top - DROP:
            end = _why(events, rally, planned_until)
        elif since_contact and contact_t is not None and p.t - contact_t > NO_WALL and events[-1][0] == "contact":
            end = "dead" if f > 0 else "wall miss"
        elif f > 0 and contact_t is not None and p.t - contact_t > REST:
            end = "dead"
        if end:
            break
    if tick in runner.on_tick:
        runner.on_tick.remove(tick)
    tail = drives.hit(log, sent, p, i_win, len(log.rows), contact_t if since_contact else None)  # (after the last hit)
    if end == "drive limit" and limit is None:  # (a trip after the last wall bounce: the strike in flight)
        limit = tail
    out = {"hits": len(hits) - int(limit is not None and limit is not tail), "end": end,
           "limit": None if limit is None else limit["violated"], "limit_hit": limit, "limit_tail": limit is tail,
           "violations": viol + int(limit is tail), "tail_drive": tail, "t": p.t - t0, "per_hit": hits,
           "fallback_plans": rally.stats["fallback"], "dribbles": rally.stats["dribbles"], "locked": rally.stats.get("locked", 0),
           "phantom": rally.stats.get("phantom", 0), "unseeded": rally.stats.get("unseeded", 0),
           "plans": rally.stats["plans"], "failed": rally.stats["failed"], "binding": dict(rally.stats["binding"]),
           "ew_hat": rally.ew[0], "bias": None if rally.bias is None else rally.bias.b.tolist(),
           "noise": None if rally.flight.noise is None else [rally.flight.noise.px, rally.flight.noise.d_px],
           **_learners(rally), "wall_hat": rally.wd[0], "wall_obs": list(rally.stats["wall"]),
           "ew_obs": list(rally.stats["ew"]), "kappa": rally.kappa.mean,
           "follow_err_deg": float(np.degrees(log.err)), "load_max": float(max(log.load)) if log.load else None,
           "contacts": sum(e[0] == "contact" for e in events), "walls": sum(e[0] == "wall" for e in events),
           "plan_ms": _ms(rally.stats["plan_s"]), **offtick_metrics(rally, t0)}
    if not record:
        return out, None
    cols = ("t", "pose", "setpoint", "joints", "ball", "quat", "truth")
    return out, {c: np.array([r[i] for r in traj]) for i, c in enumerate(cols)}


def _est_err(st, b, nw, lw) -> dict:
    """The strike's incoming estimate against the truth sampled EST_LEAD s before its t_c, carried there (gravity alone:
    drag and lift over 20 ms are ≤ 5 mm/s) (mm/s, mm; along the wall's normal n, across it l, up z): the velocity in
    and the contact point (horizontal); dt the sample's lead; age the plan's estimate's."""
    t, w, v = b
    dt = float(st.t_c - t)
    dv = np.asarray(st.v_in, float) - (v + [0.0, 0.0, -9810.0 * dt])
    dc = np.asarray(st.C, float)[:2] - (w[:2] + v[:2] * dt)
    return {"vn": float(nw[:2] @ dv[:2]), "vl": float(lw[:2] @ dv[:2]), "vz": float(dv[2]),
            "cn": float(nw[:2] @ dc), "cl": float(lw[:2] @ dc), "dt": dt,
            "cz": float(st.C[2] - (w[2] + v[2] * dt - 4905.0 * dt * dt)),
            "age": float(st.t_c - getattr(st, "t_est", np.nan))}


def _learners(rally: Rally) -> dict:
    """The host's learners at the end: the filter's adaptive prior (NIS lifts, snaps proposed and taken), the mount's
    tilt (deg, its σ, the serves' reads and the checks' rejections), the landing's bias (re-acquired, skipped as
    clamped), the filter's rest state (serves begun at rest, left by the fall or the gate), and anything a learner raised on the tick thread (traced, not raised)."""
    f, b = rally.flight, rally.bias
    cov = f.tilt_cov
    return {"inflated": f.inflated, "deweighted": f.deweighted, "snapped": f.snapped, "proposed": f.proposed, "tilt_deg": np.degrees(f.tilt).tolist(),
            "tilt_sd_deg": None if cov is None else np.degrees(np.sqrt(np.diag(cov))).tolist(),
            "tilt_reads": len(f.tl.reads) + (f.tl.read is not None), "tilt_why": dict(f.tl.why),
            "bias_reacq": None if b is None else b.reacq, "clamped": rally.stats.get("clamped", 0),
            "faults": [list(x) for x in f.faults], "faults_n": f.faults.total,
            "rest": dict(getattr(f, "rest_stats", {}))}  # (host/wallrest.py: serves begun at rest, left by the fall / the gate)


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
