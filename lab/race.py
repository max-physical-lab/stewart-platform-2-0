"""How fast and how exactly a law's ball reaches each target, and how near it keeps to a path, on the quick simulator.
    python lab/race.py 'LAW;LAW' TESTS SEEDS TRUTHS -j N -o FILE      one line a run, a table at the end
    python lab/race.py --show FILE...                                  the table of runs there are"""
import argparse, json, math, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np

NEAR = 10.0


def full(law, test, seed, truth):
    """The run on the repo's full simulator, as `fly` gives it on the quick one."""
    from control import balltests
    from evals.balltests import draw, verdict
    from evals.scenarios import run
    from hw.ballsample import of_run, resolve
    from plant.ballbody import pivot
    import protos
    from host.session.simtrial import lag
    level, camera = draw(seed)
    p = balltests.program(test, seed)

    def policy(nominal, plant, control, cone):
        if law == "main":
            from control.balancer import Balancer
            return Balancer(nominal.k, pivot(plant), cone, control, lag=lag("tennis", None, None))
        return protos.make(law, nominal.k, dict(c=pivot(plant), cone=cone, lag=lag("tennis", None, None)))[0]

    m, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=camera, seed=seed, truth=resolve(of_run(truth, seed)), policy=policy)
    v = verdict(p, log)
    v["crank"] = {k: round(float(m[k]), 1) for k in ("crank_v_peak", "crank_a_peak", "crank_a_over")}
    base = log["began"]
    return v, np.column_stack([log["t"], log["pos"][:, :2]]), base


def job(a):
    from control import balltests
    law, test, seed, truth, whole, delay = a
    if whole:
        v, rows, base = full(law, test, seed, truth)
    else:
        from fast import fly
        v, rows, base = fly(law, test, seed, truth, delay=delay, keep=True)
    t = rows[:, 0] - base
    out = dict(crank=v.get("crank"), fail=str(v.get("fail"))[:200], law=law, test=test, seed=seed, truth=truth, ok=bool(v["ok"]), void=v["void"], rail=int(v.get("rail", {}).get("contacts") or 0), far=round(float(np.hypot(rows[:, 1], rows[:, 2])[t >= 0].max(initial=0)), 1))
    prog = balltests.program(test, seed)
    if prog.targets and not prog.pushes and base:
        each = []
        for (t0, x, y), t1 in zip(prog.targets, [q[0] for q in prog.targets[1:]] + [prog.secs]):
            w = (t >= t0) & (t < t1)
            if t[-1] < t1 - 0.05 or w.sum() < 5:
                break
            q, r = t[w] - t0, np.hypot(rows[w, 1] - x, rows[w, 2] - y)
            inside = r <= NEAR
            went = np.array([x, y]) - rows[w, 1:3][0]
            n = math.hypot(*went)
            past = float(((rows[w, 1:3] - (x, y)) @ (went / n)).max()) if n > NEAR else None
            last = np.flatnonzero(~inside)
            each.append(dict(d=round(n, 1), first=round(float(q[np.argmax(inside)]), 3) if inside.any() else None,
                             kept=None if not inside[-1] else round(float(q[last[-1] + 1]) if len(last) else 0.0, 3),
                             near=round(float(r.min()), 1), end=round(float(r[-1]), 1), past=None if past is None else round(past, 1)))
        out["each"] = each
    if v.get("path"):
        out["path"] = {k: v["path"].get(k) for k in ("rms_mm", "max_mm")}
    return out


def pct(x, p):
    return float(np.percentile(x, p)) if len(x) else math.nan


def show(res):
    by = defaultdict(list)
    for v in res:
        by[v["test"], v["truth"], v["law"]].append(v)
    print(f"{'level ball':12} {'pass':>7} {'rail':>5} | {'reach%':>6} {'kept%':>6} {'first50':>7} {'kept50':>6} {'kept90':>6} {'end50':>5} {'end90':>5} {'past90':>6} | {'rms50':>5} {'rmsmax':>6}")
    for (test, truth, law), vs in sorted(by.items(), key=lambda kv: (kv[0][0][0], int(kv[0][0][1:]), kv[0][1])):
        e = [x for v in vs for x in v.get("each", []) if x["d"] > NEAR]
        f = [x["first"] for x in e if x["first"] is not None]; k = [x["kept"] for x in e if x["kept"] is not None]
        end = [x["end"] for x in e]; past = [x["past"] for x in e if x["past"] is not None]
        F = [v["path"]["rms_mm"] for v in vs if v.get("path") and v["path"]["rms_mm"] is not None]
        c = [v["crank"] for v in vs if v.get("crank")]
        cr = f"  crank {max(x['crank_v_peak'] for x in c):.0f} deg/s {max(x['crank_a_peak'] for x in c):.0f} deg/s2, over in {sum(x['crank_a_over'] > 0 for x in c)}" if c else ""
        g = lambda n: 100 * n / len(e) if e else math.nan
        print(f"{test + ' ' + truth:12} {sum(v['ok'] for v in vs):3}/{len(vs):<3} {sum(v['rail'] > 0 for v in vs):5} | {g(len(f)):6.0f} {g(len(k)):6.0f} {pct(f, 50):7.2f} {pct(k, 50):6.2f} {pct(k, 90):6.2f} {pct(end, 50):5.0f} {pct(end, 90):5.0f} {pct(past, 90):6.0f} | {pct(F, 50):5.1f} {max(F, default=math.nan):6.1f}  {law}{cr}")


def main():
    if sys.argv[1] == "--show":
        return show([json.loads(l) for f in sys.argv[2:] for l in open(f)])
    ap = argparse.ArgumentParser()
    ap.add_argument("laws"); ap.add_argument("tests"); ap.add_argument("seeds"); ap.add_argument("truths")
    ap.add_argument("-j", type=int, default=1); ap.add_argument("-o", required=True)
    ap.add_argument("--delay", type=float, default=0.0066, help="s from the law's command to the drives, on the quick simulator (REAL: 0.0206, plate-delay-1225)")
    ap.add_argument("--full", action="store_true", help="on the repo's full simulator")
    a = ap.parse_args()
    lo, _, hi = a.seeds.partition("-")
    # (seed by seed, so that a run cut short has every law on the same seeds)
    jobs = [(l, t, s, tr, a.full, a.delay) for s in range(int(lo), int(hi or lo) + 1) for t in a.tests.split(",") for tr in a.truths.split(",") for l in a.laws.split(";")]
    from multiprocessing import get_context
    res = []
    with open(a.o, "w") as f, get_context("spawn").Pool(a.j) as ex:
        for v in ex.imap_unordered(job, jobs, chunksize=1):
            res.append(v); f.write(json.dumps(v, default=float) + "\n"); f.flush()
    show(res)


if __name__ == "__main__":
    main()
