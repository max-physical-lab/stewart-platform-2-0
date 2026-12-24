"""Reviewer's paired runs on the light loop: old bias (1e9) against bounded, everything drawn from the seed."""
import json, math, sys, time
from dataclasses import replace
from pathlib import Path
import numpy as np
import pb, lite
from host.client.trials import disturbance
from hw.ballsample import resolve
from hw.camera import CameraSpec
from evals.randomballs import draw

def run(job):
    seed, rng = job["seed"], np.random.default_rng([job["seed"], 77])
    level, cam = draw(seed)
    fps = job.get("fps", [60., cam.fps][int(rng.integers(2))]); cam = replace(cam, fps=fps)
    j = dict(seed=seed, late=job.get("late", [0., .04][int(rng.integers(2))]), kf=job["kf"], ball=job.get("host", "tennis"), truth=job.get("truth", "tennis" if seed % 2 else f"rand:{seed}"), level=job.get("level", level), cam=vars(cam))
    trial, law, p, truth = pb.setup(j)
    q = p.frames; mask = []; jit = job.get("jitter", 0.03 * float(rng.uniform()) * (rng.uniform() < .5)); r2 = np.random.default_rng([seed, 5])
    def frames():
        n0 = len(p.queue); out = q()
        for f in p.queue:
            if jit and not getattr(f, "_j", 0): object.__setattr__(f, "ready", f.ready + r2.uniform(0, jit)); object.__setattr__(f, "_j", 1)
        return [f for f in out if not any(a <= f.t < b for a, b in mask)]
    p.frames = frames
    n, every = job.get("n", 4), job.get("every", 3.)
    p.place_ball((0, 0)); trial.advance(1.); T = p.t; pts = [disturbance(3 * seed + i) for i in range(n)] if "pts" not in job else job["pts"]; n = len(pts)
    for i, x in enumerate(pts): trial.runner.at(T + i * every, lambda _, x=x: law.set_target(x))
    pushes = job.get("push"); L = n * every
    if pushes is not None:
        for i in range(n): pb.push(trial, p, T + (i + float(rng.uniform(0, .5))) * every, float(rng.uniform(0, 360)), float(rng.uniform(*pushes)))
    if job.get("gap"):
        a = T + float(rng.uniform(.1, .7)) * L; mask.append((a, a + job["gap"]))
    if job.get("swap"):
        a = T + (int(n / 2) + .1) * every
        def off(_): p.placed = False
        def on(_): p.ball = resolve(f"rand:{seed + 5000}"); p.place_ball(np.asarray(law.r) + rng.uniform(-30, 30, 2))
        trial.runner.at(a, off); trial.runner.at(a + job["swap"], on)
    if job.get("dent"):  # a pit of the plate, `slope` deep at most at `w` mm from its centre, which lies 15 mm off the last target
        sl, w = job["dent"]; c = np.asarray(pts[-1]) * (1 - 15 / max(np.hypot(*pts[-1]), 1.))
        def pit(_):
            d = p.x - c; r = np.hypot(*d); m = p.ball.mass * 1e-3
            f = -m * 9810 * sl * d / w * math.exp(.5 - .5 * (r / w) ** 2); trial.force[:] = [*f, 0.]
        trial.runner.on_tick.insert(0, pit)
    log = trial.advance(L); t = log["t"] - T; ends, sett, mid = [], [], []
    for i, x in enumerate(pts):
        z = (t >= i * every) & (t < (i + 1) * every); d = np.hypot(*(log["pos"][z] - np.asarray(x)).T); tt = t[z] - i * every
        ends.append(float(np.median(d[tt > every - .5]))); bad = np.flatnonzero(d > 10); sett.append(float(tt[bad[-1]]) if len(bad) and bad[-1] < len(d) - 1 else 0. if not len(bad) else None)
    r = np.hypot(*log["pos"].T); b = np.hypot(*log["bias"].T); tilt = np.hypot(*np.diff(log["cmd"][:, 3:5], axis=0).T)
    return dict({k: v for k, v in job.items() if k != "pts"}, truthspec=j["truth"], rail=bool((r >= 120).any()), lost=bool(p.fell), far=float(r.max()), ends=ends, settles=sett, bias=float(np.nanmax(b)), atbound=float(np.nanmean(b > 599.)), endbias=float(np.nanmedian(b[t > L - .5])), tilt=float(tilt.sum()), endtilt=float(np.hypot(*(log["cmd"][-100:, 3:5] - log["cmd"][0, 3:5]).mean(0))))

def main(jobs, out, j=4):
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    t0 = time.time()
    with ProcessPoolExecutor(j, mp_context=get_context("spawn")) as ex: rows = list(ex.map(run, jobs, chunksize=4))
    Path(out).write_text(json.dumps(rows)); print(len(rows), "runs", round(time.time() - t0), "s")

OLD, NEW = {"bias_max": 1e9}, {}
def table(rows):
    for s in dict.fromkeys(r["set"] for r in rows):
        P = {v: sorted((r for r in rows if r["set"] == s and r["v"] == v), key=lambda r: r["seed"]) for v in ("old", "new")}
        for v, R in P.items():
            e = np.concatenate([r["ends"] for r in R]); q = [x for r in R for x in r["settles"]]; ok = [x for x in q if x is not None]
            print(f"{s:16s} {v} n {len(R):3d} rail {sum(r['rail'] for r in R):3d} lost {sum(r['lost'] for r in R):3d} | end p50 {np.median(e):5.2f} p90 {np.percentile(e,90):5.2f} max {e.max():6.1f} >10mm {(e>10).sum():3d}/{len(e)} | in10 p50 {np.median(ok):.2f} p90 {np.percentile(ok,90):.2f} never {len(q)-len(ok):3d} | bias max p50 {np.median([r['bias'] for r in R]):5.0f} atbound {np.mean([r['atbound'] for r in R]):.3f} | tilt path {np.mean([r['tilt'] for r in R]):.0f}")
        a, b = P["old"], P["new"]
        if [r["seed"] for r in a] == [r["seed"] for r in b]:
            d = np.array([np.mean(y["ends"]) - np.mean(x["ends"]) for x, y in zip(a, b)]); rg = np.random.default_rng(0); m = [d[rg.integers(len(d), size=len(d))].mean() for _ in range(2000)]
            print(f"{'':16s} new-old: end mean {d.mean():+.2f} mm [{np.percentile(m,2.5):+.2f}, {np.percentile(m,97.5):+.2f}]; rail gone {sum(x['rail'] and not y['rail'] for x,y in zip(a,b))} new {sum(y['rail'] and not x['rail'] for x,y in zip(a,b))}; identical {sum(x['ends']==y['ends'] for x,y in zip(a,b))}")

def pair(name, seeds, **k): return [dict(k, set=name, seed=s, v=v, kf=kf) for s in seeds for v, kf in (("old", OLD), ("new", NEW))]
if __name__ == "__main__":
    which, out = sys.argv[1:3]
    sets = {
      "main": lambda: pair("plain", range(0, 120)) + pair("pushed", range(120, 240), push=(50, 300)),
      "frames": lambda: pair("gap", range(300, 340), gap=.45) + pair("gap+push", range(340, 380), gap=.45, push=(100, 300)) + pair("jitter60", range(380, 410), jitter=.06, fps=60., push=(50, 250)) + pair("swap.3", range(410, 440), swap=.3) + pair("swap.8", range(440, 470), swap=.8),
    }
    main(sets[which](), out); table(json.loads(Path(out).read_text()))
