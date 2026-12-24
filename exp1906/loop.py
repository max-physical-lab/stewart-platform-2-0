"""The balance closed over the daemon's budget: the host's law and filter as REAL runs them, the daemon's stream path (exp1906/daemon.py), a tennis ball
that sticks until the plate leans `breakaway` deg, and the plate's rail. The served rig is read (web/assets/rig.json).

    uv run python -m exp1906.loop CASES ARMS BREAKAWAYS SEEDS [-j N]        SEEDS: from:to, one line per case, arm and breakaway

CASES, 32 s each: held (a target in reach every 4 s), random (one every 0.25–3 s), disturb (REAL's `--disturb`: a point, back to the middle 1.2 s
later), flick (4 s: the ball starts at 150–450 mm/s). Per line, first: the trials in which the ball came to the rail after it was inside
(host/base/tracking.py rail_score); then contacts, seconds there, the greatest distance p50/p90, and for held the step score."""

import argparse
import math
from collections import deque
from multiprocessing import Pool

import numpy as np

from control.balancer import Balancer, ControlSpec
from control.estimator import BallKF, KFSpec, ball_accel
from core.rig import rig_of
from exp1906.daemon import CAP, HOME, PIVOT, Daemon
from host.base.tracking import rail_score, rail_totals, step_score
from host.client.trials import disturbance
from host.rules.dynamics import model_for
from host.safety.accel import A_PLAN
from host.session.host import Host
from hw.ball import BALLS
from kin.tilt import TiltCone

DT = 1 / 800
CONE_DEG = 19.511  # the ball's certified cone; the region's cap is this and the level's lean
LEVEL = np.array([0, 0, 0, 0.757, -1.510, 0.0])  # deg: the pose at which the plate is level, of REAL's size
RAIL = 124.0  # mm: the ball's centre against the rail
CAMERA, SEEN, PASS, DELIVERED, DRIVES = 8.05e-3, 24.5e-3, 1 / 160, 0.5e-3, 6.9e-3  # s
NOISE = 0.5  # mm
LAG = 5.41e-3  # s: the tennis ball's in web/assets/ball_lag.json, 12-24 (host/machine/balllag.py)


def targets(case: str, rng, secs: float) -> list:
    if case == "flick":
        return []
    if case == "disturb":
        return [e for i in range(6) for e in ((3.82 + 5.71 * i, disturbance(i)), (5.026 + 5.71 * i, (0.0, 0.0)))]
    out, t = [], 3.0
    while t < secs - (4 if case == "held" else 0):
        r, a = 105 * math.sqrt(rng.uniform()), rng.uniform(0, 2 * math.pi)
        out.append((t, (r * math.cos(a), r * math.sin(a))))
        t += 4.0 if case == "held" else rng.uniform(0.25, 3)
    return out


