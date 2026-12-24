"""What goes to the plate at every tick of a run of mode F, and whether it keeps to the law's bounds and the crank's.
told.py OUT.jsonl [--seeds N] [--cases plain,...] TEST...   a json line a run; `CASES` says what interrupts it."""
import argparse, json, math, sys, traceback
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from control.balancer import Balancer
from control.balltests import program
from evals import scenarios
from evals.balltests import draw, verdict
from host.base.balljudge import said
from host.safety.accel import A_PLAN, guard_readings
from host.session.brake import stop_mode
from host.session.simtrial import lag
from hw.ballsample import resolve
from plant.ballbody import pivot


class Told(Balancer):
    """The law, each tick kept: (t, ax, ay, x1x, x1y, ux, uy, the ball seen, the bound on the rate it took, dt)."""
    def bound(self, ik, base, budget, v_max):
        super().bound(ik, base, budget, v_max)
        self.v_max, self.rows, self.u = v_max, [], np.zeros(2)
    def _want(self, t, est):
        self.u = super()._want(t, est)
        return self.u
    def _rest(self, est):
        self.u = super()._rest(est)
        return self.u
    def __call__(self, t, est):
        dt = 0.0 if self.t is None else t - self.t
        rate = self.rate_at(math.hypot(*self.a), min(dt, 1 / self.omega))
        out = super().__call__(t, est)
        self.rows.append((t, *self.a, *self.x1, *self.u, float(est["ok"]), rate, dt))
        return out


def at_each(path):
    """(name, s) of every start, handling and end of a path."""
    ev = [("start", 0.0), ("grown", path.ramp), ("shrinks", path.duration - path.ramp), ("end", path.duration)]
    return ev + [("change", c.at) for c in path.changes] + [("kick", k.at) for k in path.kicks]

# each: f(trial, plant, played, rng) called as the program starts: what is to happen, by the plant's clock
def _at(tr, p, s, fn): tr.runner.at(p.t + s, fn)
def far(tr, xy=None):
    law = tr.policy
    def f(q):
        r = law.goal(q.t); n = math.hypot(*r)
        q.place_ball(tuple(-r / n * 100) if n > 1 else (100, 0))
    return f
def moment(rng, path):
    """a moment on the path, one in two within 0.6 s of a handling"""
    ev = [s for _, s in at_each(path)]
    s = rng.uniform(0, path.duration) if rng.random() < .5 else rng.choice(ev) + rng.uniform(-.6, .6)
    return float(min(max(s, 0.02), path.duration - .02))
def c_plain(tr, p, pl, rng, path): return []
def c_end(tr, p, pl, rng, path):
    s = moment(rng, path); _at(tr, p, s, lambda q: tr.mode.end()); return [("END", s)]
def c_target(tr, p, pl, rng, path):
    s = moment(rng, path); xy = rng.uniform(-70, 70, 2)
    _at(tr, p, s, lambda q: tr.policy.set_target(xy)); return [("TARGET", s)]
def c_stop(tr, p, pl, rng, path):
    s = moment(rng, path)
    def f(q):
        tr.host.mode = stop_mode(tr.host, "idle"); pl.stopped = q.t
    _at(tr, p, s, f); return [("STOP", s)]
def c_lost(tr, p, pl, rng, path):
    s = moment(rng, path); gone = rng.choice([.2, .7, 2.0])
    _at(tr, p, s, lambda q: q.park_ball()); _at(tr, p, s + gone, far(tr)); return [("TAKEN", s), ("BACK", s + gone)]
def c_far(tr, p, pl, rng, path):
    s = moment(rng, path); _at(tr, p, s, far(tr)); return [("MOVED", s)]
def c_taken(tr, p, pl, rng, path):
    s = moment(rng, path); _at(tr, p, s, lambda q: q.park_ball()); return [("TAKEN", s)]
def c_late(tr, p, pl, rng, path):
    ev = []
    for _, at in at_each(path):
        for s in (at - .001, at + rng.uniform(-.4, .4)):
            if 0 < s < path.duration:
                by = float(rng.choice([.003, .01, .03, .08]))
                def f(q, by=by): tr.runner.next += by
                _at(tr, p, s, f); ev.append((f"LATE{by*1e3:g}ms", s))
    return ev
CASES = {k[2:]: v for k, v in list(globals().items()) if k.startswith("c_")}
_Base = scenarios._Played

def one(job):
    try: return _one(job)
    except Exception: return {"job": job, "error": traceback.format_exc()[-900:]}

