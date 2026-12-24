"""What ends a level of mode F: its runs again, one thing changed at a time. python limiter.py TEST... [--seeds N] [--only NAME,NAME]; a line a variant."""
import argparse, dataclasses, json, statistics as st
from concurrent.futures import ProcessPoolExecutor
from evals.balltests import draw, verdict
from evals.scenarios import run
from control.balancer import Balancer, ControlSpec
from control.balltests import program
from host.base.balljudge import said
from host.safety.accel import guard_readings
from host.session.simtrial import lag
from hw.ballsample import resolve
from hw.camera import CameraSpec
from plant.ballbody import pivot


class Quicker(Balancer):
    """The law with its tilt rate raised and nothing else: its shaper's ω, its gains and its cone are the same."""

    by = 1.0

    def bound(self, ik, base, budget, v_max):
        super().bound(ik, base, budget, v_max)
        self.limits = dataclasses.replace(self.limits, rate=self.limits.rate * self.by)
        self.w_cap *= self.by


class Q15(Quicker):
    by = 1.5


class Q20(Quicker):
    by = 2.0


VARIANTS = {
    "as it is": {},
    "tilt rate x1.5": {"law": Q15},
    "tilt rate x2": {"law": Q20},
    "share 0.08": {"ctl": {"share": 0.08}},
    "share 0.16": {"ctl": {"share": 0.16}},
    "no rolling resistance": {"truth": "tennis:roll=0,roll_s=0"},
    "camera at once and exact": {"camera": CameraSpec(latency=0.002, noise_px=0.0)},
    "plate level": {"level": [0.0, 0.0]},
}


def one(job):
    test, name, seed = job
    how = VARIANTS[name]
    level, camera = draw(seed)
    p = program(test, seed)
    spec = dataclasses.replace(ControlSpec(), **how.get("ctl", {}))
    law = how.get("law")
    policy = law and (lambda n, plant, c, cone: law(n.k, pivot(plant), cone, c, lag=lag("tennis")))
    _, log = run(
        {"kind": "test", "program": p, "level": how.get("level", level)}, "tennis", camera=how.get("camera", camera),
        control=spec, seed=seed, truth=resolve(how.get("truth", "tennis")), policy=policy,
    )
    v = verdict(p, log)
    on = (log["crank_t"] >= log["began"]) & (log["crank_t"] <= log["began"] + p.secs)
    speed, push = guard_readings(log["crank_t"][on], log["crank_q"][on])
    v["crank"] = {"deg_s": round(float(speed.max()), 1), "deg_s2": round(float(push.max()))}
    return job, {k: v.get(k) for k in ("ok", "void", "path", "fail", "crank")} | {"said": said(v)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("tests", nargs="+"); ap.add_argument("--seeds", type=int, default=3); ap.add_argument("--only", default="")
    a = ap.parse_args()
    names = a.only.split(",") if a.only else list(VARIANTS)
    jobs = [(t, n, s) for t in a.tests for n in names for s in range(a.seeds)]
    got = {}
    with ProcessPoolExecutor(4) as ex:
        for job, v in ex.map(one, jobs):
            got[job] = v
            print(json.dumps({"job": job, **v}), flush=True)
    for t in a.tests:
        for n in names:
            of = [got[t, n, s] for s in range(a.seeds)]
            rms = [v["path"]["rms_mm"] for v in of]; far = [v["path"]["max_mm"] for v in of]
            print(f"{t} {n:26s} passed {sum(v['ok'] for v in of)}/{len(of)}  rms {st.median(rms):6.1f}  largest {max(far):6.1f}  lag {[v['path']['lag_ms'] for v in of]}  crank {max(v['crank']['deg_s'] for v in of)} deg/s {max(v['crank']['deg_s2'] for v in of)} deg/s2")
            for v in of:
                if not v["ok"]: print("     ", v["said"][:260])
