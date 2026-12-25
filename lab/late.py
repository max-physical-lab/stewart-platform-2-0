"""LAB. What a balance loses to late commands: ball tests on the quick ball with the real law, filter, player and judge, the host acting at given times and
the daemon's stream between them (its smoothing, its speed cap, the 50 ms a target is good for, then the brake). One json line a run on -o.
python lab/late.py LATES TESTS SEEDS TRUTHS -o FILE [-j N]
LATES: 0 on time | T80 the host acts every 80 ms | J100 every 5 to 100 ms, drawn | D60 every command arrives 60 ms late | S300 once a second nothing for 300 ms;
   :8-13 from second 8 to 13 of the program (without it: from second 5 on)."""
import argparse, json, math, sys
from collections import deque
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from ballsim import G, params, start, step
from control import balltests
from fast import HZ, M, SUB, B, draw, make_law, truth_of
from host.base.balljudge import judge
from host.session.ballplay import Play, check

TTL = 0.050  # s, POSE_TTL_S
EACH = 0.0088  # s between two of the host's actions on time (REAL: 100 to 115 a second)
OMEGA_D = 2 / 0.0148  # rad/s, the daemon's smoothing: 14.8 ms behind (plate-delay-1225)
WIRE = 2  # ticks from the daemon's setpoint to the drives
TELEM = 16  # ticks between two telemetry frames


class Late:
    def __init__(self, spec, rng):
        what, _, when = spec.partition(":")
        self.kind, self.ms = what[0], float(what[1:] or 0)
        lo, _, hi = when.partition("-")
        self.lo, self.hi = (float(lo), float(hi)) if when else (5.0, math.inf)
        self.rng = rng

    def on(self, p):
        return p is not None and self.lo <= p < self.hi and self.kind != "0"

    def gap(self, p):
        """s until the host acts next, `p` s into the program (None: it has not begun)."""
        if self.on(p):
            if self.kind == "T":
                return self.ms * 1e-3
            if self.kind == "J":
                return float(self.rng.uniform(5.0, self.ms)) * 1e-3
            if self.kind == "S" and (p - self.lo) % 1.0 < EACH:
                return self.ms * 1e-3
        return EACH

    def way(self, p):
        return self.ms * 1e-3 if self.on(p) and self.kind == "D" else 0.0


def clip(v, cap):
    n = math.hypot(v[0], v[1])
    return v if n <= cap else v * (cap / n)