def _one(job):
    test, case, seed = job
    rng = np.random.default_rng([seed, 77, list(CASES).index(case), int(test[1:])])
    prog, kept = program(test, seed), {}
    class Played(_Base):
        stopped = fell = None
        def __init__(self, trial, p, c):
            super().__init__(trial, p, c); kept.update(trial=trial, played=self)
        def start(self, t):
            super().start(t)
            kept["events"] = CASES[case](self.trial, self.p, self, rng, prog.path)
        def __call__(self):
            if self.stopped is not None: return self.p.t >= self.stopped + 1.0
            if self.p.s % 100 == 0 and case in ("plain", "late", "target", "far") and self.p.ball_state()["pos"][2] < -30:
                self.fell = self.fell or self.p.t
            if self.fell and self.p.t >= self.fell + 1.5: return True
            return super().__call__()
    scenarios._Played = Played
    level, camera = draw(seed)
    _, log = scenarios.run({"kind": "test", "program": prog, "level": level}, "tennis", camera=camera, seed=seed, truth=resolve("tennis"),
        policy=lambda n, plant, c, cone: Told(n.k, pivot(plant), cone, c, lag=lag("tennis")))
    law, tr = kept["trial"].policy, kept["trial"]
    r = np.array(law.rows); t, a, x1, u, ok, rate, dt = r[:, 0], r[:, 1:3], r[:, 3:5], r[:, 5:7], r[:, 7], r[:, 8], r[:, 9]
    t0 = log["began"] + log["t0"]
    on = np.flatnonzero(dt > 0)
    w = np.zeros_like(a); w[1:] = np.diff(a, axis=0) / np.maximum(dt[1:, None], 1e-9); w[dt <= 0] = 0
    speed = np.hypot(*w.T)
    acc = np.zeros(len(a)); acc[1:] = np.hypot(*np.diff(w, axis=0).T) / np.maximum((dt[1:] + dt[:-1]) / 2, 1e-9)
    regular = np.r_[False, (dt[1:] < 2e-3) & (dt[:-1] < 2e-3)]
    r0 = float(law.limits.rate[0]); om = law.omega
    v, g = guard_readings(log["crank_t"], log["crank_q"])
    ct = log["crank_t"] + log["t0"] - t0; gm, vm = g.max(1), v.max(1)
    tau = t - t0
    playing = (tau >= 0) & (tau <= prog.secs)
    out = {"job": job, "cap": law.a_cap, "r0": r0, "r_edge": law.w_cap, "omega": om, "v_max": law.v_max, "A_PLAN": A_PLAN,
        "tilt": float((np.hypot(*a.T) / law.a_cap).max()), "rate": float((speed / rate).max()),
        "acc_regular": float((acc[regular] / (2 * om * r0)).max()), "acc_all": float((acc / (4 * om * r0)).max()),
        "u_step": float(np.hypot(*np.diff(u, axis=0).T)[1:].max()),
        "sat_s": float(dt[playing & (speed > .99 * rate)].sum()),
        "crank_v": float(vm.max()), "crank_a": float(gm.max()), "crank_a_at": float(ct[2:][gm.argmax()]), "crank_over": int((gm > A_PLAN * (1 + 1e-9)).sum()),
        "ticks": len(t), "unreachable": bool(tr.host.unreachable), "pushed": [(x - log["t0"] - log["began"] + log["t0"]) if False else float(x - log["began"]) for x, *_ in log["pushed"]],
        "kicks": [k.at for k in prog.path.kicks]}
    ev = [*at_each(prog.path), *kept.get("events", [])]
    out["near"] = []
    for name, s in sorted(ev, key=lambda e: e[1]):
        n = (tau >= s - .03) & (tau <= s + .12); m = (ct[2:] >= s - .03) & (ct[2:] <= s + .12)
        if n.any() and m.any():
            i = np.flatnonzero(n)
            out["near"].append((name, round(s, 3), round(float(np.hypot(*np.diff(u[i], axis=0).T).max()), 1), round(float((speed[i] / rate[i]).max()), 3),
                round(float((acc[i] / (2 * om * r0)).max()), 3), round(float(gm[m].max()))))
    last = log["pos"][-1]
    out["final"] = {"r": float(np.hypot(*last)), "v": float(np.hypot(*log["vel"][-1])), "gap": float(log["gap"][-1]), "level": None if log["level"] is None else log["level"] - log["began"],
        "lean": float(np.hypot(*(log["cmd"][-1, 3:5] - log["cmd"][0, 3:5]))), "level_deg": float(math.hypot(*level)),
        "plate_deg": float(np.hypot(*(log["pose"][-1, 3:5] ))), "rests": law.rests({"bias": tr.mode.lean})}
    tl = log["t"] - log["began"]; far_ = np.hypot(*log["pos"].T)
    out["ball_max_r"] = float(far_[(tl >= 0) & (tl <= prog.secs)].max())
    if case == "plain":
        vd = verdict(prog, log); out["ok"], out["void"], out["said"], out["path"] = vd["ok"], vd["void"], said(vd), vd.get("path")
    return out

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("tests", nargs="+"); ap.add_argument("--seeds", type=int, default=3); ap.add_argument("--cases", default="plain")
    A = ap.parse_args(); jobs = [(t, c, s) for t in A.tests for c in A.cases.split(",") for s in range(A.seeds)]
    with ProcessPoolExecutor(int(__import__("os").environ.get("N", 4))) as ex, open(A.out, "a") as f:
        for o in ex.map(one, jobs): print(json.dumps(o, default=float), file=f, flush=True)