def trial(job: tuple) -> dict:
    case, arm, breakaway, seed = job
    rng, secs = np.random.default_rng([seed, 7]), 4.0 if case == "flick" else 32.0
    ball, rig = BALLS["tennis"], rig_of()
    k, lag, base = ball.k, LAG, TiltCone(HOME, PIVOT, CAP).place(HOME + LEVEL)
    cone = TiltCone(HOME, PIVOT, CAP)
    law = Balancer(k, PIVOT, CONE_DEG, ControlSpec(), lag=lag)
    law.bound(Host(rig).ik, base, A_PLAN, model_for(rig).crank_speed_max)
    a = rng.uniform(0, 2 * math.pi)
    p = np.array([math.cos(a), math.sin(a)]) * rng.uniform(0, 100)
    v = np.zeros(2)
    if case == "flick":
        b = a + rng.uniform(-1, 1)
        p, v = 0.6 * p, rng.uniform(150, 450) * np.array([math.cos(b), math.sin(b)])
    told = targets(case, rng, secs)
    noise = np.random.default_rng(seed)
    kf, d = BallKF(k, KFSpec()), Daemon(arm, base)
    stick, stuck = 9806.65 * math.sin(math.radians(breakaway)) / (1 + k), not v.any()
    target, sp, expected = base.copy(), base.copy(), base.copy()
    plate, sent, frames = deque([(0.0, base.copy())]), deque(), deque()
    shot, due, last, j, top, rows = noise.uniform(0, CAMERA), noise.uniform(0, PASS), None, 0, 0.0, []
    for i in range(int(secs / DT)):
        t = i * DT
        if t >= due:
            if j < len(told) and told[j][0] <= t:
                law.set_target(told[j][1])
                j += 1
            while frames and frames[0][0] <= t:
                _, at, xy = frames.popleft()
                if at > kf.t:
                    kf.predict(at, ball_accel(sp - LEVEL, k))
                kf.correct(at, xy)
            kf.predict(max(t, kf.t), ball_accel(expected - LEVEL, k))
            if last is not None:
                expected = expected + (sp - expected) * (1 - math.exp(-(t - last) / lag))
            last = t
            if kf.x is not None and t - kf.seen > 0.5:
                kf = BallKF(k, KFSpec())
            sent.append((t + DELIVERED, cone.place(base + law(t, kf.state()))))
            due += PASS
        while sent and sent[0][0] <= t:
            target = sent.popleft()[1]
        sp = d.step(target, DT)
        top = max(top, d.reading)
        plate.append((t, sp))
        while len(plate) > 2 and plate[1][0] <= t - DRIVES:
            plate.popleft()
        acc, speed = ball_accel(plate[0][1] - LEVEL, k), math.hypot(*v)
        if stuck and math.hypot(*acc) > stick:
            stuck = False
        if not stuck:
            v2 = v + acc * DT
            if stick > 0 and speed < 3.0 and math.hypot(*acc) < stick and float(v2 @ v) <= speed * speed:
                stuck, v2 = True, np.zeros(2)
            v = v2
            p = p + v * DT
        r = math.hypot(*p)
        if r > RAIL:
            n = p / r
            p, v = n * RAIL, v - max(float(v @ n), 0.0) * n
        if t >= shot:
            frames.append((t + SEEN, t, p + noise.normal(0, NOISE, 2)))
            shot += CAMERA
        if i % 8 == 0:
            rows.append((t, *p))
    d.close()
    R = np.array(rows)
    score = step_score(R[:, 0], R[:, 1:], [(t, *xy) for t, xy in told]) if case == "held" else None
    return {
        "rail": rail_score(R[:, 0], R[:, 1:]),
        "far": float(np.hypot(*R[R[:, 0] > (0 if case == "flick" else 2.5), 1:].T).max()),
        "reading": top,
        "each": score["each"] if score else [],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    for name in ("cases", "arms", "breakaways", "seeds"):
        ap.add_argument(name)
    ap.add_argument("-j", type=int, default=1)
    o = ap.parse_args()
    lo, hi = map(int, o.seeds.split(":"))
    keys = [(c, a, float(b)) for c in o.cases.split(",") for b in o.breakaways.split(",") for a in o.arms.split(",")]
    with Pool(o.j) as pool:
        got = pool.map(trial, [(*k, s) for k in keys for s in range(lo, hi)], chunksize=2)
    n = hi - lo
    for i, key in enumerate(keys):
        q = got[i * n : (i + 1) * n]
        rail, far, each = rail_totals([x["rail"] for x in q]), [x["far"] for x in q], [e for x in q for e in x["each"]]
        line = f"{key[0]:8}{key[1]:7}{key[2]:5.2f} deg  at the rail {rail['runs']:3}/{n}  contacts {rail['contacts']:4}  {rail['secs']:6.1f} s  far {np.percentile(far, 50):4.0f}/{np.percentile(far, 90):4.0f} mm  reading {max(x['reading'] for x in q):5.0f}"
        if each:
            s = np.array([np.nan if e["settle_s"] is None else e["settle_s"] for e in each], float)
            over = [e["overshoot_mm"] for e in each]
            line += f"  settled {np.isfinite(s).sum()}/{len(s)} in {np.nanmedian(s):.2f} s, overshoot p50/p90 {np.percentile(over, 50):.1f}/{np.percentile(over, 90):.1f} mm"
        print(line, flush=True)


if __name__ == "__main__":
    main()