def fly(spec, test, seed, truth):
    ball, way = truth_of(truth, seed)
    lev, latency, noise_px, stamp = draw(seed)
    P, waves = params(ball, way)
    law, new_kf = make_law("main")
    lim = M["limits"]
    law.shape(lim.omega, lim.w_cap)
    law.limits = lim
    est = new_kf()
    prog = balltests.program(test, seed)
    check(prog, law)
    rng = np.random.default_rng([seed, 5])
    late = Late(spec, np.random.default_rng([seed, 11]))
    s = start(0.0, 0.0, seed)
    n_lev = np.array([math.sin(math.radians(lev[1])), -math.sin(math.radians(lev[0]))])
    to_n = (1 + B.k) / G
    dr = ((1 + ball.k) * ball.radius - (1 + B.k) * B.radius) * 1e3 / (1 + ball.k)
    dt, lag = 1 / HZ, M["lag"]
    began, pushed = [None], []
    play = Play(prog, law, lambda t: began.__setitem__(0, t), lambda x, y: None, lambda t, v: pushed.append((t, *v)))
    wire = deque([np.zeros(2)] * WIRE)
    x1 = x2 = np.zeros(2)  # the daemon's two stages: its setpoint is x2
    a_plate, w_plate, a_exp = np.zeros(2), np.zeros(2), np.zeros(2)
    target, got = np.zeros(2), -1.0  # the daemon's target, and when it came in
    posted = deque()  # targets on their way: (s it arrives, target)
    frames, seen, rows, ages = deque(), [], [], []
    next_f, next_act = float(rng.uniform(0, 1 / 120)), 0.0
    t, i, over, end, braked = 0.0, 0, False, balltests.START_S, 0
    while t < end and not over:
        # the daemon's tick
        while posted and posted[0][0] <= t:
            _, target = posted.popleft()
            got = t
        fresh = t - got <= TTL
        cap = lim.rate_at(math.hypot(*x2), dt) * dt
        if fresh:
            x1 = x1 + OMEGA_D * dt * (target - x1)
            new = x2 + clip(OMEGA_D * dt * (x1 - x2), cap)
            if math.hypot(*(OMEGA_D * dt * (x1 - x2))) > cap:
                x1 = new + clip(x1 - new, cap / (OMEGA_D * dt))  # (held to the speed: no wind-up)
        else:
            braked += 1
            new = x2 + math.exp(-OMEGA_D * dt) * clip(OMEGA_D * dt * (x1 - x2), cap)
            x1 = new + math.exp(-OMEGA_D * dt) * (x1 - x2)
        x2 = new
        wire.append(x2.copy())
        # the drives, the plate and the ball over the tick
        u = wire.popleft()
        a_new = a_plate + (u - a_plate) * (1 - math.exp(-dt / lag))
        w_new = (a_new - a_plate) / dt
        nn = -dr * (w_new - w_plate) / dt * to_n
        a_mid = (a_new + a_plate) / 2
        a_plate, w_plate = a_new, w_new
        n = a_mid * to_n + n_lev
        step(s, P, waves, n[0], n[1], nn[0], nn[1], dt / SUB, SUB)
        t = (i + 1) * dt
        i += 1
        while t >= next_f:
            frames.append((t, t + latency, s[:2] + rng.normal(0, noise_px / M["px_mm"], 2)))
            next_f += 1 / 120
        # the host hears every setpoint of the daemon's; it reads frames and answers when it acts
        est.predict(t, a_exp)
        a_exp = a_exp + (x2 - a_exp) * (1 - math.exp(-dt / lag))
        p = None if began[0] is None else t - began[0]
        if t >= next_act:
            next_act = max(next_act, t - dt) + late.gap(p)
            while frames and frames[0][1] <= t:
                f = frames.popleft()
                seen.append((f[0], *f[2]))
                est.correct(min(f[0] + stamp, t), f[2])
            if est.x is not None and t - est.seen > 0.5:
                est.restart()
            st = est.state()
            play.tick(t, st)
            if began[0] is not None and end == balltests.START_S:
                end = began[0] + prog.secs
            law(t, st)
            posted.append((t + late.way(p), law.a.copy()))
        r = math.hypot(s[0], s[1])
        over = r > 125.0
        if p is not None and i % TELEM == 0:
            ages.append(round(1e3 * (t - got), 1))
        if i % 4 == 0:
            rows.append((t, s[0], s[1], *x2))
    rows = np.array(rows)
    t0 = began[0]
    base = 0.0 if t0 is None else t0
    from host.base.tracking import RAIL_MM
    q = np.flatnonzero((np.hypot(rows[:, 1], rows[:, 2]) >= RAIL_MM) & (rows[:, 0] >= base))
    sn = [(a - base, x, y) for a, x, y in seen]
    if over:
        sn += [(t - base + 0.01 * j, s[0], s[1]) for j in range(1, 6)]
    secs = prog.secs if t0 is not None else balltests.START_S
    tilt = np.degrees(np.arcsin(np.clip(np.hypot(rows[:, 3], rows[:, 4]) * to_n, 0, 1)))
    played = rows[:, 0] >= base
    plate = np.column_stack([rows[played, 0] - base, tilt[played], 0 * tilt[played]])
    v = judge(prog, sn, secs, started=t0 is not None, pushed=[(a - base, x, y) for a, x, y in pushed], plate=plate, cap_deg=M["cone"])
    return {"late": spec, "test": test, "seed": seed, "truth": truth, "ok": v["ok"], "void": v["void"], "fail": v.get("fail"), "began": t0 is not None,
            "secs": prog.secs, "rail_s": round(float(rows[q[0], 0] - base), 3) if len(q) else None, "contacts": (v.get("rail") or {}).get("contacts"),
            "over": bool(over), "braked": round(braked * dt, 2), "ages": ages}


def job(a):
    return fly(*a)


def main():
    ap = argparse.ArgumentParser()
    for x in ("lates", "tests", "seeds", "truths"):
        ap.add_argument(x)
    ap.add_argument("-j", type=int, default=4); ap.add_argument("-o", required=True)
    a = ap.parse_args()
    lo, _, hi = a.seeds.partition("-")
    jobs = [(l, t, s, tr) for s in range(int(lo), int(hi or lo) + 1) for l in a.lates.split(",") for tr in a.truths.split(",") for t in a.tests.split(",")]
    from multiprocessing import get_context
    tally = {}
    with get_context("spawn").Pool(a.j) as ex, open(a.o, "w") as out:
        for v in ex.imap_unordered(job, jobs, chunksize=2):
            out.write(json.dumps(v, default=float) + "\n"); out.flush()
            c = tally.setdefault((v["late"], v["truth"], v["test"]), [0, 0, 0, 0])
            c[0] += 1; c[1] += bool(v["ok"]); c[2] += v["void"] is not None; c[3] += v["rail_s"] is not None
    for k, c in sorted(tally.items()):
        print(*k, f"runs {c[0]} passed {c[1]} void {c[2]} rail {c[3]}", flush=True)


if __name__ == "__main__":
    main()
